"""版本管理管理器 — 功能主体

职责：
  - 绑定当前激活项目（ProjectExplorerManager.get_current_project_path）
  - 监听 .stardebate 保存事件 → 节流自动存档（checkpoint）
  - 打开/持有版本管理窗口
  - 手动提交 / 软恢复 / 永久丢弃（二次确认）
  - 推送 / 拉取（后台线程），分叉冲突时弹「以远程为准 / 以本地为准 / 取消」
  - 自动推送（设置开关，默认关；失败静默 + 下次提交后重试）

监视钩子：所有公开方法入口写日志（[VCS] 前缀）。
"""
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402
import os
import time

from PyQt5.QtCore import QObject, QTimer

from components.dialogs.popup_dialog import CustomDialog
from . import vcs_engine
from .vcs_worker import VCSSyncWorker


class VersionControlManager(QObject):
    """版本管理管理器（挂到主窗口 self._vcs_mgr）。"""

    def __init__(self, mw):
        super().__init__()
        self._mw = mw
        self._log = getattr(mw, "_log_client", None)
        self._window = None          # 版本管理窗口（惰性创建）
        self._worker = None          # 当前同步线程（防重入）
        self._last_commit_time: dict[str, float] = {}   # project_dir → 上次存档时间
        self._commit_pending: dict[str, QTimer] = {}    # project_dir → 延迟存档定时器

        # ── 监视钩子：.stardebate 保存 → 自动存档 ──────────────
        editor_mgr = getattr(mw, "_stdb_editor_mgr", None)
        if editor_mgr is not None and hasattr(editor_mgr, "add_save_listener"):
            editor_mgr.add_save_listener(self.on_document_saved)

        # ── 监视钩子：项目 JSON 写入 → 自动存档（真实项目文件变更源）──
        try:
            from workers.platform.common.project_files import (
                add_project_save_listener,
            )
            add_project_save_listener(self.on_project_file_saved)
        except Exception:
            self._log_error("注册项目文件保存监听失败")

        self._log_info("版本管理初始化完成")

    # ── 日志 ─────────────────────────────────────────────────────
    def _log_info(self, msg: str):
        if self._log:
            self._log.info(f"[VCS] {msg}")

    def _log_error(self, msg: str):
        if self._log:
            self._log.error(f"[VCS] {msg}")

    def _watch(self, category: str, target: str, value: str = "",
               success: bool = True):
        """结构化监视事件（调试台三栏可见）；任何异常都不影响主流程。"""
        try:
            from workers.diagnostics.debug_console.watch_event_bus import (
                WatchEventBus,
            )
            WatchEventBus.instance().emit_event(
                category, target, value, success=success)
        except Exception:
            pass

    # ── 配置 ─────────────────────────────────────────────────────
    def _load_full_config(self) -> dict:
        try:
            return self._mw._app_cfg.load_full_config()
        except Exception:
            return {}

    def is_auto_commit_enabled(self) -> bool:
        return bool(self._load_full_config().get("vcs_auto_commit", True))

    def is_auto_push_enabled(self) -> bool:
        return bool(self._load_full_config().get("vcs_auto_push", False))

    def get_remote_credentials(self) -> dict:
        """读取远程仓库配置（令牌 DPAPI 解密）。"""
        cfg = self._load_full_config()
        url = cfg.get("vcs_remote_url", "") or ""
        user = cfg.get("vcs_remote_user", "") or ""
        token = ""
        enc = cfg.get("vcs_remote_token_enc", "") or ""
        if enc:
            try:
                from workers.platform.secure_store.dpapi import decrypt_secret
                token = decrypt_secret(enc) or ""
            except Exception as e:
                self._log_error(f"令牌解密失败: {e}")
        return {"url": url, "user": user, "token": token, "bound": bool(url)}

    def refresh_after_settings(self):
        """设置页保存后刷新（自动推送配置可能变化）。"""
        self._log_info("远程仓库配置已更新")
        self._watch("variable", "vcs.remote_config", "updated")
        if self._window is not None and self._window.isVisible():
            self._window._update_remote_bar()

    def refresh_theme(self):
        """主题切换后刷新版本管理窗口（窗口可能正开着）。"""
        self._log_info("主题切换，刷新版本管理窗口")
        if self._window is not None:
            try:
                self._window.refresh_theme()
            except Exception as e:
                self._log_error(f"刷新版本管理窗口主题失败: {e}")

    def open_settings(self) -> dict:
        """打开设置对话框并定位到「远程仓库」页（窗口按钮调用）。"""
        self._log_info("打开设置 → 远程仓库")
        try:
            mw = self._mw
            if hasattr(mw, "_on_open_settings_at"):
                mw._on_open_settings_at("remote_repo_page")
            elif hasattr(mw, "_on_open_settings"):
                mw._on_open_settings()
            else:
                return {"success": False, "error": "主窗口未提供设置入口"}
            self.refresh_after_settings()
            return {"success": True}
        except Exception as e:
            self._log_error(f"打开设置失败: {e}")
            return {"success": False, "error": str(e)}

    # ── 项目作用域 ───────────────────────────────────────────────
    def get_current_project(self) -> str | None:
        try:
            return self._mw._project_explorer.get_current_project_path()
        except Exception:
            return None

    # ── 监视钩子：保存事件 → 节流自动存档 ────────────────────────
    def on_document_saved(self, file_path: str):
        """编辑器保存回调：仅当前项目文件夹内的保存触发自动存档。"""
        try:
            if not self.is_auto_commit_enabled():
                return
            # 不能使用 dirname(file_path)：.stardebate 可能被导出到桌面等任意目录，
            # 在那里会误建 .git。
            project_dir = self.get_current_project()
            if not project_dir or not os.path.isdir(project_dir):
                return
            project_dir = os.path.abspath(project_dir)
            try:
                inside = os.path.commonpath(
                    [os.path.abspath(file_path), project_dir]) == project_dir
            except ValueError:
                inside = False
            if inside:
                self._queue_auto_checkpoint(project_dir)
        except Exception as e:
            self._log_error(f"自动存档调度失败: {e}")

    def on_project_file_saved(self, file_path: str):
        """项目 JSON 写入回调：节流生成自动存档。"""
        try:
            if not self.is_auto_commit_enabled():
                return
            project_dir = os.path.abspath(os.path.dirname(file_path))
            if not os.path.isdir(project_dir):
                return
            current = self.get_current_project()
            current = os.path.abspath(current) if current else ""
            has_manifest = os.path.isfile(
                os.path.join(project_dir, "project.manifest.json"))
            if not has_manifest and project_dir != current:
                return
            self._queue_auto_checkpoint(project_dir)
        except Exception as e:
            self._log_error(f"项目文件自动存档调度失败: {e}")

    def _queue_auto_checkpoint(self, project_dir: str):
        """节流：距上次存档 ≥ AUTO_COMMIT_INTERVAL 才存，否则延迟补存。"""
        last = self._last_commit_time.get(project_dir, 0.0)
        elapsed = time.time() - last
        if elapsed >= vcs_engine.AUTO_COMMIT_INTERVAL:
            self._auto_checkpoint(project_dir)
        else:
            self._schedule_checkpoint(
                project_dir, vcs_engine.AUTO_COMMIT_INTERVAL - elapsed)

    def _schedule_checkpoint(self, project_dir: str, delay_sec: float):
        """安排延迟自动存档（重复保存会重置定时器）。"""
        old = self._commit_pending.get(project_dir)
        if old is not None:
            old.stop()
            old.deleteLater()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._auto_checkpoint(project_dir))
        timer.start(int(max(1.0, delay_sec) * 1000))
        self._commit_pending[project_dir] = timer

    def _auto_checkpoint(self, project_dir: str):
        """执行自动存档（checkpoint 快照，不进 git 历史）。"""
        self._last_commit_time[project_dir] = time.time()
        result = vcs_engine.create_checkpoint(project_dir)
        if result.get("success"):
            self._log_info(
                f"自动存档: {os.path.basename(project_dir)} "
                f"→ {result.get('checkpoint_id')}")
            self._watch("function", "vcs.checkpoint", "created")
            self._notify_window(project_dir)
        else:
            self._log_error(f"自动存档失败: {result.get('error')}")
            self._watch("function", "vcs.checkpoint", "failed", success=False)

    # ── 窗口 ─────────────────────────────────────────────────────
    def open_window(self):
        """打开（或聚焦）版本管理窗口。"""
        self._log_info("打开版本管理窗口")
        if self._window is not None:
            try:
                from PyQt5 import sip
                if sip.isdeleted(self._window):
                    self._window = None
            except Exception:
                pass
        if self._window is None:
            from PyQt5.QtWidgets import QWidget
            from .version_control_window import VersionControlWindow
            parent = self._mw if isinstance(self._mw, QWidget) else None
            self._window = VersionControlWindow(parent, self)
            self._window.closed.connect(self._on_window_closed)
        if self._window.isMinimized():
            self._window.showNormal()
        self._window.refresh_all()
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def _on_window_closed(self):
        """窗口关闭：清除引用（WA_DeleteOnClose 销毁后下次打开重建）。"""
        self._window = None

    def close_window(self):
        """关闭版本管理窗口（主窗口退出清理用）。"""
        win = self._window
        self._window = None
        if win is None:
            return
        try:
            from PyQt5 import sip
            if not sip.isdeleted(win):
                win.close()
        except Exception:
            pass

    def _notify_window(self, project_dir: str):
        """数据变化后刷新窗口（若可见且是当前项目）。"""
        if self._window is not None and self._window.isVisible():
            if self._window.get_project_dir() == project_dir:
                self._window.refresh_all()

    # ── 手动提交 ─────────────────────────────────────────────────
    @trace_feature("版本存档", slow_only=True)
    def manual_commit(self, project_dir: str, message: str) -> dict:
        """手动里程碑提交。"""
        self._log_info(f"手动提交: {os.path.basename(project_dir)} - {message[:30]}")
        result = vcs_engine.commit_all(project_dir, message)
        if result.get("success"):
            if result.get("changed"):
                self._log_info(f"提交成功: {result.get('commit_id')}")
                self._watch("function", "vcs.commit", "changed")
                self._maybe_auto_push(project_dir)
            self._notify_window(project_dir)
        else:
            self._log_error(f"提交失败: {result.get('error')}")
            self._watch("function", "vcs.commit", "failed", success=False)
        return result

    # ── 恢复 ─────────────────────────────────────────────────────
    def _save_project_editors(self, project_dir: str):
        """恢复/丢弃前静默保存该项目下打开的脏 .stardebate 编辑器。"""
        editor_mgr = getattr(self._mw, "_stdb_editor_mgr", None)
        if editor_mgr is None:
            return
        try:
            for fp in list(editor_mgr.open_files.keys()):
                if os.path.dirname(os.path.abspath(fp)) == project_dir:
                    editor_mgr.save_file(fp)
        except Exception as e:
            self._log_error(f"恢复前保存编辑器失败: {e}")

    @trace_feature("版本恢复", slow_only=True)
    def restore_commit(self, project_dir: str, sha: str) -> dict:
        """软恢复到指定提交。"""
        if not sha:
            return {"success": False, "error": "未指定恢复目标版本"}
        self._log_info(f"软恢复: {os.path.basename(project_dir)} → {sha[:8]}")
        self._save_project_editors(project_dir)
        result = vcs_engine.restore_commit(project_dir, sha)
        if result.get("success"):
            self._watch("function", "vcs.restore_commit", sha[:8])
            self._maybe_auto_push(project_dir)
            self._notify_window(project_dir)
        else:
            self._log_error(f"恢复失败: {result.get('error')}")
            self._watch("function", "vcs.restore_commit", sha[:8],
                        success=False)
        return result

    @trace_feature("存档恢复", slow_only=True)
    def restore_checkpoint(self, project_dir: str, checkpoint_id: str) -> dict:
        """恢复自动存档（解包 + 正式提交）。"""
        if not checkpoint_id:
            return {"success": False, "error": "未指定存档"}
        self._log_info(f"恢复存档: {os.path.basename(project_dir)} → {checkpoint_id}")
        self._save_project_editors(project_dir)
        result = vcs_engine.restore_checkpoint(project_dir, checkpoint_id)
        if result.get("success"):
            self._watch("function", "vcs.restore_checkpoint", checkpoint_id)
            self._maybe_auto_push(project_dir)
            self._notify_window(project_dir)
        else:
            self._log_error(f"恢复存档失败: {result.get('error')}")
            self._watch("function", "vcs.restore_checkpoint", checkpoint_id,
                        success=False)
        return result

    def discard_after(self, project_dir: str, sha: str) -> dict:
        """永久丢弃指定提交之后的历史（调用方必须已做二次确认）。"""
        if not sha:
            return {"success": False, "error": "未指定重置目标版本"}
        self._log_info(f"永久丢弃: {os.path.basename(project_dir)} → {sha[:8]}")
        self._save_project_editors(project_dir)
        result = vcs_engine.discard_after(project_dir, sha)
        if result.get("success"):
            self._watch("function", "vcs.discard_after", sha[:8])
            self._notify_window(project_dir)
        else:
            self._log_error(f"丢弃历史失败: {result.get('error')}")
            self._watch("function", "vcs.discard_after", sha[:8],
                        success=False)
        return result

    # ── 远程同步 ─────────────────────────────────────────────────
    @trace_feature("版本推送")
    def push(self, project_dir: str) -> dict:
        """推送（主线程入口：先本地预检 → 后台线程执行）。"""
        cred = self.get_remote_credentials()
        if not cred["bound"]:
            return {"success": False, "code": "not_bound",
                    "error": "尚未绑定远程仓库"}
        if self._worker is not None and self._worker.isRunning():
            return {"success": False, "code": "busy", "error": "同步正在进行中"}

        # 未提交变更 → 先自动提交再推送
        state = vcs_engine.get_state(project_dir)
        if state.get("success") and state.get("dirty"):
            r = vcs_engine.commit_all(project_dir, "推送前自动提交")
            if r.get("success") and r.get("changed"):
                self._notify_window(project_dir)

        return self._run_sync("push", project_dir, cred, force=False)

    def pull(self, project_dir: str) -> dict:
        """拉取（主线程入口）。分叉时弹决策对话框。"""
        cred = self.get_remote_credentials()
        if not cred["bound"]:
            return {"success": False, "code": "not_bound",
                    "error": "尚未绑定远程仓库"}
        if self._worker is not None and self._worker.isRunning():
            return {"success": False, "code": "busy", "error": "同步正在进行中"}

        # 未提交变更 → 先自动提交，避免拉取覆盖本地未保存内容
        state = vcs_engine.get_state(project_dir)
        if state.get("success") and state.get("dirty"):
            r = vcs_engine.commit_all(project_dir, "拉取前自动提交")
            if r.get("success") and r.get("changed"):
                self._watch("function", "vcs.commit", "pre_pull")
                self._notify_window(project_dir)

        return self._run_sync("pull", project_dir, cred, force=False)

    def _run_sync(self, task: str, project_dir: str, cred: dict,
                  force: bool) -> dict:
        """启动后台同步线程。"""
        self._worker = VCSSyncWorker(
            task=task, project_dir=project_dir,
            remote_url=cred["url"], username=cred["user"],
            password=cred["token"], force=force, parent=self)
        self._worker.done.connect(
            lambda result, t=task, pd=project_dir, c=cred:
            self._on_sync_done(t, pd, c, result))
        self._worker.start()
        self._log_info(f"同步任务已启动: {task} → {os.path.basename(project_dir)}")
        return {"success": True, "async": True}

    def _on_sync_done(self, task: str, project_dir: str, cred: dict,
                      result: dict):
        """同步线程回调：成功/失败/分叉决策。"""
        self._worker = None
        code = result.get("code", "")
        self._log_info(f"同步完成: {task} code={code} success={result.get('success')}")

        if task == "push":
            if result.get("success"):
                self._watch("function", "vcs.push", "ok")
                self._notify_window(project_dir)
                self._update_window_remote(project_dir, "已推送", ok=True)
            elif code == "rejected":
                self._watch("function", "vcs.push", "rejected", success=False)
                self._ask_diverge_resolution(project_dir, cred)
            elif code != "busy":
                self._watch("function", "vcs.push", "failed", success=False)
                self._update_window_remote(project_dir,
                                           f"推送失败: {result.get('error')}",
                                           ok=False)
            return

        if task == "pull":
            if result.get("success"):
                self._watch("function", "vcs.pull",
                            result.get("code") or "ok")
                self._notify_window(project_dir)
                c = result.get("code")
                if c == "up_to_date":
                    self._update_window_remote(project_dir, "已同步（远程无新内容）", ok=True)
                elif c == "local_ahead":
                    self._update_window_remote(project_dir, "本地领先，可直接推送", ok=True)
                elif c == "remote_empty":
                    self._update_window_remote(project_dir, "远程仓库为空，可直接推送", ok=True)
                else:
                    self._update_window_remote(project_dir, "已拉取远程内容", ok=True)
            elif code == "diverged":
                self._watch("function", "vcs.pull", "diverged", success=False)
                self._ask_diverge_resolution(project_dir, cred)
            else:
                self._watch("function", "vcs.pull", "failed", success=False)
                self._update_window_remote(project_dir,
                                           f"拉取失败: {result.get('error')}",
                                           ok=False)

    def _ask_diverge_resolution(self, project_dir: str, cred: dict):
        """分叉冲突：弹「以远程为准 / 以本地为准 / 取消」三选。"""
        self._log_info("检测到本地与远程分叉，等待用户决策")
        choice = CustomDialog.question(
            parent=self._window or self._mw,
            title="同步冲突",
            message=(
                "本地与远程仓库的历史分叉（例如在两台设备上都修改过）。\n\n"
                "「以远程为准」：本地未推送的内容将被远程覆盖（不可恢复）\n"
                "「以本地为准」：本地内容将强制覆盖远程仓库\n"
                "「取消」：暂不处理，可先在版本历史中恢复需要的版本"
            ),
            buttons=[
                ("取消", "cancel"),
                ("以本地为准（强制推送）", "local"),
                ("以远程为准（覆盖本地）", "remote"),
            ],
        )
        if choice == "remote":
            self._log_info("用户选择: 以远程为准")
            self._watch("variable", "vcs.diverge_choice", "remote")
            self._run_sync("pull", project_dir, cred, force=True)
        elif choice == "local":
            self._log_info("用户选择: 以本地为准")
            self._watch("variable", "vcs.diverge_choice", "local_force_push")
            self._run_sync("push", project_dir, cred, force=True)
        else:
            self._watch("variable", "vcs.diverge_choice", "cancel")
            self._update_window_remote(project_dir, "已取消（存在分叉，未处理）", ok=False)

    # ── 自动推送 ─────────────────────────────────────────────────
    def _maybe_auto_push(self, project_dir: str):
        """提交/恢复成功后按需自动推送（静默：失败只记日志和状态条）。"""
        if not self.is_auto_push_enabled():
            return
        cred = self.get_remote_credentials()
        if not cred["bound"]:
            return
        if self._worker is not None and self._worker.isRunning():
            self._log_info("自动推送跳过：同步正在进行")
            return
        self._log_info("自动推送（静默）")
        self._run_sync("push", project_dir, cred, force=False)

    def _update_window_remote(self, project_dir: str, text: str, ok: bool):
        """更新窗口底部远程状态条。"""
        if self._window is not None and self._window.isVisible() \
                and self._window.get_project_dir() == project_dir:
            self._window.set_remote_status(text, ok)
