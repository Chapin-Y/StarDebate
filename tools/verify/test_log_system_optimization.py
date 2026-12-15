"""日志系统优化回归测试

覆盖：
  1. 统一脱敏（路径/密钥/API 端点保留/traceback）
  2. LogManager 批量 flush、ERROR 即时 flush、内存上限、写盘脱敏
  3. LogClient 有界队列丢弃计数、关键级别应急直写、运行时快照消息
  4. RuntimeStateWriter 快照字段与原子写、脱敏
  5. 起居注线程本地栈隔离、slow_only 过滤、args 仅类型、API 子上下文
  6. SystemHealthMonitor 五段式崩溃报告（含 [STATE]）
  7. DebugMonitor 文本不再进日志队列（结构化仍进 WatchEventBus）

用法：python tools/verify/test_log_system_optimization.py
"""

import json
import os
import queue as queue_mod
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

PASSED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name}  {detail}")
        raise AssertionError(f"{name} 失败 {detail}")


class FakeQueue:
    """模拟 multiprocessing.Queue（支持有界 Full）。"""

    def __init__(self, maxsize=0):
        self._q = queue_mod.Queue(maxsize=maxsize)
        self.closed = False

    def put_nowait(self, item):
        self._q.put_nowait(item)

    def get_nowait(self):
        return self._q.get_nowait()

    def get(self, timeout=None):
        return self._q.get(timeout=timeout)

    def qsize(self):
        return self._q.qsize()

    def drain(self):
        items = []
        while True:
            try:
                items.append(self._q.get_nowait())
            except queue_mod.Empty:
                break
        return items


def test_sanitizer():
    print("\n[1] 统一脱敏")
    from workers.diagnostics.debug_console.log_sanitizer import (
        sanitize_text, sanitize_traceback, sanitize_obj,
    )
    root = r"E:\StarDebate"
    s = sanitize_text(r"日志文件: E:\StarDebate\docs\log\x.log", root)
    check("应用根目录脱敏", "<APP>" in s and "StarDebate" not in s and "x.log" in s, s)
    s = sanitize_text(r"open E:\Users\Li\Documents\我的项目\proj.stdb", root)
    check("项目路径脱敏", "<project:proj.stdb>" in s and "我的项目" not in s, s)
    s = sanitize_text("key sk-abcdefghijklmnopqrstuvwxyz123456", root)
    check("sk- 密钥脱敏", "abcdefghij" not in s and "sk-***" in s, s)
    s = sanitize_text("Authorization: Bearer abcdef1234567890", root)
    check("Bearer 脱敏", "abcdef1234567890" not in s, s)
    s = sanitize_text("api_key=super_secret_value", root)
    check("api_key= 脱敏", "super_secret_value" not in s, s)
    s = sanitize_text("[API] POST /v1/chat/completions -> 200", root)
    check("API 端点保持原样", "/v1/chat/completions" in s, s)
    tb = 'Traceback (most recent call last):\n  File "C:\\Users\\alice\\proj\\x.py", line 3, in run\n    foo()'
    stb = sanitize_traceback(tb, root)
    check("traceback 保留文件名/行号", 'File "x.py", line 3' in stb, stb)
    check("traceback 去除目录", "Users" not in stb and "proj" not in stb, stb)
    obj = sanitize_obj({"a": r"E:\StarDebate\x.json", "b": ["sk-1234567890abcdef"]}, root)
    check("结构化 dict 脱敏", "<APP>" in obj["a"] and "1234567890" not in obj["b"][0], str(obj))
    # 幂等
    once = sanitize_text(r"E:\StarDebate\a\b", root)
    twice = sanitize_text(once, root)
    check("脱敏幂等", once == twice, f"{once!r} != {twice!r}")


