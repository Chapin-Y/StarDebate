"""
workers.platform.changelog — 更新日志模块
================================
- changelog_model : 读取 config/changelog.json，产出数据对象
- changelog_card  : 单个版本卡片
- changelog_view  : 滚动列表 + 时间线 + 分批加载
- changelog_style : QSS 模板加载与颜色混合

对外只暴露 ChangelogView 与数据模型。
"""

from .changelog_model import ChangelogData, ChangelogItem, ChangelogVersion, load_changelog
from .changelog_view import ChangelogView

__all__ = [
    "ChangelogView",
    "ChangelogData",
    "ChangelogItem",
    "ChangelogVersion",
    "load_changelog",
]
