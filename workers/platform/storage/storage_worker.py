"""存储页的后台任务：扫描与清理都在线程池里跑，避免卡住 UI。"""

from __future__ import annotations

import traceback

from PyQt5.QtCore import QObject, QRunnable, pyqtSignal

from .monitor import monitor
from .storage_cleaner import run_clean
from .storage_scanner import scan_storage


class StorageScanSignals(QObject):
    progress = pyqtSignal(str)
    finished = pyqtSignal(object)   # StorageSnapshot
    failed = pyqtSignal(str)


class StorageScanWorker(QRunnable):
    """扫描全部存储分类。"""

    def __init__(self):
        super().__init__()
        self.signals = StorageScanSignals()
        self.setAutoDelete(True)

    def run(self):
        monitor("function_watch", "storage: StorageScanWorker.run() 开始")
        try:
            snapshot = scan_storage(
                progress=self.signals.progress.emit,
                monitor=monitor,
            )
        except BaseException as exc:
            traceback.print_exc()
            monitor("function_watch", f"storage: 扫描失败 → {exc}")
            self.signals.failed.emit(str(exc))
            return
        monitor("function_watch", "storage: StorageScanWorker.run() 结束")
        self.signals.finished.emit(snapshot)


class StorageCleanSignals(QObject):
    progress = pyqtSignal(str)
    finished = pyqtSignal(object)   # CleanOutcome
    failed = pyqtSignal(str)


class StorageCleanWorker(QRunnable):
    """按勾选项清理缓存 / 临时文件。"""

    def __init__(self, keys):
        super().__init__()
        self._keys = list(keys)
        self.signals = StorageCleanSignals()
        self.setAutoDelete(True)

    def run(self):
        monitor("function_watch", f"storage: StorageCleanWorker.run() → {self._keys}")
        try:
            outcome = run_clean(
                self._keys,
                progress=self.signals.progress.emit,
                monitor=monitor,
            )
        except BaseException as exc:
            traceback.print_exc()
            monitor("function_watch", f"storage: 清理失败 → {exc}")
            self.signals.failed.emit(str(exc))
            return
        self.signals.finished.emit(outcome)
