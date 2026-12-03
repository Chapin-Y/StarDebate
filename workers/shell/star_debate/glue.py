"""向后兼容聚合类（deprecated）：GlueCodeMixin = 9 个 domain mixin 的组合

阶段 2 已把原 1017 行胶水代码按职责拆到 ``mixins/`` 下的 9 个文件，
``StarDebateApp`` 直接继承这些 mixin。本文件仅为仍按旧名
``from workers.shell.star_debate.glue import GlueCodeMixin`` 导入的外部代码
保留一个版本周期——新代码请直接继承 ``mixins/`` 中的具体职责簇。
"""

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


class GlueCodeMixin(
    PanelToggleMixin,
    PluginPanelMixin,
    AIBridgeMixin,
    PanelVisibilityMixin,
    ProjectMenuMixin,
    DebateFlowMixin,
    ConfigIOMixin,
    QtEventsMixin,
    SidebarBridgeMixin,
):
    """已拆分，保留聚合导入一个版本周期；不要再往这里新增方法。"""
