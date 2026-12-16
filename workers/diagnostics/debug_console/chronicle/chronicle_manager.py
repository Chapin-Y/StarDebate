"""起居注管理器 — ActivityChronicle + ChronicleContext (v2.0.0)
============================================================================
v2.0.0 新增功能（崩溃定位优化）:
  ★ 完整 traceback 记录 — 异常捕获时保留完整堆栈
  ★ 操作元数据 — begin() 支持 metadata 参数记录操作上下文
  ★ 崩溃前 lineage 快照 — 周期性记录当前活跃操作链，供崩溃诊断
  ★ 定时快照线程 — 每 2 秒写入共享状态，crash 后从日志恢复操作路径
  ★ 耗时异常告警 — 超过 max_duration_ms 自动标记 warn

ActivityChronicle 是 LogClient 的内部组件，通过拦截 error/warn 调用
自动检测操作是否成功。无需修改任何现有代码。

标签: [CRON] (Chronicle Record, 4字符)
============================================================================
"""

import os
import sys
import json
import time
import traceback
import functools
import threading
import collections
from datetime import datetime
from typing import Optional

from ..log_sanitizer import sanitize_obj, sanitize_text, sanitize_traceback


def _dev_trace_enabled() -> bool:
    """开发追踪模式：STARDEBATE_DEV_TRACE=1 时把操作摘要实时输出到 stderr。"""
    v = os.environ.get("STARDEBATE_DEV_TRACE", "")
    return v.strip().lower() in ("1", "true", "yes", "on")


# ════════════════════════════════════════════════════════
#  全局活跃起居注注册 + 功能级追踪装饰器
# ════════════════════════════════════════════════════════

_ACTIVE_CHRONICLE = None
_ACTIVE_LOCK = threading.Lock()


def set_active_chronicle(chronicle):
    """登记当前活跃的起居注实例（供装饰器与 API 打点使用）。"""
    global _ACTIVE_CHRONICLE
    with _ACTIVE_LOCK:
        _ACTIVE_CHRONICLE = chronicle


def get_active_chronicle():
    """返回当前活跃的起居注实例；未启用时返回 None。"""
    ch = _ACTIVE_CHRONICLE
    if ch is None:
        return None
    try:
        if not ch.enabled:
            return None
    except Exception:
        return None
    return ch


def track_op(category: str, name: str = None, slow_only: bool = False,
             metadata: dict = None):
    """功能级追踪装饰器（不依赖 LogClient 引用，自动绑定全局起居注）。

    Args:
        category: feature/plugin/api/ai
        name: 展示名（中文短名）；None 时取函数名
        slow_only: True 时仅记录失败或耗时 >1s 的成功操作
        metadata: 附加元数据（会被脱敏）
    """
    def decorator(func):
        display_name = name or func.__name__
        base_meta = dict(metadata) if metadata else None

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            ch = get_active_chronicle()
            if ch is None:
                return func(*args, **kwargs)
            ctx = ch.begin(category, display_name, metadata=base_meta,
                           slow_only=slow_only)
            start = time.time()
            try:
                result = func(*args, **kwargs)
            except Exception as e:
                import sys as _sys
                _, _, tb = _sys.exc_info()
                ch._on_exception(type(e), e, tb)
                ch.end(ctx, (time.time() - start) * 1000)
                raise
            ch.end(ctx, (time.time() - start) * 1000)
            return result

        return wrapper
    return decorator


def track_feature(name: str, slow_only: bool = False, metadata: dict = None):
    """功能运行追踪快捷装饰器（category=feature）。"""
    return track_op("feature", name, slow_only=slow_only, metadata=metadata)


def describe_call_args(args, kwargs) -> str:
    """只描述参数类型/长度，不记录参数内容（隐私）。"""
    parts = []
    try:
        for a in list(args)[:4]:
            t = type(a).__name__
            if isinstance(a, (str, bytes, list, tuple, dict, set)):
                parts.append(f"{t}:{len(a)}")
            else:
                parts.append(t)
        for k in list(kwargs)[:4]:
            v = kwargs[k]
            t = type(v).__name__
            if isinstance(v, (str, bytes, list, tuple, dict, set)):
                parts.append(f"{k}:{t}:{len(v)}")
            else:
                parts.append(f"{k}:{t}")
    except Exception:
        pass
    return ", ".join(parts)[:120]


