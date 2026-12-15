"""日志配置迁移工具（无 Qt 依赖，便于测试复用）。"""

from __future__ import annotations

import copy

DEFAULT_LOG_SETTINGS_VERSION = 2
DEFAULT_FUNCTION_MIN_DURATION_MS = 50


def migrate_log_settings(cfg) -> dict:
    """将旧版 log_settings 配置迁移到当前版本（不修改入参）。"""
    if not isinstance(cfg, dict):
        return {}
    out = copy.deepcopy(cfg)
    if out.get("version", 1) < 2:
        dm = out.setdefault("debug_monitor", {})
        if isinstance(dm, dict):
            if dm.get("function_min_duration_ms", 0) == 0:
                dm["function_min_duration_ms"] = DEFAULT_FUNCTION_MIN_DURATION_MS
        out["version"] = DEFAULT_LOG_SETTINGS_VERSION
    return out
