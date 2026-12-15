"""搜索与过滤面板（锚定下拉）— SearchPanel

参考设计稿 10：
    标题「搜索与过滤」
    搜索框 + 大小写敏感开关
    匹配计数 + 上一条 / 下一条
    匹配结果列表
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QListWidget, QListWidgetItem, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ..debug_ui_kit import AnchorPanel, muted_label, panel_header, StarToggle


class SearchPanel(AnchorPanel):
    """搜索与过滤面板。"""

    search_changed = pyqtSignal(str, bool)   # (keyword, case_sensitive)
    next_clicked = pyqtSignal()
    prev_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, width=340)
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(panel_header("搜索与过滤", "当前视图"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(10)

        self._edit = QLineEdit()
        self._edit.setObjectName("debugSearchInput")
        self._edit.setPlaceholderText("搜索日志内容...")
        self._edit.setClearButtonEnabled(True)
        self._edit.textChanged.connect(self._emit_search)
        body_lay.addWidget(self._edit)

        case_row = QHBoxLayout()
        case_row.addWidget(muted_label("大小写敏感"))
        case_row.addStretch()
        self._case = StarToggle(False)
        self._case.toggled.connect(lambda _: self._emit_search())
        case_row.addWidget(self._case)
        body_lay.addLayout(case_row)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(6)
        self._count = muted_label("0 处匹配", mono=True)
        nav_row.addWidget(self._count)
        nav_row.addStretch()
        btn_prev = QPushButton("上一条")
        btn_prev.setObjectName("debugGhostBtn")
        btn_prev.setCursor(Qt.PointingHandCursor)
        btn_prev.setFixedHeight(30)
        btn_prev.clicked.connect(self.prev_clicked.emit)
        nav_row.addWidget(btn_prev)
        btn_next = QPushButton("下一条")
        btn_next.setObjectName("debugGhostBtn")
        btn_next.setCursor(Qt.PointingHandCursor)
        btn_next.setFixedHeight(30)
        btn_next.clicked.connect(self.next_clicked.emit)
        nav_row.addWidget(btn_next)
        body_lay.addLayout(nav_row)

        body_lay.addWidget(muted_label("匹配结果"))
        self._list = QListWidget()
        self._list.setObjectName("debugSearchResultList")
        self._list.setFixedHeight(160)
        self._list.itemClicked.connect(
            lambda it: self._emit_search())
        body_lay.addWidget(self._list)
        lay.addWidget(body)

    def set_results(self, count: int, rows: list[str]):
        self._count.setText(f"{count} 处匹配")
        self._list.clear()
        for r in rows[:50]:
            it = QListWidgetItem(r)
            it.setFont(QFont("Consolas", 10))
            self._list.addItem(it)

    def _emit_search(self):
        kw = self._edit.text()
        case = self._case.isChecked()
        self.search_changed.emit(kw, case)
