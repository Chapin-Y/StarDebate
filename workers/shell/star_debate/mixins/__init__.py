"""StarDebateApp 的胶水层 Mixin 集合（由 glue.py 按 8+1 簇拆分）

每个文件对应一个职责簇，方法体与拆分前逐字符一致；由 ``StarDebateApp``
通过多重继承组合。``sidebar_bridge_mixin`` 是本仓 siui 存量引用的隔离点。
"""

from workers.shell.star_debate.mixins.panel_toggle_mixin import PanelToggleMixin
from workers.shell.star_debate.mixins.plugin_panel_mixin import PluginPanelMixin
from workers.shell.star_debate.mixins.ai_bridge_mixin import AIBridgeMixin
from workers.shell.star_debate.mixins.panel_visibility_mixin import PanelVisibilityMixin
from workers.shell.star_debate.mixins.project_menu_mixin import ProjectMenuMixin
from workers.shell.star_debate.mixins.debate_flow_mixin import DebateFlowMixin
from workers.shell.star_debate.mixins.config_io_mixin import ConfigIOMixin
from workers.shell.star_debate.mixins.qt_events_mixin import QtEventsMixin
from workers.shell.star_debate.mixins.sidebar_bridge_mixin import SidebarBridgeMixin

__all__ = [
    "PanelToggleMixin",
    "PluginPanelMixin",
    "AIBridgeMixin",
    "PanelVisibilityMixin",
    "ProjectMenuMixin",
    "DebateFlowMixin",
    "ConfigIOMixin",
    "QtEventsMixin",
    "SidebarBridgeMixin",
]
