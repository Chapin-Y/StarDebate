"""日志详情栏 — LogDetailWidget（V2）

参考设计稿：
    标题「日志详情」+ 右侧「‹」折叠按钮
    级别胶囊徽章（带圆点）
    字段分区：时间 / 来源 / 消息（key 灰色小字 + value 白色）
    「调用上下文」编号卡片列表
    折叠后仅剩 32px 窄条（箭头 + 竖排「展开详情」），点击展开

同时支持监视详情 / API 调用详情的通用内容展示。

折叠态约定：header 与内容区同步隐藏，只留窄条；minimumSizeHint() 返回
DETAIL_COLLAPSED_W，否则 QSplitter 会被 header 的 134px 最小宽度卡住。
内容更新方法（set_entry/show_monitor/show_plain）保持折叠状态，不再静默展开。
"""

from __future__ import annotations

import time

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QFrame, QSizePolicy,
)
from PyQt5.QtCore import Qt, QSize, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics

from components.theme.theme_colors import tc
from .. import ui_metrics as M
from ..log_entry import LogEntry
from .debug_ui_kit import LEVEL_COLOR_KEY, StatusDot, hline, CATEGORY_ACCENT


_ZWSP = "\u200b"  # 零宽空格：给长路径制造可断行点，显示与复制均不可见


def _soft_wrap(text: str, chunk: int = 24) -> str:
    """在超长无空格片段中插入零宽空格，让 QLabel 能在任意位置换行。

    仅处理连续长度 > chunk 且不含空白的片段（典型为文件路径），
    普通中文/英文消息不受影响，避免无谓改动。
    """
    out = []
    run = 0
    for ch in text:
        out.append(ch)
        if ch.isspace():
            run = 0
            continue
        run += 1
        if run >= chunk:
            out.append(_ZWSP)
            run = 0
    return "".join(out)


