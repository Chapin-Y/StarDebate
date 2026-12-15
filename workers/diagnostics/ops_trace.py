"""轻量功能级追踪入口 — 延迟解析起居注，避免模块导入重依赖。

新功能接入只需三步：
  1. 用户可见入口/长耗时函数加 ``@trace_feature("中文短名")``；
  2. 新增异步 Worker 类会被自动发现（类名 *Worker），可选在
     ``chronicle_patcher.WORKER_DISPLAY_NAMES`` 里补中文显示名；
  3. 错误走 ``report_error()`` / ``LogClient.error()``，异常直接抛出即可
     自动标记当前操作失败并向上传播。

工具函数：
  - ``trace_feature(name, category, slow_only)`` — 功能追踪装饰器
  - ``feature_span(name, category, slow_only)`` — 动态名称上下文管理器
  - ``report_error/warn/info(message)`` — 统一日志出口（找不到 LogClient 时回落 logging）
  - ``recent_operations(limit)`` / ``clear_recent_operations()`` — 最近完成操作
  - ``build_self_check_report()`` / ``format_self_check_report()`` — 可观测性自检

开发模式下设置环境变量 ``STARDEBATE_DEV_TRACE=1``，每次操作结束会在 stderr
输出一行 ``[TRACE] category·name ok/FAILED (耗时)`` 摘要。
"""

from __future__ import annotations

import functools
import logging
import time
from contextlib import nullcontext


def _get_active_chronicle():
    try:
        from workers.diagnostics.debug_console.chronicle.chronicle_manager import (
            get_active_chronicle,
        )
        return get_active_chronicle()
    except Exception:
        return None


def _get_active_log_client():
    ch = _get_active_chronicle()
    if ch is None:
        return None
    return getattr(ch, "_log", None)


def feature_span(name: str, category: str = "feature", slow_only: bool = False):
    """返回起居注上下文管理器；起居注不可用时返回 nullcontext。"""
    ch = _get_active_chronicle()
    if ch is None:
        return nullcontext()
    try:
        return ch.track_ctx(category, name, slow_only=slow_only)
    except Exception:
        return nullcontext()


def trace_feature(name: str, category: str = "feature", slow_only: bool = False):
    """装饰器：记录功能级操作（开始/结束/耗时/成功失败）。"""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            ch = _get_active_chronicle()
            if ch is None:
                return func(*args, **kwargs)
            ctx = ch.begin(category, name, slow_only=slow_only)
            start = time.time()
            try:
                result = func(*args, **kwargs)
            except Exception as e:
                import sys
                _, _, tb = sys.exc_info()
                ch._on_exception(type(e), e, tb)
                ch.end(ctx, (time.time() - start) * 1000)
                raise
            ch.end(ctx, (time.time() - start) * 1000)
            return result

        return wrapper
    return decorator


# ── 统一错误/信息出口 ─────────────────────────────────────

def _report(level: str, message) -> bool:
    """统一日志出口：优先写入当前活跃 LogClient（进入环缓冲/队列/起居注），
    无活跃 LogClient 时回落到标准 logging。"""
    try:
        text = str(message)
    except Exception:
        text = ""
    lc = _get_active_log_client()
    if lc is not None:
        try:
            if level == "ERROR":
                lc.error(text)
            elif level == "WARN":
                lc.warn(text)
            else:
                lc.info(text)
            return True
        except Exception:
            pass
    try:
        logger = logging.getLogger("StarDebate.trace")
        if level == "ERROR":
            logger.error(text)
        elif level == "WARN":
            logger.warning(text)
        else:
            logger.info(text)
    except Exception:
        pass
    return False


def report_error(message) -> bool:
    """统一错误出口：自动标记当前操作失败并向上传播。"""
    return _report("ERROR", message)


def report_warn(message) -> bool:
    """统一警告出口：自动标记当前操作存在异常（WARN）。"""
    return _report("WARN", message)


def report_info(message) -> bool:
    """统一信息出口（写入日志与守护日志环）。"""
    return _report("INFO", message)


# ── 最近完成操作（开发自测/自检）─────────────────────────

