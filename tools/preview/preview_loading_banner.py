"""LoadingBanner 可视化预览 / 截图工具。

用法:
    python -X utf8 tools/preview/preview_loading_banner.py           # 实时演示（循环四态）
    python -X utf8 tools/preview/preview_loading_banner.py --smoke   # 实时演示 6 秒后自动退出
    python -X utf8 tools/preview/preview_loading_banner.py --shots   # 离屏渲染帧表 PNG（无窗口）
    python -X utf8 tools/preview/preview_loading_banner.py --shots --out D:/tmp/lb.png

--shots 输出内容（默认写到系统临时目录 loading_banner_shots.png）：
    上半：四态 × 6 个时间点的 96px 图标帧（含转场）
    下半：四张 400×220 卡片整体截图（进行中 / 超时 / 失败 / 成功，2×2 排布）
    卡片用 WA_DontShowOnScreen 离屏抓图，不弹真实窗口；若环境为 QT_QPA_PLATFORM=offscreen，
    文字可能不渲染（平台字体限制，非组件问题）。
"""

TOOL_META = {
    "cmd": "lbshot",
    "desc": "LoadingBanner 可视化预览/截图",
    "timeout": 120,
}

import argparse
import os
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
_COMPONENTS_DIR = os.path.join(PROJECT_ROOT, "components")
if os.path.isdir(_COMPONENTS_DIR) and _COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _COMPONENTS_DIR)


def _make_app(offscreen: bool):
    if offscreen:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    # 与应用启动一致：加载 HarmonyOS Sans SC 并设为全局默认字体，
    # 否则预览/截图会落到系统回退字体（不符合项目字体规范）
    try:
        from components.theme.app_font import apply_global_font
        apply_global_font(app)
    except Exception as e:
        print(f"[warn] 全局字体加载失败（不影响运行）: {e}")
    return app


# ── 离屏截图 ─────────────────────────────────────────────────────────

