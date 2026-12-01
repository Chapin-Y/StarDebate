"""设置窗口的 Fluent 导航封装。"""

from __future__ import annotations

from PyQt5.QtCore import pyqtSignal
from qfluentwidgets import NavigationItemPosition, NavigationInterface

from .icons import page_icon

NAV_WIDTH = 200


class FluentSettingsNav(NavigationInterface):
    """脱离 FluentWindow 使用的固定宽度导航栏。"""

    current_page_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(
            parent,
            showMenuButton=False,
            showReturnButton=False,
            collapsible=False,
        )
        self.setExpandWidth(NAV_WIDTH)
        self.setMinimumExpandWidth(0)
        self.setFixedWidth(NAV_WIDTH)
        self.panel.setFixedWidth(NAV_WIDTH)

    def add_page(self, page_id: str, name: str, icon_value: str,
                 tooltip: str = "", position=NavigationItemPosition.TOP) -> None:
        self.addItem(
            routeKey=page_id,
            icon=page_icon(icon_value),
            text=name,
            onClick=lambda _checked=False, pid=page_id: self.current_page_changed.emit(pid),
            position=position,
            tooltip=tooltip or name,
        )

    def add_plugin_separator(self) -> None:
        self.addSeparator(NavigationItemPosition.SCROLL)

    def select_page(self, page_id: str) -> None:
        self.setCurrentItem(page_id)