def recent_operations(limit: int = 200) -> list:
    """返回最近完成的操作记录（时间正序，副本）。"""
    ch = _get_active_chronicle()
    if ch is None:
        return []
    try:
        return ch.get_recent_ops(limit)
    except Exception:
        return []


def clear_recent_operations():
    """清空最近完成操作记录（测试隔离用）。"""
    ch = _get_active_chronicle()
    if ch is None:
        return
    try:
        ch.clear_recent_ops()
    except Exception:
        pass


def find_recent_operations(name: str = None, category: str = None,
                           ok: bool = None, since_ts: float = 0.0,
                           limit: int = 200) -> list:
    """按条件筛选最近操作记录。"""
    ops = recent_operations(limit)
    out = []
    for rec in ops:
        if since_ts and float(rec.get("ts", 0)) < since_ts:
            continue
        if name is not None and rec.get("name") != name:
            continue
        if category is not None and rec.get("category") != category:
            continue
        if ok is not None and bool(rec.get("ok")) != bool(ok):
            continue
        out.append(rec)
    return out


# ── 可观测性自检 ──────────────────────────────────────────

def build_self_check_report() -> dict:
    """生成轻量可观测性自检报告。

    返回字段：
      - unnamed_workers: 已发现但未配置中文显示名的 Worker 类名列表
      - failed_operations: 最近失败操作聚合（按失败次数降序）
      - failed_api_targets: 最近出现异常的 API 目标列表
      - recent_total: 最近操作记录总数
    """
    report = {
        "unnamed_workers": [],
        "failed_operations": [],
        "failed_api_targets": [],
        "recent_total": 0,
    }
    try:
        from workers.diagnostics.debug_console.chronicle.chronicle_patcher import (
            _discover_worker_classes,
            WORKER_DISPLAY_NAMES,
        )
        unnamed = []
        for _mod_path, cls_name in _discover_worker_classes():
            if cls_name not in WORKER_DISPLAY_NAMES:
                unnamed.append(cls_name)
        report["unnamed_workers"] = sorted(set(unnamed))
    except Exception:
        pass

    ops = recent_operations(500)
    report["recent_total"] = len(ops)
    groups = {}
    api_failed = set()
    for rec in ops:
        if rec.get("ok"):
            continue
        key = f"{rec.get('category')}·{rec.get('name')}"
        g = groups.get(key)
        if g is None:
            groups[key] = {
                "key": key,
                "category": rec.get("category"),
                "name": rec.get("name"),
                "count": 1,
                "last_error": (rec.get("error") or "")[:160],
                "last_ts": rec.get("ts", 0.0),
            }
        else:
            g["count"] += 1
            if (rec.get("ts") or 0.0) >= (g.get("last_ts") or 0.0):
                if rec.get("error"):
                    g["last_error"] = (rec.get("error") or "")[:160]
                g["last_ts"] = rec.get("ts", 0.0)
        if rec.get("category") == "api":
            api_failed.add(str(rec.get("name")))
    report["failed_operations"] = sorted(
        groups.values(), key=lambda x: (-x["count"], -(x.get("last_ts") or 0.0))
    )
    report["failed_api_targets"] = sorted(api_failed)
    return report


def format_self_check_report(report: dict = None) -> str:
    """把自检报告格式化为人类可读的多行文本。"""
    if report is None:
        report = build_self_check_report()
    lines = []
    unnamed = report.get("unnamed_workers") or []
    if unnamed:
        lines.append(f"未命名 Worker ({len(unnamed)}): {', '.join(unnamed)}")
    else:
        lines.append("未命名 Worker: 无")

    failed_ops = report.get("failed_operations") or []
    if failed_ops:
        lines.append(f"失败操作 ({len(failed_ops)} 类):")
        for item in failed_ops[:10]:
            err = item.get("last_error") or "(无错误详情)"
            lines.append(f"  - {item['key']} ×{item['count']} 次: {err}")
    else:
        lines.append("失败操作: 无")

    api_failed = report.get("failed_api_targets") or []
    if api_failed:
        lines.append(f"异常 API 目标 ({len(api_failed)}): {', '.join(api_failed)}")
    else:
        lines.append("异常 API 目标: 无")

    lines.append(f"最近操作总数: {report.get('recent_total', 0)}")
    return "\n".join(lines)
