"""VCS 引擎 — 基于 Dulwich 的纯 Python git 封装（无 Qt 依赖）

提供项目文件夹级的版本管理能力：
  - 仓库惰性初始化（ensure_repo）
  - 全量提交 / 提交历史 / 提交间 diff
  - 软恢复（恢复 = 把旧版本内容作为新提交追加，历史无损）
  - 永久丢弃（reset 到指定提交，二次确认后由调用方触发）
  - 远程同步（push / fetch，任意 HTTPS git 远程 + 本地路径，凭据可选）
  - 自动存档（checkpoint：.git/stardebate_checkpoints/ 下的全量快照 zip，
    FIFO 保留最近 50 条——自动存档不进 git 历史，避免历史膨胀，
    恢复存档时会生成正式 git 提交保证远程同步）

所有函数返回 dict：{"success": bool, ...} 或 {"success": False, "error": str}，
异常一律捕获转换为 error 字符串，绝不向调用方抛出。
"""
import logging
import os
import re
import time
import zipfile
import difflib

from dulwich.repo import Repo
from dulwich import porcelain
from dulwich.objects import Commit, Tree
from dulwich.ignore import IgnoreFilter

_logger = logging.getLogger("StarDebate.vcs")

# ── 常量 ─────────────────────────────────────────────────────────
VCS_AUTHOR = "StarDebate <stardebate@local>"
BRANCH_REF = b"refs/heads/master"
REMOTE_TRACK_REF = b"refs/remotes/origin/master"
CHECKPOINT_DIR_NAME = "stardebate_checkpoints"
MAX_CHECKPOINTS = 50          # 自动存档保留上限
AUTO_COMMIT_INTERVAL = 300    # 自动存档节流（秒）
REMOTE_TIMEOUT_SEC = 30       # 远程同步连接/读取超时（秒）
GITIGNORE_CONTENT = (
    "# StarDebate 版本管理默认忽略\n"
    "desktop.ini\n"
    "Thumbs.db\n"
    "~$*\n"
    "__pycache__/\n"
    "*.py[cod]\n"
    "*.tmp\n"
    ".project.manifest.*.tmp\n"
    "project.manifest.backup.*.zip\n"
    "data_pool/.pool_index/\n"
)

# 文本判断：小于该大小且不含 \\0 视为文本
_TEXT_PROBE_LIMIT = 512 * 1024

# 带超时的连接池（惰性创建后复用，重建会丢 keep-alive）
_POOL_MANAGER = None


# ═════════════════════════════════════════════════════════════════
# 内部工具
# ═════════════════════════════════════════════════════════════════

