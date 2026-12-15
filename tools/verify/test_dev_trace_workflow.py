"""开发工作流追踪能力测试（入口标准化 / 开发自测 / 统一错误出口 / 可观测性自检）

用法：python tools/verify/test_dev_trace_workflow.py
"""

import contextlib
import io
import os
import sys
import tempfile
import time
import queue as queue_mod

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
    def __init__(self, maxsize=0):
        self._q = queue_mod.Queue(maxsize=maxsize)

    def put_nowait(self, item):
        self._q.put_nowait(item)

    def get_nowait(self):
        return self._q.get_nowait()

    def qsize(self):
        return self._q.qsize()

    def drain(self):
        items = []
        while True:
            try:
                items.append(self._q.get_nowait())
            except queue_mod.Empty:
                return items


def test_feature_trace_and_assert():
    print("\n[1] 入口标准化与追踪断言工具")
    from star_debate_log import LogClient
    from workers.diagnostics.ops_trace import (
        trace_feature, feature_span, clear_recent_operations, recent_operations,
    )
    from tools.verify.trace_test_utils import assert_feature_traced, clear_traces

    q = FakeQueue()
    lc = LogClient(q, None)
    try:
        clear_traces()

        @trace_feature("测试功能A")
        def do_work(x):
            time.sleep(0.01)
            return x + 1

        rec = assert_feature_traced("测试功能A", action=lambda: do_work(1), timeout=1.0)
        check("装饰器记录成功操作", rec["ok"] is True and rec["category"] == "feature")
        check("记录包含耗时", rec["duration_ms"] >= 1.0, str(rec["duration_ms"]))

        @trace_feature("测试失败B")
        def fail():
            raise ValueError("bad value")

        raised = False
        try:
            fail()
        except ValueError:
            raised = True
        check("异常继续向上抛出", raised)
        rec_f = assert_feature_traced("测试失败B", expect_ok=False, timeout=1.0)
        check("失败操作记录错误摘要", "ValueError: bad value" in rec_f["error"],
              rec_f["error"])

        with feature_span("动态名称C"):
            pass
        rec_c = assert_feature_traced("动态名称C", timeout=1.0)
        check("feature_span 动态名称可追踪", rec_c["ok"] is True)

        # slow_only 快速成功虽不写日志，但应进入最近操作记录（供测试断言）
        clear_traces()
        ring_before = len(lc.dump_ring_buffer())
        with feature_span("慢操作过滤D", slow_only=True):
            pass
        rec_d = assert_feature_traced("慢操作过滤D", timeout=1.0)
        check("slow_only 快速操作仍被测试记录", rec_d["ok"] is True)
        ring_msgs = [m for _, _, m in lc.dump_ring_buffer()[ring_before:]]
        check("slow_only 快速操作不写入日志", not any("慢操作过滤D" in m for m in ring_msgs),
              str(ring_msgs))

        # 最近操作上限与筛选
        clear_recent_operations()
        for i in range(5):
            with feature_span(f"批量操作{i}"):
                pass
        ops = recent_operations(3)
        check("recent_operations limit 生效", len(ops) == 3 and ops[-1]["name"] == "批量操作4",
              str([o["name"] for o in ops]))
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_error_outlet():
    print("\n[2] 统一错误出口 report_error/report_warn/report_info")
    from star_debate_log import LogClient
    from workers.diagnostics.ops_trace import (
        feature_span, report_error, report_warn, report_info, clear_recent_operations,
    )
    from tools.verify.trace_test_utils import assert_feature_traced

    q = FakeQueue()
    lc = LogClient(q, None)
    try:
        clear_recent_operations()
        with feature_span("错误出口测试"):
            ok = report_error("功能出错 token=sk-abcdefghijklmnop")
        check("report_error 返回 True", ok is True)
        rec = assert_feature_traced("错误出口测试", expect_ok=False, timeout=1.0)
        check("report_error 标记当前操作失败", rec["ok"] is False)
        check("错误摘要已脱敏", "abcdefghijklmnop" not in rec["error"], rec["error"])
        ring = [m for _, _, m in lc.dump_ring_buffer()]
        check("错误进入守护日志环", any("功能出错" in m for m in ring))
        check("环缓冲里密钥已脱敏",
              all("abcdefghijklmnop" not in m for m in ring), str(ring[-3:]))

        with feature_span("警告出口测试"):
            ok2 = report_warn("轻微异常")
        check("report_warn 返回 True", ok2 is True)
        rec_w = assert_feature_traced("警告出口测试", expect_ok=False, timeout=1.0)
        check("report_warn 标记操作失败", rec_w["ok"] is False)
        check("report_warn 错误摘要", "轻微异常" in rec_w["error"], rec_w["error"])

        ok3 = report_info("普通信息出口")
        check("report_info 返回 True", ok3 is True)
        items = q.drain()
        check("report_info 进入日志队列",
              any("普通信息出口" in str(i.get("message", "")) for i in items))
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_dev_trace_mode():
    print("\n[3] STARDEBATE_DEV_TRACE 开发摘要输出")
    from star_debate_log import LogClient
    from workers.diagnostics.ops_trace import feature_span, report_error
    q = FakeQueue()
    lc = LogClient(q, None)
    old = os.environ.get("STARDEBATE_DEV_TRACE")
    try:
        os.environ["STARDEBATE_DEV_TRACE"] = "1"
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            with feature_span("开发摘要成功"):
                pass
            with feature_span("开发摘要失败"):
                report_error("boom")
        out = buf.getvalue()
        check("开发模式输出成功摘要", "[TRACE] feature·开发摘要成功 ok" in out, out)
        check("开发模式输出失败摘要",
              "[TRACE] feature·开发摘要失败 FAILED" in out and "boom" in out, out)
    finally:
        if old is None:
            os.environ.pop("STARDEBATE_DEV_TRACE", None)
        else:
            os.environ["STARDEBATE_DEV_TRACE"] = old
        lc.uninstall_global_hooks()
        lc.shutdown()


