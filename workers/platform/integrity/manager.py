"""完整性功能主进程管理器：互斥、进度、结果与重启。"""

from __future__ import annotations

import logging
import os
import sys

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from components.dialogs.popup_dialog import CustomDialog
from components.resources.res_path import get_resource_root
from workers.platform.storage.paths import update_in_progress
from workers.platform.updater.update_utils import get_config_version
from .cache import export_report, load_cache, save_result
from .repairer import request_restart
from .scanner import RESTART_FLAG_REL
from .workers import IntegrityCheckWorker, IntegrityRepairWorker

logger = logging.getLogger("StarDebate.integrity.manager")


class IntegrityManager(QObject):
    check_finished = pyqtSignal(object)
    repair_finished = pyqtSignal(object)
    # 统一的任务生命周期信号，供按钮转圈态订阅（避免 UI 侧 scattered 判断）
    check_started = pyqtSignal()
    task_finished = pyqtSignal()

    def __init__(self, main_window=None):
        super().__init__(main_window)
        self.main_window = main_window
        self._log_client = None
        self._check_worker = None
        self._repair_worker = None
        self._progress = None
        self._result_dialog = None
        self.last_result = None

    @property
    def busy(self) -> bool:
        return self._check_worker is not None or self._repair_worker is not None

    @property
    def is_checking(self) -> bool:
        """检查或修复是否在飞（与 busy 同义，供 UI 侧语义化调用）。"""
        return self.busy

    @property
    def available(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    def inject_log_client(self, client) -> None:
        self._log_client = client

    def _monitor(self, event: str, detail: str = "") -> None:
        if self._log_client is not None:
            try:
                self._log_client.monitor(f"integrity.{event}", detail)
            except Exception:
                pass
        logger.info("[monitor] integrity.%s → %s", event, detail)

    def _updater_busy(self) -> bool:
        updater = getattr(self.main_window, "_updater_mgr", None)
        # 纯检查阶段也要互斥：两个按钮并发请求 GitHub 会触发
        # QNetworkAccessManager 信号串扰（响应体为空）。
        # 差异扫描（全量哈希）不在 is_checking 覆盖范围内，必须单独计入，
        # 否则扫描期间可再开一条哈希线程与进度条抢 CPU。
        return bool((updater and (getattr(updater, "_github_updating", False)
                                 or getattr(updater, "is_checking", False)
                                 or getattr(updater, "is_manifest_scanning", False)))
                    or update_in_progress())

    def start_check(self, parent=None, manual: bool = True) -> bool:
        if not self.available:
            CustomDialog.warning(parent, "文件完整性", "源码版请使用 Git 检查改动；修复功能仅在 EXE 版开放。")
            return False
        if self.busy:
            CustomDialog.information(parent, "文件完整性", "已有完整性检查或修复正在进行。")
            return False
        if self._updater_busy():
            CustomDialog.warning(parent, "文件完整性", "更新正在进行，请等待更新完成后再检查。")
            return False
        from .integrity_dialog import IntegrityProgressDialog
        self._progress = IntegrityProgressDialog(parent, repairing=False)
        self._progress.cancelled.connect(self.cancel)
        self._progress.show()
        self._check_worker = IntegrityCheckWorker(manual, self)
        self._check_worker.progress.connect(self._on_progress)
        self._check_worker.finished.connect(self._on_check_finished)
        self._check_worker.failed.connect(self._on_check_failed)
        self._monitor("check_started", "手动检查" if manual else "自动检查")
        self._check_worker.start()
        self.check_started.emit()
        return True

    def start_repair(self, result: dict, parent=None) -> bool:
        if not self.available or self.busy or self._updater_busy():
            CustomDialog.warning(parent, "文件完整性", "当前状态不允许修复，请等待其它任务完成。")
            return False
        if not result.get("issues"):
            return False
        if not result.get("runtime_ok", True) and not result.get("issues"):
            return False
        count = len(result["issues"])
        if not CustomDialog.confirm(
            parent, "修复应用文件",
            f"将从 v{result.get('manifest_version', '')} 下载并修复 {count} 个文件。\n\n"
            "仅修复应用文件；用户项目、插件、扩展和个人配置不会被修改。\n"
            "覆盖前会保留损坏文件备份（最近两次）。",
            ok_text="开始修复",
        ):
            return False
        from .integrity_dialog import IntegrityProgressDialog
        self._progress = IntegrityProgressDialog(parent, repairing=True)
        self._progress.cancelled.connect(self.cancel)
        self._progress.show()
        self._repair_worker = IntegrityRepairWorker(result, self)
        self._repair_worker.progress.connect(self._on_repair_progress)
        self._repair_worker.status.connect(self._on_progress)
        self._repair_worker.finished.connect(self._on_repair_finished)
        self._repair_worker.failed.connect(self._on_repair_failed)
        self._monitor("repair_started", f"{count} 个文件")
        self._repair_worker.start()
        self.check_started.emit()
        return True

    def _on_progress(self, message: str) -> None:
        if self._progress:
            self._progress.set_status(message)

    def _on_repair_progress(self, received: int, total: int, path: str) -> None:
        if self._progress:
            self._progress.set_progress(received, total, path)

    def _close_progress(self) -> None:
        if self._progress:
            self._progress.close()
            self._progress.deleteLater()
            self._progress = None

    def _on_check_finished(self, result: dict) -> None:
        self._check_worker = None
        self._close_progress()
        self.last_result = result
        try:
            save_result(result, result["manifest"], result.get("source", ""))
            result["report_path"] = export_report(result)
        except OSError as exc:
            logger.warning("完整性结果保存失败: %s", exc)
        self._monitor("check_finished", f"异常 {len(result['issues'])} 个")
        self.check_finished.emit(result)
        self.task_finished.emit()
        from .integrity_dialog import IntegrityResultDialog
        self._result_dialog = IntegrityResultDialog(result, self, self._progress_parent())
        self._result_dialog.show()

    def _on_check_failed(self, message: str) -> None:
        self._check_worker = None
        self._close_progress()
        self._monitor("check_failed", message)
        self.task_finished.emit()
        CustomDialog.error(self._progress_parent(), "检查失败", message)

    def _on_repair_finished(self, result: dict) -> None:
        self._repair_worker = None
        self._close_progress()
        repaired = sum(item["status"] == "repaired" for item in result["applied"])
        failed = sum(item["status"] == "failed" for item in result["applied"])
        self._monitor("repair_finished", f"成功 {repaired}，失败 {failed}")
        self.repair_finished.emit(result)
        self.task_finished.emit()
        if result.get("replaced"):
            restart = CustomDialog.question(
                self._progress_parent(), "修复完成",
                f"已修复 {repaired} 个文件，失败 {failed} 个。\n\n"
                "部分应用文件已经替换，需要重启后生效。是否立即重启？",
                buttons=[("稍后重启", "later"), ("立即重启", "restart")],
            )
            if restart == "restart":
                if request_restart():
                    QTimer.singleShot(0, self.restart_now)
                else:
                    CustomDialog.warning(self._progress_parent(), "需要手动重启", "修复完成，但无法写入重启标记，请手动关闭并重新打开应用。")
        else:
            CustomDialog.warning(self._progress_parent(), "修复未完成", f"成功 {repaired} 个，失败 {failed} 个。\n未替换的文件没有回滚，可重新检查后重试。")

    def _on_repair_failed(self, message: str) -> None:
        self._repair_worker = None
        self._close_progress()
        self._monitor("repair_failed", message)
        self.task_finished.emit()
        CustomDialog.error(self._progress_parent(), "修复失败", f"{message}\n\n已下载或已修复的文件不会回滚。")

    def cancel(self) -> None:
        # 不在此处发 task_finished：工作线程还没真正退出，提前停圈会允许
        # 用户再次触发；终态由 finished/failed 回调统一发出。
        if self._check_worker:
            self._check_worker.stop()
        if self._repair_worker:
            self._repair_worker.stop()

    def restart_now(self) -> None:
        from PyQt5.QtWidgets import QApplication
        for window in QApplication.topLevelWidgets():
            window.close()
        QApplication.quit()

    def restart_pending(self) -> bool:
        return os.path.isfile(os.path.join(get_resource_root(), RESTART_FLAG_REL))

    def summary_text(self) -> str:
        cache = load_cache()
        if not cache:
            return "尚未检查文件完整性"
        count = int(cache.get("issue_count", 0))
        if count:
            return f"上次发现 {count} 个异常文件（{cache.get('checked_at', '')}）"
        if cache.get("runtime_ok") is False:
            return "上次发现运行库缺失（无法自动修复）"
        return f"上次检查正常 · {cache.get('checked', 0)} 个文件"

    def _progress_parent(self):
        return self._result_dialog or self.main_window
