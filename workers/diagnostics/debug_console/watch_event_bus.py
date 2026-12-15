"""监视事件总线 — WatchEventBus

主进程内的结构化监视事件镜像 + SQLite 持久化。

Why:
    监视钩子原本只把文本投递到 ``multiprocessing.Queue``，由独立 LogService
    进程写日志文件；调试台却读自己新建的 ``LogManager``（没有任何写入方），
    导致「监视目标」面板长期为 0。目标名还要靠正则从 ``[OK]/[ERR]`` 前缀的
    文本里反解，识别不可靠；关闭调试台后所有统计归零，无法「长久跟踪」。

How:
    1. ``DebugMonitorManager`` 的 5 个 log_* 方法在投递队列的同时，把结构化
       字段（类别 / 目标名 / 值 / 耗时 / 成败 / 原文）交给本总线
       → 主进程 ``deque`` 实时镜像，供调试台聚合。
    2. 同一份事件批量写入 ``docs/log/watch_events.db``，供跨会话历史查询。
    3. 队列与 LogService 进程完全不动，崩溃安全性保持原样。

数据流（单向，不回写业务）::

    log_api_result(...) ──► DebugMonitorManager._emit_monitor_log(...)
                              ├─► WatchEventBus.emit_event(...)  → deque + SQLite
                              └─► multiprocessing.Queue → LogService → *.log
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from PyQt5.QtCore import QObject, pyqtSignal


# 监视开关类型 → 监视目标分类
CATEGORY_BY_MONITOR_TYPE = {
    "variable_watch": "variable",
    "function_watch": "function",
    "plugin_watch": "plugin",
    "api_watch": "api",
    "ai_watch": "ai",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watch_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL    NOT NULL,
    category    TEXT    NOT NULL,
    target      TEXT    NOT NULL,
    value       TEXT    DEFAULT '',
    duration_ms REAL    DEFAULT 0,
    success     INTEGER DEFAULT 1,
    raw         TEXT    DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_watch_evt_cat_target
    ON watch_events (category, target, ts DESC);
CREATE INDEX IF NOT EXISTS idx_watch_evt_ts
    ON watch_events (ts);
"""


@dataclass
class WatchEvent:
    """一条结构化监视事件。"""

    ts: float
    category: str
    target: str
    value: str = ""
    duration_ms: float = 0.0
    success: bool = True
    raw: str = ""

    @property
    def time_text(self) -> str:
        """HH:MM:SS 形式的时间文本（本地时区）。"""
        try:
            return time.strftime("%H:%M:%S", time.localtime(self.ts))
        except (OSError, ValueError):
            return "--:--:--"

    @property
    def datetime_text(self) -> str:
        """MM-DD HH:MM:SS 形式（跨会话历史用，带日期避免歧义）。"""
        try:
            return time.strftime("%m-%d %H:%M:%S", time.localtime(self.ts))
        except (OSError, ValueError):
            return "--"


