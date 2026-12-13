# -*- coding: utf-8 -*-
"""项目浏览器语义树模型（workers/shell/project_explorer/model.py）纯逻辑测试。

不启动 QApplication，直接验证「manifest → 辩论束 / 槽位 / 项目级 / 原始文件」的整理结果。
"""

import json
import os

import pytest

from workers.shell.project_explorer import model as tree_model


def _write(path, payload):
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)


def _find(node, key):
    """在整棵树里按 key 递归查找节点（含惰性节点本身）。"""
    if node.key == key:
        return node
    for child in node.children or []:
        found = _find(child, key)
        if found is not None:
            return found
    return None


def _labels(node, kind=None):
    return [
        n.label for n in (node.children or [])
        if kind is None or n.kind == kind
    ]


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "MyProject"
    root.mkdir()
    # 一个完整辩论：主文件 + 一辩稿两侧 + 分析正方
    _write(root / "debate_20260526_131232.json", {
        "pro": "正方",
        "con": "反方",
        "pro_args": "悦己型消费是缓解焦虑",
        "con_args": "悦己型消费是加剧焦虑",
        "debate_name": "悦己消费辩论",
        "created": "2026-05-26 13:12:32",
    })
    _write(root / "debate_20260526_131232_正方一辩稿.json", {"content": "正文"})
    _write(root / "debate_20260526_131232_反方一辩稿.json", {"content": "正文"})
    _write(root / "debate_20260526_131232_正方一辩稿_分析.json", {"analysis": "x"})
    # 噪声项
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("x", encoding="utf-8")
    (root / ".idea").mkdir()
    _write(root / "sticky_notes.json", {"notes": []})
    (root / "data_pool").mkdir()
    return root


def test_slot_total_is_nine():
    """完成度分母是 9 个模块槽位（早期文档写错过 8）。"""
    assert tree_model.SLOT_TOTAL == 9
    assert len(tree_model.BUNDLE_SLOTS) == 9


def test_bundle_title_prefers_debate_name_and_counts_slots(project):
    view = tree_model.build_project_view(str(project))
    bundles = _find(view, "sec:debates").children
    assert len(bundles) == 1
    bundle = bundles[0]
    assert bundle.label == "悦己消费辩论"
    # 3 个已存在模块（一辩稿×2 + 分析正方）/ 9 个槽位
    assert bundle.badge == "3/9"

    slot_ids = [c.module_id for c in bundle.children if c.kind == tree_model.SLOT]
    assert slot_ids == [sid for sid, _label, _icon in tree_model.BUNDLE_SLOTS]

    speech_pro = next(c for c in bundle.children if c.module_id == "speech_pro")
    assert speech_pro.exists is True
    cross = next(c for c in bundle.children if c.module_id == "cross_exam")
    assert cross.exists is False
    assert cross.status_text == "未生成"


def test_bundle_title_falls_back_to_stance_then_timestamp(tmp_path):
    root = tmp_path / "P"
    root.mkdir()
    _write(root / "debate_20260101_090000.json", {"pro_args": "无名字的辩论"})
    view = tree_model.build_project_view(str(root))
    bundle = _find(view, "sec:debates").children[0]
    assert bundle.label == "无名字的辩论"

    _write(root / "debate_20260102_090000.json", {})
    view = tree_model.build_project_view(str(root))
    labels = [b.label for b in _find(view, "sec:debates").children]
    assert "01-02 09:00" in labels


def test_training_with_debate_root_goes_into_bundle(project):
    _write(project / "training_sessions" / "train_20260601_120000.json", {
        "session_id": "train_20260601_120000",
        "total_questions": 10,
        "correct_count": 7,
        "score": 8.5,
        "debate_root": "debate_20260526_131232.json",
    })
    view = tree_model.build_project_view(str(project))
    bundle = _find(view, "sec:debates").children[0]
    groups = [c for c in bundle.children if c.kind == tree_model.GROUP]
    assert groups and groups[0].label == "训练记录 (1)"
    assert "7/10" in groups[0].children[0].label


def test_loose_training_falls_into_project_section(project):
    """没有 debate_root 的历史训练记录不许硬塞进辩论束。"""
    _write(project / "train_20260601_120000.json", {
        "session_id": "train_20260601_120000",
        "total_questions": 5,
        "correct_count": 5,
    })
    view = tree_model.build_project_view(str(project))
    bundle = _find(view, "sec:debates").children[0]
    assert not [c for c in bundle.children if c.kind == tree_model.GROUP]
    project_section = _find(view, "sec:project")
    assert any(g.label.startswith("训练记录") for g in project_section.children)


def test_expand_results_match_by_debate_title(project):
    _write(project / "ai_expand_results" / "expand_论点_20260601_120000.json", {
        "keyword": "正方的情绪价值论证",
        "side_label": "正方",
        "debate_title": "悦己消费辩论",
    })
    _write(project / "ai_expand_results" / "expand_其他_20260601_120001.json", {
        "keyword": "无主扩写",
        "debate_title": "",
    })
    view = tree_model.build_project_view(str(project))
    bundle = _find(view, "sec:debates").children[0]
    groups = [c for c in bundle.children if c.kind == tree_model.GROUP]
    assert any(g.label == "扩写结果 (1)" for g in groups)
    project_section = _find(view, "sec:project")
    assert any(g.label == "扩写结果 (1)" for g in project_section.children)


def test_project_section_contains_notes_pool_and_raw_files(project):
    view = tree_model.build_project_view(str(project))
    project_section = _find(view, "sec:project")
    labels = _labels(project_section)
    assert "便签" in labels
    assert "资料池" in labels
    assert any(n.endswith(".stardebate") or n.endswith(".json") for n in labels)


def test_raw_section_is_lazy(project):
    view = tree_model.build_project_view(str(project))
    raw = _find(view, "sec:raw")
    assert raw.children is None, "原始文件子树必须在展开时才扫盘"


def test_hidden_entries(project):
    assert tree_model.is_hidden_entry(".git") is True
    assert tree_model.is_hidden_entry(".gitignore") is True
    assert tree_model.is_hidden_entry("project.manifest.json") is True
    assert tree_model.is_hidden_entry(
        "project.manifest.backup.20260101_000000.zip") is True
    assert tree_model.is_hidden_entry("ai_expand_results") is False
    assert tree_model.is_hidden_entry("data_pool") is False


def test_iter_raw_children_sorts_dirs_first_and_respects_show_all(project):
    children = tree_model.iter_raw_children(str(project))
    kinds = [c.kind for c in children]
    assert kinds == sorted(kinds, key=lambda k: 0 if k == tree_model.DIR else 1)
    assert all(".git" != c.label and ".idea" != c.label for c in children)

    with_hidden = tree_model.iter_raw_children(str(project), show_all_files=True)
    labels = [c.label for c in with_hidden]
    assert ".git" in labels and ".idea" in labels


def test_directories_in_raw_tree_are_lazy(project):
    children = tree_model.iter_raw_children(str(project))
    dirs = [c for c in children if c.kind == tree_model.DIR]
    assert dirs and all(c.children is None for c in dirs)


def test_root_node_reports_counts(project):
    view = tree_model.build_project_view(str(project))
    assert view.kind == tree_model.ROOT
    assert view.label == "MyProject"
    assert "1 辩论" in view.status_text
