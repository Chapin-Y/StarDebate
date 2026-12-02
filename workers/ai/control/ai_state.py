"""AI 全局暂停状态（仅本次运行有效）。

设计要点：
  - 暂停状态只保存在内存中，重启后自动恢复为「运行中」；
  - 设置页、左侧导航栏状态按钮、api_helper 统一通过本单例读写；
  - ``state_changed`` 供界面同步视觉状态，``call_blocked`` 供界面提示拦截；
  - 监视钩子：变量变化 / 函数执行 / 模块间数据传递 / AI 调用结果。
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from PyQt5.QtCore import QObject, pyqtSignal

_logger = logging.getLogger("StarDebate.ai_control")

#: 暂停时返回给调用方的统一说明
PAUSED_MESSAGE = (
    "AI 已暂停：请在「设置 → API 配置 → AI 总开关」"
    "或左侧导航栏 AI 状态按钮中恢复后再试。"
)

#: 同一条拦截提示的最小间隔（秒），避免多个 Worker 同时请求时刷屏
_BLOCK_NOTIFY_INTERVAL = 5.0


def _get_monitor():
    """惰性获取 DebugMonitorManager，避免循环导入。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        return DebugMonitorManager.instance()
    except Exception:
        return None


def _hook_variable(name: str, value):
    """监视钩子：全局变量变化（命中「全局变量值的改变」规则）。"""
    mgr = _get_monitor()
    if mgr is None:
        return
    try:
        mgr.log_variable_change(__file__, 1, name, value)
    except Exception:
        _logger.debug("变量监视钩子失败", exc_info=True)


def _hook_function(func: str, success: bool, result=None, error: str = ""):
    """监视钩子：函数执行结果（命中「每一 def 函数执行」规则）。"""
    mgr = _get_monitor()
    if mgr is None:
        return
    try:
        mgr.log_function_call(
            "ai_control", func, success, result=result, error=error,
        )
    except Exception:
        _logger.debug("函数监视钩子失败", exc_info=True)


class AIState(QObject):
    """AI 暂停状态单例。

    Signals:
        state_changed(bool): 暂停状态发生变化（True=已暂停）。
        call_blocked(str): 暂停期间有 AI 调用被拦截（参数为功能名，已节流）。
    """

    state_changed = pyqtSignal(bool)
    call_blocked = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._paused: bool = False
        self._listeners: list[Callable[[bool], None]] = []
        self._last_block_ts: float = 0.0
        _hook_function("AIState.__init__", True)

    # ── 查询 ──────────────────────────────────────────────────

    def is_paused(self) -> bool:
        """当前是否处于暂停状态。"""
        _hook_function("AIState.is_paused", True, result=self._paused)
        return self._paused

    @property
    def paused(self) -> bool:
        """is_paused() 的属性形式。"""
        return self._paused

    # ── 写入 ──────────────────────────────────────────────────

    def set_paused(self, paused: bool, source: str = "unknown") -> bool:
        """设置暂停状态。

        Args:
            paused: True=暂停 AI，False=恢复 AI。
            source: 调用来源（settings / nav_button / api ...），仅用于监视。

        Returns:
            状态是否真正发生变化。
        """
        paused = bool(paused)
        if paused == self._paused:
            _hook_function(
                "AIState.set_paused", True,
                result=f"unchanged paused={paused} source={source}",
            )
            return False

        self._paused = paused
        _hook_variable("ai_paused", paused)
        _hook_function(
            "AIState.set_paused", True,
            result=f"paused={paused} source={source}",
        )
        _logger.info("AI 状态切换: paused=%s source=%s", paused, source)

        # 通知界面同步（导航栏图标 / 文字 / 设置页开关）
        try:
            self.state_changed.emit(paused)
        except Exception:
            _logger.debug("state_changed 发射失败", exc_info=True)

        for callback in list(self._listeners):
            try:
                callback(paused)
            except Exception:
                _logger.exception("AI 状态监听器执行失败")
        return True

    def toggle(self, source: str = "unknown") -> bool:
        """在暂停/恢复之间切换，返回切换后的状态。"""
        self.set_paused(not self._paused, source=source)
        _hook_function("AIState.toggle", True, result=self._paused)
        return self._paused

    # ── 监听器（供无信号需求的调用方使用）────────────────────

    def add_listener(self, callback: Callable[[bool], None]) -> None:
        if callback not in self._listeners:
            self._listeners.append(callback)
        _hook_function("AIState.add_listener", True, result=len(self._listeners))

    def remove_listener(self, callback: Callable[[bool], None]) -> None:
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass
        _hook_function("AIState.remove_listener", True, result=len(self._listeners))

    # ── 拦截通知 ──────────────────────────────────────────────

    def notify_blocked(self, feature_name: str) -> None:
        """暂停期间有 AI 调用被拦截时调用（内部节流 + AI 监视钩子）。"""
        mgr = _get_monitor()
        if mgr is not None:
            try:
                mgr.log_ai_result(
                    feature_name or "unknown", False,
                    duration_ms=0, error="AI 已暂停",
                )
            except Exception:
                _logger.debug("AI 监视钩子失败", exc_info=True)

        now = time.monotonic()
        if now - self._last_block_ts < _BLOCK_NOTIFY_INTERVAL:
            return
        self._last_block_ts = now

        _hook_function(
            "AIState.notify_blocked", True,
            result=f"feature={feature_name}",
        )
        try:
            self.call_blocked.emit(feature_name or "AI 功能")
        except Exception:
            _logger.debug("call_blocked 发射失败", exc_info=True)


_instance: Optional[AIState] = None


def get_ai_state() -> AIState:
    """获取 AI 状态单例（懒加载，避免在 QApplication 之前构造）。"""
    global _instance
    if _instance is None:
        _instance = AIState()
        _hook_function("get_ai_state", True, result="created")
    return _instance


def is_ai_paused() -> bool:
    """便捷查询：AI 是否已暂停。"""
    return get_ai_state().is_paused()
