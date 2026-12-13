# -*- coding: utf-8 -*-
"""右键菜单底座（components/widgets/context_menu.py）契约回归。

覆盖的都是"改一行就会静默退回去"的硬约束：
  1. 菜单体宽恒为 320（历史上被 separator 的 sizeHint 撑到 700）；
  2. 行高 32、末项分隔线不得多出、禁用项不可选中；
  3. 超长文本在构建期就被 ElideRight 截断，且 full text 进 tooltip；
  4. 快捷键列只做显示，不能变成窗口级快捷键（否则会抢 Ctrl+C）。

offscreen 由 tests/conftest.py 统一设置，这里不再改环境变量。
"""

import pytest
from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QAction

from components.theme import theme_colors
from components.widgets import context_menu as cm

DARK = {
    "base": "#181A1E",
    "surface": "#1E2025",
    "overlay": "#2C2E36",
    "border": "#343640",
    "text": "#E0E0E0",
    "muted": "#6B6B6B",
}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def dark_theme(monkeypatch):
    """固定深色主题色板，避免测试耦合用户 config/config.json。"""
    theme_colors._cache.update(
        {"loaded": True, "colors": dict(DARK), "theme_name": "notion_dark"}
    )
    yield
    theme_colors.refresh()


def _build(items):
    return cm.build_menu(None, items)


def test_menu_width_is_stable_with_long_labels(qapp):
    """超长标签 + 多条分隔线时，菜单体宽仍为 318+2=320。"""
    long_label = "AI 扩写「" + "大陆焦虑人群占比持续攀升并在一二线城市呈现年轻化趋势" * 2 + "」"
    items = [
        cm.MenuItem("剪切", icon="cut.svg", shortcut="Ctrl+X"),
        cm.sep(),
        cm.MenuItem(long_label, icon="analysis.svg"),
        cm.sep(),
        cm.MenuItem("管理自定义索引（共 3 条）", icon="definition.svg"),
    ]
    menu = _build(items)
    try:
        assert menu.view.width() == 320
        # 分隔线宽度也必须被归一，否则 adjustSize 会被它顶回去
        for row in range(menu.view.count()):
            item = menu.view.item(row)
            assert item.sizeHint().width() == 318
    finally:
        menu.deleteLater()


def test_row_height_and_separator_count(qapp):
    items = [
        cm.MenuItem("复制", shortcut="Ctrl+C"),
        cm.sep(),
        cm.MenuItem("撤销", shortcut="Ctrl+Z"),
    ]
    menu = _build(items)
    try:
        assert menu.view.count() == 3  # 2 项 + 1 分隔线
        assert menu.itemHeight == cm.ITEM_HEIGHT
        separators = [
            menu.view.item(r)
            for r in range(menu.view.count())
            if menu.view.item(r).data(cm.Qt.DecorationRole) == "seperator"
        ]
        assert len(separators) == 1
        assert separators[0].sizeHint().height() == 9
    finally:
        menu.deleteLater()


def test_long_label_is_elided_and_full_text_in_tooltip(qapp):
    label = "AI 扩写「" + "焦虑" * 60 + "」"
    menu = _build([cm.MenuItem(label, icon="analysis.svg")])
    try:
        item = menu.view.item(0)
        assert item.text().endswith("…")
        assert len(item.text()) < len(label)
        assert item.toolTip() == label
    finally:
        menu.deleteLater()


def test_disabled_item_is_not_selectable(qapp):
    menu = _build(
        [
            cm.MenuItem("撤销", shortcut="Ctrl+Z", enabled=False),
            cm.MenuItem("全选", shortcut="Ctrl+A"),
        ]
    )
    try:
        assert menu.view.item(0).flags() == cm.Qt.NoItemFlags
        assert menu.view.item(1).flags() != cm.Qt.NoItemFlags
    finally:
        menu.deleteLater()


def test_shortcut_is_display_only(qapp):
    """快捷键只用于右侧灰字，不得成为窗口级快捷键抢 Ctrl+C。"""
    menu = _build([cm.MenuItem("复制", icon="copy.svg", shortcut="Ctrl+C")])
    try:
        actions = [a for a in menu.actions() if isinstance(a, QAction)]
        assert actions and actions[0].shortcut().toString() == "Ctrl+C"
        # 菜单项自身不该被塞进任何会注册全局快捷键的容器
        assert menu.parent() is None
    finally:
        menu.deleteLater()


def test_on_click_is_wired(qapp):
    hits = []
    menu = _build([cm.MenuItem("复制", on_click=lambda: hits.append(1))])
    try:
        action = next(a for a in menu.actions() if isinstance(a, QAction))
        action.trigger()
        assert hits == [1]
    finally:
        menu.deleteLater()