class _ElidedLabel(QLabel):
    """单行文本，超宽时以省略号收尾；不把父容器撑破。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str):
        self._full_text = text
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(text, Qt.ElideRight, max(1, self.width() - 2))
        super().setText(elided)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self._full_text)


class LogDetailWidget(QWidget):
    """详情栏。"""

    collapsed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugDetailPane")
        self._entry: LogEntry = None
        self._collapsed = False
        self._header = None
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行
        header = QWidget()
        self._header = header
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

        # 折叠窄条（收起时显示）：32px 宽，箭头 + 竖排文字（字号 ≥10px）
        self._collapsed_bar = QPushButton("‹\n展\n开\n详\n情")
        self._collapsed_bar.setObjectName("debugCollapsedBar")
        self._collapsed_bar.setFont(QFont("Microsoft YaHei", 10))
        self._collapsed_bar.setFixedWidth(M.DETAIL_COLLAPSED_W)
        self._collapsed_bar.setCursor(Qt.PointingHandCursor)
        self._collapsed_bar.setToolTip("展开详情栏")
        self._collapsed_bar.clicked.connect(self._on_collapse)
        self._collapsed_bar.hide()
        lay.addWidget(self._collapsed_bar, 0, Qt.AlignTop)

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
        self._msg.setMinimumWidth(0)
        self._msg.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._msg.setFont(QFont("Consolas", 9))
        bl.addWidget(self._msg)

        # 监视详情专属：历史耗时提示行（仅 duration > 0 时显示）
        self._dur_chip = QLabel("")
        self._dur_chip.setObjectName("debugDurChip")
        self._dur_chip.setFont(QFont("Consolas", 9))
        self._dur_chip.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._dur_chip.hide()
        bl.addWidget(self._dur_chip)

        # 监视详情专属：最近记录分区
        self._records_title = QLabel("最近记录")
        self._records_title.setObjectName("debugDetailFieldKey")
        self._records_title.setFont(QFont("Microsoft YaHei", 9))
        self._records_title.hide()
        bl.addWidget(self._records_title)

        self._records_lbl = QLabel("")
        self._records_lbl.setObjectName("debugRecordsList")
        self._records_lbl.setFont(QFont("Consolas", 9))
        self._records_lbl.setWordWrap(True)
        self._records_lbl.setMinimumWidth(0)
        self._records_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._records_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._records_lbl.hide()
        bl.addWidget(self._records_lbl)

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

    def _set_msg(self, text: str):
        """统一入口：软断行长文本后再显示。"""
        self._msg.setText(_soft_wrap(text))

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
        self._set_msg(self._body_of(e))

        self._hide_monitor_extras()
        self._set_context(self._infer_context(e))
        self._title.setText("日志详情")
        self._apply_visible_state()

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

    def show_monitor(self, category: str, name: str, data: dict,
                     history=None, summary=None):
        """展示监视目标详情（本次会话统计 + 跨会话历史）。

        与旧实现的差异（按设计稿）：
          - 去掉「最新」段：它与最近记录第一条是同一事件，重复展示；
          - 耗时为 0 时不再显示耗时行，改为 duration > 0 时的黄色提示行；
          - 「最近记录」独立成区，不再混在消息正文里；
          - 调用上下文改为分色 chip，且只用于监视详情。
        """
        self._entry = None
        label = {"variable": "变量", "function": "函数", "plugin": "插件",
                 "api": "API", "ai": "AI"}.get(category, category)
        # 圆点用状态色（成功绿 / 失败红），目标名用正文色 —— 与设计稿一致
        success = bool(data.get("success", True))
        self._title.setText(f"{label}详情")
        self._level.setText(name or label)
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc('text')}; background: transparent; }}")
        self._dot.set_color("accent_green" if success else "accent_red")

        self._fields_widget.hide()

        # ── 消息：本次会话 + 跨会话累计 ──
        cnt = data.get("count", 0)
        dur = data.get("duration_ms", 0) or 0
        head = f"本次命中 {cnt} 次"
        if dur >= 1:
            head += f" · 累计耗时 {dur:.0f}ms"
        lines = [head]

        if summary and summary.get("total"):
            lines.append(
                f"历史累计 {summary['total']} 次 · 失败 {summary['errors']} 次")
            first, last = summary.get("first_ts"), summary.get("last_ts")
            if first and last:
                try:
                    last_fmt = "%H:%M"
                    if time.strftime("%Y%m%d", time.localtime(first)) != \
                            time.strftime("%Y%m%d", time.localtime(last)):
                        last_fmt = "%m-%d %H:%M"
                    lines.append(
                        "首次 " + time.strftime("%m-%d %H:%M", time.localtime(first))
                        + " · 最近 " + time.strftime(last_fmt, time.localtime(last)))
                except (OSError, ValueError):
                    pass
        self._set_msg("\n".join(lines))

        # ── 历史耗时提示行（仅 > 0 时显示）──
        # 不足 1ms 的累计耗时无展示意义（会被格式化成 0 ms），直接不显示
        hist_dur = (summary or {}).get("duration_ms", 0) or 0
        if hist_dur >= 1:
            self._dur_chip.setText(f"历史耗时 {hist_dur:.0f} ms")
            self._dur_chip.show()
        else:
            self._dur_chip.hide()

        # ── 最近记录 ──
        if history:
            rows = []
            for ev in history:
                v = (ev.value or "").strip() or "—"
                if len(v) > 40:
                    v = v[:40] + "…"
                rows.append(f"{ev.datetime_text}   {v}")
            self._records_lbl.setText("\n".join(rows))
            self._records_title.show()
            self._records_lbl.show()
        else:
            self._records_title.hide()
            self._records_lbl.hide()

        self._set_monitor_context(category, name)
        self._apply_visible_state()

    def _hide_monitor_extras(self):
        """隐藏仅监视详情使用的控件（日志详情 / 普通详情调用）。"""
        self._dur_chip.hide()
        self._records_title.hide()
        self._records_lbl.hide()

    def _set_monitor_context(self, category: str, name: str):
        """监视详情的调用上下文：分色 chip（模块 / 函数），不再重复完整名。

        用单个富文本 QLabel 承载三段分色文字：多 QLabel 在窄详情栏里会被
        布局压缩到文字被裁切，富文本可自动换行且不会丢字符。
        """
        self._clear_ctx()
        card = QFrame()
        card.setObjectName("debugContextChip")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setMinimumWidth(0)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(0)

        font = QFont("Consolas", 9)
        fm = QFontMetrics(font)

        def _chip(text: str, object_name: str) -> QLabel:
            """按字体实测宽度固定宽度，避免布局压缩导致文字被裁掉。"""
            lbl = QLabel(text)
            lbl.setObjectName(object_name)
            lbl.setFont(font)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl.setFixedWidth(fm.horizontalAdvance(text) + 2)
            return lbl

        if category == "function" and ":" in name:
            mod, func = name.split(":", 1)
            lay.addWidget(_chip(mod, "debugChipMod"))
            lay.addWidget(_chip(" / ", "debugChipSep"))
            lay.addWidget(_chip(func, "debugChipFunc"))
        else:
            lay.addWidget(_chip(name, "debugChipMod"))
        lay.addStretch(1)
        self._ctx_box.addWidget(card)



    def show_plain(self, title: str, message: str, context: list[str] = None):
        """通用展示（命令详情等）。"""
        self._entry = None
        self._title.setText(title)
        self._level.setText(title)
        self._level.setStyleSheet(
            f"QLabel {{ color: {tc('accent_blue')}; background: transparent; }}")
        self._dot.set_color("accent_blue")
        self._fields_widget.hide()
        self._set_msg(message)
        self._hide_monitor_extras()
        self._set_context(context or [])
        self._apply_visible_state()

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

    def _clear_ctx(self):
        """清空上下文区（立即移除，避免新旧重叠）。"""
        while self._ctx_box.count():
            it = self._ctx_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _set_context(self, items: list[str]):
        self._clear_ctx()
        for i, txt in enumerate(items, 1):
            card = QFrame()
            card.setObjectName("debugContextCard")
            card.setAttribute(Qt.WA_StyledBackground, True)
            card.setMinimumWidth(0)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(8, 5, 8, 5)
            cl.setSpacing(8)
            num = QLabel(str(i))
            num.setObjectName("debugContextNum")
            num.setFont(QFont("Consolas", 8))
            num.setFixedWidth(12)
            cl.addWidget(num)
            name = _ElidedLabel(txt)
            name.setObjectName("debugContextName")
            name.setFont(QFont("Consolas", 9))
            name.setTextInteractionFlags(Qt.TextSelectableByMouse)
            cl.addWidget(name, 1)
            self._ctx_box.addWidget(card)

    # ── 折叠 ──────────────────────────────────────────────

    def minimumSizeHint(self):
        """折叠态必须返回窄条宽度，否则 QSplitter 会被 header 的 134px 卡住。"""
        if self._collapsed:
            return QSize(M.DETAIL_COLLAPSED_W, 0)
        return super().minimumSizeHint()

    def _apply_visible_state(self):
        """按 _collapsed 同步显隐，内容更新后不会意外改变折叠态。"""
        self._scroll.setVisible(not self._collapsed)
        if self._header is not None:
            self._header.setVisible(not self._collapsed)
        self._collapsed_bar.setVisible(self._collapsed)
        self._btn_collapse.setText("›" if self._collapsed else "‹")

    def _on_collapse(self):
        self._collapsed = not self._collapsed
        self._apply_visible_state()
        self.collapsed.emit(self._collapsed)

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed
