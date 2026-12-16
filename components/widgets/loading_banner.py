# -*- coding: utf-8 -*-
"""通用加载浮窗 LoadingBanner —— 置顶模态等待卡片（grill-me 十三问定案）。

形态仿 StartupBanner：独立无边框置顶卡片窗（400×220，圆角 16px + 1px 描边），
中央为「D-Star」矢量自绘动画（设计稿：蓝=进行中 / 橙=超时 / 红=失败 / 绿=成功），
33ms QTimer + QPainter 逐帧绘制，颜色全部走 tc() 主题色，深/浅主题热切换自动适配。

对外门面（线程安全，worker 线程可直接调）::

    from components.widgets.loading_banner import (
        show_loading, update_loading, touch_loading, close_loading, loading_block,
    )

    tid = show_loading("正在导出文稿…", sub="第 2 步：渲染 PDF", timeout=60)
    update_loading(tid, sub="第 3 步：写入文件")
    touch_loading(tid)                 # 进度回调重置超时计时（有进展不算卡死）
    close_loading(tid)                 # 成功：归零直接淡出
    close_loading(tid, failed=True, message="磁盘写入失败")   # 失败：转失败态

    with loading_block("正在保存…", sub=name, timeout=20):
        do_work()

行为约定（定案）:
  - 纯 ApplicationModal 阻断 + 吞 Esc；引用计数 + 文案栈（最后一个任务结束才关）；
  - show 时居中宿主窗口一次（默认 QApplication.activeWindow() 回退主窗），不跟随；
  - 超时/失败：立即解除模态 → 动画切超时/失败态 + 文字提示 → 停留 3s → 淡出；
  - 成功：不展示成功态，直接淡出；
  - 监视钩子：门面函数 / 状态切换 / 任务栈变化均记录。
"""

from __future__ import annotations

import math
import os
import re
import sys
import threading
import time
from contextlib import contextmanager

from PyQt5.QtCore import (
    QEasingCurve, QElapsedTimer, QObject, QPointF, QPropertyAnimation,
    QRectF, Qt, QThread, QTimer, pyqtSignal,
)
from PyQt5.QtGui import (
    QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF,
)
from PyQt5.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from components.resources.res_path import resolve_resource
from components.theme.theme_colors import refresh as refresh_theme_cache, tc

# ── 常量 ────────────────────────────────────────────────────────────────

CARD_WIDTH = 400
CARD_HEIGHT = 220
ICON_SIZE = 96
DEFAULT_TIMEOUT = 60.0          # 秒
TERMINAL_HOLD_MS = 3000         # 超时/失败态停留时长
FADE_OUT_MS = 260
FADE_IN_MS = 180

STATE_LOADING = "loading"
STATE_TIMEOUT = "timeout"
STATE_FAILED = "failed"
STATE_SUCCESS = "success"

# 各状态内容的入场/退场起始形变（scale, rotate°）
_STATE_ALT = {
    STATE_LOADING: (0.55, 60.0),
    STATE_TIMEOUT: (0.50, -38.0),
    STATE_FAILED: (0.50, 38.0),
    STATE_SUCCESS: (0.50, -28.0),
}

# ── 缓动（与设计稿 cubic-bezier 一一对应）──────────────────────────────

EASE = (0.25, 0.10, 0.25, 1.00)
EASE_INOUT = (0.45, 0.00, 0.55, 1.00)
EASE_OUT = (0.00, 0.00, 0.58, 1.00)
EASE_BACK = (0.34, 1.56, 0.64, 1.00)
EASE_ENTER = (0.22, 1.00, 0.36, 1.00)
EASE_STAR = (0.25, 0.80, 0.25, 1.00)
EASE_BURST = (0.16, 1.00, 0.30, 1.00)
EASE_FILL = (0.40, 0.00, 0.20, 1.00)


