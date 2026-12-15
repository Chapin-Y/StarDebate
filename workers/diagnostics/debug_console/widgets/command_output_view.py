"""命令输出视图 — CommandOutputView（改版新增）

对齐 UI 改版设计稿（状态 01 命令执行主界面）：
    标题行 50px：图标 + 「命令输出」+ 块数徽章 + 右侧结果胶囊（成功/失败 · 耗时）
    输出流：每块 = 命令回显行（› cmd 时间）+ 结果区
      - 结构化卡片：help / status / plugin list（同时提供等宽纯文本回退）
      - 普通命令：等宽文本行（行首 3px 级别色条）
    空状态：居中提示
    输出区底色按确认结论使用 mantle（code_bg 仅用于提示符方块 / 代码块）
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QScrollArea,
    QPushButton, QSizePolicy, QGridLayout,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont, QPainter, QColor

from components.theme.theme_colors import tc
from .. import ui_metrics as M
from .debug_ui_kit import icon

class _ElidedLabel(QLabel):
    """单行省略标签：按可用宽度省略，悬停提示完整文本（不把父布局撑宽）。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full_text = text or ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(self._full_text)
        super().setText(self._elide())

    def _elide(self) -> str:
        from PyQt5.QtGui import QFontMetrics
        fm = QFontMetrics(self.font())
        return fm.elidedText(self._full_text, Qt.ElideRight, max(1, self.width() - 2))

    def setText(self, text: str):
        self._full_text = text or ""
        self.setToolTip(self._full_text)
        super().setText(self._elide())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        super().setText(self._elide())


_LEVEL_BAR_KEY = {
    "INFO": "accent_green",
    "WARN": "accent_yellow",
    "ERROR": "accent_red",
    "DEBUG": "muted",
}


