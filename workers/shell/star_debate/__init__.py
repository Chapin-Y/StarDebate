"""StarDebate 主窗口拆分模块

本模块将 StarDebateApp 按职责拆分：
  - ui_assembly.py  → UIAssemblyMixin：UI 面板组装
  - mixins/         → 9 个 domain mixin：面板切换 / 插件面板 / AI 状态 /
                      兼容属性 / 项目菜单 / 赛事流程 / 配置桥 / Qt 事件 /
                      siui 侧边栏（见 mixins/__init__.py）

入口文件 StarDebate_app.py 通过多重继承组合这些 Mixin。
"""

from workers.shell.star_debate.ui_assembly import UIAssemblyMixin
from workers.shell.star_debate.mixins import (
    AIBridgeMixin,
    ConfigIOMixin,
    DebateFlowMixin,
    PanelToggleMixin,
    PanelVisibilityMixin,
    PluginPanelMixin,
    ProjectMenuMixin,
    QtEventsMixin,
    SidebarBridgeMixin,
)
# 旧聚合名，保留一个版本周期（见 glue.py 顶部说明）
from workers.shell.star_debate.glue import GlueCodeMixin

__all__ = [
    "UIAssemblyMixin",
    "PanelToggleMixin",
    "PluginPanelMixin",
    "AIBridgeMixin",
    "PanelVisibilityMixin",
    "ProjectMenuMixin",
    "DebateFlowMixin",
    "ConfigIOMixin",
    "QtEventsMixin",
    "SidebarBridgeMixin",
    "GlueCodeMixin",
]
