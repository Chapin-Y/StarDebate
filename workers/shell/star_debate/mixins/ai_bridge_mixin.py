# -*- coding: utf-8 -*-
"""AI 状态桥 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

import logging


_logger = logging.getLogger("StarDebate.glue")


class AIBridgeMixin:
    """AI 全局状态的桥接：暂停/恢复、状态视觉、监视钩子。"""

    def _hook_ai_func(self, func: str, success: bool = True, result=None):
        """监视钩子：AI 状态相关函数执行（命中「每一 def 函数执行」规则）。"""
        try:
            from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
            mgr = DebugMonitorManager.instance()
            if mgr is not None:
                mgr.log_function_call("star_debate.glue", func, success, result=result)
        except Exception:
            _logger.debug("AI 函数监视钩子失败", exc_info=True)

    def _init_ai_status(self):
        """初始化 AI 暂停状态：连接信号、应用初始视觉与按钮显隐。"""
        from workers.ai.control.ai_state import get_ai_state

        self._ai_state = get_ai_state()
        self._ai_state.state_changed.connect(self._on_ai_state_changed)
        self._ai_state.call_blocked.connect(self._on_ai_call_blocked)

        visible = False
        try:
            visible = bool(
                self._app_cfg.load_full_config().get("show_ai_status_button", False)
            )
        except Exception:
            _logger.debug("读取 show_ai_status_button 失败", exc_info=True)

        self.set_ai_status_button_visible(visible)
        self._apply_ai_status_ui(self._ai_state.is_paused())
        self._hook_ai_func("_init_ai_status", True, result=f"visible={visible}")

    def _on_toggle_ai_paused(self, _checked: bool = False):
        """导航栏 AI 状态按钮：暂停/恢复 AI。"""
        try:
            from workers.ai.control.ai_notify import show_ai_infobar

            paused = self._ai_state.toggle(source="nav_button")
            if not show_ai_infobar(self, paused):
                self._update_status("AI 已暂停" if paused else "AI 已恢复")
            self._hook_ai_func("_on_toggle_ai_paused", True, result=f"paused={paused}")
        except Exception:
            _logger.exception("切换 AI 状态失败")
            self._hook_ai_func("_on_toggle_ai_paused", False)
            self._update_status("切换 AI 状态失败")

    def _on_ai_state_changed(self, paused: bool):
        """状态变化时同步导航栏视觉（提示由操作方负责）。"""
        self._apply_ai_status_ui(bool(paused))

    def _on_ai_call_blocked(self, feature_name: str):
        """暂停期间有 AI 调用被拦截：显示一次提示（已由状态模块节流）。"""
        try:
            from workers.ai.control.ai_notify import show_ai_infobar

            show_ai_infobar(self, True, feature_name=feature_name)
            self._update_status(f"AI 已暂停，已拦截：{feature_name}")
            self._hook_ai_func("_on_ai_call_blocked", True, result=feature_name)
        except Exception:
            _logger.debug("显示 AI 拦截提示失败", exc_info=True)
            self._hook_ai_func("_on_ai_call_blocked", False)

    def _apply_ai_status_ui(self, paused: bool):
        """更新导航栏 AI 按钮的图标颜色、标签文字与 tooltip。"""
        btn = getattr(self, "btn_ai_status", None)
        label = getattr(self, "_ai_status_label", None)
        try:
            if btn is not None:
                btn.setToolTip(
                    "AI 已暂停，点击恢复 AI" if paused
                    else "AI 运行中，点击暂停 AI"
                )
            nav_mgr = getattr(self, "_nav_mgr", None)
            if nav_mgr is not None:
                nav_mgr.set_icon_color_key(
                    "ai_status", "accent_red" if paused else None
                )
            if label is not None:
                label.setText("AI 已暂停" if paused else "AI 运行中")
        except Exception:
            _logger.debug("更新 AI 状态按钮视觉失败", exc_info=True)

    def set_ai_status_button_visible(self, visible: bool):
        """显示/隐藏左侧导航栏 AI 状态按钮（供设置页调用）。"""
        visible = bool(visible)
        self._ai_status_button_visible = visible
        try:
            nav_mgr = getattr(self, "_nav_mgr", None)
            if nav_mgr is not None:
                nav_mgr.set_item_visible("ai_status", visible)
            self._hook_ai_func(
                "set_ai_status_button_visible", True, result=f"visible={visible}"
            )
        except Exception:
            _logger.debug("设置 AI 状态按钮显隐失败", exc_info=True)
            self._hook_ai_func("set_ai_status_button_visible", False)
