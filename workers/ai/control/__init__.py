"""AI 全局控制模块。

对外暴露 AI 暂停状态单例（内存态）与便捷查询函数。
"""

from .ai_notify import show_ai_button_infobar, show_ai_infobar
from .ai_state import (
    PAUSED_MESSAGE,
    AIState,
    get_ai_state,
    is_ai_paused,
)

__all__ = [
    "AIState",
    "PAUSED_MESSAGE",
    "get_ai_state",
    "is_ai_paused",
    "show_ai_button_infobar",
    "show_ai_infobar",
]
