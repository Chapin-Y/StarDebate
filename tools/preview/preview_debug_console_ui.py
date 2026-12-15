"""调试台 UI 改版预览 / 视觉回归截图工具。

用法:
    python tools/preview/preview_debug_console_ui.py

输出到 临时文件/shots/ 下的改版状态截图（命令执行 / 补全浮层 / 日志流 /
日志详情 / 监视总览 / 命令参考 / 级别筛选 / 浅色主题等）。

注意：
    - 必须使用真实平台（不要 QT_QPA_PLATFORM=offscreen），offscreen 不加载中文字体，
      截图会只剩色块。
    - 窗口移到屏幕外 (-4000,-4000)，不干扰桌面。
"""

TOOL_META = {
    "cmd": "dcshot",
    "desc": "调试台界面预览截图",
    "timeout": 180,
}

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFontDatabase

app = QApplication(sys.argv)

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_FONT_DIR = os.path.join(_ROOT, "style", "font", "HarmonyOS_SansSC")
_font = os.path.join(_FONT_DIR, "HarmonyOS_SansSC_Regular.ttf")
if os.path.exists(_font):
    QFontDatabase.addApplicationFont(_font)

OUT = os.path.join(_ROOT, "临时文件", "shots")
os.makedirs(OUT, exist_ok=True)

from workers.diagnostics.debug_console.debug_console_window import DebugConsoleWindow
from workers.diagnostics.debug_console.ai_stats_collector import AIStatsCollector

AIStatsCollector.use_ephemeral_instance()

w = DebugConsoleWindow(None)
w.resize(1296, 900)
w.move(-4000, -4000)
w.show()
app.processEvents()

SAMPLES = [
    ("DEBUG", "VAR", "session.user = {'id': 8842, 'name': 'alice'}"),
    ("INFO", "FUNC", "auth.login() → 完成 (12ms)"),
    ("INFO", "PLUGIN", "PluginManager.load → 成功 (34ms)"),
    ("WARN", "API", "/api/state → 429 | 428ms | 限流"),
    ("ERROR", "PLUGIN", "插件 ai-assist v2.1 加载失败"),
    ("INFO", "AI", "ai_analysis → 成功 | 3456ms | 输出 1280 字"),
    ("DEBUG", "VAR", "feature.flags.ai_assist = true"),
    ("INFO", "API", "/api/session → 200 | 86ms"),
]
for lvl, src, msg in SAMPLES:
    w._log_mgr.log(lvl, f"[{src}] {msg}")
app.processEvents()

# 造 AI 统计数据，让仪表盘有内容
c = AIStatsCollector.instance()
for i in range(8):
    c.record_call(model="deepseek-chat" if i % 2 == 0 else "gpt-4o",
                  prompt_tokens=1200 + i * 50, completion_tokens=600 + i * 30,
                  duration_ms=800 + i * 120, success=(i != 5))
w._refresh_monitor_data()
# 日志页 = .log 文件日志流：指向调试台自身的日志文件以便预览有内容
if w._log_mgr.log_path:
    w._log_stream.open_file(w._log_mgr.log_path)
app.processEvents()


def shot(name: str, keep_toast: bool = False):
    if not keep_toast:
        w._hide_toast()
    for _ in range(4):
        app.processEvents()
    w.grab().save(os.path.join(OUT, name))
    print("saved", name, flush=True)


def exec_cmd(cmd: str):
    w._cmd_input.setText(cmd)
    w._on_execute_command()
    app.processEvents()


# 1 命令执行主界面（结构化输出 status + 文本回退）
w._hide_toast()
exec_cmd("status")
shot("v3_01_command.png")

# 2 命令补全浮层
w._hide_toast()
w._cmd_input.setText("@s")
app.processEvents()
shot("v3_02_complete.png")
w._suggest_popup.hide()
w._cmd_input.clear()

# 3 日志流（无抽屉）
w._switch_view(1)
app.processEvents()
shot("v3_03_logs.png")

# 4 日志详情（选中一条打开右侧抽屉）
if w._log_stream._list.count() > 4:
    w._log_stream._list.setCurrentRow(4)
app.processEvents()
shot("v3_04_detail.png")

# 5 监视总览
w._switch_view(2)
app.processEvents()
shot("v3_05_monitor.png")

# 监视分类页
w._monitor_view.show_category("api")
app.processEvents()
shot("v3_05b_monitor_api.png")
w._monitor_view.show_overview()

# 6 命令参考
w._switch_view(3)
app.processEvents()
shot("v3_06_reference.png")

# 7 级别筛选弹层
w._switch_view(1)
w._log_stream._list.clearSelection()
w._hide_detail()
w._ensure_panels()
w._show_panel("level", w._btn_level)
app.processEvents()
shot("v3_07_level.png")
w._panels["level"].hide()

# 导出面板 / 历史
w._show_panel("export", w._btn_export)
app.processEvents()
shot("v3_08_export.png")
w._panels["export"].hide()
w._show_panel("history", w._btn_history)
app.processEvents()
shot("v3_09_history.png")
w._panels["history"].hide()

# 命令执行：help 结构化输出
w._switch_view(0)
w._hide_toast()
exec_cmd("help")
shot("v3_10_help.png")
w._hide_toast()

# 暂停态
w._switch_view(1)
w._btn_pause.setChecked(True)
app.processEvents()
shot("v3_11_paused.png")
w._btn_pause.setChecked(False)

# 窄窗口紧凑模式（1000×700）
w._switch_view(1)
w._hide_detail()
w.resize(1000, 700)
app.processEvents()
shot("v3_13_compact.png")
w.resize(1296, 900)
app.processEvents()

# 浅色主题
orig = w._get_theme_name
w._get_theme_name = lambda: "notion_light"
w._switch_view(0)
w._load_style()
app.processEvents()
shot("v3_12_light.png")
w._get_theme_name = orig
w._load_style()

w.close()
print("DONE", flush=True)
