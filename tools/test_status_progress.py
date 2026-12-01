"""状态栏下载进度显示 — 回归测试 / 预览工具。

验证两处修复（均在 workers/star_debate/ui_assembly.py）：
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

import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from workers.star_debate.ui_assembly import UIAssemblyMixin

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
    from workers.app_config.config_manager import AppConfigManager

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
