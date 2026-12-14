"""状态栏下载进度显示 — 回归测试 / 预览工具。

验证两处修复（均在 workers/shell/star_debate/ui_assembly.py）：
  1. 下载进度条宽度为 320px（原 160px，扩展为两倍）
  2. 字节数标签宽度按运行时真实字体测量，不再被全局 QSS 的 11pt 字体截断
     （原实现 setFixedWidth(120) 是按 9pt 估算的，实际渲染成 "18.9 KB/79." ）

实现方式：直接调用 UIAssemblyMixin._build_status_progress_widgets 与
_show_status_progress，不复制 UI 构建/更新逻辑，保证测的就是线上代码。

用法:
    python -X utf8 tools/test_status_progress.py            # 断言 + 预览窗口
    python -X utf8 tools/test_status_progress.py --check    # 仅断言（无窗口）
    python -X utf8 tools/test_status_progress.py --smoke    # 预览 3 秒后自动关闭
    python -X utf8 tools/test_status_progress.py --theme notion_light

退出码: 0 = 全部通过, 1 = 有失败项
"""

TOOL_META = {
    "cmd": "prog",
    "desc": "状态栏下载进度回归测试",
    "timeout": 180,
}

import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# siui 组件放在 components/ 下，与应用启动时保持一致（否则 glue.py 导入 siui.core 失败）
_COMPONENTS_DIR = os.path.join(PROJECT_ROOT, "components")
if os.path.isdir(_COMPONENTS_DIR) and _COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _COMPONENTS_DIR)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from workers.shell.star_debate.ui_assembly import UIAssemblyMixin

PROGRESS_BAR_WIDTH = 320  # 规格值：160px 的两倍

# (received, total, 说明) —— 覆盖截图场景与宽度边界
CASES = [
    (19354, 83_154_000, "截图场景 18.9 KB / 79.3 MB"),
    (1_048_576, 1_048_576, "整 1.0 MB / 1.0 MB"),
    (1_047_000_000, 1_047_000_000, "最宽形态 998.5 MB / 998.5 MB"),
    (1_048_500, 1_072_000_000, "1023.9 KB / 1022.3 MB"),
    (512, 1023, "字节级 512 B / 1023 B"),
]


