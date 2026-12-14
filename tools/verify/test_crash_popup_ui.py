"""崩溃弹窗 UI 回归 / 预览工具。

直接调用线上 CrashPopup，不复制 UI 构建或诊断解析逻辑。可用于：
  - 无界面断言（--check）：数据解析、主题兜底、QSS 缓存、图标资源
  - 有界面预览（默认）：崩溃概要 / 诊断中 / 超时 / 启动失败四种场景
  - 截图（--screenshot）与自动关闭（--auto-close），便于无人值守验收

用法:
    python -X utf8 tools/test_crash_popup_ui.py --check
    python -X utf8 tools/test_crash_popup_ui.py --scenario ready --full-height
    python -X utf8 tools/test_crash_popup_ui.py --scenario pending --theme light --offscreen --screenshot out.png --auto-close 2500
    python -X utf8 tools/test_crash_popup_ui.py --scenario startup --full-height
    python -X utf8 tools/test_crash_popup_ui.py --scenario timeout --poll-ticks 20 --full-height
    python -X utf8 tools/test_crash_popup_ui.py --scenario ready --app-env --auto-close 2000
    python -X utf8 tools/test_crash_popup_ui.py --github-state need_copy --full-height

退出码: 0 = 检查通过/正常预览结束, 1 = 检查失败或预览异常
"""

import argparse
import atexit
import glob
import json
import os
import shutil
import sys
import tempfile
import traceback

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

if "--offscreen" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if "--app-env" in sys.argv:
    # 模拟从主程序启动时继承的 siui 缩放环境变量
    os.environ["QT_SCALE_FACTOR"] = "1.5"

from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QFont, QFontDatabase
from PyQt5.QtWidgets import QApplication

from workers.platform.crash_monitor import crash_monitor as cm
from workers.platform.crash_monitor import crash_diagnostics as cd

THEMES = ("notion_dark", "notion_light")
REQUIRED_ICONS = (
    "main.svg", "warning.svg", "file.svg", "copy.svg", "check_mark.svg",
    "folder.svg", "integrity.svg", "spinner.svg",
)


# ════════════════════════════════════════════════════════════
#  公共辅助
# ════════════════════════════════════════════════════════════

def find_ready_log(custom: str = "") -> str:
    """优先用 --log；否则找最近一份含「崩溃自动分析」的日志。"""
    if custom:
        return custom
    logs = sorted(
        glob.glob(os.path.join(PROJECT_ROOT, "docs", "log", "debug_*.log")),
        key=os.path.getmtime,
        reverse=True,
    )
    for path in logs:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                if "崩溃自动分析" in f.read():
                    return path
        except OSError:
            continue
    return logs[0] if logs else ""


def make_pending_log(custom: str = "") -> str:
    """构造一份没有分析块的日志；临时目录在进程退出时清理。"""
    if custom:
        return custom
    tmp_dir = tempfile.mkdtemp(prefix="stardebate_crash_tool_")
    atexit.register(shutil.rmtree, tmp_dir, ignore_errors=True)
    path = os.path.join(tmp_dir, "debug_20261203_120000.log")
    with open(path, "w", encoding="utf-8") as f:
        f.write("[12:00:00.000] [INFO] ═══ StarDebate 启动 ═══\n")
        f.write("[12:00:01.000] [ERROR] [UNCAUGHT] ValueError: 模拟未捕获异常\n")
    return path


