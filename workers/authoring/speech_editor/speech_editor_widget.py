# -*- coding: utf-8 -*-
"""一辩稿「稿纸流」编辑器控件

组成：
- ``SpeechHighlighter``  —— QSyntaxHighlighter：节标题分层、``#`` 标记隐去、
  索引词标记、专注模式降对比。**不再**用 ``mergeCharFormat`` 改文档，
  从根上消除「格式写入 → textChanged → 再排版」的递归风险。
- ``_SectionGutter``     —— 40px 左槽：节序号（01 / 02.1）、当前段落 2px 竖条、
  段落锚点（hover 才显示）。无行号（稿纸流已取消行号槽）。
- ``SpeechEditor``       —— QPlainTextEdit 子类：行高 1.8 / 段后 16px / 节上留白 28px、
  大纲缓存、整节移动、索引悬停。
"""

import os
import re

from PyQt5.QtWidgets import QWidget, QPlainTextEdit
from PyQt5.QtCore import Qt, QRect, QEvent, QSize, pyqtSignal, QTimer, QPoint
from PyQt5.QtGui import (
    QFont, QFontInfo, QFontMetrics, QColor, QPainter, QTextCharFormat, QTextCursor,
    QPixmap, QSyntaxHighlighter, QTextBlockFormat, QBrush,
)
from components.theme.theme_colors import tc

from .outline import (
    HEADING_RE, count_chars, format_duration, move_section, parse_outline,
)

# ── 版式常量（与设计稿 稿纸流 1:1 对齐）──
GUTTER_WIDTH = 40          # 左侧序号槽的**最小**宽度，实际宽度按实测字体反推
GUTTER_NUMBER_PT = 9.5     # 序号字号：原 8.5pt 在全局 11pt 体系里小到看不清
# 槽内三个元素从右到左：竖条（2px）/ 序号右缘 / hover 锚点。
# ⚠️ 序号右缘必须比竖条左缘靠左至少 4px，否则光标停在标题行时
# 竖条会直接压在序号右端（表现为序号被一道竖线切开）。
GUTTER_BAR_OFFSET = 8      # 当前段落竖条左缘距槽右边的偏移（占 2px）
GUTTER_NUMBER_RIGHT = 14   # 序号右缘距槽右边的留白（比竖条左缘靠左 6px）
GUTTER_ANCHOR_OFFSET = 24  # hover 锚点（10×10）左缘距槽右边的偏移
GUTTER_WIDEST_SAMPLE = "00.0"  # 序号最宽形态（两位节号 + 小节号）
LINE_HEIGHT_PCT = 180      # 正文行高 1.8
HEADING_LINE_PCT = 135     # 节标题行高 1.35
HEADING_TOP_MARGIN = 28    # 节间留白
HEADING_BOTTOM_MARGIN = 10
PARA_BOTTOM_MARGIN = 16    # 段后 16px

# 行距三档（设置页「正文字间距」）：(行高百分比, 段后像素)
LINE_HEIGHT_PRESETS = {
    "紧凑": (150, 12),
    "标准": (180, 16),
    "宽松": (200, 20),
}
READING_FONT_STACK = (
    "Source Han Sans SC", "Noto Sans CJK SC", "PingFang SC",
    "Microsoft YaHei", "HarmonyOS Sans SC",
)

_ICON_PIXMAP_CACHE: dict = {}
_ICON_SIZE = 14


def _load_icon_svg(svg_path: str) -> QPixmap | None:
    """加载 SVG 并渲染为 QPixmap（带缓存，跟随主题色）。"""
    if svg_path in _ICON_PIXMAP_CACHE:
        return _ICON_PIXMAP_CACHE[svg_path]
    if not os.path.isfile(svg_path):
        return None
    try:
        from components.graphics.svg_renderer import SvgRenderer
        pixmap = SvgRenderer.render(svg_path, _ICON_SIZE, mode="mono", color=tc("accent_yellow"))
        if pixmap and not pixmap.isNull():
            _ICON_PIXMAP_CACHE[svg_path] = pixmap
            return pixmap
    except Exception:
        pass
    return None


