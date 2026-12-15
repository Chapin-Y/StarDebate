"""调试台 V2 widget 包 — 各视图、详情抽屉、锚定面板。"""

from .monitor_tree_widget import MonitorTreeWidget
from .log_output_widget import LogOutputWidget
from .log_stream_widget import LogStreamWidget
from .logs_view import LogsView
from .command_output_view import CommandOutputView
from .log_detail_widget import LogDetailWidget
from .monitor_overview_widget import MonitoringView
from .ai_dashboard_widget import AIDashboardWidget
from .ai_summary_card import AISummaryCard
from .command_reference_widget import CommandReferenceWidget

__all__ = [
    "MonitorTreeWidget",
    "LogOutputWidget",
    "LogStreamWidget",
    "LogsView",
    "CommandOutputView",
    "LogDetailWidget",
    "MonitoringView",
    "AIDashboardWidget",
    "AISummaryCard",
    "CommandReferenceWidget",
]
