"""更新器 — 主进程侧管理器（同进程软重启版 v2.0）

流程：
  1. 校验补丁（manifest + SHA256）
  2. 备份 config/
  3. 解压到暂存区
  4. 直接覆盖文件（不退出进程）
  5. 删除旧文件
  6. 清理 __pycache__
  7. 写入 update_state.json {status: "files_replaced"}
  8. 发出监视钩子 → QApplication.quit()
  9. StarDebate.py 的 main_loop() 检测到 files_replaced
     → 改为 "restarting" → 重新调用 main()
  10. 新主窗口检测 restarting → 显示成功通知 → 清理

LogService 保持运行，队列投递不受影响。
"""

from __future__ import annotations
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402

import os
import json
import zipfile
import shutil
import logging
import time as _time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyQt5.QtWidgets import QWidget, QMainWindow

from PyQt5.QtCore import QTimer, pyqtSignal, QObject

from .update_utils import (
    get_project_root,
    get_config_version,
    set_config_version,
    get_staging_dir,
    get_backups_dir,
    get_update_state_path,
    read_update_state,
    write_update_state,
    clean_pycache,
    read_manifest,
    validate_patch_compatibility,
    backup_config_dir,
    list_backups,
    add_ignored_patch,
    remove_ignored_patch,
    get_ignored_patches,
    is_excluded_path,
    apply_new_files,
    execute_deletes,
    needs_restart,
    clear_restart_flag,
    compute_sha256,
    verify_file_hash,
    replace_locked_file,
    save_installed_manifest,
    cleanup_replaced_old_files,
    write_update_check_cache,
    _merge_json_file,
)
from .update_checker import UpdateChecker
from .update_dialogs import (
    UpdateFoundDialog,
    UpdateProgressDialog,
    UpdateSuccessToast,
    RecoveryDialog,
)

logger = logging.getLogger("StarDebate.updater.manager")

# ── 常量 ────────────────────────────────────────────────────────────────
_NEW_FILES_DIR = "new_files"