def _bezier(x: float, p1x: float, p1y: float, p2x: float, p2y: float) -> float:
    """三阶贝塞尔缓动求值：给定时间进度 x∈[0,1] 返回缓动值（y 可过冲 >1）。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lo, hi = 0.0, 1.0
    u = x
    for _ in range(22):
        u = (lo + hi) * 0.5
        bx = 3.0 * (1 - u) * (1 - u) * u * p1x + 3.0 * (1 - u) * u * u * p2x + u * u * u
        if bx < x:
            lo = u
        else:
            hi = u
    u = (lo + hi) * 0.5
    return 3.0 * (1 - u) * (1 - u) * u * p1y + 3.0 * (1 - u) * u * u * p2y + u * u * u


def _kf(x: float, frames):
    """关键帧线性插值。frames: [(t, value_or_tuple), ...]，t∈[0,1]。"""
    if x <= frames[0][0]:
        return frames[0][1]
    if x >= frames[-1][0]:
        return frames[-1][1]
    for (t0, v0), (t1, v1) in zip(frames, frames[1:]):
        if t0 <= x <= t1:
            k = (x - t0) / (t1 - t0) if t1 > t0 else 1.0
            if isinstance(v0, tuple):
                return tuple(a + (b - a) * k for a, b in zip(v0, v1))
            return v0 + (v1 - v0) * k
    return frames[-1][1]


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _lerp_color(a: QColor, b: QColor, k: float) -> QColor:
    k = _clamp(k)
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * k)),
        int(round(a.green() + (b.green() - a.green()) * k)),
        int(round(a.blue() + (b.blue() - a.blue()) * k)),
        int(round(a.alpha() + (b.alpha() - a.alpha()) * k)),
    )


def _with_alpha(color: QColor, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(_clamp(alpha))
    return c


# ── 监视钩子 ────────────────────────────────────────────────────────────

_MONITOR_TAGS = {"function_watch": "FUNC", "api_watch": "API", "variable_watch": "VAR"}


def _hook(kind: str, message: str, *, ok: bool = True) -> None:
    """监视钩子：调试台监视（启用时）+ stderr 兜底。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import (
            DebugMonitorManager,
        )
        mgr = DebugMonitorManager.instance()
        if mgr is not None and mgr.is_monitor_enabled(kind):
            if kind == "function_watch":
                mgr.log_function_call("loading_banner", message[:48], ok, message[:120])
            elif kind == "variable_watch":
                mgr.log_variable_change(__file__, 0, "loading_task_stack", message)
            elif kind == "api_watch":
                mgr.log_api_result("loading_banner", "CALL", 200 if ok else 500,
                                   request_summary=message[:120],
                                   response_summary="ok" if ok else "error")
    except Exception:
        pass
    try:
        tag = _MONITOR_TAGS.get(kind, "MON")
        ts = time.strftime("%H:%M:%S")
        sys.stderr.write(f"[{ts}] [INFO] [{tag}] [LoadingBanner] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


# ── 几何辅助 ────────────────────────────────────────────────────────────

def _star_path() -> QPainterPath:
    pts = [(120, 80), (131, 105), (158, 108), (137, 126), (143, 152),
           (120, 138), (97, 152), (103, 126), (82, 108), (109, 105)]
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    path.closeSubpath()
    return path


def _d_path() -> QPainterPath:
    path = QPainterPath()
    path.moveTo(57, 38)
    path.lineTo(114, 38)
    path.cubicTo(168, 38, 200, 72, 200, 120)
    path.cubicTo(200, 168, 168, 202, 114, 202)
    path.lineTo(57, 202)
    path.closeSubpath()
    return path


def _sparkle_path(cx: float, cy: float, r: float, inner: float = 0.26) -> QPainterPath:
    path = QPainterPath()
    for i in range(8):
        ang = math.radians(-90.0 + i * 45.0)
        ri = r if i % 2 == 0 else r * inner
        px = cx + ri * math.cos(ang)
        py = cy + ri * math.sin(ang)
        if i == 0:
            path.moveTo(px, py)
        else:
            path.lineTo(px, py)
    path.closeSubpath()
    return path


_STAR_PATH = _star_path()
_D_PATH = _d_path()


# ═══════════════════════════════════════════════════════════════════════
#  D-Star 矢量动画图标
# ═══════════════════════════════════════════════════════════════════════

class _DStarIcon(QWidget):
    """D-Star 自绘动画本体（100% QPainter，240×240 设计坐标系缩放进控件）。"""

    VB = 240.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(ICON_SIZE, ICON_SIZE)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._clock = QElapsedTimer()
        self._clock_started = False
        self._time_offset_ms = 0.0
        self._state = STATE_LOADING
        self._prev_state = None
        self._trans_start_ms = -1e9

        self._colors: dict[str, QColor] = {}
        self._d_color = QColor("#ffffff")
        self._yellow = QColor("#f9e2af")
        self._load_colors()

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    # ── 状态控制 ────────────────────────────────────────────────────

    def restart(self, fast: bool = False) -> None:
        """重新开始入场动画并进入 loading 态。

        fast=True（快进入场，主题切换等同步阻塞场景用）：时钟从入场完成态
        （ts≈1.5s：背景 / D 字形 / 五角星均已就位）起播，避免阻塞期间只看到
        透明或空卡片。
        """
        self._clock.start()
        self._clock_started = True
        self._time_offset_ms = 1500.0 if fast else 0.0
        self._state = STATE_LOADING
        self._prev_state = None
        self._trans_start_ms = -1e9
        self._timer.start()
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._prev_state = self._state
        self._state = state
        self._trans_start_ms = self._elapsed_ms()
        self.update()

    def _elapsed_ms(self) -> float:
        if not self._clock_started:
            return 0.0
        return float(self._clock.elapsed()) + self._time_offset_ms

    # ── 配色 ────────────────────────────────────────────────────────

    def _load_colors(self) -> None:
        self._colors = {
            STATE_LOADING: QColor(tc("accent_blue")),
            STATE_TIMEOUT: QColor(tc("accent_orange")),
            STATE_FAILED: QColor(tc("accent_red")),
            STATE_SUCCESS: QColor(tc("accent_green")),
        }
        self._d_color = QColor(tc("base"))
        self._yellow = QColor(tc("accent_yellow"))

    def refresh_colors(self) -> None:
        self._load_colors()
        self.update()

    # ── 显示事件 ────────────────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        if not self._timer.isActive() and self._clock_started:
            self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    # ── 绘制入口 ────────────────────────────────────────────────────

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.scale(self.width() / self.VB, self.height() / self.VB)

        t = self._elapsed_ms()
        ts = t / 1000.0
        tr = (t - self._trans_start_ms) / 1000.0 if self._trans_start_ms > -9000 else 99.0

        self._draw_background(p, ts, tr)
        self._draw_d_content(p, ts, tr)
        p.end()

    # ── 圆角背景 + 入场/呼吸 ─────────────────────────────────────────

    def _draw_background(self, p: QPainter, ts: float, tr: float) -> None:
        cur = self._colors[self._state]
        if self._prev_state and 0.0 <= tr < 0.68:
            prev_col = self._colors.get(self._prev_state, cur)
            bg = _lerp_color(prev_col, cur, _bezier(tr / 0.68, *EASE_FILL))
        else:
            bg = QColor(cur)

        if ts < 0.78:
            sc, rot, alpha = _kf(ts / 0.78, [
                (0.0, (0.62, -6.0, 0.0)),
                (0.55, (1.05, 1.6, 1.0)),
                (0.78, (0.98, -0.5, 1.0)),
                (1.0, (1.0, 0.0, 1.0)),
            ])
        else:
            sc, rot, alpha = 1.0, 0.0, 1.0

        if ts >= 1.4:
            ph = ((ts - 1.4) % 6.0) / 6.0
            loop_sc, loop_rot = _kf(ph, [
                (0.0, (1.0, 0.0)), (0.25, (1.018, 0.7)), (0.50, (1.036, 0.0)),
                (0.75, (1.018, -0.7)), (1.0, (1.0, 0.0)),
            ])
        else:
            loop_sc, loop_rot = 1.0, 0.0

        p.save()
        p.setOpacity(alpha)
        p.translate(120.0, 120.0)
        p.rotate(rot + loop_rot)
        p.scale(sc * loop_sc, sc * loop_sc)
        path = QPainterPath()
        path.addRoundedRect(QRectF(-120.0, -120.0, 240.0, 240.0), 54.0, 54.0)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawPath(path)
        p.restore()

    # ── D 字形 + 揭示裁剪 + 状态内容层 ──────────────────────────────

    def _draw_d_content(self, p: QPainter, ts: float, tr: float) -> None:
        rp = _bezier(_clamp((ts - 0.16) / 0.62), *EASE_ENTER)
        if rp <= 0.0:
            return

        clip = QPainterPath(_D_PATH)
        if rp < 1.0:
            reveal = QPainterPath()
            reveal.addRect(QRectF(57.0, 0.0, 143.0 * rp, 240.0))
            clip = clip.intersected(reveal)
        if clip.isEmpty():
            return

        # D 整体形变：状态切换挤压（0.56s）× 循环脉动（6s，1.4s 起）
        sx, sy = 1.0, 1.0
        if 0.0 <= tr < 0.56:
            sx, sy = _kf(tr / 0.56, [
                (0.0, (1.0, 1.0)), (0.35, (0.955, 1.035)),
                (0.70, (1.02, 0.985)), (1.0, (1.0, 1.0)),
            ])
        if ts >= 1.4:
            ph = ((ts - 1.4) % 6.0) / 6.0
            s = _kf(ph, [(0.0, 1.0), (0.25, 1.024), (0.50, 1.0),
                         (0.75, 1.018), (1.0, 1.0)])
            sx *= s
            sy *= s

        p.save()
        p.translate(118.0, 120.0)
        p.scale(sx, sy)
        p.translate(-118.0, -120.0)

        # 白色（主题 base 色）D 底形
        p.setClipPath(_D_PATH)
        p.setPen(Qt.NoPen)
        p.setBrush(self._d_color)
        p.drawPath(_D_PATH)
        p.setClipping(False)

        # 内容区裁剪 = D ∩ 揭示矩形
        p.setClipPath(clip)

        self._draw_layer(p, STATE_LOADING, ts, tr)
        self._draw_layer(p, STATE_TIMEOUT, ts, tr)
        self._draw_layer(p, STATE_FAILED, ts, tr)
        self._draw_layer(p, STATE_SUCCESS, ts, tr)

        self._draw_gloss(p, ts)
        self._draw_switch_flash(p, tr)

        p.restore()

    # ── 内容层转场包装 ───────────────────────────────────────────────

    def _draw_layer(self, p: QPainter, state: str, ts: float, tr: float) -> None:
        if state != self._state and state != self._prev_state:
            return

        alt_scale, alt_rot = _STATE_ALT[state]

        if state == self._state:
            if self._prev_state is not None and 0.0 <= tr < 0.80:
                dur_s = 0.65 if state == STATE_LOADING else 0.72
                dur_o = 0.55 if state == STATE_LOADING else 0.50
                delay_s = 0.0 if state == STATE_LOADING else 0.06
                delay_o = 0.0 if state == STATE_LOADING else 0.08
                ps = _bezier(_clamp((tr - delay_s) / dur_s), *EASE_BACK)
                po = _bezier(_clamp((tr - delay_o) / dur_o), *EASE)
                sc = alt_scale + (1.0 - alt_scale) * ps
                rot = alt_rot * (1.0 - ps)
                op = po if tr >= delay_o else 0.0
            else:
                sc, rot, op = 1.0, 0.0, 1.0
        else:
            if not (0.0 <= tr < 0.70):
                return
            pe = _bezier(_clamp(tr / 0.65), *EASE_BACK)
            po = _bezier(_clamp(tr / 0.55), *EASE)
            sc = 1.0 + (alt_scale - 1.0) * pe
            rot = alt_rot * pe
            op = 1.0 - po

        if op <= 0.001:
            return

        col = self._colors[state]
        p.save()
        p.setOpacity(p.opacity() * _clamp(op))
        if abs(sc - 1.0) > 1e-4 or abs(rot) > 1e-4:
            p.translate(120.0, 120.0)
            p.scale(sc, sc)
            p.rotate(rot)
            p.translate(-120.0, -120.0)

        if state == STATE_LOADING:
            self._draw_loading(p, ts, col)
        elif state == STATE_TIMEOUT:
            self._draw_timeout(p, ts, col)
        elif state == STATE_FAILED:
            self._draw_failed(p, ts, col)
        else:
            self._draw_success(p, ts, col)
        p.restore()

    # ── 进行中（normal）内容 ────────────────────────────────────────

    def _draw_loading(self, p: QPainter, ts: float, col: QColor) -> None:
        light = col.lighter(140)

        # 双层扩散波纹（3s，延迟 1.4 / 2.9）
        for delay in (1.4, 2.9):
            if ts < delay:
                continue
            ph = ((ts - delay) % 3.0) / 3.0
            sc = _kf(ph, [(0.0, 0.42), (1.0, 2.35)])
            op = _kf(ph, [(0.0, 0.0), (0.18, 0.55), (1.0, 0.0)])
            w = _kf(ph, [(0.0, 10.0), (0.18, 8.0), (1.0, 1.0)])
            pen = QPen(_with_alpha(col, op), w)
            pen.setCapStyle(Qt.RoundCap)
            p.save()
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(120.0, 120.0), 44.0 * sc, 44.0 * sc)
            p.restore()

        # 轨道星尘（6s 转一圈，1.4s 起）
        if ts >= 1.4:
            ph = ((ts - 1.4) % 6.0) / 6.0
            orbit_ang = 360.0 * _bezier(ph, *EASE_INOUT)
        else:
            orbit_ang = 0.0
        sparkles = (
            ("star", 178.0, 81.0, 9.0, 1.4),
            ("dot", 184.0, 158.0, 3.5, 1.9),
            ("star", 132.0, 196.5, 6.5, 2.4),
        )
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(orbit_ang)
        p.translate(-120.0, -120.0)
        for kind, cx, cy, r, delay in sparkles:
            if ts >= delay:
                ph = ((ts - delay) % 1.5) / 1.5
                ph = _bezier(ph, *EASE_INOUT)
            else:
                ph = 0.0
            op = _kf(ph, [(0.0, 0.15), (0.5, 1.0), (1.0, 0.15)])
            sc = _kf(ph, [(0.0, 0.7), (0.5, 1.22), (1.0, 0.7)])
            p.save()
            p.translate(cx, cy)
            p.scale(sc, sc)
            p.setPen(Qt.NoPen)
            p.setBrush(_with_alpha(light, op))
            if kind == "star":
                p.drawPath(_sparkle_path(0.0, 0.0, r))
            else:
                p.drawEllipse(QPointF(0.0, 0.0), r, r)
            p.restore()
        p.restore()

        # 中央五角星（入场 0.42s 起；循环自转 6s + 心跳 3s）
        if ts < 0.42:
            star_sc, star_rot, star_op = 0.0, -144.0, 0.0
        elif ts < 1.40:
            star_sc, star_rot, star_op = _kf((ts - 0.42) / 0.98, [
                (0.0, (0.0, -144.0, 0.0)),
                (0.55, (1.18, 14.0, 1.0)),
                (0.76, (0.93, -6.0, 1.0)),
                (0.90, (1.04, 2.5, 1.0)),
                (1.0, (1.0, 0.0, 1.0)),
            ])
        else:
            star_op = 1.0
            ph = ((ts - 1.4) % 6.0) / 6.0
            star_rot = 360.0 * _bezier(ph, *EASE_INOUT)
            bh = ((ts - 1.4) % 3.0) / 3.0
            star_sc = _kf(bh, [
                (0.0, 1.0), (0.28, 1.13), (0.48, 0.96), (0.68, 1.045),
                (0.84, 1.0), (1.0, 1.0),
            ])

        if star_op > 0.001 and star_sc > 1e-3:
            p.save()
            p.setOpacity(p.opacity() * _clamp(star_op))
            p.translate(120.0, 120.0)
            p.scale(star_sc, star_sc)
            p.rotate(star_rot)
            p.translate(-120.0, -120.0)
            pen = QPen(col, 10.0)
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(col)
            p.drawPath(_STAR_PATH)
            p.restore()

        # 入场星爆粒子（0.82 / 0.90 / 0.98 各 0.55s）
        bursts = (
            (0.82, -48.0, -42.0, 12.0, (255, 255, 255)),
            (0.90, 52.0, -30.0, 10.0, None),
            (0.98, 46.0, 48.0, 10.0, (255, 255, 255)),
        )
        for delay, tx, ty, radius, rgb in bursts:
            if ts < delay or ts > delay + 0.55:
                continue
            k = _clamp((ts - delay) / 0.55)
            ke = _bezier(k, *EASE_BURST)
            op, sc, ang, dist = _kf(k, [
                (0.0, (0.0, 0.0, 0.0, 0.0)),
                (0.4, (1.0, 1.15, 45.0, 1.0)),
                (1.0, (0.0, 0.0, 90.0, 1.35)),
            ])
            if op <= 0.001:
                continue
            fill = self._yellow if rgb is None else QColor(*rgb)
            cx = 120.0 + tx * dist
            cy = 120.0 + ty * dist
            p.save()
            p.setOpacity(p.opacity() * _clamp(op))
            p.translate(cx, cy)
            p.rotate(ang)
            p.scale(sc, sc)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawPath(_sparkle_path(0.0, 0.0, radius))
            p.restore()

    # ── 超时态内容 ──────────────────────────────────────────────────

    def _draw_timeout(self, p: QPainter, ts: float, col: QColor) -> None:
        deep = col.darker(115)
        light = col.lighter(140)
        p.save()
        breathe = 1.0 + 0.035 * _kf((ts % 3.0) / 3.0, [(0.0, 0.0), (0.5, 1.0), (1.0, 0.0)])
        p.translate(120.0, 120.0)
        p.scale(breathe, breathe)
        p.translate(-120.0, -120.0)

        # 外环（3.4s 顺转）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(360.0 * ((ts / 3.4) % 1.0))
        pen = QPen(deep, 7.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([196.0 / 7.0, 68.0 / 7.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 42.0, 42.0)
        p.restore()

        # 内环（5.2s 逆转）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(-360.0 * ((ts / 5.2) % 1.0))
        pen = QPen(light, 4.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([5.0 / 4.0, 9.0 / 4.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 30.0, 30.0)
        p.restore()

        # 感叹号（2.2s 脉动）
        ph = (ts % 2.2) / 2.2
        esc = _kf(ph, [(0.0, 1.0), (0.35, 1.08), (0.60, 0.97), (1.0, 1.0)])
        p.save()
        p.translate(120.0, 120.0)
        p.scale(esc, esc)
        p.translate(-120.0, -120.0)
        p.setPen(Qt.NoPen)
        p.setBrush(deep)
        p.drawRoundedRect(QRectF(115.0, 99.0, 10.0, 29.0), 5.0, 5.0)
        p.drawEllipse(QPointF(120.0, 140.0), 6.0, 6.0)
        p.restore()

        p.restore()

    # ── 失败态内容 ──────────────────────────────────────────────────

    def _draw_failed(self, p: QPainter, ts: float, col: QColor) -> None:
        deep = col.darker(115)
        light = col.lighter(140)
        p.save()
        breathe = 1.0 + 0.035 * _kf((ts % 3.0) / 3.0, [(0.0, 0.0), (0.5, 1.0), (1.0, 0.0)])
        p.translate(120.0, 120.0)
        p.scale(breathe, breathe)
        p.translate(-120.0, -120.0)

        # 外环（4s 顺转，四段虚线）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(360.0 * ((ts / 4.0) % 1.0))
        pen = QPen(deep, 7.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([62.0 / 7.0, 36.0 / 7.0, 24.0 / 7.0, 36.0 / 7.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 42.0, 42.0)
        p.restore()

        # 内环（5.5s 逆转）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(-360.0 * ((ts / 5.5) % 1.0))
        pen = QPen(light, 4.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([4.0 / 4.0, 10.0 / 4.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 29.0, 29.0)
        p.restore()

        # 叉号（2.2s 抖动脉动）
        ph = (ts % 2.2) / 2.2
        sc, rot = _kf(ph, [
            (0.0, (1.0, 0.0)), (0.25, (1.09, 2.0)), (0.50, (0.96, -1.5)),
            (0.72, (1.04, 1.0)), (1.0, (1.0, 0.0)),
        ])
        p.save()
        p.translate(120.0, 120.0)
        p.scale(sc, sc)
        p.rotate(rot)
        p.translate(-120.0, -120.0)
        pen = QPen(deep, 12.0)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(103.0, 103.0), QPointF(137.0, 137.0))
        p.drawLine(QPointF(137.0, 103.0), QPointF(103.0, 137.0))
        p.restore()

        # 粒子（1.5s 闪烁）
        self._draw_particles(p, ts, light, period=1.5, p1_rot=45.0, p3_rot=30.0,
                             p1_size=7.0, p3_size=6.0, offsets=(0.0, 0.5, 1.0),
                             scale_hi=1.25, base_alpha=0.15)

        p.restore()

    # ── 成功态内容 ──────────────────────────────────────────────────

    def _draw_success(self, p: QPainter, ts: float, col: QColor) -> None:
        deep = col.darker(115)
        light = col.lighter(140)
        p.save()
        breathe = 1.0 + 0.035 * _kf((ts % 3.0) / 3.0, [(0.0, 0.0), (0.5, 1.0), (1.0, 0.0)])
        p.translate(120.0, 120.0)
        p.scale(breathe, breathe)
        p.translate(-120.0, -120.0)

        # 外环（3.2s 顺转）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(360.0 * ((ts / 3.2) % 1.0))
        pen = QPen(deep, 7.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([214.0 / 7.0, 50.0 / 7.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 42.0, 42.0)
        p.restore()

        # 内环（5s 逆转）
        p.save()
        p.translate(120.0, 120.0)
        p.rotate(-360.0 * ((ts / 5.0) % 1.0))
        pen = QPen(light, 4.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setDashPattern([5.0 / 4.0, 9.0 / 4.0])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 29.0, 29.0)
        p.restore()

        # 对勾（2.2s 轻弹）
        ph = (ts % 2.2) / 2.2
        sc, rot = _kf(ph, [
            (0.0, (1.0, 0.0)), (0.28, (1.10, -2.0)), (0.52, (0.97, 1.0)),
            (0.72, (1.04, -0.5)), (1.0, (1.0, 0.0)),
        ])
        p.save()
        p.translate(120.0, 120.0)
        p.scale(sc, sc)
        p.rotate(rot)
        p.translate(-120.0, -120.0)
        pen = QPen(deep, 12.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(97.0, 121.0)
        path.lineTo(114.0, 138.0)
        path.lineTo(146.0, 102.0)
        p.drawPath(path)
        p.restore()

        # 粒子（1.6s 闪烁）
        self._draw_particles(p, ts, light, period=1.6, p1_rot=0.0, p3_rot=45.0,
                             p1_size=8.0, p3_size=6.0, offsets=(0.0, 0.55, 1.1),
                             scale_hi=1.22, base_alpha=0.18)

        p.restore()

    # ── 粒子通用绘制（失败/成功共用三颗：四角星 + 圆点 + 圆角方块）──────

    def _draw_particles(self, p: QPainter, ts: float, color: QColor, *,
                        period: float, p1_rot: float, p3_rot: float,
                        p1_size: float, p3_size: float, offsets: tuple,
                        scale_hi: float, base_alpha: float) -> None:
        specs = (
            ("star", 173.0, 83.0, p1_size, p1_rot, offsets[0]),
            ("dot", 176.0, 154.0, 4.0, 0.0, offsets[1]),
            ("rect", 134.0, 187.0, p3_size, p3_rot, offsets[2]),
        )
        for kind, cx, cy, size, rot, off in specs:
            ph = ((ts + off) % period) / period
            op = _kf(ph, [(0.0, base_alpha), (0.5, 1.0), (1.0, base_alpha)])
            sc = _kf(ph, [(0.0, 0.7), (0.5, scale_hi), (1.0, 0.7)])
            p.save()
            p.translate(cx, cy)
            p.rotate(rot)
            p.scale(sc, sc)
            p.setPen(Qt.NoPen)
            p.setBrush(_with_alpha(color, op))
            if kind == "star":
                p.drawPath(_sparkle_path(0.0, 0.0, size))
            elif kind == "dot":
                p.drawEllipse(QPointF(0.0, 0.0), size, size)
            else:
                half = size * 0.5
                p.drawRoundedRect(QRectF(-half, -half, size, size), size * 0.25, size * 0.25)
            p.restore()

    # ── 公共高光扫过（6s 一次，1.4s 起）──────────────────────────────

    def _draw_gloss(self, p: QPainter, ts: float) -> None:
        if ts < 1.4:
            return
        ph = ((ts - 1.4) % 6.0) / 6.0
        if ph > 0.46:
            return
        op = _kf(ph, [(0.0, 0.0), (0.12, 0.0), (0.18, 0.5), (0.46, 0.0), (1.0, 0.0)])
        if op <= 0.001:
            return
        tx, ty = _kf(ph, [(0.0, (-150.0, -60.0)), (0.46, (170.0, 60.0)),
                          (1.0, (170.0, 60.0))])
        grad = QLinearGradient(18.0, 0.0, 72.0, 0.0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        grad.setColorAt(0.5, QColor(255, 255, 255, 190))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.save()
        p.setOpacity(p.opacity() * _clamp(op))
        p.translate(tx, ty)
        p.translate(45.0, 120.0)
        p.rotate(24.0)
        p.translate(-45.0, -120.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(18.0, 10.0, 54.0, 220.0), 22.0, 22.0)
        p.restore()

    # ── 状态切换闪光环（0.68s 一次）─────────────────────────────────

    def _draw_switch_flash(self, p: QPainter, tr: float) -> None:
        if not (0.0 <= tr < 0.68):
            return
        k = _clamp(tr / 0.68)
        ke = _bezier(k, *EASE_OUT)
        sc = 0.2 + 3.0 * ke
        w = 12.0 - 11.0 * ke
        op = _kf(k, [(0.0, 0.0), (0.30, 0.9), (1.0, 0.0)])
        if op <= 0.001:
            return
        p.save()
        p.setOpacity(p.opacity() * _clamp(op))
        p.translate(120.0, 120.0)
        p.scale(sc, sc)
        pen = QPen(QColor(255, 255, 255), w)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0.0, 0.0), 20.0, 20.0)
        p.restore()


# ═══════════════════════════════════════════════════════════════════════
#  浮窗卡片窗口
# ═══════════════════════════════════════════════════════════════════════

def _render_qss() -> str:
    """渲染 loading_banner.qss 模板（@key@ → 当前主题色）。"""
    path = resolve_resource("style/qss_templates/loading_banner.qss")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        # 模板缺失时退化为内联样式（仍走 tc()，不硬编码）
        return (
            "#loadingBannerCard { background-color: %s; border: 1px solid %s; border-radius: 16px; }\n"
            "#loadingBannerTitle { color: %s; background-color: transparent; border: none; "
            "font-family: \"HarmonyOS Sans SC\"; font-size: 13pt; font-weight: 600; }\n"
            "#loadingBannerSub { color: %s; background-color: transparent; border: none; "
            "font-family: \"HarmonyOS Sans SC\"; font-size: 11pt; }\n"
            % (tc("surface"), tc("border"), tc("text"), tc("subtext"))
        )
    return re.sub(r"@(\w+)@", lambda m: tc(m.group(1)), text)


class LoadingBanner(QWidget):
    """置顶模态加载浮窗（模块门面 _Controller 持有单例）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("loadingBanner")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowModality(Qt.ApplicationModal)
        self.setFixedSize(CARD_WIDTH, CARD_HEIGHT)
        self.setWindowOpacity(0.0)

        self._terminal = False
        self._closing = False
        self._fade = None

        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._on_hold_elapsed)

        self._build_ui()
        self._apply_style()

    # ── UI ──────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        card = QFrame(self)
        card.setObjectName("loadingBannerCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setGeometry(0, 0, CARD_WIDTH, CARD_HEIGHT)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(28, 26, 28, 24)
        lay.setSpacing(0)

        self._icon = _DStarIcon(card)
        lay.addWidget(self._icon, 0, Qt.AlignHCenter)
        lay.addSpacing(16)

        self._title = QLabel(card)
        self._title.setObjectName("loadingBannerTitle")
        self._title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._title)
        lay.addSpacing(8)

        self._sub = QLabel(card)
        self._sub.setObjectName("loadingBannerSub")
        self._sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._sub)

        self._card = card

    def _apply_style(self) -> None:
        self.setStyleSheet(_render_qss())

    def reload_theme(self) -> None:
        """主题热切换后重取颜色并重刷样式。"""
        self._apply_style()
        self._icon.refresh_colors()
        key = {
            STATE_LOADING: "text", STATE_TIMEOUT: "accent_orange",
            STATE_FAILED: "accent_red", STATE_SUCCESS: "accent_green",
        }.get(self._icon._state, "text")
        self._set_title_color(key)

    def _set_title_color(self, color_key: str) -> None:
        self._title.setStyleSheet(f"color: {tc(color_key)}; background-color: transparent;")

    # ── 状态查询 ────────────────────────────────────────────────────

    def is_terminal(self) -> bool:
        return self._terminal

    def is_closing(self) -> bool:
        return self._closing

    # ── 内容与生命周期 ──────────────────────────────────────────────

    def set_content(self, text: str, sub: str = "") -> None:
        self._title.setText(text or "")
        self._sub.setText(sub or "")
        self._sub.setVisible(bool(sub))

    def start_task(self, host, text: str, sub: str = "", fast: bool = False) -> None:
        """首次展示任务（或终态被打断后重启）。

        fast=True：跳过淡入与入场动画（时钟从完成态起播）、窗口立即不透明，
        并在返回前 processEvents 刷出首帧——供同步阻塞调用方（主题切换）
        在阻塞前先把卡片画到屏幕上。
        """
        self._hold_timer.stop()
        if self._fade is not None:
            try:
                self._fade.stop()
            except Exception:
                pass
            self._fade = None
        self._terminal = False
        self._closing = False
        self._icon.set_state(STATE_LOADING)
        self._icon.restart(fast=fast)
        self._set_title_color("text")
        self.set_content(text, sub)
        self.setWindowModality(Qt.ApplicationModal)
        self._center_on(host)
        if fast:
            self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        if fast:
            app = QApplication.instance()
            if app is not None:
                app.processEvents()
        else:
            self._animate_opacity(1.0, FADE_IN_MS, QEasingCurve.OutCubic)

    def play_terminal(self, state: str, title: str, message: str = "",
                      hold_ms: int = TERMINAL_HOLD_MS) -> None:
        """进入超时/失败终态：解除模态 → 动画转态 → 停留 → 淡出。"""
        if self._closing:
            return
        self._terminal = True
        self.setWindowModality(Qt.NonModal)
        self._icon.set_state(state)
        self._title.setText(title)
        self._set_title_color("accent_orange" if state == STATE_TIMEOUT else "accent_red")
        self._sub.setText(message or "")
        self._sub.setVisible(bool(message))
        self._hold_timer.start(int(hold_ms))

    def finish_success(self, callback=None) -> None:
        """成功收尾：直接淡出关闭。"""
        if self._closing:
            return
        self._terminal = False
        self._closing = True
        self._fade_out(callback)

    def force_hide(self) -> None:
        """应用退出等场景：无条件立刻隐藏。"""
        self._hold_timer.stop()
        if self._fade is not None:
            try:
                self._fade.stop()
            except Exception:
                pass
            self._fade = None
        self._closing = False
        self._terminal = False
        self.hide()
        self.setWindowModality(Qt.NonModal)
        self._icon.stop()

    def _on_hold_elapsed(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._fade_out(None)

    # ── 淡入淡出 ────────────────────────────────────────────────────

    def _animate_opacity(self, end: float, duration: int, curve) -> None:
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(duration)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(end)
        anim.setEasingCurve(curve)
        self._fade = anim
        anim.start(QPropertyAnimation.DeleteWhenStopped)

    def _fade_out(self, callback) -> None:
        self._hold_timer.stop()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(FADE_OUT_MS)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.InQuad)
        anim.finished.connect(lambda cb=callback: self._on_faded(cb))
        self._fade = anim
        anim.start(QPropertyAnimation.DeleteWhenStopped)

    def _on_faded(self, callback=None) -> None:
        self.hide()
        self.setWindowModality(Qt.NonModal)
        self._icon.stop()
        self._closing = False
        self._terminal = False
        self.setWindowOpacity(0.0)
        self._fade = None
        if callback is not None:
            try:
                callback()
            except Exception:
                pass

    # ── 定位 ────────────────────────────────────────────────────────

    def _center_on(self, host) -> None:
        target = host if host is not None else QApplication.activeWindow()
        if target is not None and target is not self:
            try:
                center = target.frameGeometry().center()
                x = center.x() - CARD_WIDTH // 2
                y = center.y() - CARD_HEIGHT // 2
            except Exception:
                return
        else:
            screen = QApplication.primaryScreen()
            if screen is None:
                return
            geo = screen.availableGeometry()
            x = geo.center().x() - CARD_WIDTH // 2
            y = geo.center().y() - CARD_HEIGHT // 2
        # 限制在屏幕可用区域内
        screen = QApplication.screenAt(QPointF(x + CARD_WIDTH / 2, y + CARD_HEIGHT / 2).toPoint()) \
            or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left(), min(x, avail.right() - CARD_WIDTH))
            y = max(avail.top(), min(y, avail.bottom() - CARD_HEIGHT))
        self.move(x, y)

    def reposition(self, host=None) -> None:
        """程序性移动宿主后手动重定位（定案 7 兜底接口）。"""
        if self.isVisible():
            self._center_on(host)

    # ── 事件拦截 ────────────────────────────────────────────────────

    def keyPressEvent(self, event):
        # 纯模态：吞掉 Esc / Enter 等所有按键
        event.accept()

    def closeEvent(self, event):
        # 加载进行中拒绝一切关闭（含 Alt+F4）；终态/淡出中放行
        if not self._terminal and not self._closing:
            event.ignore()
            return
        event.accept()
        self.force_hide()

    def hideEvent(self, event):
        self._hold_timer.stop()
        super().hideEvent(event)


# ═══════════════════════════════════════════════════════════════════════
#  控制器（引用计数 + 文案栈 + 超时）
# ═══════════════════════════════════════════════════════════════════════

class _Task:
    __slots__ = ("task_id", "text", "sub", "timeout", "host", "fast", "timer")

    def __init__(self, task_id: int, text: str, sub: str, timeout: float, host, fast: bool = False):
        self.task_id = task_id
        self.text = text
        self.sub = sub
        self.timeout = timeout
        self.host = host
        self.fast = fast
        self.timer = None


class _Controller(QObject):
    """任务栈控制器（主线程）。线程安全门面经 _Relay 排队进入这里。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._banner: LoadingBanner | None = None
        self._stack: list[_Task] = []

    # ── 内部工具 ────────────────────────────────────────────────────

    def _ensure_banner(self) -> LoadingBanner:
        if self._banner is None:
            self._banner = LoadingBanner()
        return self._banner

    def _find(self, task_id: int) -> _Task | None:
        for t in self._stack:
            if t.task_id == task_id:
                return t
        return None

    def _cancel_timer(self, task: _Task) -> None:
        if task.timer is not None:
            try:
                task.timer.stop()
            except Exception:
                pass
            task.timer = None

    def _cancel_all_timers(self) -> None:
        for t in self._stack:
            self._cancel_timer(t)

    def _stack_state_text(self) -> str:
        return f"stack={len(self._stack)} top={self._stack[-1].task_id if self._stack else None}"

    # ── 槽（主线程）──────────────────────────────────────────────────

    def handle_show(self, task_id, text, sub, timeout, host, fast=False) -> None:
        task = _Task(task_id, text, sub, float(timeout or 0.0), host, bool(fast))
        b = self._banner
        active = (b is not None and b.isVisible()
                  and not b.is_terminal() and not b.is_closing())
        try:
            if not active:
                # 首次展示或终态/淡出中中断：清空旧栈重新开始
                self._cancel_all_timers()
                self._stack = [task]
                b = self._ensure_banner()
                b.start_task(host, text, sub, fast=bool(fast))
                _hook("variable_watch", f"task push(reset) id={task_id} {self._stack_state_text()}")
            else:
                self._stack.append(task)
                b.set_content(text, sub)
                _hook("variable_watch", f"task push id={task_id} {self._stack_state_text()}")
        except Exception as e:
            _hook("function_watch", f"handle_show 异常: {e}", ok=False)
            sys.stderr.write(f"[LoadingBanner] 展示失败: {e}\n")
            return
        self._arm_timer(task)

    def _arm_timer(self, task: _Task) -> None:
        if task.timeout <= 0:
            return
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda t=task: self._on_task_timeout(t))
        timer.start(int(task.timeout * 1000))
        task.timer = timer

    def _on_task_timeout(self, task: _Task) -> None:
        if task not in self._stack:
            return
        if not self._stack or self._stack[-1] is not task:
            # 非当前显示任务超时：静默移出栈
            self._stack.remove(task)
            self._cancel_timer(task)
            _hook("variable_watch", f"task timeout(silent) id={task.task_id} {self._stack_state_text()}")
            if not self._stack and self._banner is not None and not self._banner.is_terminal():
                self._banner.finish_success()
            return
        _hook("api_watch", f"timeout id={task.task_id} text={task.text!r}")
        self._cancel_all_timers()
        self._stack.clear()
        b = self._banner
        if b is not None:
            b.play_terminal(STATE_TIMEOUT, "操作超时", "已停止等待，可继续操作")

    def handle_update(self, task_id, text, sub) -> None:
        task = self._find(task_id)
        if task is None:
            return
        if text is not None:
            task.text = str(text)
        if sub is not None:
            task.sub = str(sub)
        b = self._banner
        if (b is not None and self._stack and self._stack[-1] is task
                and b.isVisible() and not b.is_terminal()):
            b.set_content(task.text, task.sub)
        _hook("variable_watch", f"task update id={task_id} text={task.text!r} sub={task.sub!r}")

    def handle_touch(self, task_id) -> None:
        task = self._find(task_id)
        if task is None:
            return
        if task.timer is not None and task.timeout > 0:
            task.timer.start(int(task.timeout * 1000))
            _hook("function_watch", f"touch id={task_id} reset timeout={task.timeout}s")

    def handle_close(self, task_id, failed, message) -> None:
        task = self._find(task_id)
        if task is None:
            # 已被超时终态清栈 / 未知 id：忽略
            return
        self._cancel_timer(task)
        b = self._banner
        if b is None:
            self._stack.remove(task)
            return
        is_top = bool(self._stack) and self._stack[-1] is task
        if failed:
            _hook("api_watch", f"failed id={task_id} message={message!r}", ok=False)
            if is_top:
                self._cancel_all_timers()
                self._stack.clear()
                b.play_terminal(STATE_FAILED, "操作失败",
                                str(message) if message else "操作未完成，请稍后重试")
            else:
                self._stack.remove(task)
            _hook("variable_watch", f"task close(failed) id={task_id} {self._stack_state_text()}")
            return

        self._stack.remove(task)
        _hook("variable_watch", f"task close id={task_id} {self._stack_state_text()}")
        if not self._stack:
            if not b.is_terminal() and not b.is_closing():
                b.finish_success()
        else:
            top = self._stack[-1]
            if not b.is_terminal() and not b.is_closing():
                b.set_content(top.text, top.sub)

    def handle_shutdown(self) -> None:
        self._cancel_all_timers()
        self._stack.clear()
        if self._banner is not None:
            try:
                self._banner.force_hide()
            except RuntimeError:
                self._banner = None
        _hook("function_watch", "shutdown_loading")


class _Relay(QObject):
    """跨线程中继：worker 线程 emit → 排队到主线程 _Controller 槽。"""

    show_req = pyqtSignal(object, object, object, object, object, object)
    update_req = pyqtSignal(object, object, object)
    close_req = pyqtSignal(object, bool, object)
    touch_req = pyqtSignal(object)
    shutdown_req = pyqtSignal()


_ctrl: _Controller | None = None
_relay: _Relay | None = None
_build_lock = threading.Lock()
_id_lock = threading.Lock()
_id_seq = 0


def _is_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


def _ensure_built():
    global _ctrl, _relay
    if _ctrl is not None and _relay is not None:
        return _ctrl, _relay
    with _build_lock:
        if _ctrl is not None and _relay is not None:
            return _ctrl, _relay
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("LoadingBanner 需要先创建 QApplication")
        ctrl = _Controller()
        relay = _Relay()
        if not _is_main_thread():
            # 极端情况：首次调用来自后台线程 → 把对象亲和性移到主线程
            ctrl.moveToThread(app.thread())
            relay.moveToThread(app.thread())
        relay.show_req.connect(ctrl.handle_show, Qt.QueuedConnection)
        relay.update_req.connect(ctrl.handle_update, Qt.QueuedConnection)
        relay.close_req.connect(ctrl.handle_close, Qt.QueuedConnection)
        relay.touch_req.connect(ctrl.handle_touch, Qt.QueuedConnection)
        relay.shutdown_req.connect(ctrl.handle_shutdown, Qt.QueuedConnection)
        _ctrl, _relay = ctrl, relay
    return _ctrl, _relay


def _new_task_id() -> int:
    global _id_seq
    with _id_lock:
        _id_seq += 1
        return _id_seq


# ═══════════════════════════════════════════════════════════════════════
#  模块级门面 API
# ═══════════════════════════════════════════════════════════════════════

def show_loading(text: str = "正在处理…", sub: str = "", timeout: float = DEFAULT_TIMEOUT,
                 host=None, fast: bool = False) -> int:
    """显示（或叠加到已有浮窗）一个加载任务，返回任务 id。

    线程安全：worker 线程可直接调用（自动排队到主线程执行）。
    timeout: 秒；<=0 表示不设超时。host: 居中宿主窗口，缺省取当前活动窗口。
    fast: 快进入场——跳过淡入与入场动画（时钟从入场完成态起播）、窗口立即
          不透明并刷出首帧；供同步阻塞主线程的调用方（如主题切换）在阻塞前
          先把卡片显示出来。
    """
    tid = _new_task_id()
    _hook("api_watch", f"show_loading id={tid} text={text!r} sub={sub!r} timeout={timeout} fast={fast}")
    try:
        ctrl, relay = _ensure_built()
        if _is_main_thread():
            ctrl.handle_show(tid, text, sub, timeout, host, fast)
        else:
            relay.show_req.emit(tid, text, sub, timeout, host, fast)
    except RuntimeError as e:
        sys.stderr.write(f"[LoadingBanner] show_loading 失败: {e}\n")
    return tid


def update_loading(task_id: int, text: str | None = None, sub: str | None = None) -> None:
    """更新任务文案（text / sub 传 None 表示不改该项）。"""
    _hook("api_watch", f"update_loading id={task_id}")
    try:
        ctrl, relay = _ensure_built()
        if _is_main_thread():
            ctrl.handle_update(task_id, text, sub)
        else:
            relay.update_req.emit(task_id, text, sub)
    except RuntimeError as e:
        sys.stderr.write(f"[LoadingBanner] update_loading 失败: {e}\n")


def touch_loading(task_id: int) -> None:
    """进度回调重置该任务的超时计时（有进展就不算卡死）。"""
    try:
        ctrl, relay = _ensure_built()
        if _is_main_thread():
            ctrl.handle_touch(task_id)
        else:
            relay.touch_req.emit(task_id)
    except RuntimeError as e:
        sys.stderr.write(f"[LoadingBanner] touch_loading 失败: {e}\n")


def close_loading(task_id: int, failed: bool = False, message: str = "") -> None:
    """结束任务。failed=True 时进入失败终态并展示 message。"""
    _hook("api_watch", f"close_loading id={task_id} failed={failed} message={message!r}",
          ok=not failed)
    try:
        ctrl, relay = _ensure_built()
        if _is_main_thread():
            ctrl.handle_close(task_id, failed, message)
        else:
            relay.close_req.emit(task_id, failed, message)
    except RuntimeError as e:
        sys.stderr.write(f"[LoadingBanner] close_loading 失败: {e}\n")


def shutdown_loading() -> None:
    """主窗口退出清理：强制关闭浮窗并清空任务栈（closeEvent 中调用）。"""
    if _ctrl is None:
        return
    if _is_main_thread():
        _ctrl.handle_shutdown()
    elif _relay is not None:
        _relay.shutdown_req.emit()


def refresh_loading_theme() -> None:
    """主题热切换后刷新浮窗配色（config_manager.switch_theme 调用）。"""
    refresh_theme_cache()
    if _ctrl is None or _ctrl._banner is None:
        return
    try:
        _ctrl._banner.reload_theme()
    except RuntimeError:
        _ctrl._banner = None


@contextmanager
def loading_block(text: str = "正在处理…", sub: str = "", timeout: float = DEFAULT_TIMEOUT,
                  host=None, fast: bool = False):
    """上下文管理器糖：进入 show，正常退出 close，异常转失败终态后继续抛出。"""
    tid = show_loading(text, sub=sub, timeout=timeout, host=host, fast=fast)
    try:
        yield tid
    except BaseException as e:
        close_loading(tid, failed=True, message=str(e) or "操作异常")
        raise
    else:
        close_loading(tid)
