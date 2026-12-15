"""日志视图 — LogsView（日志页 = .log 文件日志流）

功能与改版前「日志」页一致：
    标题行 50px：图标 + 「日志」+ 计数徽章 + LIVE/PAUSED 胶囊
                 右侧：文件名 + 尾随状态 + 「切换文件」按钮
    暂停横幅 / 搜索结果条（按需显示）
    列头 34px：时间戳(150) | 级别(88) | 消息(弹性)
    列表：LogStreamWidget（尾随 .log 文件，默认跟随主程序日志）
    页脚 34px：单击日志行查看详情 · DEBUG / INFO / WARN / ERROR

日志详情由窗口统一承载的右侧抽屉（LogDetailWidget）展示。
"""

from __future__ import annotations

import os

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics

from .. import ui_metrics as M
from .log_stream_widget import LogStreamWidget
from .debug_ui_kit import StatusDot, icon

_FILE_LABEL_W = 220


class LogsView(QWidget):
    """日志视图（.log 文件日志流 + 头部文件栏）。"""

    entry_selected = pyqtSignal(object)
    count_changed = pyqtSignal(int)

    def __init__(self, log_mgr=None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugLogsView")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._log_mgr = log_mgr
        self._search_kw = ""
        self._paused = False
        self._setup_ui()

        self.log_stream.entry_selected.connect(self.entry_selected.emit)
        self.log_stream.count_changed.connect(self._on_count_changed)
        self.log_stream.file_changed.connect(self._on_file_changed)

    # ── UI ────────────────────────────────────────────────

    def _setup_ui(self):
        self.log_stream = LogStreamWidget()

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
        self._icon_lbl.setPixmap(icon("log.svg", 20, "accent_blue").pixmap(20, 20))
        hl.addWidget(self._icon_lbl)
        self._title = QLabel("日志")
        self._title.setObjectName("debugPaneTitle")
        self._title.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
        hl.addWidget(self._title)
        self._count_badge = QLabel("0")
        self._count_badge.setObjectName("debugCountBadge")
        self._count_badge.setAlignment(Qt.AlignCenter)
        self._count_badge.setMinimumWidth(24)
        self._count_badge.setFixedHeight(22)
        self._count_badge.setFont(QFont("Consolas", 10))
        hl.addWidget(self._count_badge)

        # LIVE 胶囊
        self._live_pill = QFrame()
        self._live_pill.setObjectName("debugLivePill")
        self._live_pill.setAttribute(Qt.WA_StyledBackground, True)
        self._live_pill.setFixedHeight(24)
        ll = QHBoxLayout(self._live_pill)
        ll.setContentsMargins(8, 0, 8, 0)
        ll.setSpacing(6)
        self._live_dot = StatusDot("accent_green", 7)
        ll.addWidget(self._live_dot)
        self._live_lbl = QLabel("LIVE")
        self._live_lbl.setObjectName("debugLiveLbl")
        self._live_lbl.setFont(QFont("Consolas", 10))
        ll.addWidget(self._live_lbl)
        hl.addWidget(self._live_pill)

        hl.addStretch()

        # 文件名 + 尾随状态 + 切换文件（与改版前日志页文件栏一致）
        self._file_lbl = QLabel("未选择日志文件")
        self._file_lbl.setObjectName("debugLogFileLbl")
        self._file_lbl.setFont(QFont("Consolas", 11))
        self._file_lbl.setFixedWidth(_FILE_LABEL_W)
        hl.addWidget(self._file_lbl)

        self._status_lbl = QLabel("")
        self._status_lbl.setObjectName("debugLogStatusLbl")
        self._status_lbl.setFont(QFont("Microsoft YaHei", 10))
        hl.addWidget(self._status_lbl)

        self._btn_file_pick = QPushButton("切换文件")
        self._btn_file_pick.setObjectName("debugFileBtn")
        self._btn_file_pick.setCursor(Qt.PointingHandCursor)
        self._btn_file_pick.setFixedHeight(30)
        self._btn_file_pick.setIcon(icon("folder.svg", 16, "subtext"))
        self._btn_file_pick.clicked.connect(self.log_stream.choose_file)
        hl.addWidget(self._btn_file_pick)
        lay.addWidget(header)

        # 暂停横幅
        self._pause_banner = QLabel("日志流已暂停 · 恢复后继续")
        self._pause_banner.setObjectName("debugPauseBanner")
        self._pause_banner.setFixedHeight(26)
        self._pause_banner.setVisible(False)
        lay.addWidget(self._pause_banner)

        # 搜索结果条
        self._search_bar = QWidget()
        self._search_bar.setObjectName("debugSearchResultBar")
        sbl = QHBoxLayout(self._search_bar)
        sbl.setContentsMargins(16, 2, 16, 2)
        sbl.setSpacing(8)
        self._search_result_lbl = QLabel("")
        self._search_result_lbl.setObjectName("debugSearchResultLbl")
        self._search_result_lbl.setFont(QFont("Consolas", 10))
        sbl.addWidget(self._search_result_lbl, 1)
        self._search_bar.setFixedHeight(30)
        self._search_bar.setVisible(False)
        lay.addWidget(self._search_bar)

        # 列头 34px
        cols = QWidget()
        cols.setObjectName("debugLogColumns")
        cols.setFixedHeight(M.LOG_HEADER_H)
        cl = QHBoxLayout(cols)
        cl.setContentsMargins(M.LOG_PAD_X, 0, M.LOG_PAD_X, 0)
        cl.setSpacing(M.COL_GAP)
        for text, width in (("时间戳", M.TS_W), ("级别", M.LEVEL_COL_W)):
            lbl = QLabel(text)
            lbl.setObjectName("debugLogColLabel")
            lbl.setFont(QFont("Microsoft YaHei", 10))
            lbl.setFixedWidth(width)
            cl.addWidget(lbl)
        msg_lbl = QLabel("消息")
        msg_lbl.setObjectName("debugLogColLabel")
        msg_lbl.setFont(QFont("Microsoft YaHei", 10))
        cl.addWidget(msg_lbl, 1)
        lay.addWidget(cols)

        # 列表本体（.log 文件日志流）
        lay.addWidget(self.log_stream, 1)

        # 页脚 34px
        foot = QWidget()
        foot.setObjectName("debugLogFoot")
        foot.setFixedHeight(M.LOG_FOOT_H)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(M.LOG_PAD_X, 0, M.LOG_PAD_X, 0)
        self._foot_lbl = QLabel("单击日志行查看详情")
        self._foot_lbl.setObjectName("debugLogFootLbl")
        self._foot_lbl.setFont(QFont("Microsoft YaHei", 10))
        fl.addWidget(self._foot_lbl)
        fl.addStretch()
        self._foot_levels = QLabel("DEBUG / INFO / WARN / ERROR")
        self._foot_levels.setObjectName("debugLogFootLbl")
        self._foot_levels.setFont(QFont("Microsoft YaHei", 10))
        fl.addWidget(self._foot_levels)
        lay.addWidget(foot)

    # ── 文件信息 ──────────────────────────────────────────

    def _on_count_changed(self, n):
        if n == 0:
            self._foot_lbl.setText("单击日志行查看详情")
        self._count_badge.setText(str(n))
        self.count_changed.emit(n)

    def _on_file_changed(self, path: str):
        self._set_file_label(path)
        self._refresh_status()

    def _set_file_label(self, path: str):
        name = os.path.basename(path) if path else "未选择日志文件"
        fm = QFontMetrics(self._file_lbl.font())
        self._file_lbl.setText(fm.elidedText(name, Qt.ElideMiddle, _FILE_LABEL_W))
        self._file_lbl.setToolTip(path or "")

    def _refresh_status(self):
        if not self.log_stream._path:
            self._status_lbl.setText("未选择文件")
        else:
            self._status_lbl.setText(
                "实时尾随中" if self.log_stream.is_tailing() else "已停止")

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_status()

    # ── 工具栏 setter ─────────────────────────────────────

    def set_paused(self, paused: bool):
        self._paused = bool(paused)
        self._pause_banner.setVisible(paused)
        self._live_lbl.setText("PAUSED" if paused else "LIVE")
        self._live_lbl.setProperty("paused", "true" if paused else "false")
        self._live_dot.set_color("accent_yellow" if paused else "accent_green")
        for w in (self._live_lbl, self._live_pill):
            w.style().unpolish(w)
            w.style().polish(w)
        self.log_stream.set_paused(paused)
        self._refresh_status()

    def set_auto_scroll(self, on: bool):
        self.log_stream.set_auto_scroll(on)

    def set_search(self, kw: str) -> int:
        self._search_kw = kw.strip()
        hits = self.log_stream.set_search(self._search_kw)
        self._sync_search_bar(hits)
        return hits

    def _sync_search_bar(self, hits: int = None):
        kw = self._search_kw
        self._search_bar.setVisible(bool(kw))
        if not kw:
            return
        if hits is None:
            hits = self.log_stream._list.count()
        self._search_result_lbl.setText(
            f"匹配 {hits} 条 · {kw}" if hits else f"无匹配 · {kw}")

    def set_levels(self, levels):
        self.log_stream.set_levels(levels)

    def active_levels(self) -> set:
        return self.log_stream.active_levels()

    def level_counts(self) -> dict:
        return self.log_stream.level_counts()

    def set_rule_highlights(self, names):
        self.log_stream.set_rule_highlights(names)

    def current_entry(self):
        return self.log_stream.current_entry()

    def refresh_theme(self):
        self._icon_lbl.setPixmap(icon("log.svg", 20, "accent_blue").pixmap(20, 20))
        self._btn_file_pick.setIcon(icon("folder.svg", 16, "subtext"))
