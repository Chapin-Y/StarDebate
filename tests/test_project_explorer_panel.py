# -*- coding: utf-8 -*-
"""项目浏览器面板的运行时契约（offscreen，真实 QTreeWidget）。

覆盖模型之外的、只能跑起来才验证得了的几条：
  1. 两列 + 状态列委托 + 状态数据写在**第 1 列**（写第 0 列委托读不到，历史 bug）；
  2. 原始文件子树惰性：展开前只有一个占位子项，展开后才扫盘且目录优先；
  3. 搜索过滤：命中自动展开、无命中切到状态页、清空后回到树；
  4. 重建后展开状态按 key 还原（不再「一保存树全塌」）。
"""

import json
import os

import pytest

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFrame, QVBoxLayout

from workers.shell.project_explorer import model as tree_model
from workers.shell.project_explorer.explorer_manager import (
    ROLE_KIND,
    ROLE_KEY,
    ROLE_LAZY,
    ROLE_MODULE,
    ProjectExplorerManager,
)
from workers.shell.project_explorer.delegate import ROLE_STATUS_KIND, ROLE_STATUS_TEXT


class _FakeConfig:
    def __init__(self):
        self.saved = {}

    def load_full_config(self):
        return dict(self.saved)

    def save_config(self, **kwargs):
        self.saved.update(kwargs)


class _FakeMW:
    def __init__(self, project_path):
        self.project_tree = None
        self.current_debate_path = os.path.join(
            project_path, "debate_20260526_131232.json")
        self._app_cfg = _FakeConfig()
        self._pinned_items = set()
        self.status_messages = []
        self.centre_stack = None

    def _update_status(self, message):
        self.status_messages.append(message)


def _write(path, payload):
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "Proj"
    root.mkdir()
    _write(root / "debate_20260526_131232.json", {
        "debate_name": "医保控费辩论",
        "pro_args": "医保控费是利大于弊",
        "created": "2026-05-26 13:12:32",
    })
    _write(root / "debate_20260526_131232_正方一辩稿.json", {"content": "x"})
    (root / ".git").mkdir()
    (root / "data_pool").mkdir()
    (root / "ai_expand_results").mkdir()
    return root


@pytest.fixture()
def explorer(qapp, project):
    mw = _FakeMW(str(project))
    mgr = ProjectExplorerManager(mw)
    container = QFrame()
    layout = QVBoxLayout(container)
    mgr.build_panel(layout)
    mgr.build_tree_from_path(str(project))
    yield mgr
    container.deleteLater()


def _find_item(tree, predicate):
    stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        if predicate(item):
            return item
        stack.extend(item.child(i) for i in range(item.childCount()))
    return None


def test_panel_builds_two_columns_with_status_delegate(explorer):
    tree = explorer.tree
    assert tree.objectName() == "projectTree"
    assert tree.columnCount() == 2
    assert tree.itemDelegateForColumn(1) is not None
    # 兼容既有引用：mw.project_tree 必须指向同一棵树
    assert explorer._mw.project_tree is tree


def test_bundle_badge_lives_in_column_one(explorer):
    tree = explorer.tree
    bundle = _find_item(tree, lambda it: it.data(0, ROLE_KIND) == tree_model.BUNDLE)
    assert bundle is not None
    # 委托只能读自己所在列，状态必须写在列 1
    assert bundle.data(1, ROLE_STATUS_KIND) == "badge"
    assert bundle.data(1, ROLE_STATUS_TEXT).endswith(f"/{tree_model.SLOT_TOTAL}")
    assert bundle.data(0, ROLE_STATUS_TEXT) is None


def test_slot_rows_carry_module_id_for_routing(explorer):
    tree = explorer.tree
    slot = _find_item(tree, lambda it: it.data(0, ROLE_MODULE) == "speech_pro")
    assert slot is not None
    assert slot.data(1, ROLE_STATUS_KIND) == "check"
    # 未生成的槽位同样在树里，且状态为 todo
    todo = _find_item(tree, lambda it: it.data(0, ROLE_MODULE) == "cross_exam")
    assert todo is not None
    assert todo.data(1, ROLE_STATUS_KIND) == "todo"


