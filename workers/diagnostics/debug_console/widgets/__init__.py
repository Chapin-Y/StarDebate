"""调试台 V2 widget 包 — 全局三栏各栏与各视图、锚定面板。"""

from .monitor_tree_widget import MonitorTreeWidget
from .log_output_widget import LogOutputWidget
from .log_stream_widget import LogStreamWidget
from .log_detail_widget import LogDetailWidget
from .monitor_overview_widget import MonitoringView
from .ai_dashboard_widget import AIDashboardWidget
from .command_reference_widget import CommandReferenceWidget

__all__ = [
    "MonitorTreeWidget",
    "LogOutputWidget",
    "LogStreamWidget",
    "LogDetailWidget",
    "MonitoringView",
    "AIDashboardWidget",
    "CommandReferenceWidget",
]
