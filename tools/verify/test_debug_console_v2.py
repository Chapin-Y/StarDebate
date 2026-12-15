"""调试台 V2 冒烟测试 — offscreen 实例化 + 数据层自检

运行:
    python tools/test_debug_console_v2.py

覆盖：
    - 数据层（LogEntry / WatchRuleRegistry / AIStatsCollector / SessionManager）
    - DebugConsoleWindow offscreen 实例化 + 三标签 + 三栏
    - 结构化日志追加与详情选中
    - AI 统计落盘回读
"""

TOOL_META = {
    "cmd": "dc",
    "desc": "调试台 V2 冒烟测试",
    "timeout": 120,
}

import os
import sys
import json
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_data_layer():
    from workers.diagnostics.debug_console.log_entry import LogEntry
    e = LogEntry.from_raw("[12:03:44.001] [INFO] [API] api_helper 启动")
    assert e.level == "INFO", e.level
    assert e.source == "API", e.source
    assert "[12:03:44.001]" in str(e), str(e)
    print("[OK] LogEntry.from_raw 解析正确")

    # WatchRuleRegistry（用临时配置路径避免污染真实配置）
    from workers.diagnostics.debug_console.watch_rule_registry import WatchRuleRegistry
    reg = WatchRuleRegistry.__new__(WatchRuleRegistry)  # 绕过单例
    reg._config_path = os.path.join(tempfile.gettempdir(), "test_watch_rules.json")
    reg._rules = []
    reg._listeners = []
    rid = reg.add_rule("api", "auth.login")
    assert rid, "add_rule 失败"
    agg = reg.aggregate([LogEntry.from_raw("[12:00:00.000] [INFO] [API] auth.login → 200 | 12ms")])
    assert agg["totals"]["targets"] >= 1, agg
    assert reg._rules[0]["name"] == "auth.login"
    print("[OK] WatchRuleRegistry 规则增删 + 聚合正确")

    # AIStatsCollector
    from workers.diagnostics.debug_console.ai_stats_collector import AIStatsCollector
    c = AIStatsCollector.__new__(AIStatsCollector)
    c._persistent = True
    c._stats_path = os.path.join(tempfile.gettempdir(), "test_ai_stats.json")
    c._totals = {"calls": 0, "success": 0, "failed": 0,
                 "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0.0}
    c._by_model = {}
    c._timeline = []
    c._dirty = False
    c.record_call(model="deepseek-chat", prompt_tokens=10, completion_tokens=5, duration_ms=120.0)
    snap = c.snapshot()
    assert snap["calls"] == 1 and snap["total_tokens"] == 15, snap
    assert c.flush(), "flush 失败"
    # 回读
    c2 = AIStatsCollector.__new__(AIStatsCollector)
    c2._persistent = True
    c2._stats_path = c._stats_path
    c2._totals = {"calls": 0, "success": 0, "failed": 0,
                  "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0.0}
    c2._by_model = {}
    c2._timeline = []
    c2._dirty = False
    c2._load()
    assert c2._totals["calls"] == 1, c2._totals
    print("[OK] AIStatsCollector 采集 + 落盘回读正确")

    # SessionManager
    from workers.diagnostics.debug_console.session_manager import SessionManager
    sm = SessionManager.__new__(SessionManager)
    sm._config_path = os.path.join(tempfile.gettempdir(), "test_sessions.json")
    sm._sessions = {}
    assert sm.save("review", {"theme": "notion_dark"})
    assert sm.load("review")["theme"] == "notion_dark"
    assert sm.delete("review")
    print("[OK] SessionManager 保存/读取/删除正确")


def test_window():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)

    from workers.diagnostics.debug_console.debug_console_window import DebugConsoleWindow
    w = DebugConsoleWindow(None)
    w.show()
    app.processEvents()

    # 四视图（命令 / 日志 / 监视 / 命令参考）+ 右侧详情抽屉
    assert len(w._nav_buttons) == 4, len(w._nav_buttons)
    assert w._stack.count() == 4, w._stack.count()
    assert w._current_view == 0

    # 结构化日志追加 + 详情选中
    before = len(w._log_mgr.structured_entries)
    w._log_mgr.info("测试日志", source="test", target="demo")
    app.processEvents()
    assert len(w._log_mgr.structured_entries) == before + 1
    last = w._log_mgr.structured_entries[-1]
    assert last.source == "test" and last.target == "demo", (last.source, last.target)

    # 切四视图
    for idx in (0, 1, 2, 3):
        w._switch_view(idx)
        app.processEvents()
        assert w._stack.currentIndex() == idx
        assert w._current_view == idx

    # 日志视图：.log 文件日志流；选中日志行 → 右侧详情抽屉显示
    w._switch_view(1)
    app.processEvents()
    w._log_stream.open_file(w._log_mgr.log_path)
    app.processEvents()
    if w._log_stream._list.count():
        w._log_stream._list.setCurrentRow(0)
        app.processEvents()
        assert w._log_detail.isVisible()

    # 命令执行：创建命令块 + 结构化输出 + 结果胶囊
    w._switch_view(0)
    w._cmd_input.setText("status")
    w._on_execute_command()
    app.processEvents()
    assert w._cmd_output.count() >= 1
    assert w._cmd_output._result_pill.isVisible()
    assert w._log_mgr.structured_entries[-1] is not None

    # 监视视图：总览 + 各类专属
    w._switch_view(2)
    w._monitor_view.show_overview()
    w._monitor_view.show_category("api")
    assert w._monitor_view.current_category() == "api"
    w._on_category_selected("function")
    app.processEvents()
    assert w._current_view == 2
    assert w._monitor_view.current_category() == "function"
    w._monitor_view.show_overview()
    assert w._monitor_view.current_category() == ""

    # AI 仪表盘（AI 分类页，含甜甜圈/堆叠条/面积图/表格）
    w._monitor_view.show_category("ai")
    app.processEvents()
    assert w._monitor_view.current_category() == "ai"

    # 级别筛选（多选）+ 搜索
    w._switch_view(1)
    w._on_levels_changed(["WARN"])
    assert w._logs_view.active_levels() == {"WARN"}
    w._on_levels_changed([])
    assert w._logs_view.active_levels() == set()
    w._on_level_filter(3)  # 兼容旧接口：WARN
    w._on_level_filter(0)  # 全部
    w._on_search_text("测试")
    w._on_search_text("")

    # 面板锚定显示（父级为窗口面板容器）
    w._ensure_panels()
    w._show_panel("export", w._btn_export)
    app.processEvents()
    assert w._panels["export"].isVisible()
    w._panels["export"].hide()
    w._show_panel("level", w._btn_level)
    app.processEvents()
    assert w._panels["level"].isVisible()
    w._panels["level"].hide()

    # 紧凑模式：窄于 1200px 自动收起
    w.resize(1000, 700)
    app.processEvents()
    assert w._compact is True
    w.resize(1296, 900)
    app.processEvents()
    assert w._compact is False

    # toast
    w._show_toast("测试提示", "12ms", ok=True)
    app.processEvents()

    w.close()
    app.processEvents()
    print("[OK] 窗口四视图 + 命令输出/日志/监视/图表/筛选/面板/toast/紧凑模式 正常")


if __name__ == "__main__":
    test_data_layer()
    test_window()
    print("\n全部冒烟测试通过")
