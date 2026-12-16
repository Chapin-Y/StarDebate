"""存储统计的路径解析：所有可扫描 / 可清理位置的唯一出处。

存储页与清理器都只从这里取路径，避免同一目录被两处各自推导，
从而重复计数或删错位置。
"""

from __future__ import annotations

import json
import os
import re
import sys

from components.resources.res_path import get_resource_root
from workers.platform.app_config.config_paths import get_config_path

# ── 相对资源根的目录名 ─────────────────────────────────────────
LOGS_REL = os.path.join("docs", "log")
PLUGINS_REL = "plugins"
BACKUPS_REL = "backups"
STAGING_REL = "_update_staging"
STP_TEMP_REL = ".stp_temp"
EXERCISE_REL = "exercise_sessions"
TRAINING_REL = "training_sessions"
POOL_INDEX_REL = ".pool_index"
POOL_DATA_REL = "data_pool"
# 资料池索引里属于“缓存”的两个子目录（index.json / inverted_index.json 不算缓存）
POOL_CACHE_SUBDIRS = ("cache", "text_cache")

UPDATE_STATE_FILE = "update_state.json"
INTEGRITY_ACTIVE_REL = os.path.join("_update_staging", "integrity.active")
UPDATE_BATCH_FILE = "_run_update.bat"
NATIVE_DB_FILE = "native.db"
LOG_RETENTION_DAYS = 7

# 历史更新包：更新器识别 update_vX_to_vY.zip，早期版本用过 patch_vX_to_vY.zip
_PATCH_RE = re.compile(r"^(?:update|patch)_v(.+?)_to_v(.+?)\.zip$", re.IGNORECASE)


# ══════════════════════════════════════════════════════════════
#  基础目录
# ══════════════════════════════════════════════════════════════

def app_root() -> str:
    """程序本体所在目录（源码版 = 项目根，EXE 版 = EXE 同级）。"""
    return get_resource_root()


def config_dir() -> str:
    return get_config_path("config")


def plugins_dir() -> str:
    return os.path.join(app_root(), PLUGINS_REL)


def logs_dir() -> str:
    return os.path.join(app_root(), LOGS_REL)


def backups_dir() -> str:
    return os.path.join(app_root(), BACKUPS_REL)


def staging_dir() -> str:
    return os.path.join(app_root(), STAGING_REL)


def stp_temp_dir() -> str:
    return os.path.join(app_root(), STP_TEMP_REL)


def exercise_sessions_dir() -> str:
    return os.path.join(app_root(), EXERCISE_REL)


def training_sessions_dir() -> str:
    return os.path.join(app_root(), TRAINING_REL)


def chromium_dir() -> str:
    """Playwright / Chromium 浏览器缓存目录（可能不存在）。"""
    try:
        from workers.ai.web.chromium_checker import _get_playwright_browsers_path
        return _get_playwright_browsers_path()
    except Exception:
        if sys.platform == "win32":
            return os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright")
        return os.path.expanduser("~/.cache/ms-playwright")


# ══════════════════════════════════════════════════════════════
#  辩论作品
# ══════════════════════════════════════════════════════════════

def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def current_project_path() -> str:
    """当前 / 最后打开的辩论项目文件夹（不存在则返回空串）。"""
    from workers.platform.app_config.config_paths import load_app_config
    path = load_app_config().get("last_project") or ""
    if path and os.path.isdir(path):
        return path
    return ""


def stardebate_files() -> list[str]:
    """``config/stardebate_index.json`` 中登记且仍存在的 .stardebate 文件。"""
    data = _read_json(get_config_path("config/stardebate_index.json"))
    result = []
    for item in data.get("files", []) or []:
        path = item.get("path") if isinstance(item, dict) else None
        if path and os.path.isfile(path):
            result.append(path)
    return result


def pool_index_dirs(project_path: str) -> list[str]:
    """项目资料池中属于缓存的两个子目录。"""
    if not project_path:
        return []
    base = os.path.join(project_path, POOL_DATA_REL, POOL_INDEX_REL)
    return [os.path.join(base, name) for name in POOL_CACHE_SUBDIRS]


def pool_cache_dirs(project_path: str) -> list[str]:
    """资料池中属于缓存的目录（仅返回存在的）。"""
    return [path for path in pool_index_dirs(project_path) if os.path.isdir(path)]


