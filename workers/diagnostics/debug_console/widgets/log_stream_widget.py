"""日志流页 — LogStreamWidget

尾随 `.log` 文件增量读取并实时展示，与调试页（内存日志）独立。
默认跟随主程序 `StarDebate_app._log_path`，可手动切换其他 .log 文件。

机制：
- 200ms QTimer 轮询 + seek 增量读取（复用 tool_runner 的 UTF-8 增量解码模式）
- **句柄常驻**：只在打开/轮转时 open 一次，轮询走 os.stat + seek/read 增量读取。
  不能每轮 open 一次 —— 底层 audithook 会为每次 open 记一条 [NATIVE] [audit]，
  5 次/秒的 open 会把审计日志刷屏，且这些新日志又立刻被本控件读到（自激循环）。
- 首次打开回读尾部约 256KB、最多 MAX_LINES 行
- 检测 inode / size 变小 → 判定轮转或截断，关闭旧句柄后重新加载尾部
- 行渲染复用 LogOutputWidget 的 _LogDelegate（时间戳/级别徽章/消息三段式）

暂停 / 自动滚动 / 搜索由窗口工具栏按当前页调用对应 setter。
"""

from __future__ import annotations

import os
from pathlib import Path

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QFileDialog,
)
from PyQt5.QtCore import Qt, QSize, QTimer, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from ..log_entry import LogEntry
from .log_output_widget import _LogDelegate, ROW_H
from .debug_ui_kit import StatusDot

MAX_LINES = 1000
TAIL_BYTES = 256 * 1024
POLL_MS = 200


