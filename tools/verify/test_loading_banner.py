"""LoadingBanner（通用加载浮窗）回归自检 — offscreen，无需真实显示。

覆盖：
  1. 四态 × 多时间点绘制不抛异常（含转场中点），且底色像素与主题色映射一致；
  2. QSS 模板占位符两套主题齐备 + 已登记 qss_files + 可渲染；
  3. 门面 API：show/update/touch/close、引用计数 + 文案栈回退、上下文管理器（正常/异常）；
  4. 跨线程调用（worker 线程直接调门面）；
  5. 超时终态：解模态 → 「操作超时」→ 停留 3s → 淡出隐藏；失败终态同理；
  6. 纯模态约束：吞 Esc、加载中 close() 被拒绝、终态期间新任务可重启；
  7. 主题刷新 reload_theme 不抛异常；shutdown_loading 强制清理。

用法:
    python -X utf8 tools/verify/test_loading_banner.py

退出码: 0 = 全部通过, 1 = 有失败项
"""

TOOL_META = {
    "cmd": "lb",
    "desc": "LoadingBanner 回归自检",
    "timeout": 120,
}

import json
import os
import re
import sys
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
_COMPONENTS_DIR = os.path.join(PROJECT_ROOT, "components")
if os.path.isdir(_COMPONENTS_DIR) and _COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _COMPONENTS_DIR)

from PyQt5.QtCore import QEvent, QEventLoop, QPointF, Qt, QTimer
from PyQt5.QtGui import QColor, QKeyEvent, QPixmap
from PyQt5.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])

import components.widgets.loading_banner as lb
from components.widgets.loading_banner import (
    CARD_HEIGHT, CARD_WIDTH, DEFAULT_TIMEOUT, ICON_SIZE, TERMINAL_HOLD_MS,
    STATE_FAILED, STATE_LOADING, STATE_SUCCESS, STATE_TIMEOUT,
    LoadingBanner, _DStarIcon, _render_qss,
)
from components.theme.theme_colors import tc