class WatchEventBus(QObject):
    """监视事件总线（主进程单例）。

    线程安全：``emit_event`` 可能来自网络回调 / worker 线程，内部用锁保护
    ``deque`` 与 SQLite 连接；Qt 信号跨线程 emit 会由事件循环排队投递。
    """

    event_added = pyqtSignal(object)  # WatchEvent

    DEFAULT_MEMORY_CAP = 2000      # 内存镜像容量（UI 聚合只看当前会话）
    DEFAULT_RETAIN_DAYS = 7        # SQLite 保留天数
    DEFAULT_RETAIN_ROWS = 50000    # SQLite 保留行数上限
    _FLUSH_EVERY = 32              # 批量提交阈值（条）
    _FLUSH_INTERVAL = 1.0          # 批量提交阈值（秒）

    _instance: Optional["WatchEventBus"] = None

    @classmethod
    def instance(cls, project_root: str = None) -> "WatchEventBus":
        """获取单例。首次调用需提供 project_root。"""
        if cls._instance is None:
            cls._instance = cls(project_root)
        return cls._instance

    def __init__(self, project_root: str = None):
        super().__init__()
        if project_root is None:
            from components.resources.res_path import get_resource_root
            project_root = get_resource_root()
        self._project_root = project_root
        self._lock = threading.Lock()
        self._events: deque = deque(maxlen=self.DEFAULT_MEMORY_CAP)
        self._pending: list[tuple] = []
        self._last_flush = time.time()
        self._conn = None
        self._db_path = os.path.join(
            project_root, "docs", "log", "watch_events.db")
        self._open_db()
        if self._conn is not None:
            self.cleanup()

    # ── 数据库 ──────────────────────────────────────────────

    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def available(self) -> bool:
        """SQLite 是否可用（不可用时退化为纯内存镜像）。"""
        return self._conn is not None

    def _open_db(self):
        try:
            os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
            self._conn = sqlite3.connect(
                self._db_path, timeout=3.0, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        except (sqlite3.Error, OSError):
            self._conn = None

    # ── 写入 ────────────────────────────────────────────────

    def emit_event(self, category: str, target: str, value: str = "",
                   duration_ms: float = 0.0, success: bool = True,
                   raw: str = "") -> Optional[WatchEvent]:
        """写入一条监视事件（内存镜像 + SQLite，异步批量提交）。

        目标名为空的事件会被丢弃 —— 空目标无法聚合，也无历史价值。
        """
        try:
            from .log_sanitizer import sanitize_text
            target = sanitize_text(target)
            value = sanitize_text(value)
            raw = sanitize_text(raw)
        except Exception:
            pass
        target = (target or "").strip()
        if not target or not category:
            return None

        ev = WatchEvent(
            ts=time.time(),
            category=category,
            target=target,
            value=(value or "").strip(),
            duration_ms=float(duration_ms or 0.0),
            success=bool(success),
            raw=raw or "",
        )

        with self._lock:
            self._events.append(ev)
            if self._conn is not None:
                self._pending.append((
                    ev.ts, ev.category, ev.target, ev.value,
                    ev.duration_ms, 1 if ev.success else 0, ev.raw,
                ))
            self._maybe_flush_locked()

        try:
            self.event_added.emit(ev)
        except Exception:
            pass
        return ev

    def _maybe_flush_locked(self):
        if not self._pending:
            return
        if (len(self._pending) >= self._FLUSH_EVERY
                or time.time() - self._last_flush >= self._FLUSH_INTERVAL):
            self._flush_locked()

    def _flush_locked(self):
        self._last_flush = time.time()
        if self._conn is None or not self._pending:
            self._pending.clear()
            return
        rows, self._pending = self._pending, []
        try:
            self._conn.executemany(
                "INSERT INTO watch_events"
                " (ts, category, target, value, duration_ms, success, raw)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
            self._conn.commit()
        except sqlite3.Error:
            pass

    def flush(self):
        """立即提交待写事件（退出前调用）。"""
        with self._lock:
            self._flush_locked()

    def close(self):
        """提交并关闭数据库连接（应用退出时调用）。"""
        with self._lock:
            self._flush_locked()
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    # ── 读取 ────────────────────────────────────────────────

    def events(self) -> list:
        """当前会话的内存镜像（时间正序）。"""
        with self._lock:
            return list(self._events)

    def aggregate(self, events=None) -> dict:
        """聚合为与 ``WatchRuleRegistry.aggregate`` 兼容的结构。

        Args:
            events: ``list[WatchEvent]``；为 None 时用当前会话镜像。
        """
        from .watch_rule_registry import CATEGORY_LABELS

        if events is None:
            events = self.events()
        cat_agg = {c: {"count": 0, "targets": {}} for c in CATEGORY_LABELS}
        anomalies = 0

        for ev in events:
            agg = cat_agg.get(ev.category)
            if agg is None:
                continue
            agg["count"] += 1
            t = agg["targets"].setdefault(ev.target, {
                "count": 0,
                "duration_ms": 0.0,
                "latest": "",
                "value": "",
                "success": True,
                "errors": 0,
                "last_ts": 0.0,
            })
            t["count"] += 1
            t["duration_ms"] += ev.duration_ms
            t["latest"] = ev.raw or t["latest"]
            t["value"] = ev.value
            t["success"] = ev.success
            t["last_ts"] = ev.ts
            if not ev.success:
                t["errors"] += 1
                anomalies += 1

        totals = {
            "events": sum(c["count"] for c in cat_agg.values()),
            "targets": sum(len(c["targets"]) for c in cat_agg.values()),
            "categories": sum(1 for c in cat_agg.values() if c["count"] > 0),
            "anomalies": anomalies,
        }
        return {"categories": cat_agg, "rules": {}, "totals": totals}

    def top_targets(self, limit: int = 5, events=None) -> list:
        """活跃目标排行：按命中次数降序，同次数按最近发生时间降序。

        Returns:
            ``[(category, name, count, last_ts), ...]``，最多 ``limit`` 项。
        """
        if events is None:
            events = self.events()
        # 次数优先；同次数用「事件在序列中的位置」判新旧，
        # 因为 time.time() 在同一时钟 tick 内可能返回相同值，用它排序会退化。
        stat: dict[tuple, list] = {}
        for seq, ev in enumerate(events):
            key = (ev.category, ev.target)
            cur = stat.get(key)
            if cur is None:
                stat[key] = [1, seq, ev.ts]
            else:
                cur[0] += 1
                cur[1] = seq
                cur[2] = ev.ts
        ordered = sorted(stat.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))
        return [
            (cat, name, cnt, ts)
            for (cat, name), (cnt, _seq, ts) in ordered[:max(1, int(limit))]
        ]

    def history(self, category: str, target: str, limit: int = 20) -> list:
        """取某目标最近的跨会话记录（时间倒序，最新在前）。

        优先读 SQLite（含历史会话）；DB 不可用或为空时回退内存镜像。
        """
        limit = max(1, int(limit))
        self.flush()  # 待写队列先落盘，否则最近 1 秒内的事件查不到
        if self._conn is not None:
            try:
                with self._lock:
                    cur = self._conn.execute(
                        "SELECT ts, category, target, value, duration_ms,"
                        " success, raw FROM watch_events"
                        " WHERE category = ? AND target = ?"
                        " ORDER BY ts DESC LIMIT ?",
                        (category, target, limit))
                    rows = cur.fetchall()
                if rows:
                    return [
                        WatchEvent(
                            ts=r[0], category=r[1], target=r[2],
                            value=r[3] or "", duration_ms=r[4] or 0.0,
                            success=bool(r[5]), raw=r[6] or "",
                        )
                        for r in rows
                    ]
            except sqlite3.Error:
                pass

        with self._lock:
            out = [e for e in reversed(self._events)
                   if e.category == category and e.target == target]
        return out[:limit]

    def summary(self, category: str, target: str) -> dict:
        """跨会话累计统计（次数 / 失败 / 总耗时 / 首末时间）。"""
        info = {
            "total": 0,
            "errors": 0,
            "duration_ms": 0.0,
            "first_ts": 0.0,
            "last_ts": 0.0,
            "session_total": 0,
        }

        self.flush()  # 待写队列先落盘，保证统计含刚刚发生的调用
        if self._conn is not None:
            try:
                with self._lock:
                    cur = self._conn.execute(
                        "SELECT COUNT(*),"
                        " SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END),"
                        " SUM(duration_ms), MIN(ts), MAX(ts)"
                        " FROM watch_events WHERE category = ? AND target = ?",
                        (category, target))
                    row = cur.fetchone()
                if row and row[0]:
                    info.update(
                        total=int(row[0]),
                        errors=int(row[1] or 0),
                        duration_ms=float(row[2] or 0.0),
                        first_ts=float(row[3] or 0.0),
                        last_ts=float(row[4] or 0.0),
                    )
            except sqlite3.Error:
                pass

        with self._lock:
            info["session_total"] = sum(
                1 for e in self._events
                if e.category == category and e.target == target)
        return info

    # ── 维护 ────────────────────────────────────────────────

    def cleanup(self, retain_days: int = None,
                retain_rows: int = None) -> int:
        """按时间与行数上限清理历史，返回删除行数。"""
        if self._conn is None:
            return 0
        days = self.DEFAULT_RETAIN_DAYS if retain_days is None else retain_days
        rows = self.DEFAULT_RETAIN_ROWS if retain_rows is None else retain_rows
        deleted = 0
        try:
            with self._lock:
                cutoff = time.time() - days * 86400
                cur = self._conn.execute(
                    "DELETE FROM watch_events WHERE ts < ?", (cutoff,))
                deleted += max(0, cur.rowcount or 0)
                cur = self._conn.execute(
                    "DELETE FROM watch_events WHERE id NOT IN ("
                    " SELECT id FROM watch_events"
                    " ORDER BY ts DESC LIMIT ?)", (int(rows),))
                deleted += max(0, cur.rowcount or 0)
                self._conn.commit()
        except sqlite3.Error:
            return deleted
        return deleted

    def clear_session(self):
        """清空内存镜像（保留 SQLite 历史）。"""
        with self._lock:
            self._events.clear()
