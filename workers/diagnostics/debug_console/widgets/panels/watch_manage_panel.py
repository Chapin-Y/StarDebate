"""监视目标管理面板（锚定下拉）— WatchManagePanel

参考设计稿 11：
    标题「监视目标管理」
    类别下拉 + 目标名输入 + 「添加并监视」蓝色按钮
    已有目标列表（带删除）
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QComboBox, QListWidget, QListWidgetItem, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ...watch_rule_registry import WatchRuleRegistry, CATEGORY_LABELS
from ..debug_ui_kit import AnchorPanel, muted_label, panel_header, panel_footer


class WatchManagePanel(AnchorPanel):
    """监视目标管理面板。"""

    rules_changed = pyqtSignal()

    def __init__(self, registry: WatchRuleRegistry = None, parent=None):
        super().__init__(parent, width=340)
        self._registry = registry or WatchRuleRegistry.instance()
        self._setup()
        self.refresh()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(panel_header("监视目标管理", "五类目标"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(10)

        self._cmb = QComboBox()
        self._cmb.setObjectName("debugComboBox")
        for cat, label in CATEGORY_LABELS.items():
            self._cmb.addItem(label, cat)
        body_lay.addWidget(self._cmb)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._edit = QLineEdit()
        self._edit.setObjectName("debugLineEdit")
        self._edit.setPlaceholderText("目标名，如 session.user")
        self._edit.setFixedHeight(34)
        self._edit.returnPressed.connect(self._on_add)
        row.addWidget(self._edit, 1)
        btn = QPushButton("添加并监视")
        btn.setObjectName("debugPrimaryBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(34)
        btn.clicked.connect(self._on_add)
        row.addWidget(btn)
        body_lay.addLayout(row)

        body_lay.addWidget(muted_label("已有目标"))
        self._list = QListWidget()
        self._list.setObjectName("debugWatchList")
        self._list.setFixedHeight(150)
        body_lay.addWidget(self._list)
        lay.addWidget(body)

        del_row = QHBoxLayout()
        del_row.addStretch()
        btn_del = QPushButton("删除选中")
        btn_del.setObjectName("debugDangerBtn")
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.setFixedHeight(30)
        btn_del.clicked.connect(self._on_delete)
        del_row.addWidget(btn_del)
        lay.addWidget(panel_footer(right=btn_del))

    def refresh(self):
        self._list.clear()
        for r in self._registry.rules:
            label = CATEGORY_LABELS.get(r["category"], r["category"])
            item = QListWidgetItem(f"{label} · {r['name']}")
            item.setData(Qt.UserRole, r["id"])
            item.setFont(QFont("Consolas", 10))
            self._list.addItem(item)

    def _on_add(self):
        name = self._edit.text().strip()
        if not name:
            return
        cat = self._cmb.currentData()
        if self._registry.add_rule(cat, name) is None:
            return
        self._edit.clear()
        self.refresh()
        self.rules_changed.emit()

    def _on_delete(self):
        item = self._list.currentItem()
        if not item:
            return
        self._registry.remove_rule(item.data(Qt.UserRole))
        self.refresh()
        self.rules_changed.emit()
