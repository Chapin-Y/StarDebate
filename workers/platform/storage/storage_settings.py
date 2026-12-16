"""存储页的持久化设置：仅记录勾选项与上次扫描时间。"""

from __future__ import annotations

import json
import os
import time

from workers.platform.app_config.config_paths import get_config_path

from .storage_scanner import SAFE_KEYS

CONFIG_REL = "config/storage_settings.json"
CONFIG_VERSION = "1.0.0"


def get_save_path() -> str:
    return get_config_path(CONFIG_REL)


def default_config() -> dict:
    from workers.platform.app_config.config_paths import get_page_defaults
    data = get_page_defaults("storage")
    if data:
        out = dict(data)
        out["checked_items"] = list(out.get("checked_items", list(SAFE_KEYS)))
        out["last_scan_ts"] = float(out.get("last_scan_ts", 0.0))
        out["version"] = str(out.get("version") or CONFIG_VERSION)
        return out
    return {
        "version": CONFIG_VERSION,
        "checked_items": list(SAFE_KEYS),
        "last_scan_ts": 0.0,
    }


def load_config() -> dict:
    data = default_config()
    path = get_save_path()
    if not os.path.isfile(path):
        return data
    try:
        with open(path, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except Exception:
        return data
    if isinstance(saved, dict):
        checked = saved.get("checked_items")
        if isinstance(checked, list):
            data["checked_items"] = [str(key) for key in checked]
        data["last_scan_ts"] = float(saved.get("last_scan_ts") or 0.0)
        data["version"] = str(saved.get("version") or CONFIG_VERSION)
    return data


def save_config(checked_items, last_scan_ts: float = None) -> bool:
    data = load_config()
    data["checked_items"] = list(checked_items)
    if last_scan_ts is not None:
        data["last_scan_ts"] = float(last_scan_ts)
    path = get_save_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def touch_scan_time() -> None:
    """只更新上次扫描时间戳，保留已存的勾选项。"""
    save_config(load_config().get("checked_items", list(SAFE_KEYS)), time.time())