def _wrap_tooltip_text(text: str, chars_per_line: int = 20) -> str:
    """将纯文本按固定字数强制换行，保留已有的 \\n 换行。"""
    if not text:
        return text
    if text.strip().startswith("<html") or text.strip().startswith("<!DOCTYPE"):
        return text
    lines = text.split("\n")
    wrapped_lines = []
    for line in lines:
        if len(line) <= chars_per_line:
            wrapped_lines.append(line)
        else:
            for i in range(0, len(line), chars_per_line):
                wrapped_lines.append(line[i:i + chars_per_line])
    return "\n".join(wrapped_lines)


def _blend(fg: QColor, bg: QColor, ratio: float) -> QColor:
    """把 fg 往 bg 混合，ratio=0 保持 fg，ratio=1 完全等于 bg。"""
    r = int(fg.red() * (1 - ratio) + bg.red() * ratio)
    g = int(fg.green() * (1 - ratio) + bg.green() * ratio)
    b = int(fg.blue() * (1 - ratio) + bg.blue() * ratio)
    return QColor(r, g, b)


class SpeechHighlighter(QSyntaxHighlighter):
    """节标题 / 标记隐去 / 索引词 / 专注模式降对比。"""

    def __init__(self, document):
        super().__init__(document)
        self._terms: dict = {}
        self._focus_range: tuple = (-1, -1)
        self._hide_marks = True
        self._colors: dict = {}
        self._busy = False
        self.refresh_colors()

    # ── 配置入口 ──
    def refresh_colors(self):
        self._colors = {
            "base": QColor(tc("base")),
            "text": QColor(tc("text")),
            "subtext": QColor(tc("subtext")),
            "accent": QColor(tc("accent")),
            "accent_yellow": QColor(tc("accent_yellow")),
            "border": QColor(tc("border")),
        }

    def _rehighlight(self):
        """带忙碌标记的重跑高亮，避免回流到 textChanged。"""
        self._busy = True
        try:
            self.rehighlight()
        finally:
            self._busy = False

    def set_terms(self, terms: dict):
        self._terms = dict(terms or {})
        self._rehighlight()

    def set_focus_range(self, start: int, end: int):
        if (start, end) != self._focus_range:
            self._focus_range = (start, end)
            self._rehighlight()

    def set_hide_marks(self, hide: bool):
        if bool(hide) != self._hide_marks:
            self._hide_marks = bool(hide)
            self._rehighlight()

    # ── 逐行高亮 ──
    def highlightBlock(self, text):  # noqa: N802 - Qt API
        if not self._colors:
            self.refresh_colors()
        block_pos = self.currentBlock().position()

        heading = HEADING_RE.match(text)
        if heading:
            body = heading.group(2)
            # 不能用 len(group(1)) 当作正文起点：`# ` 除了井号还有至少一个空格，
            # 旧写法从空格开始数 len(body)，每行都会少染色最后一个字（表现为末尾字变白）。
            # 直接定位标题文字在行内的真实起点。
            label_start = text.find(body)
            if label_start < 0:
                label_start = len(heading.group(1))
            fmt = QTextCharFormat()
            if heading.group(1) == "#":
                fmt.setFontPointSize(15)
                fmt.setForeground(self._colors["accent"])
            else:
                fmt.setFontPointSize(12.5)
                fmt.setForeground(self._colors["text"])
            fmt.setFontWeight(QFont.Bold)
            self.setFormat(label_start, len(body), fmt)
            if self._hide_marks and label_start:
                hidden = QTextCharFormat()
                hidden.setForeground(self._colors["base"])
                hidden.setFontPointSize(11.5)
                self.setFormat(0, label_start, hidden)
            # 节标题不受专注模式影响
            return

        # 专注模式：非当前节的正文降对比
        if self._focus_range[0] >= 0:
            start, end = self._focus_range
            if not (start <= block_pos < end):
                dim = QTextCharFormat()
                dim.setForeground(_blend(self._colors["text"], self._colors["base"], 0.58))
                self.setFormat(0, len(text), dim)

        # 索引词：淡黄底 + 黄字 + 点状下划线
        if not self._terms or not text:
            return
        for term in self._terms:
            if not term:
                continue
            start = text.find(term)
            while start != -1:
                fmt = QTextCharFormat()
                fmt.setForeground(self._colors["accent_yellow"])
                bg = QColor(self._colors["accent_yellow"])
                bg.setAlphaF(0.15)
                fmt.setBackground(QBrush(bg))
                fmt.setUnderlineStyle(QTextCharFormat.DotLine)
                fmt.setUnderlineColor(self._colors["accent_yellow"])
                self.setFormat(start, len(term), fmt)
                start = text.find(term, start + len(term))