def theme_colors(theme_name: str) -> dict:
    path = os.path.join(PROJECT_ROOT, "style", "themes", theme_name, "theme.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)["colors"]


def install_theme_override(theme: str):
    """预览时替换 crash_monitor 模块内的取色函数，不改磁盘配置。"""
    if theme == "auto":
        return
    if theme == "broken":
        def _broken(_root):
            return dict(cd.FALLBACK_LIGHT_COLORS), True
        cm.load_theme_colors = _broken
        return

    colors = theme_colors("notion_dark" if theme == "dark" else "notion_light")
    colors = {k: colors[k] for k in cd.FALLBACK_LIGHT_COLORS if k in colors}

    def _override(_root):
        return dict(colors), False
    cm.load_theme_colors = _override


def init_app() -> QApplication:
    # 与崩溃监控子进程一致：先清掉继承来的缩放变量，再创建 QApplication
    cm._prepare_popup_environment()
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("StarDebate CrashPopup Test Tool")
    font_path = os.path.join(
        PROJECT_ROOT, "style", "font", "HarmonyOS_SansSC",
        "HarmonyOS_SansSC_Regular.ttf",
    )
    if os.path.isfile(font_path):
        fid = QFontDatabase.addApplicationFont(font_path)
        if fid >= 0:
            app.setFont(QFont("HarmonyOS Sans SC", 11))
    return app


def build_popup(args):
    """按场景构造弹窗；返回 (popup, 场景说明)。"""
    if args.scenario == "startup":
        log_path = find_ready_log(args.log)
        popup = cm.CrashPopup(
            log_path, PROJECT_ROOT,
            startup_failures=[
                ("AppConfig", "配置解析失败"),
                ("PluginManager", "插件索引损坏"),
            ],
        )
        return popup, "启动失败：失败模块列表 + 固定建议"

    if args.scenario in ("pending", "timeout"):
        log_path = make_pending_log(args.log)
        popup = cm.CrashPopup(log_path, PROJECT_ROOT)
        return popup, "诊断中：spinner + 轮询（超时场景会手动推进轮询）"

    log_path = find_ready_log(args.log)
    popup = cm.CrashPopup(log_path, PROJECT_ROOT)
    return popup, "完整崩溃概要：来自日志尾部「崩溃自动分析」"


# ════════════════════════════════════════════════════════════
#  无界面检查
# ════════════════════════════════════════════════════════════

def run_check(args) -> int:
    checks = []

    def check(name, condition, detail=""):
        checks.append((name, bool(condition), detail))

    ready_log = find_ready_log(args.log)
    pending_log = make_pending_log(args.log)
    ready = cd.parse_log_analysis(ready_log)
    pending = cd.parse_log_analysis(pending_log)

    check("找到含分析块的日志", bool(ready_log), ready_log)
    check("ready 场景解析到分析块", ready["ready"], str(ready.get("exit_time", "")))
    check("ready 场景有建议", len(ready["suggestions"]) > 0, str(ready["suggestions"][:1]))
    check("pending 场景未误判为 ready", not pending["ready"])

    diag = cd.build_diagnostics(ready_log, PROJECT_ROOT)
    check("概要含异常类型", bool(diag["exception_type"]), str(diag["exception_type"]))
    check("概要含底层事件状态", bool(diag["native_status"]), str(diag["native_status"]))
    check("概要建议不超过 3 条", len(diag["suggestions"]) <= 3)

    info = cd.log_file_info(
        os.path.join("docs", "log", "debug_20261203_191311.log"),
        {"log_size_bytes": 59364, "log_created_at": "2026-12-03 19:13:11"},
    )
    check("日志卡片时间来自文件名上下文", info["created_time"] == "19:13:11", info["created_time"])
    check("日志卡片大小格式化", info["size"] == "58.0 KB", info["size"])

    colors, fallback = cd.load_theme_colors(PROJECT_ROOT)
    check("真实主题读取成功", not fallback)
    bad_colors, bad_fallback = cd.load_theme_colors(
        os.path.join(tempfile.gettempdir(), "stardebate_no_config")
    )
    check("配置损坏整体回退浅色", bad_fallback and bad_colors["base"] == "#FFFFFF")

    for qss_name in ("crash_monitor_popup.qss", "crash_github_feedback.qss"):
        template = os.path.join(
            PROJECT_ROOT, "style", "qss_templates", qss_name
        )
        for theme in THEMES:
            expected = cd.render_qss(template, theme_colors(theme))
            cached_path = os.path.join(
                PROJECT_ROOT, "style", "themes", theme, qss_name
            )
            try:
                with open(cached_path, "r", encoding="utf-8") as f:
                    cached = f.read()
            except OSError:
                cached = ""
            check(f"{theme}/{qss_name} 缓存与模板一致", cached == expected)
            check(f"{theme}/{qss_name} 无残留占位符", "@" not in expected)

    for name in REQUIRED_ICONS:
        check(f"图标 {name} 存在", os.path.isfile(
            os.path.join(PROJECT_ROOT, "icon", "common", name)
        ))

    check("start_crash_monitor 支持 crash_context", "crash_context" in
          __import__("inspect").signature(cm.start_crash_monitor).parameters)

    os.environ["QT_SCALE_FACTOR"] = "1.5"
    cm._prepare_popup_environment()
    check("清除继承的 QT_SCALE_FACTOR", "QT_SCALE_FACTOR" not in os.environ)

    with open(os.path.join(PROJECT_ROOT, "workers", "platform",
                           "crash_monitor", "crash_monitor.py"),
              encoding="utf-8") as f:
        popup_source = f.read()
    for text in (
        "复制日志内容，粘贴给开发者或提交到 Issue。",
        "如需自行排查，打开日志文件夹查看历史记录。",
        "怀疑文件损坏时，再运行离线完整性检查。",
    ):
        check(f"固定操作指引: {text}", text in popup_source)

    check("GitHub 仓库地址", cm.GITHUB_URL == "https://github.com/Chapin-Y/StarDebate")
    check("GitHub 按钮文案", "在 GitHub 反馈问题" in popup_source)
    for text in (
        "建议先复制日志",
        "已在浏览器中打开 GitHub",
        "浏览器未响应，自动打开失败",
    ):
        check(f"GitHub 反馈文案: {text}", text in popup_source)

    failed = [item for item in checks if not item[1]]
    for name, ok, detail in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    print(f"\n[结果] {len(checks) - len(failed)}/{len(checks)} 通过")
    return 1 if failed else 0


# ════════════════════════════════════════════════════════════
#  有界面预览
# ════════════════════════════════════════════════════════════

def run_preview(args) -> int:
    app = init_app()
    install_theme_override(args.theme)
    popup, desc = build_popup(args)

    if args.full_height:
        popup.setFixedSize(640, 780)
    if args.poll_ticks:
        for _ in range(args.poll_ticks):
            popup._poll_diagnostics()
    if args.github_state != "idle":
        popup._show_github_feedback(args.github_state)
    if args.copy_feedback:
        popup._on_copy_log()

    popup.show()
    popup.raise_()
    app.processEvents()

    print(f"[预览] {desc}")
    print(f"[预览] 尺寸 {popup.width()}x{popup.height()}，主题 {args.theme}")
    print("[预览] 关闭窗口退出；或等待 --auto-close 自动结束")

    if args.screenshot:
        target = os.path.abspath(args.screenshot)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        popup.grab().save(target)
        print(f"[预览] 截图已保存: {target}")

    if args.auto_close > 0:
        QTimer.singleShot(args.auto_close, app.quit)

    app.exec_()
    popup.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="崩溃弹窗诊断 UI 回归 / 预览工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check", action="store_true", help="仅运行无界面断言")
    parser.add_argument("--scenario", choices=("ready", "pending", "timeout", "startup"),
                        default="ready", help="预览场景（默认 ready）")
    parser.add_argument("--log", default="", help="指定日志路径（覆盖自动查找/临时日志）")
    parser.add_argument("--theme", choices=("auto", "dark", "light", "broken"),
                        default="auto", help="预览主题；broken 验证整体浅色兜底")
    parser.add_argument("--full-height", action="store_true",
                        help="强制 640x780 基准高度（小屏预览完整内容）")
    parser.add_argument("--poll-ticks", type=int, default=0,
                        help="手动推进诊断轮询次数（timeout 场景用 20）")
    parser.add_argument("--copy-feedback", action="store_true",
                        help="预览复制成功的按钮反馈")
    parser.add_argument("--github-state", choices=("idle", "need_copy", "success", "failure", "copy_failed"),
                        default="idle", help="预览 GitHub 反馈条状态")
    parser.add_argument("--screenshot", default="", help="保存弹窗截图到指定 PNG")
    parser.add_argument("--auto-close", type=int, default=0,
                        help="自动退出毫秒数；0 表示等用户关闭窗口")
    parser.add_argument("--offscreen", action="store_true",
                        help="使用 Qt offscreen 平台（适合无人值守截图）")
    parser.add_argument("--app-env", action="store_true",
                        help="模拟主程序继承的 QT_SCALE_FACTOR=1.5，验证环境清理")

    args = parser.parse_args()
    try:
        return run_check(args) if args.check else run_preview(args)
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
