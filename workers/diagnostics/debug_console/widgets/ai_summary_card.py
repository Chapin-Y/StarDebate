"""AI 仪表盘摘要卡 — AISummaryCard（改版新增）

监视总览右下角的紧凑 AI 仪表盘：
    92×92 环形进度（成功率）+ 模型/调用说明 + 2×2 统计（调用次数 / 平均耗时 / 输出 Token / 失败次数）
数据来自 AIStatsCollector.snapshot()。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QFrame, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGridLayout,
)
from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QFont, QPainter, QColor, QPen

from components.theme.theme_colors import tc


class _Gauge(QWidget):
    """环形成功率进度。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rate = 0.0
        self.setFixedSize(92, 92)

    def set_rate(self, rate: float):
        self._rate = max(0.0, min(100.0, float(rate)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        w = 8.0
        margin = w / 2 + 2
        rect = QRectF((self.width() - side) / 2 + margin,
                      (self.height() - side) / 2 + margin,
                      side - margin * 2, side - margin * 2)
        # 底环
        pen = QPen(QColor(tc("divider")), w)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(rect)
        # 前景弧
        if self._rate > 0:
            pen = QPen(QColor(tc("accent_green")), w)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(rect, 90 * 16, -int(-self._rate / 100.0 * 360 * 16))
        # 中心文字
        p.setPen(QColor(tc("text")))
        f = QFont("Consolas", 9, QFont.Bold)
        p.setFont(f)
        p.drawText(QRectF(0, 27, self.width(), 22),
                   Qt.AlignCenter, f"{self._rate:.1f}%")
        p.setPen(QColor(tc("muted")))
        f2 = QFont("Microsoft YaHei", 8)
        p.setFont(f2)
        p.drawText(QRectF(0, 49, self.width(), 18),
                   Qt.AlignCenter, "成功率")


class AISummaryCard(QFrame):
    """监视总览用的紧凑 AI 仪表盘卡片。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugPanelCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        head.setObjectName("debugPanelCardHead")
        head.setFixedHeight(42)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(13, 0, 13, 0)
        title = QLabel("AI 仪表盘")
        title.setObjectName("debugPanelCardTitle")
        title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(title)
        hl.addStretch()
        self._meta = QLabel("实时")
        self._meta.setObjectName("debugPanelCardMeta")
        self._meta.setFont(QFont("Microsoft YaHei", 10))
        hl.addWidget(self._meta)
        lay.addWidget(head)

        body = QWidget()
        body.setObjectName("debugPanelCardBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(14, 14, 14, 14)
        bl.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(16)
        self._gauge = _Gauge()
        top.addWidget(self._gauge)
        info = QVBoxLayout()
        info.setSpacing(3)
        info.addStretch()
        self._model = QLabel("ai-assist")
        self._model.setObjectName("debugAiModel")
        self._model.setFont(QFont("Consolas", 13, QFont.Bold))
        info.addWidget(self._model)
        self._sub = QLabel("暂无调用记录")
        self._sub.setObjectName("debugAiSub")
        self._sub.setFont(QFont("Microsoft YaHei", 10))
        info.addWidget(self._sub)
        info.addStretch()
        top.addLayout(info, 1)
        bl.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self._stat_vals: dict[str, QLabel] = {}
        stats = [
            ("calls", "调用次数", "0", "text"),
            ("avg", "平均耗时", "—", "text"),
            ("tokens", "输出 Token", "0", "text"),
            ("failed", "失败次数", "0", "accent_red"),
        ]
        for i, (key, title_text, init, color) in enumerate(stats):
            box = QFrame()
            box.setObjectName("debugAiStat")
            box.setAttribute(Qt.WA_StyledBackground, True)
            vl = QVBoxLayout(box)
            vl.setContentsMargins(9, 10, 9, 10)
            vl.setSpacing(3)
            lab = QLabel(title_text)
            lab.setObjectName("debugAiStatLabel")
            lab.setFont(QFont("Microsoft YaHei", 10))
            vl.addWidget(lab)
            val = QLabel(init)
            val.setObjectName("debugAiStatValue")
            val.setFont(QFont("Consolas", 13, QFont.Bold))
            val.setProperty("colorKey", color)
            vl.addWidget(val)
            self._stat_vals[key] = val
            grid.addWidget(box, i // 2, i % 2)
        bl.addLayout(grid)
        lay.addWidget(body)

    def refresh(self, snap: dict = None):
        if snap is None:
            try:
                from ..ai_stats_collector import AIStatsCollector
                snap = AIStatsCollector.instance().snapshot()
            except Exception:
                snap = {}
        calls = int(snap.get("calls", 0) or 0)
        success = int(snap.get("success", 0) or 0)
        failed = int(snap.get("failed", 0) or 0)
        rate = (success / calls * 100.0) if calls else 0.0
        avg = float(snap.get("avg_duration_ms", 0) or 0)
        tokens = int(snap.get("completion_tokens", 0) or 0)

        self._gauge.set_rate(rate)
        self._stat_vals["calls"].setText(str(calls))
        if calls:
            avg_text = f"{avg / 1000:.1f}s" if avg >= 1000 else f"{avg:.0f}ms"
        else:
            avg_text = "—"
        self._stat_vals["avg"].setText(avg_text)
        self._stat_vals["tokens"].setText(self._fmt_num(tokens))
        self._stat_vals["failed"].setText(str(failed))
        if calls:
            models = list((snap.get("by_model") or {}).keys())
            self._model.setText(models[0] if models else "ai-assist")
            self._sub.setText(f"最近 {calls} 次调用 · 错误率 {snap.get('error_rate', 0)}%")
        else:
            self._model.setText("ai-assist")
            self._sub.setText("暂无调用记录")

    @staticmethod
    def _fmt_num(n: int) -> str:
        n = int(n)
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f}M"
        if n >= 1000:
            return f"{n / 1000:.1f}K"
        return str(n)
