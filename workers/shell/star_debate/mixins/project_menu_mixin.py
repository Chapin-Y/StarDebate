# -*- coding: utf-8 -*-
"""项目/设置菜单 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

from PyQt5.QtWidgets import QDialog
from PyQt5.QtCore import Qt


class ProjectMenuMixin:
    """项目、设置、帮助菜单的动作入口。"""

    def _on_create_project(self):
        """创建项目 → 委托至 ProjectExplorerManager"""
        self._project_explorer.create_project()

    def _on_open_project(self):
        """打开项目 → 委托至 ProjectExplorerManager"""
        self._project_explorer.open_project_dialog()

    def _populate_recent_projects(self, menu):
        """「文件 ▸ 打开最近项目」二级菜单动态填充（TopNav aboutToPopup 回调）。"""
        self._project_explorer.populate_recent_menu(menu)

    def _on_exit_app(self):
        """退出应用 → 触发关闭流程（closeEvent → cleanup → GlueCodeMixin）"""
        self.close()

    def _on_view_menu_clicked(self):
        """视图菜单 → 弹出 SiUI 右侧侧边栏提示正在开发中"""
        from PyQt5.QtGui import QColor
        from PyQt5.QtWidgets import QGraphicsColorizeEffect
        self._ensure_right_message_sidebar()
        sidebar = self._layer_right_message_sidebar
        sidebar.show()
        sidebar.raise_()
        sidebar.send(
            "视图切换功能正在开发中，敬请期待 🚀",
            title="视图功能",
            msg_type=2,
            fold_after=4000,
        )
        # 修复消息卡片图标：透明背景 + 统一白色
        for w in sidebar.widgets():
            try:
                icon = w.content().themeIcon()
                icon.setStyleSheet("background: transparent;")
                effect = QGraphicsColorizeEffect(icon)
                effect.setColor(QColor(Qt.white))
                icon.setGraphicsEffect(effect)
            except Exception:
                pass

    def _on_open_settings(self):
        """打开设置对话框"""
        self._on_open_settings_at("")

    def _on_open_settings_at(self, page_id: str = ""):
        """打开设置对话框，并可直接定位到指定内置页（如 remote_repo_page）。"""
        try:
            current_version = self._app_cfg.load_full_config().get("version", "1.2.0")
            from workers.shell.settings import SettingsDialog
            dialog = SettingsDialog(
                self, current_version,
                theme_change_callback=lambda t, h=self: self._app_cfg.switch_theme(t, host=h),
                initial_page_id=page_id or "",
            )
            dialog.saved.connect(self._app_cfg.refresh_version_display)
            # 保存后同步标题栏「登录网页 DeepSeek」按钮（其显隐读磁盘 provider_type）
            if hasattr(self, "_refresh_web_login_btn"):
                dialog.saved.connect(self._refresh_web_login_btn)
            if dialog.exec_() == QDialog.Accepted:
                new_version = dialog.get_version_from_about()
                if new_version and new_version != current_version:
                    self._app_cfg.save_config(version=new_version)
                    self._app_cfg.refresh_version_display()
                self._update_status("设置已保存")
        except Exception:
            import traceback
            detail = traceback.format_exc()
            log = getattr(self, "_log_client", None)
            if log:
                log.error("[SETTINGS] 打开设置窗口失败:\n" + detail)
            traceback.print_exc()

    def _on_open_version_control(self):
        """打开版本管理窗口（标题栏「版本」按钮回调）。"""
        log = getattr(self, "_log_client", None)
        mgr = getattr(self, "_vcs_mgr", None)
        if log:
            log.info(f"[VCS] 菜单打开版本管理：mgr={'ok' if mgr else 'None'}")
        if mgr is None:
            self._update_status("版本管理未初始化")
            return
        try:
            mgr.open_window()
            self._update_status("已打开版本管理")
        except Exception as e:
            if log:
                log.error(f"[VCS] 打开版本管理窗口失败: {e}")
            self._update_status("打开版本管理失败")

    def _on_open_welcome_guide(self):
        """打开介绍与引导页（帮助菜单「快速上手」入口）。

        监视钩子：功能与插件加载与卸载（welcome_guide_mgr 存在性检测）。
        """
        try:
            mgr = getattr(self, '_welcome_guide_mgr', None)
            if mgr is None:
                log = getattr(self, '_log_client', None)
                if log:
                    log.warn("[WELCOME] _welcome_guide_mgr 为 None，无法打开引导页")
                self._update_status("引导页未初始化")
                return
            # 面板为惰性构建（首次显示时才创建），不可在此预检 mgr._panel
            if mgr.show_manual():
                self._update_status("已打开快速上手引导")
            else:
                self._update_status("引导页暂不可用（界面未就绪）")
        except Exception as e:
            log = getattr(self, '_log_client', None)
            if log:
                log.error(f"[WELCOME] 打开引导页异常: {e}")
            import traceback
            traceback.print_exc()

    def _on_open_changelog(self):
        """打开更新日志（帮助菜单「更新日志」入口，纯日志模式，不保存版本号）。

        监视钩子：功能与插件加载与卸载（welcome_guide_mgr 存在性检测）。
        """
        try:
            mgr = getattr(self, '_welcome_guide_mgr', None)
            if mgr is None:
                log = getattr(self, '_log_client', None)
                if log:
                    log.warn("[WELCOME] _welcome_guide_mgr 为 None，无法打开更新日志")
                self._update_status("引导页未初始化")
                return
            # 面板为惰性构建（首次显示时才创建），不可在此预检 mgr._panel
            if mgr.show_changelog():
                self._update_status("已打开更新日志")
            else:
                self._update_status("更新日志暂不可用（界面未就绪）")
        except Exception as e:
            log = getattr(self, '_log_client', None)
            if log:
                log.error(f"[WELCOME] 打开更新日志异常: {e}")
            import traceback
            traceback.print_exc()

    def _on_open_debug_console(self):
        """打开调试台窗口（含开发者模式防御检查）。

        单例：已打开时前置激活（最小化则先恢复），关闭后销毁下次重建。
        """
        disabled = getattr(self, "_disabled_features", [])
        if "debug_console" in disabled:
            return
        from workers.diagnostics.debug_console import DebugConsoleWindow
        win = getattr(self, "_debug_console_win", None)
        if win is not None:
            try:
                from PyQt5 import sip
                alive = not sip.isdeleted(win)
            except Exception:
                alive = True
            if alive and (win.isVisible() or win.isMinimized()):
                if win.isMinimized():
                    win.showNormal()
                win.show()
                win.raise_()
                win.activateWindow()
                self._update_status("调试台已前置")
                return
        win = DebugConsoleWindow(self)
        self._debug_console_win = win
        win.closed.connect(lambda w=win: self._on_debug_console_closed(w))
        win.show()
        self._update_status("调试台已打开")

    def _on_debug_console_closed(self, win):
        """调试台窗口关闭回调：清除引用，下次从菜单打开时重建。"""
        if getattr(self, "_debug_console_win", None) is win:
            self._debug_console_win = None