def _is_text_bytes(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    return True


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


_GITIGNORE_MARKER = "project.manifest.backup.*.zip"


def _ensure_gitignore(project_dir: str) -> None:
    """写入默认忽略规则；旧版仓库缺少的新规则会追加一次。"""
    gi = os.path.join(project_dir, ".gitignore")
    try:
        if not os.path.isfile(gi):
            with open(gi, "w", encoding="utf-8", newline="\n") as f:
                f.write(GITIGNORE_CONTENT)
            return
        # beta 仓库已有旧版 3 行 .gitignore：追加新规则，保留用户自定义内容
        with open(gi, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        if _GITIGNORE_MARKER in content:
            return
        extra = (
            "\n# StarDebate 版本管理默认忽略（增补）\n"
            "__pycache__/\n"
            "*.py[cod]\n"
            "*.tmp\n"
            ".project.manifest.*.tmp\n"
            "project.manifest.backup.*.zip\n"
            "data_pool/.pool_index/\n"
        )
        with open(gi, "a", encoding="utf-8", newline="\n") as f:
            f.write(extra)
    except OSError:
        pass


def _ignore_for(project_dir: str) -> IgnoreFilter:
    """构建项目目录的 IgnoreFilter（读取 .gitignore 文件；无则空规则）。"""
    gi = os.path.join(project_dir, ".gitignore")
    if os.path.isfile(gi):
        try:
            return IgnoreFilter.from_path(gi)
        except Exception:
            pass
    return IgnoreFilter([])


def _walk_files(project_dir: str, ignore: IgnoreFilter):
    """遍历工作区文件（排除 .git，尊重 .gitignore），返回 [相对路径 str]。"""
    out = []
    for root, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, project_dir).replace("\\", "/")
            if ignore.is_ignored(rel.encode("utf-8")):
                continue
            out.append(rel)
    return out


def _checkpoint_dir(project_dir: str) -> str:
    return os.path.join(project_dir, ".git", CHECKPOINT_DIR_NAME)


# ═════════════════════════════════════════════════════════════════
# 仓库初始化与状态
# ═════════════════════════════════════════════════════════════════

def is_repo(project_dir: str) -> bool:
    """项目目录是否已是 git 仓库。"""
    return os.path.isdir(os.path.join(project_dir, ".git", "objects"))


def _branch_head(repo: Repo):
    """分支头提交 sha（bytes），无提交时返回 None。"""
    try:
        return repo.refs[BRANCH_REF]
    except KeyError:
        return None


def _remote_track_sha(repo: Repo):
    """最近一次 push/fetch 记录的远程分支 sha（bytes），无记录时返回 None。"""
    try:
        return repo.refs[REMOTE_TRACK_REF]
    except KeyError:
        return None


def ensure_repo(project_dir: str) -> dict:
    """确保项目目录存在 git 仓库（惰性初始化）。

    Returns:
        {"success": True, "created": bool}
    """
    try:
        created = not is_repo(project_dir)
        if created:
            Repo.init(project_dir)
            _ensure_gitignore(project_dir)
        return {"success": True, "created": created}
    except Exception as e:
        return {"success": False, "error": f"初始化仓库失败: {e}"}


def get_state(project_dir: str) -> dict:
    """获取仓库状态。

    Returns:
        {"success": True, "is_repo": bool, "dirty": bool, "head_sha": str|None,
         "head_message": str|None, "head_time": float|None}
    """
    if not is_repo(project_dir):
        return {"success": True, "is_repo": False, "dirty": False,
                "head_sha": None, "head_message": None, "head_time": None}
    try:
        with Repo(project_dir) as repo:
            dirty = _worktree_dirty(repo, project_dir)
            head_sha, head_msg, head_time = None, None, None
            try:
                head = repo[repo.head()]
                head_sha = head.id.decode("ascii")
                head_msg = head.message.decode("utf-8", errors="replace").strip()
                head_time = float(head.commit_time)
            except Exception:
                pass  # 尚无提交
            return {"success": True, "is_repo": True, "dirty": dirty,
                    "head_sha": head_sha, "head_message": head_msg,
                    "head_time": head_time}
    except Exception as e:
        return {"success": False, "error": f"读取仓库状态失败: {e}"}


def _worktree_dirty(repo: Repo, project_dir: str) -> bool:
    """工作区与 HEAD 是否存在差异（含未跟踪、修改与删除）。

    使用 dulwich 自身的 status 机制，保证与提交时的换行归一化等
    内部处理保持一致（手写字节对比会因 CRLF 归一化误判）。
    """
    try:
        from dulwich import porcelain
        st = porcelain.status(repo)
        staged = getattr(st, "staged", None) or {}
        if any(staged.get(k) for k in ("add", "delete", "modify")):
            return True
        if getattr(st, "unstaged", None):
            return True
        ignore = _ignore_for(project_dir)
        for path in getattr(st, "untracked", None) or []:
            if not ignore.is_ignored(path):
                return True
        return False
    except Exception:
        # 尚无提交等场景：有任何非忽略文件即视为待提交
        files = _walk_files(project_dir, _ignore_for(project_dir))
        return len(files) > 0


# ═════════════════════════════════════════════════════════════════
# 提交 / 历史
# ═════════════════════════════════════════════════════════════════

def commit_all(project_dir: str, message: str) -> dict:
    """把工作区全部文件（尊重 .gitignore）作为一个提交。

    工作区与 HEAD 完全一致时不产生空提交，返回 {"changed": False}。
    """
    if not is_repo(project_dir):
        r = ensure_repo(project_dir)
        if not r.get("success"):
            return r
    try:
        with Repo(project_dir) as repo:
            ignore = _ignore_for(project_dir)
            files = _walk_files(project_dir, ignore)
            if not files:
                return {"success": False, "error": "项目文件夹为空，无可提交内容"}

            # 工作区干净则跳过
            if _branch_head(repo) is not None and not _worktree_dirty(repo, project_dir):
                return {"success": True, "changed": False, "commit_id": None}

            head = None
            head_files = {}
            try:
                head = repo[repo.head()]
                head_files = dict(_flatten_tree(repo, head.tree))
            except Exception:
                pass

            # ── 暂存 ──
            # 1. 已删除的文件从索引移除（porcelain.add 不处理删除）
            try:
                index = repo.open_index()
                removed = False
                for rel in head_files:
                    if rel not in files:
                        index.pop(rel.encode("utf-8"), None)
                        removed = True
                if removed:
                    index.write()
            except Exception:
                pass

            # 2. 现有文件全部加入暂存区
            paths = [os.path.join(project_dir, f) for f in files]
            porcelain.add(repo, paths=paths)

            commit_id = porcelain.commit(
                repo, message=message,
                author=VCS_AUTHOR, committer=VCS_AUTHOR,
            )
            return {"success": True, "changed": True,
                    "commit_id": commit_id.decode("ascii") if commit_id else None,
                    "parent": head.id.decode("ascii") if head else None}
    except Exception as e:
        return {"success": False, "error": f"提交失败: {e}"}


def _flatten_tree(repo: Repo, tree_id):
    """递归展平树对象 → [(path_str, blob_sha_str)]（不含子树）。"""
    out = []
    obj = repo[tree_id]
    if not isinstance(obj, Tree):
        return out
    for entry in obj.items():
        name = entry.path.decode("utf-8", errors="replace")
        if entry.mode & 0o170000 == 0o040000:  # 子树
            for sub_path, sub_sha in _flatten_tree(repo, entry.sha):
                out.append((f"{name}/{sub_path}", sub_sha))
        else:
            out.append((name, entry.sha.decode("ascii")))
    return out


def list_commits(project_dir: str) -> dict:
    """读取分支提交历史（最新在前）。

    Returns:
        {"success": True, "commits": [
            {"sha": str, "message": str, "time": float, "parents": [str],
             "pushed": bool}],
         "ahead": int, "remote_sha": str|None}
    """
    if not is_repo(project_dir):
        return {"success": True, "commits": [], "ahead": 0, "remote_sha": None}
    try:
        with Repo(project_dir) as repo:
            branch = _branch_head(repo)
            if branch is None:
                return {"success": True, "commits": [], "ahead": 0,
                        "remote_sha": None}
            remote_sha = _remote_track_sha(repo)

            commits = []
            seen = set()
            cur = branch
            while cur and cur not in seen:
                seen.add(cur)
                c = repo[cur]
                pushed = bool(
                    remote_sha and _is_ancestor(repo, c.id, remote_sha))
                file_count = 0
                try:
                    new_files = dict(_flatten_tree(repo, c.tree))
                    if c.parents:
                        old_files = dict(_flatten_tree(
                            repo, repo[c.parents[0]].tree))
                        file_count = sum(
                            1 for path in set(old_files) | set(new_files)
                            if old_files.get(path) != new_files.get(path))
                    else:
                        file_count = len(new_files)
                except Exception:
                    pass
                commits.append({
                    "sha": c.id.decode("ascii"),
                    "message": c.message.decode("utf-8", errors="replace").strip(),
                    "time": float(c.commit_time),
                    "parents": [p.decode("ascii") for p in c.parents],
                    "pushed": pushed,
                    "file_count": file_count,
                })
                cur = c.parents[0] if c.parents else None

            if remote_sha:
                ahead = sum(
                    1 for commit in commits
                    if not _is_ancestor(
                        repo, commit["sha"].encode("ascii"), remote_sha))
            else:
                ahead = len(commits)
            return {
                "success": True,
                "commits": commits,
                "ahead": ahead,
                "remote_sha": (remote_sha.decode("ascii")
                               if remote_sha else None),
            }
    except Exception as e:
        return {"success": False, "error": f"读取历史失败: {e}"}


def _is_ancestor(repo: Repo, ancestor_sha: bytes, descendant_sha: bytes) -> bool:
    """ancestor 是否为 descendant 的祖先（或相等）。"""
    if ancestor_sha == descendant_sha:
        return True
    seen = set()
    stack = [descendant_sha]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        try:
            c = repo[cur]
        except Exception:
            continue
        stack.extend(c.parents)
        if cur == ancestor_sha:
            return True
    return False


# ═════════════════════════════════════════════════════════════════
# Diff
# ═════════════════════════════════════════════════════════════════

def diff_commits(project_dir: str, sha_from: str, sha_to: str) -> dict:
    """两个提交之间的文件变更列表。

    Returns:
        {"success": True, "changes": [
            {"path": str, "status": "added|removed|modified", "diff": str}]}
    """
    try:
        with Repo(project_dir) as repo:
            old_files = dict(_flatten_tree(
                repo, repo[bytes.fromhex(sha_from)].tree))
            new_files = dict(_flatten_tree(
                repo, repo[bytes.fromhex(sha_to)].tree))
            changes = []
            for path in sorted(set(old_files) | set(new_files)):
                old_data = repo[old_files[path].encode("ascii")].data \
                    if path in old_files else None
                new_data = repo[new_files[path].encode("ascii")].data \
                    if path in new_files else None
                if old_data == new_data:
                    continue
                if old_data is None:
                    status = "added"
                elif new_data is None:
                    status = "removed"
                else:
                    status = "modified"

                diff_text = ""
                if old_data is not None and new_data is not None \
                        and _is_text_bytes(old_data) and _is_text_bytes(new_data):
                    diff = difflib.unified_diff(
                        _decode(old_data).splitlines(keepends=True),
                        _decode(new_data).splitlines(keepends=True),
                        fromfile=f"a/{path}", tofile=f"b/{path}", n=3)
                    # 源文件末行无换行时 difflib 会把相邻行粘在一起
                    diff_text = "".join(
                        line if line.endswith("\n") else line + "\n"
                        for line in diff)
                    if len(diff_text) > _TEXT_PROBE_LIMIT:
                        diff_text = diff_text[:_TEXT_PROBE_LIMIT] + "\n…（diff 过长已截断）"
                elif status != "modified":
                    diff_text = "(新增/删除的文件不显示 diff)"
                else:
                    diff_text = "(二进制文件，无法对比)"
                changes.append({"path": path, "status": status, "diff": diff_text})
            return {"success": True, "changes": changes}
    except Exception as e:
        return {"success": False, "error": f"对比失败: {e}"}


# ═════════════════════════════════════════════════════════════════
# 恢复
# ═════════════════════════════════════════════════════════════════

def _checkout_files_from_tree(repo: Repo, project_dir: str, tree_sha: bytes) -> None:
    """把 tree 的文件写到工作区，并删除 HEAD 有而该 tree 没有的跟踪文件。"""
    target = dict(_flatten_tree(repo, tree_sha))
    # 当前 HEAD 树（用于计算需要删除的文件）
    try:
        head_files = set(_flatten_tree(repo, repo[repo.head()].tree))
    except Exception:
        head_files = set()

    # 写入目标文件
    for rel, blob_sha in target.items():
        full = os.path.join(project_dir, rel)
        os.makedirs(os.path.dirname(full) or project_dir, exist_ok=True)
        with open(full, "wb") as f:
            f.write(repo[blob_sha.encode("ascii")].data)

    # 删除 target 中不存在的旧跟踪文件
    for rel, _sha in head_files:
        if rel in target:
            continue
        full = os.path.join(project_dir, rel)
        try:
            os.remove(full)
        except OSError:
            pass


def restore_commit(project_dir: str, sha: str) -> dict:
    """软恢复：把指定提交的内容写回工作区并作为一个新提交追加。

    历史无损；恢复结果可再次被恢复操作撤销。
    """
    r = ensure_repo(project_dir)
    if not r.get("success"):
        return r
    # 恢复前先给当前工作区留一份快照，保证未提交内容也可找回
    create_checkpoint(project_dir)
    try:
        with Repo(project_dir) as repo:
            target = repo[bytes.fromhex(sha)]
            if not isinstance(target, Commit):
                return {"success": False, "error": "指定版本不存在"}
            _checkout_files_from_tree(repo, project_dir, target.tree)
        result = commit_all(project_dir, f"恢复到版本 {sha[:8]}")
        return result
    except Exception as e:
        return {"success": False, "error": f"恢复失败: {e}"}


def discard_after(project_dir: str, sha: str) -> dict:
    """永久丢弃：把分支重置到指定提交，之后的提交不再出现在历史中。

    ⚠ 破坏性操作，调用方必须先做二次确认。
    """
    try:
        with Repo(project_dir) as repo:
            target = repo[bytes.fromhex(sha)]
            if not isinstance(target, Commit):
                return {"success": False, "error": "指定版本不存在"}
            repo.refs[BRANCH_REF] = target.id
            _checkout_files_from_tree(repo, project_dir, target.tree)
            # 重建索引
            from dulwich.index import build_index_from_tree
            build_index_from_tree(
                project_dir, os.path.join(project_dir, ".git", "index"),
                repo.object_store, target.tree)
        return {"success": True, "head_sha": sha}
    except Exception as e:
        return {"success": False, "error": f"丢弃历史失败: {e}"}


# ═════════════════════════════════════════════════════════════════
# 远程同步
# ═════════════════════════════════════════════════════════════════

def _pool_manager():
    """带超时的 urllib3 连接池（惰性创建后复用）。

    dulwich 对 http(s) 不透传 timeout，只认 pool_manager；不设超时时
    代理或半通网络会让「测试连接」永久停在「正在连接…」。
    """
    global _POOL_MANAGER
    if _POOL_MANAGER is None:
        from dulwich.client import default_urllib3_manager
        _POOL_MANAGER = default_urllib3_manager(
            None, timeout=REMOTE_TIMEOUT_SEC)
    return _POOL_MANAGER


def _remote_kwargs(username: str, password: str) -> dict:
    """远程传输凭据参数（username / password）。

    dulwich 的凭据参数名是 username / password。早期写法用的
    get_credentials 不存在于任何已发布版本：ls_remote / fetch 会直接
    TypeError，push 则被 _filter_transport_kwargs 静默丢掉变成匿名请求
    —— 这是 v6.8.0-beta.5 远程同步全程失败的根因，改回前请先跑
    tests/test_version_control_engine.py 的凭据用例。
    """
    kw = {}
    if username and password:
        kw["username"] = username
        kw["password"] = password
    return kw


def _redact_text(text: str) -> str:
    """打码 URL 里的 userinfo，避免令牌随报错进日志/界面。"""
    return re.sub(r"(://[^/\s:@]+):[^@/\s]*@", r"\1:***@", text or "")


def _friendly_remote_error(exc: Exception) -> str:
    """把 dulwich / urllib3 异常翻译成可行动的中文提示（已脱敏）。"""
    from dulwich.client import HTTPProxyUnauthorized, HTTPUnauthorized
    from dulwich.errors import NotGitRepository

    text = str(exc)
    low = text.lower()
    name = type(exc).__name__
    if isinstance(exc, HTTPUnauthorized):
        return "仓库不可访问：私有仓库需同时填写用户名与访问令牌（令牌需 repo 权限）"
    if isinstance(exc, HTTPProxyUnauthorized):
        return "代理服务器要求额外认证，请检查系统代理设置"
    if isinstance(exc, NotGitRepository):
        return "该地址不是有效的 git 仓库，请检查仓库地址"
    if isinstance(exc, ValueError):
        return "仓库地址格式不正确，应为 https://主机名/所有者/仓库.git"
    if any(k in low for k in ("timed out", "timeout", "maxretry", "max retries")) \
            or isinstance(exc, TimeoutError):
        return (f"网络访问超时（{REMOTE_TIMEOUT_SEC} 秒）："
                "请检查网络或代理设置")
    if any(k in low for k in ("certificate", "ssl", "tls")):
        return "TLS 证书校验失败：请检查系统时间与网络代理"
    if any(k in low for k in ("name or service not known", "getaddrinfo",
                              "nodename nor servname", "temporary failure")):
        return "无法解析远程主机名：请检查网络或代理设置"
    if any(k in low for k in ("401", "unauthorized")):
        return "仓库不可访问：私有仓库需同时填写用户名与访问令牌（令牌需 repo 权限）"
    if any(k in low for k in ("403", "forbidden")):
        return "无权访问该仓库：请检查令牌是否具备 repo 权限"
    if any(k in low for k in ("404", "not found")):
        return "仓库不存在或无权访问：请检查地址拼写，私有仓库还需正确凭据"
    return _redact_text(f"{name}: {text}") if name else _redact_text(text)


def push(project_dir: str, remote_url: str, username: str = "",
         password: str = "", force: bool = False) -> dict:
    """推送到远程仓库。

    Returns:
        {"success": True} 或
        {"success": False, "code": "no_remote_commits"|"rejected"|"error", "error": str}
    """
    if not is_repo(project_dir):
        return {"success": False, "code": "error", "error": "项目尚未初始化版本管理"}
    try:
        with Repo(project_dir) as repo:
            if _branch_head(repo) is None:
                return {"success": False, "code": "no_remote_commits",
                        "error": "还没有任何提交，请先提交后再推送"}
        import io
        porcelain.push(
            project_dir, remote_location=remote_url,
            refspecs=[b"master"], out_stream=io.StringIO(),
            err_stream=io.StringIO(), force=force,
            pool_manager=_pool_manager(),
            **_remote_kwargs(username, password))
        # 记录远程跟踪引用：窗口据此显示“已推送”与领先提交数
        try:
            with Repo(project_dir) as repo:
                head = _branch_head(repo)
                if head is not None:
                    repo.refs[REMOTE_TRACK_REF] = head
        except Exception:
            pass
        return {"success": True}
    except Exception as e:
        msg = str(e)
        # dulwich 的非快进拒绝以 (旧sha, 新sha) 形式抛出（UpdateFailed）
        if "rejected" in msg.lower() or "non-fast-forward" in msg.lower() \
                or re.search(r"\(\b[0-9a-f]{40},\s*[0-9a-f]{40}\)", msg) \
                or type(e).__name__ in ("UpdateFailed", "DivergedBranches"):
            return {"success": False, "code": "rejected",
                    "error": "远程已有不同历史（推送被拒绝）"}
        return {"success": False, "code": "error",
                "error": _friendly_remote_error(e)}


def fetch_remote(project_dir: str, remote_url: str, username: str = "",
                 password: str = "") -> dict:
    """抓取远程分支引用。

    Returns:
        {"success": True, "remote_sha": str|None}（远程无提交时 remote_sha=None）
    """
    try:
        # 注意：porcelain.fetch 是显式签名，不接受 pool_manager，因此
        # 拉取阶段用不上 REMOTE_TIMEOUT_SEC（dulwich 接口限制，不接受也丢参数）
        refs = porcelain.fetch(project_dir, remote_location=remote_url,
                               **_remote_kwargs(username, password))
        # Dulwich 1.2.x 返回 FetchPackResult；旧版直接返回 dict
        ref_map = getattr(refs, "refs", refs) or {}
        remote_sha = None
        for key in (BRANCH_REF, b"HEAD"):
            if key in ref_map:
                remote_sha = ref_map[key].decode("ascii")
                break
        # 记录远程跟踪引用（即使后续 pull 分叉，也能显示领先/已推送状态）
        if remote_sha:
            try:
                with Repo(project_dir) as repo:
                    repo.refs[REMOTE_TRACK_REF] = remote_sha.encode("ascii")
            except Exception:
                pass
        return {"success": True, "remote_sha": remote_sha}
    except Exception as e:
        _logger.warning("连接远程仓库失败: %s", _redact_text(str(e)))
        return {"success": False, "error": _friendly_remote_error(e)}


def pull(project_dir: str, remote_url: str, username: str = "",
         password: str = "", force: bool = False) -> dict:
    """拉取远程。

    - 远程无提交 → {"changed": False, "code": "remote_empty"}
    - 本地与远程一致 → {"changed": False, "code": "up_to_date"}
    - 远程领先（可快进）→ 更新工作区/分支 → {"changed": True, "code": "fast_forward"}
    - force=True 时无视分叉直接以远程为准（硬重置）
    - 分叉且未 force → {"success": False, "code": "diverged", ...}
    """
    if not is_repo(project_dir):
        return {"success": False, "code": "error", "error": "项目尚未初始化版本管理"}

    fetch_r = fetch_remote(project_dir, remote_url, username, password)
    if not fetch_r.get("success"):
        return fetch_r
    remote_sha = fetch_r.get("remote_sha")
    if not remote_sha:
        return {"success": True, "changed": False, "code": "remote_empty"}

    try:
        with Repo(project_dir) as repo:
            local = _branch_head(repo)
            # dulwich 统一使用 hex 编码 bytes 标识 sha
            remote_b = remote_sha.encode("ascii")
            if local is None:
                # 本地尚无提交：直接以远程为准
                repo.refs[BRANCH_REF] = remote_b
                _checkout_files_from_tree(repo, project_dir,
                                          repo[remote_b].tree)
                from dulwich.index import build_index_from_tree
                build_index_from_tree(
                    project_dir, os.path.join(project_dir, ".git", "index"),
                    repo.object_store, repo[remote_b].tree)
                return {"success": True, "changed": True, "code": "fast_forward"}

            if local == remote_b:
                return {"success": True, "changed": False, "code": "up_to_date"}
            if _is_ancestor(repo, local, remote_b):
                # 远程包含本地 → 快进
                repo.refs[BRANCH_REF] = remote_b
                _checkout_files_from_tree(repo, project_dir,
                                          repo[remote_b].tree)
                from dulwich.index import build_index_from_tree
                build_index_from_tree(
                    project_dir, os.path.join(project_dir, ".git", "index"),
                    repo.object_store, repo[remote_b].tree)
                return {"success": True, "changed": True, "code": "fast_forward"}
            if _is_ancestor(repo, remote_b, local) and not force:
                # 本地领先远程（force 时仍以远程为准，继续走重置分支）
                return {"success": True, "changed": False, "code": "local_ahead"}
            # 分叉 / force 硬重置
            if force:
                repo.refs[BRANCH_REF] = remote_b
                _checkout_files_from_tree(repo, project_dir,
                                          repo[remote_b].tree)
                from dulwich.index import build_index_from_tree
                build_index_from_tree(
                    project_dir, os.path.join(project_dir, ".git", "index"),
                    repo.object_store, repo[remote_b].tree)
                return {"success": True, "changed": True, "code": "reset_to_remote"}
            return {"success": False, "code": "diverged",
                    "remote_sha": remote_sha,
                    "error": "本地与远程历史分叉"}
    except Exception as e:
        return {"success": False, "code": "error", "error": f"拉取失败: {e}"}


def test_remote(remote_url: str, username: str = "", password: str = "") -> dict:
    """测试远程仓库连通性（等价 ls-remote）。

    不用 porcelain.ls_remote：它的显式签名不接受 pool_manager，
    因而无法施加超时；这里直取 transport 并调用 get_refs。
    """
    try:
        from dulwich.client import get_transport_and_path
        client, path = get_transport_and_path(
            remote_url, pool_manager=_pool_manager(),
            **_remote_kwargs(username, password))
        refs = client.get_refs(
            path.encode() if isinstance(path, str) else path)
        # 新版返回 LsRemoteResult，旧版直接返回 dict
        ref_map = getattr(refs, "refs", refs) or {}
        return {"success": True, "refs_count": len(ref_map)}
    except Exception as e:
        _logger.warning("远程连通性测试失败: %s", _redact_text(str(e)))
        return {"success": False, "error": _friendly_remote_error(e)}


# ═════════════════════════════════════════════════════════════════
# 自动存档（checkpoint）
# ═════════════════════════════════════════════════════════════════

def create_checkpoint(project_dir: str, keep_checkpoint_id: str = "") -> dict:
    """创建自动存档：全量快照 zip，FIFO 保留最近 MAX_CHECKPOINTS 条。

    Args:
        keep_checkpoint_id: 裁剪时强制保留的存档 ID（恢复目标不能被安全快照挤掉）。
    """
    try:
        # 必须先确保真实 git 仓库存在（存档目录位于 .git/ 内，
        # 不能在无仓库项目上凭空创建假 .git 目录）
        r = ensure_repo(project_dir)
        if not r.get("success"):
            return r
        ckdir = _checkpoint_dir(project_dir)
        os.makedirs(ckdir, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        zip_path = os.path.join(ckdir, f"ckpt_{ts}.zip")
        # 同一秒内多次存档（如恢复前的安全快照）避免互相覆盖
        suffix = 1
        while os.path.exists(zip_path):
            zip_path = os.path.join(ckdir, f"ckpt_{ts}_{suffix}.zip")
            suffix += 1
        ignore = _ignore_for(project_dir)
        files = _walk_files(project_dir, ignore)
        if not files:
            return {"success": False, "error": "项目文件夹为空"}
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel in files:
                full = os.path.join(project_dir, rel)
                try:
                    zf.write(full, rel)
                except OSError:
                    pass
        _prune_checkpoints(ckdir, keep_checkpoint_id)
        return {"success": True,
                "checkpoint_id": os.path.basename(zip_path)[:-4]}
    except Exception as e:
        return {"success": False, "error": f"创建存档失败: {e}"}


def _prune_checkpoints(ckdir: str, keep_checkpoint_id: str = "") -> None:
    """按创建时间保留最近 MAX_CHECKPOINTS 个存档。

    keep_checkpoint_id 对应的文件在本次裁剪中强制保留（恢复目标）。
    """
    try:
        entries = [f for f in os.listdir(ckdir)
                   if f.startswith("ckpt_") and f.endswith(".zip")]
        entries.sort()
        excess = len(entries) - MAX_CHECKPOINTS
        if excess <= 0:
            return
        keep_name = f"{keep_checkpoint_id}.zip" if keep_checkpoint_id else ""
        for name in entries:
            if excess <= 0:
                break
            if name == keep_name:
                continue
            try:
                os.remove(os.path.join(ckdir, name))
                excess -= 1
            except OSError:
                pass
    except OSError:
        pass


def list_checkpoints(project_dir: str) -> dict:
    """列出自动存档（最新在前）。"""
    try:
        ckdir = _checkpoint_dir(project_dir)
        if not os.path.isdir(ckdir):
            return {"success": True, "checkpoints": []}
        entries = [f for f in os.listdir(ckdir)
                   if f.startswith("ckpt_") and f.endswith(".zip")]
        out = []
        for name in sorted(entries, reverse=True):
            full = os.path.join(ckdir, name)
            try:
                with zipfile.ZipFile(full) as zf:
                    count = len(zf.namelist())
            except zipfile.BadZipFile:
                continue
            out.append({
                "checkpoint_id": name[:-4],
                "time": os.path.getmtime(full),
                "file_count": count,
            })
        return {"success": True, "checkpoints": out}
    except Exception as e:
        return {"success": False, "error": f"读取存档列表失败: {e}"}


def restore_checkpoint(project_dir: str, checkpoint_id: str) -> dict:
    """恢复自动存档：解包覆盖工作区，并生成正式 git 提交（保证可推送同步）。"""
    zip_path = os.path.join(_checkpoint_dir(project_dir),
                            f"{checkpoint_id}.zip")
    if not os.path.isfile(zip_path):
        return {"success": False, "error": "存档不存在"}
    # 恢复前先给当前工作区留一份快照；保留目标存档不被 FIFO 剪掉
    create_checkpoint(project_dir, keep_checkpoint_id=checkpoint_id)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
            for name in names:
                if name.startswith(".git/") or ".." in name:
                    continue
                full = os.path.join(project_dir, name)
                os.makedirs(os.path.dirname(full) or project_dir, exist_ok=True)
                with open(full, "wb") as f:
                    f.write(zf.read(name))
            # 删除存档中没有的文件（.gitignore 忽略的除外，.git 永不动）
            ignore = _ignore_for(project_dir)
            for root, dirs, files in os.walk(project_dir):
                dirs[:] = [d for d in dirs if d != ".git"]
                for fname in files:
                    rel = os.path.relpath(os.path.join(root, fname),
                                          project_dir).replace("\\", "/")
                    if rel in names or rel == ".gitignore":
                        continue
                    if ignore.is_ignored(rel.encode("utf-8")):
                        continue
                    try:
                        os.remove(os.path.join(root, fname))
                    except OSError:
                        pass
        r = ensure_repo(project_dir)
        if not r.get("success"):
            return r
        return commit_all(project_dir, f"恢复到自动存档 {checkpoint_id[-15:]}")
    except Exception as e:
        return {"success": False, "error": f"恢复存档失败: {e}"}