def _fmt_size(size_bytes: int) -> str:
    """格式化文件大小为人类可读字符串。"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / 1024 / 1024:.1f} MB"


# ════════════════════════════════════════════════════════════════════════
#  UpdateManager — 主进程侧管理器（同进程软重启版）
# ════════════════════════════════════════════════════════════════════════

class UpdateManager(QObject):
    """主进程侧更新管理器（软重启版）。

    支持两种更新路径：
    1. 本地补丁检测：启动时扫描根目录 update_v*.zip
    2. GitHub 链式更新：串联下载多个增量补丁 → 顺序安装 → 重启

    Signals:
        update_started:    更新流程已开始
        update_completed:  更新流程已完成（文件已替换）
        update_cancelled:  用户取消或更新失败
    """

    update_started = pyqtSignal()
    update_completed = pyqtSignal()
    update_cancelled = pyqtSignal()
    # 检查结果缓存已更新（关于页据此就地刷新版本卡片文案）
    check_cache_updated = pyqtSignal()
    # GitHub 在线检查开始 / 结束（任一终态都算结束），供按钮转圈态订阅
    github_check_started = pyqtSignal()
    github_check_finished = pyqtSignal(bool, str)  # (settled_ok, reason)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._main_window = parent
        self._project_root = get_project_root()
        self._checker = UpdateChecker()
        self._progress_panel: UpdateProgressDialog | None = None
        self._success_toast = None    # UpdateSuccessToast | None
        self._current_patch: dict | None = None
        self._updating = False
        self._github_updating = False  # GitHub 下载进行中
        self._github_checking = False  # GitHub 检查请求已发出、尚未收到终态
        # 日志客户端引用（由 StarDebateApp 注入）
        self._log_client = None
        # GitHub 更新检查器
        self._github_checker = None  # GitHubUpdateChecker | None
        self._github_dialog = None   # GitHubUpdateDialog | None
        # manifest 差分更新状态（v3.0）
        self._manifest_rel: dict | None = None       # Release 信息
        self._manifest_scan: dict | None = None      # 差异扫描结果
        self._manifest_scan_worker = None            # ManifestScanWorker
        self._manifest_dl_worker = None              # DiffDownloadWorker
        # manifest 差异扫描（全量哈希本地文件）进行中。
        # 不能用 _github_updating：它在检查终态就已为 False，而扫描还在跑；
        # 也不能复用 _github_updating，因为 _start_manifest_download 拿它做入口守卫。
        self._manifest_scanning = False
        # 启动早期预加载 GitHubUpdateChecker（含 PyQt5.QtNetwork 的 C 扩展加载），
        # 避免用户首次点「检查更新」/「更新尝鲜」时才在按钮回调里加载模块。
        # 失败仅降级 GitHub 在线更新，本地补丁更新不受影响。
        # 注：曾怀疑"钩子活跃期懒加载 pyd 会崩溃"，后被实验证伪；真正的
        # 崩溃根因见 github_checker.check_for_updates 的说明。
        # 失败仅降级 GitHub 在线检查，本地补丁更新不受影响。
        try:
            self._init_github_checker()
        except Exception:
            self._github_checker = None
            logger.warning("GitHubUpdateChecker 预加载失败，GitHub 在线更新不可用", exc_info=True)

    def inject_log_client(self, log_client):
        """注入 LogClient 实例用于监视钩子。"""
        self._log_client = log_client

    @property
    def is_checking(self) -> bool:
        """是否有 GitHub 更新检查在飞（含启动 3 秒后的自动检查）。"""
        return bool(self._github_checking)

    @property
    def is_manifest_scanning(self) -> bool:
        """是否在比对本地文件（manifest 全量哈希扫描）。

        供完整性检查等模块做并发互斥：扫描阶段两个旧标志都是 False，
        不单独暴露就会让两条哈希线程同时跑。
        """
        return bool(self._manifest_scanning)

    # ── 监视钩子快捷方法 ────────────────────────────────────────────
    def _monitor(self, event: str, detail: str = ""):
        """发送监视钩子到日志系统（不阻塞）。"""
        if self._log_client is not None:
            try:
                self._log_client.monitor(f"updater.{event}", detail)
            except Exception:
                pass
        logger.info(f"[monitor] updater.{event} → {detail}")

    def _integrity_busy(self) -> bool:
        # 差异扫描也是全量哈希，必须与完整性检查/修复互斥
        if self._manifest_scanning:
            return True
        integrity = getattr(self._main_window, "_integrity_mgr", None)
        if integrity is not None and integrity.busy:
            return True
        return os.path.isfile(os.path.join(get_staging_dir(), "integrity.active"))

    def _write_check_cache(self, is_latest: bool, latest_version: str) -> None:
        """成功检查后写入结果缓存，并通知订阅方（关于页版本卡片）。"""
        if not write_update_check_cache(is_latest, latest_version):
            return
        self._monitor(
            "github.check_cache",
            f"is_latest={bool(is_latest)}, v{latest_version}",
        )
        self.check_cache_updated.emit()

    # ═══════════════════════════════════════════════════════════════════
    #  启动检测
    # ═══════════════════════════════════════════════════════════════════

    def check_on_startup(self) -> None:
        """启动时检查：先检查残留暂存（重启状态），再扫描新补丁。"""
        # 清理「改名延迟替换」产生的 .old 残留（v3.0 manifest 差分更新）
        old_count = cleanup_replaced_old_files(self._project_root)
        if old_count:
            self._monitor("cleanup.old", f"清理 {old_count} 个延迟替换残留文件")

        state = read_update_state()
        if state:
            status = state.get("status", "")
            if status == "updating":
                logger.warning("检测到上次未完成的更新")
                self._show_recovery(state)
                return
            elif status == "restarting":
                # 软重启后：显示成功通知并清理
                QTimer.singleShot(1500, lambda: self._show_success_notification(state))
                return
            elif status == "files_replaced":
                # 异常情况：文件已替换但未重启 → 当作重启成功处理
                logger.warning("检测到 files_replaced 残留状态，清理并显示通知")
                QTimer.singleShot(1500, lambda: self._show_success_notification({**state, "status": "restarting"}))
                return

        # 正常扫描补丁
        result = self._checker.scan()
        if result:
            self._current_patch = result
            result["current_version"] = get_config_version()
            QTimer.singleShot(500, lambda: self._show_found_dialog(result))

    # ═══════════════════════════════════════════════════════════════════
    #  GitHub 更新检查
    # ═══════════════════════════════════════════════════════════════════

    @trace_feature("检查更新", slow_only=True)
    def check_github(self) -> bool:
        """手动触发 GitHub 更新检查（设置页按钮/菜单调用）。

        返回是否真正发起了请求；调用方（按钮）据此决定是否停圈。"""
        if self._github_updating or self._github_checking:
            return False
        if self._integrity_busy():
            self._show_github_status("文件完整性检查或修复正在进行，请稍后再检查更新")
            return False
        if self._github_checker is None:
            # 预加载失败的兜底：再试一次；仍失败则提示不可用
            try:
                self._init_github_checker()
            except Exception:
                self._github_checker = None
            if self._github_checker is None:
                logger.error("GitHubUpdateChecker 不可用（预加载失败），无法检查在线更新")
                self._show_github_status("GitHub 在线更新不可用（组件加载失败）")
                return False
        self._github_checking = True
        self.github_check_started.emit()
        self._monitor("github.check_start", "手动触发")
        self._github_checker.check_for_updates()
        if self._log_client is not None:
            self._log_client.info("[UPDATER] GitHub 更新检查已触发（手动）")
        return True

    def _settle_github_check(self, ok: bool, reason: str) -> None:
        """检查终态统一复位：只在真正从 checking 退出时发信号。"""
        if not self._github_checking:
            return
        self._github_checking = False
        self._monitor("github.check_end", f"{reason}, ok={ok}")
        self.github_check_finished.emit(bool(ok), reason)

    def _init_github_checker(self) -> None:
        """创建 GitHubUpdateChecker 并连接信号（UpdateManager.__init__ 预加载）。"""
        if self._github_checker is not None:
            return
        from .github_checker import GitHubUpdateChecker  # EXE 打包需包含 PyQt5.QtNetwork
        current_ver = get_config_version()
        self._github_checker = GitHubUpdateChecker(current_ver, self)
        self._github_checker.update_chain_available.connect(self._on_github_chain_available)
        self._github_checker.manifest_update_available.connect(self._on_manifest_update_available)
        self._github_checker.up_to_date.connect(self._on_github_up_to_date)
        self._github_checker.check_failed.connect(self._on_github_check_failed)
        self._github_checker.download_progress.connect(self._on_github_download_progress)
        self._github_checker.chain_download_progress.connect(self._on_github_chain_download_progress)
        self._github_checker.download_finished.connect(self._on_github_download_finished)
        self._github_checker.chain_download_finished.connect(self._on_github_chain_download_finished)
        self._github_checker.download_failed.connect(self._on_github_download_failed)
        # 检查终态 → 复位 is_checking（四个信号互斥，任一到达即结束）
        self._github_checker.update_chain_available.connect(
            lambda _chain: self._settle_github_check(True, "chain"))
        self._github_checker.manifest_update_available.connect(
            lambda *_a: self._settle_github_check(True, "manifest"))
        self._github_checker.up_to_date.connect(
            lambda *_a: self._settle_github_check(True, "up_to_date"))
        self._github_checker.check_failed.connect(
            lambda *_a: self._settle_github_check(False, "failed"))
        logger.info("GitHubUpdateChecker 已初始化")

    def _on_github_chain_available(self, chain: list[dict]) -> None:
        """GitHub 发现补丁链 — 弹出对话框。"""
        if not chain:
            return

        # 注入当前版本到链首（供对话框显示）
        current_ver = get_config_version()
        chain[0]["current_version"] = current_ver

        latest_ver = chain[-1].get("version", "")

        # 检查最新版本是否被忽略
        ignored_versions = get_ignored_patches()
        if any(e.get("filename", "").startswith(f"github_v{latest_ver}") for e in ignored_versions):
            logger.info("GitHub 版本 v%s 已在忽略列表中，跳过", latest_ver)
            self._show_github_status(f"已忽略 v{latest_ver}，如需更新请在设置中重新启用")
            return

        if latest_ver:
            self._write_check_cache(False, latest_ver)

        self._monitor("github.found", f"链: {len(chain)} 个补丁, 终点 v{latest_ver}")

        # 在主窗口状态栏显示提示
        if len(chain) == 1:
            self._show_github_status(f"● 有新版本 v{latest_ver} 可用")
        else:
            self._show_github_status(f"● 发现 {len(chain)} 个更新 (→v{latest_ver})")

        # 弹出更新对话框
        def on_download(chain_data):
            self._start_github_chain_download(chain_data)

        def on_ignore(version):
            add_ignored_patch(f"github_v{version}", f"GitHub v{version} 忽略")
            self._monitor("github.ignore", f"v{version}")
            self._restore_github_status()

        QTimer.singleShot(300, lambda: self._show_github_chain_dialog(
            chain, on_download, on_ignore,
        ))

    def _show_github_chain_dialog(self, chain, on_dl, on_ig):
        from .github_update_dialog import GitHubUpdateDialog  # lazy
        self._github_dialog = GitHubUpdateDialog(
            self._main_window, chain,
            on_download=on_dl, on_ignore=on_ig,
        )
        self._github_dialog.exec_()
        self._github_dialog = None

    def _on_github_up_to_date(self) -> None:
        """GitHub 已是最新版本。

        当前版本为测试版时，说明稳定通道没有更高的正式版，
        提示用户等待下一个正式版，而非笼统的「已是最新」。
        """
        current_ver = get_config_version()
        self._write_check_cache(True, current_ver)
        self._monitor("github.uptodate", current_ver)
        if self._main_window and hasattr(self._main_window, '_update_status'):
            ver = current_ver
            try:
                from .update_utils import is_beta_version
                is_beta = is_beta_version(ver)
            except Exception:
                is_beta = False
            if is_beta:
                self._main_window._update_status(
                    f"当前为测试版 v{ver}，暂无更高正式版；将在下一个正式版发布时更新"
                )
            else:
                self._main_window._update_status(f"已是最新版本 v{current_ver}")

    def _on_github_check_failed(self, error_msg: str) -> None:
        """GitHub 检查失败。"""
        self._monitor("github.error", error_msg)
        if self._main_window and hasattr(self._main_window, '_update_status'):
            self._main_window._update_status(f"检查更新失败: {error_msg}")

    # ═══════════════════════════════════════════════════════════════════
    #  manifest 差分更新流程（v3.0：全量 ZIP + 成员级 Range 下载）
    # ═══════════════════════════════════════════════════════════════════

    def _on_manifest_update_available(self, rel: dict) -> None:
        """GitHub 发现 manifest 式更新 → 启动扫描（下载 manifest + 本地哈希）。"""
        latest_ver = rel.get("version", "")
        # 忽略检查（与补丁链共用同一份忽略列表）
        ignored_versions = get_ignored_patches()
        if any(e.get("filename", "").startswith(f"github_v{latest_ver}") for e in ignored_versions):
            logger.info("GitHub 版本 v%s 已在忽略列表中，跳过", latest_ver)
            self._show_github_status(f"已忽略 v{latest_ver}，如需更新请在设置中重新启用")
            return

        if latest_ver:
            self._write_check_cache(False, latest_ver)

        self._show_github_busy("正在检查更新（比对本地文件）...")
        self._monitor("manifest.check", f"发现 v{latest_ver}，开始差异扫描")

        from .diff_downloader import ManifestScanWorker
        self._manifest_rel = rel
        self._manifest_scanning = True
        self._manifest_scan_worker = ManifestScanWorker(rel, rel["manifest_url"], self)
        self._manifest_scan_worker.scan_progress.connect(self._on_manifest_scan_progress)
        self._manifest_scan_worker.scan_finished.connect(self._on_manifest_scan_finished)
        self._manifest_scan_worker.scan_failed.connect(self._on_manifest_scan_failed)
        self._manifest_scan_worker.start()

    def _on_manifest_scan_progress(self, done: int, total: int) -> None:
        """差异扫描进度：按实际待哈希条目数推进，不带字节信息。"""
        if total <= 0:
            # 无需哈希任何条目（极端情形）→ 直接视为完成，等 scan_finished 接管
            self._show_github_steps("正在检查更新（比对本地文件）...", 1, 1)
            return
        self._show_github_steps(
            f"正在检查更新（比对本地文件）... {done}/{total}", done, total,
        )

    def _on_manifest_scan_failed(self, error_msg: str) -> None:
        """manifest 差异扫描失败。"""
        self._manifest_scanning = False
        self._show_github_status("检查更新失败")
        self._on_github_check_failed(error_msg)

    def _on_manifest_scan_finished(self, result: dict) -> None:
        """差异扫描完成 → 弹出更新对话框（含差分体积信息行）。"""
        self._manifest_scanning = False
        self._restore_github_status()
        self._manifest_scan = result
        manifest = result["manifest"]
        rel = result["release"]
        latest_ver = manifest.get("version", "")
        current_ver = get_config_version()

        # 忽略检查（扫描期间用户可能已忽略旧版本）
        ignored_versions = get_ignored_patches()
        if any(e.get("filename", "").startswith(f"github_v{latest_ver}") for e in ignored_versions):
            return

        needed = result["needed"]
        deleted = result["deleted"]
        if not needed and not deleted:
            self._show_github_status(f"已是最新版本 v{current_ver}")
            self._manifest_scan = None
            return

        self._monitor(
            "manifest.found",
            f"v{latest_ver}: {len(needed)} 个变更, {len(deleted)} 个删除, "
            f"需下载 {result['needed_bytes']} B / 完整 {result['zip_size']} B",
        )
        self._show_github_status(f"● 有新版本 v{latest_ver} 可用")

        # 构造 GitHubUpdateDialog 兼容的链表（单条目 + 差分信息字段）
        chain = [{
            "version": latest_ver,
            "prerelease": rel.get("prerelease", False),
            "release_notes": rel.get("release_notes", ""),
            "html_url": rel.get("html_url", ""),
            "size": result["needed_bytes"],
            "diff_size": result["needed_bytes"],
            "full_size": result["zip_size"],
            "member_count": len(needed),
            "deleted_count": len(deleted),
            "current_version": current_ver,
        }]

        def on_download(_chain_data):
            self._start_manifest_download()

        def on_ignore(version):
            add_ignored_patch(f"github_v{version}", f"GitHub v{version} 忽略")
            self._monitor("manifest.ignore", f"v{version}")
            self._restore_github_status()

        QTimer.singleShot(300, lambda: self._show_github_chain_dialog(
            chain, on_download, on_ignore,
        ))

    @trace_feature("下载更新")
    def _start_manifest_download(self) -> None:
        """开始差分下载（后台线程，三级降级链在 worker 内自动执行）。"""
        if self._github_updating or not self._manifest_scan:
            return
        if self._integrity_busy():
            self._show_github_status("文件完整性修复正在进行，已取消本次更新")
            return
        from .diff_downloader import DiffDownloadWorker

        result = self._manifest_scan
        manifest = result["manifest"]
        rel = result["release"]
        staging_dir = get_staging_dir()
        os.makedirs(staging_dir, exist_ok=True)

        self._github_updating = True
        self._monitor("manifest.download",
                      f"差分下载 {len(result['needed'])} 个成员")
        # 总量已知（压缩字节数）→ 用字节模式，0 B/0 B 里 0 B 是真值，不是编造
        needed_bytes = int(result.get("needed_bytes") or 0)
        if needed_bytes > 0:
            self._show_github_progress(0, 0, needed_bytes)
        else:
            self._show_github_steps("正在下载更新...", 0, len(result["needed"]))

        self._manifest_dl_worker = DiffDownloadWorker(
            manifest, rel["zip_url"], result["needed"], staging_dir, self,
        )
        self._manifest_dl_worker.progress.connect(self._on_manifest_download_progress)
        self._manifest_dl_worker.fallback_started.connect(self._on_manifest_fallback)
        self._manifest_dl_worker.download_finished.connect(self._on_manifest_download_finished)
        self._manifest_dl_worker.download_failed.connect(self._on_github_download_failed)
        self._manifest_dl_worker.start()

    def _on_manifest_download_progress(self, received: int, total: int, current: str) -> None:
        """差分下载进度（received/total 为压缩字节数）。"""
        pct = int(received / max(total, 1) * 100)
        self._show_github_progress(pct, received, total)

    def _on_manifest_fallback(self, reason: str) -> None:
        """第 2 级降级：切换整包下载。"""
        self._monitor("manifest.fallback", reason)
        # 整包下载在首字节回调前没有任何可测量的进度 → 不确定态滚动，不伪造百分比
        self._show_github_busy("差分下载失败，正在使用完整包更新...")

    def _on_manifest_download_finished(self, staged_paths: list) -> None:
        """差分下载完成 → 确认 → 进入应用流程。"""
        self._github_updating = False
        self._restore_github_status()
        self._monitor("manifest.downloaded", f"{len(staged_paths)} 个成员就绪")

        result = self._manifest_scan
        if not result:
            self._on_github_download_failed("更新信息丢失，请重新检查更新")
            return

        from components.dialogs.popup_dialog import CustomDialog
        latest_ver = result["manifest"].get("version", "")
        CustomDialog.information(
            self._main_window,
            "下载完成",
            f"更新文件已下载完成。\n\n"
            "点击「确定」后将自动应用更新并关闭软件。\n"
            f"请重新启动 StarDebate 以使用 v{latest_ver}。",
        )
        self._trigger_manifest_update()

    # ── manifest 更新应用（校验 → 备份 → 覆盖 → 删除 → 清理 → 重启） ──

    @trace_feature("安装更新")
    def _trigger_manifest_update(self) -> None:
        """触发 manifest 更新应用流程。"""
        if self._updating:
            return
        self._updating = True
        self.update_started.emit()

        self._progress_panel = UpdateProgressDialog(self._main_window)
        self._progress_panel.cancelled.connect(self._on_cancelled)
        self._progress_panel.show()

        self._monitor("manifest.apply", "开始应用 manifest 更新")
        self._execute_manifest_update_steps()

    def _execute_manifest_update_steps(self) -> None:
        """manifest 更新执行：校验 → 备份 → (文件已在暂存区) → 覆盖 → 删除 → 清理 → 重启。"""
        result = self._manifest_scan or {}
        manifest = result.get("manifest", {})
        staged: list[str] = result.get("needed_paths") or [
            e["path"] for e in result.get("needed", [])
        ]
        deleted: list[str] = result.get("deleted", [])
        target_version = manifest.get("version", "")

        def step_0():
            """校验暂存文件 SHA256"""
            if self._progress_panel:
                self._progress_panel.set_step(0)
            new_files_root = os.path.join(get_staging_dir(), _NEW_FILES_DIR)
            sha_map = {f["path"]: f["sha256"] for f in manifest.get("files", [])}
            failed = []
            for rel in staged:
                local = os.path.join(new_files_root, rel.replace("/", os.sep))
                expected = sha_map.get(rel, "")
                if expected and not verify_file_hash(local, expected):
                    failed.append(rel)
            if failed:
                self._fail_update(f"SHA256 校验失败: {failed[0]}")
                self._monitor("manifest.validate", f"FAILED {len(failed)} 个文件")
                return
            self._monitor("manifest.validate", f"通过，{len(staged)} 个文件")
            QTimer.singleShot(100, step_1)

        def step_1():
            """备份 config/"""
            if self._progress_panel:
                self._progress_panel.set_step(1)
            config_affected = any(
                p.startswith("config/") for p in staged + deleted)
            if config_affected:
                backup_path = backup_config_dir(get_config_version())
                if backup_path:
                    self._monitor("manifest.backup",
                                  f"配置已备份至 {os.path.basename(backup_path)}")
                else:
                    self._monitor("manifest.backup", "警告：备份失败")
            else:
                self._monitor("manifest.backup", "跳过（无 config 变更）")
            QTimer.singleShot(100, step_2)

        def step_2():
            """文件已在暂存区（差分下载时逐成员落盘）"""
            if self._progress_panel:
                self._progress_panel.set_step(2)
            self._progress_panel.set_custom_status("更新文件已就绪...", 40)
            self._monitor("manifest.staged", f"{len(staged)} 个文件已在暂存区")
            QTimer.singleShot(100, step_3)

        def step_3():
            """覆盖文件（锁定的 exe/dll/pyd 走改名延迟替换，config.json 字段级合并）"""
            if self._progress_panel:
                self._progress_panel.set_step(3)
            self._progress_panel.set_custom_status("正在覆盖文件...", 65)

            new_files_root = os.path.join(get_staging_dir(), _NEW_FILES_DIR)
            copied = 0
            skipped = 0
            renamed = []
            for rel in staged:
                src = os.path.join(new_files_root, rel.replace("/", os.sep))
                dst = os.path.join(self._project_root, rel.replace("/", os.sep))
                try:
                    if rel == "config/config.json":
                        # 字段级合并：保留用户设置，强制更新 version 等白名单键
                        _merge_json_file(src, dst)
                        copied += 1
                        continue
                    if rel.lower().endswith((".exe", ".dll", ".pyd")):
                        ok, mode = replace_locked_file(src, dst)
                        if ok:
                            copied += 1
                            if mode == "renamed":
                                renamed.append(rel)
                        else:
                            skipped += 1
                        continue
                    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                    shutil.copy2(src, dst)
                    copied += 1
                except OSError as e:
                    logger.error("覆盖失败 (%s): %s", rel, e)
                    skipped += 1

            self._monitor("manifest.files", f"覆盖 {copied} 个，跳过 {skipped} 个")
            if renamed:
                self._monitor("manifest.locked",
                              f"改名延迟替换: {', '.join(renamed[:5])}")
            QTimer.singleShot(100, step_4)

        def step_4():
            """删除新版本中已移除的旧文件（依据已安装 manifest 推导）"""
            if self._progress_panel:
                self._progress_panel.set_step(4)
                self._progress_panel.set_custom_status("正在删除旧文件...", 90)
            delete_paths = [p for p in deleted if not is_excluded_path(p)]
            if delete_paths:
                n_del, n_fail = execute_deletes(delete_paths, self._project_root)
                self._monitor("manifest.delete",
                              f"删除 {n_del} 个旧文件，{n_fail} 个失败")
            else:
                self._monitor("manifest.delete", "无删除操作")
            QTimer.singleShot(100, step_5)

        def step_5():
            """清理 __pycache__"""
            if self._progress_panel:
                self._progress_panel.set_step(4)
                self._progress_panel.set_custom_status("正在清理缓存...", 95)
            cleaned = clean_pycache()
            self._monitor("manifest.pycache", f"清理 {cleaned} 个 __pycache__ 目录")
            QTimer.singleShot(100, step_6)

        def step_6():
            """写入版本号 + 持久化已安装 manifest + 触发软重启"""
            if self._progress_panel:
                self._progress_panel.complete()

            set_config_version(target_version)
            save_installed_manifest(manifest)
            state = {
                "status": "files_replaced",
                "target_version": target_version,
                "patch_filename": f"manifest_{target_version}",
                "patch_path": "",
                "has_backup": any(p.startswith("config/") for p in staged + deleted),
                "has_config_changes": any(p.startswith("config/") for p in staged),
                "started_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            write_update_state(state)
            self._monitor("manifest.restart",
                          f"manifest 更新完成，准备软重启至 v{target_version}")
            QTimer.singleShot(800, self._trigger_restart)

        step_0()

    # ── GitHub 链式下载流程 ────────────────────────────────────────────

    def _start_github_chain_download(self, chain: list[dict]) -> None:
        """开始串联下载补丁链到暂存目录。"""
        staging_dir = get_staging_dir()
        self._github_updating = True
        self._monitor("github.chain_download", f"串联下载 {len(chain)} 个补丁")
        if self._log_client is not None:
            self._log_client.info(f"[UPDATER] 开始串联下载 {len(chain)} 个补丁")

        self._show_github_steps(
            f"正在下载第 1/{len(chain)} 个补丁...", 0, len(chain)
        )
        self._github_checker.download_chain(chain, staging_dir)

    def _on_github_download_progress(self, received: int, total: int) -> None:
        """单个文件下载进度更新。"""
        pct = int(received / max(total, 1) * 100)
        self._show_github_progress(pct, received, total)

    def _on_github_chain_download_progress(self, current_idx: int, total_count: int) -> None:
        """链式整体进度更新（按已完成的补丁数计）。"""
        self._show_github_steps(
            f"正在下载第 {current_idx}/{total_count} 个补丁...",
            current_idx - 1, total_count,
        )

    def _on_github_download_finished(self, file_path: str) -> None:
        """单链补丁下载完成（链式由 chain_download_finished 接管）。"""
        self._monitor("github.downloaded", os.path.basename(file_path))

    def _on_github_chain_download_finished(self, paths: list[str]) -> None:
        """链式全部下载完成 — 按顺序应用补丁。"""
        self._github_updating = False
        self._restore_github_status()
        self._monitor("github.chain_done", f"下载完成 {len(paths)} 个补丁")
        if self._log_client is not None:
            self._log_client.info(f"[UPDATER] 链式下载完成: {len(paths)} 个补丁")

        if not paths:
            self._on_github_download_failed("未获取到任何补丁文件")
            return

        # 构建每个补丁的 info dict
        chain_infos = []
        for p in paths:
            manifest = read_manifest(p)
            if not manifest:
                logger.error("无法读取补丁清单: %s", p)
                self._on_github_download_failed(f"补丁文件损坏: {os.path.basename(p)}")
                return
            changes = manifest.get("changes", [])
            info = {
                "patch_filename": os.path.basename(p),
                "patch_path": p,
                "manifest": manifest,
                "to_version": manifest.get("to_version", ""),
                "release_notes": manifest.get("release_notes", ""),
                "file_stats": {
                    "add": sum(1 for c in changes if c["action"] == "add"),
                    "modify": sum(1 for c in changes if c["action"] == "modify"),
                    "delete": sum(1 for c in changes if c["action"] == "delete"),
                },
                "config_affected": any(
                    c["path"].startswith("config/")
                    for c in changes if c["action"] in ("add", "modify")
                ),
                "keep_backup": True,
                "current_version": get_config_version(),
            }
            chain_infos.append(info)

        # 弹出确认对话框
        from components.dialogs.popup_dialog import CustomDialog
        latest_ver = chain_infos[-1]["to_version"]
        CustomDialog.information(
            self._main_window,
            "下载完成",
            f"共 {len(chain_infos)} 个更新补丁已下载完成。\n\n"
            "点击「确定」后将自动关闭软件并应用更新。\n"
            f"请重新启动 StarDebate 以使用 v{latest_ver}。",
        )

        # 触发链式更新应用流程
        self._trigger_chain_update(chain_infos)

    def _on_github_download_failed(self, error_msg: str) -> None:
        """GitHub 下载失败。"""
        self._github_updating = False
        self._monitor("github.dl_error", error_msg)
        self._restore_github_status()
        from components.dialogs.popup_dialog import CustomDialog
        CustomDialog.error(self._main_window, "下载失败", error_msg)

    def _trigger_chain_update(self, chain_infos: list[dict]) -> None:
        """触发链式更新：按顺序应用所有补丁后重启。

        对每个补丁依次执行：SHA256 校验 → 解压到暂存区（后覆盖前） → 积累删除列表。
        所有补丁处理后：备份 config → 统一覆盖 → 统一删除 → 清理 pycache → 重启。
        """
        if self._updating:
            return
        self._updating = True
        self.update_started.emit()

        self._progress_panel = UpdateProgressDialog(self._main_window)
        self._progress_panel.cancelled.connect(self._on_cancelled)
        self._progress_panel.show()

        self._monitor("github.chain_apply",
                      f"开始应用 {len(chain_infos)} 个补丁的链式更新")

        self._execute_chain_update_steps(chain_infos)

    # ── 状态栏辅助 ──────────────────────────────────────────────────────

    def _show_github_status(self, text: str):
        """在状态栏显示更新状态文字（不动进度条）。"""
        mw = self._main_window
        if mw is not None and hasattr(mw, '_update_status'):
            mw._update_status(text)

    def _show_github_steps(self, text: str, done: int, total: int):
        """显示「有步骤但无字节」的进度（扫描文件数、链式第 N 个补丁）。"""
        mw = self._main_window
        if mw is None:
            return
        if hasattr(mw, '_show_status_steps'):
            mw._show_status_steps(text, done, total)
        elif hasattr(mw, '_update_status'):
            mw._update_status(text)

    def _show_github_busy(self, text: str):
        """显示不确定进度（滚动条）：只有在确实无法给出总量时使用。"""
        mw = self._main_window
        if mw is None:
            return
        if hasattr(mw, '_show_status_busy'):
            mw._show_status_busy(text)
        elif hasattr(mw, '_update_status'):
            mw._update_status(text)

    def _show_github_progress(self, pct: int, received: int, total: int):
        """在状态栏显示下载进度。"""
        mw = self._main_window
        if mw and hasattr(mw, '_show_status_progress'):
            mw._show_status_progress(
                f"正在下载更新... {pct}%",
                received, total,
            )
        elif mw and hasattr(mw, '_update_status'):
            mw._update_status(f"正在下载更新... {pct}%"
                              f" ({_fmt_size(received)}/{_fmt_size(total)})")

    def _restore_github_status(self):
        """恢复状态栏普通状态。"""
        mw = self._main_window
        if mw and hasattr(mw, '_hide_status_progress'):
            mw._hide_status_progress()
        elif mw and hasattr(mw, '_update_status'):
            mw._update_status("就绪")

    # ═══════════════════════════════════════════════════════════════════
    #  原 show_manual_install 方法
    # ═══════════════════════════════════════════════════════════════════

    def show_manual_install(self) -> None:
        """弹出文件选择对话框让用户手动选择补丁。"""
        if self._integrity_busy():
            self._show_github_status("文件完整性检查或修复正在进行，请稍后再更新")
            return
        from PyQt5.QtWidgets import QFileDialog

        file_path, _ = QFileDialog.getOpenFileName(
            self._main_window or None,
            "选择更新补丁",
            self._project_root,
            "更新包 (*.zip);;所有文件 (*)",
        )
        if not file_path:
            return

        manifest = read_manifest(file_path)
        if not manifest:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.error(
                self._main_window, "读取失败",
                f"无法读取补丁的 manifest.json。\n\n文件: {os.path.basename(file_path)}",
            )
            return

        current_ver = get_config_version()
        compatible, error_msg = validate_patch_compatibility(manifest, current_ver)
        if not compatible:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.error(self._main_window, "版本不兼容", error_msg)
            return

        to_version = manifest.get("to_version", "")
        changes = manifest.get("changes", [])
        result = {
            "patch_filename": os.path.basename(file_path),
            "patch_path": file_path,
            "manifest": manifest,
            "to_version": to_version,
            "release_notes": manifest.get("release_notes", ""),
            "file_stats": {
                "add": sum(1 for c in changes if c["action"] == "add"),
                "modify": sum(1 for c in changes if c["action"] == "modify"),
                "delete": sum(1 for c in changes if c["action"] == "delete"),
            },
            "config_affected": any(
                c["path"].startswith("config/")
                for c in changes if c["action"] in ("add", "modify")
            ),
            "config_files": [
                c["path"] for c in changes
                if c["action"] in ("add", "modify") and c["path"].startswith("config/")
            ],
            "current_version": current_ver,
        }
        self._current_patch = result
        self._show_found_dialog(result)

    # ── 弹窗回调 ────────────────────────────────────────────────────

    def _show_found_dialog(self, patch_info: dict) -> None:
        dlg = UpdateFoundDialog(self._main_window, patch_info=patch_info)
        dlg.update_confirmed.connect(self._on_user_confirmed)
        dlg.exec_()

    def _show_recovery(self, state: dict) -> None:
        dlg = RecoveryDialog(self._main_window, state_info=state)
        dlg.retry_clicked.connect(lambda: self._on_retry_update())
        dlg.ignore_clicked.connect(lambda: self._on_ignore_recovery(state))
        dlg.exec_()

    def _show_success_notification(self, state: dict) -> None:
        new_version = state.get("target_version", "")
        has_backup = state.get("has_backup", False)
        backups = list_backups()
        latest_backup_name = backups[0]["name"] if backups else ""

        self.close_success_toast()
        toast = UpdateSuccessToast(
            parent=self._main_window,
            new_version=new_version,
            backup_name=latest_backup_name,
            has_backup=has_backup,
        )
        self._success_toast = toast
        toast.show_toast()
        toast.dismissed.connect(self._cleanup_completed_state)
        toast.destroyed.connect(
            lambda *_, t=toast: self._on_success_toast_destroyed(t))

    def _on_success_toast_destroyed(self, toast) -> None:
        if self._success_toast is toast:
            self._success_toast = None

    def close_success_toast(self) -> None:
        """关闭更新成功通知浮层（主窗口退出清理用）。"""
        toast = self._success_toast
        self._success_toast = None
        if toast is None:
            return
        try:
            from PyQt5 import sip
            if not sip.isdeleted(toast):
                toast.close()
        except Exception:
            pass

    # ── 用户操作回调 ────────────────────────────────────────────────

    def _on_user_confirmed(self, info: dict) -> None:
        if self._updating:
            return
        self._updating = True
        self.update_started.emit()

        self._progress_panel = UpdateProgressDialog(self._main_window)
        self._progress_panel.cancelled.connect(self._on_cancelled)
        self._progress_panel.show()

        self._monitor("confirmed", f"用户确认更新: v{info.get('current_version','')} → v{info['to_version']}")
        self._execute_update_steps(info)

    def _on_retry_update(self) -> None:
        state = read_update_state()
        if not state:
            return
        patch_path = state.get("patch_path", "")
        if not patch_path or not os.path.exists(patch_path):
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.error(self._main_window, "补丁不存在",
                               f"原始补丁文件不存在或已被移动:\n{patch_path}")
            return

        manifest = read_manifest(patch_path)
        if not manifest:
            return
        changes = manifest.get("changes", [])
        info = {
            "patch_filename": os.path.basename(patch_path),
            "patch_path": patch_path,
            "manifest": manifest,
            "to_version": manifest.get("to_version", ""),
            "release_notes": manifest.get("release_notes", ""),
            "file_stats": {
                "add": sum(1 for c in changes if c["action"] == "add"),
                "modify": sum(1 for c in changes if c["action"] == "modify"),
                "delete": sum(1 for c in changes if c["action"] == "delete"),
            },
            "config_affected": any(
                c["path"].startswith("config/")
                for c in changes if c["action"] in ("add", "modify")
            ),
            "keep_backup": True,
            "current_version": get_config_version(),
        }

        if self._updating:
            return
        self._updating = True
        self._progress_panel = UpdateProgressDialog(self._main_window)
        self._progress_panel.cancelled.connect(self._on_cancelled)
        self._progress_panel.show()

        self._monitor("confirmed", "重新执行更新")
        self._execute_update_steps(info)

    def _on_ignore_recovery(self, state: dict) -> None:
        clear_restart_flag()
        self._monitor("ignore", "用户忽略并清理了残留更新")

    def _on_cancelled(self) -> None:
        self._updating = False
        self.update_cancelled.emit()
        self._monitor("cancelled", "用户取消更新")
        if self._progress_panel:
            self._progress_panel.close()
            self._progress_panel = None

    # ═══════════════════════════════════════════════════════════════════
    #  核心更新执行流程（同进程直接覆盖版）
    # ═══════════════════════════════════════════════════════════════════

    def _execute_chain_update_steps(self, chain_infos: list[dict]) -> None:
        """链式更新执行：验证所有补丁 → 备份 → 逐个解压（后覆盖前）→ 统一覆盖 → 删除 → 清理 → 重启。"""
        step_order = [
            "验证补丁完整性",
            "备份配置文件",
            "解压补丁文件",
            "覆盖文件",
            "删除旧文件",
            "清理缓存",
            "准备重启",
        ]
        total_steps = len(step_order)

        def step_0():
            """SHA256 校验所有补丁"""
            if self._progress_panel:
                self._progress_panel.set_step(0)
            for i, info in enumerate(chain_infos):
                if not self._validate_sha256(info):
                    self._fail_update(f"第 {i+1} 个补丁 SHA256 校验失败")
                    self._monitor("chain.validate", f"FAILED at index {i}")
                    return
            self._monitor("chain.validate", f"全部 {len(chain_infos)} 个补丁校验通过")
            QTimer.singleShot(100, step_1)

        def step_1():
            """备份 config/（有任一补丁影响配置即备份）"""
            if self._progress_panel:
                self._progress_panel.set_step(1)
            need_backup = any(info.get("config_affected") for info in chain_infos)
            if need_backup:
                backup_path = backup_config_dir(get_config_version())
                if backup_path:
                    self._monitor("chain.backup", f"配置已备份至 {os.path.basename(backup_path)}")
                else:
                    self._monitor("chain.backup", "警告：备份失败")
            else:
                self._monitor("chain.backup", "跳过（无 config 变更）")
            QTimer.singleShot(100, step_2)

        def step_2():
            """逐个解压每个补丁到暂存区（后覆盖前）"""
            if self._progress_panel:
                self._progress_panel.set_step(2)
            for i, info in enumerate(chain_infos):
                pct = int((i / len(chain_infos)) * 100) if chain_infos else 0
                if self._progress_panel:
                    self._progress_panel.set_custom_status(
                        f"解压第 {i+1}/{len(chain_infos)} 个补丁...", pct
                    )
                if not self._extract_to_staging(info):
                    self._fail_update(f"解压第 {i+1} 个补丁失败")
                    self._monitor("chain.extract", f"FAILED at index {i}")
                    return
            self._monitor("chain.extract", f"全部 {len(chain_infos)} 个补丁解压完成")
            QTimer.singleShot(100, step_3)

        def step_3():
            """直接覆盖文件（同进程，合并所有补丁的变更）"""
            if self._progress_panel:
                self._progress_panel.set_step(3)
            self._progress_panel.set_custom_status("正在覆盖文件...", 65)

            from workers.platform.updater import update_utils as _uu_mod
            _uu_mod._MERGE_JSON_PATHS.discard("config/config.json")

            staging = get_staging_dir()
            new_files_dir = os.path.join(staging, _NEW_FILES_DIR)

            copied, skipped, applied = apply_new_files(new_files_dir, self._project_root)
            self._monitor("chain.files", f"覆盖 {copied} 个文件，跳过 {skipped} 个")
            for p in applied[:10]:
                self._monitor("chain.file_op", f"覆盖: {p}")
            if len(applied) > 10:
                self._monitor("chain.file_op", f"... 及另 {len(applied)-10} 个文件")

            # 积累所有补丁的删除路径
            all_deletes: list[str] = []
            for info in chain_infos:
                changes = info["manifest"].get("changes", [])
                all_deletes.extend(
                    c["path"] for c in changes if c["action"] == "delete"
                    and not is_excluded_path(c["path"])
                )
            # 去重
            all_deletes = list(dict.fromkeys(all_deletes))
            if all_deletes:
                deleted, failed = execute_deletes(all_deletes, self._project_root)
                self._monitor("chain.delete", f"删除 {deleted} 个文件，{failed} 个失败")
            else:
                self._monitor("chain.delete", "无删除操作")

            QTimer.singleShot(100, step_4)

        def step_4():
            """清理 __pycache__"""
            if self._progress_panel:
                self._progress_panel.set_step(4)
            cleaned = clean_pycache()
            self._monitor("chain.pycache", f"清理 {cleaned} 个 __pycache__ 目录")
            QTimer.singleShot(100, step_5)

        def step_5():
            """写入完成状态 + 触发软重启"""
            if self._progress_panel:
                self._progress_panel.complete()

            target_version = chain_infos[-1]["to_version"]
            set_config_version(target_version)
            state = {
                "status": "files_replaced",
                "target_version": target_version,
                "patch_filename": f"chain_{len(chain_infos)}patches",
                "patch_path": "",
                "has_backup": any(info.get("config_affected") for info in chain_infos),
                "has_config_changes": any(info.get("config_affected") for info in chain_infos),
                "started_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            write_update_state(state)
            self._monitor("chain.restart",
                          f"链式更新完成，准备软重启至 v{target_version}")

            QTimer.singleShot(800, self._trigger_restart)

        step_0()

    def _execute_update_steps(self, info: dict) -> None:
        """异步逐步执行更新：校验 → 备份 → 解压 → 覆盖 → 删除 → 清理 → 重启。"""

        def step_0():
            if self._progress_panel:
                self._progress_panel.set_step(0)
            QTimer.singleShot(200, step_1)

        def step_1():
            """校验 SHA256"""
            if not self._validate_sha256(info):
                self._fail_update("SHA256 校验失败，请检查补丁完整性")
                self._monitor("validate", "FAILED - SHA256 不匹配")
                return
            self._monitor("validate", f"通过，{len(info['manifest'].get('changes',[]))} 个文件")
            QTimer.singleShot(100, step_2)

        def step_2():
            """备份 config/"""
            if self._progress_panel:
                self._progress_panel.set_step(1)
            if info.get("config_affected"):
                backup_path = backup_config_dir(get_config_version())
                if backup_path:
                    self._monitor("backup", f"配置已备份至 {os.path.basename(backup_path)}")
                else:
                    self._monitor("backup", "警告：备份失败")
            else:
                self._monitor("backup", "跳过（无 config 变更）")
            QTimer.singleShot(100, step_3)

        def step_3():
            """解压变更文件到暂存区"""
            if self._progress_panel:
                self._progress_panel.set_step(2)
            if not self._extract_to_staging(info):
                self._fail_update("解压更新文件失败")
                self._monitor("extract", "FAILED")
                return
            self._monitor("extract", "解压完成")
            QTimer.singleShot(100, step_4)

        def step_4():
            """直接覆盖文件（同进程）"""
            if self._progress_panel:
                self._progress_panel.set_step(3)
            self._progress_panel.set_custom_status("正在覆盖文件...", 65)

            # ★ 临时移除 config.json 的字段级合并路径，
            #   确保本次更新可以直接覆盖版本号字段。
            #   后续版本将由重启后加载的新版 _merge_json_file
            #   （含 _FORCE_UPDATE_KEYS 白名单）处理合并。
            from workers.platform.updater import update_utils as _uu_mod
            _uu_mod._MERGE_JSON_PATHS.discard("config/config.json")

            staging = get_staging_dir()
            new_files_dir = os.path.join(staging, _NEW_FILES_DIR)

            copied, skipped, applied = apply_new_files(new_files_dir, self._project_root)
            self._monitor("file", f"覆盖 {copied} 个文件，跳过 {skipped} 个")

            # 每文件单独钩子（只记录前 10 个）
            for p in applied[:10]:
                self._monitor("file.op", f"覆盖: {p}")
            if len(applied) > 10:
                self._monitor("file.op", f"... 及另 {len(applied)-10} 个文件")

            # 执行删除
            changes = info["manifest"].get("changes", [])
            delete_paths = [
                c["path"] for c in changes if c["action"] == "delete"
                and not is_excluded_path(c["path"])
            ]
            if delete_paths:
                deleted, failed = execute_deletes(delete_paths, self._project_root)
                self._monitor("delete", f"删除 {deleted} 个文件，{failed} 个失败")
            else:
                self._monitor("delete", "无删除操作")

            QTimer.singleShot(100, step_5)

        def step_5():
            """清理 __pycache__"""
            if self._progress_panel:
                self._progress_panel.set_step(4)
            cleaned = clean_pycache()
            self._monitor("pycache", f"清理 {cleaned} 个 __pycache__ 目录")
            QTimer.singleShot(100, step_6)

        def step_6():
            """写入完成状态 + 触发软重启"""
            if self._progress_panel:
                self._progress_panel.complete()

            set_config_version(info["to_version"])
            state = {
                "status": "files_replaced",   # 标记文件已替换，等待 main_loop 检测
                "target_version": info["to_version"],
                "patch_filename": info.get("patch_filename", ""),
                "patch_path": info.get("patch_path", ""),
                "has_backup": info.get("config_affected", False),
                "has_config_changes": info.get("config_affected", False),
                "started_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            write_update_state(state)
            self._monitor("restart", f"文件替换完成，准备软重启至 v{info['to_version']}")

            QTimer.singleShot(800, self._trigger_restart)

        step_0()

    # ── 工具方法 ────────────────────────────────────────────────────

    def _validate_sha256(self, info: dict) -> bool:
        """校验补丁 ZIP 内文件的 SHA256。"""
        zip_path = info["patch_path"]
        changes = info["manifest"].get("changes", [])

        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()

                for item in changes:
                    action = item["action"]
                    path = item["path"]
                    expected_sha = item.get("sha256", "")

                    if action in ("add", "modify"):
                        zip_entry = f"{_NEW_FILES_DIR}/{path}"
                        if zip_entry not in names:
                            logger.error(f"补丁缺少文件: {zip_entry}")
                            continue

                        tmp_dir = os.path.join(get_staging_dir(), "_tmp_verify")
                        os.makedirs(tmp_dir, exist_ok=True)
                        tmp_file = os.path.join(tmp_dir, os.path.basename(path))

                        try:
                            with zf.open(zip_entry) as src, open(tmp_file, "wb") as dst:
                                dst.write(src.read())

                            from .update_utils import verify_file_hash
                            if not verify_file_hash(tmp_file, expected_sha):
                                return False
                        finally:
                            if os.path.exists(tmp_file):
                                os.remove(tmp_file)

            tmp_dir = os.path.join(get_staging_dir(), "_tmp_verify")
            if os.path.exists(tmp_dir):
                shutil.rmtree(tmp_dir)
            return True

        except Exception as e:
            logger.error(f"SHA256 校验过程出错: {e}")
            return False

    def _extract_to_staging(self, info: dict) -> bool:
        """解压变更文件到暂存目录。"""
        zip_path = info["patch_path"]
        staging = get_staging_dir()

        try:
            os.makedirs(staging, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                members = [m for m in zf.namelist()
                           if m.startswith(f"{_NEW_FILES_DIR}/")]
                if not members:
                    logger.warning("补丁中没有 new_files/ 内容")
                    return False
                zf.extractall(staging, members=members)
            logger.info(f"已解压到暂存区: {staging}")
            return True
        except Exception as e:
            logger.error(f"解压失败: {e}")
            return False

    def _trigger_restart(self) -> None:
        """标记更新完成、弹出提示并自动关闭应用。

        更新完成后弹出完成对话框，用户点击确定后自动关闭主窗口，
        用户需自行重新打开 StarDebate 以使用新版本。
        """
        from components.dialogs.popup_dialog import CustomDialog
        logger.info("更新完成 → 弹窗提示 + 自动关闭")

        self._updating = False

        # 关闭进度面板
        if self._progress_panel:
            self._progress_panel.close()
            self._progress_panel = None

        # 在清理前保存目标版本号（清理后会清除状态文件）
        state_before = read_update_state()
        target_version = state_before.get("target_version", "")

        # 清理已完成的状态文件和暂存目录
        self._cleanup_completed_state()

        # ★ 弹出完成对话框，点击确定后自动关闭主窗口
        msg = (
            f"StarDebate 已成功更新至 v{target_version}！\n\n"
            "点击「确定」后将自动关闭软件。\n\n"
            "请重新启动 StarDebate 以使用新版本。"
        )
        CustomDialog.information(
            self._main_window,
            "✨ 更新完成",
            msg,
        )

        # 发出更新完成信号（UI 可据此刷新状态显示）
        self.update_completed.emit()

        # ★ 自动关闭主窗口
        logger.info("自动关闭主窗口")
        if self._main_window:
            self._main_window.close()

    def _fail_update(self, reason: str) -> None:
        """标记更新失败。"""
        self._updating = False
        self._monitor("error", reason)
        if self._progress_panel:
            self._progress_panel.close()
            self._progress_panel = None

        from components.dialogs.popup_dialog import CustomDialog
        CustomDialog.error(self._main_window, "更新失败", reason)

        clear_restart_flag()
        self.update_cancelled.emit()

    def _cleanup_completed_state(self) -> None:
        """清理已完成的状态文件和暂存目录。"""
        clear_restart_flag()
        self._monitor("done", "更新完成，已清理临时文件")

    # ── 公共接口 ────────────────────────────────────────────────────

    def get_ignored_patches_list(self) -> list[dict]:
        return get_ignored_patches()

    def reenable_patch(self, filename: str) -> bool:
        remove_ignored_patch(filename)
        return True

    def show_ignored_in_settings(self, parent_widget) -> QWidget | None:
        ignored = get_ignored_patches()
        if not ignored:
            return None

        from PyQt5.QtWidgets import QFrame, QVBoxLayout, QLabel, QHBoxLayout
        from PyQt5.QtGui import QFont
        from components.widgets.star_button import StarButton

        container = QFrame()
        container.setObjectName("settingsCard")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title_lbl = QLabel("已忽略的更新")
        title_lbl.setObjectName("settingsLabel")
        title_lbl.setFont(QFont("Microsoft YaHei", 11))
        layout.addWidget(title_lbl)

        for entry in ignored:
            row = QHBoxLayout()
            row.setSpacing(8)

            name_lbl = QLabel(entry.get("filename", ""))
            name_lbl.setObjectName("settingsValueLabel")
            name_lbl.setMinimumHeight(30)
            row.addWidget(name_lbl, 1)

            btn_reenable = StarButton(
                "重新启用", layout_mode="text_only",
                ratio_h=0.65, auto_size=False,
            )
            btn_reenable.setFixedHeight(28)
            btn_reenable.setFixedWidth(80)
            btn_reenable.setObjectName("settingsSmallBtn")
            fname = entry.get("filename", "")

            def _reenable(f=fname):
                self.reenable_patch(f)
                if hasattr(parent_widget, '_refresh_ignored_list'):
                    parent_widget._refresh_ignored_list()

            btn_reenable.clicked.connect(_reenable)
            row.addWidget(btn_reenable)
            layout.addLayout(row)

        return container
