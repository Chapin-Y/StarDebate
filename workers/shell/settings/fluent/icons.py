"""设置页 SVG 图标解析与缓存。"""

from __future__ import annotations

import logging

from PyQt5.QtGui import QIcon

from components.resources.icon_loader import load_common_icon
from components.theme.theme_colors import tc

_logger = logging.getLogger("StarDebate.settings.fluent")

_icon_cache: dict[tuple[str, str], QIcon] = {}


def page_icon(icon_value: str | None) -> QIcon:
    """把 ``PAGE_INFO['icon']`` 解析为主题色 ``QIcon``。

    新页面使用 ``icon/common/*.svg`` 文件名；emoji、空值和缺失文件统一
    回退到 ``unknown.svg``，保证外部存量插件的导航不会崩溃。
    """
    value = (icon_value or "").strip()
    if not value.lower().endswith(".svg"):
        value = "unknown.svg"

    color = tc("text")
    cache_key = (value, color)
    cached = _icon_cache.get(cache_key)
    if cached is not None:
        return cached

    icon = load_common_icon(value)
    if icon is None or icon.isNull():
        _logger.warning("设置页图标缺失: %s，回退 unknown.svg", value)
        icon = load_common_icon("unknown.svg")

    if icon is None or icon.isNull():
        _logger.error("unknown.svg 也不可用，返回空图标")
        icon = QIcon()

    _icon_cache[cache_key] = icon
    return icon


def invalidate_cache() -> None:
    """主题切换后清除缓存的着色图标。"""
    _icon_cache.clear()
