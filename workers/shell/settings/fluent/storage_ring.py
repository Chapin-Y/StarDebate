"""多段环形图（自绘）。

Fluent 的 ``ProgressRing`` 只能表达单一数值，而存储页需要“一个环展示
各成分占比”。这里按外观页 ``ThemePreview`` 的已验证做法实现：单一控件、
全部绘制在 ``paintEvent`` 内，没有子控件，因此免疫 QSS 继承问题；颜色在
绘制时实时取 ``tc()``，切换主题后重绘即可跟随。
"""

from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from components.theme.theme_colors import tc

_MIN_SEGMENT_SWEEP = 1.2  # 度，避免极小占比被画成 0 而“消失”
_GAP_SWEEP = 1.6          # 度，相邻扇区之间的空隙


class StorageRing(QWidget):
    """按占比绘制多段圆环，中心显示总量。"""

    def __init__(self, parent=None, diameter: int = 176, thickness: int = 18):
        super().__init__(parent)
        self._diameter = diameter
        self._thickness = thickness
        self._segments: list[tuple[str, float]] = []
        self._main_text = "—"
        self._sub_text = "StarDebate 已用"
        self.setFixedSize(diameter, diameter)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    # ── 数据 ────────────────────────────────────────────────
    def set_segments(self, segments) -> None:
        """segments: [(颜色 hex, 数值), ...]，数值单位任意（按合计算占比）。"""
        self._segments = [
            (str(color), float(max(value, 0.0)))
            for color, value in segments
            if float(max(value, 0.0)) > 0
        ]
        self.update()

    def set_text(self, main_text: str, sub_text: str = "") -> None:
        self._main_text = main_text
        if sub_text:
            self._sub_text = sub_text
        self.update()

    # ── 绘制 ────────────────────────────────────────────────
    def paintEvent(self, event):  # noqa: N802 - Qt 接口
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        inset = self._thickness / 2.0 + 2.0
        rect = QRectF(
            inset, inset,
            self.width() - inset * 2.0,
            self.height() - inset * 2.0,
        )

        track_pen = QPen(QColor(tc("border_dim")), self._thickness)
        track_pen.setCapStyle(Qt.FlatCap)
        painter.setPen(track_pen)
        painter.drawArc(rect, 0, 360 * 16)

        total = sum(value for _color, value in self._segments)
        if total > 0:
            count = len(self._segments)
            gap = _GAP_SWEEP if count > 1 else 0.0
            start = 90.0
            for color, value in self._segments:
                sweep = max(value / total * 360.0, _MIN_SEGMENT_SWEEP)
                usable = max(sweep - gap, 0.4)
                pen = QPen(QColor(color), self._thickness)
                pen.setCapStyle(Qt.FlatCap)
                painter.setPen(pen)
                # Qt 角度逆时针为正；从 12 点方向顺时针推进需取负跨度
                painter.drawArc(rect, int(start * 16), int(-usable * 16))
                start -= sweep

        self._draw_center_text(painter)
        painter.end()

    def _draw_center_text(self, painter: QPainter) -> None:
        inner = self._thickness + 12
        text_rect = QRectF(
            inner, inner,
            self.width() - inner * 2,
            self.height() - inner * 2,
        )

        main_font = QFont(self.font())
        main_font.setPixelSize(20)
        main_font.setBold(True)
        painter.setFont(main_font)
        painter.setPen(QColor(tc("text")))
        main_rect = QRectF(
            text_rect.x(), text_rect.y() + text_rect.height() * 0.20,
            text_rect.width(), text_rect.height() * 0.36,
        )
        painter.drawText(main_rect, Qt.AlignCenter, self._main_text)

        sub_font = QFont(self.font())
        sub_font.setPixelSize(11)
        painter.setFont(sub_font)
        painter.setPen(QColor(tc("muted")))
        sub_rect = QRectF(
            text_rect.x(), main_rect.y() + main_rect.height() - 6,
            text_rect.width(), text_rect.height() * 0.28,
        )
        painter.drawText(sub_rect, Qt.AlignCenter, self._sub_text)
