"""会话配置管理 — SessionManager

调试台 V2 的会话配置面板：管理多个命名会话的保存 / 恢复 / 删除 / 自动保存。

会话内容仅为「UI 状态 + 监视规则」，不含日志正文与 AI 统计，避免文件膨胀：
    - 监视规则列表（category / name / enabled）
    - 日志级别筛选、自动滚动
    - 栏宽比例、侧栏折叠状态
    - 当前主题名

持久化到 config/debug_console.json 的 sessions 字段（与 watch_rules 同文件、不同键）。
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional

from components.resources.res_path import get_resource_root


class SessionManager:
    """会话配置管理器（单例）。"""

    _instance: Optional["SessionManager"] = None

    def __init__(self, config_path: str = None):
        self._config_path = config_path or os.path.join(
            get_resource_root(), "config", "debug_console.json"
        )
        self._sessions: dict[str, dict] = {}
        self._load()

    @classmethod
    def instance(cls) -> "SessionManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── 持久化 ──────────────────────────────────────────────

    def _load(self):
        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._sessions = data.get("sessions", {})
        except (FileNotFoundError, json.JSONDecodeError):
            self._sessions = {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
            data = {}
            try:
                with open(self._config_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                data = {}
            data["sessions"] = self._sessions
            with open(self._config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ── 会话 API ────────────────────────────────────────────

    @property
    def sessions(self) -> dict[str, dict]:
        return dict(self._sessions)

    def list_sessions(self) -> list[dict]:
        """返回按保存时间倒序的会话摘要列表。"""
        items = [
            {"name": name, "saved_at": s.get("saved_at", 0), "theme": s.get("theme", "")}
            for name, s in self._sessions.items()
        ]
        items.sort(key=lambda x: x["saved_at"], reverse=True)
        return items

    def save(self, name: str, state: dict) -> bool:
        """保存一个命名会话。"""
        name = (name or "").strip()
        if not name:
            return False
        self._sessions[name] = {
            "saved_at": time.time(),
            "state": state or {},
        }
        self._save()
        return True

    def load(self, name: str) -> Optional[dict]:
        """读取会话状态，不存在返回 None。"""
        s = self._sessions.get(name)
        return s.get("state") if s else None

    def delete(self, name: str) -> bool:
        if name in self._sessions:
            del self._sessions[name]
            self._save()
            return True
        return False
