"""监视总览改版回归测试

覆盖：
    1. top_targets 排序（次数降序、同次数按最近时间降序）
    2. aggregate 的 totals.events 口径
    3. 总览三卡：命中事件 / 活跃目标 / 异常事件
    4. 分类分布：目标数（去重）/ 事件命中次数
    5. Top 5 渲染、默认选中第 1 行、点击信号
    6. 空状态显示
    7. 详情栏：去冗余、历史耗时行（>0 才显示）、最近记录分区、chip 上下文

用法：python tools/test_watch_overview.py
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
    tmp = tempfile.mkdtemp(prefix="watch_overview_")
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

    from workers.diagnostics.debug_console.watch_event_bus import (
        WatchEventBus, WatchEvent,
    )
    from workers.diagnostics.debug_console.watch_rule_registry import (
        WatchRuleRegistry,
    )
    from workers.diagnostics.debug_console.widgets.monitor_overview_widget import (
        MonitoringView,
    )
    from workers.diagnostics.debug_console.widgets.log_detail_widget import (
        LogDetailWidget,
    )
    from workers.diagnostics.debug_console.log_entry import LogEntry

    bus = WatchEventBus.instance(tmp)
    bus.clear_session()

    print("\n[1] 事件与聚合口径")
    fn_targets = ["material_pool:build_panel", "debate_claw:on_enable",
                  "crash_simulator:on_enable"]
    for i in range(9):
        bus.emit_event("function", fn_targets[i % 3], "None", 0.0, True,
                       f"[FUNC] {fn_targets[i % 3]}")
    for i in range(4):
        bus.emit_event("plugin", ["DebateClaw", "崩溃模拟器"][i % 2],
                       "加载成功", 0.0, True, "[PLUGIN] ok")

    events = bus.events()
    agg = bus.aggregate(events)
    check("事件总数=13", agg["totals"]["events"] == 13,
          str(agg["totals"]))
    check("目标总数=5", agg["totals"]["targets"] == 5, str(agg["totals"]))
    check("异常数=0", agg["totals"]["anomalies"] == 0, str(agg["totals"]))

    print("\n[2] Top 5 排序")
    top = bus.top_targets(5, events=events)
    check("Top5 长度=5", len(top) == 5, str(len(top)))
    check("榜首为最近的 3 次目标",
          top[0][1] == "crash_simulator:on_enable", str(top[0]))
    check("次数降序", [t[2] for t in top] == [3, 3, 3, 2, 2],
          str([t[2] for t in top]))

    print("\n[3] 总览页渲染")
    reg = WatchRuleRegistry.instance()
    reg._config_path = os.path.join(tmp, "config", "debug_console.json")
    reg._rules = []

    view = MonitoringView(reg)
    auto = []
    view.auto_target_selected.connect(lambda c, n: auto.append((c, n)))
    view.refresh(events=events)

    check("命中事件卡=13", view._ov_events._val_lbl.text() == "13",
          view._ov_events._val_lbl.text())
    check("活跃目标卡=5", view._ov_targets._val_lbl.text() == "5",
          view._ov_targets._val_lbl.text())
    check("异常事件卡=0", view._ov_anom._val_lbl.text() == "0",
          view._ov_anom._val_lbl.text())
    check("分类分布-函数=3 目标 / 9 次",
          view._ov_cat_labels["function"].text() == "3 目标 / 9 次",
          view._ov_cat_labels["function"].text())
    check("分类分布-变量=0 目标 / 0 次",
          view._ov_cat_labels["variable"].text() == "0 目标 / 0 次",
          view._ov_cat_labels["variable"].text())
    check("Top5 行数=5", view._top5.count() == 5, str(view._top5.count()))
    check("默认选中第 1 行",
          view._selected_target == ("function", "crash_simulator:on_enable"),
          str(view._selected_target))
    check("自动选中信号只发一次",
          auto == [("function", "crash_simulator:on_enable")], str(auto))

    print("\n[4] Top 5 点击")
    got = []
    view.target_activated.connect(lambda c, n: got.append((c, n)))
    item = view._top5._list.item(1)
    data = item.data(0x0100)  # Qt.UserRole
    view._top5._on_item_clicked(item)
    check("点击第 2 行发出 (cat, name)",
          got == [(data[0], data[1])], str(got))
    check("点击后选中态更新", view._selected_target == (data[0], data[1]),
          str(view._selected_target))

    print("\n[5] 空状态")
    bus.clear_session()
    view2 = MonitoringView(reg)
    view2.refresh(events=[])
    check("无数据 Top5 行数=0", view2._top5.count() == 0,
          str(view2._top5.count()))
    check("空状态容器可见", not view2._top5._empty.isHidden())
    check("列表已隐藏", view2._top5._list.isHidden())
    check("三卡归零",
          view2._ov_events._val_lbl.text() == "0"
          and view2._ov_targets._val_lbl.text() == "0")

    print("\n[6] 详情栏去冗余与新增分区")
    detail = LogDetailWidget()
    hist = [
        WatchEvent(ts=1796375729.0, category="function",
                   target="material_pool:build_panel", value='"', success=True),
        WatchEvent(ts=1796375472.0, category="function",
                   target="material_pool:build_panel", value='"', success=True),
    ]
    summary = {
        "total": 2, "errors": 0, "duration_ms": 128.0,
        "first_ts": 1796375472.0, "last_ts": 1796375729.0,
        "session_total": 1,
    }
    detail.show_monitor(
        "function", "material_pool:build_panel",
        {"count": 1, "duration_ms": 0, "value": "None",
         "latest": "[FUNC] material_pool:build_panel → 返回(0ms): None"},
        history=hist, summary=summary)

    msg = detail._msg.text()
    check("消息含本次命中", "本次命中 1 次" in msg, msg)
    check("消息含历史累计", "历史累计 2 次" in msg, msg)
    check("消息不再含「最新:」重复段", "最新:" not in msg, msg)
    check("耗时 0 时不写累计耗时行", "累计耗时" not in msg, msg)
    check("历史耗时行显示", not detail._dur_chip.isHidden())
    check("历史耗时文本=128 ms",
          "128" in detail._dur_chip.text(), detail._dur_chip.text())
    check("最近记录分区显示", not detail._records_lbl.isHidden())
    check("最近记录含两条", detail._records_lbl.text().count("\n") == 1,
          detail._records_lbl.text())
    check("上下文 chip 只有一个", detail._ctx_box.count() == 1,
          str(detail._ctx_box.count()))

    chip = detail._ctx_box.itemAt(0).widget()
    check("chip objectName 正确",
          chip.objectName() == "debugContextChip", chip.objectName())

    print("\n[7] 耗时 0 / 日志详情回退")
    detail.show_monitor("api", "/api/x",
                        {"count": 1, "duration_ms": 0},
                        history=[], summary={"total": 0})
    check("无历史耗时不显示耗时行", detail._dur_chip.isHidden())
    check("无历史记录不显示记录区", detail._records_lbl.isHidden())

    detail.set_entry(LogEntry.from_raw("[12:00:00.000] [INFO] hello"))
    check("日志详情隐藏耗时行", detail._dur_chip.isHidden())
    check("日志详情隐藏记录区", detail._records_lbl.isHidden())
    check("日志详情恢复编号卡片", detail._ctx_box.count() >= 1,
          str(detail._ctx_box.count()))

    print(f"\n全部通过：{len(PASSED)} 项\n")


if __name__ == "__main__":
    main()
