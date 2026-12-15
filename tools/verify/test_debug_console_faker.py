"""调试台 V2 假数据测试工具 — 随机数据 + 22 个 UI state 逐屏截图。

用法:
    python tools/test_debug_console_faker.py                    # 全部 22 个 state
    python tools/test_debug_console_faker.py --seed 42          # 固定随机种子（可复现）
    python tools/test_debug_console_faker.py --states 1,2,17    # 只跑指定 state
    python tools/test_debug_console_faker.py --list             # 列出所有 state
    python tools/test_debug_console_faker.py --out 临时文件/faker

输出:
    <out>/state_01_日志默认.png ... state_22_详情侧栏折叠.png

注意:
    - 必须使用真实 Windows 平台（offscreen 不加载中文字体，截图只剩色块）
    - 窗口移到屏幕外 (-4000,-4000)，不干扰桌面
    - 随机数据用 seed 保证可复现；每次运行（默认 seed=0 时用时间戳）覆盖边界情况
"""

from __future__ import annotations

TOOL_META = {
    "cmd": "fake",
    "desc": "调试台假数据 22 态截图",
    "timeout": 300,
}

import argparse
import os
import random
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_ROOT))

from workers.diagnostics.debug_console.ai_stats_collector import AIStatsCollector
AIStatsCollector.use_ephemeral_instance()

STATE_NAMES = {
    1: "日志默认", 2: "监视总览", 3: "命令参考", 4: "监视API", 5: "监视AI",
    6: "监视变量", 7: "监视函数", 8: "监视插件", 9: "日志筛选DEBUG",
    10: "日志筛选INFO", 11: "日志筛选WARN", 12: "日志筛选ERROR",
    13: "日志搜索聚焦", 14: "日志暂停", 15: "自动滚动关闭", 16: "清空空状态",
    17: "导出面板", 18: "配置面板", 19: "命令历史", 20: "命令执行中",
    21: "命令执行成功", 22: "详情侧栏折叠",
}


# ═══════════════════════════════════════════════════════════
#  假数据生成器
# ═══════════════════════════════════════════════════════════

class FakeDataGenerator:
    """随机假数据生成器（固定 seed 可复现）。"""

    LEVELS = ["DEBUG", "INFO", "WARN", "ERROR"]
    CATEGORIES = ["VAR", "FUNC", "PLUGIN", "API", "AI"]
    TARGETS = {
        "VAR": ["session.user", "config.theme", "app.debug_mode", "cache.size"],
        "FUNC": ["auth.login()", "parse_args()", "render_panel()", "fetch_data()"],
        "PLUGIN": ["PluginManager.load", "debate_claw.init", "timer_plugin.start"],
        "API": ["/api/state", "/v1/chat/completions", "/v1/models", "/api/plugin"],
        "AI": ["ai_analysis", "speech_writer", "ai_expand", "call_ai"],
    }
    MODELS = ["deepseek-chat", "gpt-4o", "claude-3-opus", "qwen-plus"]
    COMMANDS = [
        "help", "status", "log level INFO", "monitor status", "theme list",
        "plugin list", "api test", "config show", "check all", "version",
    ]

    def __init__(self, seed: int | None = None):
        self._rng = random.Random(seed if seed is not None else int(time.time()))
        self.seed = seed

    # 按类别定制消息模板，保证 target 与内容语义一致
    CATEGORY_MESSAGES = {
        "VAR": [
            "变量更新 = {{'id': {n}, 'name': 'user{n}'}}",
            "配置变更 → notion_dark",
            "状态写入 → True",
        ],
        "FUNC": [
            "调用完成 → 返回({d}ms): ok",
            "函数异常({d}ms): timeout",
            "执行成功 | {d}ms",
        ],
        "PLUGIN": [
            "插件加载成功 | {d}ms",
            "插件 ai-assist v2.1 加载失败",
            "已启用 | {d}ms",
        ],
        "API": [
            "/api/state → 200 | {d}ms",
            "响应延迟 {d}ms，超过阈值 300ms",
            "网络错误 | timeout",
        ],
        "AI": [
            "ai_analysis → 成功 | {d}ms | 输出 1280 字",
            "call_ai → 失败 | {d}ms | 超时",
            "speech_writer → 成功 | {d}ms",
        ],
    }

    def log_entries(self, n: int = 8) -> list[tuple]:
        """生成 n 条 (level, message) 日志条目（target 与内容语义一致）。"""
        result = []
        for _ in range(n):
            lvl = self._rng.choice(self.LEVELS)
            cat = self._rng.choice(self.CATEGORIES)
            target = self._rng.choice(self.TARGETS[cat])
            duration = self._rng.choice([0, 1, 12, 34, 128, 428, 3456])
            n_val = self._rng.randint(1000, 9999)
            tmpl = self._rng.choice(self.CATEGORY_MESSAGES[cat])
            body = tmpl.format(d=duration, n=n_val)
            result.append((lvl, f"[{cat}] {target} → {body}"))
        return result

    def ai_stats(self, n: int = 12):
        """生成 n 条 AI 调用记录，返回 (stats_dict, timeline)。"""
        stats = []
        for i in range(n):
            stats.append({
                "model": self._rng.choice(self.MODELS),
                "prompt_tokens": self._rng.randint(100, 8000),
                "completion_tokens": self._rng.randint(50, 4000),
                "duration_ms": self._rng.uniform(100, 5000),
                "success": self._rng.random() > 0.15,
            })
        return stats

    def commands(self, n: int = 8) -> list[str]:
        """生成 n 条命令历史。"""
        return [self._rng.choice(self.COMMANDS) for _ in range(n)]

    def keyword(self) -> str:
        """生成一个用于搜索的关键词（保证至少匹配部分日志）。"""
        return self._rng.choice(["PluginManager", "api", "ai", "session", "成功"])