def test_raw_section_is_lazy_until_expanded(explorer):
    tree = explorer.tree
    raw = _find_item(tree, lambda it: it.data(0, ROLE_KEY) == "sec:raw")
    assert raw is not None
    assert raw.childCount() == 1, "展开前只应有一个占位子项"
    assert raw.child(0).data(0, ROLE_LAZY)

    raw.setExpanded(True)          # 触发 itemExpanded → 真正扫盘
    labels = [raw.child(i).text(0) for i in range(raw.childCount())]
    assert "data_pool" in labels
    assert ".git" not in labels, "点开头目录默认隐藏"


def test_filter_hides_non_matches_and_switches_to_status_page(explorer):
    tree = explorer.tree
    explorer.apply_filter("医保")
    bundle = _find_item(tree, lambda it: it.data(0, ROLE_KIND) == tree_model.BUNDLE)
    assert not bundle.isHidden()

    explorer.apply_filter("绝不存在的关键词")
    assert explorer._stack.currentWidget() is explorer._status_page

    explorer.apply_filter("")
    assert explorer._stack.currentWidget() is tree


def test_rebuild_restores_expanded_keys(explorer):
    tree = explorer.tree
    raw = _find_item(tree, lambda it: it.data(0, ROLE_KEY) == "sec:raw")
    raw.setExpanded(True)
    project_root = explorer._root_path

    explorer.build_tree_from_path(project_root)
    raw2 = _find_item(tree, lambda it: it.data(0, ROLE_KEY) == "sec:raw")
    assert raw2.isExpanded(), "重建后展开状态必须还原"


def test_show_all_files_reveals_dot_directories(explorer):
    explorer.set_show_all_files(True)
    tree = explorer.tree
    raw = _find_item(tree, lambda it: it.data(0, ROLE_KEY) == "sec:raw")
    raw.setExpanded(True)
    labels = [raw.child(i).text(0) for i in range(raw.childCount())]
    assert ".git" in labels
    assert explorer._mw._app_cfg.saved.get("pe_show_all_files") in (True, None)


def test_focus_search_does_not_raise(explorer):
    """Ctrl+Shift+F 曾因 focus_search 不存在而静默失败（AttributeError 被吞）。"""
    assert hasattr(explorer, "focus_search")
    explorer.focus_search()
    assert explorer.header is not None


def test_search_row_is_tall_enough_for_its_input(explorer):
    """搜索行高度必须容得下输入框的实测最小高度。

    历史 bug：main.qss 全局 `QLineEdit { padding: 6px 4px }` 让输入框 minimumSizeHint
    达到 38px，而行高写死 30px，底部被裁 → 用户看到「搜索框显示不全」。
    """
    header = explorer.header
    header._sync_search_row_height()
    edit = header.search_input
    row = header._search_row
    assert edit.height() >= edit.minimumSizeHint().height()
    assert row.height() >= edit.height(), (row.height(), edit.height())


def test_status_column_fits_root_statistics(qapp, tmp_path):
    """状态列宽必须按实测字体反推：「3 辩论 · 23 项」曾被写死的 96px 裁成「…论 · 23 项」。"""
    from PyQt5.QtGui import QFontMetrics

    root = tmp_path / "Proj3"
    root.mkdir()
    for i in range(3):
        _write(root / f"debate_2026060{i}_090000.json", {"pro_args": f"辩题{i}"})
    for i in range(20):
        (root / f"note_{i:02d}.md").write_text("x", encoding="utf-8")

    mw = _FakeMW(str(root))
    mgr = ProjectExplorerManager(mw)
    container = QFrame()
    layout = QVBoxLayout(container)
    mgr.build_panel(layout)
    mgr.build_tree_from_path(str(root))
    mgr._fit_status_column()

    root_item = mgr.tree.topLevelItem(0)
    text = str(root_item.data(1, ROLE_STATUS_TEXT) or "")
    assert "辩论" in text
    need = QFontMetrics(mgr.tree.font()).horizontalAdvance(text) + 8
    assert mgr.tree.columnWidth(1) >= need, (text, mgr.tree.columnWidth(1), need)
    container.deleteLater()
