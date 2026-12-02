"""存储占用扫描：把占用拆成互斥的 6 类，并测量可清理项。

分类互斥的含义：同一个字节只会在一个分类里出现，因此 6 类相加
等于“StarDebate 已用”总量。``__pycache__`` 一律归入「缓存与临时」，
其它分类在遍历时都会跳过它。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from workers.platform.storage import paths

MonitorFn = Callable[[str, str], None]
ProgressFn = Callable[[str], None]

# ── 可清理项 key ────────────────────────────────────────────────
CLEAN_PYCACHE = "pycache"
CLEAN_STP_TEMP = "stp_temp"
CLEAN_OLD_LOGS = "old_logs"
CLEAN_POOL_CACHE = "pool_cache"
CLEAN_UPDATE_STAGING = "update_staging"
CLEAN_OLD_PATCHES = "old_patches"
CLEAN_NATIVE_DB = "native_db"
CLEAN_CHROMIUM = "chromium"
CLEAN_OLD_BACKUPS = "old_backups"
CLEAN_ORPHAN_RELEASE = "orphan_release"

SAFE_KEYS = (CLEAN_PYCACHE, CLEAN_STP_TEMP, CLEAN_OLD_LOGS, CLEAN_POOL_CACHE)
CAUTIOUS_KEYS = (
    CLEAN_UPDATE_STAGING,
    CLEAN_OLD_PATCHES,
    CLEAN_NATIVE_DB,
    CLEAN_CHROMIUM,
    CLEAN_OLD_BACKUPS,
    CLEAN_ORPHAN_RELEASE,
)

TIER_SAFE = "safe"
TIER_CAUTIOUS = "cautious"

_PYCACHE = "__pycache__"


@dataclass
class StorageEntry:
    """分类下的一条子项（可展开查看的具体位置）。"""
    name: str
    path: str
    size: int
    note: str = ""


@dataclass
class StorageCategory:
    key: str
    name: str
    size: int
    description: str
    entries: list[StorageEntry] = field(default_factory=list)


@dataclass
class CleanItem:
    key: str
    title: str
    detail: str
    tier: str
    size: int
    count: int = 0
    enabled: bool = True


@dataclass
class StorageSnapshot:
    categories: list[StorageCategory] = field(default_factory=list)
    clean_items: list[CleanItem] = field(default_factory=list)
    scanned_at: float = 0.0
    project_path: str = ""

    @property
    def total_size(self) -> int:
        return sum(category.size for category in self.categories)

    @property
    def cleanable_size(self) -> int:
        return sum(item.size for item in self.clean_items if item.enabled)

    def category(self, key: str) -> StorageCategory | None:
        for category in self.categories:
            if category.key == key:
                return category
        return None

    def clean_item(self, key: str) -> CleanItem | None:
        for item in self.clean_items:
            if item.key == key:
                return item
        return None

    def checked_size(self, keys: Iterable[str]) -> int:
        wanted = set(keys)
        return sum(item.size for item in self.clean_items if item.key in wanted)


# ══════════════════════════════════════════════════════════════
#  目录遍历
# ══════════════════════════════════════════════════════════════

def _normalize(paths_in: Iterable[str]) -> set[str]:
    return {os.path.normcase(os.path.abspath(path)) for path in paths_in if path}


def walk_stats(path: str, skip_paths: Iterable[str] = (),
               pycache_sink: list[tuple[str, int, int]] | None = None,
               skip_files: Iterable[str] = ()) -> tuple[int, int]:
    """递归统计目录大小。

    Args:
        path: 起始目录
        skip_paths: 需要整棵跳过的绝对路径
        pycache_sink: 传入列表时，``__pycache__`` 不参与合计，而是把
            (路径, 大小, 文件数) 追加进去由调用方统一归类。
        skip_files: 需要从合计中排除的单个文件（如根目录的历史更新包）。

    Returns:
        (字节数, 文件数)
    """
    if not path or not os.path.isdir(path):
        return 0, 0
    skip = _normalize(skip_paths)
    skip_file_set = _normalize(skip_files)
    total = 0
    files = 0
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
                            if os.path.normcase(entry.path) in skip:
                                continue
                            if entry.name == _PYCACHE:
                                if pycache_sink is not None:
                                    size, count = walk_stats(entry.path)
                                    pycache_sink.append((entry.path, size, count))
                                continue
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            if os.path.normcase(entry.path) in skip_file_set:
                                continue
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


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
#  扫描
# ══════════════════════════════════════════════════════════════

def scan_storage(progress: ProgressFn = None,
                 monitor: MonitorFn = None) -> StorageSnapshot:
    """扫描全部存储分类与可清理项。"""
    started = time.time()
    _monitor(monitor, "variable_watch", "storage: scan_storage() 开始")
    _emit(progress, "正在定位程序目录…")

    root = paths.app_root()
    project = paths.current_project_path()
    snapshot = StorageSnapshot(scanned_at=time.time(), project_path=project)

    config_path = paths.config_dir()
    plugins_path = paths.plugins_dir()
    logs_path = paths.logs_dir()
    backups_path = paths.backups_dir()
    staging_path = paths.staging_dir()
    stp_temp_path = paths.stp_temp_dir()
    exercise_path = paths.exercise_sessions_dir()
    training_path = paths.training_sessions_dir()
    chromium_path = paths.chromium_dir()

    # 归类到其它分类的目录/文件，计算应用本体时必须跳过
    classified = [
        config_path, plugins_path, logs_path, backups_path,
        staging_path, stp_temp_path, exercise_path, training_path,
    ]
    patch_files = paths.patch_packages()

    # ── ① __pycache__（全程序目录，统一算入缓存） ────────────────
    _emit(progress, "正在统计 __pycache__…")
    pycache_dirs: list[tuple[str, int, int]] = []
    walk_stats(root, pycache_sink=pycache_dirs)
    pycache_size = sum(item[1] for item in pycache_dirs)

    # ── ② 应用本体（减去已归类子目录、更新包与 __pycache__） ────
    _emit(progress, "正在统计应用本体…")
    app_size, app_files = walk_stats(
        root, skip_paths=classified, skip_files=patch_files
    )

    # ── ③ 日志（并入缓存类） ────────────────────────────────────
    _emit(progress, "正在统计日志…")
    log_size, log_files = walk_stats(logs_path)

    # ── ④ 临时目录 ──────────────────────────────────────────────
    _emit(progress, "正在统计临时文件…")
    staging_size, _ = walk_stats(staging_path)
    stp_temp_size, stp_temp_files = walk_stats(stp_temp_path)

    # ── ⑤ 资料池缓存（属于项目文件夹，但归入缓存类） ────────────
    _emit(progress, "正在统计资料池缓存…")
    pool_dirs = paths.pool_cache_dirs(project)
    pool_cache_size = sum(paths.path_size(path) for path in pool_dirs)

    # ── ⑥ 根目录历史更新包（从应用本体中剥离，归入缓存类） ──────
    patch_size = 0
    for path in patch_files:
        try:
            patch_size += os.path.getsize(path)
        except OSError:
            continue

    cache_size = (
        pycache_size + log_size + staging_size + stp_temp_size
        + pool_cache_size + patch_size
    )
    cache_entries = []
    if pycache_dirs:
        cache_entries.append(StorageEntry(
            "__pycache__", root, pycache_size,
            f"{len(pycache_dirs)} 处 · {sum(item[2] for item in pycache_dirs)} 个文件",
        ))
    if stp_temp_size or os.path.isdir(stp_temp_path):
        cache_entries.append(StorageEntry(
            ".stp_temp", stp_temp_path, stp_temp_size, "插件安装临时目录",
        ))
    if log_size or os.path.isdir(logs_path):
        cache_entries.append(StorageEntry(
            "日志", logs_path, log_size, f"{log_files} 个文件（含 native.db）",
        ))
    if staging_size or os.path.isdir(staging_path):
        cache_entries.append(StorageEntry(
            "_update_staging", staging_path, staging_size, "更新暂存目录",
        ))
    for path in pool_dirs:
        cache_entries.append(StorageEntry(
            os.path.basename(path), path, paths.path_size(path), "资料池索引缓存",
        ))
    for path in patch_files:
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        cache_entries.append(StorageEntry(
            os.path.basename(path), path, size, "历史更新包",
        ))

    # ── ⑦ 配置与数据 ────────────────────────────────────────────
    _emit(progress, "正在统计配置与数据…")
    config_size, config_files = walk_stats(config_path)
    backups_size, _ = walk_stats(backups_path)
    exercise_size, _ = walk_stats(exercise_path)
    training_size, _ = walk_stats(training_path)
    data_size = config_size + backups_size + exercise_size + training_size
    data_entries = []
    for name, path, size, note in (
        ("配置 config/", config_path, config_size, f"{config_files} 个文件"),
        ("配置备份 backups/", backups_path, backups_size, "更新前自动备份"),
        ("训练记录", exercise_path, exercise_size, "exercise_sessions/"),
        ("练习记录", training_path, training_size, "training_sessions/"),
    ):
        if size or os.path.isdir(path):
            data_entries.append(StorageEntry(name, path, size, note))

    # ── ⑧ 插件 ──────────────────────────────────────────────────
    _emit(progress, "正在统计插件…")
    plugin_size, plugin_files = walk_stats(plugins_path)
    plugin_entries = []
    if os.path.isdir(plugins_path):
        try:
            for name in sorted(os.listdir(plugins_path)):
                full = os.path.join(plugins_path, name)
                if not os.path.isdir(full):
                    continue
                size, _ = walk_stats(full)
                plugin_entries.append(StorageEntry(name, full, size, "插件目录"))
        except OSError:
            pass

    # ── ⑨ 网页 AI 浏览器 ────────────────────────────────────────
    _emit(progress, "正在统计网页 AI 浏览器…")
    chromium_size, chromium_files = walk_stats(chromium_path)
    chromium_entries = []
    if os.path.isdir(chromium_path):
        chromium_entries.append(StorageEntry(
            "Chromium", chromium_path, chromium_size,
            "Playwright 全局目录，删除后网页版 AI 需重新下载",
        ))

    # ── ⑩ 辩论作品 ──────────────────────────────────────────────
    _emit(progress, "正在统计辩论作品…")
    debate_entries: list[StorageEntry] = []
    debate_size = 0
    if project:
        pool_skip = paths.pool_cache_dirs(project)
        project_size, project_files = walk_stats(project, skip_paths=pool_skip)
        debate_size += project_size
        debate_entries.append(StorageEntry(
            os.path.basename(project.rstrip("\\/")) or project,
            project, project_size, f"{project_files} 个文件 · {project}",
        ))
    else:
        project_files = 0
    project_key = os.path.normcase(project) if project else ""
    for path in paths.stardebate_files():
        if project_key and os.path.normcase(path).startswith(project_key):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        debate_size += size
        debate_entries.append(StorageEntry(
            os.path.basename(path), path, size, ".stardebate 导出文件",
        ))

    # ── 组装分类 ────────────────────────────────────────────────
    debate_count = sum(1 for entry in debate_entries if entry.path.endswith(".stardebate"))
    snapshot.categories = [
        StorageCategory(
            "debate", "辩论文件", debate_size,
            f"{len(debate_entries) - debate_count} 个项目 · {debate_count} 个 .stardebate",
            debate_entries,
        ),
        StorageCategory(
            "app", "应用本体", app_size,
            f"程序文件 {app_files} 个（不含插件/配置/日志/缓存）",
            [StorageEntry("程序目录", root, app_size, f"{app_files} 个文件")],
        ),
        StorageCategory(
            "cache", "缓存与临时", cache_size,
            "字节码 · 临时目录 · 资料池缓存 · 日志 · 更新包",
            cache_entries,
        ),
        StorageCategory(
            "config", "配置与数据", data_size,
            f"配置 {config_files} 个 · 会话与训练记录",
            data_entries,
        ),
        StorageCategory(
            "plugin", "插件", plugin_size,
            f"{len(plugin_entries)} 个已安装（{plugin_files} 个文件）",
            plugin_entries,
        ),
        StorageCategory(
            "chromium", "网页 AI 浏览器", chromium_size,
            f"Playwright 缓存 {chromium_files} 个文件",
            chromium_entries,
        ),
    ]

    # ── 可清理项 ────────────────────────────────────────────────
    _emit(progress, "正在测量可清理项…")
    snapshot.clean_items = _measure_clean_items(
        root=root,
        project=project,
        pycache_size=pycache_size,
        pycache_count=len(pycache_dirs),
        stp_temp_size=stp_temp_size,
        stp_temp_files=stp_temp_files,
        log_size=log_size,
        staging_size=staging_size,
        pool_cache_size=pool_cache_size,
        pool_dirs=pool_dirs,
        chromium_size=chromium_size,
        chromium_files=chromium_files,
        patch_size=patch_size,
        patch_count=len(patch_files),
    )

    elapsed = time.time() - started
    _emit(progress, f"扫描完成，用时 {elapsed:.1f}s")
    _monitor(
        monitor, "variable_watch",
        f"storage: scan_storage() 完成 → 总量 {paths.human_size(snapshot.total_size)}，"
        f"可清理 {paths.human_size(snapshot.cleanable_size)}，用时 {elapsed:.2f}s",
    )
    return snapshot


def _measure_clean_items(root: str, project: str, pycache_size: int, pycache_count: int,
                         stp_temp_size: int, stp_temp_files: int, log_size: int,
                         staging_size: int, pool_cache_size: int, pool_dirs: list[str],
                         chromium_size: int, chromium_files: int,
                         patch_size: int, patch_count: int) -> list[CleanItem]:
    old_logs = paths.old_log_files()
    old_logs_size = 0
    for path in old_logs:
        try:
            old_logs_size += os.path.getsize(path)
        except OSError:
            continue

    native_files = paths.native_db_files()
    native_size = sum(paths.path_size(path) for path in native_files)

    old_backups = paths.old_backup_dirs()
    old_backup_size = sum(paths.path_size(path) for path in old_backups)

    update_busy = paths.update_in_progress()
    staging_detail = "更新暂存目录"
    if update_busy:
        staging_detail = "检测到未完成的更新或修复，暂不可清理"
    elif not staging_size:
        staging_detail = "当前没有暂存文件"

    return [
        CleanItem(
            CLEAN_PYCACHE, "__pycache__ 字节码缓存",
            f"程序目录内 {pycache_count} 处，删除后首次运行会重新生成",
            TIER_SAFE, pycache_size, pycache_count,
        ),
        CleanItem(
            CLEAN_STP_TEMP, ".stp_temp 插件安装临时目录",
            "插件安装解包残留，可安全删除",
            TIER_SAFE, stp_temp_size, stp_temp_files,
        ),
        CleanItem(
            CLEAN_OLD_LOGS, f"旧日志（超过 {paths.LOG_RETENTION_DAYS} 天）",
            f"保留最新日志，共 {len(old_logs)} 个文件",
            TIER_SAFE, old_logs_size, len(old_logs),
        ),
        CleanItem(
            CLEAN_POOL_CACHE, "资料池索引缓存",
            "搜索缓存与文本缓存，删除后会自动重建",
            TIER_SAFE, pool_cache_size, len(pool_dirs),
        ),
        CleanItem(
            CLEAN_UPDATE_STAGING, "更新暂存 _update_staging",
            staging_detail,
            TIER_CAUTIOUS, staging_size, 1 if staging_size else 0,
            enabled=not update_busy,
        ),
        CleanItem(
            CLEAN_OLD_PATCHES, "历史更新包",
            f"程序根目录下 {patch_count} 个 update_v*_to_v*.zip，"
            "已安装或过期后即可删除（离线更新需重新下载）",
            TIER_CAUTIOUS, patch_size, patch_count,
        ),
        CleanItem(
            CLEAN_NATIVE_DB, "原生事件库 native.db",
            "调试台事件记录，删除后调试台历史事件清空",
            TIER_CAUTIOUS, native_size, len(native_files),
        ),
        CleanItem(
            CLEAN_CHROMIUM, "网页 AI 浏览器 Chromium",
            "位于 %LOCALAPPDATA%\\ms-playwright，删除后网页版 AI 需重新下载",
            TIER_CAUTIOUS, chromium_size, chromium_files,
        ),
        CleanItem(
            CLEAN_OLD_BACKUPS, "旧配置备份",
            f"保留最新 1 份，共 {len(old_backups)} 份可删除（关于页可恢复备份）",
            TIER_CAUTIOUS, old_backup_size, len(old_backups),
        ),
        CleanItem(
            CLEAN_ORPHAN_RELEASE, "发布附件残留",
            _orphan_release_detail(),
            TIER_CAUTIOUS,
            sum(paths.path_size(path) for path in paths.orphan_release_files()),
            len(paths.orphan_release_files()),
            enabled=not update_busy,
        ),
    ]


def _orphan_release_detail() -> str:
    from workers.platform.integrity.scanner import load_local_manifest
    manifest, _ = load_local_manifest(paths.app_root())
    if manifest is None:
        return "缺少发布清单，暂不可判定"
    count = len(paths.orphan_release_files())
    return f"发布清单未登记的 {count} 个全量包或安装包，需手动勾选后删除"
