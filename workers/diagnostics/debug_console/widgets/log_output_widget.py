"""日志输出区 — LogOutputWidget（V2 自绘列表）

参考设计稿：中栏「日志输出 N」标题行 + 右侧 ● LIVE，
日志行三段式列对齐（时间戳 | 级别胶囊徽章 | 消息），
支持级别筛选（标题变「仅 DEBUG」+ 副标题）、搜索高亮、暂停、空状态。

用 QListWidget + QStyledItemDelegate 自绘，避免 QTextEdit HTML 的性能与对齐问题。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QStyledItemDelegate, QStyle, QLabel, QPushButton,
)
from PyQt5.QtCore import Qt, QRectF, QSize, pyqtSignal
from PyQt5.QtGui import (
    QFont, QFontMetrics, QColor, QPainter, QPainterPath, QTextOption,
)

from components.theme.theme_colors import tc
from .. import ui_metrics as M
from ..log_entry import LogEntry
from .debug_ui_kit import LEVEL_COLOR_KEY, StatusDot, draw_text_with_emoji

_LEVEL_ORDER = {"DEBUG": 0, "INFO": 1, "WARN": 2, "ERROR": 3}
_FILTER_LABELS = ["全部级别", "DEBUG", "INFO", "WARN", "ERROR"]

ROW_H = M.ROW_H
TS_W = M.TS_W
BADGE_W = M.BADGE_W


class _LogDelegate(QStyledItemDelegate):
    """日志行绘制：时间戳 / 级别徽章 / 消息（三列）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.highlight = ""    # 搜索关键词
        self.rule_names = []   # 启用中的监视规则目标名（行内高亮）

    def sizeHint(self, option, index):
        return QSize(0, ROW_H)

    def paint(self, painter: QPainter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        rect = option.rect
        entry = index.data(Qt.UserRole)
        level = entry.level if isinstance(entry, LogEntry) else "INFO"
        ts = entry.time if isinstance(entry, LogEntry) else ""
        msg = entry.raw if isinstance(entry, LogEntry) else str(entry or "")
        # 去掉时间戳与级别前缀，只留消息体
        if isinstance(entry, LogEntry):
            msg = self._message_of(entry)

        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        if selected:
            painter.fillRect(rect, QColor(tc("selected_bg")))
        elif hover:
            painter.fillRect(rect, QColor(tc("overlay")))

        # 时间戳
        f_ts = QFont("Consolas", 8)
        painter.setFont(f_ts)
        painter.setPen(QColor(tc("muted")))
        ts_rect = QRectF(rect.left() + 10, rect.top(), TS_W - 10, rect.height())
        painter.drawText(ts_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         f"[{ts}]" if ts else "")

        # 级别徽章
        key = LEVEL_COLOR_KEY.get(level, "accent_blue")
        color = QColor(tc(key))
        bg = QColor(color)
        bg.setAlpha(40)
        badge_rect = QRectF(rect.left() + TS_W, rect.top() + (ROW_H - M.BADGE_H) / 2,
                            BADGE_W - 10, M.BADGE_H)
        path = QPainterPath()
        path.addRoundedRect(badge_rect, 3.0, 3.0)
        painter.fillPath(path, bg)
        f_b = QFont("Consolas", 7)
        f_b.setBold(True)
        painter.setFont(f_b)
        painter.setPen(color)
        painter.drawText(badge_rect, Qt.AlignCenter, level)

        # 消息（支持关键词高亮）
        f_m = QFont("Consolas", 9)
        painter.setFont(f_m)
        msg_x = rect.left() + TS_W + BADGE_W
        msg_rect = QRectF(msg_x, rect.top(), rect.right() - msg_x - 8, rect.height())
        rule_hit = next((n for n in self.rule_names if n and n in msg), "")
        if self.highlight and self.highlight in msg:
            self._draw_highlighted(painter, msg_rect, msg, self.highlight)
        elif rule_hit:
            # 监视规则命中：黄色高亮（与搜索的蓝色区分）
            self._draw_highlighted(
                painter, msg_rect, msg, rule_hit, color_key="accent_yellow")
        elif any(e in msg for e in ("✅", "❌", "⚠", "⏱", "▶", "⏸", "✔", "✓", "✗")):
            # 含 emoji → 用主题色 SVG 图标替代
            draw_text_with_emoji(painter, msg_rect, msg, f_m, QColor(tc("text")), 12)
        else:
            painter.setPen(QColor(tc("text")))
            fm = QFontMetrics(f_m)
            elided = fm.elidedText(msg, Qt.ElideRight, int(msg_rect.width()))
            painter.drawText(msg_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        painter.restore()

    @staticmethod
    def _message_of(entry: LogEntry) -> str:
        raw = entry.raw
        # 去掉 "[ts] [LEVEL] " 前缀
        idx = raw.find(f"[{entry.level}]")
        body = raw[idx + len(entry.level) + 2:].lstrip() if idx >= 0 else raw
        # 去掉监视标签前缀 [VAR]/[FUNC]/[PLUGIN]/[API]/[AI]（左侧树已体现分类）
        for tag in ("VAR", "FUNC", "PLUGIN", "API", "AI"):
            prefix = f"[{tag}] "
            if body.startswith(prefix):
                body = body[len(prefix):]
                break
        return body

    def _draw_highlighted(self, painter, rect, msg, kw, color_key="accent_blue"):
        """绘制带关键词高亮的消息（单行）。"""
        f_m = QFont("Consolas", 9)
        fm = QFontMetrics(f_m)
        x = rect.left()
        baseline_rect = QRectF(x, rect.top(), rect.width(), rect.height())
        painter.setPen(QColor(tc("text")))
        pos = 0
        while True:
            i = msg.find(kw, pos)
            if i < 0:
                tail = msg[pos:]
                painter.setPen(QColor(tc("text")))
                if tail:
                    painter.drawText(
                        QRectF(x, rect.top(), rect.right() - x, rect.height()),
                        Qt.AlignLeft | Qt.AlignVCenter, tail)
                break
            before = msg[pos:i]
            if before:
                painter.setPen(QColor(tc("text")))
                painter.drawText(QRectF(x, rect.top(), rect.right() - x, rect.height()),
                                 Qt.AlignLeft | Qt.AlignVCenter, before)
                x += fm.horizontalAdvance(before)
            painter.setPen(QColor(tc(color_key)))
            painter.drawText(QRectF(x, rect.top(), rect.right() - x, rect.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, kw)
            x += fm.horizontalAdvance(kw)
            pos = i + len(kw)
            if x > rect.right():
                break


class LogOutputWidget(QWidget):
    """日志输出区（V2）。"""

    entry_selected = pyqtSignal(object)
    level_changed = pyqtSignal(int)
    count_changed = pyqtSignal(int)

    def __init__(self, log_mgr=None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugLogOutput")
        self._log_mgr = log_mgr
        self._level_index = 0  # 0=全部, 1=DEBUG, 2=INFO, 3=WARN, 4=ERROR
        self._paused = False
        self._auto_scroll = True
        self._pending: list[LogEntry] = []
        self._all_entries: list[LogEntry] = []
        self._search_kw = ""
        self._setup_ui()

    # ── UI ────────────────────────────────────────────────

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行
        header = QWidget()
        header.setObjectName("debugPanelHeader")
        header.setFixedHeight(34)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.setSpacing(8)
        self._title = QLabel("日志输出")
        self._title.setObjectName("debugPanelHeaderTitle")
        self._title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(self._title)
        self._sub = QLabel("")
        self._sub.setObjectName("debugPanelHeaderSub")
        self._sub.setFont(QFont("Consolas", 8))
        self._sub.setVisible(False)
        hl.addWidget(self._sub)
        hl.addStretch()
        self._live_dot = StatusDot("accent_green", 6)
        hl.addWidget(self._live_dot)
        self._live_lbl = QLabel("LIVE")
        self._live_lbl.setObjectName("debugLiveLbl")
        self._live_lbl.setFont(QFont("Consolas", 8, QFont.Bold))
        hl.addWidget(self._live_lbl)
        lay.addWidget(header)

        # ★ 暂停横幅（STATE 14）
        self._pause_banner = QLabel()
        self._pause_banner.setObjectName("debugPauseBanner")
        self._pause_banner.setText("日志刷新已暂停 · 新日志将缓存，恢复后统一追加")
        self._pause_banner.setFixedHeight(26)
        self._pause_banner.setVisible(False)
        lay.addWidget(self._pause_banner)

        # ★ 搜索结果条（STATE 13）
        self._search_bar = QWidget()
        self._search_bar.setObjectName("debugSearchResultBar")
        sbl = QHBoxLayout(self._search_bar)
        sbl.setContentsMargins(12, 2, 12, 2)
        sbl.setSpacing(8)
        self._search_result_lbl = QLabel("")
        self._search_result_lbl.setObjectName("debugSearchResultLbl")
        self._search_result_lbl.setFont(QFont("Consolas", 9))
        sbl.addWidget(self._search_result_lbl, 1)
        self._btn_prev_match = QPushButton("上一个")
        self._btn_prev_match.setObjectName("debugMatchBtn")
        self._btn_prev_match.setCursor(Qt.PointingHandCursor)
        self._btn_prev_match.clicked.connect(self.prev_match)
        sbl.addWidget(self._btn_prev_match)
        self._btn_next_match = QPushButton("下一个")
        self._btn_next_match.setObjectName("debugMatchBtn")
        self._btn_next_match.setCursor(Qt.PointingHandCursor)
        self._btn_next_match.clicked.connect(self.next_match)
        sbl.addWidget(self._btn_next_match)
        self._search_bar.setFixedHeight(30)
        self._search_bar.setVisible(False)
        lay.addWidget(self._search_bar)

        # 列表
        self._list = QListWidget()
        self._list.setObjectName("debugLogList")
        self._list.setAlternatingRowColors(False)
        self._list.setUniformItemSizes(True)
        self._list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self._list.setMouseTracking(True)
        self._delegate = _LogDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.currentItemChanged.connect(self._on_current_changed)
        self._list.setContextMenuPolicy(Qt.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._on_context_menu)
        lay.addWidget(self._list, 1)

        # 空状态
        self._empty = QWidget()
        el = QVBoxLayout(self._empty)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(6)
        el.addStretch()
        self._empty_title = QLabel("暂无日志")
        self._empty_title.setObjectName("debugEmptyTitle")
        self._empty_title.setAlignment(Qt.AlignCenter)
        self._empty_title.setFont(QFont("Microsoft YaHei", 12))
        el.addWidget(self._empty_title)
        self._empty_sub = QLabel("日志已清空 · 新的调试输出将继续追加到此处")
        self._empty_sub.setObjectName("debugEmptySub")
        self._empty_sub.setAlignment(Qt.AlignCenter)
        self._empty_sub.setFont(QFont("Microsoft YaHei", 9))
        el.addWidget(self._empty_sub)
        el.addStretch()
        lay.addWidget(self._empty, 1)
        self._list.setVisible(False)

    # ── 追加 ──────────────────────────────────────────────

    def append_entry(self, entry, structured: LogEntry = None):
        """追加一条日志。entry 可为字符串（兼容旧调用）或 LogEntry。"""
        if isinstance(entry, LogEntry):
            e = entry
        elif structured is not None:
            e = structured
        else:
            e = LogEntry.from_raw(str(entry))

        if self._paused:
            self._pending.append(e)
            self._pause_banner.setText(
                f"日志刷新已暂停 · {len(self._pending)} 条新日志已缓存，恢复后统一追加")
            return

        self._all_entries.append(e)
        if self._passes_filter(e):
            self._add_item(e)
            self._update_header()
            if self._auto_scroll:
                self._list.scrollToBottom()

    def _passes_filter(self, e: LogEntry) -> bool:
        if self._level_index == 0:
            return True
        want = _FILTER_LABELS[self._level_index]
        return e.level == want

    def _add_item(self, e: LogEntry):
        item = QListWidgetItem()
        item.setData(Qt.UserRole, e)
        item.setSizeHint(QSize(0, ROW_H))
        self._list.addItem(item)
        self._list.setVisible(True)
        self._empty.setVisible(False)

    # ── 状态 ──────────────────────────────────────────────

    def _update_header(self):
        n = self._list.count()
        total = len(self._all_entries)
        if self._level_index != 0:
            lvl = _FILTER_LABELS[self._level_index]
            self._title.setText(f"日志输出 · 仅 {lvl}")
            self._sub.setText(f"LEVEL FILTER · {lvl} · {n} MATCHES")
            self._sub.setVisible(True)
        elif self._search_kw:
            hits = self._count_matches()
            self._title.setText(f"日志输出 · 匹配 {hits} / {total} · {self._search_kw}")
            self._sub.setVisible(False)
        else:
            self._title.setText(f"日志输出  {n}")
            self._sub.setVisible(False)
        self.count_changed.emit(n)

    def _count_matches(self) -> int:
        kw = self._search_kw
        if not kw:
            return 0
        c = 0
        for i in range(self._list.count()):
            e = self._list.item(i).data(Qt.UserRole)
            if isinstance(e, LogEntry) and kw in e.raw:
                c += 1
        return c

    def set_paused(self, paused: bool):
        self._paused = paused
        self._pause_banner.setVisible(paused)
        if not paused:
            self._flush_pending()

    def _flush_pending(self):
        if not self._pending:
            return
        pend = self._pending
        self._pending = []
        for e in pend:
            self._all_entries.append(e)
            if self._passes_filter(e):
                self._add_item(e)
        self._update_header()
        if self._auto_scroll:
            self._list.scrollToBottom()

    def set_auto_scroll(self, on: bool):
        self._auto_scroll = on

    def set_level_filter(self, index: int):
        """0=全部, 1=DEBUG, 2=INFO, 3=WARN, 4=ERROR。"""
        self._level_index = index
        self._rebuild()
        self.level_changed.emit(index)

    def _rebuild(self):
        self._list.clear()
        for e in self._all_entries:
            if self._passes_filter(e):
                self._add_item(e)
        has = self._list.count() > 0
        self._list.setVisible(has)
        self._empty.setVisible(not has)
        self._update_header()

    def reload_all(self, entries=None):
        """从 LogManager 全量重载。"""
        if entries is None:
            entries = self._log_mgr.structured_entries if self._log_mgr else []
        self._all_entries = list(entries)
        self._rebuild()

    def clear(self):
        self._all_entries.clear()
        self._pending.clear()
        self._list.clear()
        self._list.setVisible(False)
        self._empty.setVisible(True)
        self._update_header()

    def total_count(self) -> int:
        return len(self._all_entries)

    # ── 搜索 ──────────────────────────────────────────────

    def set_rule_highlights(self, names):
        """设置启用中的监视规则目标名，命中行以黄色高亮该名称。"""
        self._delegate.rule_names = list(names or [])
        self._list.viewport().update()

    def set_search(self, kw: str) -> int:
        """设置搜索关键词，返回匹配数。"""
        self._search_kw = kw
        self._delegate.highlight = kw
        self._rebuild()
        self._list.viewport().update()
        hits = self._count_matches()
        # ★ 搜索结果条（STATE 13）
        self._search_bar.setVisible(bool(kw))
        if kw:
            self._search_result_lbl.setText(
                f"匹配 {hits} 条 · {kw}" if hits else f"无匹配 · {kw}")
        return hits

    def next_match(self):
        if not self._search_kw or self._list.count() == 0:
            return
        cur = self._list.currentRow()
        for i in range(cur + 1, self._list.count()):
            e = self._list.item(i).data(Qt.UserRole)
            if isinstance(e, LogEntry) and self._search_kw in e.raw:
                self._list.setCurrentRow(i)
                self._list.scrollToItem(self._list.item(i))
                return
        # 回绕
        for i in range(0, self._list.count()):
            e = self._list.item(i).data(Qt.UserRole)
            if isinstance(e, LogEntry) and self._search_kw in e.raw:
                self._list.setCurrentRow(i)
                self._list.scrollToItem(self._list.item(i))
                return

    def prev_match(self):
        if not self._search_kw or self._list.count() == 0:
            return
        cur = self._list.currentRow()
        for i in range(cur - 1, -1, -1):
            e = self._list.item(i).data(Qt.UserRole)
            if isinstance(e, LogEntry) and self._search_kw in e.raw:
                self._list.setCurrentRow(i)
                self._list.scrollToItem(self._list.item(i))
                return

    # ── 选中 ──────────────────────────────────────────────

    def _on_current_changed(self, cur, prev):
        if cur is None:
            return
        e = cur.data(Qt.UserRole)
        if e is not None:
            self.entry_selected.emit(e)

    # ── 上下文菜单 ────────────────────────────────────────

    def _on_context_menu(self, pos):
        from PyQt5.QtWidgets import QMenu, QAction, QApplication
        menu = QMenu(self)
        act_copy = QAction("复制此条", self)
        act_copy.triggered.connect(self._copy_current)
        menu.addAction(act_copy)
        act_all = QAction("复制全部", self)
        act_all.triggered.connect(
            lambda: QApplication.clipboard().setText(
                "\n".join(e.raw for e in self._all_entries)))
        menu.addAction(act_all)
        menu.exec_(self._list.mapToGlobal(pos))

    def _copy_current(self):
        from PyQt5.QtWidgets import QApplication
        cur = self._list.currentItem()
        if cur:
            e = cur.data(Qt.UserRole)
            if isinstance(e, LogEntry):
                QApplication.clipboard().setText(e.raw)