# update_state.json 是持久记录：更新走完时 clear_restart_flag() 只把内容重置为
# {}（不删文件），所以只能按 status 判定，按文件存在性判定会永久误报“更新中”。
UPDATE_PENDING_STATUSES = {"files_replaced", "restarting"}


def update_state_status() -> str:
    """更新状态文件里的 status（文件不存在、解析失败或无该字段 → 空串）。"""
    state_path = os.path.join(staging_dir(), UPDATE_STATE_FILE)
    if not os.path.isfile(state_path):
        return ""
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            return str(json.load(f).get("status", "") or "")
    except Exception:
        return ""


def update_in_progress() -> bool:
    """是否存在未完成的更新（此时禁止清理更新暂存目录）。"""
    if update_state_status() in UPDATE_PENDING_STATUSES:
        return True
    return (os.path.isfile(os.path.join(app_root(), UPDATE_BATCH_FILE))
            or os.path.isfile(os.path.join(app_root(), INTEGRITY_ACTIVE_REL)))


def old_log_files() -> list[str]:
    """日志目录中超过保留天数的 .log 文件（永远保留最新一个）。"""
    directory = logs_dir()
    if not os.path.isdir(directory):
        return []
    entries = []
    try:
        for name in os.listdir(directory):
            if not name.lower().endswith(".log"):
                continue
            full = os.path.join(directory, name)
            try:
                entries.append((full, os.path.getmtime(full)))
            except OSError:
                continue
    except OSError:
        return []
    if not entries:
        return []
    entries.sort(key=lambda item: item[1], reverse=True)
    newest_path = entries[0][0]
    deadline = _now() - LOG_RETENTION_DAYS * 86400
    return [path for path, mtime in entries if path != newest_path and mtime < deadline]


def native_db_files() -> list[str]:
    """原生事件库文件（含 WAL / SHM 旁文件）。"""
    directory = logs_dir()
    base = os.path.join(directory, NATIVE_DB_FILE)
    return [path for path in (base, base + "-wal", base + "-shm") if os.path.isfile(path)]


def patch_packages() -> list[str]:
    """程序根目录下的历史更新包（``update_vX_to_vY.zip`` / ``patch_vX_to_vY.zip``）。

    只统计根目录：下载的补丁会落在 ``_update_staging/``，那部分已整目录
    计入「更新暂存」，不再重复列出。全量包（``*_full.zip``）与安装包
    （``*_Setup.exe``）不匹配该前缀，不会被误算成补丁。
    """
    root = app_root()
    result = []
    try:
        for name in os.listdir(root):
            if not _PATCH_RE.match(name):
                continue
            full = os.path.join(root, name)
            if os.path.isfile(full):
                result.append(full)
    except OSError:
        return []
    return sorted(result)


def orphan_release_files() -> list[str]:
    """按当前本地发布清单识别的根目录发布附件残留。"""
    from workers.platform.integrity.scanner import load_local_manifest, scan_orphans
    manifest, _ = load_local_manifest(app_root())
    return [os.path.join(app_root(), item["path"])
            for item in scan_orphans(manifest, app_root()).get("files", [])]


def old_backup_dirs() -> list[str]:
    """旧配置备份目录（保留最新 1 份）。"""
    directory = backups_dir()
    if not os.path.isdir(directory):
        return []
    entries = []
    try:
        for name in os.listdir(directory):
            full = os.path.join(directory, name)
            if os.path.isdir(full) and name.endswith("_config"):
                try:
                    entries.append((full, os.path.getmtime(full)))
                except OSError:
                    continue
    except OSError:
        return []
    entries.sort(key=lambda item: item[1], reverse=True)
    return [path for path, _ in entries[1:]]


# ══════════════════════════════════════════════════════════════
#  工具
# ══════════════════════════════════════════════════════════════

def _now() -> float:
    import time
    return time.time()


def human_size(size: int) -> str:
    """把字节数格式化为 B / KB / MB / GB。"""
    value = float(max(int(size), 0))
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024.0
        index += 1
    if index == 0:
        return f"{int(value)} B"
    return f"{value:.1f} {units[index]}"


def path_size(path: str) -> int:
    """单个文件或目录（递归）的字节数；不存在返回 0。"""
    if not path:
        return 0
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    if not os.path.isdir(path):
        return 0
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def open_in_explorer(path: str) -> bool:
    """在资源管理器中定位文件 / 打开目录。"""
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.isdir(path):
            os.startfile(path)  # noqa: S606 - Windows 资源管理器打开目录
        else:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return True
    except Exception:
        return False
