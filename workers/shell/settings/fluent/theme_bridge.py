"""StarDebate 主题到 PyQt-Fluent-Widgets 的单向桥接。"""

from __future__ import annotations

import logging

from PyQt5.QtGui import QColor
from qfluentwidgets import Theme, qconfig, setTheme, setThemeColor

from components.theme.theme_colors import tc

_logger = logging.getLogger("StarDebate.settings.fluent")

_last_signature: tuple[str, str] | None = None


def current_mode() -> Theme:
    """按项目背景色亮度判定 Fluent 明暗模式，不依赖主题目录名。"""
    base = QColor(tc("base"))
    if not base.isValid():
        _logger.warning("tc('base') 返回无效颜色，回退深色模式")
        return Theme.DARK
    return Theme.DARK if base.lightness() < 128 else Theme.LIGHT


def apply_theme() -> bool:
    """把当前项目主题同步给 Fluent。

    使用 ``setTheme`` / ``setThemeColor`` 的 ``save=False`` 路径，不写入
    qfluentwidgets 自己的配置文件；同一进程中重复调用时跳过全量样式刷新。
    """
    global _last_signature

    mode = current_mode()
    accent = QColor(tc("accent_blue"))
    if not accent.isValid():
        accent = QColor("#89b4fa")
        _logger.warning("tc('accent_blue') 返回无效颜色，回退默认强调色")

    signature = (mode.value, accent.name(QColor.HexArgb))
    if _last_signature == signature:
        return False

    setTheme(mode, save=False, lazy=False)
    setThemeColor(accent, save=False, lazy=False)
    _last_signature = signature
    _logger.info(
        "Fluent 主题已应用: mode=%s, base=%s, accent=%s",
        mode.value,
        tc("base"),
        accent.name(),
    )
    return True


def invalidate_cache() -> None:
    """项目主题切换后允许下一次调用重新同步。"""
    global _last_signature
    _last_signature = None
