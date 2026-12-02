"""AI 状态相关的 FluentUI 提示。

统一封装 InfoBar，供主窗口导航按钮与设置页共用：
  - 暂停 → warning
  - 恢复 → success
  - 状态按钮显隐 → success / 普通提示
"""

from __future__ import annotations

import logging

_logger = logging.getLogger("StarDebate.ai_control.notify")

_DURATION_MS = 4000


def _hook(func: str, success: bool, result=None):
    """监视钩子：函数执行结果。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        if mgr is not None:
            mgr.log_function_call("ai_control.notify", func, success, result=result)
    except Exception:
        _logger.debug("提示监视钩子失败", exc_info=True)


def show_ai_infobar(parent, paused: bool, feature_name: str = "",
                    duration: int = _DURATION_MS) -> bool:
    """显示 AI 暂停/恢复的 InfoBar。

    Args:
        parent: InfoBar 的父窗口（主窗口或设置对话框）。
        paused: True=已暂停，False=已恢复。
        feature_name: 被拦截的功能名；提供时附加到暂停提示中。
        duration: 自动关闭时间（毫秒）。

    Returns:
        是否成功显示（失败时调用方可退回状态栏提示）。
    """
    try:
        from PyQt5.QtCore import Qt
        from qfluentwidgets import InfoBar, InfoBarPosition

        if parent is None:
            return False

        if paused:
            content = (
                f"「{feature_name}」无法执行：AI 当前处于暂停状态。"
                if feature_name
                else "AI 功能已暂停，不会发起任何请求。"
            )
            InfoBar.warning(
                "AI 已暂停", content,
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=duration, parent=parent,
            )
        else:
            InfoBar.success(
                "AI 已恢复", "AI 功能已恢复，可以正常使用。",
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=duration, parent=parent,
            )
        _hook("show_ai_infobar", True, result=f"paused={paused}")
        return True
    except Exception:
        _logger.debug("AI InfoBar 提示失败", exc_info=True)
        _hook("show_ai_infobar", False)
        return False


def show_ai_button_infobar(parent, visible: bool,
                           duration: int = _DURATION_MS) -> bool:
    """提示「AI 状态按钮」显示/隐藏结果。"""
    try:
        from PyQt5.QtCore import Qt
        from qfluentwidgets import InfoBar, InfoBarPosition

        if parent is None:
            return False

        if visible:
            InfoBar.success(
                "AI 状态按钮已显示",
                "可在左侧导航栏「设置」上方一键暂停/恢复 AI。",
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=duration, parent=parent,
            )
        else:
            InfoBar.info(
                "AI 状态按钮已隐藏",
                "仍可在「设置 → API 配置 → AI 总开关」中暂停/恢复 AI。",
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=duration, parent=parent,
            )
        _hook("show_ai_button_infobar", True, result=f"visible={visible}")
        return True
    except Exception:
        _logger.debug("AI 状态按钮 InfoBar 提示失败", exc_info=True)
        _hook("show_ai_button_infobar", False)
        return False