def _run(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def _fresh_icon(state: str, trans_ms: float = -1e9):
    """构造一个在固定时间轴上的图标（测试用：覆盖 _elapsed_ms / _trans_start_ms）。"""
    icon = _DStarIcon()
    icon._state = state
    icon._prev_state = None
    icon._trans_start_ms = trans_ms
    return icon


def _render_icon(icon: _DStarIcon, now_ms: float) -> QPixmap:
    icon._elapsed_ms = lambda: now_ms
    pm = QPixmap(ICON_SIZE, ICON_SIZE)
    pm.fill(QColor(0, 0, 0, 0))
    icon.render(pm)
    return pm


def _close_color(a: QColor, b: QColor, tol: int = 12) -> bool:
    return (abs(a.red() - b.red()) <= tol and abs(a.green() - b.green()) <= tol
            and abs(a.blue() - b.blue()) <= tol)


# ── 1. 绘制冒烟 + 底色映射 ───────────────────────────────────────────

def test_paint_and_state_colors():
    pm = QPixmap(ICON_SIZE, ICON_SIZE)
    # 四态 × 时间点（覆盖入场/循环/粒子区间）直接渲染，异常会在此抛出
    for state in (STATE_LOADING, STATE_TIMEOUT, STATE_FAILED, STATE_SUCCESS):
        icon = _fresh_icon(state)
        for t_ms in (50, 300, 700, 1000, 1600, 2600, 4000, 5300):
            _render_icon(icon, t_ms)
    # 四组状态切换的转场中点（D 挤压 / 内容层弹性转场 / 闪光环 / 底色 lerp）
    for s1, s2 in ((STATE_LOADING, STATE_TIMEOUT), (STATE_TIMEOUT, STATE_FAILED),
                   (STATE_FAILED, STATE_SUCCESS), (STATE_SUCCESS, STATE_LOADING),
                   (STATE_TIMEOUT, STATE_LOADING)):
        icon = _fresh_icon(s1)
        icon._state = s1
        icon._elapsed_ms = lambda: 1000.0
        icon._trans_start_ms = -1e9
        icon._prev_state = None
        icon.set_state(s2)
        for dt in (0, 80, 330, 660, 900, 1300, 2500):
            icon.render(pm)

    # 底色像素断言：取样 viewBox(30,120)（D 外部、圆角内部）→ 像素(12,48)
    expected = {
        STATE_LOADING: tc("accent_blue"),
        STATE_TIMEOUT: tc("accent_orange"),
        STATE_FAILED: tc("accent_red"),
        STATE_SUCCESS: tc("accent_green"),
    }
    px = int(30 * ICON_SIZE / 240), int(120 * ICON_SIZE / 240)
    for state, hex_key in expected.items():
        icon = _fresh_icon(state)
        pm_state = _render_icon(icon, 5000.0)  # 入场完毕，底色已稳定
        got = pm_state.toImage().pixelColor(*px)
        want = QColor(hex_key)
        assert _close_color(got, want), (
            f"{state} 底色不一致：像素 {got.name()} vs 期望 {want.name()}({hex_key})"
        )
    print("[OK] 四态绘制 + 转场中点无异常，底色映射与主题色一致")


# ── 2. QSS 模板 ─────────────────────────────────────────────────────

def test_qss_template():
    tpl = os.path.join(PROJECT_ROOT, "style", "qss_templates", "loading_banner.qss")
    assert os.path.isfile(tpl), f"模板缺失: {tpl}"
    with open(tpl, encoding="utf-8") as f:
        text = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    keys = set(re.findall(r"@(\w+)@", text))
    assert keys, "模板未使用任何占位符"
    for theme in ("notion_dark", "notion_light"):
        path = os.path.join(PROJECT_ROOT, "style", "themes", theme, "theme.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        missing = sorted(keys - set(data.get("colors", {})))
        assert not missing, f"{theme} 缺少颜色键: {missing}"
        assert "loading_banner.qss" in data.get("qss_files", []), (
            f"{theme} 的 qss_files 未登记 loading_banner.qss"
        )
    rendered = _render_qss()
    assert "@" not in rendered, "渲染后仍残留占位符"
    assert "#loadingBannerCard" in rendered and "#loadingBannerTitle" in rendered
    # 字体规范：HarmonyOS Sans SC；字号用项目 pt 档（13pt 主 / 11pt 副），主文案 600
    assert 'font-family: "HarmonyOS Sans SC"' in rendered, "模板未声明规范字体族"
    assert "font-size: 13pt" in rendered and "font-weight: 600" in rendered, "主文案字号/字重不符规范"
    assert "font-size: 11pt" in rendered, "副文案字号不符规范"
    print("[OK] QSS 模板存在、占位符两套主题齐备、qss_files 已登记、渲染与字体规范正常")


# ── 3. 门面基础 + 引用计数/文案栈 + 上下文管理器 ─────────────────────

def test_facade_basic_and_stack():
    t0 = lb.show_loading("初始任务", timeout=5)
    _run(120)
    b = lb._ctrl._banner
    assert isinstance(b, LoadingBanner) and b.isVisible()
    assert b.windowModality() == Qt.ApplicationModal, "加载态必须 ApplicationModal"
    assert b.width() == CARD_WIDTH and b.height() == CARD_HEIGHT
    lb.update_loading(t0, text="主文案更新", sub="副文案")
    _run(60)
    assert b._title.text() == "主文案更新" and b._sub.text() == "副文案"
    assert b._sub.isVisible()
    lb.close_loading(t0)
    _run(420)
    assert not b.isVisible(), "最后一个任务关闭后应淡出隐藏"

    # 引用计数 + 文案栈：先关 B 回落显示 A，最后关 A 才隐藏
    b.force_hide()
    t1 = lb.show_loading("任务A", timeout=5)
    t2 = lb.show_loading("任务B", timeout=5)
    _run(60)
    assert b._title.text() == "任务B"
    lb.close_loading(t2)
    _run(60)
    assert b.isVisible() and b._title.text() == "任务A", "关闭栈顶后应回落显示上一任务"
    lb.close_loading(t1)
    _run(420)
    assert not b.isVisible(), "全部任务结束后应隐藏"

    # 上下文管理器：正常路径
    with lb.loading_block("块任务", timeout=5):
        _run(60)
        assert b.isVisible() and b._title.text() == "块任务"
    _run(420)
    assert not b.isVisible()

    # 上下文管理器：异常 → 失败终态 + 原样抛出
    raised = False
    try:
        with lb.loading_block("块任务2", timeout=5):
            raise ValueError("boom")
    except ValueError:
        raised = True
    assert raised, "上下文管理器不应吞异常"
    assert b.is_terminal() and b._title.text() == "操作失败"
    assert b._sub.text() == "boom"
    assert b.windowModality() == Qt.NonModal, "终态必须解除模态"
    assert b._hold_timer.isActive()
    assert abs(b._hold_timer.interval() - TERMINAL_HOLD_MS) <= 50, (
        f"终态停留应≈{TERMINAL_HOLD_MS}ms，实际 {b._hold_timer.interval()}"
    )
    b.force_hide()
    print("[OK] show/update/close、引用计数文案栈、上下文管理器正常/异常 通过")


# ── 4. 跨线程门面 ───────────────────────────────────────────────────

def test_cross_thread():
    b = lb._ctrl._banner
    b.force_hide()
    box = {}

    def worker():
        box["tid"] = lb.show_loading("来自线程的任务", sub="worker", timeout=5)

    th = threading.Thread(target=worker)
    th.start()
    th.join()
    _run(160)
    assert b.isVisible(), "worker 线程 show 应排队到主线程后显示"
    assert b._title.text() == "来自线程的任务"
    lb.close_loading(box["tid"])
    _run(420)
    assert not b.isVisible()

    # 线程内 close 也走队列
    tid = lb.show_loading("主线程任务", timeout=5)
    _run(60)
    th2 = threading.Thread(target=lambda: lb.close_loading(tid))
    th2.start()
    th2.join()
    _run(420)
    assert not b.isVisible()
    print("[OK] 跨线程 show/close 通过")


# ── 5. 超时终态 + 停留 → 淡出 ────────────────────────────────────────

def test_timeout_terminal():
    b = lb._ctrl._banner
    b.force_hide()
    tid = lb.show_loading("正在保存…", timeout=0.25)
    _run(600)
    assert b.is_terminal(), "超时后应进入终态"
    assert b._title.text() == "操作超时"
    assert b._sub.text() == "已停止等待，可继续操作"
    assert b.windowModality() == Qt.NonModal, "超时必须解除模态"
    assert b._icon._state == STATE_TIMEOUT
    assert len(lb._ctrl._stack) == 0, "终态后任务栈应清空"
    assert b._hold_timer.isActive()

    # 残留 id 的 close 被忽略，不影响终态
    lb.close_loading(tid)
    assert b.is_terminal()

    # 压缩停留期直接触发淡出，验证自动隐藏
    b._hold_timer.stop()
    b._on_hold_elapsed()
    _run(450)
    assert not b.isVisible(), "终态停留后应自动淡出隐藏"
    assert not b.is_terminal()

    # 超时后进度回调 touch 无效（任务已移出栈）
    lb.touch_loading(tid)
    print("[OK] 超时终态：解模态 / 文案 / 清栈 / 停留 / 自动淡出 通过")


# ── 6. 纯模态约束：Esc / close() / 终态重启 ─────────────────────────

def test_modal_constraints():
    b = lb._ctrl._banner
    b.force_hide()
    tid = lb.show_loading("正在处理…", timeout=5)
    _run(80)
    # 吞 Esc
    ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    b.keyPressEvent(ev)
    assert ev.isAccepted(), "Esc 必须被吞掉"
    # 加载中 close() 被拒绝
    b.close()
    _run(80)
    assert b.isVisible(), "加载进行中不得被 close() 关闭"
    # 终态期间新任务打断重启
    lb.close_loading(tid, failed=True, message="e")
    _run(60)
    assert b.is_terminal()
    t_new = lb.show_loading("新任务", timeout=5)
    _run(100)
    assert b.isVisible() and not b.is_terminal()
    assert b._title.text() == "新任务"
    assert b.windowModality() == Qt.ApplicationModal

    # 主题热刷新不抛异常
    lb.refresh_loading_theme()
    # 退出清理强制隐藏
    lb.shutdown_loading()
    assert not b.isVisible()
    assert len(lb._ctrl._stack) == 0
    print("[OK] 纯模态约束：吞 Esc / close 拒绝 / 终态重启 / 主题刷新 / shutdown 通过")


# ── 7. 默认值 / 定位 ────────────────────────────────────────────────

def test_defaults_and_position():
    assert DEFAULT_TIMEOUT == 60.0, f"默认超时应为 60s，实际 {DEFAULT_TIMEOUT}"
    assert TERMINAL_HOLD_MS == 3000
    b = lb._ctrl._banner
    b.force_hide()
    # host 居中：给定宿主矩形几何中心应手动对齐（取屏幕可用区内，避免被边界钳制）
    from PyQt5.QtWidgets import QWidget

    avail = QApplication.primaryScreen().availableGeometry()
    host = QWidget()
    hw = min(400, max(120, avail.width() // 2))
    hh = min(300, max(120, avail.height() // 2))
    host.setGeometry(avail.left() + (avail.width() - hw) // 2,
                     avail.top() + (avail.height() - hh) // 4, hw, hh)

    class _Stub:
        def frameGeometry(self):
            return host.frameGeometry()

    b._center_on(_Stub())
    cx = b.x() + b.width() // 2
    cy = b.y() + b.height() // 2
    assert abs(cx - host.frameGeometry().center().x()) <= 1, (
        f"水平未居中: {cx} vs {host.frameGeometry().center().x()}")
    assert abs(cy - host.frameGeometry().center().y()) <= 1, (
        f"垂直未居中: {cy} vs {host.frameGeometry().center().y()}")
    print("[OK] 默认超时 60s / 终态停留 3s / host 居中定位 通过")


# ── 8. fast 快进入场 + 主题切换接入 ──────────────────────────────────

def test_fast_show_mode():
    """fast=True：跳过淡入/入场动画，立即不透明 + 时钟从入场完成态（1.5s）起播。"""
    b = lb._ctrl._banner
    b.force_hide()
    tid = lb.show_loading("正在切换主题…", sub="蓝隐", timeout=20, fast=True)
    assert b.isVisible(), "fast 模式 show 后应立即可见"
    assert abs(b.windowOpacity() - 1.0) < 1e-6, f"fast 模式应直接不透明，实际 {b.windowOpacity()}"
    assert abs(b._icon._time_offset_ms - 1500.0) < 1e-6, (
        f"fast 模式时钟偏移应=1500ms，实际 {b._icon._time_offset_ms}")
    assert b._icon._elapsed_ms() >= 1500.0, "fast 模式时钟应从入场完成态起播"
    assert b.windowModality() == Qt.ApplicationModal
    # fast 模式关闭仍走正常淡出
    lb.close_loading(tid)
    _run(420)
    assert not b.isVisible()
    # 回归：普通模式仍从 0 起播 + 保留淡入
    tid2 = lb.show_loading("普通任务", timeout=5)
    assert abs(b._icon._time_offset_ms) < 1e-6, "普通模式不应偏移时钟"
    assert b.windowOpacity() < 1.0, "普通模式应保留淡入动画"
    lb.close_loading(tid2)
    _run(420)
    print("[OK] fast 快进入场模式（立即不透明 / 时钟 1.5s 起播 / 普通模式不受影响）通过")


def test_theme_switch_overlay():
    """主题切换接入：switch_theme 期间浮窗可见（快进 / 文案 / 宿主 / 隐藏），
    正常结束淡出、异常转失败终态并继续抛出。"""
    import tempfile
    import shutil
    from workers.platform.app_config.config_manager import AppConfigManager

    b = lb._ctrl._banner
    b.force_hide()

    class _StubMW:
        def __init__(self):
            self.statuses = []
            self.styles = []

        def _update_status(self, msg):
            self.statuses.append(msg)

        def setStyleSheet(self, qss):
            self.styles.append(qss)

    stub = _StubMW()
    tmp = tempfile.mkdtemp(prefix="lb_theme_test_")
    cfg_path = os.path.join(tmp, "config.json")
    api_path = os.path.join(tmp, "api_config.json")
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"theme": "notion_dark"}, f, ensure_ascii=False)
        mgr = AppConfigManager(stub, cfg_path, api_path)

        seen = {}
        orig_apply = mgr.apply_style

        def spy_apply(theme_name=None):
            # 关键断言：重算 QSS 的瞬间浮窗已经显示在屏幕上（首帧已刷）
            seen["visible"] = b.isVisible()
            seen["title"] = b._title.text()
            seen["sub"] = b._sub.text()
            seen["opacity"] = b.windowOpacity()
            seen["offset"] = b._icon._time_offset_ms
            seen["modal"] = b.windowModality()
            seen["host"] = lb._ctrl._stack[-1].host if lb._ctrl._stack else "<empty>"
            return orig_apply(theme_name)

        mgr.apply_style = spy_apply
        mgr.switch_theme("notion_light", host=stub)
        mgr.apply_style = orig_apply

        assert seen.get("visible") is True, "切换过程中浮窗应可见"
        assert seen.get("title") == "正在切换主题…", f"主文案不符: {seen.get('title')!r}"
        assert seen.get("sub") == "Notion 浅色", f"副文案应为主题显示名: {seen.get('sub')!r}"
        assert abs(seen.get("opacity", 0) - 1.0) < 1e-6, "fast 模式首帧应不透明"
        assert abs(seen.get("offset", 0) - 1500.0) < 1e-6, "fast 模式时钟偏移应为 1500ms"
        assert seen.get("modal") == Qt.ApplicationModal, "切换期间应为模态"
        assert seen.get("host") is stub, "host 应透传为调用方指定的宿主"
        # 切换完成后任务已关闭
        assert len(lb._ctrl._stack) == 0, "切换结束后任务栈应清空"
        with open(cfg_path, encoding="utf-8") as f:
            assert json.load(f).get("theme") == "notion_light", "config.json 应写入新主题"
        _run(420)
        assert not b.isVisible(), "切换完成后浮窗应淡出隐藏"
        assert any("主题已切换" in s for s in stub.statuses)

        # 异常路径：失败终态（红色）+ 解除模态 + 原样抛出
        def boom_apply(theme_name=None):
            raise RuntimeError("qss boom")

        mgr.apply_style = boom_apply
        raised = False
        try:
            mgr.switch_theme("notion_dark", host=stub)
        except RuntimeError as e:
            raised = "qss boom" in str(e)
        finally:
            mgr.apply_style = orig_apply
        assert raised, "switch_theme 异常应继续向上抛出"
        assert b.isVisible() and b.is_terminal(), "异常应进入失败终态"
        assert b._title.text() == "操作失败"
        assert b._sub.text() == "qss boom"
        assert b.windowModality() == Qt.NonModal, "失败终态必须解除模态"
        assert len(lb._ctrl._stack) == 0
        b.force_hide()
        _run(80)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("[OK] 主题切换接入：遮罩可见/文案/宿主透传/成功淡出/异常失败终态 通过")


def main() -> int:
    tests = [
        test_paint_and_state_colors,
        test_qss_template,
        test_facade_basic_and_stack,
        test_cross_thread,
        test_timeout_terminal,
        test_modal_constraints,
        test_defaults_and_position,
        test_fast_show_mode,
        test_theme_switch_overlay,
    ]
    failed = 0
    for fn in tests:
        try:
            fn()
        except Exception as e:
            failed += 1
            import traceback
            print(f"[FAIL] {fn.__name__}: {e}")
            traceback.print_exc()
    if failed:
        print(f"\n有 {failed}/{len(tests)} 项失败")
        return 1
    print("\n全部回归检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
