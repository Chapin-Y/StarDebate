"""缓存 / 临时文件清理：逐项删除并统计实际释放量。

设计原则：
  * 每一项都独立 try/except，单项失败不影响其它项，失败原因回传给 UI；
  * 释放量按“删除前后体积差”计算，避免预估偏差；
  * 只删除可再生文件，绝不触碰作品、配置、训练记录与登录态。
"""

from __future__ import annotations
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402

import os
import shutil
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from workers.platform.storage import paths
from .storage_scanner import (
    CLEAN_CHROMIUM,
    CLEAN_NATIVE_DB,
    CLEAN_OLD_BACKUPS,
    CLEAN_OLD_LOGS,
    CLEAN_OLD_PATCHES,
    CLEAN_ORPHAN_RELEASE,
    CLEAN_POOL_CACHE,
    CLEAN_PYCACHE,
    CLEAN_STP_TEMP,
    CLEAN_UPDATE_STAGING,
)

MonitorFn = Callable[[str, str], None]
ProgressFn = Callable[[str], None]

_PYCACHE = "__pycache__"


@dataclass
class CleanOutcome:
    freed: int = 0
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def freed_text(self) -> str:
        return paths.human_size(self.freed)


def _emit(progress: ProgressFn, message: str) -> None:
    if progress is not None:
        try:
            progress(message)
        except Exception:
            pass


def _monitor(monitor: MonitorFn | None, event: str, detail: str = "") -> None:
    if monitor is not None:
        try:
            monitor(event, detail)
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════
#  单项删除实现（返回失败说明列表）
# ══════════════════════════════════════════════════════════════

def _remove_tree(path: str, skipped: list[str], label: str) -> None:
    if not path or not os.path.isdir(path):
        return
    try:
        shutil.rmtree(path)
    except OSError:
        skipped.append(f"{label}：{path} 正被占用")


def _remove_file(path: str, skipped: list[str], label: str) -> None:
    try:
        os.remove(path)
    except OSError:
        skipped.append(f"{label}：{os.path.basename(path)} 正被占用")


def _clean_pycache(_root: str, skipped: list[str], _project: str) -> None:
    root = paths.app_root()
    targets: list[str] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                            continue
                        if entry.name == _PYCACHE:
                            targets.append(entry.path)
                        else:
                            stack.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue
    for target in targets:
        try:
            shutil.rmtree(target)
        except OSError:
            skipped.append("__pycache__：部分目录正被占用")


def _clean_stp_temp(_root: str, skipped: list[str], _project: str) -> None:
    _remove_tree(paths.stp_temp_dir(), skipped, ".stp_temp")


def _clean_old_logs(_root: str, skipped: list[str], _project: str) -> None:
    for path in paths.old_log_files():
        _remove_file(path, skipped, "旧日志")


def _clean_pool_cache(_root: str, skipped: list[str], project: str) -> None:
    for path in paths.pool_cache_dirs(project):
        _remove_tree(path, skipped, "资料池缓存")


def _clean_update_staging(_root: str, skipped: list[str], _project: str) -> None:
    if paths.update_in_progress():
        skipped.append("更新暂存：检测到未完成的更新，已跳过")
        return
    _remove_tree(paths.staging_dir(), skipped, "更新暂存")


def _clean_old_patches(_root: str, skipped: list[str], _project: str) -> None:
    for path in paths.patch_packages():
        _remove_file(path, skipped, "历史更新包")


def _clean_native_db(_root: str, skipped: list[str], _project: str) -> None:
    for path in paths.native_db_files():
        _remove_file(path, skipped, "native.db")


def _clean_chromium(_root: str, skipped: list[str], _project: str) -> None:
    _remove_tree(paths.chromium_dir(), skipped, "Chromium")


def _clean_old_backups(_root: str, skipped: list[str], _project: str) -> None:
    for path in paths.old_backup_dirs():
        _remove_tree(path, skipped, "旧配置备份")


def _clean_orphan_release(_root: str, skipped: list[str], _project: str) -> None:
    if paths.update_in_progress():
        skipped.append("发布附件残留：检测到未完成的更新或修复，已跳过")
        return
    for path in paths.orphan_release_files():
        _remove_file(path, skipped, "发布附件残留")


