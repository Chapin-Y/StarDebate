"""带进行中转圈态的按钮组件。

qfluentwidgets 1.11.3 免费版没有 LoadingButton（Pro 组件），这里自建：
左侧画旋转弧、文字保持原样、转圈期间吞掉点击。宽度一律用 QFontMetrics
按实际生效字体实测——全局 main.qss 的 `* { font-size: 11pt; }` 优先于
widget 级 setFont，写死像素必被裁切。
"""
from __future__ import annotations

from PyQt5.QtCore import QEvent, QRect, QRectF, Qt, QTimer
from PyQt5.QtGui import QFontMetrics, QPalette, QPainter, QPen
from qfluentwidgets import PrimaryPushButton, PushButton

SPINNER_DIAMETER = 16     # 转圈直径（px）
SPINNER_GAP = 8           # 圈与文字的水平间距（px）
TEXT_PADDING = 32         # 左右内边距合计（px）
DEFAULT_TIMEOUT_MS = 30_000   # 超时兜底：终态信号丢失时也要停圈，禁止永久禁用


class _LoadingMixin:
    """转圈行为，与具体 PushButton 子类混用（依赖 MRO 传递 paintEvent）。"""

    spinner_diameter = SPINNER_DIAMETER
    spinner_gap = SPINNER_GAP
    text_padding = TEXT_PADDING
    # 类级默认：构造早期（polish / 首个 event）就要能安全读取，避免 AttributeError。
    _loading = False
    _loading_ready = False
    _timeout_ms = DEFAULT_TIMEOUT_MS

    def _configure_loading(self, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        if getattr(self, "_loading_ready", False):
            return  # 幂等：qfluentwidgets 的 singledispatch 会重入 __init__
        self._loading_ready = True
        self._loading = False
        self._spinner_angle = 0
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(80)
        self._spinner_timer.timeout.connect(self._spin_tick)
        self._loading_timer = QTimer(self)
        self._loading_timer.setSingleShot(True)
        self._loading_timer.timeout.connect(lambda: self.set_loading(False))
        self._timeout_ms = int(timeout_ms)
        if not hasattr(self, "_base_text"):
            self._base_text = self.text()
        self._refresh_min_width()

    # ── 宽度：按实际生效字体实测，只增不减 ──────────────────────────

    def _refresh_min_width(self) -> None:
        extra = self.spinner_gap + self.spinner_diameter if self._loading else 0
        try:
            need = QFontMetrics(self.font()).horizontalAdvance(self._base_text)
        except Exception:
            return
        self.setMinimumWidth(max(self.minimumWidth(), need + self.text_padding + extra))

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 命名
        # 真实文案存 _base_text；loading 时不交给 QSS（由我们自绘），避免双绘。
        self._base_text = text
        if not getattr(self, "_loading", False):
            super().setText(text)
        if hasattr(self, "_loading"):
            self._refresh_min_width()

    def showEvent(self, event) -> None:  # noqa: N802
        # QSS 字体要等 polish 完才生效，此刻重算一次，避免首帧按默认字体估宽。
        super().showEvent(event)
        if hasattr(self, "_loading"):
            self._refresh_min_width()

    # ── 对外开关 ────────────────────────────────────────────────────

    def is_loading(self) -> bool:
        return bool(self._loading)

    def set_loading(self, loading: bool) -> None:
        loading = bool(loading)
        if loading == self._loading:
            return
        self._loading = loading
        if loading:
            super().setText("")  # 抑制 QSS 文本，改由 paintEvent 自绘整组
            self._refresh_min_width()
            self._spinner_timer.start()
            if self._timeout_ms > 0:
                self._loading_timer.start(self._timeout_ms)
        else:
            self._spinner_timer.stop()
            self._loading_timer.stop()
            super().setText(self._base_text)
            self._refresh_min_width()
        self.updateGeometry()
        self.update()

    # 转圈态保持常规外观（区别于邻居任务占用的置灰禁用），只吞掉交互事件；
    # 不用 setEnabled(False)：Fluent QSS 的 :disabled 会把按钮整体洗灰。
    def event(self, e) -> bool:
        if self._loading and e.type() in (
            QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
            QEvent.MouseButtonDblClick, QEvent.HoverEnter, QEvent.HoverMove,
        ):
            return True
        return super().event(e)

    # ── 绘制 ────────────────────────────────────────────────────────

    def _spin_tick(self) -> None:
        self._spinner_angle = (self._spinner_angle + 30) % 360
        self.update()

    def _loading_group(self):
        """“圈+文字”作为一组在按钮内居中，返回 (圈左 x, 文字左 x, 文字宽, 圈径)。"""
        d = self.spinner_diameter
        try:
            text_w = QFontMetrics(self.font()).horizontalAdvance(self._base_text)
        except Exception:
            text_w = 0
        total = d + self.spinner_gap + text_w
        gx = max(2, (self.width() - total) // 2)
        return gx, gx + d + self.spinner_gap, text_w, d

    def _spinner_rect(self) -> QRectF:
        gx, _tx, _tw, d = self._loading_group()
        return QRectF(gx, (self.height() - d) / 2, d, d)

    def paintEvent(self, event) -> None:  # noqa: N802
        # 非 loading：交给 QSS 正常绘制（背景 + 居中文本）。
        # loading：背景仍由 super 绘（QSS 文本已被置空），圈+文字由我们整组居中自绘。
        super().paintEvent(event)
        if not self._loading:
            return
        gx, tx, text_w, d = self._loading_group()
        color = self.palette().color(QPalette.ButtonText)
        painter = QPainter(self)
        # 自绘文字（与圈同字体，保证对齐）。
        painter.setPen(color)
        painter.setFont(self.font())
        painter.drawText(QRect(tx, 0, text_w + 4, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self._base_text)
        # 转圈：线宽必须走 setPen(QPen(...))，QPainter.setWidth() 不存在，
        # paintEvent 里抛异常会让进程无 traceback 静默退出。
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(self._spinner_rect(), -self._spinner_angle * 16, 270 * 16)
        painter.end()


class LoadingPushButton(_LoadingMixin, PushButton):
    def __init__(self, *args, timeout_ms: int = DEFAULT_TIMEOUT_MS, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_loading(timeout_ms)


class LoadingPrimaryPushButton(_LoadingMixin, PrimaryPushButton):
    def __init__(self, *args, timeout_ms: int = DEFAULT_TIMEOUT_MS, **kwargs):
        super().__init__(*args, **kwargs)
        self._configure_loading(timeout_ms)
