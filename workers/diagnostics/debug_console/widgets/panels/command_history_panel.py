"""命令历史面板（锚定下拉 / 内嵌浮层）— CommandHistoryPanel

参考设计稿 19：标题「命令历史 · N 条」+ 列表 + 点击回填输入框。
"""

from __future__ import annotations

from PyQt5.QtWidgets import QVBoxLayout, QListWidget, QListWidgetItem, QLabel
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ..debug_ui_kit import AnchorPanel, muted_label, panel_header, panel_footer, icon


class CommandHistoryPanel(AnchorPanel):
    """命令历史面板。"""

    command_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent, width=320)
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = panel_header("命令历史", "↑↓ 选择")
        self._title = head.findChild(QLabel, "debugPanelHeadTitle")
        lay.addWidget(head)

        self._list = QListWidget()
        self._list.setObjectName("debugHistoryList")
        self._list.setFixedHeight(220)
        self._list.itemClicked.connect(self._on_pick)
        lay.addWidget(self._list)

        lay.addWidget(panel_footer(left=muted_label("点击历史命令回填到输入框")))

    def set_history(self, history: list[str]):
        self._list.clear()
        for cmd in reversed(history):
            item = QListWidgetItem(cmd)
            item.setData(Qt.UserRole, cmd)
            item.setFont(QFont("Consolas", 10))
            item.setIcon(icon("command.svg", 16, "subtext"))
            self._list.addItem(item)
        self._title.setText(f"命令历史 · {len(history)} 条")

    def _on_pick(self, item):
        cmd = item.data(Qt.UserRole)
        if cmd:
            self.command_selected.emit(cmd)
            self.hide()
