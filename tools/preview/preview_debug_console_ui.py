"""调试台 V2 界面预览 / 视觉回归截图工具。

用法:
    python tools/preview_debug_console_ui.py

输出到 临时文件/shots/ 下的 10 张状态截图（日志 / 监视总览 / 变量 / API /
AI 仪表盘 / 命令参考 / 导出 / 级别筛选 / 历史 / toast）。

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
w.resize(1180, 820)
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
]
for lvl, src, msg in SAMPLES:
    w._log_mgr.log(lvl, f"[{src}] {msg}")
app.processEvents()

if w._log_output._list.count() > 0:
    w._log_output._list.setCurrentRow(4)
app.processEvents()

# 造 AI 统计数据，让仪表盘有内容
c = AIStatsCollector.instance()
for i in range(8):
    c.record_call(model="deepseek-chat" if i % 2 == 0 else "gpt-4o",
                  prompt_tokens=1200 + i * 50, completion_tokens=600 + i * 30,
                  duration_ms=800 + i * 120, success=(i != 5))
w._refresh_monitor_data()
app.processEvents()


def shot(name: str, keep_toast: bool = False):
    if not keep_toast:
        w._hide_toast()
    for _ in range(3):
        app.processEvents()
    w.grab().save(os.path.join(OUT, name))
    print("saved", name, flush=True)


shot("v2_01_log.png")
w._switch_tab(1); shot("v2_02_monitor_overview.png")
w._monitor_view.show_category("variable"); shot("v2_06_monitor_var.png")
w._monitor_view.show_category("api"); shot("v2_04_monitor_api.png")
w._monitor_view.show_category("ai"); shot("v2_23_ai_dashboard.png")
w._switch_tab(2); shot("v2_03_cmd_ref.png")

w._switch_tab(0)
w._ensure_panels()
w._on_open_export(); shot("v2_17_export.png")
w._panels["export"].hide()
w._show_panel("level", w._btn_level); shot("v2_09_level.png")
w._panels["level"].hide()
w._on_open_history(); shot("v2_19_history.png")
w._panels["history"].hide()
w._show_toast("watch.add ai.call 已注册监视目标", "耗时 12ms · 监视目标 8 项", True)
shot("v2_21_toast.png", keep_toast=True)

# 4 个新增交互态
w._log_output.set_paused(True)
shot("v2_14_paused.png")
w._log_output.set_paused(False)

w._log_output.set_search("PluginManager")
shot("v2_13_search_result.png")
w._log_output.set_search("")

w._cmd_progress.setVisible(True)
shot("v2_20_executing.png")
w._cmd_progress.setVisible(False)

w._on_auto_scroll(False)
shot("v2_15_autoscroll_off.png")
w._on_auto_scroll(True)

w.close()
print("DONE", flush=True)
