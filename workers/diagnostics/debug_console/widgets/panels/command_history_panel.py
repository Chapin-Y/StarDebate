"""命令历史面板（锚定下拉 / 内嵌浮层）— CommandHistoryPanel

参考设计稿 19：标题「命令历史 · N 条」+ 列表 + 点击回填输入框。
"""

from __future__ import annotations

from PyQt5.QtWidgets import QVBoxLayout, QListWidget, QListWidgetItem
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ..debug_ui_kit import AnchorPanel, section_label, muted_label, hline


class CommandHistoryPanel(AnchorPanel):
    """命令历史面板。"""

    command_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent, width=380)
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        self._title = section_label("命令历史", 11)
        lay.addWidget(self._title)
        lay.addWidget(hline())

        self._list = QListWidget()
        self._list.setObjectName("debugHistoryList")
        self._list.setFixedHeight(220)
        self._list.itemClicked.connect(self._on_pick)
        lay.addWidget(self._list)

        lay.addWidget(muted_label("点击历史命令回填到输入框"))

    def set_history(self, history: list[str]):
        self._list.clear()
        for cmd in reversed(history):
            item = QListWidgetItem(cmd)
            item.setData(Qt.UserRole, cmd)
            item.setFont(QFont("Consolas", 9))
            self._list.addItem(item)
        self._title.setText(f"命令历史 · {len(history)} 条")

    def _on_pick(self, item):
        cmd = item.data(Qt.UserRole)
        if cmd:
            self.command_selected.emit(cmd)
            self.hide()
