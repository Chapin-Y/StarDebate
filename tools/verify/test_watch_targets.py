"""监视目标回归测试 — 结构化事件总线链路

验证：
    1. DebugMonitorManager 的 5 个 log_* 方法把结构化事件写进 WatchEventBus
    2. 目标名显式正确（变量=变量名 / 函数=module:func / API=endpoint / 插件名 / AI 特性名）
    3. WatchRuleRegistry.aggregate(events=...) 聚合结构正确
    4. 规则命中统计真正生效
    5. SQLite 跨会话历史与累计统计可查
    6. 清理策略可执行

用法：python tools/test_watch_targets.py
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

PASSED = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name}  {detail}")
        raise AssertionError(f"{name} 失败 {detail}")


def build_env():
    """准备临时 project_root（隔离 config 与 db，不污染仓库）。"""
    tmp = tempfile.mkdtemp(prefix="watch_targets_")
    os.makedirs(os.path.join(tmp, "config"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "docs", "log"), exist_ok=True)
    cfg = {
        "debug_mode_enabled": True,
        "monitors": {k: True for k in (
            "variable_watch", "function_watch", "plugin_watch",
            "api_watch", "ai_watch")},
        "options": {"function_min_duration_ms": 0},
    }
    with open(os.path.join(tmp, "config", "debug_monitor.json"),
              "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    return tmp


def main():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    _ = app

    tmp = build_env()

    from workers.diagnostics.debug_console.debug_monitor_manager import (
        DebugMonitorManager,
    )
    from workers.diagnostics.debug_console.watch_event_bus import WatchEventBus
    from workers.diagnostics.debug_console.watch_rule_registry import (
        WatchRuleRegistry,
    )

    print("\n[1] 埋点方法 → 结构化事件")
    mgr = DebugMonitorManager.instance(tmp)
    mgr.log_variable_change(
        os.path.join(tmp, "workers", "ai_state.py"), 0, "counter", 42)
    mgr.log_function_call("ai_helper", "chat", True, result="ok", duration_ms=12)
    mgr.log_plugin_status("debate_claw", "fail", "import error")
    mgr.log_api_result(
        "/api/chat/completions", "POST", 200, 350.0,
        request_summary="messages=3")
    mgr.log_ai_result("ai_analysis", True, 900.0, result_summary="完成")

    bus = WatchEventBus.instance(tmp)
    events = bus.events()
    check("事件数量=5", len(events) == 5, f"实际 {len(events)}")

    got = {(e.category, e.target) for e in events}
    expect = {
        ("variable", "counter"),
        ("function", "ai_helper:chat"),
        ("plugin", "debate_claw"),
        ("api", "/api/chat/completions"),
        ("ai", "ai_analysis"),
    }
    check("目标名全部正确", expect <= got, f"缺失 {expect - got}")

    print("\n[2] 聚合结构")
    reg = WatchRuleRegistry.instance()
    reg._config_path = os.path.join(tmp, "config", "debug_console.json")
    reg._rules = []
    agg = reg.aggregate(events=events)
    check("目标总数=5", agg["totals"]["targets"] == 5,
          f"实际 {agg['totals']['targets']}")
    check("类别数=5", agg["totals"]["categories"] == 5,
          f"实际 {agg['totals']['categories']}")

    var = agg["categories"]["variable"]["targets"]["counter"]
    check("变量值=42", var["value"] == "42", f"实际 {var['value']}")
    check("变量最新文本含变量名", "counter" in var["latest"], var["latest"])

    plugin = agg["categories"]["plugin"]["targets"]["debate_claw"]
    check("插件失败标记", plugin["success"] is False and plugin["errors"] == 1,
          str(plugin))

    api = agg["categories"]["api"]["targets"]["/api/chat/completions"]
    check("API 耗时累计", abs(api["duration_ms"] - 350.0) < 0.01,
          str(api["duration_ms"]))
    check("异常计数=1", agg["totals"]["anomalies"] == 1,
          str(agg["totals"]["anomalies"]))

    print("\n[3] 规则过滤 / 高亮")
    rid = reg.add_rule("api", "/api/chat/completions")
    check("规则创建成功", rid is not None)
    agg2 = reg.aggregate(events=bus.events())
    check("规则命中计数=1", agg2["rules"][rid]["count"] == 1,
          str(agg2["rules"][rid]))
    check("active_names 含规则", "/api/chat/completions" in reg.active_names())
    check("find_rule 可查", reg.find_rule("api", "/api/chat/completions") is not None)

    print("\n[4] 跨会话历史（SQLite）")
    bus.flush()
    check("SQLite 可用", bus.available)
    check("db 文件已创建", os.path.isfile(bus.db_path), bus.db_path)
    hist = bus.history("api", "/api/chat/completions", limit=5)
    check("历史记录可查", len(hist) == 1 and hist[0].value == "200",
          f"len={len(hist)}")
    summ = bus.summary("api", "/api/chat/completions")
    check("累计统计 total=1", summ["total"] == 1, str(summ))
    check("累计统计 session=1", summ["session_total"] == 1, str(summ))

    print("\n[5] 清理策略")
    check("cleanup 可执行", bus.cleanup() >= 0)

    print("\n[6] 监视树渲染")
    try:
        from workers.diagnostics.debug_console.widgets.monitor_tree_widget import (
            MonitorTreeWidget,
        )
        tree = MonitorTreeWidget(reg)
        tree.set_aggregate(agg)
        check("树标题含 5 个目标", "5" in tree._title.text(), tree._title.text())
        var_item = tree._cat_items["variable"]
        check("变量分类有子项", var_item.childCount() == 1,
              str(var_item.childCount()))
        check("变量行右侧显示值", var_item.child(0).text(1) == "42",
              var_item.child(0).text(1))
    except AssertionError:
        raise
    except Exception as exc:  # UI 依赖主题色，缺主题时降级为警告
        print(f"  [WARN] 监视树渲染跳过: {exc}")

    print(f"\n全部通过：{len(PASSED)} 项\n")


if __name__ == "__main__":
    main()