def test_log_manager():
    print("\n[2] LogManager 批量写入与内存上限")
    from workers.diagnostics.debug_console.log_manager import LogManager
    tmp = tempfile.mkdtemp(prefix="logmgr_")
    mgr = LogManager(tmp)
    mgr.info("第一条 E:\\StarDebate\\secret_path\\a.txt")
    # 200ms 内应缓冲未落盘（或已由定时线程落盘），不强制断言未落盘
    for i in range(63):
        mgr.info(f"批量 {i}")
    # 第 64 条触发 flush
    mgr.info("批量 63")
    mgr.flush()
    with open(mgr.log_path, encoding="utf-8") as f:
        content = f.read()
    check("批量日志已落盘", "批量 63" in content and "第一条" in content, content[:100])
    check("写盘文本已脱敏", "secret_path" not in content and "<project:a.txt>" in content,
          content[:120])

    # ERROR 即时 flush（不调用手动 flush）
    mgr.error("关键错误立即落盘")
    with open(mgr.log_path, encoding="utf-8") as f:
        check("ERROR 立即落盘", "关键错误立即落盘" in f.read())

    # 内存环形上限
    for i in range(2200):
        mgr.info(f"环形 {i}")
    check("内存条目有上限", mgr.get_entry_count() <= mgr.MAX_MEMORY_ENTRIES,
          str(mgr.get_entry_count()))
    check("structured_entries 有上限", len(mgr.structured_entries) <= mgr.MAX_MEMORY_ENTRIES)
    mgr.close()


