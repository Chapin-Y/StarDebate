"""追踪断言测试工具 — 供新功能离屏测试使用。

用法（在 tools/verify/*.py 测试脚本中）：
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from tools.verify.trace_test_utils import (
        clear_traces, assert_feature_traced, recent_traces,
    )

    # 方式 A：传入可调用动作
    assert_feature_traced("导出辩论", action=lambda: export_func())

    # 方式 B：先运行动作，再断言
    export_func()
    assert_feature_traced("导出辩论", expect_ok=False, timeout=1.0)
"""

from __future__ import annotations

import time

from workers.diagnostics.ops_trace import (
    clear_recent_operations,
    find_recent_operations,
    recent_operations,
)


def clear_traces():
    """清空当前起居注最近操作记录。"""
    clear_recent_operations()


def recent_traces(limit: int = 200) -> list:
    """返回最近完成操作记录列表（时间正序）。"""
    return recent_operations(limit)


def find_trace(name: str, category: str = "feature", expect_ok=None,
               since_ts: float = 0.0, limit: int = 200):
    """查找最近一条匹配的操作记录；未找到返回 None。"""
    matches = find_recent_operations(
        name=name, category=category, ok=expect_ok,
        since_ts=since_ts, limit=limit,
    )
    return matches[-1] if matches else None


def wait_for_trace(name: str, category: str = "feature", expect_ok=None,
                   timeout: float = 2.0, since_ts: float = 0.0):
    """轮询等待指定操作记录出现，超时返回 None。"""
    deadline = time.time() + max(0.0, float(timeout))
    while True:
        rec = find_trace(name=name, category=category, expect_ok=expect_ok,
                         since_ts=since_ts)
        if rec is not None:
            return rec
        if time.time() >= deadline:
            return None
        time.sleep(0.02)


def assert_feature_traced(name: str, action=None, expect_ok=True,
                          timeout: float = 2.0, category: str = "feature",
                          min_duration_ms: float = None) -> dict:
    """断言指定功能操作已被起居注记录。

    Args:
        name: 功能显示名（中文短名），或动态名称列表中的名称
        action: 可选，先执行该可调用对象再断言
        expect_ok: True 要求成功；False 要求失败；None 不限制
        timeout: 等待超时秒数（异步 Worker 场景适当放大）
        category: 类别，默认 "feature"
        min_duration_ms: 可选，要求耗时不低于该值

    Returns:
        匹配到的操作记录 dict

    Raises:
        AssertionError: 未匹配到记录或耗时断言失败（附带最近操作列表便于排查）
    """
    since = time.time() - 0.02
    if action is not None:
        action()
    deadline = time.time() + max(0.0, float(timeout))
    matched = None
    while True:
        candidates = find_recent_operations(
            name=name, category=category, ok=expect_ok, since_ts=since
        )
        if candidates:
            last = candidates[-1]
            if min_duration_ms is None or float(last.get("duration_ms", 0)) >= min_duration_ms:
                matched = last
                break
        if time.time() >= deadline:
            break
        time.sleep(0.02)
    if matched is None:
        recent = [
            f"{o.get('category')}·{o.get('name')}({'ok' if o.get('ok') else 'failed'})"
            for o in recent_operations(20)
        ]
        raise AssertionError(
            f"未找到追踪记录: category={category} name={name} expect_ok={expect_ok}"
            f"{'' if min_duration_ms is None else f' min_duration_ms={min_duration_ms}'}; "
            f"最近操作: {recent}"
        )
    return matched