class _SectionGutter(QWidget):
    """左槽：节序号 + 当前段落竖条 + 段落锚点（宽度随实测字号伸缩）。"""

    def __init__(self, editor):
        super().__init__(editor)
        self._editor = editor
        self.setObjectName("speechGutter")
        self.setAttribute(Qt.WA_StyledBackground, True)

    def sizeHint(self):  # noqa: N802 - Qt API
        return QSize(self._editor.gutter_width(), 0)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        self._editor.paint_gutter(event)


def _gutter_number_font():
    """槽内序号字体（绘制与量宽必须共用同一个，否则槽宽会对不上）。

    字体族与主界面一致（main.qss 的 "HarmonyOS Sans SC"）：原先用 Cascadia Code
    等宽字体，与同页的 chip / 按钮 / 正文混在一起像两个系统。序号仍保留字间距，
    且槽宽按实测宽度反推，换比例字体也不会裁字。
    """
    num_font = QFont("HarmonyOS Sans SC")
    if QFontInfo(num_font).family() != "HarmonyOS Sans SC":
        num_font = QFont("Microsoft YaHei")
    num_font.setPointSizeF(GUTTER_NUMBER_PT)
    num_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
    return num_font


class SpeechEditor(QPlainTextEdit):
    """稿纸流编辑器：序号槽 + 节标题分层 + 行高 1.8 + 索引悬停。"""

    hover_requested = pyqtSignal(str, int, int)   # term, start_pos, end_pos
    hide_hover_requested = pyqtSignal()
    outline_changed = pyqtSignal()                # 节结构变化（标题行增删改/移动）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gutter = _SectionGutter(self)
        self._bound_terms_cache: list = []
        # outline 与文档的同步标记：程序化写入（载入 / 撤销 / blockSignals 期间）
        # 不会触发 textChanged，paint_gutter 靠它兜底重建一次大纲。
        self._outline_revision = None
        # 槽宽按最宽序号的实测宽度反推（不写死 px）：高 DPI 下 9.5pt 序号比
        # 96dpi 宽近一半，写死 40px 会把「02.1」直接裁掉。
        num_metrics = QFontMetrics(_gutter_number_font(), self)
        self._gutter_width = max(
            GUTTER_WIDTH,
            num_metrics.horizontalAdvance(GUTTER_WIDEST_SAMPLE) + GUTTER_NUMBER_RIGHT + 4,
        )
        self._outline = parse_outline("")
        self._focus_mode = False
        self._hover_block = -1
        self._layout_guard = False
        self._chars_per_minute = 250
        self._line_pct, self._para_margin = LINE_HEIGHT_PRESETS["标准"]

        # 鼠标悬停（索引词悬浮卡）
        self._hover_timer: QTimer | None = None
        self._hover_term_pos: tuple | None = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

        # 索引词图标（保留给 gutter 右侧提示，不再覆盖正文）
        from components.resources.res_path import get_resource_root
        self._icon_pixmap = _load_icon_svg(
            os.path.join(get_resource_root(), "icon", "index", "has_material.svg")
        )

        self._highlighter = SpeechHighlighter(self.document())

        # 排版防抖定时器：必须先于任何信号连接创建，
        # 否则 setFont / setPlaceholderText 触发的 textChanged 会访问不存在的定时器。
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(120)
        self._relayout_timer.timeout.connect(self._relayout_blocks)

        # 阅读字体
        font = QFont()
        family = QFontInfo(font).family()
        for candidate in READING_FONT_STACK:
            probe = QFont(candidate)
            if QFontInfo(probe).family() == candidate:
                font = probe
                break
        font.setPointSizeF(11.5)
        self.setFont(font)
        self.document().setDefaultFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(' ') * 4)

        self.blockCountChanged.connect(self._relayout_blocks)
        self.updateRequest.connect(self._on_update_request)
        self.cursorPositionChanged.connect(self._on_cursor_moved)
        self.textChanged.connect(self._on_text_changed)

        self.setViewportMargins(self._gutter_width, 0, self._gutter_width, 0)
        self._relayout_blocks()

    # ── 对外配置 ──────────────────────────────────────────

    def set_chars_per_minute(self, cpm: int):
        self._chars_per_minute = int(cpm) if cpm else 250
        self.outline_changed.emit()

    def set_line_height_preset(self, preset: str):
        """行距档位：紧凑 / 标准 / 宽松（同步段后间距）。"""
        pct, margin = LINE_HEIGHT_PRESETS.get(preset, LINE_HEIGHT_PRESETS["标准"])
        if (pct, margin) == (self._line_pct, self._para_margin):
            return
        self._line_pct, self._para_margin = pct, margin
        self._relayout_blocks()

    @property
    def chars_per_minute(self) -> int:
        return self._chars_per_minute

    def set_glossary_terms(self, terms: dict):
        self._highlighter.set_terms(terms)
        self._gutter.update()

    def set_bound_terms_cache(self, terms: list):
        """兼容旧接口：术语位置缓存（仅用于 hover 命中判断）。"""
        self._bound_terms_cache = list(terms or [])
        self._gutter.update()

    def set_focus_mode(self, enabled: bool):
        self._focus_mode = bool(enabled)
        self._apply_focus_range()

    def is_focus_mode(self) -> bool:
        return self._focus_mode

    def set_hide_marks(self, hide: bool):
        self._highlighter.set_hide_marks(hide)

    def refresh_theme(self):
        self._highlighter.refresh_colors()
        self._highlighter.rehighlight()
        self._relayout_blocks()
        self._gutter.update()

    # ── 大纲 ─────────────────────────────────────────────

    def outline(self):
        return self._outline

    def refresh_outline(self):
        self._outline = parse_outline(self.toPlainText())
        self._outline_revision = self.document().revision()
        self._apply_focus_range()
        self._gutter.update()
        self.outline_changed.emit()

    def current_section(self):
        return self._outline.section_at(self.textCursor().position())

    def goto_section(self, section_id: str):
        section = self._outline.find(section_id)
        if section is None:
            return
        cursor = self.textCursor()
        cursor.setPosition(min(section.char_start, len(self.toPlainText())))
        cursor.setPosition(
            min(section.char_start + len(section.raw_line), len(self.toPlainText())),
            QTextCursor.KeepAnchor,
        )
        self.setTextCursor(cursor)
        self.centerCursor()

    def move_current_section(self, delta: int) -> bool:
        section = self.current_section()
        if section is None:
            return False
        new_text, pos = move_section(self.toPlainText(), section.id, delta)
        if new_text == self.toPlainText():
            return False
        self._layout_guard = True
        try:
            self.setPlainText(new_text)
            cursor = self.textCursor()
            cursor.setPosition(min(pos, len(new_text)))
            self.setTextCursor(cursor)
        finally:
            self._layout_guard = False
        self.refresh_outline()
        return True

    # ── 排版 ─────────────────────────────────────────────

    def _relayout_blocks(self):
        if self._layout_guard:
            return
        doc = self.document()
        # 整个排版过程（含 rehighlight）都置 guard：
        # QSyntaxHighlighter.rehighlight() 会让文档发出 contentsChanged，
        # 若此时 _on_text_changed 再启动防抖定时器就会形成 120ms 永久重排循环，
        # 连带把撤销合并器的 500ms 定时器无限推迟（历史同类坑：800ms 高亮递归）。
        self._layout_guard = True
        try:
            doc.blockSignals(True)
            block = doc.firstBlock()
            first = True
            while block.isValid():
                text = block.text()
                fmt = QTextBlockFormat()
                if HEADING_RE.match(text):
                    fmt.setLineHeight(HEADING_LINE_PCT, QTextBlockFormat.ProportionalHeight)
                    # 首行也留 12px，避免标题贴在编辑区上边
                    fmt.setTopMargin(12 if first else HEADING_TOP_MARGIN)
                    fmt.setBottomMargin(HEADING_BOTTOM_MARGIN)
                else:
                    fmt.setLineHeight(self._line_pct, QTextBlockFormat.ProportionalHeight)
                    fmt.setTopMargin(0)
                    fmt.setBottomMargin(self._para_margin if text.strip() else 8)
                cursor = QTextCursor(block)
                cursor.setBlockFormat(fmt)
                first = False
                block = block.next()
            doc.blockSignals(False)
            # rehighlight 会让控件发出 textChanged（文档 contentsChanged 转发），
            # 不屏蔽就会把撤销合并器的 500ms 合并窗口无限推迟。
            self.blockSignals(True)
            try:
                self._highlighter._rehighlight()
            finally:
                self.blockSignals(False)
        finally:
            self._layout_guard = False

    def _on_text_changed(self):
        if self._layout_guard or self._highlighter._busy:
            return
        self._relayout_timer.start()
        self.refresh_outline()

    def _on_cursor_moved(self):
        self._apply_focus_range()
        self._gutter.update()

    def _apply_focus_range(self):
        if not self._focus_mode:
            self._highlighter.set_focus_range(-1, -1)
            return
        section = self.current_section()
        if section is None:
            self._highlighter.set_focus_range(-1, -1)
        else:
            self._highlighter.set_focus_range(section.char_start, section.char_end)

    # ── gutter 几何与滚动 ────────────────────────────────

    def _on_update_request(self, rect, dy):
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._gutter.setGeometry(
            QRect(cr.left(), cr.top(), self._gutter_width, cr.height())
        )
        self.setViewportMargins(self._gutter_width, 0, self._gutter_width, 0)

    def gutter_width(self):
        """左槽当前宽度（供 gutter 自身的 sizeHint / 绘制使用）。"""
        return self._gutter_width

    def paint_gutter(self, event):
        """绘制节序号、当前段落竖条与 hover 锚点。"""
        painter = QPainter(self._gutter)
        painter.fillRect(event.rect(), QColor(tc("base")))

        # 兜底：载入 / 撤销等程序化写入期间 textChanged 被屏蔽，outline 可能落后
        # 于文档（序号会整个不画）。按 revision 重建一次；这里不发信号，避免递归。
        doc = self.document()
        if self._outline_revision != doc.revision():
            self._outline = parse_outline(self.toPlainText())
            self._outline_revision = doc.revision()

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        offset = self.contentOffset()
        top = round(self.blockBoundingGeometry(block).translated(offset).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        current_block_number = self.textCursor().blockNumber()
        current_section = self.current_section()

        number_map = {}
        for section in self._outline.sections:
            probe = doc.findBlock(section.char_start)
            if probe.isValid():
                number_map[probe.blockNumber()] = section.number

        num_font = _gutter_number_font()
        painter.setFont(num_font)
        num_height = QFontMetrics(num_font).height()
        gutter_w = self._gutter_width

        accent = QColor(tc("accent"))
        yellow = QColor(tc("accent_yellow"))
        divider = QColor(tc("divider"))

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = number_map.get(block_number)
                if number:
                    painter.setPen(yellow)
                    painter.drawText(
                        0, top, gutter_w - GUTTER_NUMBER_RIGHT, num_height,
                        Qt.AlignRight | Qt.AlignTop, number,
                    )
                # 当前段落竖条（2px @accent）
                if block_number == current_block_number and block.text().strip():
                    painter.fillRect(
                        gutter_w - GUTTER_BAR_OFFSET, top + 3, 2,
                        max(12, bottom - top - 6), accent
                    )
                # hover 锚点（10×10 @divider）
                if block_number == self._hover_block and not HEADING_RE.match(block.text()):
                    painter.fillRect(
                        gutter_w - GUTTER_ANCHOR_OFFSET, top + 6, 10, 10, divider
                    )
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            block_number += 1
        painter.end()

    # ── 事件：悬停与锚点 ─────────────────────────────────

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            return True  # 由自定义 hover 替代
        return super().event(event)

    def viewportEvent(self, event):  # noqa: N802 - Qt API
        if event.type() == QEvent.MouseMove:
            self._on_mouse_move(event.pos(), event.globalPos())
        elif event.type() == QEvent.Leave:
            self._hover_block = -1
            self._gutter.update()
            self._on_mouse_leave()
        return super().viewportEvent(event)

    def leaveEvent(self, event):  # noqa: N802 - Qt API
        self._hover_block = -1
        self._gutter.update()
        super().leaveEvent(event)

    def _on_mouse_move(self, viewport_pos: QPoint, global_pos: QPoint):
        cursor = self.cursorForPosition(viewport_pos)
        block_number = cursor.blockNumber()
        if block_number != self._hover_block:
            self._hover_block = block_number
            self._gutter.update()

        pos_in_text = cursor.position()
        term, start, end, has_sources = self._find_term_at_pos(pos_in_text)
        if term and has_sources:
            if self._hover_term_pos != (term, start, end):
                self._cancel_hover_timer()
                self._hover_term_pos = (term, start, end)
                self._hover_timer = QTimer(self)
                self._hover_timer.setSingleShot(True)
                self._hover_timer.timeout.connect(
                    lambda t=term, s=start, e=end: self.hover_requested.emit(t, s, e)
                )
                self._hover_timer.start(300)
        elif self._hover_term_pos is not None:
            self._cancel_hover_timer()
            self._hover_term_pos = None
            self.hide_hover_requested.emit()

    def _on_mouse_leave(self):
        self._cancel_hover_timer()
        self._hover_term_pos = None
        self.hide_hover_requested.emit()

    def _cancel_hover_timer(self):
        if self._hover_timer:
            self._hover_timer.stop()
            self._hover_timer = None

    def _find_term_at_pos(self, pos: int) -> tuple:
        for term, start, end, has_sources in self._bound_terms_cache:
            if start <= pos <= end:
                return (term, start, end, has_sources)
        return ("", -1, -1, False)

    # ── 批量更新（兼容旧调用点）──────────────────────────

    def _begin_batch_update(self):
        self._layout_guard = True

    def _end_batch_update(self):
        self._layout_guard = False
        self._relayout_blocks()

    # ── 统计 ─────────────────────────────────────────────

    def total_chars(self) -> int:
        return count_chars(self.toPlainText())

    def section_scope_chars(self, scope: str) -> int:
        """AI 作用域对应字数：整篇 / 本节 / 选中。"""
        if scope == "整篇":
            return self.total_chars()
        if scope == "选中":
            return count_chars(self.textCursor().selectedText())
        section = self.current_section()
        return section.char_count if section else self.total_chars()

    def scope_text(self, scope: str) -> str:
        """按作用域取投喂给 AI 的正文（已剥离 # 标记）。"""
        from .outline import strip_heading_marks
        if scope == "整篇":
            return strip_heading_marks(self.toPlainText())
        if scope == "选中":
            return self.textCursor().selectedText()
        section = self.current_section()
        return section.body.strip() if section else strip_heading_marks(self.toPlainText())

    def section_duration(self, chars: int | None = None) -> str:
        if chars is None:
            chars = self.total_chars()
        return format_duration(chars, self._chars_per_minute)
