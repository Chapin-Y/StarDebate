"""日志流页 — LogStreamWidget（改版：日志页 = .log 文件日志流）

尾随 `.log` 文件增量读取并实时展示，功能与改版前「日志」页一致：
    默认跟随主程序 `StarDebate_app._log_path`，可手动切换其他 .log 文件；
    支持暂停 / 自动滚动 / 搜索 / 级别筛选（本改版新增级别筛选）。

机制：
- 200ms QTimer 轮询 + seek 增量读取（复用 tool_runner 的 UTF-8 增量解码模式）
- **句柄常驻**：只在打开/轮转时 open 一次，轮询走 os.stat + seek/read 增量读取。
  不能每轮 open 一次 —— 底层 audithook 会为每次 open 记一条 [NATIVE] [audit]，
  5 次/秒的 open 会把审计日志刷屏，且这些新日志又立刻被本控件读到（自激循环）。
- 首次打开回读尾部约 256KB、最多 MAX_LINES 行
- 检测 inode / size 变小 → 判定轮转或截断，关闭旧句柄后重新加载尾部
- 行渲染复用 LogOutputWidget 的 _LogDelegate（时间戳/级别徽章/消息三段式）
- 所有读入行保存在 `_all_lines`，搜索/级别筛选时据此重建列表（不重新读文件）

暂停 / 自动滚动 / 搜索 / 级别筛选由窗口工具栏按当前视图调用对应 setter。
"""

from __future__ import annotations

import os
from pathlib import Path

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QListWidget, QListWidgetItem, QFileDialog,
)
from PyQt5.QtCore import Qt, QSize, QTimer, pyqtSignal
from PyQt5.QtGui import QFont

from ..log_entry import LogEntry
from .log_output_widget import _LogDelegate, ROW_H

MAX_LINES = 1000
TAIL_BYTES = 256 * 1024
POLL_MS = 200
_LEVEL_NAMES = ["DEBUG", "INFO", "WARN", "ERROR"]


