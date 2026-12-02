"""让输入框的 placeholder（占位提示词）颜色跟随主题。

背景：Qt 样式表**不支持**控制 placeholder 颜色。
- ``QLineEdit::placeholder { color: X }`` 是无效选择器，会被忽略；
- ``placeholder-text-color`` 属性在当前 Qt 构建同样无效（2026-12-01 实测）。

placeholder 实际取 ``QPalette::PlaceholderText``，而这个 role 不会随 QSS 的
``color`` 派生，也不会因为祖先样式表重建而重算——表现为"切换主题后搜索框
提示词颜色不变，重启应用才恢复"。

解法：显式给控件级 palette 设置 PlaceholderText，并在每次应用/切换主题后
重新遍历刷新（控件级 palette 实测有效，QApplication 级对已存在控件无效）。
"""

from __future__ import annotations

from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QTextEdit, QWidget

from components.theme.theme_colors import tc

_PLACEHOLDER_TYPES = (QLineEdit, QTextEdit, QPlainTextEdit)


def placeholder_color() -> QColor:
    """当前主题下 placeholder 应使用的颜色（取 subtext）。"""
    color = QColor(tc("subtext"))
    return color if color.isValid() else QColor("#A0A0A0")


def apply_placeholder_color(widget: QWidget, color: QColor | None = None) -> None:
    """把单个控件的 placeholder 颜色设为指定色（默认主题 subtext）。"""
    if widget is None:
        return
    palette = widget.palette()
    palette.setColor(QPalette.PlaceholderText, color or placeholder_color())
    widget.setPalette(palette)


def refresh_placeholder_colors(color: QColor | None = None) -> int:
    """刷新应用中所有已存在输入框的 placeholder 颜色，返回处理数量。

    在 ``AppConfigManager.apply_style()`` 里调用，保证启动与切换主题后都生效。
    """
    app = QApplication.instance()
    if app is None:
        return 0

    target = color or placeholder_color()
    count = 0
    for widget in app.allWidgets():
        if not isinstance(widget, _PLACEHOLDER_TYPES):
            continue
        if not widget.placeholderText():
            continue
        apply_placeholder_color(widget, target)
        count += 1
    return count