_CLEANERS = {
    CLEAN_PYCACHE: _clean_pycache,
    CLEAN_STP_TEMP: _clean_stp_temp,
    CLEAN_OLD_LOGS: _clean_old_logs,
    CLEAN_POOL_CACHE: _clean_pool_cache,
    CLEAN_UPDATE_STAGING: _clean_update_staging,
    CLEAN_OLD_PATCHES: _clean_old_patches,
    CLEAN_ORPHAN_RELEASE: _clean_orphan_release,
    CLEAN_NATIVE_DB: _clean_native_db,
    CLEAN_CHROMIUM: _clean_chromium,
    CLEAN_OLD_BACKUPS: _clean_old_backups,
}

_TITLES = {
    CLEAN_PYCACHE: "__pycache__",
    CLEAN_STP_TEMP: ".stp_temp",
    CLEAN_OLD_LOGS: "旧日志",
    CLEAN_POOL_CACHE: "资料池缓存",
    CLEAN_UPDATE_STAGING: "更新暂存",
    CLEAN_OLD_PATCHES: "历史更新包",
    CLEAN_ORPHAN_RELEASE: "发布附件残留",
    CLEAN_NATIVE_DB: "native.db",
    CLEAN_CHROMIUM: "网页 AI 浏览器",
    CLEAN_OLD_BACKUPS: "旧配置备份",
}


def _targets_size(key: str, project: str) -> int:
    if key == CLEAN_CHROMIUM:
        return paths.path_size(paths.chromium_dir())
    if key == CLEAN_NATIVE_DB:
        return sum(paths.path_size(path) for path in paths.native_db_files())
    if key == CLEAN_OLD_LOGS:
        return sum(paths.path_size(path) for path in paths.old_log_files())
    if key == CLEAN_OLD_PATCHES:
        return sum(paths.path_size(path) for path in paths.patch_packages())
    if key == CLEAN_ORPHAN_RELEASE:
        return sum(paths.path_size(path) for path in paths.orphan_release_files())
    if key == CLEAN_OLD_BACKUPS:
        return sum(paths.path_size(path) for path in paths.old_backup_dirs())
    if key == CLEAN_POOL_CACHE:
        return sum(paths.path_size(path) for path in paths.pool_cache_dirs(project))
    if key == CLEAN_STP_TEMP:
        return paths.path_size(paths.stp_temp_dir())
    if key == CLEAN_UPDATE_STAGING:
        return paths.path_size(paths.staging_dir())
    if key == CLEAN_PYCACHE:
        total = 0
        for dirpath, dirnames, _files in os.walk(paths.app_root()):
            for name in list(dirnames):
                if name == _PYCACHE:
                    total += paths.path_size(os.path.join(dirpath, name))
                    dirnames.remove(name)
        return total
    return 0


# ══════════════════════════════════════════════════════════════
#  对外入口
# ══════════════════════════════════════════════════════════════

@trace_feature("清理存储", slow_only=True)
def run_clean(keys: Iterable[str], progress: ProgressFn = None,
              monitor: MonitorFn = None) -> CleanOutcome:
    """按 key 逐项清理，返回实际释放量与跳过项。"""
    project = paths.current_project_path()
    outcome = CleanOutcome()
    started = time.time()
    wanted = [key for key in keys if key in _CLEANERS]
    _monitor(monitor, "variable_watch", f"storage: run_clean() 开始 → {wanted}")

    for key in wanted:
        title = _TITLES.get(key, key)
        _emit(progress, f"正在清理 {title}…")
        before = _targets_size(key, project)
        item_skipped: list[str] = []
        try:
            _CLEANERS[key]("", item_skipped, project)
        except Exception as exc:  # 单项异常不中断整体流程
            item_skipped.append(f"{title}：{exc}")
        after = _targets_size(key, project)
        outcome.freed += max(before - after, 0)
        if item_skipped:
            outcome.skipped.extend(item_skipped)
        else:
            outcome.removed.append(title)
        _monitor(
            monitor, "function_watch",
            f"storage: clean {key} → 释放 {paths.human_size(max(before - after, 0))}"
            f"，跳过 {len(item_skipped)} 项",
        )

    elapsed = time.time() - started
    _emit(progress, f"清理完成，释放 {outcome.freed_text}")
    _monitor(
        monitor, "variable_watch",
        f"storage: run_clean() 完成 → 释放 {outcome.freed_text}，"
        f"成功 {len(outcome.removed)} 项，跳过 {len(outcome.skipped)} 项，用时 {elapsed:.2f}s",
    )
    return outcome
