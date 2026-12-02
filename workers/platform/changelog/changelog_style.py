"""
changelog_style.py — 更新日志的 QSS 模板加载
=============================================
读取 style/qss_templates/changelog.qss，把占位符替换为当前主题色。

颜色键全部来自 theme.json（notion_dark / notion_light 各有一套值），
本模块不做任何硬编码取色，只负责「模板 → 当前主题」的渲染。

注意：config_manager.apply_style() 会把 qss_templates/ 下所有模板合成
全局样式表，因此 changelog.qss 用到的键必须同时存在于两套 theme.json，
否则启动时会打「未定义的占位符」警告。
"""

from __future__ import annotations

import os
import re

from components.resources.res_path import get_resource_root
from components.theme.theme_colors import tc

_TEMPLATE_PATH = os.path.join("style", "qss_templates", "changelog.qss")
_TOKEN_RE = re.compile(r"@([a-z0-9_]+)@")

# 主题里找不到键时的兜底色（灰），避免把字面量 @xxx@ 塞进样式表
_FALLBACK = "#808080"


def code_style_attr() -> str:
    """行内代码的富文本内联样式（QLabel 无法用外部 QSS 命中 span）。"""
    return (f"font-family:Consolas,'Courier New',monospace;"
            f"background-color:{tc('code_bg', _FALLBACK)};color:{tc('text')};")


def load_changelog_qss() -> str:
    """读取模板并完成主题替换；模板缺失时返回空串。"""
    path = os.path.join(get_resource_root(), _TEMPLATE_PATH)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            template = f.read()
    except OSError:
        return ""
    return _TOKEN_RE.sub(lambda m: tc(m.group(1), _FALLBACK), template)