# ═══════════════════════════════════════════════════════════
#  State Runners
# ═══════════════════════════════════════════════════════════

class StateRunner:
    """构造 22 个 UI state 并截图。"""

    def __init__(self, win, faker: FakeDataGenerator, out_dir: Path, app):
        self.w = win
        self.faker = faker
        self.out = out_dir
        self.app = app

    def _pump(self, n=3):
        for _ in range(n):
            self.app.processEvents()

    def shot(self, state_id: int, keep_toast: bool = False):
        name = STATE_NAMES[state_id]
        path = self.out / f"state_{state_id:02d}_{name}.png"
        if not keep_toast:
            self.w._hide_toast()
        self._pump(4)
        self.w.grab().save(str(path))
        print(f"  [OK] state {state_id:02d} {name} -> {path.name}", flush=True)

    def reset(self):
        """重置到干净的默认状态（每个 state 前调用）。"""
        w = self.w
        w._log_stream.set_paused(False)
        w._log_stream.set_search("")
        w._log_stream.set_levels([])
        w._switch_tab(0)
        w._cmd_output.clear()
        w._log_detail.hide()
        for p in w._panels.values():
            p.hide()
        w._hide_toast()
        w._cmd_progress.setVisible(False)
        self._pump(2)

    def fill_logs(self, n: int = 8):
        """灌入随机日志。"""
        for lvl, msg in self.faker.log_entries(n):
            self.w._log_mgr.log(lvl, msg)
        # 监视树是 600ms 防抖刷新的，截图前需强制刷新（绕过防抖）
        self.w._monitor_debounce.stop()
        self.w._refresh_monitor_data()
        self._pump(2)

    def fill_ai_stats(self, n: int = 12):
        """灌入随机 AI 统计。"""
        from workers.diagnostics.debug_console.ai_stats_collector import AIStatsCollector
        c = AIStatsCollector.instance()
        for s in self.faker.ai_stats(n):
            c.record_call(**s)
        self.w._refresh_monitor_data()
        self._pump(2)

    def fill_history(self, n: int = 8):
        self.w._cmd_handler._history = self.faker.commands(n)

    # ── 各 state ──────────────────────────────────────────

    def state_01(self):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(6)
        self.w._log_stream.open_file(self.w._log_mgr.log_path)
        self._pump(2)
        if self.w._log_stream._list.count():
            self.w._log_stream._list.setCurrentRow(0)
        self.shot(1)

    def state_02(self):
        self.reset()
        self.fill_logs(7)
        self.w._switch_tab(2)
        self.w._monitor_view.show_overview()
        self.shot(2)

    def state_03(self):
        self.reset()
        self.w._switch_tab(3)
        self.shot(3)

    def state_04(self):
        self.reset()
        self.fill_logs(6)
        self.w._switch_tab(2)
        self.w._monitor_view.show_category("api")
        self.shot(4)

    def state_05(self):
        self.reset()
        self.fill_ai_stats(8)
        self.w._switch_tab(2)
        self.w._monitor_view.show_category("ai")
        self.shot(5)

    def state_06(self):
        self.reset()
        self.fill_logs(5)
        self.w._switch_tab(2)
        self.w._monitor_view.show_category("variable")
        self.shot(6)

    def state_07(self):
        self.reset()
        self.fill_logs(5)
        self.w._switch_tab(2)
        self.w._monitor_view.show_category("function")
        self.shot(7)

    def state_08(self):
        self.reset()
        self.fill_logs(5)
        self.w._switch_tab(2)
        self.w._monitor_view.show_category("plugin")
        self.shot(8)

    def _state_level(self, state_id: int, level: str):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(8)
        self.w._log_stream.open_file(self.w._log_mgr.log_path)
        self._pump(2)
        self.w._log_stream.set_levels([level])
        self.shot(state_id)

    def state_09(self): self._state_level(9, "DEBUG")
    def state_10(self): self._state_level(10, "INFO")
    def state_11(self): self._state_level(11, "WARN")
    def state_12(self): self._state_level(12, "ERROR")

    def state_13(self):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(8)
        self.w._log_stream.open_file(self.w._log_mgr.log_path)
        self._pump(2)
        kw = self.faker.keyword()
        self.w._log_stream.set_search(kw)
        self.shot(13)

    def state_14(self):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(4)
        self.w._log_stream.open_file(self.w._log_mgr.log_path)
        self._pump(2)
        self.w._log_stream.set_paused(True)
        self.fill_logs(3)  # 暂停期间缓存
        self.shot(14)

    def state_15(self):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(5)
        self.w._on_auto_scroll(False)
        self.shot(15, keep_toast=True)

    def state_16(self):
        self.reset()
        self.w._switch_tab(1)
        self.w._log_stream.open_file("")
        self.shot(16)

    def state_17(self):
        self.reset()
        self.fill_logs(6)
        self.w._ensure_panels()
        self.w._show_panel("export", self.w._btn_export)
        self.shot(17)

    def state_18(self):
        self.reset()
        self.fill_logs(5)
        self.w._ensure_panels()
        self.w._show_panel("session", self.w._btn_session_menu)
        self.shot(18)

    def state_19(self):
        self.reset()
        self.fill_logs(5)
        self.fill_history(10)
        self.w._ensure_panels()
        self.w._show_panel("history", self.w._btn_history)
        self.shot(19)

    def state_20(self):
        self.reset()
        self.fill_logs(5)
        self.w._cmd_progress.setVisible(True)
        self.shot(20)

    def state_21(self):
        self.reset()
        self.fill_logs(5)
        self.w._show_toast("watch.add ai.call 已注册监视目标", "耗时 12ms · 监视目标 8 项", True)
        self.shot(21, keep_toast=True)

    def state_22(self):
        self.reset()
        self.w._switch_tab(1)
        self.fill_logs(5)
        self.w._log_stream.open_file(self.w._log_mgr.log_path)
        self._pump(2)
        if self.w._log_stream._list.count():
            self.w._log_stream._list.setCurrentRow(0)
            self.w._log_detail._on_collapse()
        self.shot(22)

    RUNNERS = {
        1: state_01, 2: state_02, 3: state_03, 4: state_04, 5: state_05,
        6: state_06, 7: state_07, 8: state_08, 9: state_09, 10: state_10,
        11: state_11, 12: state_12, 13: state_13, 14: state_14, 15: state_15,
        16: state_16, 17: state_17, 18: state_18, 19: state_19, 20: state_20,
        21: state_21, 22: state_22,
    }

    def run(self, state_ids: list[int]):
        for sid in state_ids:
            try:
                self.reset()
                self.RUNNERS[sid](self)
            except Exception as e:
                print(f"  [FAIL] state {sid:02d} {STATE_NAMES[sid]}: {e}", flush=True)
                import traceback
                traceback.print_exc()


