"""icon_loader — 通用 SVG 图标加载工具。

提供加载 icon/common/ 目录下 SVG 图标的方法，
以及模块 ID → SVG 图标的映射。

用法:
    from components.resources.icon_loader import load_common_icon, load_common_svg_bytes, get_module_svg_icon

    icon = load_common_icon("STDB.svg")
    module_icon = get_module_svg_icon("speech_pro")
    svg_bytes = load_common_svg_bytes("key.svg")  # 供 setSvgIcon() 使用
"""

import os
from PyQt5.QtGui import QIcon
from workers.shell.nav_bar.nav_bar_manager import NavBarManager
from components.resources.res_path import get_resource_root

# ── SVG 图标目录（扩展包可覆盖，故路径运行时解析）──
_COMMON_ICON_DIR = os.path.join(get_resource_root(), "icon", "common")


def common_icon_path(svg_name: str) -> str:
    """返回 icon/common/ 下图标实际路径（扩展包覆盖优先）。"""
    from components.resources.res_path import resolve_resource
    return resolve_resource(f"icon/common/{svg_name}")


def load_common_icon(svg_name: str, size: int = 16) -> QIcon:
    """加载 icon/common/ 下的 SVG 图标文件，返回主题色适配的 QIcon。

    Args:
        svg_name: SVG 文件名（相对 icon/common/）。
        size: 渲染尺寸（像素），默认 16。
    """
    icon_path = common_icon_path(svg_name)
    if not os.path.isfile(icon_path):
        return None
    return NavBarManager._render_svg_themed(icon_path, size=size)


def load_common_svg_bytes(svg_name: str) -> bytes:
    """加载 icon/common/ 下的 SVG 原始字节数据，供 .setSvgIcon() 使用。"""
    icon_path = common_icon_path(svg_name)
    if not os.path.isfile(icon_path):
        return None
    with open(icon_path, "rb") as f:
        return f.read()


# ── 模块 ID → SVG 文件名映射 ──
_MODULE_SVG_MAP: dict[str, str] = {
    "basic":            "debate.svg",
    "speech_pro":       "speech.svg",
    "speech_con":       "speech.svg",
    "ref_doc_pro":      "form.svg",
    "ref_doc_con":      "form.svg",
    "analysis_pro":     "analysis.svg",
    "analysis_con":     "analysis.svg",
    "framework":        "framework.svg",
    "cross_exam":       "cross.svg",
    "accept_exam_pro":  "accept.svg",
    "accept_exam_con":  "accept.svg",
    "notes":            "note.svg",
    "structure":        "structure.svg",
    "training":         "train.svg",
    "export":           "export.svg",
    "integrity":        "integrity.svg",
}


def get_module_svg_icon(module_id: str) -> QIcon:
    """根据模块 ID 返回对应的主题色 SVG QIcon。"""
    svg_name = _MODULE_SVG_MAP.get(module_id)
    if not svg_name:
        return None
    return load_common_icon(svg_name)


# ── 辩论框架节点类型 → SVG 图标 ──
FRAMEWORK_NODE_ICON_MAP: dict[str, str] = {
    "position": "position.svg",
    "definition": "definition.svg",
    "criterion": "criterion.svg",
    "argument": "argument.svg",
    "evidence": "evidence.svg",
    "value": "value.svg",
}


def get_framework_node_icon(node_type: str, size: int = 16) -> QIcon | None:
    """按辩论框架节点类型返回主题色 SVG 图标。"""
    svg_name = FRAMEWORK_NODE_ICON_MAP.get(node_type)
    if not svg_name:
        return None
    return load_common_icon(svg_name, size=size)