class _PlainLine(QWidget):
    """一行等宽输出：3px 级别色条 + 文本。"""

    def __init__(self, level: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("debugPlainLine")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        bar = QFrame()
        bar.setObjectName("debugLineMark")
        bar.setFixedWidth(3)
        # 不能用 Expanding：QBoxLayout 会把外层命令块一并拉高（行高被撑成整块空白）；
        # Preferred 时色条随同行文字高度伸展，块高度仍由文字决定
        bar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        lvl = (level or "INFO").upper()
        bar.setProperty("level", lvl if lvl in _LEVEL_BAR_KEY else "INFO")
        lay.addWidget(bar)
        lbl = QLabel(text)
        lbl.setObjectName("debugPlainText")
        lbl.setFont(QFont("Consolas", 11))
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lbl.setMinimumWidth(0)
        lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(lbl, 1)


class _StructuredCard(QFrame):
    """结构化输出卡片：标题行 + 内容 + 可折叠的等宽纯文本回退。"""

    def __init__(self, title: str, meta: str, parent=None):
        super().__init__(parent)
        self.setObjectName("debugStructuredCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        head.setObjectName("debugStructuredHead")
        head.setFixedHeight(42)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(14, 0, 14, 0)
        hl.setSpacing(8)
        t = QLabel(title)
        t.setObjectName("debugStructuredTitle")
        t.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(t)
        hl.addStretch()
        m = QLabel(meta)
        m.setObjectName("debugStructuredMeta")
        m.setFont(QFont("Microsoft YaHei", 10))
        hl.addWidget(m)
        lay.addWidget(head)

        self._content = QWidget()
        self._content.setObjectName("debugStructuredContent")
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(0)
        lay.addWidget(self._content)

        # 纯文本回退
        self._fallback_text = ""
        self._toggle = QPushButton("")
        self._toggle.setObjectName("debugFallbackToggle")
        self._toggle.setCheckable(True)
        self._toggle.setChecked(True)
        self._toggle.setCursor(Qt.PointingHandCursor)
        self._toggle.setFixedHeight(40)
        self._toggle.setIcon(icon("copy.svg", 16, "subtext"))
        self._toggle.toggled.connect(self._on_toggle)
        lay.addWidget(self._toggle)

        self._fallback_lbl = QLabel("")
        self._fallback_lbl.setObjectName("debugFallbackText")
        self._fallback_lbl.setFont(QFont("Consolas", 10))
        self._fallback_lbl.setWordWrap(True)
        self._fallback_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._fallback_lbl.setMinimumWidth(0)
        self._fallback_lbl.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(self._fallback_lbl)

    def content_layout(self) -> QVBoxLayout:
        return self._content_layout

    def set_fallback(self, text: str, label: str):
        self._fallback_text = text or ""
        self._fallback_lbl.setText(self._fallback_text)
        self._toggle.setText(f"  {label}")
        self._toggle.setChecked(True)
        self._fallback_lbl.setVisible(True)

    def _on_toggle(self, checked: bool):
        self._fallback_lbl.setVisible(checked)


class CommandBlock(QWidget):
    """一次命令执行块：回显行 + 结果区。"""

    def __init__(self, cmd: str, timestamp: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("debugCmdBlock")
        self.cmd = cmd
        self._texts: list[str] = [cmd]
        self._plain_widgets: list[QWidget] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 回显行
        echo = QWidget()
        el = QHBoxLayout(echo)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(10)
        prompt = QLabel("›")
        prompt.setObjectName("debugCmdEchoPrompt")
        prompt.setFont(QFont("Consolas", 12, QFont.Bold))
        el.addWidget(prompt)
        cmd_lbl = _ElidedLabel(cmd)
        cmd_lbl.setObjectName("debugCmdEchoText")
        cmd_lbl.setFont(QFont("Consolas", 11))
        el.addWidget(cmd_lbl, 1)
        time_lbl = QLabel(timestamp)
        time_lbl.setObjectName("debugCmdEchoTime")
        time_lbl.setFont(QFont("Consolas", 10))
        el.addWidget(time_lbl)
        lay.addWidget(echo)

        # 结果区
        self._result = QWidget()
        self._result_layout = QVBoxLayout(self._result)
        self._result_layout.setContentsMargins(0, 0, 0, 0)
        self._result_layout.setSpacing(8)
        lay.addWidget(self._result)

    # ── 输出 ──────────────────────────────────────────────

    def append_plain(self, level: str, text: str):
        for line in str(text).splitlines() or [""]:
            self._texts.append(line)
            w = _PlainLine(level, line)
            self._plain_widgets.append(w)
            self._result_layout.addWidget(w)

    def set_structured(self, payload: dict):
        kind = payload.get("kind", "")
        text = payload.get("text", "")
        self._texts.append(text)
        if kind == "status":
            card = self._build_status_card(payload)
        elif kind == "help":
            card = self._build_help_card(payload)
        elif kind == "plugin_list":
            card = self._build_plugin_card(payload)
        else:
            return
        # 结构化输出：移除逐行文本（回退文本已收进卡片内），避免与卡片重复
        for w in self._plain_widgets:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self._plain_widgets = []
        card.set_fallback(text, f"等宽纯文本回退 · {self.cmd}")
        self._result_layout.addWidget(card)

    def _build_status_card(self, payload: dict) -> _StructuredCard:
        card = _StructuredCard("运行状态", f"{self.cmd} · 键值卡片")
        cells = payload.get("cells", [])
        n = max(1, len(cells))
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(0)
        for i, cell in enumerate(cells):
            col = i * 2
            grid.setColumnStretch(col, 1)
            box = QWidget()
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 14, 14, 14)
            bl.setSpacing(7)
            box.setMinimumHeight(94)
            lab = QLabel(str(cell.get("label", "")))
            lab.setObjectName("debugStatusCellLabel")
            lab.setFont(QFont("Microsoft YaHei", 10))
            bl.addWidget(lab)
            val = QLabel(str(cell.get("value", "—")))
            val.setObjectName("debugStatusCellValue")
            val.setFont(QFont("Consolas", 13, QFont.Bold))
            key = cell.get("color", "text")
            val.setProperty("colorKey", key)
            bl.addWidget(val)
            sub_text = str(cell.get("sub", "") or "")
            if sub_text:
                sub = QLabel(sub_text)
                sub.setObjectName("debugStatusCellSub")
                sub.setFont(QFont("Microsoft YaHei", 10))
                sub.setWordWrap(True)
                sub.setMinimumWidth(0)
                sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                sub.setToolTip(sub_text)
                bl.addWidget(sub)
            grid.addWidget(box, 0, col)
            if i < len(cells) - 1:
                sep = QFrame()
                sep.setObjectName("debugStatusSep")
                sep.setFixedWidth(1)
                grid.addWidget(sep, 0, col + 1)
        card.content_layout().addWidget(grid_host)
        return card

    def _build_help_card(self, payload: dict) -> _StructuredCard:
        cats = payload.get("categories", [])
        card = _StructuredCard("命令分类", f"{self.cmd} · 分类列表")
        host = QWidget()
        hl = QVBoxLayout(host)
        hl.setContentsMargins(14, 10, 14, 12)
        hl.setSpacing(4)
        for cat in cats:
            cat_lbl = QLabel(str(cat.get("name", "")))
            cat_lbl.setObjectName("debugHelpCat")
            cat_lbl.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
            hl.addSpacing(4)
            hl.addWidget(cat_lbl)
            for item in cat.get("items", []):
                row = QWidget()
                row.setMinimumWidth(0)
                rl = QHBoxLayout(row)
                rl.setContentsMargins(10, 2, 0, 2)
                rl.setSpacing(8)
                cmd_lbl = QLabel(str(item.get("cmd", "")))
                cmd_lbl.setObjectName("debugHelpCmd")
                cmd_lbl.setFont(QFont("Consolas", 11))
                rl.addWidget(cmd_lbl)
                args = str(item.get("args", "") or "")
                if args:
                    args_lbl = _ElidedLabel(args)
                    args_lbl.setObjectName("debugHelpArgs")
                    args_lbl.setFont(QFont("Consolas", 10))
                    args_lbl.setMaximumWidth(260)
                    rl.addWidget(args_lbl)
                desc = _ElidedLabel(str(item.get("desc", "") or ""))
                desc.setObjectName("debugHelpDesc")
                desc.setFont(QFont("Microsoft YaHei", 10))
                desc.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                rl.addWidget(desc, 1)
                hl.addWidget(row)
        card.content_layout().addWidget(host)
        return card

    def _build_plugin_card(self, payload: dict) -> _StructuredCard:
        rows = payload.get("rows", [])
        card = _StructuredCard("插件列表", f"{self.cmd} · 表格")
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(14, 8, 14, 12)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(0)
        headers = ("名称", "版本", "状态")
        for c, h in enumerate(headers):
            lbl = QLabel(h)
            lbl.setObjectName("debugPluginTh")
            lbl.setFont(QFont("Microsoft YaHei", 10))
            grid.addWidget(lbl, 0, c)
        grid.setColumnStretch(0, 1)
        for r, row in enumerate(rows, 1):
            name = _ElidedLabel(str(row.get("name", "")))
            name.setObjectName("debugPluginName")
            name.setFont(QFont("Consolas", 11))
            grid.addWidget(name, r, 0)
            ver = QLabel(str(row.get("version", "")))
            ver.setObjectName("debugPluginVer")
            ver.setFont(QFont("Consolas", 10))
            grid.addWidget(ver, r, 1)
            enabled = bool(row.get("enabled", True))
            st = QLabel("启用" if enabled else "禁用")
            st.setObjectName("debugPluginStatus")
            st.setFont(QFont("Microsoft YaHei", 10))
            st.setProperty("enabled", "true" if enabled else "false")
            grid.addWidget(st, r, 2)
        if not rows:
            empty = QLabel("暂无已安装插件")
            empty.setObjectName("debugPluginEmpty")
            empty.setFont(QFont("Microsoft YaHei", 10))
            grid.addWidget(empty, 1, 0, 1, 3)
        card.content_layout().addWidget(host)
        return card

    def search_text(self) -> str:
        return "\n".join(self._texts).lower()

    def set_result_state(self, success: bool):
        """块级结果标识：通过动态属性控制（可选样式扩展）。"""
        self.setProperty("cmdSuccess", "true" if success else "false")


class CommandOutputView(QWidget):
    """命令执行输出视图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugCommandView")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._blocks: list[CommandBlock] = []
        self._search_kw = ""
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行 50px
        header = QWidget()
        header.setObjectName("debugPaneHeader")
        header.setFixedHeight(M.PANE_HEAD_H)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.setSpacing(9)
        self._icon_lbl = QLabel()
        self._icon_lbl.setObjectName("debugPaneIcon")
        self._icon_lbl.setPixmap(icon("terminal.svg", 20, "accent_blue").pixmap(20, 20))
        hl.addWidget(self._icon_lbl)
        title = QLabel("命令输出")
        title.setObjectName("debugPaneTitle")
        title.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
        hl.addWidget(title)
        self._count_badge = QLabel("0")
        self._count_badge.setObjectName("debugCountBadge")
        self._count_badge.setAlignment(Qt.AlignCenter)
        self._count_badge.setMinimumWidth(24)
        self._count_badge.setFixedHeight(22)
        self._count_badge.setFont(QFont("Consolas", 10))
        hl.addWidget(self._count_badge)
        hl.addStretch()

        # 结果胶囊
        self._result_pill = QFrame()
        self._result_pill.setObjectName("debugResultPill")
        self._result_pill.setAttribute(Qt.WA_StyledBackground, True)
        self._result_pill.setFixedHeight(26)
        rl = QHBoxLayout(self._result_pill)
        rl.setContentsMargins(9, 0, 9, 0)
        rl.setSpacing(6)
        self._result_icon = QLabel()
        self._result_icon.setObjectName("debugResultIcon")
        self._result_icon.setFixedSize(16, 16)
        self._result_icon.setPixmap(icon("check.svg", 16, "accent_green").pixmap(16, 16))
        rl.addWidget(self._result_icon)
        self._result_lbl = QLabel("")
        self._result_lbl.setObjectName("debugResultLbl")
        self._result_lbl.setFont(QFont("Microsoft YaHei", 10))
        rl.addWidget(self._result_lbl)
        self._result_pill.hide()
        hl.addWidget(self._result_pill)
        lay.addWidget(header)

        # 输出滚动区
        self._scroll = QScrollArea()
        self._scroll.setObjectName("debugCmdOutputScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._body.setObjectName("debugCmdOutputBody")
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(20, 18, 20, 24)
        self._body_layout.setSpacing(16)
        self._body_layout.addStretch()
        self._scroll.setWidget(self._body)
        lay.addWidget(self._scroll, 1)

        # 空状态
        self._empty = QWidget()
        self._empty.setObjectName("debugCmdEmpty")
        el = QVBoxLayout(self._empty)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(8)
        el.addStretch()
        ic = QLabel()
        ic.setObjectName("debugEmptyIcon")
        ic.setAlignment(Qt.AlignCenter)
        qicon = icon("terminal.svg", 36)
        if qicon is not None and not qicon.isNull():
            ic.setPixmap(qicon.pixmap(36, 36))
        el.addWidget(ic)
        t = QLabel("输入命令开始调试")
        t.setObjectName("debugEmptyTitle")
        t.setAlignment(Qt.AlignCenter)
        t.setFont(QFont("Microsoft YaHei", 13))
        el.addWidget(t)
        s = QLabel("在下方命令坞输入命令，Tab 补全，@ 调用工具，↑↓ 浏览历史")
        s.setObjectName("debugEmptySub")
        s.setAlignment(Qt.AlignCenter)
        s.setFont(QFont("Microsoft YaHei", 10))
        el.addWidget(s)
        el.addStretch()
        lay.addWidget(self._empty, 1)
        self._scroll.hide()

    # ── 命令块 ────────────────────────────────────────────

    def add_command(self, cmd: str, timestamp: str = "") -> CommandBlock:
        block = CommandBlock(cmd, timestamp, self._body)
        # 插在 stretch 之前
        self._body_layout.insertWidget(self._body_layout.count() - 1, block)
        self._blocks.append(block)
        self._count_badge.setText(str(len(self._blocks)))
        self._scroll.show()
        self._empty.hide()
        self._apply_filter(block)
        self.scroll_to_bottom()
        return block

    def set_structured(self, block: CommandBlock, payload: dict):
        if block is not None and payload:
            block.set_structured(payload)
            self.scroll_to_bottom()

    def append_plain(self, block: CommandBlock, level: str, text: str):
        if block is not None:
            block.append_plain(level, text)
            self._apply_filter(block)
            self.scroll_to_bottom()

    def finish_command(self, block: CommandBlock, success: bool, elapsed_ms: float):
        if block is not None:
            block.set_result_state(success)
        result_key = "accent_green" if success else "accent_red"
        self._result_icon.setPixmap(icon(
            "check.svg" if success else "cross.svg", 16, result_key).pixmap(16, 16))
        state = "成功" if success else "失败"
        self._result_lbl.setText(f"{state} · {elapsed_ms:.0f}ms")
        ok = "true" if success else "false"
        self._result_pill.setProperty("ok", ok)
        self._result_lbl.setProperty("ok", ok)
        for w in (self._result_pill, self._result_lbl):
            w.style().unpolish(w)
            w.style().polish(w)
        self._result_pill.show()

    def scroll_to_bottom(self):
        sb = self._scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def clear(self):
        for b in self._blocks:
            b.hide()
            b.setParent(None)
            b.deleteLater()
        self._blocks = []
        self._count_badge.setText("0")
        self._result_pill.hide()
        self._scroll.hide()
        self._empty.show()

    def count(self) -> int:
        return len(self._blocks)

    def last_block(self):
        return self._blocks[-1] if self._blocks else None

    # ── 搜索 ──────────────────────────────────────────────

    def set_search(self, kw: str) -> int:
        self._search_kw = kw.strip().lower()
        hits = 0
        for b in self._blocks:
            if self._apply_filter(b):
                hits += 1
        return hits

    def _apply_filter(self, block: CommandBlock) -> bool:
        if not self._search_kw:
            block.show()
            return True
        match = self._search_kw in block.search_text()
        block.setVisible(match)
        return match

    def refresh_theme(self):
        self._icon_lbl.setPixmap(icon("terminal.svg", 20, "accent_blue").pixmap(20, 20))
        result_key = "accent_green" if self._result_pill.property("ok") == "true" else "accent_red"
        self._result_icon.setPixmap(icon(
            "check.svg" if result_key == "accent_green" else "cross.svg",
            16, result_key).pixmap(16, 16))
