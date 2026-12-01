"""设置窗口的 Fluent 导航封装。"""

from __future__ import annotations

from PyQt5.QtCore import QTimer, pyqtSignal
from qfluentwidgets import NavigationItemPosition, NavigationInterface

from .icons import page_icon

NAV_WIDTH = 200
NAV_ITEM_HEIGHT = 48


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
        # displayMode 切换会把行高重置为 36，切换后重新放大
        self.panel.displayModeChanged.connect(
            lambda _mode: QTimer.singleShot(0, self.apply_item_heights)
        )

    def apply_item_heights(self) -> None:
        """把导航项行高放大到 48px，避免默认 36px 在 1.5x DPI 下过挤。"""
        for item in self.panel.items.values():
            widget = getattr(item, "widget", None)
            if widget is None:
                continue
            try:
                widget.setFixedHeight(NAV_ITEM_HEIGHT)
                item_widget = getattr(widget, "itemWidget", None)
                if item_widget is not None:
                    item_widget.setFixedHeight(NAV_ITEM_HEIGHT)
            except RuntimeError:
                continue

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
        self.apply_item_heights()

    def add_plugin_separator(self) -> None:
        self.addSeparator(NavigationItemPosition.SCROLL)

    def select_page(self, page_id: str) -> None:
        self.setCurrentItem(page_id)