# ════════════════════════════════════════════════════════
#  ChronicleContext — 单次操作的上下文
# ════════════════════════════════════════════════════════

class ChronicleContext:
    """单次操作的追踪上下文。

    字段:
        category: 类别 ("feature"|"plugin"|"api"|"ai")
        name:     操作名称
        start_time: 开始时间戳
        has_error:  是否发生了 error/warn (由 LogClient 自动标记)
        error_details: 错误详情列表 [{"type":"error"|"warn"|"traceback", "content":"..."}, ...]
        depth:     嵌套深度 (0=顶层)
        ★ metadata: 操作附加元数据 (v2.0.0)，崩溃时随快照输出
    """

    __slots__ = ("category", "name", "start_time", "has_error",
                 "error_details", "depth", "_elapsed", "metadata",
                 "_thread_id", "slow_only")

    def __init__(self, category: str, name: str, depth: int = 0,
                 metadata: dict = None, slow_only: bool = False):
        self.category = category
        self.name = name
        self.start_time = time.time()
        self.has_error = False
        self.error_details: list = []
        self.depth = depth
        self._elapsed = 0.0
        self.metadata = metadata if metadata else {}
        self._thread_id = threading.get_ident()  # ★ 记录所在线程 ID
        self.slow_only = bool(slow_only)

    @property
    def is_top_level(self) -> bool:
        return self.depth == 0

    @property
    def elapsed_ms(self) -> float:
        if self._elapsed > 0:
            return self._elapsed
        return (time.time() - self.start_time) * 1000

    def _set_elapsed(self, ms: float):
        """内部设置最终耗时（供 end 后冻结）。"""
        self._elapsed = ms

    @property
    def thread_id(self) -> int:
        """操作所在线程 ID（用于跨线程崩溃诊断）。"""
        return self._thread_id

    def to_lineage(self) -> str:
        """生成当前操作的路径描述（用于崩溃快照）。"""
        meta_str = ""
        if self.metadata:
            parts = [f"{k}={v}" for k, v in list(self.metadata.items())[:3]]
            if parts:
                meta_str = f" [{', '.join(parts)}]"
        return f"{self.category}·{self.name}{meta_str}"


# ════════════════════════════════════════════════════════
#  哑上下文 — enabled=False 或类别禁用时返回
# ════════════════════════════════════════════════════════

class _DummyContext:
    """哑上下文，end() 不做任何事。"""
    __slots__ = ()
    def __bool__(self): return False
    def __enter__(self): return self
    def __exit__(self, *a): return False


_DUMMY_CTX = _DummyContext()


# ════════════════════════════════════════════════════════
#  ActivityChronicle — 起居注核心 (v2.0.0)
# ════════════════════════════════════════════════════════

