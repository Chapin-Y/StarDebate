"""AI 监视仪表盘 — AIDashboardWidget（V2，图表全自绘）

参考设计稿 23：
    四张指标卡（调用次数 / Token 总量 / 平均延迟 / 成功率）
    Token 构成（甜甜圈图 + 图例明细）
    耗时构成（堆叠条形图 + 图例）
    调用时间线（面积图）
    调用记录表格（时间 / 模型 / 输入·输出 / 耗时 / 状态）
    调用详情展开（分段色条）

数据来自 AIStatsCollector.snapshot()。
"""

from __future__ import annotations

import time as _time

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGridLayout, QScrollArea,
    QFrame, QTableWidget, QTableWidgetItem, QHeaderView, QPushButton,
)
from PyQt5.QtCore import Qt, QRectF, QPointF
from PyQt5.QtGui import QFont, QPainter, QColor, QPainterPath, QPen, QBrush

from components.theme.theme_colors import tc
from ..ai_stats_collector import AIStatsCollector
from .debug_ui_kit import StatCard, CardFrame, section_label, muted_label, hline

_PALETTE = ["accent_blue", "accent_green", "accent_yellow", "accent_orange",
            "accent_purple", "accent_red"]


def _color(i: int) -> str:
    return tc(_PALETTE[i % len(_PALETTE)])


def _fmt_num(n) -> str:
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


# ═══════════════════════════════════════════════════════════
#  甜甜圈图
# ═══════════════════════════════════════════════════════════

class DonutChart(QWidget):
    """甜甜圈图（粗描边圆弧拼接）。segments=[(label, value)]。"""

    def __init__(self, parent=None, thickness: float = 14.0):
        super().__init__(parent)
        self._segments: list[tuple[str, float]] = []
        self._thickness = thickness
        self.setMinimumSize(130, 130)

    def set_data(self, segments: list[tuple[str, float]]):
        self._segments = [(l, float(v)) for l, v in segments if v and v > 0]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        margin = self._thickness / 2 + 6
        rect = QRectF((self.width() - side) / 2 + margin,
                      (self.height() - side) / 2 + margin,
                      side - margin * 2, side - margin * 2)

        total = sum(v for _, v in self._segments)
        # 底环
        pen = QPen(QColor(tc("overlay")), self._thickness)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect)

        if total <= 0:
            return

        start = 90 * 16
        for i, (_, v) in enumerate(self._segments):
            span = int(-v / total * 360 * 16)
            pen = QPen(QColor(_color(i)), self._thickness)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            p.drawArc(rect, start, span)
            start += span

        # 中心数值
        p.setPen(QColor(tc("text")))
        f = QFont("Consolas", 11, QFont.Bold)
        p.setFont(f)
        p.drawText(rect, Qt.AlignCenter, _fmt_num(total))


class StackedBarChart(QWidget):
    """堆叠横条图。segments=[(label, value)]。"""

    def __init__(self, parent=None, height: int = 22):
        super().__init__(parent)
        self._segments: list[tuple[str, float]] = []
        self.setFixedHeight(height)

    def set_data(self, segments: list[tuple[str, float]]):
        self._segments = [(l, float(v)) for l, v in segments if v and v > 0]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(v for _, v in self._segments)
        rect_h = self.height() - 4
        x = 0.0
        if total <= 0:
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 2, self.width(), rect_h), 4, 4)
            p.fillPath(path, QColor(tc("overlay")))
            return
        for i, (_, v) in enumerate(self._segments):
            w = self.width() * (v / total)
            r = QRectF(x, 2, max(w - 2, 2), rect_h)
            path = QPainterPath()
            path.addRoundedRect(r, 3, 3)
            p.fillPath(path, QColor(_color(i)))
            x += w