def test_log_client_queue():
    print("\n[3] LogClient 有界队列 / 丢弃计数 / 应急直写")
    from star_debate_log import LogClient
    tmp = tempfile.mkdtemp(prefix="logcli_")
    log_path = os.path.join(tmp, "debug_test.log")
    q = FakeQueue(maxsize=2)
    lc = LogClient(q, log_path)
    try:
        lc.info("信息1")
        lc.info("信息2")
        lc.info("信息3")  # 队列满 → 丢弃 INFO
        check("INFO 满载被丢弃并计数", lc.dropped_log_count == 1,
              str(lc.dropped_log_count))
        lc.error("关键错误")  # 队列满 → 应急直写
        with open(log_path, encoding="utf-8") as f:
            content = f.read()
        check("ERROR 满载应急直写", "关键错误" in content, content)
        # 密钥脱敏进入队列与环缓冲
        items = q.drain()
        lc.info("token=sk-abcdefghijklmnop")
        msgs = [i.get("message", "") for i in q.drain()]
        check("队列消息已脱敏", all("abcdefghijklmnop" not in m for m in msgs), str(msgs))
        ring = lc.dump_ring_buffer()
        check("环缓冲无明文密钥", all("abcdefghijklmnop" not in str(r) for r in ring))

        # 运行时上下文与快照消息
        lc.set_runtime_context(phase="运行中", project=r"E:\StarDebate\proj")
        lc._send_runtime_snapshot()
        snaps = [i for i in q.drain() if i.get("type") == "runtime_snapshot"]
        check("发送 runtime_snapshot", len(snaps) == 1, str(snaps))
        check("快照含起居注字段", "chronicle_snapshot" in snaps[0] and "ring_buffer_data" in snaps[0])
        check("has queue_size", lc.queue_size() in (0, 1, 2, 3))

        # 心跳更新
        lc.heartbeat()
        check("心跳更新时间戳", lc._last_ping_ts > 0)
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_runtime_state():
    print("\n[4] RuntimeStateWriter 快照与原子写")
    from star_debate_log import LogClient
    from workers.diagnostics.debug_console.runtime_state import RuntimeStateWriter
    tmp = tempfile.mkdtemp(prefix="rtstate_")
    q = FakeQueue()
    lc = LogClient(q, os.path.join(tmp, "debug_test.log"))
    try:
        lc.set_runtime_context(
            phase="运行中", version="6.8.0-beta.6", theme="notion_dark",
            project=r"D:\Users\Li\Documents\我的辩论项目", debate="debate_001.json",
            page="辩论详情",
        )
        writer = RuntimeStateWriter(lc, tmp)
        snap = writer.build_snapshot()
        for key in ("lifecycle", "context", "tasks", "resources", "health"):
            check(f"快照含 {key}", key in snap, str(snap.keys()))
        check("项目路径已脱敏", "<project:" in snap["context"]["project"]
              and "Users" not in snap["context"]["project"]
              and "Documents" not in snap["context"]["project"],
              snap["context"]["project"])
        writer._write_atomic(snap)
        data = json.load(open(writer.state_path, encoding="utf-8"))
        check("runtime_state.json 可读", data.get("lifecycle", {}).get("version") == "6.8.0-beta.6")
        # 循环线程启动与停止
        writer.start()
        time.sleep(0.3)
        check("快照文件已生成", os.path.isfile(writer.state_path))
        writer.stop()
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_chronicle():
    print("\n[5] 起居注线程隔离 / slow_only / API 子上下文")
    from star_debate_log import LogClient
    tmp = tempfile.mkdtemp(prefix="cron_")
    q = FakeQueue()
    lc = LogClient(q, os.path.join(tmp, "debug_test.log"))
    try:
        ch = lc.chronicle

        # 线程本地栈隔离
        ctx = ch.begin("feature", "主线程操作")
        check("主线程栈深度=1", len(ch._local_stack()) == 1)

        result_holder = {}

        def worker():
            c2 = ch.begin("feature", "子线程操作")
            result_holder["depth"] = len(ch._local_stack())
            result_holder["parent_has_err"] = False
            try:
                lc.error("子线程错误")
            except Exception:
                pass
            result_holder["main_ctx_err"] = ctx.has_error
            result_holder["sub_ctx_err"] = c2.has_error
            ch.end(c2, 10)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        check("子线程栈独立深度=1", result_holder["depth"] == 1, str(result_holder))
        check("子线程错误不污染主线程上下文",
              result_holder["main_ctx_err"] is False and result_holder["sub_ctx_err"] is True,
              str(result_holder))
        ch.end(ctx, 5)

        # slow_only：快速成功不记录，失败/超时记录
        before = len(lc.dump_ring_buffer())
        quick = ch.begin("feature", "训练快操作", slow_only=True)
        ch.end(quick, 10)
        # slow_only 不写日志（不经过 LogClient）
        msgs = [m for _, _, m in lc.dump_ring_buffer()[before:]]
        check("slow_only 快速成功不记录", not any("训练快操作" in m for m in msgs), str(msgs))

        slow = ch.begin("feature", "训练慢操作", slow_only=True)
        ch.end(slow, 1500)
        msgs = [m for _, _, m in lc.dump_ring_buffer()[before:]]
        check("slow_only 慢成功被记录", any("训练慢操作" in m for m in msgs), str(msgs))

        fail = ch.begin("feature", "训练失败操作", slow_only=True)
        ch._on_error("ERROR", "boom")
        ch.end(fail, 10)
        msgs = [m for _, _, m in lc.dump_ring_buffer()[before:]]
        check("slow_only 失败被记录", any("训练失败操作" in m and "failed" in m for m in msgs), str(msgs))

        # args 只记录类型/长度，不记录内容
        @lc.track("feature", "参数测试")
        def with_secret(a, b=None):
            return a

        with_secret("private_user_content_12345", b="another_secret")
        ring_msgs = [m for _, _, m in lc.dump_ring_buffer()]
        check("track args 不记录内容",
              not any("private_user_content" in m or "another_secret" in m for m in ring_msgs))

        # API 子上下文（函数体内打点，绕过 from-import 绑定）
        import workers.platform.common.api_helper as ah

        class _Resp:
            status_code = 200

        orig_impl = ah._monitored_api_post_impl
        depth_holder = {}

        def _fake_impl(*a, **k):
            depth_holder["depth"] = len(ch._local_stack())
            return (_Resp(), 12.0)

        ah._monitored_api_post_impl = _fake_impl
        try:
            outer = ch.begin("feature", "AI分析(测试)")
            ah.monitored_api_post(
                {"provider_id": "deepseek"},
                {"model": "deepseek-chat"},
                feature_name="ai_analysis",
            )
            check("API 子上下文嵌套深度=2", depth_holder.get("depth") == 2,
                  str(depth_holder))
            ch.end(outer, 30.0)
        finally:
            ah._monitored_api_post_impl = orig_impl
        ring_msgs = [m for _, _, m in lc.dump_ring_buffer()]
        check("记录 api·DeepSeek·ai_analysis",
              any("api·DeepSeek·ai_analysis" in m for m in ring_msgs), str(ring_msgs[-15:]))
        snap = ch.get_crash_snapshot()
        check("活动栈已清空", snap["active_count"] == 0, str(snap["active_count"]))
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_crash_report():
    print("\n[6] 五段式崩溃报告")
    import star_debate_log as sdl
    from workers.diagnostics.debug_console.log_manager import LogManager
    tmp = tempfile.mkdtemp(prefix="crash_")
    log_mgr = LogManager(tmp)
    q = FakeQueue()
    mon = sdl.SystemHealthMonitor(999999999, q, log_mgr)
    # 写入运行时快照文件
    snap = {
        "ts": time.time(), "time": "12:00:00",
        "lifecycle": {"phase": "运行中", "version": "6.8.0", "theme": "notion_dark", "uptime_s": 42.0},
        "context": {"project": "<project:demo>", "debate": "d1.json", "page": "主界面"},
        "tasks": {"lineage": "", "active_count": 0, "contexts": []},
        "resources": {"rss_mb": 100.0, "threads": 12, "handles": 50, "queue_backlog": 0, "dropped_logs": 0},
        "health": {"heartbeat_age_s": 1.2,
                   "last_issue": {"level": "ERROR", "message": "x", "ts": "12:00:00"}},
    }
    with open(os.path.join(log_mgr.log_dir, "runtime_state.json"), "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False)
    mon._chronicle_snapshot = {
        "lineage": "feature·AI分析(正方)",
        "active_count": 1,
        "contexts": [{"category": "feature", "name": "AI分析(正方)", "has_error": False,
                      "error_details": [], "metadata": {"worker": "AnalysisWorker"},
                      "thread_id": 123, "depth": 0, "elapsed_ms": 1500}],
    }
    mon._ring_buffer_data = [(time.time(), "INFO", "[CRON] ▶ feature·AI分析(正方) start")]
    mon._write_crash_report([("ERROR", "测试错误", time.time())], 1)
    log_mgr.flush()
    content = open(log_mgr.log_path, encoding="utf-8").read()
    for section in ("[1] 退出事实", "[2] [STATE] 运行时快照", "[3] [CRON] 活动操作链",
                    "[4] [RING] 最近日志", "[5] 数据源说明"):
        check(f"包含 {section}", section in content)
    check("崩溃报告含版本", "6.8.0" in content)
    check("崩溃报告含活动操作", "AI分析(正方)" in content)
    check("崩溃报告不含猜测式建议", "─── 建议 ───" not in content)
    log_mgr.close()


def test_monitor_channel():
    print("\n[7] DebugMonitor 文本不再进日志队列，结构化仍进总线")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    tmp = tempfile.mkdtemp(prefix="mon_")
    os.makedirs(os.path.join(tmp, "config"), exist_ok=True)
    os.makedirs(os.path.join(tmp, "docs", "log"), exist_ok=True)
    cfg = {
        "debug_mode_enabled": True,
        "monitors": {k: True for k in (
            "variable_watch", "function_watch", "plugin_watch",
            "api_watch", "ai_watch")},
        "options": {"function_min_duration_ms": 0},
    }
    with open(os.path.join(tmp, "config", "debug_monitor.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
    from workers.diagnostics.debug_console.watch_event_bus import WatchEventBus
    q = FakeQueue()
    mgr = DebugMonitorManager.instance(tmp)
    mgr._log_queue = q
    mgr._log_mgr = None
    n_before = len(WatchEventBus.instance(tmp).events())
    mgr.log_variable_change(__file__, 0, "counter", 5)
    mgr.log_function_call("mod", "fn", True, result="ok", duration_ms=12)
    mgr.log_api_result("/v1/chat", "POST", 200, 100.0, request_summary="messages=3")
    mgr.log_ai_result("ai_analysis", True, 900.0, result_summary="完成")
    check("监视文本不再写入日志队列", len(q.drain()) == 0)
    check("结构化事件仍进入总线",
          len(WatchEventBus.instance(tmp).events()) - n_before == 4)
    # 默认 50ms 阈值：低耗时函数不记录
    mgr._config.setdefault("options", {})["function_min_duration_ms"] = 50
    n_before = len(WatchEventBus.instance(tmp).events())
    mgr.log_function_call("mod", "fast", True, result="ok", duration_ms=10)
    check("低于 50ms 的函数记录被过滤",
          len(WatchEventBus.instance(tmp).events()) == n_before)


def main():
    test_sanitizer()
    test_log_manager()
    test_log_client_queue()
    test_runtime_state()
    test_chronicle()
    test_crash_report()
    test_monitor_channel()
    print(f"\n全部通过：{len(PASSED)} 项\n")


if __name__ == "__main__":
    main()
