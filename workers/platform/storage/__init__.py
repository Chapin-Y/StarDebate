"""存储统计与清理模块。

对外 API：
| 对象 | 说明 |
|------|------|
| ``scan_storage(progress, monitor)`` | 扫描 6 类占用 + 可清理项，返回 ``StorageSnapshot`` |
| ``run_clean(keys, progress, monitor)`` | 按 key 清理，返回 ``CleanOutcome`` |
| ``StorageScanWorker`` / ``StorageCleanWorker`` | QRunnable 包装，通过 ``signals`` 回传 |
| ``load_config`` / ``save_config`` | ``config/storage_settings.json`` 读写 |
| ``paths`` | 所有可扫描 / 可清理位置的唯一出处 |
"""

from .storage_cleaner import CleanOutcome, run_clean
from .storage_scanner import (
    CAUTIOUS_KEYS,
    CLEAN_CHROMIUM,
    CLEAN_NATIVE_DB,
    CLEAN_OLD_BACKUPS,
    CLEAN_OLD_LOGS,
    CLEAN_OLD_PATCHES,
    CLEAN_POOL_CACHE,
    CLEAN_PYCACHE,
    CLEAN_STP_TEMP,
    CLEAN_UPDATE_STAGING,
    SAFE_KEYS,
    TIER_CAUTIOUS,
    TIER_SAFE,
    CleanItem,
    StorageCategory,
    StorageEntry,
    StorageSnapshot,
    scan_storage,
)
from .storage_settings import default_config, load_config, save_config
from .storage_worker import (
    StorageCleanSignals,
    StorageCleanWorker,
    StorageScanSignals,
    StorageScanWorker,
)

__all__ = [
    "CAUTIOUS_KEYS",
    "CLEAN_CHROMIUM",
    "CLEAN_NATIVE_DB",
    "CLEAN_OLD_BACKUPS",
    "CLEAN_OLD_LOGS",
    "CLEAN_OLD_PATCHES",
    "CLEAN_POOL_CACHE",
    "CLEAN_PYCACHE",
    "CLEAN_STP_TEMP",
    "CLEAN_UPDATE_STAGING",
    "CleanItem",
    "CleanOutcome",
    "SAFE_KEYS",
    "StorageCategory",
    "StorageCleanSignals",
    "StorageCleanWorker",
    "StorageEntry",
    "StorageScanSignals",
    "StorageScanWorker",
    "StorageSnapshot",
    "TIER_CAUTIOUS",
    "TIER_SAFE",
    "default_config",
    "load_config",
    "run_clean",
    "save_config",
    "scan_storage",
]
