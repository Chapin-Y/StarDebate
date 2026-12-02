"""应用级 QSS：顶层窗口兜底底色 + ToolTip，颜色跟随当前主题。

只允许给**顶层窗口**（QMainWindow / QDialog）设背景色。禁止写裸的
``QWidget { background-color: X }``：应用级样式表作用于所有子孙控件，
会把未显式设色的控件（主题预览的色条区、设置页内容区等）涂成同一个颜色，
造成"预览颜色和 theme.json 不符""设置页整页变紫"这类串色问题。

主题切换后由 ``AppConfigManager.apply_style()`` 重新调用 ``apply_app_qss()``，
保证应用级底色同步到新主题（tc() 缓存由 switch_theme 负责刷新）。
"""

from __future__ import annotations

from components.theme.theme_colors import tc


def build_app_qss() -> str:
    """按当前主题生成应用级 QSS 字符串。"""
    base = tc("base")
    surface = tc("surface")
    text = tc("text")
    border = tc("border")
    return f"""
        QMainWindow, QDialog {{
            background-color: {base};
        }}
        QToolTip {{
            max-width: 390px;
            padding: 10px 14px;
            border: 1px solid {border};
            border-radius: 8px;
            background-color: {surface};
            color: {text};
            font-size: 18px;
            font-family: "HarmonyOS Sans SC", "Microsoft YaHei", sans-serif;
        }}
    """


def apply_app_qss(app=None) -> None:
    """把应用级 QSS 应用到 QApplication（默认取当前实例）。"""
    from PyQt5.QtWidgets import QApplication

    target = app if app is not None else QApplication.instance()
    if target is not None:
        target.setStyleSheet(build_app_qss())
