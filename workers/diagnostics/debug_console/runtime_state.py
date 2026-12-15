"""运行时状态快照 — RuntimeStateWriter

主进程后台线程，每 2 秒把脱敏后的关键运行状态原子写入
docs/log/runtime_state.json，并每 5 秒把守护日志环快照发往 LogService。

字段（全部脱敏，不含用户内容）：
  - lifecycle: 启动阶段 / 版本 / 主题 / 运行时长
  - context:   当前项目 / 当前辩论标识 / 活动页面类别
  - tasks:     起居注活动操作链
  - resources: RSS / 线程数 / 句柄数 / 日志队列积压
  - health:    心跳延迟 / 最近一条 error/warn 脱敏摘要

崩溃时即使主进程被强杀/段错误，LogService 仍可读到最后一个完整快照。
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from typing import Optional

from .log_sanitizer import sanitize_obj, sanitize_text

RUNTIME_STATE_FILENAME = "runtime_state.json"


def _read_rss_mb() -> float:
    """读取当前进程 RSS（MB）；失败返回 0。"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            )
            if ok:
                return round(counters.WorkingSetSize / (1024 * 1024), 1)
        else:
            with open("/proc/self/statm", "r", encoding="utf-8") as f:
                parts = f.read().split()
            if len(parts) >= 2:
                return round(int(parts[1]) * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 1)
    except Exception:
        pass
    return 0.0


def _read_handle_count() -> int:
    """读取当前进程句柄/文件描述符数量；失败返回 0。"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            count = wintypes.DWORD(0)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.kernel32.GetProcessHandleCount(
                handle, ctypes.byref(count)
            ):
                return int(count.value)
        else:
            return len(os.listdir("/proc/self/fd"))
    except Exception:
        pass
    return 0


class RuntimeStateWriter:
    """运行时状态快照写入器（主进程守护线程）。"""

    DEFAULT_INTERVAL = 2.0
    DEFAULT_RING_INTERVAL = 5.0

    def __init__(self, log_client, log_dir: str, interval: float = None,
                 ring_interval: float = None):
        self._log_client = log_client
        self._log_dir = log_dir or ""
        self._path = os.path.join(self._log_dir, RUNTIME_STATE_FILENAME) \
            if self._log_dir else ""
        self._interval = float(interval or self.DEFAULT_INTERVAL)
        self._ring_interval = float(ring_interval or self.DEFAULT_RING_INTERVAL)
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._started_at = time.time()

    @property
    def state_path(self) -> str:
        return self._path

    @property
    def last_snapshot(self) -> dict:
        return getattr(self._log_client, "_runtime_state_cache", {}) or {}

    def request_snapshot(self):
        """请求立即写一次快照（用于上下文变更后快速刷新）。"""
        try:
            self._wake_event.set()
        except Exception:
            pass

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if not self._path:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="RuntimeStateWriter"
        )
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        try:
            self._wake_event.set()
        except Exception:
            pass
        t = self._thread
        if t is not None and t.is_alive():
            try:
                t.join(timeout=1.5)
            except Exception:
                pass
        self._thread = None

    def _loop(self):
        last_ring = 0.0
        while not self._stop_event.is_set():
            now = time.time()
            try:
                snap = self.build_snapshot(now)
                self._write_atomic(snap)
                if hasattr(self._log_client, "_runtime_state_cache"):
                    self._log_client._runtime_state_cache = snap
            except Exception:
                pass
            if now - last_ring >= self._ring_interval:
                last_ring = now
                try:
                    if hasattr(self._log_client, "_send_runtime_snapshot"):
                        self._log_client._send_runtime_snapshot()
                except Exception:
                    pass
            # 等待下一个周期；若上下文变更触发 request_snapshot 则立即刷新
            self._wake_event.wait(self._interval)
            if self._stop_event.is_set():
                break
            self._wake_event.clear()

    def build_snapshot(self, now: float = None) -> dict:
        now = now or time.time()
        lc = self._log_client
        ctx = dict(getattr(lc, "_runtime_context", {}) or {})

        # 起居注活动链
        tasks = {"lineage": "", "active_count": 0, "contexts": []}
        try:
            snap = lc.chronicle.get_crash_snapshot()
            tasks["lineage"] = snap.get("lineage", "")
            tasks["active_count"] = snap.get("active_count", 0)
            tasks["contexts"] = snap.get("contexts", [])[:10]
        except Exception:
            pass

        # 健康信息
        last_ping = getattr(lc, "_last_ping_ts", 0) or 0
        heartbeat_age = round(now - last_ping, 1) if last_ping > 0 else -1.0
        last_issue = getattr(lc, "_last_issue", None) or {}
        queue_backlog = 0
        try:
            if hasattr(lc, "queue_size"):
                queue_backlog = lc.queue_size()
        except Exception:
            pass

        raw = {
            "ts": now,
            "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            "lifecycle": {
                "phase": ctx.get("phase", ""),
                "version": ctx.get("version", ""),
                "theme": ctx.get("theme", ""),
                "uptime_s": round(now - self._started_at, 1),
            },
            "context": {
                "project": ctx.get("project", ""),
                "debate": ctx.get("debate", ""),
                "page": ctx.get("page", ""),
            },
            "tasks": tasks,
            "resources": {
                "rss_mb": _read_rss_mb(),
                "threads": threading.active_count(),
                "handles": _read_handle_count(),
                "queue_backlog": queue_backlog,
                "dropped_logs": getattr(lc, "dropped_log_count", 0),
            },
            "health": {
                "heartbeat_age_s": heartbeat_age,
                "last_issue": last_issue,
            },
        }
        return sanitize_obj(raw)

    def _write_atomic(self, snap: dict):
        if not self._path:
            return
        try:
            os.makedirs(self._log_dir, exist_ok=True)
            tmp = f"{self._path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self._path)
        except Exception:
            try:
                if 'tmp' in locals() and os.path.isfile(tmp):
                    os.remove(tmp)
            except Exception:
                pass


def load_runtime_state(log_dir: str) -> Optional[dict]:
    """读取 runtime_state.json（供 LogService 崩溃报告使用）。"""
    if not log_dir:
        return None
    path = os.path.join(log_dir, RUNTIME_STATE_FILENAME)
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None
