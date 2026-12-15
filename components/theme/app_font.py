"""应用全局默认字体：HarmonyOS Sans SC（微软雅黑回退），11pt。

唯一真源：字体族列表、默认字号、字体文件加载都在此定义。
在 QApplication 创建后、任何窗口创建前调用一次 ``apply_global_font(app)``：
  - 通过 QApplication.setFont() 成为所有顶层窗口/弹窗的默认字体，
    新窗口无需在各自 QSS 里重复写 font-family；
  - 显式 setFont(QFont("Consolas", ...)) 的等宽控件不受影响（主窗口 QSS 的
    QWidget font-family 规则也继续生效）。
"""

from __future__ import annotations

import os

from PyQt5.QtGui import QFont, QFontDatabase

UI_FONT_FAMILIES = ["HarmonyOS Sans SC", "Microsoft YaHei"]
UI_FONT_POINT_SIZE = 11
_FONT_FILENAME = "HarmonyOS_SansSC_Regular.ttf"


def load_harmonyos_font(resource_root: str | None = None) -> int:
    """注册 HarmonyOS Sans SC 字体到 QFontDatabase，返回成功加载数量。"""
    if resource_root is None:
        from components.resources.res_path import get_resource_root
        resource_root = get_resource_root()
    font_path = os.path.join(
        resource_root, "style", "font", "HarmonyOS_SansSC", _FONT_FILENAME)
    loaded = 0
    if os.path.exists(font_path):
        fid = QFontDatabase.addApplicationFont(font_path)
        if fid >= 0:
            loaded = 1
    if loaded > 0:
        print(f"[StarDebate] HarmonyOS Sans SC 字体已加载 ({loaded}/1)")
    return loaded


def build_default_font() -> QFont:
    """构造全局默认字体（HarmonyOS Sans SC 优先，微软雅黑作为回退）。"""
    font = QFont()
    if hasattr(font, "setFamilies"):
        font.setFamilies(list(UI_FONT_FAMILIES))
    else:
        font.setFamily(UI_FONT_FAMILIES[0])
    font.setPointSize(UI_FONT_POINT_SIZE)
    return font


def apply_global_font(app=None, resource_root: str | None = None) -> int:
    """加载 HarmonyOS Sans SC 并设为 QApplication 默认字体。

    Args:
        app: QApplication 实例；为 None 时取当前实例。
        resource_root: 资源根目录；为 None 时通过 get_resource_root() 解析。

    Returns:
        成功加载的字体文件数量（0 表示字体文件缺失/加载失败，此时回退族生效）。
    """
    from PyQt5.QtWidgets import QApplication

    target = app if app is not None else QApplication.instance()
    loaded = load_harmonyos_font(resource_root)
    if target is not None:
        target.setFont(build_default_font())
    return loaded
