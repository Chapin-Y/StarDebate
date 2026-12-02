"""设置窗口的 Fluent 导航封装。"""

from __future__ import annotations

import types

from PyQt5.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter
from qfluentwidgets import NavigationItemPosition, NavigationInterface
from qfluentwidgets.common.color import autoFallbackThemeColor
from qfluentwidgets.common.config import isDarkTheme
from qfluentwidgets.common.icon import drawIcon

from .icons import page_icon

NAV_WIDTH = 200
NAV_ITEM_HEIGHT = 48
NAV_ICON_SIZE = 24
NAV_FONT_SIZE = 15


def _paint_large_item(self, event):
    """放大导航项图标与文字。

    Fluent 的 NavigationPushButton.paintEvent 把图标写死为 16x16、y=10，
    行高放大后图标会显得偏小偏上，这里按同一绘制流程重画。
    """
    painter = QPainter(self)
    painter.setRenderHints(
        QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform
    )
    painter.setPen(Qt.NoPen)
    if self.isPressed:
        painter.setOpacity(0.7)
    if not self.isEnabled():
        painter.setOpacity(0.4)

    value = 255 if isDarkTheme() else 0
    margins = self._margins()
    left_margin, right_margin = margins.left(), margins.right()
    global_rect = QRect(self.mapToGlobal(QPoint()), self.size())

    if self._canDrawIndicator():
        painter.setBrush(QColor(value, value, value, 6 if self.isEnter else 10))
        painter.drawRoundedRect(self.rect(), 5, 5)
        painter.setBrush(
            autoFallbackThemeColor(self.lightIndicatorColor, self.darkIndicatorColor)
        )
        painter.drawRoundedRect(
            QRectF(margins.left(), (self.height() - 20) / 2, 3, 20), 1.5, 1.5
        )
    elif (
        (self.isEnter and global_rect.contains(QCursor.pos())) or self.isAboutSelected
    ) and self.isEnabled():
        painter.setBrush(QColor(value, value, value, 6 if self.isAboutSelected else 10))
        painter.drawRoundedRect(self.rect(), 5, 5)

    icon_y = (self.height() - NAV_ICON_SIZE) / 2
    drawIcon(
        self._icon,
        painter,
        QRectF(12 + left_margin, icon_y, NAV_ICON_SIZE, NAV_ICON_SIZE),
    )

    if self.isCompacted:
        return

    font = self.font()
    font.setPixelSize(NAV_FONT_SIZE)
    painter.setFont(font)
    painter.setPen(self.textColor())
    text_left = 12 + left_margin + NAV_ICON_SIZE + 14
    painter.drawText(
        QRectF(text_left, 0, self.width() - 13 - text_left - right_margin, self.height()),
        Qt.AlignVCenter,
        self.text(),
    )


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
                    item_widget.paintEvent = types.MethodType(
                        _paint_large_item, item_widget
                    )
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