def test_self_check_report():
    print("\n[4] 可观测性自检报告")
    from star_debate_log import LogClient
    from workers.diagnostics.ops_trace import (
        feature_span, report_error, clear_recent_operations,
        build_self_check_report, format_self_check_report,
    )
    from workers.diagnostics.debug_console.chronicle import chronicle_patcher as cp

    q = FakeQueue()
    lc = LogClient(q, None)
    try:
        clear_recent_operations()
        # 失败功能操作 ×2
        for _ in range(2):
            with feature_span("导出辩论"):
                report_error("磁盘已满")
        # 失败 API 目标（api 类别）
        ctx = lc.chronicle.begin("api", "DeepSeek·ai_analysis")
        report_error("HTTP 500")
        lc.chronicle.end(ctx, 88.0)

        report = build_self_check_report()
        check("最近操作总数统计", report["recent_total"] == 3, str(report["recent_total"]))
        failed = report["failed_operations"]
        check("失败操作按次数聚合",
              any(f["key"] == "feature·导出辩论" and f["count"] == 2 for f in failed),
              str(failed))
        check("异常 API 目标被列出",
              "DeepSeek·ai_analysis" in report["failed_api_targets"],
              str(report["failed_api_targets"]))
        text = format_self_check_report(report)
        check("格式化报告含失败操作与异常 API",
              "feature·导出辩论 ×2" in text and "DeepSeek·ai_analysis" in text, text)

        # 模拟新增 Worker 未配置中文显示名
        classes = cp._discover_worker_classes()
        sample = None
        for _mod, cls_name in classes:
            if cls_name in cp.WORKER_DISPLAY_NAMES:
                sample = cls_name
                break
        check("发现至少一个已命名 Worker", sample is not None)
        saved = cp.WORKER_DISPLAY_NAMES.pop(sample)
        try:
            rep2 = build_self_check_report()
            check("自检列出未命名 Worker", sample in rep2["unnamed_workers"],
                  str(rep2["unnamed_workers"]))
            check("格式化报告含未命名 Worker",
                  "未命名 Worker" in format_self_check_report(rep2))
        finally:
            cp.WORKER_DISPLAY_NAMES[sample] = saved

        # 未命名 Worker 恢复正常为空
        rep3 = build_self_check_report()
        check("当前所有发现的 Worker 均已命名",
              rep3["unnamed_workers"] == [], str(rep3["unnamed_workers"]))
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


def main():
    test_feature_trace_and_assert()
    test_error_outlet()
    test_dev_trace_mode()
    test_self_check_report()
    print(f"\n全部通过：{len(PASSED)} 项\n")


if __name__ == "__main__":
    main()