class LogStreamWidget(QWidget):
    """日志页：尾随 .log 文件的实时视图。"""

    count_changed = pyqtSignal(int)
    file_changed = pyqtSignal(str)
    entry_selected = pyqtSignal(object)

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
        self._levels: set[str] = set()   # 空集 = 全部级别
        self._all_lines: list[str] = []  # 已读入的原始行（供筛选重建）
        self._setup_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    # ── UI ────────────────────────────────────────────────

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._list = QListWidget()
        self._list.setObjectName("debugLogStreamList")
        self._list.setUniformItemSizes(True)
        self._list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self._list.setMouseTracking(True)
        self._delegate = _LogDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.currentItemChanged.connect(self._on_current_changed)
        lay.addWidget(self._list, 1)

        self._empty = QWidget()
        self._empty.setObjectName("debugLogEmpty")
        el = QVBoxLayout(self._empty)
        el.setContentsMargins(32, 0, 32, 0)
        el.setSpacing(6)
        el.addStretch()
        self._empty_title = QLabel("暂无日志文件")
        self._empty_title.setObjectName("debugEmptyTitle")
        self._empty_title.setAlignment(Qt.AlignCenter)
        self._empty_title.setFont(QFont("Microsoft YaHei", 13))
        el.addWidget(self._empty_title)
        self._empty_sub = QLabel("选择 .log 文件后开始实时尾随")
        self._empty_sub.setObjectName("debugEmptySub")
        self._empty_sub.setAlignment(Qt.AlignCenter)
        self._empty_sub.setFont(QFont("Microsoft YaHei", 11))
        el.addWidget(self._empty_sub)
        el.addStretch()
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
            self._all_lines = []
            self._list.clear()
            self._list.hide()
            self._empty.show()
            self.file_changed.emit("")
            self.count_changed.emit(0)
            return
        self._close_handle()
        self._path = path
        self._pos = 0
        self._inode = None
        self._pending_bytes = b""
        self.file_changed.emit(path)
        self._load_tail()
        self._timer.start()

    def choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择日志文件", self._path or str(Path.cwd()),
            "日志文件 (*.log);;所有文件 (*)")
        if path:
            self.open_file(path)
        return path

    # 兼容旧名
    def _choose_file(self):
        return self.choose_file()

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
        lines = [ln.rstrip("\r") for ln in lines if ln.strip()][-MAX_LINES:]
        self._all_lines = lines
        self._rebuild()

    # ── 轮询 ──────────────────────────────────────────────

    def _poll(self):
        if not self._path:
            return
        try:
            st = os.stat(self._path)
        except OSError:
            self._close_handle()
            self._timer.stop()
            return
        rotated = (self._inode is not None and st.st_ino != self._inode) or \
                  (st.st_size < self._pos)
        if rotated:
            self._load_tail()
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
            if not line.strip():
                continue
            self._all_lines.append(line)
            entry = LogEntry.from_raw(line)
            if self._passes(entry):
                self._append_item(entry)
        self._trim()
        if self._auto_scroll and not self._paused:
            self._list.scrollToBottom()
        self.count_changed.emit(self._list.count())

    # ── 筛选 / 重建 ───────────────────────────────────────

    def _passes(self, entry: LogEntry) -> bool:
        if self._search_kw and self._search_kw not in entry.raw:
            return False
        if self._levels and entry.level not in self._levels:
            return False
        return True

    def _append_item(self, entry: LogEntry):
        item = QListWidgetItem()
        item.setData(Qt.UserRole, entry)
        item.setSizeHint(QSize(0, ROW_H))
        self._list.addItem(item)

    def _rebuild(self):
        """按当前搜索词 / 级别筛选重建列表（不重读文件）。"""
        self._list.clear()
        for line in self._all_lines:
            entry = LogEntry.from_raw(line)
            if self._passes(entry):
                self._append_item(entry)
        has = self._list.count() > 0
        self._list.setVisible(has)
        self._empty.setVisible(not has)
        self._scroll_bottom()
        self.count_changed.emit(self._list.count())

    def _trim(self):
        over = len(self._all_lines) - MAX_LINES
        if over > 0:
            self._all_lines = self._all_lines[over:]
        over = self._list.count() - MAX_LINES
        for _ in range(max(0, over)):
            self._list.takeItem(0)

    def _scroll_bottom(self):
        if self._auto_scroll and not self._paused:
            self._list.scrollToBottom()

    def closeEvent(self, event):
        self._timer.stop()
        self._close_handle()
        super().closeEvent(event)

    # ── 工具栏 setter（按视图调用）──────────────────────────

    def set_paused(self, paused: bool):
        self._paused = bool(paused)
        if not paused:
            self._scroll_bottom()

    def set_auto_scroll(self, on: bool):
        self._auto_scroll = bool(on)
        if on:
            self._scroll_bottom()

    def set_search(self, kw: str) -> int:
        self._search_kw = kw.strip()
        self._delegate.highlight = self._search_kw
        self._rebuild()
        return self._list.count()

    def set_levels(self, levels):
        """多选级别筛选；空集合或全部四个级别都视为「全部」。"""
        lv = {str(x).upper() for x in (levels or []) if x}
        lv &= set(_LEVEL_NAMES)
        if not lv or lv == set(_LEVEL_NAMES):
            self._levels = set()
        else:
            self._levels = lv
        self._rebuild()

    def active_levels(self) -> set:
        return set(self._levels)

    def level_counts(self) -> dict:
        """返回 {0: 全部数, 1: DEBUG, 2: INFO, 3: WARN, 4: ERROR}。"""
        counts = {0: len(self._all_lines)}
        entries = [LogEntry.from_raw(line) for line in self._all_lines]
        for i, lvl in enumerate(_LEVEL_NAMES, 1):
            counts[i] = sum(1 for e in entries if e.level == lvl)
        return counts

    def set_rule_highlights(self, names):
        self._delegate.rule_names = list(names or [])
        self._list.viewport().update()

    def current_entry(self):
        cur = self._list.currentItem()
        if cur is None:
            return None
        return cur.data(Qt.UserRole)

    def _on_current_changed(self, cur, prev):
        if cur is None:
            return
        e = cur.data(Qt.UserRole)
        if e is not None:
            self.entry_selected.emit(e)

    def is_tailing(self) -> bool:
        return bool(self._path) and self._timer.isActive()

    # ── 生命周期 ──────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        if not self._path:
            self.open_default()
        elif not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()
        self._close_handle()  # 释放句柄，避免长时间占用日志文件