def run_shots(out_path: str) -> int:
    # 不强制 offscreen：真实平台 + WA_DontShowOnScreen 才能把中文文字抓进截图
    app = _make_app(offscreen=False)
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QColor, QPainter, QPixmap
    from components.widgets.loading_banner import (
        CARD_HEIGHT, CARD_WIDTH, ICON_SIZE, STATE_FAILED, STATE_LOADING,
        STATE_SUCCESS, STATE_TIMEOUT, LoadingBanner, _DStarIcon,
    )

    # 帧表：四态 × 6 帧
    frame_times = (0.3, 0.6, 1.0, 1.6, 2.2, 3.1)
    states = [
        ("loading", STATE_LOADING),
        ("timeout", STATE_TIMEOUT),
        ("failed", STATE_FAILED),
        ("success", STATE_SUCCESS),
    ]
    cols, rows = len(frame_times), len(states)
    pad = 8
    sheet_w = max(cols * ICON_SIZE, 2 * CARD_WIDTH + 3 * pad)
    sheet_h = rows * ICON_SIZE + 12 + 2 * (CARD_HEIGHT + pad) + pad
    sheet = QPixmap(sheet_w, sheet_h)
    sheet.fill(QColor("#1E2025"))
    p = QPainter(sheet)

    for r, (_name, state) in enumerate(states):
        for c, t in enumerate(frame_times):
            icon = _DStarIcon()
            icon._elapsed_ms = lambda t=t: t * 1000.0
            icon._state = STATE_LOADING
            icon._prev_state = None
            icon._trans_start_ms = -1e9
            if state != STATE_LOADING:
                icon._prev_state = STATE_LOADING
                icon._state = state
                icon._trans_start_ms = 0.0
            pm = QPixmap(ICON_SIZE, ICON_SIZE)
            pm.fill(QColor(0, 0, 0, 0))
            icon.render(pm)
            p.drawPixmap(c * ICON_SIZE, r * ICON_SIZE, pm)

    # 卡片整体截图（四态，2×2）：稳定态（动画时钟固定在 4s，转场已完成）
    banner = LoadingBanner()
    banner.setAttribute(Qt.WA_DontShowOnScreen, True)
    y_cards = rows * ICON_SIZE + 12
    cards = [
        (STATE_LOADING, "text", "正在导出文稿…", "第 2 步：渲染 PDF"),
        (STATE_TIMEOUT, "accent_orange", "操作超时", "已停止等待，可继续操作"),
        (STATE_FAILED, "accent_red", "操作失败", "磁盘写入失败"),
        (STATE_SUCCESS, "accent_green", "操作成功", "已保存"),
    ]
    for i, (state, color_key, title, sub) in enumerate(cards):
        banner.force_hide()
        banner._terminal = True
        banner.setWindowModality(Qt.NonModal)
        banner._icon._clock.start()
        banner._icon._elapsed_ms = lambda: 4000.0
        banner._icon._state = state
        banner._icon._prev_state = None
        banner._icon._trans_start_ms = -1e9
        banner._icon.set_state(state)
        banner._set_title_color(color_key)
        banner.set_content(title, sub)
        banner.setWindowOpacity(1.0)
        banner.show()
        app.processEvents()
        banner._icon.update()
        app.processEvents()
        shot = banner.grab()
        x = pad + (i % 2) * (CARD_WIDTH + pad)
        y = y_cards + (i // 2) * (CARD_HEIGHT + pad)
        p.drawPixmap(x, y, shot)
        banner.force_hide()

    p.end()
    sheet.save(out_path)
    print(f"已保存截图帧表: {out_path}")
    return 0


# ── 实时演示 ─────────────────────────────────────────────────────────

def run_live(smoke: bool) -> int:
    app = _make_app(offscreen=False)
    from PyQt5.QtCore import QTimer
    import components.widgets.loading_banner as lb
    from components.widgets.loading_banner import STATE_SUCCESS

    timers = []

    def at(ms, fn):
        t = QTimer()
        t.setSingleShot(True)
        t.timeout.connect(fn)
        t.start(ms)
        timers.append(t)

    # 阶段 1：进行中 → 2.2s 超时终态（停留 3s → 淡出）
    at(200, lambda: lb.show_loading("正在导出文稿…", sub="第 2 步：渲染 PDF", timeout=2.2))

    # 阶段 2：失败终态
    def stage_fail():
        tid = lb.show_loading("正在处理资料池总结…", sub="文件 2/5", timeout=0)
        at(1500, lambda: lb.close_loading(tid, failed=True, message="API 请求超时"))

    at(6400, stage_fail)

    # 阶段 3：成功直接淡出
    def stage_success():
        tid = lb.show_loading("正在保存文档…", sub="demo.stardebate", timeout=0)
        at(1500, lambda: lb.close_loading(tid))

    at(11500, stage_success)

    # 阶段 4：展示绿色成功态（API 默认不展示，这里直接走终态接口预览）
    def stage_green():
        banner = lb._ctrl._banner if lb._ctrl is not None else None
        if banner is not None:
            banner.play_terminal(STATE_SUCCESS, "操作成功", "已保存 demo.stardebate", hold_ms=2500)

    at(14100, stage_green)

    def quit_app():
        lb.shutdown_loading()
        app.quit()

    at(6000 if smoke else 17500, quit_app)
    print("实时演示启动：进行中 → 超时 → 失败 → 成功淡出 → 成功态（" +
          ("6 秒后自动退出" if smoke else "约 17.5 秒后自动退出") + "）")
    return app.exec_()


def main() -> int:
    ap = argparse.ArgumentParser(description="LoadingBanner 可视化预览")
    ap.add_argument("--shots", action="store_true", help="离屏渲染帧表/卡片截图")
    ap.add_argument("--out", default="", help="--shots 输出 PNG 路径")
    ap.add_argument("--smoke", action="store_true", help="实时演示 6 秒后自动退出")
    args = ap.parse_args()
    if args.shots:
        out = args.out or os.path.join(tempfile.gettempdir(), "loading_banner_shots.png")
        return run_shots(out)
    return run_live(args.smoke)


if __name__ == "__main__":
    sys.exit(main())
