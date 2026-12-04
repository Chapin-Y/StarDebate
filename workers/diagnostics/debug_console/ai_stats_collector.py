"""AI 统计收集器 — AIStatsCollector

调试台 V2 的 AI 监视仪表盘数据源：内存聚合 + 落盘保留。

采集：在 api_helper 的 log_api_result 旁路补采响应 usage（prompt/completion tokens），
     record_call() 实时聚合；退出时 flush() 落盘 config/debug_ai_stats.json。
     UI 预览工具可通过 use_ephemeral_instance() 切换到纯内存实例，避免假数据落盘。

落盘结构：
    {
      "totals": {"calls": int, "success": int, "failed": int,
                 "prompt_tokens": int, "completion_tokens": int,
                 "duration_ms": float},
      "by_model": { model: {与 totals 同构} },
      "timeline": [ {"t": float, "model": str, "duration_ms": float,
                     "success": bool, "prompt_tokens": int, "completion_tokens": int}, ... ]
    }
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional

from components.resources.res_path import get_resource_root


class AIStatsCollector:
    """AI 调用统计单例（内存聚合 + JSON 落盘）。"""

    MAX_TIMELINE = 200  # 时间线仅保留最近 N 条，控制落盘体积

    _instance: Optional["AIStatsCollector"] = None

    def __init__(self, stats_path: str = None, persistent: bool = True):
        """persistent=False 创建纯内存实例：不读盘、不落盘，供 UI 预览工具隔离假数据。"""
        self._persistent = persistent
        self._stats_path = stats_path or (
            os.path.join(get_resource_root(), "config", "debug_ai_stats.json")
            if persistent else None
        )
        self._totals = {
            "calls": 0, "success": 0, "failed": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0.0,
        }
        self._by_model: dict[str, dict] = {}
        self._timeline: list[dict] = []
        self._dirty = False
        if self._persistent:
            self._load()

    @classmethod
    def instance(cls) -> "AIStatsCollector":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def use_ephemeral_instance(cls) -> "AIStatsCollector":
        """替换为纯内存单例（不读盘、不落盘），供 UI 预览 / 假数据工具隔离使用。"""
        cls._instance = cls(persistent=False)
        return cls._instance

    # ── 持久化 ──────────────────────────────────────────────

    def _load(self):
        try:
            with open(self._stats_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._totals = data.get("totals", dict(self._totals))
            self._by_model = data.get("by_model", {})
            self._timeline = data.get("timeline", [])[-self.MAX_TIMELINE:]
        except (FileNotFoundError, json.JSONDecodeError):
            pass

    def flush(self) -> bool:
        """落盘当前统计；返回是否成功。纯内存实例直接返回 False。"""
        if not self._persistent:
            return False
        try:
            os.makedirs(os.path.dirname(self._stats_path), exist_ok=True)
            data = {
                "totals": self._totals,
                "by_model": self._by_model,
                "timeline": self._timeline,
            }
            with open(self._stats_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self._dirty = False
            return True
        except OSError:
            return False

    # ── 采集 ────────────────────────────────────────────────

    def record_call(self, *, model: str = "unknown",
                    prompt_tokens: int = 0, completion_tokens: int = 0,
                    duration_ms: float = 0.0, success: bool = True) -> None:
        """记录一次 AI 调用（线程安全靠 GIL，量小可忽略竞态）。"""
        t = self._totals
        t["calls"] += 1
        t["success" if success else "failed"] += 1
        t["prompt_tokens"] += int(prompt_tokens or 0)
        t["completion_tokens"] += int(completion_tokens or 0)
        t["duration_ms"] += float(duration_ms or 0.0)

        m = self._by_model.setdefault(model, {
            "calls": 0, "success": 0, "failed": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0.0,
        })
        m["calls"] += 1
        m["success" if success else "failed"] += 1
        m["prompt_tokens"] += int(prompt_tokens or 0)
        m["completion_tokens"] += int(completion_tokens or 0)
        m["duration_ms"] += float(duration_ms or 0.0)

        self._timeline.append({
            "t": time.time(),
            "model": model,
            "duration_ms": float(duration_ms or 0.0),
            "success": bool(success),
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
        })
        if len(self._timeline) > self.MAX_TIMELINE:
            self._timeline = self._timeline[-self.MAX_TIMELINE:]
        self._dirty = True

    # ── 快照 ────────────────────────────────────────────────

    def snapshot(self) -> dict:
        """返回供仪表盘读取的聚合快照。"""
        t = self._totals
        total_calls = max(t["calls"], 1)
        avg_duration = t["duration_ms"] / total_calls
        error_rate = (t["failed"] / total_calls * 100.0) if t["calls"] else 0.0
        return {
            "calls": t["calls"],
            "success": t["success"],
            "failed": t["failed"],
            "prompt_tokens": t["prompt_tokens"],
            "completion_tokens": t["completion_tokens"],
            "total_tokens": t["prompt_tokens"] + t["completion_tokens"],
            "avg_duration_ms": round(avg_duration, 1),
            "error_rate": round(error_rate, 1),
            "by_model": {k: dict(v) for k, v in self._by_model.items()},
            "timeline": list(self._timeline),
        }

    def reset(self) -> None:
        """清空统计（持久化实例同步落盘，纯内存实例仅清内存）。"""
        self._totals = {
            "calls": 0, "success": 0, "failed": 0,
            "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0.0,
        }
        self._by_model = {}
        self._timeline = []
        self._dirty = True
        if self._persistent:
            self.flush()
