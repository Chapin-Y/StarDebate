"""会话配置面板（锚定下拉）— SessionPanel

参考设计稿 18：
    标题「会话配置管理」
    自动保存 toggle
    当前主题
    备份会话列表（点击选中，底部操作）
    保存当前 / 恢复 / 删除
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QListWidget, QListWidgetItem, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from ...session_manager import SessionManager
from ..debug_ui_kit import (
    AnchorPanel, muted_label, hline, panel_header, panel_footer, StarToggle,
)


class SessionPanel(AnchorPanel):
    """会话配置面板。"""

    session_saved = pyqtSignal(str)
    session_restored = pyqtSignal(str)
    session_deleted = pyqtSignal(str)
    auto_save_changed = pyqtSignal(bool)

    def __init__(self, session_mgr: SessionManager = None, parent=None):
        super().__init__(parent, width=340)
        self._mgr = session_mgr or SessionManager.instance()
        self._setup()
        self.refresh()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(panel_header("会话配置管理", "自动保存"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(10)

        # 自动保存（Fluent SwitchButton）
        auto_row = QHBoxLayout()
        auto_row.setSpacing(8)
        auto_row.addWidget(muted_label("自动保存"))
        auto_row.addStretch()
        self._toggle = StarToggle(True)
        self._toggle.toggled.connect(self.auto_save_changed.emit)
        auto_row.addWidget(self._toggle)
        body_lay.addLayout(auto_row)

        # 当前主题
        self._theme = muted_label("当前 notion_dark", mono=True)
        body_lay.addWidget(self._theme)
        body_lay.addWidget(hline())

        # 会话列表
        self._list = QListWidget()
        self._list.setObjectName("debugSessionList")
        self._list.setFixedHeight(120)
        self._list.itemClicked.connect(self._on_pick)
        body_lay.addWidget(self._list)

        # 保存行
        save_row = QHBoxLayout()
        save_row.setSpacing(6)
        self._edit = QLineEdit()
        self._edit.setObjectName("debugLineEdit")
        self._edit.setPlaceholderText("会话名")
        self._edit.setFixedHeight(34)
        save_row.addWidget(self._edit, 1)
        self._btn_save = QPushButton("保存当前")
        self._btn_save.setObjectName("debugPrimaryBtn")
        self._btn_save.setCursor(Qt.PointingHandCursor)
        self._btn_save.setFixedHeight(34)
        self._btn_save.clicked.connect(self._on_save)
        save_row.addWidget(self._btn_save)
        body_lay.addLayout(save_row)
        lay.addWidget(body)

        # 操作
        op_row = QHBoxLayout()
        op_row.setSpacing(6)
        self._btn_restore = QPushButton("恢复")
        self._btn_restore.setObjectName("debugGhostBtn")
        self._btn_restore.setCursor(Qt.PointingHandCursor)
        self._btn_restore.setFixedHeight(30)
        self._btn_restore.clicked.connect(self._on_restore)
        op_row.addWidget(self._btn_restore)
        self._btn_delete = QPushButton("删除")
        self._btn_delete.setObjectName("debugDangerBtn")
        self._btn_delete.setCursor(Qt.PointingHandCursor)
        self._btn_delete.setFixedHeight(30)
        self._btn_delete.clicked.connect(self._on_delete)
        op_row.addWidget(self._btn_delete)
        ops = QWidget()
        ops.setLayout(op_row)
        lay.addWidget(panel_footer(left=ops))

    def set_theme_name(self, name: str):
        self._theme.setText(f"当前 {name}")

    def refresh(self):
        self._list.clear()
        for s in self._mgr.list_sessions():
            item = QListWidgetItem(s["name"])
            item.setData(Qt.UserRole, s["name"])
            self._list.addItem(item)

    def _on_pick(self, item):
        name = item.data(Qt.UserRole)
        if name:
            self._edit.setText(name)

    def _on_save(self):
        name = self._edit.text().strip()
        if name:
            self.session_saved.emit(name)

    def _on_restore(self):
        name = self._edit.text().strip()
        if name:
            self.session_restored.emit(name)

    def _on_delete(self):
        name = self._edit.text().strip()
        if name:
            self.session_deleted.emit(name)
