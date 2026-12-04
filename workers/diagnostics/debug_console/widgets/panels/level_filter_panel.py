"""日志级别筛选面板（锚定下拉）— LevelFilterPanel

参考设计稿 09-12：
    标题「日志级别筛选」
    四个级别行：色点 + 级别名 + 计数 + 条形占比
    选中行高亮（单选，含「全部级别」）
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont, QPainter, QColor, QPainterPath
from PyQt5.QtCore import QRectF

from components.theme.theme_colors import tc
from ..debug_ui_kit import AnchorPanel, section_label, muted_label, hline, LEVEL_COLOR_KEY

_LEVELS = [("全部级别", "text"), ("DEBUG", "muted"), ("INFO", "accent_blue"),
           ("WARN", "accent_yellow"), ("ERROR", "accent_red")]


class _BarWidget(QWidget):
    """细条形占比指示。"""

    def __init__(self, ratio: float, color_key: str, parent=None):
        super().__init__(parent)
        self._ratio = max(0.0, min(1.0, ratio))
        self._key = color_key
        self.setFixedHeight(6)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(0, 0, self.width(), 6), 3, 3)
        p.fillPath(bg, QColor(tc("overlay")))
        if self._ratio > 0:
            fg = QPainterPath()
            fg.addRoundedRect(QRectF(0, 0, self.width() * self._ratio, 6), 3, 3)
            p.fillPath(fg, QColor(tc(self._key)))


class LevelFilterPanel(AnchorPanel):
    """级别筛选面板。"""

    level_selected = pyqtSignal(int)  # 0=全部,1=DEBUG,2=INFO,3=WARN,4=ERROR

    def __init__(self, parent=None):
        super().__init__(parent, width=260)
        self._counts = {}
        self._current = 0
        self._rows: list[QPushButton] = []
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(6)
        lay.addWidget(section_label("日志级别筛选", 11))
        lay.addWidget(hline())

        for idx, (name, key) in enumerate(_LEVELS):
            btn = QPushButton()
            btn.setObjectName("debugLevelRow")
            btn.setCheckable(True)
            btn.setChecked(idx == self._current)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(34)
            btn.clicked.connect(lambda _=False, i=idx: self._on_pick(i))

            row = QHBoxLayout(btn)
            row.setContentsMargins(10, 2, 10, 2)
            row.setSpacing(8)

            dot = QLabel("●")
            dot.setFont(QFont("Consolas", 9))
            dot.setStyleSheet(
                f"QLabel {{ color: {tc(key)}; background: transparent; }}")
            row.addWidget(dot)

            nm = QLabel(name)
            nm.setFont(QFont("Microsoft YaHei", 9))
            row.addWidget(nm)
            row.addStretch()

            cnt = QLabel("0")
            cnt.setObjectName(f"debugLvlCount{idx}")
            cnt.setFont(QFont("Consolas", 9))
            row.addWidget(cnt)

            lay.addWidget(btn)
            self._rows.append(btn)
            self._counts[idx] = cnt

        lay.addWidget(muted_label("点击级别仅显示该类日志"))

    def set_counts(self, counts: dict, current: int = 0):
        """counts: {0: 全部数, 1: DEBUG 数, ...}"""
        self._current = current
        total = max(counts.get(0, 1), 1)
        for idx in self._counts:
            self._counts[idx].setText(str(counts.get(idx, 0)))
        for idx, btn in enumerate(self._rows):
            btn.setChecked(idx == current)

    def _on_pick(self, idx: int):
        self.hide()
        self.level_selected.emit(idx)