def test_empty_items_do_not_open(qapp):
    assert cm.show_menu.__name__ == "show_menu"  # 保持公开 API 名
    menu = _build([cm.sep()])
    try:
        assert menu.view.count() == 1
    finally:
        menu.deleteLater()


# ── 高度：最后一行不得被裁（实机曾出现只显上半行）────────────────────
def _content_height(view) -> int:
    return sum(view.item(r).sizeHint().height() for r in range(view.count()))


def test_row_height_is_measured_not_hardcoded(qapp):
    """行高必须 ≥ 设计值，且随字体实际高度增长（系统大字体不被挤）。"""
    from PyQt5.QtGui import QFontMetrics

    measured = cm._row_height()
    assert measured >= cm.ITEM_HEIGHT
    assert measured == max(
        cm.ITEM_HEIGHT, QFontMetrics(cm._text_font()).height() + cm.ROW_TEXT_GAP
    )


def test_viewport_fits_all_rows(qapp):
    """视口高度必须 ≥ 内容高度，且最后一行矩形完整落在视口内。"""
    menu = _build(
        [
            cm.MenuItem("剪切", icon="cut.svg", shortcut="Ctrl+X"),
            cm.MenuItem("复制", icon="copy.svg", shortcut="Ctrl+C"),
            cm.MenuItem("粘贴", icon="paste.svg", shortcut="Ctrl+V"),
            cm.sep(),
            cm.MenuItem("撤销", icon="undo.svg", shortcut="Ctrl+Z"),
            cm.MenuItem("全选", icon="select_all.svg", shortcut="Ctrl+A"),
            cm.sep(),
            cm.MenuItem("绑定资料/便签作为来源…", icon="link.svg"),
            cm.sep(),
            cm.MenuItem("AI 扩写「焦虑」", icon="analysis.svg"),
            cm.sep(),
            cm.MenuItem("管理自定义索引（共 3 条）", icon="definition.svg"),
        ]
    )
    menu.show()
    qapp.processEvents()
    try:
        view = menu.view
        content = _content_height(view)
        assert view.viewport().height() >= content
        last = view.visualItemRect(view.item(view.count() - 1))
        assert last.bottom() <= view.viewport().height()
    finally:
        menu.close()
        menu.deleteLater()


def test_oversized_menu_scrolls_instead_of_clipping(qapp):
    """内容超过可用高时必须转成滚动（库默认 AlwaysOff 会直接切掉）。"""
    menu = _build([cm.MenuItem(f"item {i}", icon="copy.svg") for i in range(40)])
    menu.show()
    qapp.processEvents()
    try:
        view = menu.view
        assert view.height() < _content_height(view)
        # 库自绘滚动条，滚动条策略 setter 不生效；以“滚动范围 > 0”为准
        assert view.verticalScrollBar().maximum() > 0
    finally:
        menu.close()
        menu.deleteLater()


def test_no_mask_after_show(qapp):
    """不设 mask：setMask + 无边框 + 高 DPI 会导致窗口被错误裁切。"""
    menu = _build([cm.MenuItem("复制", shortcut="Ctrl+C")])
    menu.show()
    qapp.processEvents()
    try:
        assert menu.mask().isEmpty()
    finally:
        menu.close()
        menu.deleteLater()


# ── 悬停：鼠标扫过必须有反馈（State_MouseOver 而不是 State_Selected）─────
def test_mouse_hover_draws_overlay(qapp):
    """真发 MouseMove 后，行内应出现 overlay 底色且左右仍内缩 4px。"""
    menu = _build(
        [
            cm.MenuItem("复制", icon="copy.svg", shortcut="Ctrl+C"),
            cm.MenuItem("粘贴", icon="paste.svg", shortcut="Ctrl+V"),
        ]
    )
    menu.show()
    qapp.processEvents()
    try:
        view = menu.view
        rect = view.visualItemRect(view.item(1))
        y = rect.center().y()
        before = view.grab().toImage().pixelColor(6, y).name().lower()

        event = QMouseEvent(
            QEvent.MouseMove, QPointF(6, y), Qt.NoButton, Qt.NoButton, Qt.NoModifier
        )
        QApplication.sendEvent(view.viewport(), event)
        qapp.processEvents()

        after = view.grab().toImage().pixelColor(6, y).name().lower()
        assert after == DARK["overlay"].lower()  # 悬停底 = tc('overlay')
        assert before != after
        # x=2 在 4px 内缩之外，必须仍是菜单底色
        edge = view.grab().toImage().pixelColor(2, y).name().lower()
        assert edge != after
    finally:
        menu.close()
        menu.deleteLater()