def detect_theme() -> str:
    """从 config.json 读取当前主题，失败则回退默认。"""
    path = os.path.join(PROJECT_ROOT, "config", "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            theme = json.load(f).get("theme", "")
        if theme and os.path.isdir(
            os.path.join(PROJECT_ROOT, "style", "themes", theme)
        ):
            return theme
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return "notion_dark"


def load_theme_qss(theme_name: str) -> str:
    """拼接主题 QSS（缓存文件优先，否则用 qss_templates 实时替换占位符）。

    复用 AppConfigManager 的两个 staticmethod，避免复制替换逻辑。
    """
    from workers.platform.app_config.config_manager import AppConfigManager

    theme_dir = os.path.join(PROJECT_ROOT, "style", "themes", theme_name)
    template_dir = os.path.join(PROJECT_ROOT, "style", "qss_templates")
    colors = AppConfigManager._load_theme_colors(theme_dir)

    chunks = []
    if not os.path.isdir(template_dir):
        return ""
    for fname in sorted(os.listdir(template_dir)):
        if not fname.endswith(".qss"):
            continue
        cached = os.path.join(theme_dir, fname)
        try:
            if os.path.isfile(cached):
                with open(cached, "r", encoding="utf-8") as f:
                    chunks.append(f.read())
            else:
                with open(os.path.join(template_dir, fname), "r",
                          encoding="utf-8") as f:
                    chunks.append(
                        AppConfigManager._replace_qss_colors(f.read(), colors)
                    )
        except OSError:
            continue
    return "\n".join(chunks)


def build_host() -> tuple[UIAssemblyMixin, QFrame]:
    """用线上构建方法装配一个模拟状态栏，返回 (host, 容器)。"""
    host = UIAssemblyMixin()          # 只用状态栏相关方法，不触发 _setup_ui

    container = QFrame()
    container.setObjectName("statusBar")
    container.setFixedHeight(36)
    lay = QHBoxLayout(container)
    lay.setContentsMargins(16, 0, 16, 0)

    host.status_label = QLabel("就绪")
    host.status_label.setFont(QFont("Microsoft YaHei", 9))
    lay.addWidget(host.status_label)
    lay.addStretch()

    # ← 线上构建逻辑（进度条 320px + 字节数标签自适应宽度）
    host._build_status_progress_widgets(lay)

    lay.addStretch()
    return host, container


def update_progress(host: UIAssemblyMixin, received: int, total: int) -> int:
    """调用线上 _show_status_progress，返回百分比。"""
    pct = int(received / max(total, 1) * 100)
    host._show_status_progress(f"正在下载更新... {pct}%", received, total)
    return pct


def run_checks(app: QApplication, host: UIAssemblyMixin) -> bool:
    """逐用例断言：标签不截断 / 宽度稳定 / 进度条长度 / 进度值。"""
    bar = host._dl_progress_bar
    label = host._dl_size_label
    label.ensurePolished()

    failures = []
    widths = set()

    print(f"字体: {label.font().family()} {label.font().pointSizeF()}pt  "
          f"进度条宽度: {bar.maximumWidth()}px")
    print("-" * 78)

    for received, total, desc in CASES:
        pct = update_progress(host, received, total)
        app.processEvents()

        label.ensurePolished()
        fm = label.fontMetrics()
        text = label.text()
        need = fm.horizontalAdvance(text) + 2      # +2 防亚像素舍入
        avail = label.maximumWidth()               # setFixedWidth → min == max
        widths.add(avail)

        bar_w = bar.maximumWidth()
        cases = [
            (avail >= need, f"标签 {avail}px < 文本 {need}px（{text} 会被截断）"),
            (bar_w == PROGRESS_BAR_WIDTH,
             f"进度条 {bar_w}px != {PROGRESS_BAR_WIDTH}px"),
            (bar.value() == pct, f"进度值 {bar.value()} != {pct}"),
            (bar.isVisibleTo(bar.parentWidget()) or not bar.isHidden(),
             "进度条未显示"),
        ]
        bad = [msg for ok, msg in cases if not ok]
        failures.extend(bad)

        flag = "PASS" if not bad else "FAIL"
        print(f"[{flag}] {desc:<34} 文本 {need:>3}px / 可用 {avail:>3}px / "
              f"进度条 {bar_w}px")
        for msg in bad:
            print(f"       └─ {msg}")

    print("-" * 78)
    if len(widths) > 1:
        failures.append(f"标签宽度在用例间抖动: {sorted(widths)}")
        print(f"[FAIL] 标签宽度在用例间抖动: {sorted(widths)}")
    if failures:
        print(f"结果: {len(failures)} 项失败")
        return False
    print(f"结果: {len(CASES)} / {len(CASES)} 用例全部通过")
    return True


def run_mode_checks(app: QApplication, host: UIAssemblyMixin) -> list[str]:
    """无字节 / 忙碌模式断言（截图 0 B/100 B 回归）。

    三条线：
      ① 字节模式 → 步骤模式：字节标签必须隐藏，进度值按 done/total
      ② 步骤模式 → 忙碌模式：进度条切换为 range(0,0)，标签仍隐藏
      ③ 忙碌 → 隐藏 → 字节：range 必须复位为 0-100，标签重新出现
    """
    bar = host._dl_progress_bar
    label = host._dl_size_label
    failures: list[str] = []

    def check(ok: bool, msg: str) -> None:
        if not ok:
            failures.append(msg)

    # ① 字节模式基线：标签必须可见
    host._show_status_progress("正在下载更新... 12%", 12_345, 100_000)
    app.processEvents()
    check(not label.isHidden(), "字节模式下字节标签未显示")
    check(bar.maximum() == 100, f"字节模式 range 异常: {bar.maximum()}")

    # ② 步骤模式：标签隐、值=25%、文字带计数
    host._show_status_steps("正在检查更新（比对本地文件）... 128/512", 128, 512)
    app.processEvents()
    check(label.isHidden(), "步骤模式下字节标签未隐藏（0 B/100 B 会复发）")
    check(label.text() == "", f"步骤模式标签未清空: {label.text()!r}")
    check(bar.value() == 25, f"步骤模式进度值 {bar.value()} != 25")
    check(bar.maximum() == 100, f"步骤模式 range 异常: {bar.maximum()}")
    check("128/512" in host.status_label.text(), "步骤模式文字未携带文件计数")

    # ③ 忙碌模式：range(0,0)、标签隐
    host._show_status_busy("差分下载失败，正在使用完整包更新...")
    app.processEvents()
    check(bar.minimum() == 0 and bar.maximum() == 0,
          f"忙碌模式 range 应为 (0,0)，实得 ({bar.minimum()},{bar.maximum()})")
    check(label.isHidden(), "忙碌模式下字节标签未隐藏")

    # ④ 忙碌 → 隐藏 → 字节：range 必须复位，否则后续永远不前进
    host._hide_status_progress()
    host._show_status_progress("正在下载更新... 50%", 50, 100)
    app.processEvents()
    check(bar.maximum() == 100, f"隐藏后 range 未复位: {bar.maximum()}")
    check(bar.value() == 50, f"隐藏后进度值 {bar.value()} != 50")
    check(not label.isHidden(), "隐藏后重新进入字节模式，标签未恢复")

    print("-" * 78)
    if failures:
        print(f"[FAIL] 模式切换断言 {len(failures)} 项失败")
        for msg in failures:
            print(f"       └─ {msg}")
    else:
        print("[PASS] 无字节/忙碌/复位三类模式切换断言全部通过")
    return failures


def run_preview(app: QApplication, qss: str, host: UIAssemblyMixin,
                container: QFrame, smoke: bool) -> None:
    """可视化预览：自动轮播用例，直观看进度条长度与文字完整性。"""
    win = QWidget()
    win.setWindowTitle("状态栏下载进度 — 测试")
    win.resize(880, 140)
    if qss:
        win.setStyleSheet(qss)

    lay = QVBoxLayout(win)
    lay.setContentsMargins(0, 24, 0, 24)
    lay.setSpacing(12)
    lay.addWidget(container)

    tip = QLabel("自动轮播 5 组下载量，检查文字是否完整、进度条长度是否符合预期")
    tip.setObjectName("updateStatusLabel")
    tip.setAlignment(Qt.AlignCenter)
    lay.addWidget(tip)

    state = {"i": 0}

    def tick():
        received, total, desc = CASES[state["i"] % len(CASES)]
        update_progress(host, received, total)
        win.setWindowTitle(f"状态栏下载进度 — {desc}")
        state["i"] += 1

    tick()
    timer = QTimer(win)
    timer.timeout.connect(tick)
    timer.start(1500)

    if smoke:
        QTimer.singleShot(3000, win.close)

    win.show()
    app.exec_()


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    theme = ""
    check_only = False
    smoke = False
    for arg in sys.argv[1:]:
        key, _, value = arg.lstrip("-").partition("=")
        key = key.lower()
        if key == "check":
            check_only = True
        elif key == "smoke":
            smoke = True
        elif key in ("theme", "t"):
            theme = value

    theme = theme or detect_theme()
    qss = load_theme_qss(theme)

    app = QApplication(sys.argv)
    host, container = build_host()

    # 离屏布局：让 QSS 字体与布局真实生效但不弹窗
    container.setAttribute(Qt.WA_DontShowOnScreen, True)
    container.resize(880, 36)
    if qss:
        container.setStyleSheet(qss)
    container.show()
    app.processEvents()

    print(f"主题: {theme}  模式: {'check' if check_only else 'preview'}")
    ok = run_checks(app, host)
    ok = not run_mode_checks(app, host) and ok

    if check_only:
        container.hide()
        return 0 if ok else 1

    container.hide()
    # 预览窗口重建一次，避免复用带离屏标记的容器
    host2, container2 = build_host()
    run_preview(app, qss, host2, container2, smoke)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