class LogStreamWidget(QWidget):
    """日志页：尾随 .log 文件的实时视图。"""

    count_changed = pyqtSignal(int)
    file_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugLogStream")
        self._path = ""
        self._pos = 0
        self._inode = None
        self._decoder = "utf-8"
        self._pending_bytes = b""
        self._fh = None
        self._paused = False
        self._auto_scroll = True
        self._search_kw = ""
        self._setup_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    # ── UI ────────────────────────────────────────────────

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        # 文件栏
        bar = QHBoxLayout()
        self._dot = StatusDot("accent_green", 7)
        bar.addWidget(self._dot)
        self._file_label = QLabel("未选择日志文件")
        self._file_label.setObjectName("debugLogStreamFile")
        self._file_label.setFont(QFont("Consolas", 9))
        bar.addWidget(self._file_label, 1)
        btn = QPushButton("切换文件")
        btn.setObjectName("debugGhostBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self._choose_file)
        bar.addWidget(btn)
        self._status = QLabel("")
        self._status.setObjectName("debugLogStreamStatus")
        self._status.setFont(QFont("Microsoft YaHei", 9))
        bar.addWidget(self._status)
        lay.addLayout(bar)

        # 暂停缓存横幅
        self._pause_banner = QLabel("日志流已暂停 · 恢复后继续")
        self._pause_banner.setObjectName("debugPauseBanner")
        self._pause_banner.hide()
        lay.addWidget(self._pause_banner)

        # 列表（复用调试页 delegate）
        self._list = QListWidget()
        self._list.setObjectName("debugLogStreamList")
        self._delegate = _LogDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        lay.addWidget(self._list, 1)

        self._empty = QLabel("选择 .log 文件后开始实时尾随")
        self._empty.setObjectName("debugEmptySub")
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.setFont(QFont("Microsoft YaHei", 10))
        lay.addWidget(self._empty, 1)
        self._list.hide()

    # ── 文件 ──────────────────────────────────────────────

    def _default_path(self) -> str:
        """默认尾随主程序当前日志：StarDebate_app._log_path。"""
        try:
            from PyQt5.QtWidgets import QApplication
            for w in QApplication.topLevelWidgets():
                p = getattr(w, "_log_path", None)
                if p and os.path.isfile(p):
                    return p
        except Exception:
            pass
        return ""

    def open_default(self):
        self.open_file(self._default_path())

    def open_file(self, path: str):
        if not path or not os.path.isfile(path):
            self._close_handle()
            self._path = ""
            self._timer.stop()
            self._file_label.setText("未选择日志文件（文件不存在）")
            self._list.clear()
            self._list.hide()
            self._empty.show()
            return
        self._close_handle()
        self._path = path
        self._pos = 0
        self._inode = None
        self._pending_bytes = b""
        self._file_label.setText(os.path.basename(path))
        self.file_changed.emit(path)
        self._load_tail()
        self._timer.start()
        self._update_status()

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择日志文件", self._path or str(Path.cwd()),
            "日志文件 (*.log);;所有文件 (*)")
        if path:
            self.open_file(path)

    def _close_handle(self):
        """关闭常驻读句柄（切换文件 / 隐藏 / 轮转时调用）。"""
        fh, self._fh = getattr(self, "_fh", None), None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def _ensure_handle(self) -> bool:
        """确保读句柄可用；仅在缺失时 open 一次。"""
        if getattr(self, "_fh", None) is not None:
            return True
        if not self._path:
            return False
        try:
            self._fh = open(self._path, "rb")
        except OSError:
            self._fh = None
            return False
        return True

    def _load_tail(self):
        """回读尾部 TAIL_BYTES / MAX_LINES 行，并把 _pos 设为 EOF。"""
        self._list.clear()
        try:
            st = os.stat(self._path)
            self._inode = st.st_ino
            if not self._ensure_handle():
                return
            f = self._fh
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            chunk = f.read()
            self._pos = f.tell()
        except (OSError, ValueError):
            self._close_handle()
            return
        text = chunk.decode("utf-8", errors="replace")
        lines = text.split("\n")
        # 回读起点可能在行中间，丢弃第一截
        if size > TAIL_BYTES and lines:
            lines = lines[1:]
        lines = [ln for ln in lines if ln.strip()][-MAX_LINES:]
        for line in lines:
            self._add_line(line)
        self._trim()
        self._list.show()
        self._empty.hide()
        self._scroll_bottom()
        self.count_changed.emit(self._list.count())

    # ── 轮询 ──────────────────────────────────────────────

    def _poll(self):
        if not self._path:
            return
        try:
            st = os.stat(self._path)
        except OSError:
            self._close_handle()
            self._timer.stop()
            self._status.setText("文件已移除")
            return
        rotated = (self._inode is not None and st.st_ino != self._inode) or \
                  (st.st_size < self._pos)
        if rotated:
            self._load_tail()
            self._status.setText("检测到文件更新，已重新加载")
            return

        if st.st_size <= self._pos:
            return  # 无新内容：不读文件、不打开句柄

        if not self._ensure_handle():
            return
        chunk = b""
        try:
            self._fh.seek(self._pos)
            chunk = self._fh.read()
            self._pos = self._fh.tell()
        except (OSError, ValueError):
            self._close_handle()
            return
        if not chunk:
            return

        text = (self._pending_bytes + chunk).decode("utf-8", errors="replace")
        # 保留末截可能不完整的 UTF-8 序列
        lines = text.split("\n")
        self._pending_bytes = lines.pop().encode("utf-8") if lines else b""
        for line in lines:
            line = line.rstrip("\r")
            if line.strip():
                self._add_line(line)
        self._trim()
        if self._auto_scroll and not self._paused:
            self._list.scrollToBottom()
        self.count_changed.emit(self._list.count())

    def _add_line(self, line: str):
        if self._search_kw and self._search_kw not in line:
            return
        entry = LogEntry.from_raw(line)
        item = QListWidgetItem()
        item.setData(Qt.UserRole, entry)
        item.setSizeHint(QSize(0, ROW_H))
        self._list.addItem(item)

    def _trim(self):
        over = self._list.count() - MAX_LINES
        for _ in range(max(0, over)):
            self._list.takeItem(0)

    def _scroll_bottom(self):
        if self._auto_scroll and not self._paused:
            self._list.scrollToBottom()

    def _update_status(self):
        self._status.setText("实时尾随中" if self._timer.isActive() else "已停止")

    def closeEvent(self, event):
        self._timer.stop()
        self._close_handle()
        super().closeEvent(event)

    # ── 工具栏 setter（按页调用）──────────────────────────

    def set_paused(self, paused: bool):
        self._paused = bool(paused)
        self._pause_banner.setVisible(paused)
        if not paused:
            self._scroll_bottom()

    def set_auto_scroll(self, on: bool):
        self._auto_scroll = bool(on)
        if on:
            self._scroll_bottom()

    def set_search(self, kw: str):
        self._search_kw = kw.strip()
        self._delegate.highlight = self._search_kw
        self._list.clear()
        if self._path:
            self._load_tail()

    # ── 生命周期 ──────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        if not self._path:
            self.open_default()
        elif not self._timer.isActive():
            self._timer.start()
        self._update_status()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()
        self._close_handle()  # 释放句柄，避免长时间占用日志文件