class ActivityChronicle:
    """起居注管理器 — LogClient 内部组件 (v2.0.0)。

    通过拦截 LogClient.error/warn 自动标记上下文错误，
    在操作完成时自动判定成功/失败并写入日志。

    类别图标:
        feature → [OK]    plugin → [ON]    api → [OK]    ai → [OK]

    ★ v2.0.0 崩溃定位增强:
      - 完整 traceback 记录
      - 操作元数据 (metadata)
      - Lineage 快照 (崩溃前活跃操作链)
      - 定时快照线程
      - 耗时异常告警
    """

    CATEGORY_ICONS = {
        "feature": "[OK]",
        "plugin": "[ON]",
        "api": "[OK]",
        "ai": "[OK]",
    }

    DEFAULT_CONFIG = {
        "enabled": True,
        "categories": {
            "feature": True,
            "plugin": True,
            "api": True,
            "ai": True,
        },
        "min_duration_ms": 0,
        "max_duration_ms": {  # ★ v2.0.0 耗时异常告警阈值
            "feature": 0,     # 0=不启用
            "api": 0,
            "ai": 0,
            "plugin": 0,
        },
        "log_level": "INFO",
        "snapshot_interval_s": 2.0,    # ★ v2.0.0 快照间隔
        "capture_traceback": True,     # ★ v2.0.0 是否捕获完整traceback
        "keep_ring_log_lines": 200,    # ★ v2.0.0 守护日志环形缓冲区行数
    }

    MAX_TRACEBACK_LINES = 30   # traceback 最大保留行数
    MAX_ERROR_DETAILS = 5      # 每个上下文最多保留的错误详情数
    MAX_RECENT_OPS = 500       # 最近完成操作记录上限（开发自测/自检用）

    def __init__(self, log_client):
        """内嵌于 LogClient。

        Args:
            log_client: LogClient 实例 (用于写入 [CRON] 日志)
        """
        self._log = log_client  # LogClient 引用 (调用 info/warn)
        self._stack: list[ChronicleContext] = []  # 全部线程活跃上下文（快照用）
        self._local = threading.local()           # 线程本地栈（嵌套/错误传播隔离）
        self._recent_ops: collections.deque = collections.deque(
            maxlen=self.MAX_RECENT_OPS
        )
        self._enabled = True
        self._config = self._load_config()
        set_active_chronicle(self)

        # ★ v2.0.0: Lineage 快照相关
        self._latest_lineage = ""          # 最近一次操作路径
        self._latest_lineage_ts = 0.0      # 快照时间戳
        self._snapshot_lock = threading.Lock()

        # ★ v2.0.0: 定时快照线程
        self._snapshot_thread: Optional[threading.Thread] = None
        self._snapshot_running = False
        self._start_snapshot_thread()

    # ── 配置 ──────────────────────────────────────────────

    @property
    def config_path(self) -> str:
        from workers.platform.app_config.config_paths import get_config_path
        return get_config_path("config/chronicle_config.json")

    def _load_config(self) -> dict:
        defaults = dict(self.DEFAULT_CONFIG)
        try:
            from workers.platform.app_config.config_paths import get_page_defaults
            page_defaults = get_page_defaults("chronicle")
            if page_defaults:
                defaults.update(page_defaults)
        except Exception:
            pass
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            for key in defaults:
                if key not in cfg:
                    cfg[key] = defaults[key]
            # 深度合并 max_duration_ms
            if "max_duration_ms" in cfg:
                base = defaults.get("max_duration_ms") or {}
                if isinstance(cfg["max_duration_ms"], dict):
                    for cat in base:
                        if cat not in cfg["max_duration_ms"]:
                            cfg["max_duration_ms"][cat] = base[cat]
                else:
                    cfg["max_duration_ms"] = dict(base)
            return cfg
        except Exception:
            return {
                k: (dict(v) if isinstance(v, dict) else v)
                for k, v in defaults.items()
            }

    def _save_config(self):
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=4, ensure_ascii=False)
        except Exception:
            pass

    def _local_stack(self) -> list:
        """当前线程的操作上下文栈（线程隔离，避免并发 Worker 串线）。"""
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = []
            self._local.stack = stack
        return stack

    def apply_runtime_config(self, cfg: dict):
        """应用运行时配置（log_settings.json 为唯一真源）。"""
        if not isinstance(cfg, dict):
            return
        c = self._config
        if "categories_active" in cfg:
            c["categories"] = dict(cfg.get("categories_active") or {})
        if "min_duration_ms" in cfg:
            c["min_duration_ms"] = cfg.get("min_duration_ms", 0)
        if "max_duration_ms" in cfg:
            c["max_duration_ms"] = dict(cfg.get("max_duration_ms") or {})
        if "capture_traceback" in cfg:
            c["capture_traceback"] = bool(cfg.get("capture_traceback", True))
        if "snapshot_interval_s" in cfg:
            c["snapshot_interval_s"] = cfg.get("snapshot_interval_s", 2.0)

    # ── 属性 ──────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return self._enabled and self._config.get("enabled", True)

    @enabled.setter
    def enabled(self, value: bool):
        was_enabled = self._enabled
        self._enabled = value
        # 状态切换时管理快照线程
        if value and not was_enabled:
            self._start_snapshot_thread()
        elif not value and was_enabled:
            self._stop_snapshot_thread()

    @property
    def active_count(self) -> int:
        return len(self._stack)

    @property
    def latest_lineage(self) -> str:
        """获取崩溃前活跃操作链快照（线程安全）。"""
        with self._snapshot_lock:
            return self._latest_lineage

    @property
    def active_contexts(self) -> list:
        """返回当前所有活跃上下文的浅拷贝（线程安全）。"""
        with self._snapshot_lock:
            return list(self._stack)

    def get_recent_ops(self, limit: int = 200) -> list:
        """最近完成的操作记录（时间正序；供开发自测与可观测性自检）。"""
        with self._snapshot_lock:
            ops = list(self._recent_ops)
        if limit and limit > 0:
            return ops[-limit:]
        return ops

    def clear_recent_ops(self):
        """清空最近完成操作记录（测试隔离用）。"""
        with self._snapshot_lock:
            self._recent_ops.clear()

    # ── ★ v2.0.0: 定时快照线程 ────────────────────────────

    def _start_snapshot_thread(self):
        """启动定时 lineage 快照线程。"""
        if self._snapshot_thread and self._snapshot_thread.is_alive():
            return
        self._snapshot_running = True
        self._snapshot_thread = threading.Thread(
            target=self._snapshot_loop,
            daemon=True,
            name="ChronicleSnapshot"
        )
        self._snapshot_thread.start()

    def _stop_snapshot_thread(self):
        """停止定时快照线程。"""
        self._snapshot_running = False

    def _snapshot_loop(self):
        """定时快照循环（独立守护线程，间隔可运行时调整）。"""
        while self._snapshot_running:
            try:
                interval = float(self._config.get("snapshot_interval_s", 2.0) or 2.0)
            except (TypeError, ValueError):
                interval = 2.0
            interval = max(0.2, interval)
            try:
                self._update_lineage_snapshot()
            except Exception:
                pass
            time.sleep(interval)

    def _update_lineage_snapshot(self):
        """更新 lineage 快照（线程安全）。"""
        if not self._stack:
            return
        with self._snapshot_lock:
            lineage_parts = []
            for ctx in self._stack:
                lineage_parts.append(ctx.to_lineage())
            self._latest_lineage = " → ".join(lineage_parts)
            self._latest_lineage_ts = time.time()

    def get_crash_snapshot(self) -> dict:
        """获取崩溃诊断快照（供 SystemHealthMonitor 读取）。

        Returns:
            {
                "lineage": "操作A → 操作B → 操作C",
                "lineage_ts": 1234567890.0,
                "stack_depth": 3,
                "contexts": [{"category":"feature","name":"export","metadata":{...}, "thread_id":123}, ...],
                "active_count": 3,
            }
        """
        with self._snapshot_lock:
            contexts_info = []
            for ctx in self._stack:
                contexts_info.append({
                    "category": ctx.category,
                    "name": ctx.name,
                    "has_error": ctx.has_error,
                    "error_details": ctx.error_details[:2],
                    "metadata": ctx.metadata,
                    "thread_id": ctx.thread_id,
                    "depth": ctx.depth,
                    "elapsed_ms": ctx.elapsed_ms,
                })
            return {
                "lineage": self._latest_lineage,
                "lineage_ts": self._latest_lineage_ts,
                "stack_depth": len(self._stack),
                "contexts": contexts_info,
                "active_count": len(self._stack),
            }

    # ── 核心方法: 错误通知 ───────────────────────────────

    def _on_error(self, level: str, msg: str):
        """被 LogClient.error/warn 调用。

        只标记当前线程活跃上下文，错误向上传播到本线程父上下文，
        避免跨线程串线。
        """
        if not self.enabled:
            return
        stack = self._local_stack()
        if not stack:
            return
        detail = sanitize_text(msg)[:200] if msg else ""
        for ctx in stack:
            ctx.has_error = True
            if len(ctx.error_details) < self.MAX_ERROR_DETAILS:
                ctx.error_details.append({
                    "type": "error" if level == "ERROR" else "warn",
                    "content": detail,
                })

    # ── ★ v2.0.0: 记录 traceback 到上下文 ─────────────────

    def _on_exception(self, exc_type, exc_value, tb=None):
        """被装饰器/上下文管理器在捕获异常时调用。

        将异常类型、消息、完整 traceback 写入所有活跃上下文。
        """
        if not self.enabled:
            return
        stack = self._local_stack()
        if not stack:
            return

        error_msg = sanitize_text(f"{exc_type.__name__}: {exc_value}")
        capture_tb = self._config.get("capture_traceback", True)
        # 截取 traceback：取最后 MAX_TRACEBACK_LINES 行作为摘要
        tb_lines = []
        if capture_tb:
            if tb is not None:
                tb_lines = traceback.format_tb(tb, limit=self.MAX_TRACEBACK_LINES)
            else:
                # 没有传入 tb 时尝试获取当前
                try:
                    tb_lines = traceback.format_exc().splitlines()[-self.MAX_TRACEBACK_LINES:]
                except Exception:
                    pass
            tb_lines = [sanitize_text(line) for line in tb_lines]

        for ctx in stack:
            ctx.has_error = True
            if len(ctx.error_details) < self.MAX_ERROR_DETAILS:
                ctx.error_details.append({
                    "type": "exception",
                    "content": error_msg,
                })
            if tb_lines and len(ctx.error_details) < self.MAX_ERROR_DETAILS:
                ctx.error_details.append({
                    "type": "traceback",
                    "content": "\n".join(tb_lines[-15:]),  # 最多15行
                })

    # ── 核心方法: 开始/结束追踪 ───────────────────────────

    def begin(self, category: str, name: str, metadata: dict = None,
              slow_only: bool = False) -> ChronicleContext | _DummyContext:
        """开始追踪一个操作。

        Args:
            category: 类别 ("feature"|"plugin"|"api"|"ai")
            name: 操作名称 (如 "AI分析(正方)", "plugin_name")
            metadata: 操作附加元数据（会被脱敏）
            slow_only: True 时不记录 start，且仅失败或耗时 >1s 才记录结果

        Returns:
            ChronicleContext (enabled) 或 _DummyContext (disabled)
        """
        if not self.enabled:
            return _DUMMY_CTX

        cat_enabled = self._config.get("categories", {}).get(category, True)
        if not cat_enabled:
            return _DUMMY_CTX

        safe_meta = sanitize_obj(metadata) if metadata else {}
        stack = self._local_stack()
        ctx = ChronicleContext(category, name, depth=len(stack),
                               metadata=safe_meta, slow_only=slow_only)
        stack.append(ctx)
        with self._snapshot_lock:
            self._stack.append(ctx)

        if ctx.is_top_level and not slow_only:
            meta_info = ""
            if safe_meta:
                parts = [f"{k}={v}" for k, v in list(safe_meta.items())[:4]]
                if parts:
                    meta_info = f"  [{', '.join(parts)}]"
            self._log.info(f"[CRON] ▶ {category}·{name} start{meta_info}")

        return ctx

    def end(self, ctx: ChronicleContext | _DummyContext, duration_ms: float = 0):
        """结束追踪，自动判定成功/失败并写入日志。

        Args:
            ctx: begin() 返回的上下文
            duration_ms: 操作耗时 (毫秒)
        """
        if ctx is _DUMMY_CTX or not self.enabled:
            return

        stack = self._local_stack()
        try:
            stack.remove(ctx)
        except ValueError:
            pass
        with self._snapshot_lock:
            try:
                self._stack.remove(ctx)
            except ValueError:
                pass

        ctx._set_elapsed(duration_ms)

        # ── 记录最近完成操作（开发自测断言 + 可观测性自检）──
        ok = not ctx.has_error
        all_error_msgs = [d["content"][:120] for d in ctx.error_details
                          if d.get("type") in ("error", "warn", "exception")]
        rec_error = (all_error_msgs[0] if all_error_msgs
                     else ("unknown" if ctx.has_error else ""))
        record = {
            "ts": time.time(),
            "category": ctx.category,
            "name": ctx.name,
            "ok": ok,
            "duration_ms": round(float(duration_ms or 0), 1),
            "depth": ctx.depth,
            "thread_id": ctx.thread_id,
            "error": rec_error[:200] if rec_error else "",
            "slow_only": bool(getattr(ctx, "slow_only", False)),
        }
        with self._snapshot_lock:
            self._recent_ops.append(record)

        # ── 开发追踪模式：实时摘要输出到 stderr（默认关闭）──
        if _dev_trace_enabled():
            try:
                status = "ok" if ok else "FAILED"
                extra = f": {record['error']}" if record["error"] else ""
                sys.stderr.write(
                    f"[TRACE] {ctx.category}·{ctx.name} {status} "
                    f"({duration_ms:.0f}ms){extra}\n"
                )
                sys.stderr.flush()
            except Exception:
                pass

        # 训练/平台等低频操作：只记录失败或超过 1s 的成功
        if getattr(ctx, "slow_only", False) and not ctx.has_error and duration_ms < 1000:
            return

        min_dur = self._config.get("min_duration_ms", 0)
        if 0 < duration_ms < min_dur:
            return

        icon = self.CATEGORY_ICONS.get(ctx.category, "•")
        indent = "  " * ctx.depth if ctx.depth else ""

        # ★ v2.0.0: 耗时异常告警
        max_dur_map = self._config.get("max_duration_ms", {})
        max_dur = max_dur_map.get(ctx.category, 0) if isinstance(max_dur_map, dict) else 0
        slow_flag = ""
        if max_dur > 0 and duration_ms > max_dur:
            slow_flag = f" [SLOW] (>{max_dur}ms)"

        if not ctx.has_error:
            self._log.info(
                f"{indent}[CRON] {icon} {ctx.category}·{ctx.name}"
                f" → ok ({duration_ms:.0f}ms){slow_flag}"
            )
        else:
            # 汇总错误详情
            detail = all_error_msgs[0] if all_error_msgs else "unknown"

            self._log.info(
                f"{indent}[CRON] [ERR] {ctx.category}·{ctx.name}"
                f" → failed ({duration_ms:.0f}ms): {detail}{slow_flag}"
            )

            # ★ v2.0.0: 附加 traceback 到日志
            tb_details = [d for d in ctx.error_details
                          if d.get("type") == "traceback"]
            if tb_details:
                for tb_d in tb_details:
                    tb_lines = tb_d["content"].splitlines()
                    for line in tb_lines:
                        self._log.info(f"{indent}  [TB] {line.strip()}")

    # ── 装饰器: @log_client.track("feature", "name") ──────

    def track(self, category: str, name: str = None, metadata: dict = None,
              slow_only: bool = False):
        """装饰器工厂：自动追踪函数执行。

        参数只记录类型/长度，不记录内容（隐私脱敏）。
        """
        def decorator(func):
            display_name = name or func.__name__
            func_metadata = dict(metadata) if metadata else {}

            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                call_meta = dict(func_metadata)
                if args or kwargs:
                    desc = describe_call_args(args, kwargs)
                    if desc:
                        call_meta["args"] = desc
                ctx = self.begin(category, display_name, metadata=call_meta,
                                 slow_only=slow_only)
                start = time.time()
                try:
                    result = func(*args, **kwargs)
                    elapsed = (time.time() - start) * 1000
                    self.end(ctx, elapsed)
                    return result
                except Exception as e:
                    import sys
                    _, _, tb = sys.exc_info()
                    self._on_exception(type(e), e, tb)
                    elapsed = (time.time() - start) * 1000
                    self.end(ctx, elapsed)
                    raise

            return wrapper
        return decorator

    # ── 上下文管理器: with log_client.track_ctx("api","x") ─

    def track_ctx(self, category: str, name: str, metadata: dict = None,
                  slow_only: bool = False):
        """上下文管理器：自动追踪 with 块执行。"""
        ctx = self.begin(category, name, metadata=metadata, slow_only=slow_only)
        start = time.time()

        class _ChronicleCM:
            def __enter__(self):
                return ctx

            def __exit__(self, exc_type, exc_val, exc_tb):
                if exc_type is not None:
                    self._chronicle._on_exception(exc_type, exc_val, exc_tb)
                elapsed = (time.time() - start) * 1000
                self._chronicle.end(ctx, elapsed)
                return False  # 不抑制异常

        _ChronicleCM._chronicle = self
        return _ChronicleCM()

    # ── ★ v2.0.0: 守护日志环支持（写入 LogClient ring buffer）──

    def _write_ring_snapshot(self):
        """将当前活跃上下文写入守护日志环（供崩溃后分析）。"""
        if hasattr(self._log, '_ring_buffer') and self._stack:
            lineage = " → ".join(ctx.to_lineage() for ctx in self._stack)
            self._log._ring_snapshot(f"[CRON-SNAP] {lineage}")
