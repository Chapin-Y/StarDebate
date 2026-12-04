"""监视目标规则注册器 — WatchRuleRegistry

调试台 V2 的监视目标采用「日志聚合 + 规则注册」方案：
    - 不做运行时变量/函数注入（风险高），仅基于现有 log_* 打点文本。
    - 目标树按 5 类（变量/函数/插件/API/AI）聚合打点，得到每个目标的
      计数 / 累计耗时 / 最新值。
    - 用户手动添加的规则作为「过滤 + 高亮」规则作用于日志流，可启停。

规则持久化到 config/debug_console.json（独立于 debug_monitor.json 的类型开关）。
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Callable, Optional

from components.resources.res_path import get_resource_root


CATEGORY_LABELS = {
    "variable": "变量",
    "function": "函数",
    "plugin": "插件",
    "api": "API",
    "ai": "AI",
}

# 监视文本标签 → 类别映射
TAG_TO_CATEGORY = {
    "VAR": "variable",
    "FUNC": "function",
    "PLUGIN": "plugin",
    "API": "api",
    "AI": "ai",
}


class WatchRuleRegistry:
    """监视目标规则注册器（单例）。

    规则结构：
        {
            "id": str(uuid),
            "category": "variable" | "function" | "plugin" | "api" | "ai",
            "name": str,       # 目标名（作为过滤/高亮关键词）
            "enabled": bool,
            "created_at": float,
        }
    """

    _instance: Optional["WatchRuleRegistry"] = None

    def __init__(self, config_path: str = None):
        self._config_path = config_path or os.path.join(
            get_resource_root(), "config", "debug_console.json"
        )
        self._rules: list[dict] = []
        self._listeners: list[Callable[[], None]] = []
        self._load()

    @classmethod
    def instance(cls) -> "WatchRuleRegistry":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── 持久化 ──────────────────────────────────────────────

    def _load(self):
        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            rules = data.get("watch_rules", [])
            self._rules = [r for r in rules if isinstance(r, dict) and r.get("name")]
        except (FileNotFoundError, json.JSONDecodeError):
            self._rules = []

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
            data = {}
            try:
                with open(self._config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                data = {}
            data["watch_rules"] = self._rules
            with open(self._config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ── 变更订阅 ────────────────────────────────────────────

    def add_listener(self, fn: Callable[[], None]):
        if fn not in self._listeners:
            self._listeners.append(fn)

    def _notify(self):
        for fn in self._listeners:
            try:
                fn()
            except Exception:
                pass

    # ── 规则 CRUD ───────────────────────────────────────────

    @property
    def rules(self) -> list[dict]:
        return list(self._rules)

    def add_rule(self, category: str, name: str) -> Optional[str]:
        """新增规则，返回规则 id；名称重复或非法时返回 None。"""
        name = (name or "").strip()
        if not name or category not in CATEGORY_LABELS:
            return None
        if any(r["name"] == name and r["category"] == category for r in self._rules):
            return None
        rule = {
            "id": uuid.uuid4().hex[:12],
            "category": category,
            "name": name,
            "enabled": True,
            "created_at": time.time(),
        }
        self._rules.append(rule)
        self._save()
        self._notify()
        return rule["id"]

    def remove_rule(self, rule_id: str) -> bool:
        before = len(self._rules)
        self._rules = [r for r in self._rules if r["id"] != rule_id]
        if len(self._rules) != before:
            self._save()
            self._notify()
            return True
        return False

    def set_enabled(self, rule_id: str, enabled: bool) -> bool:
        for r in self._rules:
            if r["id"] == rule_id:
                r["enabled"] = bool(enabled)
                self._save()
                self._notify()
                return True
        return False

    # ── 聚合 ────────────────────────────────────────────────

    def active_names(self) -> set:
        """当前启用的规则目标名集合（供日志行高亮）。"""
        return {r["name"] for r in self._rules if r.get("enabled", True)}

    def find_rule(self, category: str, name: str) -> Optional[dict]:
        """按 (类别, 目标名) 查规则。"""
        for r in self._rules:
            if r["category"] == category and r["name"] == name:
                return r
        return None

    def aggregate(self, entries=None, events=None) -> dict:
        """聚合每个目标 / 规则的统计。

        Args:
            entries: ``list[LogEntry]`` 或 ``list[str]``（文本回退路径）
            events:  ``list[WatchEvent]``（主路径：结构化事件镜像）

        主路径（events 非 None）直接读结构化字段，不做任何文本反解 ——
        这是「目标识别不到」的根治方案。文本路径仅保留给预览/假数据工具。

        Returns:
            {
              "categories": { category: {"count": int, "targets": {name: {...}}} },
              "rules": { rule_id: {"count": int, "latest": str, "matched": bool} },
              "totals": {"targets": int, "categories": int, "anomalies": int},
            }
        """
        if events is not None:
            from .watch_event_bus import WatchEventBus
            base = WatchEventBus.instance().aggregate(events)
            base["rules"] = self._rules_agg_from_events(events)
            return base

        entries = entries or []
        cat_agg: dict[str, dict] = {c: {"count": 0, "targets": {}} for c in CATEGORY_LABELS}
        # 从文本中提取目标名 + 耗时
        dur_re = re.compile(r"(\d+(?:\.\d+)?)ms")
        anomalies = 0

        for e in entries:
            raw = e.raw if hasattr(e, "raw") else str(e)
            entry = e if hasattr(e, "level") else None

            category = None
            target_name = ""
            duration = 0.0
            matched_tag = ""

            # 识别监视标签类别
            for tag, cat in TAG_TO_CATEGORY.items():
                if f"[{tag}]" in raw:
                    category = cat
                    matched_tag = tag
                    break

            if category is None:
                continue

            # 提取目标名：取监视标签 [TAG] 之后的第一个 token（如 auth.login）
            tag_marker = f"[{matched_tag}]"
            idx = raw.find(tag_marker)
            if idx >= 0:
                after_tag = raw[idx + len(tag_marker):].lstrip()
                # API/插件日志带 [OK]/[ERR]/[ON]/[OFF] 状态标记，先剥离再取名
                after_tag = re.sub(r"^\[[A-Z]{2,6}\]\s*", "", after_tag)
                # 变量日志形如 "ai_state.py:1 → counter = 5"：目标应取箭头后的变量名
                if matched_tag == "VAR" and "→" in after_tag:
                    after_tag = after_tag.split("→", 1)[1].lstrip()
                # 字符集需含 / 与中文（如 /api/state、插件名）
                m = re.match(r"([\w\.\:\/\-\u4e00-\u9fa5]+)", after_tag)
                if m:
                    target_name = m.group(1)

            dm = dur_re.search(raw)
            if dm:
                duration = float(dm.group(1))

            agg = cat_agg[category]
            agg["count"] += 1
            if target_name:
                t = agg["targets"].setdefault(
                    target_name, {"count": 0, "duration_ms": 0.0, "latest": raw}
                )
                t["count"] += 1
                t["duration_ms"] += duration
                t["latest"] = raw

            # 异常判定：ERROR 级别或含失败标记（兼容旧 emoji 与新文本标记）
            is_error = (entry and entry.level == "ERROR") or any(
                k in raw for k in ("❌", "✗", "[ERR]", "失败", "异常")
            )
            if is_error:
                anomalies += 1

        return {
            "categories": cat_agg,
            "rules": self._rules_agg_from_events(entries),
            "totals": {
                "targets": sum(len(c["targets"]) for c in cat_agg.values()),
                "categories": sum(1 for c in cat_agg.values() if c["count"] > 0),
                "anomalies": anomalies,
            },
        }

    def _rules_agg_from_events(self, items) -> dict:
        """规则命中统计（同时兼容 WatchEvent 与 LogEntry / str）。"""
        rule_agg: dict[str, dict] = {}
        for r in self._rules:
            name = r["name"]
            count = 0
            latest = ""
            for it in items:
                raw = getattr(it, "raw", "") or str(it)
                target = getattr(it, "target", "")
                value = getattr(it, "value", "")
                if target == name or name in value or name in raw:
                    count += 1
                    latest = raw
            rule_agg[r["id"]] = {
                "count": count,
                "latest": latest,
                "matched": count > 0,
            }
        return rule_agg
