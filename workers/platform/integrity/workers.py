"""完整性检查 / 下载修复后台线程。"""

from __future__ import annotations

import os

from PyQt5.QtCore import QThread, Qt, pyqtSignal

from components.resources.res_path import get_resource_root
from workers.platform.updater.diff_downloader import DiffDownloadWorker
from .cache import cache_cloud_manifest
from .cloud import fetch_release_manifest
from .repairer import apply_staged, clear_active_flag
from .scanner import (
    ACTIVE_FLAG_REL,
    IntegrityError,
    load_local_manifest,
    manifest_fingerprint,
    scan_files,
    scan_orphans,
)


class IntegrityCheckWorker(QThread):
    progress = pyqtSignal(str)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, manual: bool = True, parent=None):
        super().__init__(parent)
        self.manual = manual
        self._cancelled = False

    def stop(self):
        self._cancelled = True

    def run(self):
        root = get_resource_root()
        try:
            self.progress.emit("正在读取本地校验基准...")
            manifest, source = load_local_manifest(root)
            release = None
            if self.manual and manifest is None:
                self.progress.emit("正在获取云端校验基准...")
                release = fetch_release_manifest(self._current_version())
                manifest, source = release["manifest"], "cloud"
            if manifest is None:
                raise IntegrityError("没有可用的本地或云端校验清单")
            self.progress.emit("正在校验应用文件...")
            result = scan_files(manifest, root, lambda: self._cancelled)
            if self.manual:
                self.progress.emit("正在复核云端清单...")
                try:
                    if release is None:
                        release = fetch_release_manifest(self._current_version())
                    if manifest_fingerprint(release["manifest"]) != manifest_fingerprint(manifest):
                        self.progress.emit("云端清单有变化，正在按云端基准重扫...")
                        manifest, source = release["manifest"], "cloud"
                        result = scan_files(manifest, root, lambda: self._cancelled)
                except IntegrityError as exc:
                    # 本地校验结果仍可信，网络复核失败不改变文件状态。
                    self.progress.emit(f"云端复核跳过：{exc}")
            if release is not None:
                cache_cloud_manifest(release["manifest"], root)
            result.update(
                manifest=manifest,
                source=source,
                release=release,
                orphans=scan_orphans(manifest, root),
            )
            result["can_repair"] = bool(result["issues"])
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))

    @staticmethod
    def _current_version() -> str:
        from workers.platform.updater.update_utils import get_config_version
        return get_config_version()


class IntegrityRepairWorker(QThread):
    progress = pyqtSignal(int, int, str)
    status = pyqtSignal(str)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, result: dict, parent=None):
        super().__init__(parent)
        self.result = result
        self._downloader = None
        self._root = ""

    def stop(self):
        if self._downloader is not None:
            self._downloader.stop()
        self.status.emit("正在取消，等待当前下载结束...")

    def run(self):
        root = get_resource_root()
        self._root = root
        staging = os.path.join(root, "_update_staging", "integrity")
        active = os.path.join(root, ACTIVE_FLAG_REL)
        os.makedirs(os.path.dirname(active), exist_ok=True)
        try:
            with open(active, "w", encoding="utf-8") as stream:
                stream.write(" repairing ")
            release = self.result.get("release") or {}
            manifest = self.result["manifest"]
            if not release:
                from .cloud import fetch_release_manifest
                release = fetch_release_manifest(self._current_version())
            needed = self.result["issues"]
            self.status.emit(f"正在下载 {len(needed)} 个需要修复的文件...")
            self._downloader = DiffDownloadWorker(
                manifest, release["zip_url"], needed, staging)
            self._downloader.progress.connect(self._on_download_progress, Qt.DirectConnection)
            self._downloader.download_failed.connect(self._on_download_failed, Qt.DirectConnection)
            self._downloader.download_finished.connect(self._on_download_finished, Qt.DirectConnection)
            self._downloader.fallback_started.connect(
                lambda reason: self.status.emit("差分下载失败，正在尝试整包兜底..."),
                Qt.DirectConnection,
            )
            self._downloader.start()
            self._downloader.wait()
        except Exception as exc:
            clear_active_flag(root)
            self.failed.emit(str(exc))

    def _on_download_progress(self, received, total, path):
        self.progress.emit(received, total, path)

    def _on_download_failed(self, message):
        clear_active_flag(self._root)
        self.failed.emit(message)

    def _on_download_finished(self, staged):
        self.status.emit("下载完成，正在备份并修复文件...")
        result = apply_staged(
            self.result["manifest"], os.path.join(self._root, "_update_staging", "integrity"),
            root=self._root,
            progress=lambda done, total: self.progress.emit(done, total, "正在修复"),
        )
        clear_active_flag(self._root)
        self.finished.emit(result)

    @staticmethod
    def _current_version() -> str:
        from workers.platform.updater.update_utils import get_config_version
        return get_config_version()