# ═══════════════════════════════════════════════════════════
#  CLI
# ═══════════════════════════════════════════════════════════

def parse_args():
    p = argparse.ArgumentParser(description="调试台 V2 假数据测试工具（随机数据 + 22 state 截图）")
    p.add_argument("--seed", type=int, default=None,
                   help="随机种子（固定后可复现；默认用当前时间戳）")
    p.add_argument("--out", default=str(_ROOT / "临时文件" / "faker_shots"),
                   help="截图输出目录")
    p.add_argument("--states", default="",
                   help="只运行指定 state，逗号分隔（如 1,2,17）；默认全部")
    p.add_argument("--list", action="store_true", help="列出所有 state 并退出")
    return p.parse_args()


def main():
    args = parse_args()

    if args.list:
        print("22 个 UI state:")
        for i, name in STATE_NAMES.items():
            print(f"  {i:02d}. {name}")
        return

    if args.states:
        state_ids = [int(x) for x in args.states.split(",") if x.strip()]
        state_ids = [s for s in state_ids if s in STATE_NAMES]
    else:
        state_ids = list(STATE_NAMES.keys())

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 真实平台 + 字体
    from PyQt5.QtWidgets import QApplication
    from PyQt5.QtGui import QFontDatabase
    app = QApplication.instance() or QApplication(sys.argv)
    font_path = _ROOT / "style" / "font" / "HarmonyOS_SansSC" / "HarmonyOS_SansSC_Regular.ttf"
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))

    from workers.diagnostics.debug_console.debug_console_window import DebugConsoleWindow
    win = DebugConsoleWindow(None)
    win.resize(1296, 900)
    win.move(-4000, -4000)
    win.show()
    app.processEvents()

    faker = FakeDataGenerator(args.seed)
    print(f"假数据测试: seed={faker.seed}, states={len(state_ids)}, out={out_dir}", flush=True)

    runner = StateRunner(win, faker, out_dir, app)
    runner.run(state_ids)

    win.close()
    print(f"完成，截图保存在 {out_dir}", flush=True)


if __name__ == "__main__":
    main()
