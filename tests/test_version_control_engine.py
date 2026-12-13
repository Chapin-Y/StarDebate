"""版本管理引擎回归测试（纯 Python，不依赖 Qt）。

覆盖：初始化 / 提交 / 空提交 / 忽略派生文件 / checkpoint FIFO /
软恢复与恢复前安全快照 / remote-tracking / 推送 / 拉取 / 分叉。
"""
import os
import zipfile

import pytest
from dulwich import porcelain
from dulwich.repo import Repo

from workers.platform.version_control import vcs_engine


def _write(path: str, text: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _project(tmp_path) -> str:
    path = tmp_path / "project"
    os.makedirs(path, exist_ok=True)
    return str(path)


def _tracked_paths(project_dir: str) -> set:
    with Repo(project_dir) as repo:
        head = repo[repo.head()]
        return {path for path, _sha in vcs_engine._flatten_tree(repo, head.tree)}


def test_commit_and_noop(tmp_path):
    project = _project(tmp_path)
    _write(os.path.join(project, "debate.json"), '{"v": 1}')

    first = vcs_engine.commit_all(project, "首次提交")
    assert first["success"] and first["changed"]
    assert first["commit_id"]

    second = vcs_engine.commit_all(project, "没有变化")
    assert second["success"] and second["changed"] is False

    commits = vcs_engine.list_commits(project)["commits"]
    assert len(commits) == 1
    assert commits[0]["message"] == "首次提交"
    # 首次提交包含自动生成的 .gitignore + debate.json
    assert commits[0]["file_count"] == 2


def test_gitignore_excludes_derived_files(tmp_path):
    project = _project(tmp_path)
    vcs_engine.ensure_repo(project)

    _write(os.path.join(project, "keep.json"), "{}")
    _write(os.path.join(project, "project.manifest.backup.20261210_1.zip"), "x")
    _write(os.path.join(project, "data_pool", ".pool_index", "cache.json"), "{}")
    _write(os.path.join(project, "__pycache__", "x.pyc"), "x")
    _write(os.path.join(project, ".project.manifest.demo.tmp"), "x")

    assert vcs_engine.commit_all(project, "忽略派生文件")["success"]
    tracked = _tracked_paths(project)
    assert "keep.json" in tracked
    assert ".gitignore" in tracked
    assert "project.manifest.backup.20261210_1.zip" not in tracked
    assert "data_pool/.pool_index/cache.json" not in tracked
    assert "__pycache__/x.pyc" not in tracked
    assert ".project.manifest.demo.tmp" not in tracked


def test_gitignore_upgrades_old_beta_rules(tmp_path):
    project = _project(tmp_path)
    _write(os.path.join(project, ".gitignore"),
           "desktop.ini\nThumbs.db\n~$*\n")
    vcs_engine.ensure_repo(project)

    content = _read(os.path.join(project, ".gitignore"))
    assert "project.manifest.backup.*.zip" in content
    assert "data_pool/.pool_index/" in content
    # 用户自定义内容不被覆盖
    assert "desktop.ini" in content

    _write(os.path.join(project, "keep.json"), "{}")
    _write(os.path.join(project, "project.manifest.backup.1.zip"), "x")
    assert vcs_engine.commit_all(project, "迁移后忽略")["success"]
    tracked = _tracked_paths(project)
    assert "keep.json" in tracked
    assert "project.manifest.backup.1.zip" not in tracked


def test_checkpoint_ids_unique_and_fifo(tmp_path, monkeypatch):
    project = _project(tmp_path)
    _write(os.path.join(project, "a.json"), "{}")

    first = vcs_engine.create_checkpoint(project)
    second = vcs_engine.create_checkpoint(project)
    assert first["success"] and second["success"]
    assert first["checkpoint_id"] != second["checkpoint_id"]

    monkeypatch.setattr(vcs_engine, "MAX_CHECKPOINTS", 3)
    for _ in range(5):
        assert vcs_engine.create_checkpoint(project)["success"]
    assert len(vcs_engine.list_checkpoints(project)["checkpoints"]) == 3


def test_diff_keeps_lines_separated_without_trailing_newline(tmp_path):
    project = _project(tmp_path)
    path = os.path.join(project, "a.json")
    _write(path, '{"v": 1}')
    assert vcs_engine.commit_all(project, "v1")["success"]
    _write(path, '{"v": 2}')
    assert vcs_engine.commit_all(project, "v2")["success"]

    commits = vcs_engine.list_commits(project)["commits"]
    result = vcs_engine.diff_commits(
        project, commits[1]["sha"], commits[0]["sha"])
    assert result["success"]
    diff = result["changes"][0]["diff"]
    assert "-{\"v\": 1}\n" in diff
    assert "+{\"v\": 2}\n" in diff


def test_restore_commit_keeps_history_and_safety_checkpoint(tmp_path):
    project = _project(tmp_path)
    path = os.path.join(project, "a.json")
    _write(path, '{"v": 1}')
    assert vcs_engine.commit_all(project, "v1")["success"]
    _write(path, '{"v": 2}')
    assert vcs_engine.commit_all(project, "v2")["success"]

    commits = vcs_engine.list_commits(project)["commits"]
    v1_sha = commits[1]["sha"]
    result = vcs_engine.restore_commit(project, v1_sha)
    assert result["success"] and result["changed"]
    assert _read(path) == '{"v": 1}'

    after = vcs_engine.list_commits(project)["commits"]
    assert len(after) == 3
    assert after[0]["message"].startswith("恢复到版本")
    assert len(vcs_engine.list_checkpoints(project)["checkpoints"]) >= 1


def test_restore_checkpoint_saves_current_before_overwrite(tmp_path):
    project = _project(tmp_path)
    path = os.path.join(project, "a.json")
    _write(path, '{"v": 1}')
    assert vcs_engine.commit_all(project, "v1")["success"]
    _write(path, '{"v": "current"}')
    checkpoint = vcs_engine.create_checkpoint(project)
    assert checkpoint["success"]

    _write(path, '{"v": "after"}')
    result = vcs_engine.restore_checkpoint(
        project, checkpoint["checkpoint_id"])
    assert result["success"]
    assert _read(path) == '{"v": "current"}'

    # 恢复前的 "after" 已进入安全快照，可再次找回
    checkpoints = vcs_engine.list_checkpoints(project)["checkpoints"]
    assert len(checkpoints) >= 2
    safety = None
    for item in checkpoints:
        if item["checkpoint_id"] == checkpoint["checkpoint_id"]:
            continue
        safety = item
        break
    assert safety is not None
    with zipfile.ZipFile(os.path.join(
            project, ".git", "stardebate_checkpoints",
            safety["checkpoint_id"] + ".zip")) as zf:
        assert zf.read("a.json").decode("utf-8") == '{"v": "after"}'


def test_project_file_save_listener(tmp_path):
    from workers.platform.common.project_files import (
        add_project_save_listener, write_project_json,
    )
    seen = []
    add_project_save_listener(lambda path: seen.append(path))
    path = os.path.join(_project(tmp_path), "debate_test.json")
    write_project_json(path, {"ok": True}, refresh=False)
    assert seen == [path]


def test_restore_keeps_target_when_checkpoint_limit_reached(tmp_path,
                                                            monkeypatch):
    project = _project(tmp_path)
    path = os.path.join(project, "a.json")
    _write(path, "1")
    first = vcs_engine.create_checkpoint(project)
    assert first["success"]
    _write(path, "2")
    assert vcs_engine.create_checkpoint(project)["success"]

    monkeypatch.setattr(vcs_engine, "MAX_CHECKPOINTS", 2)
    _write(path, "3")
    result = vcs_engine.restore_checkpoint(
        project, first["checkpoint_id"])
    assert result["success"], result
    assert os.path.isfile(os.path.join(
        project, ".git", "stardebate_checkpoints",
        first["checkpoint_id"] + ".zip"))
    assert len(vcs_engine.list_checkpoints(project)["checkpoints"]) <= 2


def test_remote_tracking_push_pull_and_diverged(tmp_path):
    local = _project(tmp_path)
    bare = str(tmp_path / "remote.git")
    other = str(tmp_path / "other")

    _write(os.path.join(local, "a.json"), '{"v": 1}')
    assert vcs_engine.commit_all(local, "v1")["success"]
    assert porcelain.init(bare, bare=True)

    pushed = vcs_engine.push(local, bare)
    assert pushed["success"], pushed

    state = vcs_engine.list_commits(local)
    assert state["ahead"] == 0
    assert state["commits"][0]["pushed"] is True

    # 本地新增提交但未推送
    _write(os.path.join(local, "a.json"), '{"v": 2}')
    assert vcs_engine.commit_all(local, "v2")["success"]
    state = vcs_engine.list_commits(local)
    assert state["ahead"] == 1
    assert state["commits"][0]["pushed"] is False

    # 另一台设备克隆、提交并推送 → 本地与远程分叉
    porcelain.clone(bare, other)
    _write(os.path.join(other, "b.json"), '{"other": true}')
    assert vcs_engine.commit_all(other, "other v1")["success"]
    assert vcs_engine.push(other, bare)["success"]

    pull_result = vcs_engine.pull(local, bare)
    assert pull_result["success"] is False
    assert pull_result["code"] == "diverged"

    rejected = vcs_engine.push(local, bare)
    assert rejected["success"] is False
    assert rejected["code"] == "rejected"


def test_remote_kwargs_use_dulwich_supported_names():
    """凭据参数名必须是 dulwich 认识的 username / password。

    v6.8.0-beta.5 用的是不存在的 get_credentials：ls_remote / fetch 直接
    TypeError，push 被 _filter_transport_kwargs 静默丢成匿名请求，
    导致「测试连接」与全部远程同步失败。
    """
    kw = vcs_engine._remote_kwargs("user", "token")
    assert kw == {"username": "user", "password": "token"}
    assert vcs_engine._remote_kwargs("", "") == {}
    assert vcs_engine._remote_kwargs("user", "") == {}


def test_test_remote_accepts_credentials_offline(tmp_path):
    """带凭据的连通性测试必须与当前安装的 dulwich 签名兼容（离线 file://）。"""
    bare = str(tmp_path / "remote.git")
    assert porcelain.init(bare, bare=True)

    assert vcs_engine.test_remote(bare)["success"]
    with_cred = vcs_engine.test_remote(bare, "user", "token")
    assert with_cred["success"], with_cred
    assert with_cred["refs_count"] == 0


def test_push_and_pull_with_credentials_offline(tmp_path):
    """带凭据的 push / pull 全链路（同一套 _remote_kwargs）。"""
    local = _project(tmp_path)
    bare = str(tmp_path / "remote.git")
    _write(os.path.join(local, "a.json"), '{"v": 1}')
    assert vcs_engine.commit_all(local, "v1")["success"]
    assert porcelain.init(bare, bare=True)

    pushed = vcs_engine.push(local, bare, "user", "token")
    assert pushed["success"], pushed
    assert vcs_engine.list_commits(local)["ahead"] == 0

    pulled = vcs_engine.pull(local, bare, "user", "token")
    assert pulled["success"], pulled
    assert pulled["code"] in ("up_to_date", "local_ahead")


def test_remote_errors_are_actionable_and_redacted():
    from dulwich.client import HTTPUnauthorized

    assert vcs_engine._redact_text(
        "https://user:secret@host/x.git") == "https://user:***@host/x.git"

    unauthorized = vcs_engine._friendly_remote_error(
        HTTPUnauthorized("Basic", "https://user:secret@host/x.git"))
    assert "令牌" in unauthorized
    assert "secret" not in unauthorized

    bad_url = vcs_engine._friendly_remote_error(
        ValueError("unknown scheme '' https://user:secret@host/x.git"))
    assert "格式" in bad_url
    assert "secret" not in bad_url


def test_remote_fast_forward_and_force_reset(tmp_path):
    local = _project(tmp_path)
    bare = str(tmp_path / "remote.git")
    other = str(tmp_path / "other")
    path = os.path.join(local, "a.json")

    _write(path, '{"v": 1}')
    assert vcs_engine.commit_all(local, "v1")["success"]
    assert porcelain.init(bare, bare=True)
    assert vcs_engine.push(local, bare)["success"]

    porcelain.clone(bare, other)
    _write(os.path.join(other, "a.json"), '{"v": "remote"}')
    assert vcs_engine.commit_all(other, "remote v2")["success"]
    assert vcs_engine.push(other, bare)["success"]

    result = vcs_engine.pull(local, bare)
    assert result["success"] and result["changed"]
    assert result["code"] == "fast_forward"
    assert _read(path) == '{"v": "remote"}'

    # 本地再提交 → 与远程分叉；force 拉取以远程为准
    _write(path, '{"v": "local"}')
    assert vcs_engine.commit_all(local, "local v3")["success"]
    result = vcs_engine.pull(local, bare, force=True)
    assert result["success"] and result["changed"]
    assert result["code"] == "reset_to_remote"
    assert _read(path) == '{"v": "remote"}'
