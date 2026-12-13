# -*- coding: utf-8 -*-
"""稿纸流交互回归：标题行驱动大纲、作用域字数、段落 diff、自动保存、提示条。

全部使用真实 SpeechEditorManager + SpeechEditor（Qt 离屏），
只打桩弹窗，不复刻业务逻辑。
"""

import json

import pytest

pytestmark = pytest.mark.qt

SAMPLE = (
    "# 开篇立论\n\n主席、评委，大家好。\n\n今天我方认为举证责任应由主张者承担。\n\n"
    "# 定义阐释\n\n所谓举证责任，指提出主张的一方需提供依据。\n\n"
    "## 核心争议\n\n归属问题是第一个分水岭。\n\n"
    "# 结语\n\n综上，谢谢各位。"
)


@pytest.fixture()
def mgr(qapp, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QStackedWidget

    from components.dialogs.popup_dialog import CustomDialog
    from tests.harness.speech_record import FakeMainWindow
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    for name in ("information", "warning", "error", "question"):
        monkeypatch.setattr(CustomDialog, name, staticmethod(lambda *a, **k: "yes"))

    mw = FakeMainWindow(debate_path=str(tmp_path / "debate_20260101_010101.json"))
    manager = SpeechEditorManager(mw, QStackedWidget())
    manager.build_ui()
    return manager


def _set_text(mgr, text):
    mgr._editor.setPlainText(text)
    mgr._editor.refresh_outline()
    mgr._on_outline_changed()


def test_heading_lines_drive_outline_and_model(mgr):
    _set_text(mgr, SAMPLE)
    outline = mgr._editor.outline()
    assert [s.number for s in outline.sections] == ["01", "02", "02.1", "03"]
    assert [p["id"] for p in mgr.get_paragraphs("pro")] == [
        "开篇立论", "定义阐释", "核心争议", "结语"
    ]


def test_hidden_marks_do_not_touch_document(mgr):
    _set_text(mgr, SAMPLE)
    assert mgr._editor.toPlainText() == SAMPLE
    assert "#" in mgr._editor.toPlainText()
    # 出口净化留给导出 / 复制 / AI 投喂
    assert "#" not in mgr._editor.scope_text("整篇")


def test_scope_chars_whole_section_selection(mgr):
    _set_text(mgr, SAMPLE)
    total = mgr._editor.section_scope_chars("整篇")
    section_chars = mgr._editor.section_scope_chars("本节")
    assert total > section_chars > 0

    start = SAMPLE.index("开篇立论")
    cursor = mgr._editor.textCursor()
    cursor.setPosition(start)
    cursor.setPosition(start + 4, cursor.KeepAnchor)
    mgr._editor.setTextCursor(cursor)
    assert mgr._editor.textCursor().selectedText() == "开篇立论"
    assert mgr._editor.section_scope_chars("选中") == len("开篇立论")
    mgr._on_scope_changed("选中")
    assert "本次约 4 字" == mgr._lbl_scope.text()


def test_read_speech_paragraph_returns_body_only(mgr):
    _set_text(mgr, SAMPLE)
    body = mgr.read_speech_paragraph("定义阐释")
    assert "所谓举证责任" in body
    assert "#" not in body
    assert mgr.read_speech_paragraph("不存在") == ""


def test_paragraph_context_is_outline_not_fulltext(mgr):
    _set_text(mgr, SAMPLE)
    ctx = mgr.get_paragraph_context_text("pro")
    assert "[开篇立论]" in ctx
    assert "主席、评委，大家好。" not in ctx


def test_apply_diff_keeps_headings_and_other_sections(mgr):
    _set_text(mgr, SAMPLE)
    new_text = mgr.apply_paragraph_diff("pro", "定义阐释", ["改写后的定义段。"])
    assert "# 定义阐释" in new_text
    assert "改写后的定义段。" in new_text
    assert "# 开篇立论" in new_text and "# 结语" in new_text
    assert "归属问题是第一个分水岭。" in new_text
    assert "#" in mgr._editor.toPlainText()


def test_autosave_writes_v2_record_without_dialog(mgr, tmp_path):
    _set_text(mgr, SAMPLE)
    path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    mgr._on_autosave_timeout()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 2
    assert "paragraphs" not in saved
    assert saved["content"] == SAMPLE
    assert mgr._chip_save.property("state") == "saved"


def test_notice_bar_appears_only_without_headings(mgr):
    _set_text(mgr, "第一段正文\n\n第二段正文")
    assert mgr._notice_bar.isVisible() is False or mgr._notice_bar.isHidden() is False
    mgr._refresh_notice_bar()
    assert mgr._notice_bar.isHidden() is False
    assert "未加标题" in mgr._notice_label.text()

    _set_text(mgr, SAMPLE)
    mgr._refresh_notice_bar()
    assert mgr._notice_bar.isHidden() is True


def test_apply_blank_line_titles_writes_headings(mgr):
    _set_text(mgr, "甲段内容\n\n乙段内容")
    mgr._apply_blank_line_titles()
    text = mgr._editor.toPlainText()
    assert "# 段落1" in text and "# 段落2" in text
    assert mgr._notice_bar.isHidden() is True


def test_move_current_section_reorders(mgr):
    _set_text(mgr, SAMPLE)
    cursor = mgr._editor.textCursor()
    cursor.setPosition(SAMPLE.index("# 定义阐释"))
    mgr._editor.setTextCursor(cursor)
    assert mgr._editor.move_current_section(1) is True
    text = mgr._editor.toPlainText()
    assert text.index("# 核心争议") < text.index("# 定义阐释")


def test_goto_section_selects_heading_line(mgr):
    _set_text(mgr, SAMPLE)
    mgr._editor.goto_section("结语")
    cursor = mgr._editor.textCursor()
    assert cursor.selectedText().startswith("# 结语")


def test_find_bar_counts_hits(mgr):
    _set_text(mgr, SAMPLE)
    mgr._toggle_find_bar(True)
    mgr._find_input.setText("举证责任")
    mgr._on_find_text_changed()
    # 默认勾选「仅本节」，光标在第 0 位 → 只在开篇立论里命中 1 处
    assert mgr._lbl_find_count.text().endswith("/1")
    mgr._find_step(forward=True)
    assert mgr._editor.textCursor().selectedText() == "举证责任"

    # 取消「仅本节」→ 全文命中 2 处
    mgr._chk_find_scope.setChecked(False)
    mgr._on_find_text_changed()
    assert mgr._lbl_find_count.text().endswith("/2")


def test_structure_tree_renders_readonly_outline(qapp):
    """左栏结构树退化为只读大纲：节点来自正文标题行，点击回调带中文 id。"""
    from PyQt5.QtCore import Qt

    from workers.ai.structure.structure_manager import StructureTreeManager
    from workers.authoring.speech_editor.outline import parse_outline

    manager = StructureTreeManager()
    manager.build_ui()

    jumps = []
    manager.set_outline_jump_handler(jumps.append)
    manager.set_outline_provider(lambda side: parse_outline(SAMPLE))
    manager.refresh_from_outline(parse_outline(SAMPLE))

    tree = manager.structure_tree
    root = tree.topLevelItem(0)
    names = [root.child(i).text(0) for i in range(root.childCount())]
    assert names == ["开篇立论", "定义阐释", "结语"]
    # 二级节点挂在「定义阐释」下
    nested = root.child(1)
    assert nested.childCount() == 1
    assert nested.child(0).text(0) == "核心争议"
    assert nested.child(0).text(1).endswith("字")

    # 只读模式：旧编辑能力与 legacy 数据链路必须彻底消失
    for legacy in (
        "btn_add_root_section", "btn_ai_structure", "btn_struct_expand",
        "btn_struct_collapse", "load_data", "load_legacy_data", "save_data",
        "get_leaf_slugs", "_get_data", "_on_context_menu", "_on_ai_analyze",
    ):
        assert not hasattr(manager, legacy), f"结构树仍在暴露已下线的 {legacy}"
    assert manager.structure_tree.contextMenuPolicy() != Qt.CustomContextMenu

    manager._on_item_clicked(root.child(0), 0)
    assert jumps == ["开篇立论"]


def test_outline_collapse_state_survives_refresh(qapp):
    """E1：大纲折叠态按侧记忆，正文重新推送大纲后不丢；折叠全部必须保留 root。"""
    from workers.ai.structure.structure_manager import StructureTreeManager
    from workers.authoring.speech_editor.outline import parse_outline

    manager = StructureTreeManager()
    manager.build_ui()
    jumps = []
    manager.set_outline_jump_handler(jumps.append)
    manager.set_outline_provider(lambda side: parse_outline(SAMPLE))
    manager.refresh_from_outline(parse_outline(SAMPLE))

    tree = manager.structure_tree
    root = tree.topLevelItem(0)
    assert root.child(1).isExpanded() is True

    # 手动折叠「定义阐释」→ 记进当前侧
    root.child(1).setExpanded(False)
    assert "定义阐释" in manager._collapsed_set("pro")

    # 正文编辑会重新推送大纲（节点全部重建），折叠态必须原样带回
    manager.refresh_from_outline(parse_outline(SAMPLE))
    root = tree.topLevelItem(0)
    assert root.child(1).isExpanded() is False
    assert root.child(0).isExpanded() is True

    # 折叠不影响跳转：子节点仍按中文 id 回调
    manager._on_item_clicked(root.child(1).child(0), 0)
    assert jumps == ["核心争议"]

    # 折叠全部只折一级章节，root 留着，否则面板只剩一行标题
    manager._collapse_all()
    root = tree.topLevelItem(0)
    assert root.isExpanded() is True
    folded = [root.child(i).isExpanded() for i in range(root.childCount())]
    assert folded == [False, False, False]

    manager.refresh_from_outline(parse_outline(SAMPLE))
    root = tree.topLevelItem(0)
    folded = [root.child(i).isExpanded() for i in range(root.childCount())]
    assert folded == [False, False, False]

    # 正反两侧各记各的，不串
    manager._switch_side("con")
    root = tree.topLevelItem(0)
    assert root.child(1).isExpanded() is True
    manager._switch_side("pro")
    root = tree.topLevelItem(0)
    assert root.child(1).isExpanded() is False

    # 展开全部连记忆一起清
    manager._expand_all()
    root = tree.topLevelItem(0)
    assert all(root.child(i).isExpanded() for i in range(root.childCount()))
    assert manager._collapsed_set("pro") == set()


def _layout_format_at(block, index):
    """取 QSyntaxHighlighter 追加在 block 布局上的字符格式。"""
    for rng in block.layout().formats():
        if rng.start <= index < rng.start + rng.length:
            return rng.format
    return None


def test_heading_format_covers_last_char(mgr):
    """回归：标题染色起点少算一个空格，导致每行标题最后一个字变白。"""
    _set_text(mgr, SAMPLE)
    doc = mgr._editor.document()
    checked = 0
    block = doc.begin()
    while block.isValid():
        text = block.text()
        if not text.startswith("#"):
            block = block.next()
            continue
        first = _layout_format_at(block, text.index(" ") + 1)
        last = _layout_format_at(block, len(text) - 1)
        assert first is not None and last is not None, f"标题未被染色：{text}"
        expect_size = 15.0 if text.startswith("# ") else 12.5
        assert last.fontPointSize() == first.fontPointSize() == expect_size
        assert last.foreground().color().name() == first.foreground().color().name()
        checked += 1
        block = block.next()
    assert checked == 4


def test_page_fills_central_area(mgr, qapp):
    """内容区必须铺满中央区（用户明确要求，不做限宽居中）。"""
    page = mgr._centre_stack.widget(mgr._centre_stack.count() - 1)
    for size in ((920, 760), (1320, 1000), (1920, 1080)):
        page.setFixedSize(*size)
        page.grab()  # 离屏下强制走一次完整排版
        qapp.processEvents()
        # 页面左右内边距各 16
        assert mgr._editor.width() == size[0] - 32, size


def test_no_control_text_is_clipped(mgr, qapp):
    """回归：写死像素宽度的按钮在 QSS 11pt 字体下会把文字直接裁掉。"""
    from PyQt5.QtGui import QFontMetrics

    from components.widgets.star_button import StarButton

    page = mgr._centre_stack.widget(mgr._centre_stack.count() - 1)
    page.setFixedSize(1320, 1000)
    page.grab()
    qapp.processEvents()
    mgr._refit_controls()

    checked = 0
    for btn in page.findChildren(StarButton):
        text = btn.text()
        if not text:
            continue
        label = btn._text_label
        fm = QFontMetrics(label.font())
        need = fm.horizontalAdvance(text)
        if btn._icon_pixmap is not None:
            need += btn._icon_size + 4
        assert btn.width() >= need, (
            f"{text} 被裁：按钮宽 {btn.width()} < 文字所需 {need}"
        )
        assert btn.height() >= fm.height(), f"{text} 竖向被裁"
        checked += 1
    assert checked >= 8


def test_back_button_has_no_text_arrow(mgr):
    """导航箭头只保留 SVG icon，文字里不再带「←」。"""
    assert mgr.btn_back_to_detail.text() == "返回辩论详情"
    assert not mgr.btn_back_to_detail.icon().isNull()


def test_cursor_stays_put_after_typing_in_middle(mgr, qtbot):
    """回归：在中间输入后光标被自动扔到文档末尾。

    根因：TextEditCommandMerger 的 500ms 合并定时器到点后 push()，
    而 QUndoStack.push() 会立刻调用 redo()，旧实现在 redo 里无条件
    setPlainText(new_text) + movePosition(End)。
    """
    _set_text(mgr, SAMPLE)
    editor = mgr._editor
    qtbot.wait(700)  # 让载入阶段的变更先入栈

    cursor = editor.textCursor()
    cursor.setPosition(len(SAMPLE) // 2)
    editor.setTextCursor(cursor)
    cursor = editor.textCursor()
    cursor.insertText("字")
    pos = editor.textCursor().position()
    typed = editor.toPlainText()
    assert pos != len(typed)

    qtbot.wait(900)  # 越过 500ms 合并窗口
    assert editor.toPlainText() == typed
    assert editor.textCursor().position() == pos, "光标被合并定时器扔到了别处"

    # 撤销 / 重做仍然有效（push 时跳过首次 redo 不应影响它们）
    mgr._undo_stack.undo()
    assert editor.toPlainText() == SAMPLE
    mgr._undo_stack.redo()
    assert editor.toPlainText() == typed


def test_gutter_numbers_survive_signal_blocked_load(mgr, qapp):
    """回归：载入时 blockSignals 屏蔽了 textChanged，首帧左槽序号整个不画。

    根因：程序化写入后 outline 落后于文档，而 paint_gutter 直接读 outline。
    现在 paint 里按 document().revision() 兜底重建一次。
    """
    editor = mgr._editor
    editor.blockSignals(True)
    editor.setPlainText(SAMPLE)
    editor.blockSignals(False)
    # 故意不调 refresh_outline，模拟首帧最坏情况
    assert editor._outline_revision != editor.document().revision()

    editor.resize(900, 520)
    editor.show()
    qapp.processEvents()
    editor._gutter.repaint()
    # 离屏 / 未曝光时 repaint 不一定派发 paintEvent，直接走一次绘制入口
    if not editor._outline.sections:
        from PyQt5.QtCore import QRect
        from PyQt5.QtGui import QPaintEvent

        editor.paint_gutter(QPaintEvent(QRect(0, 0, editor.gutter_width(), 400)))

    assert [s.number for s in editor._outline.sections] == ["01", "02", "02.1", "03"]
    assert editor._outline_revision == editor.document().revision()


def test_gutter_number_never_underlaps_current_bar():
    """回归：当前段落竖条曾直接压在序号右端（序号像被一道竖线切开）。"""
    from workers.authoring.speech_editor.speech_editor_widget import (
        GUTTER_BAR_OFFSET, GUTTER_NUMBER_RIGHT,
    )

    # 竖条左缘 = gutter_w - BAR_OFFSET；序号右缘 = gutter_w - NUMBER_RIGHT
    assert GUTTER_NUMBER_RIGHT - GUTTER_BAR_OFFSET >= 4, "序号右缘必须比竖条左缘靠左"

