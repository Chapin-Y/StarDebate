"""日志管理器 — 日志写入、导出、自动清理

LogManager 负责：
  - 将日志条目写入 docs/log/debug_YYYYMMDD_HHMMSS.log
  - 持久文件句柄 + 批量缓冲（满 64 行或 200ms flush，ERROR 立即 flush）
  - 内存只保留最近 2000 条环形缓冲（供导出与调试台）
  - 所有写入文本统一脱敏
  - 启动时自动清理超过 7 天的旧 debug_*.log
  - 导出当前会话日志到指定文件
"""

import os
import time
import threading
from collections import deque
from datetime import datetime
from typing import Callable, Optional

from .log_entry import LogEntry
from .log_sanitizer import sanitize_text


class LogManager:
    """调试台日志管理器"""

    LOG_DIR = "docs/log"  # 相对于项目根目录
    LOG_PREFIX = "debug_"
    LOG_SUFFIX = ".log"
    MAX_AGE_DAYS = 7

    # 性能与内存边界
    MAX_MEMORY_ENTRIES = 2000      # 内存环形缓冲上限
    FLUSH_BATCH_LINES = 64         # 缓冲满多少行强制落盘
    FLUSH_INTERVAL = 0.2           # 定时落盘间隔（秒）

    def __init__(self, project_root: str):
        self._project_root = project_root
        self._log_dir = os.path.join(project_root, self.LOG_DIR)
        self._log_path: Optional[str] = None
        self._entries: deque = deque(maxlen=self.MAX_MEMORY_ENTRIES)
        self._structured_entries: deque = deque(maxlen=self.MAX_MEMORY_ENTRIES)
        self._log_callback: Optional[Callable[[str], None]] = None

        # 写盘状态
        self._lock = threading.RLock()
        self._file = None
        self._buffer: list[str] = []
        self._last_flush = time.time()
        self._flush_thread: Optional[threading.Thread] = None
        self._flush_stop = threading.Event()

        # 确保日志目录存在
        os.makedirs(self._log_dir, exist_ok=True)

        # 创建本次会话的日志文件
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._log_path = os.path.join(
            self._log_dir, f"{self.LOG_PREFIX}{timestamp}{self.LOG_SUFFIX}"
        )

    # ── 属性 ──────────────────────────────────────────────────

    @property
    def log_path(self) -> str:
        return self._log_path or ""

    @property
    def log_dir(self) -> str:
        return self._log_dir

    @property
    def entries(self) -> list[str]:
        """最近 MAX_MEMORY_ENTRIES 条日志（时间正序的副本）。"""
        with self._lock:
            return list(self._entries)

    @property
    def structured_entries(self) -> list[LogEntry]:
        """结构化日志条目只读视图（供详情面板与导出使用）。"""
        with self._lock:
            return list(self._structured_entries)

    def set_log_callback(self, callback: Callable[[str], None]):
        """设置日志追加回调（用于 UI 实时刷新）。"""
        self._log_callback = callback

    # ── 日志写入 ──────────────────────────────────────────────

    def log(self, level: str, message: str, source: str = "", target: str = ""):
        """记录一条日志。

        Args:
            level: 日志级别 (INFO/WARN/ERROR/DEBUG)
            message: 日志内容
            source: 来源（模块名或监视标签，可选，供结构化详情展示）
            target: 关联监视目标名（可选）
        """
        # 统一脱敏（幂等，所有落盘/内存/回调文本均不含敏感信息）
        message = sanitize_text(message, self._project_root)

        now = datetime.now()
        timestamp = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
        entry = f"[{timestamp}] [{level}] {message}"

        # 自动解析监视标签与目标名（调用方未显式传入时）
        if not source or not target:
            src, tgt = self._parse_tag(message)
            source = source or src
            target = target or tgt

        with self._lock:
            self._entries.append(entry)
            self._structured_entries.append(
                LogEntry(time=timestamp, level=level, source=source, target=target, raw=entry)
            )

            # 写入缓冲（持久句柄首次写时打开）
            self._buffer.append(entry + "\n")
            self._ensure_flush_thread_locked()
            if level == "ERROR" or len(self._buffer) >= self.FLUSH_BATCH_LINES:
                self._flush_locked()
            elif time.time() - self._last_flush >= self.FLUSH_INTERVAL:
                self._flush_locked()

        # 通知 UI 回调（锁外调用，避免回调重入死锁）
        if self._log_callback:
            try:
                self._log_callback(entry)
            except Exception:
                pass

    # ── 写盘与缓冲 ────────────────────────────────────────────

    def _ensure_flush_thread_locked(self):
        if self._flush_thread is not None and self._flush_thread.is_alive():
            return
        self._flush_stop.clear()
        self._flush_thread = threading.Thread(
            target=self._flush_loop, daemon=True, name="LogManagerFlush"
        )
        self._flush_thread.start()

    def _flush_loop(self):
        """定时把缓冲写入文件（200ms 窗口；ERROR 在 log() 内即时落盘）。"""
        interval = self.FLUSH_INTERVAL / 2.0
        while not self._flush_stop.wait(interval):
            try:
                with self._lock:
                    if self._buffer and (
                        time.time() - self._last_flush >= self.FLUSH_INTERVAL
                    ):
                        self._flush_locked()
            except Exception:
                pass

    def _ensure_file_locked(self):
        if self._file is None and self._log_path:
            try:
                self._file = open(self._log_path, "a", encoding="utf-8")
            except OSError:
                self._file = None
        return self._file is not None

    def _flush_locked(self):
        self._last_flush = time.time()
        if not self._buffer:
            return
        if not self._ensure_file_locked():
            return
        chunk = "".join(self._buffer)
        try:
            self._file.write(chunk)
            self._file.flush()
            self._buffer.clear()
        except OSError:
            pass

    def flush(self):
        """强制落盘所有缓冲日志。"""
        with self._lock:
            self._flush_locked()

    def close(self):
        """停止定时刷新、落盘并关闭文件句柄。"""
        with self._lock:
            self._flush_locked()
            if self._file is not None:
                try:
                    self._file.close()
                except OSError:
                    pass
                self._file = None
        self._flush_stop.set()
        t = self._flush_thread
        if t is not None and t.is_alive():
            try:
                t.join(timeout=1.0)
            except Exception:
                pass
        self._flush_thread = None

    @staticmethod
    def _parse_tag(message: str) -> tuple:
        """从 "[TAG] rest" 形式的消息中解析 (标签, 目标名)。

        目标名取标签之后的第一个 token（如 PluginManager.load / auth.login）。
        """
        import re
        m = re.match(r"\[(VAR|FUNC|PLUGIN|API|AI)\]\s*(.*)", message)
        if not m:
            return "", ""
        tag = m.group(1)
        rest = m.group(2).lstrip()
        # API/插件日志带 [OK]/[ERR]/[ON]/[OFF] 状态标记，先剥离再取名
        rest = re.sub(r"^\[[A-Z]{2,6}\]\s*", "", rest)
        # 变量日志形如 "ai_state.py:1 → counter = 5"，目标应取箭头后的变量名
        if tag == "VAR" and "→" in rest:
            rest = rest.split("→", 1)[1].lstrip()
        name = ""
        nm = re.match(r"([\w\.\:\/\-\u4e00-\u9fa5]+)", rest)
        if nm:
            name = nm.group(1)
        # 跳过纯状态词作为目标名
        if name.lower() in ("ok", "fail", "success", "error"):
            name = ""
        return tag, name

    def info(self, message: str, source: str = "", target: str = ""):
        self.log("INFO", message, source=source, target=target)

    def warn(self, message: str, source: str = "", target: str = ""):
        self.log("WARN", message, source=source, target=target)

    def error(self, message: str, source: str = "", target: str = ""):
        self.log("ERROR", message, source=source, target=target)

    def debug(self, message: str, source: str = "", target: str = ""):
        self.log("DEBUG", message, source=source, target=target)

    # ── 日志导出 ──────────────────────────────────────────────

    def export_log(self, export_path: Optional[str] = None) -> str:
        """导出当前会话日志到指定文件。

        Args:
            export_path: 目标文件路径，为 None 时使用默认路径

        Returns:
            实际保存的文件路径
        """
        if export_path is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            export_path = os.path.join(
                self._log_dir, f"export_{timestamp}.log"
            )

        try:
            with open(export_path, "w", encoding="utf-8") as f:
                for entry in self.entries:
                    f.write(sanitize_text(entry, self._project_root) + "\n")
            return export_path
        except OSError:
            return ""

    # ── 自动清理 ──────────────────────────────────────────────

    def auto_clean(self) -> int:
        """自动清理超过 MAX_AGE_DAYS 天的旧日志文件。

        仅删除 debug_*.log 文件，保留其他文件（如 .md 文档）。

        Returns:
            删除的文件数量
        """
        if not os.path.isdir(self._log_dir):
            return 0

        cutoff = time.time() - self.MAX_AGE_DAYS * 24 * 3600
        deleted = 0

        try:
            for fname in os.listdir(self._log_dir):
                if not (fname.startswith(self.LOG_PREFIX) and fname.endswith(self.LOG_SUFFIX)):
                    continue

                fpath = os.path.join(self._log_dir, fname)
                try:
                    mtime = os.path.getmtime(fpath)
                except OSError:
                    continue

                if mtime < cutoff:
                    try:
                        os.remove(fpath)
                        deleted += 1
                    except OSError:
                        pass
        except OSError:
            pass

        return deleted

    def manual_clean(self) -> int:
        """手动触发清理（与 auto_clean 相同逻辑）。"""
        return self.auto_clean()

    # ── 日志查询 ──────────────────────────────────────────────

    def get_entries_by_level(self, level: str) -> list[str]:
        """按级别筛选日志条目。"""
        pattern = f"[{level}]"
        return [e for e in self.entries if pattern in e]

    def get_entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    def get_structured_entries(self, level: str = None, source: str = None) -> list[LogEntry]:
        """按结构化字段筛选日志条目（供详情面板与结构化导出使用）。

        Args:
            level: 可选，仅返回该级别的条目
            source: 可选，仅返回该来源（监视标签）的条目
        """
        result = self.structured_entries
        if level:
            result = [e for e in result if e.level == level]
        if source:
            result = [e for e in result if e.source == source]
        return result