class AreaChart(QWidget):
    """面积折线图。"""

    def __init__(self, parent=None, height: int = 80):
        super().__init__(parent)
        self._values: list[float] = []
        self.setFixedHeight(height)
        self.setMinimumWidth(120)

    def set_data(self, values: list[float]):
        self._values = [max(0.0, float(v)) for v in values]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        # 网格线
        p.setPen(QPen(QColor(tc("border")), 1, Qt.DotLine))
        for i in range(1, 4):
            y = h * i / 4
            p.drawLine(QPointF(0, y), QPointF(w, y))

        if len(self._values) < 2:
            p.setPen(QColor(tc("muted")))
            p.setFont(QFont("Microsoft YaHei", 9))
            p.drawText(self.rect(), Qt.AlignCenter, "调用数据不足")
            return

        mx = max(self._values) or 1.0
        n = len(self._values)
        pts = []
        for i, v in enumerate(self._values):
            x = w * i / (n - 1)
            y = h - (v / mx) * (h - 8) - 4
            pts.append(QPointF(x, y))

        # 面积
        area = QPainterPath()
        area.moveTo(pts[0].x(), h)
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(pts[-1].x(), h)
        area.closeSubpath()
        c = QColor(tc("accent_blue"))
        c.setAlpha(50)
        p.fillPath(area, c)

        # 折线
        line = QPainterPath()
        line.moveTo(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        p.setPen(QPen(QColor(tc("accent_blue")), 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)


# ═══════════════════════════════════════════════════════════
#  图例
# ═══════════════════════════════════════════════════════════

class LegendRow(QWidget):
    def __init__(self, idx: int, label: str, value: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        dot = QLabel("■")
        dot.setFont(QFont("Consolas", 8))
        dot.setStyleSheet(f"QLabel {{ color: {_color(idx)}; background: transparent; }}")
        lay.addWidget(dot)
        name = QLabel(label)
        name.setObjectName("debugDetailFieldValue")
        name.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(name, 1)
        val = QLabel(value)
        val.setObjectName("debugLegendValue")
        val.setFont(QFont("Consolas", 9))
        val.setStyleSheet(f"QLabel {{ color: {tc('subtext')}; background: transparent; }}")
        lay.addWidget(val)


# ═══════════════════════════════════════════════════════════
#  主仪表盘
# ═══════════════════════════════════════════════════════════

class AIDashboardWidget(QWidget):
    """AI 监视仪表盘。"""

    def __init__(self, collector: AIStatsCollector = None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugAIDashboard")
        self._collector = collector or AIStatsCollector.instance()
        self._setup_ui()

    def _setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("debugDashboardScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        body = QWidget()
        body.setObjectName("debugDashboardBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)

        # 标题
        head = QHBoxLayout()
        head.addWidget(section_label("AI 监视仪表盘", 14))
        head.addStretch()
        self._range_lbl = muted_label("本次会话", mono=True)
        head.addWidget(self._range_lbl)
        self._btn_reset = QPushButton("重置统计")
        self._btn_reset.setObjectName("debugGhostBtn")
        self._btn_reset.setCursor(Qt.PointingHandCursor)
        self._btn_reset.clicked.connect(self._on_reset)
        head.addWidget(self._btn_reset)
        lay.addLayout(head)

        # 四张指标卡
        grid = QGridLayout()
        grid.setSpacing(10)
        self._c_calls = StatCard("调用次数", "accent_blue", "0")
        self._c_tokens = StatCard("Token 总量", "accent_green", "0")
        self._c_avg = StatCard("平均延迟", "accent_yellow", "0ms")
        self._c_rate = StatCard("成功率", "accent_red", "0%")
        grid.addWidget(self._c_calls, 0, 0)
        grid.addWidget(self._c_tokens, 0, 1)
        grid.addWidget(self._c_avg, 1, 0)
        grid.addWidget(self._c_rate, 1, 1)
        lay.addLayout(grid)

        # Token 构成
        token_card = CardFrame()
        tl = QVBoxLayout(token_card)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.setSpacing(8)
        tl.addWidget(section_label("Token 构成", 10))
        token_row = QHBoxLayout()
        token_row.setSpacing(12)
        self._donut = DonutChart()
        token_row.addWidget(self._donut)
        self._legend_box = QVBoxLayout()
        self._legend_box.setSpacing(4)
        self._legend_box.addStretch()
        token_row.addLayout(self._legend_box, 1)
        tl.addLayout(token_row)
        lay.addWidget(token_card)

        # 耗时构成
        dur_card = CardFrame()
        dl = QVBoxLayout(dur_card)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(8)
        dl.addWidget(section_label("耗时构成（按模型）", 10))
        self._stacked = StackedBarChart()
        dl.addWidget(self._stacked)
        self._dur_legend = QVBoxLayout()
        self._dur_legend.setSpacing(3)
        dl.addLayout(self._dur_legend)
        lay.addWidget(dur_card)

        # 调用时间线
        line_card = CardFrame()
        ll = QVBoxLayout(line_card)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)
        ll.addWidget(section_label("调用时间线（耗时 ms）", 10))
        self._area = AreaChart()
        ll.addWidget(self._area)
        lay.addWidget(line_card)

        # 调用记录表
        lay.addWidget(section_label("调用记录", 10))
        self._table = QTableWidget(0, 5)
        self._table.setObjectName("debugCallTable")
        self._table.setHorizontalHeaderLabels(["时间", "模型", "输入·输出", "耗时", "状态"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.NoSelection)
        self._table.setShowGrid(False)
        self._table.setMinimumHeight(160)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        lay.addWidget(self._table)

        lay.addStretch()
        scroll.setWidget(body)

    # ── 刷新 ──────────────────────────────────────────────

    def refresh(self):
        snap = self._collector.snapshot()
        self._c_calls.set_value(str(snap["calls"]))
        self._c_tokens.set_value(self._fmt(snap["total_tokens"]))
        self._c_avg.set_value(f"{snap['avg_duration_ms']:.0f}ms")
        self._c_rate.set_value(f"{100 - snap['error_rate']:.0f}%")

        # Token 构成
        pt, ct = snap["prompt_tokens"], snap["completion_tokens"]
        self._donut.set_data([("输入", pt), ("输出", ct)])
        self._rebuild_legend(self._legend_box, [
            ("输入 Token", self._fmt(pt)),
            ("输出 Token", self._fmt(ct)),
        ])

        # 耗时构成（按模型）
        by_model = snap["by_model"]
        segs = [(m, float(d.get("duration_ms", 0))) for m, d in by_model.items()]
        segs.sort(key=lambda x: -x[1])
        self._stacked.set_data(segs[:6])
        self._rebuild_legend(
            self._dur_legend,
            [(m, f"{val / 1000:.1f}s") for m, val in segs[:6]],
            horizontal=True)

        # 时间线
        self._area.set_data([t["duration_ms"] for t in snap["timeline"][-40:]])

        # 表格
        rows = snap["timeline"][-30:][::-1]
        self._table.setRowCount(len(rows))
        for r, item in enumerate(rows):
            ts = _time.strftime("%H:%M:%S", _time.localtime(item["t"]))
            self._set_cell(r, 0, ts, mono=True)
            self._set_cell(r, 1, item.get("model", "—"), mono=True)
            self._set_cell(r, 2, f"+{item['prompt_tokens']} / -{item['completion_tokens']}",
                           mono=True)
            self._set_cell(r, 3, f"{item['duration_ms']:.0f}ms", mono=True)
            ok = item.get("success", True)
            self._set_cell(r, 4, "成功" if ok else "失败",
                           color_key="accent_green" if ok else "accent_red")

    def _set_cell(self, row, col, text, mono=False, color_key="text"):
        it = QTableWidgetItem(text)
        it.setFont(QFont("Consolas" if mono else "Microsoft YaHei", 9))
        it.setForeground(QColor(tc(color_key)))
        it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._table.setItem(row, col, it)

    def _rebuild_legend(self, box, items, horizontal=False):
        # 立即移除旧 widget（deleteLater 延迟会与新 widget 同时占位导致重叠）
        while box.count():
            it = box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for idx, (label, value) in enumerate(items):
            box.addWidget(LegendRow(idx, label, value))
        if not horizontal:
            box.addStretch()

    def _on_reset(self):
        self._collector.reset()
        self.refresh()

    @staticmethod
    def _fmt(n: int) -> str:
        n = int(n)
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f}M"
        if n >= 1000:
            return f"{n / 1000:.1f}K"
        return str(n)
