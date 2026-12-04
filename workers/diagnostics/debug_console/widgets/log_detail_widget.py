"""日志详情栏 — LogDetailWidget（V2）

参考设计稿：
    标题「日志详情」+ 右侧「‹」折叠按钮
    级别胶囊徽章（带圆点）
    字段分区：时间 / 来源 / 消息（key 灰色小字 + value 白色）
    「调用上下文」编号卡片列表
    折叠后仅剩窄条，点击箭头展开

同时支持监视详情 / API 调用详情的通用内容展示。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QFrame,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from ..log_entry import LogEntry
from .debug_ui_kit import LEVEL_COLOR_KEY, StatusDot, hline


class LogDetailWidget(QWidget):
    """详情栏。"""

    collapsed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugDetailPane")
        self._entry: LogEntry = None
        self._collapsed = False
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行
        header = QWidget()
        header.setObjectName("debugPanelHeader")
        header.setFixedHeight(34)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 0, 8, 0)
        hl.setSpacing(4)
        self._title = QLabel("日志详情")
        self._title.setObjectName("debugPanelHeaderTitle")
        self._title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(self._title)
        hl.addStretch()
        self._btn_collapse = QPushButton("‹")
        self._btn_collapse.setObjectName("debugIconBtn")
        self._btn_collapse.setFixedSize(22, 22)
        self._btn_collapse.setCursor(Qt.PointingHandCursor)
        self._btn_collapse.setToolTip("折叠详情栏")
        self._btn_collapse.clicked.connect(self._on_collapse)
        hl.addWidget(self._btn_collapse)
        lay.addWidget(header)

        # 折叠占位（收起时显示）
        self._collapsed_bar = QPushButton("展开详情  ›")
        self._collapsed_bar.setObjectName("debugCollapsedBar")
        self._collapsed_bar.setCursor(Qt.PointingHandCursor)
        self._collapsed_bar.clicked.connect(self._on_collapse)
        self._collapsed_bar.hide()
        lay.addWidget(self._collapsed_bar)

        # 内容区
        self._body = QWidget()
        self._body.setObjectName("debugDetailBody")
        bl = QVBoxLayout(self._body)
        bl.setContentsMargins(12, 10, 12, 12)
        bl.setSpacing(10)

        # 级别徽章
        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        self._dot = StatusDot("accent_red", 7)
        badge_row.addWidget(self._dot)
        self._level = QLabel("—")
        self._level.setObjectName("debugDetailLevel")
        self._level.setFont(QFont("Consolas", 9, QFont.Bold))
        badge_row.addWidget(self._level)
        badge_row.addStretch()
        bl.addLayout(badge_row)

        bl.addWidget(hline())

        # 字段：时间 / 来源 / 目标（放在独立容器里便于整体隐藏）
        self._fields_widget = QWidget()
        fl = QVBoxLayout(self._fields_widget)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(8)
        self._field_widgets: dict[str, QLabel] = {}
        for key in ("时间", "来源", "目标"):
            fl.addLayout(self._make_field(key))
        bl.addWidget(self._fields_widget)

        # 消息
        bl.addWidget(self._make_field_title("消息"))
        self._msg = QLabel("选中一条日志查看详情")
        self._msg.setObjectName("debugDetailMsg")
        self._msg.setWordWrap(True)
        self._msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._msg.setFont(QFont("Consolas", 9))
        bl.addWidget(self._msg)

        # 调用上下文
        bl.addWidget(hline())
        ctx_title = QLabel("调用上下文")
        ctx_title.setObjectName("debugDetailFieldKey")
        ctx_title.setFont(QFont("Microsoft YaHei", 9))
        bl.addWidget(ctx_title)
        self._ctx_box = QVBoxLayout()
        self._ctx_box.setSpacing(4)
        bl.addLayout(self._ctx_box)

        bl.addStretch()

        self._scroll = QScrollArea()
        self._scroll.setObjectName("debugDetailScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._body)
        lay.addWidget(self._scroll, 1)

        self._apply_style()

    def _make_field(self, key: str) -> QVBoxLayout:
        v = QVBoxLayout()
        v.setSpacing(2)
        v.addWidget(self._make_field_title(key))
        val = QLabel("—")
        val.setObjectName("debugDetailFieldValue")
        val.setWordWrap(True)
        val.setTextInteractionFlags(Qt.TextSelectableByMouse)
        val.setFont(QFont("Consolas", 9))
        v.addWidget(val)
        self._field_widgets[key] = val
        return v

    def _make_field_title(self, key: str) -> QLabel:
        lbl = QLabel(key)
        lbl.setObjectName("debugDetailFieldKey")
        lbl.setFont(QFont("Microsoft YaHei", 9))
        return lbl

    def _apply_style(self):
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc('accent_red')}; background: transparent; }}")
        self._msg.setStyleSheet(
            f"QLabel {{ color: {tc('text')}; background: transparent; }}")
        for v in self._field_widgets.values():
            v.setStyleSheet(
                f"QLabel {{ color: {tc('text')}; background: transparent; }}")

    # ── 数据 ──────────────────────────────────────────────

    def set_entry(self, entry):
        """展示一条日志条目（LogEntry 或纯文本）。"""
        self._entry = entry
        e = entry if isinstance(entry, LogEntry) else LogEntry.from_raw(str(entry))
        level = e.level or "INFO"
        key = LEVEL_COLOR_KEY.get(level, "accent_blue")
        self._level.setText(level)
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc(key)}; background: transparent; }}")
        self._dot.set_color(key)
        self._dot.show()

        self._fields_widget.show()
        self._field_widgets["时间"].setText(e.time or "—")
        # 来源优先用目标名（如 PluginManager.load），回退到监视标签
        self._field_widgets["来源"].setText(e.target or e.source or "—")
        self._field_widgets["目标"].setText(e.target or "—")

        # 消息只显示消息体（去掉 [时间] [级别] [TAG] 前缀）
        self._msg.setText(self._body_of(e))

        self._set_context(self._infer_context(e))
        self._title.setText("日志详情")
        self._scroll.show()
        self._collapsed_bar.hide()
        self._collapsed = False

    @staticmethod
    def _body_of(e: LogEntry) -> str:
        raw = e.raw
        idx = raw.find(f"[{e.level}]")
        body = raw[idx + len(e.level) + 2:].lstrip() if idx >= 0 else raw
        for tag in ("VAR", "FUNC", "PLUGIN", "API", "AI"):
            prefix = f"[{tag}] "
            if body.startswith(prefix):
                return body[len(prefix):]
        return body

    def show_monitor(self, category: str, name: str, data: dict):
        """展示监视目标详情。"""
        self._entry = None
        label = {"variable": "变量", "function": "函数", "plugin": "插件",
                 "api": "API", "ai": "AI"}.get(category, category)
        self._title.setText(f"{label}详情")
        self._level.setText(name or label)
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc('accent_blue')}; background: transparent; }}")
        self._dot.set_color("accent_blue")

        self._fields_widget.hide()
        cnt = data.get("count", 0)
        dur = data.get("duration_ms", 0)
        self._msg.setText(
            f"命中 {cnt} 次\n累计耗时 {dur:.0f}ms\n\n最新:\n{data.get('latest', '—')}")
        self._set_context([f"{name}()"] if name else [])
        self._scroll.show()
        self._collapsed_bar.hide()
        self._collapsed = False

    def show_plain(self, title: str, message: str, context: list[str] = None):
        """通用展示（命令详情等）。"""
        self._entry = None
        self._title.setText(title)
        self._level.setText(title)
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc('accent_blue')}; background: transparent; }}")
        self._dot.set_color("accent_blue")
        self._fields_widget.hide()
        self._msg.setText(message)
        self._set_context(context or [])
        self._scroll.show()
        self._collapsed_bar.hide()
        self._collapsed = False

    def _infer_context(self, e: LogEntry) -> list[str]:
        """推断调用上下文（展示用，最多 3 级）。"""
        ctx = []
        if e.target:
            ctx.append(f"{e.target}()")
        if e.source:
            ctx.append(f"{e.source.lower()}_watcher")
        if not ctx:
            ctx.append("debug_console.log()")
        if len(ctx) < 3:
            ctx.append("app.bootstrap()")
        return ctx[:3]

    def _set_context(self, items: list[str]):
        # 清空（立即移除，避免新旧重叠）
        while self._ctx_box.count():
            it = self._ctx_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for i, txt in enumerate(items, 1):
            card = QFrame()
            card.setObjectName("debugContextCard")
            card.setAttribute(Qt.WA_StyledBackground, True)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(8, 5, 8, 5)
            cl.setSpacing(8)
            num = QLabel(str(i))
            num.setObjectName("debugContextNum")
            num.setFont(QFont("Consolas", 8))
            num.setFixedWidth(12)
            cl.addWidget(num)
            name = QLabel(txt)
            name.setObjectName("debugContextName")
            name.setFont(QFont("Consolas", 9))
            name.setTextInteractionFlags(Qt.TextSelectableByMouse)
            cl.addWidget(name, 1)
            self._ctx_box.addWidget(card)

    # ── 折叠 ──────────────────────────────────────────────

    def _on_collapse(self):
        self._collapsed = not self._collapsed
        self._scroll.setVisible(not self._collapsed)
        self._collapsed_bar.setVisible(self._collapsed)
        self._btn_collapse.setText("›" if self._collapsed else "‹")
        self.collapsed.emit(self._collapsed)

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed
