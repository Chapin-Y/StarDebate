"""活跃目标 Top 5 — WatchTop5Widget

监视总览页的活跃目标排行：
    行 = 序号 / 目标名 / 命中次数，点击行发出 ``target_activated(category, name)``。
    无数据时显示空状态（线框盒子图标 + 「暂无活跃目标」）。

Why 自绘 delegate 而非纯 QSS 列表：
    名称需按可用宽度省略、次数需固定右对齐，QListWidget 单列文本无法同时满足；
    delegate 里手动画选中/悬停背景，避免与 QSS ``::item`` 的背景色打架。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QListWidget, QListWidgetItem, QLabel,
    QStyledItemDelegate, QStyle,
)
from PyQt5.QtCore import Qt, QSize, QRectF, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics, QColor, QPainter

from components.theme.theme_colors import tc
from .debug_ui_kit import icon, section_label

ROW_H = 28
NUM_W = 14
COUNT_W = 52


class _Top5Delegate(QStyledItemDelegate):
    """行绘制：序号 + 目标名（省略）+ 次数。"""

    def __init__(self, parent=None):
        super().__init__(parent)

    def sizeHint(self, option, index):
        return QSize(0, ROW_H)

    def paint(self, painter: QPainter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect

        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, QColor(tc("selected_bg")))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor(tc("overlay")))

        data = index.data(Qt.UserRole) or ("", "", 0)
        count = data[2] if len(data) > 2 else 0

        # 序号
        f_num = QFont("Consolas", 8)
        painter.setFont(f_num)
        painter.setPen(QColor(tc("muted")))
        num_rect = QRectF(rect.left() + 8, rect.top(), NUM_W, rect.height())
        painter.drawText(num_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         str(index.row() + 1))

        # 次数（右对齐固定宽度）
        painter.setPen(QColor(tc("subtext")))
        count_rect = QRectF(rect.right() - 8 - COUNT_W, rect.top(),
                            COUNT_W, rect.height())
        painter.drawText(count_rect, Qt.AlignRight | Qt.AlignVCenter,
                         f"{count} 次")

        # 名称（左对齐剩余空间，超长省略）
        f_name = QFont("Consolas", 9)
        painter.setFont(f_name)
        painter.setPen(QColor(tc("text")))
        name_left = rect.left() + 8 + NUM_W + 8
        name_rect = QRectF(name_left, rect.top(),
                           max(0.0, count_rect.left() - name_left - 8),
                           rect.height())
        fm = QFontMetrics(f_name)
        name = data[1] if len(data) > 1 else ""
        elided = fm.elidedText(name, Qt.ElideRight, int(name_rect.width()))
        painter.drawText(name_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        painter.restore()


class WatchTop5Widget(QWidget):
    """活跃目标 Top 5 列表（含空状态）。"""

    target_activated = pyqtSignal(str, str)  # (category, name)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[tuple] = []
        self._selected: tuple | None = None
        self._setup_ui()

    # ── UI ────────────────────────────────────────────────

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        lay.addWidget(section_label("活跃目标 Top 5", 10))

        self._list = QListWidget()
        self._list.setObjectName("debugTop5List")
        self._list.setFrameShape(QListWidget.NoFrame)
        self._list.setUniformItemSizes(True)
        # 至少完整露出 5 行，避免被底部提示挤压而出现滚动条
        self._list.setMinimumHeight(ROW_H * 5 + 2)
        self._list.setMouseTracking(True)
        self._list.setCursor(Qt.PointingHandCursor)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._delegate = _Top5Delegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self._list, 1)

        # 空状态
        self._empty = QWidget()
        el = QVBoxLayout(self._empty)
        el.setContentsMargins(0, 12, 0, 12)
        el.setSpacing(6)
        el.addStretch()
        ic = QLabel()
        ic.setObjectName("debugEmptyIcon")
        ic.setAlignment(Qt.AlignCenter)
        qicon = icon("debug_empty.svg", 40)
        if qicon is not None and not qicon.isNull():
            ic.setPixmap(qicon.pixmap(40, 40))
        el.addWidget(ic)
        t = QLabel("暂无活跃目标")
        t.setObjectName("debugEmptyTitle")
        t.setAlignment(Qt.AlignCenter)
        t.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
        el.addWidget(t)
        s = QLabel("等待 WatchEventBus 事件上报…")
        s.setObjectName("debugEmptySub")
        s.setAlignment(Qt.AlignCenter)
        s.setFont(QFont("Microsoft YaHei", 9))
        el.addWidget(s)
        el.addStretch()
        lay.addWidget(self._empty, 1)
        self._empty.hide()

    # ── 数据 ──────────────────────────────────────────────

    def set_items(self, items, selected=None):
        """重建列表。

        Args:
            items: ``[(category, name, count, last_ts), ...]``（已排序）
            selected: ``(category, name)``，用于恢复/设置高亮
        """
        self._items = list(items or [])
        if selected is not None:
            self._selected = selected
        self._rebuild()

    def set_selected(self, category: str, name: str):
        """按 (category, name) 设置高亮；目标不在列表中时清除选择。"""
        self._selected = (category, name)
        for i in range(self._list.count()):
            data = self._list.item(i).data(Qt.UserRole)
            if data and data[0] == category and data[1] == name:
                self._list.setCurrentRow(i)
                return
        self._list.clearSelection()

    def selected_target(self):
        """当前高亮目标 ``(category, name)``，无则 None。"""
        return self._selected

    def count(self) -> int:
        return self._list.count()

    # ── 内部 ──────────────────────────────────────────────

    def _rebuild(self):
        self._list.clear()
        sel_row = -1
        for i, it in enumerate(self._items):
            cat, name, count = it[0], it[1], it[2]
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (cat, name, count))
            item.setSizeHint(QSize(0, ROW_H))
            self._list.addItem(item)
            if self._selected == (cat, name):
                sel_row = i
        if sel_row >= 0:
            self._list.setCurrentRow(sel_row)
        has = bool(self._items)
        self._list.setVisible(has)
        self._empty.setVisible(not has)

    def _on_item_clicked(self, item):
        data = item.data(Qt.UserRole)
        if not data:
            return
        self._selected = (data[0], data[1])
        self.target_activated.emit(data[0], data[1])
