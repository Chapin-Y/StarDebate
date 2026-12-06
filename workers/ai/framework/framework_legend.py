# -*- coding: utf-8 -*-
"""辩论框架画布图例 — 左上角可折叠的纯展示浮层。

只展示六类节点的 SVG 图标、类型色与文字；不参与节点过滤、不拦截画布操作。
"""

from PyQt5.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QLabel
from PyQt5.QtCore import Qt, pyqtSignal

from workers.ai.framework import (
    FRAMEWORK_NODE_TYPES, get_node_type_color, get_node_type_icon,
)


class FrameworkLegend(QFrame):
    """框架画布图例：默认展开，点标题栏折叠为小按钮。"""

    toggled = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fwLegend")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._expanded = True
        self._rows: list[tuple[str, QLabel, QLabel]] = []
        self._build_ui()
        self.setFixedWidth(128)
        self.resize(128, self.sizeHint().height())
        self.move(12, 12)
        self.raise_()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(4)

        header = QFrame(self)
        header.setObjectName("fwLegendHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        self._toggle = QLabel("图例  ⌄")
        self._toggle.setObjectName("fwLegendToggle")
        self._toggle.setCursor(Qt.PointingHandCursor)
        self._toggle.installEventFilter(self)
        hl.addWidget(self._toggle)
        outer.addWidget(header)
        self._header = header

        body = QFrame(self)
        body.setObjectName("fwLegendList")
        body.setAttribute(Qt.WA_StyledBackground, True)
        ll = QVBoxLayout(body)
        ll.setContentsMargins(0, 2, 0, 0)
        ll.setSpacing(3)

        for ntype, (label, _) in FRAMEWORK_NODE_TYPES.items():
            row = QFrame(body)
            row.setObjectName("fwLegendRow")
            rh = QHBoxLayout(row)
            rh.setContentsMargins(0, 0, 0, 0)
            rh.setSpacing(5)

            icon_label = QLabel()
            icon_label.setObjectName("fwLegendIcon")
            icon_label.setFixedSize(14, 14)
            rh.addWidget(icon_label)

            color_bar = QLabel()
            color_bar.setObjectName("fwLegendColor")
            color_bar.setFixedWidth(3)
            color_bar.setFixedHeight(13)
            rh.addWidget(color_bar)

            text = QLabel(label)
            text.setObjectName("fwLegendText")
            rh.addWidget(text)

            ll.addWidget(row)
            self._rows.append((ntype, icon_label, color_bar))

        outer.addWidget(body)
        self._body = body
        self.refresh_icons()

    def eventFilter(self, obj, event):
        if obj is self._toggle and event.type() == event.MouseButtonPress:
            self.toggle()
            return True
        return super().eventFilter(obj, event)

    def toggle(self):
        self._expanded = not self._expanded
        self._body.setVisible(self._expanded)
        self._toggle.setText("图例  ⌄" if self._expanded else "图例  ›")
        self.resize(self.width(), self.sizeHint().height())
        self.raise_()
        self.toggled.emit(self._expanded)

    def refresh_icons(self):
        """主题切换后重绘图标与类型色。"""
        for ntype, icon_label, color_bar in self._rows:
            icon = get_node_type_icon(ntype, size=14)
            if icon is not None and not icon.isNull():
                icon_label.setPixmap(icon.pixmap(14, 14))
            color_bar.setStyleSheet(
                f"#fwLegendColor {{ background-color: {get_node_type_color(ntype)}; }}"
            )
