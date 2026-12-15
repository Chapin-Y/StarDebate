"""StarDebate 日志服务 — 独立进程运行，与主窗口解耦 (v2.1.0)
============================================================================
v2.1.0 新增功能（崩溃定位优化）:
  ★ 守护日志环 — LogClient 内部环形缓冲区，崩溃前最后 N 条日志不丢失
  ★ sys.excepthook — 捕获 Python 未捕获异常，自动关联起居注上下文
  ★ Qt message handler — 拦截 Qt C++ 层 qWarning/qCritical/qFatal
  ★ 崩溃自动分析 — SystemHealthMonitor 分析崩溃前日志，输出诊断摘要
  ★ chronicle 快照传递 — closeEvent 发送 lineage 快照至 LogService

职责：
  - 独立 multiprocessing.Process，主窗口崩溃不影响日志写入
  - 拥有独立的 LogManager 实例，统一管理日志文件
  - 通过 multiprocessing.Queue 接收日志/监视/控制指令
  - 内置 SystemHealthMonitor 线程：主进程存活检测 + 背压监控 + 心跳超时
  - 对外提供 LogClient 轻量客户端（供主进程使用）
  - ★ 内嵌 ActivityChronicle 起居注：自动追踪功能/插件/API/AI 成功/失败

使用方式:
    # 启动器侧
    from star_debate_log import LogService, LogClient

    log_service = LogService(project_root, log_queue, result_queue)
    log_service.start()
    log_path = result_queue.get(timeout=10)['log_path']

    log_client = LogClient(log_queue, log_path)
    log_client.info("应用启动")

    # ★ 起居注装饰器:
    @log_client.track("feature", "my_func")
    def my_func(): ...

    # ★ 起居注上下文管理器:
    with log_client.track_ctx("api", "endpoint"):
        do_request()

    # 关闭时
    log_client.shutdown()
    log_service.join(timeout=5)

依赖:
  - workers/diagnostics/debug_console/log_manager.py → LogManager
  - workers/diagnostics/debug_console/chronicle → ActivityChronicle (起居注)
  - 所有日志写入由 LogService 进程独占，避免文件竞争
============================================================================
"""
import os
import sys
import time
import json
import queue
import sqlite3
import ctypes
import threading
import collections
import multiprocessing
import traceback as tb_module
from datetime import datetime
from typing import Optional


# ── 日志管理器（由 LogService 进程独占）─────────────────────────────
from workers.diagnostics.debug_console.log_manager import LogManager

# ── 起居注（LogClient 内嵌组件）───────────────────────────────────
from workers.diagnostics.debug_console.chronicle import ActivityChronicle, ChronicleContext

# ── 统一脱敏层 + 运行时状态快照 ────────────────────────────────────
from workers.diagnostics.debug_console.log_sanitizer import sanitize_text
from workers.diagnostics.debug_console.runtime_state import (
    RuntimeStateWriter,
    load_runtime_state,
)


# ============================================================================
#  LogClient — 主进程使用的轻量日志客户端（通过队列发送，非阻塞）
# ============================================================================

class LogClient:
    """轻量日志发送客户端 (v2.1.0 崩溃定位增强)。

    在主进程中使用，将所有日志/监视指令通过 multiprocessing.Queue
    发送到 LogService 独立进程。队列满或断开时自动降级为文件直写。

    ★ 内嵌 ActivityChronicle 起居注：error/warn 自动标记上下文，
      装饰器/上下文管理器自动追踪操作成功/失败。标签: [CRON]

    ★ v2.1.0 新增:
      - 守护日志环 (_ring_buffer): 内存中保留最近 N 条日志，崩溃时随快照写入
      - sys.excepthook 注入: 捕获未处理异常
      - Qt message handler 注入: 拦截 Qt 内部错误
    """

    # 守护日志环默认容量
    DEFAULT_RING_SIZE = 200

    def __init__(self, log_queue: multiprocessing.Queue, log_path: Optional[str] = None,
                 ring_size: int = None):
        self._queue = log_queue
        self._log_path = log_path
        self._emergency_count = 0
        self._last_success_ts = time.time()
        self._last_ping_ts = time.time()

        # 队列丢弃统计（有界队列满载时丢弃 DEBUG/INFO 并计数）
        self._drop_lock = threading.Lock()
        self._dropped_count = 0
        self._dropped_since_report = 0
        self._last_drop_report_ts = 0.0
        self._last_ring_sync_ts = 0.0

        # 运行时上下文（供 RuntimeStateWriter 快照，脱敏后写出）
        self._runtime_context: dict = {}
        self._runtime_state_cache: dict = {}
        self._last_issue: Optional[dict] = None

        # ★ v2.1.0 守护日志环
        self._ring_size = ring_size or self.DEFAULT_RING_SIZE
        self._ring_buffer = collections.deque(maxlen=self._ring_size)
        self._ring_lock = threading.Lock()

        # ★ 起居注 (内嵌组件)
        self._chronicle = ActivityChronicle(self)

        # ★ v2.1.0 安装全局异常钩子
        self._install_global_hooks()

        # ★ 运行时状态快照写入器（每 2s 原子写 runtime_state.json）
        self._runtime_writer: Optional[RuntimeStateWriter] = None
        try:
            log_dir = os.path.dirname(log_path) if log_path else ""
            if log_dir:
                self._runtime_writer = RuntimeStateWriter(self, log_dir)
                self._runtime_writer.start()
        except Exception:
            self._runtime_writer = None

    # ── ★ v2.1.0 全局异常钩子 ──────────────────────────────────

    def _install_global_hooks(self):
        """安装全局异常钩子（sys.excepthook + Qt message handler）。

        注意：Qt message handler 需要在 QApplication 创建后安装，
        由 StarDebate_app._init_chronicle() 在 QApplication 创建后调用。
        """
        # sys.excepthook: 捕获 Python 未捕获异常
        self._orig_excepthook = sys.excepthook

        def _chronicle_excepthook(etype, value, tb):
            """未捕获异常统一出口 → 起居注自动标记。

            ★ v2.2.0: 增强鲁棒性
            - try/except 内每步独立保护，避免日志环节卡住整个进程
            - 始终调用原始 hook 输出到 stderr（内层 + 外层双重保障）
            - 紧急情况直接 sys.__excepthook__ 兜底
            """
            # 第一步：无论如何先把异常信息写到 stderr（不依赖任何队列）
            try:
                default_hook = getattr(sys, '__excepthook__', sys.excepthook)
                if default_hook is not _chronicle_excepthook:
                    default_hook(etype, value, tb)
                elif self._orig_excepthook:
                    self._orig_excepthook(etype, value, tb)
            except Exception:
                pass

            # 第二步：轻量内存操作（环形缓冲区）
            try:
                self._ring_snapshot(
                    f"[UNCAUGHT] {etype.__name__}: {value}"
                )
            except Exception:
                pass

            # 第三步：起居注记录
            try:
                self._chronicle._on_exception(etype, value, tb)
            except Exception:
                pass

            # 第四步：traceback 提取和记录（有超时风险的操作独立 try）
            try:
                tb_str = "".join(tb_module.format_exception(etype, value, tb))
                self.error(f"[UNCAUGHT] {etype.__name__}: {value}")
                with self._ring_lock:
                    for line in tb_str.splitlines()[-20:]:
                        self._ring_buffer.append(
                            (time.time(), "ERROR",
                             sanitize_text(f"[TB] {line.strip()}"))
                        )
            except Exception:
                # 队列投递失败 → 紧急直写 stderr
                try:
                    sys.stderr.write(
                        f"[UNCAUGHT] {etype.__name__}: {value}\n"
                    )
                except Exception:
                    pass

        sys.excepthook = _chronicle_excepthook

    def install_qt_handler(self):
        """安装 Qt message handler（需在 QApplication 创建后调用）。

        拦截 QMessageHandler 级别的 qWarning/qCritical/qFatal，
        自动关联起居注上下文标记。

        ★ 记录完整 QMessageLogContext（文件/行号/函数/分类 + 错误代码）
        """
        try:
            from PyQt5.QtCore import qInstallMessageHandler, QtMsgType
        except ImportError:
            return

        # QtMsgType 错误代码映射
        _QT_MSG_NAMES = {
            QtMsgType.QtDebugMsg: ("DEBUG", 0),
            QtMsgType.QtWarningMsg: ("WARN", 1),
            QtMsgType.QtCriticalMsg: ("CRITICAL", 2),
            QtMsgType.QtFatalMsg: ("FATAL", 3),
            QtMsgType.QtInfoMsg: ("INFO", 4),
        }

        # 保存原始 handler
        self._orig_qt_handler = None

        def _qt_message_handler(msg_type, context, msg):
            """Qt 内部消息拦截 → 起居注自动记录（含完整上下文）。"""
            try:
                # 提取 QMessageLogContext 信息
                ctx_file = getattr(context, 'file', '') or ''
                ctx_line = getattr(context, 'line', 0) or 0
                ctx_func = getattr(context, 'function', '') or ''
                ctx_cat = getattr(context, 'category', '') or ''

                # 构建定位串: qwidget.cpp:L4832:QWidget::setParent
                loc_parts = []
                if ctx_file:
                    fname = ctx_file.split('/')[-1].split('\\')[-1]
                    loc_parts.append(fname)
                if ctx_line:
                    loc_parts.append(f"L{ctx_line}")
                if ctx_func:
                    fn = ctx_func.split('(')[0].split('::')[-1]
                    if fn and len(fn) < 60:
                        loc_parts.append(fn)
                location = ":".join(loc_parts) if loc_parts else ""
                loc_suffix = f" [{location}]" if location else ""
                type_name, type_code = _QT_MSG_NAMES.get(msg_type, ("?", -1))

                if msg_type == QtMsgType.QtFatalMsg:
                    full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                    self._chronicle._on_error("ERROR", full_msg)
                    self.error(full_msg)
                elif msg_type == QtMsgType.QtCriticalMsg:
                    full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                    self._chronicle._on_error("ERROR", full_msg)
                    self.error(full_msg)
                elif msg_type == QtMsgType.QtWarningMsg:
                    full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                    self.warn(full_msg)
            except Exception:
                pass

        self._orig_qt_handler = qInstallMessageHandler(_qt_message_handler)

    def uninstall_qt_handler(self):
        """恢复 Qt message handler。"""
        if hasattr(self, '_orig_qt_handler') and self._orig_qt_handler:
            try:
                from PyQt5.QtCore import qInstallMessageHandler
                qInstallMessageHandler(self._orig_qt_handler)
            except Exception:
                pass

    def uninstall_global_hooks(self):
        """卸载全局异常钩子，恢复原始状态。"""
        if hasattr(self, '_orig_excepthook') and self._orig_excepthook:
            sys.excepthook = self._orig_excepthook
        self.uninstall_qt_handler()

    # ── ★ v2.1.0 守护日志环 ──────────────────────────────────

    def _ring_snapshot(self, message: str):
        """写入环形缓冲区（不经过队列，崩溃时保留本地；自动脱敏）。"""
        with self._ring_lock:
            self._ring_buffer.append(
                (time.time(), "SNAP", sanitize_text(message))
            )

    def dump_ring_buffer(self) -> list:
        """导出环形缓冲区全部内容（崩溃快照用）。"""
        with self._ring_lock:
            return list(self._ring_buffer)

    def get_ring_size(self) -> int:
        """获取环形缓冲区当前条目数。"""
        with self._ring_lock:
            return len(self._ring_buffer)

    # ── 公开日志方法 ──────────────────────────────────────────

    def info(self, message: str):
        self._send("INFO", message)

    def warn(self, message: str):
        self._send("WARN", message)
        self._chronicle._on_error("WARN", message)

    def error(self, message: str):
        self._send("ERROR", message)
        self._chronicle._on_error("ERROR", message)

    def debug(self, message: str):
        self._send("DEBUG", message)

    def log(self, level: str, message: str):
        """兼容 LogManager.log() 接口。"""
        self._send(level, message)
        if level in ("ERROR", "WARN"):
            self._chronicle._on_error(level, message)

    # ── 运行时状态上下文 ──────────────────────────────────────

    def set_runtime_context(self, **kwargs):
        """更新运行时上下文（供 RuntimeStateWriter 快照）。

        支持字段：phase / version / theme / project / debate / page。
        写入快照前会统一脱敏。
        """
        try:
            for k, v in kwargs.items():
                if v is not None:
                    self._runtime_context[str(k)] = v
            writer = getattr(self, "_runtime_writer", None)
            if writer is not None:
                writer.request_snapshot()
        except Exception:
            pass

    def _record_issue(self, level: str, message: str):
        try:
            self._last_issue = {
                "level": level,
                "message": sanitize_text(str(message))[:200],
                "ts": time.strftime("%H:%M:%S"),
            }
            writer = getattr(self, "_runtime_writer", None)
            if writer is not None:
                writer.request_snapshot()
        except Exception:
            pass

    @property
    def dropped_log_count(self) -> int:
        with self._drop_lock:
            return self._dropped_count

    def queue_size(self) -> int:
        try:
            return int(self._queue.qsize())
        except Exception:
            return 0

    # ── 监视专用通道 ──────────────────────────────────────────

    def monitor(self, tag: str, message: str):
        """发送监视钩子日志（带标签）。"""
        self._send_monitor(tag, message)

    # ── 控制指令 ──────────────────────────────────────────────

    def shutdown(self):
        """通知 LogService 正常退出（先停止快照线程）。"""
        try:
            if self._runtime_writer is not None:
                self._runtime_writer.stop()
        except Exception:
            pass
        try:
            self._queue.put_nowait({"type": "shutdown"})
        except Exception:
            pass

    def heartbeat(self):
        """轻量心跳：刷新主循环存活时间戳并向 LogService 报心跳。"""
        self._last_ping_ts = time.time()
        try:
            self._queue.put_nowait({
                "type": "heartbeat",
                "timestamp": time.time(),
            })
        except Exception:
            pass

    def set_emergency_info(self, emergency_count: int, last_heartbeat: float,
                           chronicle_snapshot: dict = None,
                           ring_buffer_data: list = None):
        """主进程关闭前向 LogService 发送应急统计（用于崩溃快照）。

        ★ v2.1.0: 新增 chronicle_snapshot + ring_buffer_data
        """
        try:
            payload = {
                "type": "emergency_info",
                "emergency_count": emergency_count,
                "last_heartbeat": last_heartbeat,
            }
            if chronicle_snapshot is not None:
                payload["chronicle_snapshot"] = chronicle_snapshot
            if ring_buffer_data is not None:
                payload["ring_buffer_data"] = ring_buffer_data
            self._queue.put_nowait(payload)
        except Exception:
            pass

    # ── ★ 起居注公开 API ─────────────────────────────────────

    def track(self, category: str, name: str = None, metadata: dict = None):
        """装饰器工厂：自动追踪函数执行。标签: [CRON]

        用法:
            @log_client.track("feature", "ai_analysis")
            def run(): ...

            @log_client.track("api")
            def call(): ...  # name 自动取 func.__name__

            @log_client.track("feature", "export", metadata={"path": "/x"})
            def export(): ...  # ★ v2.0.0 元数据

        函数正常返回 → [CRON] ✅ category·name → ok (ms)
        函数内 error/warn → [CRON] ❌ category·name → failed (ms): detail
        """
        return self._chronicle.track(category, name, metadata)

    def track_ctx(self, category: str, name: str, metadata: dict = None):
        """上下文管理器：自动追踪 with 块执行。标签: [CRON]

        用法:
            with log_client.track_ctx("api", "endpoint") as ctx:
                do_request()
                if fail:
                    log_client.error("failed")  # → ctx.has_error = True

        with 正常退出 → [CRON] ✓ category·name → ok (ms)
        with 内 error/warn → [CRON] ❌ category·name → failed (ms): detail
        """
        return self._chronicle.track_ctx(category, name, metadata)

    @property
    def chronicle_enabled(self) -> bool:
        """起居注总开关。"""
        return self._chronicle.enabled

    @chronicle_enabled.setter
    def chronicle_enabled(self, value: bool):
        self._chronicle.enabled = value

    @property
    def chronicle(self) -> ActivityChronicle:
        """起居注实例（供高级用法）。"""
        return self._chronicle

    # ── 内部方法 ──────────────────────────────────────────────

    def _put_or_drop(self, cmd: dict, level: str) -> bool:
        """有界队列投递：满载时按级别丢弃（DEBUG/INFO 丢弃并计数），
        关键级别（WARN/ERROR）降级为应急直写，保证关键错误落盘。"""
        try:
            self._queue.put_nowait(cmd)
            self._last_success_ts = time.time()
            if self._emergency_count > 0:
                self._emergency_count = 0
            self._maybe_report_dropped()
            return True
        except queue.Full:
            if level in ("DEBUG", "INFO"):
                with self._drop_lock:
                    self._dropped_count += 1
                    self._dropped_since_report += 1
                return False
            self._emergency_write(level, cmd.get("message", ""))
            return False
        except Exception:
            self._emergency_write(level, cmd.get("message", ""))
            return False

    def _maybe_report_dropped(self):
        """周期性把队列丢弃计数作为一条 WARN 通知 LogService。"""
        with self._drop_lock:
            pending = self._dropped_since_report
            if pending <= 0:
                return
            now = time.time()
            if now - self._last_drop_report_ts < 5.0:
                return
            self._last_drop_report_ts = now
            self._dropped_since_report = 0
        try:
            self._queue.put_nowait({
                "type": "log",
                "level": "WARN",
                "message": f"[SYS] 日志队列过载，已丢弃 {pending} 条 DEBUG/INFO 日志",
            })
            self._last_success_ts = time.time()
        except Exception:
            with self._drop_lock:
                self._dropped_since_report += pending

    def _send(self, level: str, message: str):
        """发送普通日志指令（脱敏后写入环缓冲 + 有界队列）。"""
        safe_msg = sanitize_text(str(message))
        with self._ring_lock:
            self._ring_buffer.append((time.time(), level, safe_msg))

        if level in ("ERROR", "WARN"):
            self._record_issue(level, safe_msg)

        ok = self._put_or_drop({
            "type": "log",
            "level": level,
            "message": safe_msg,
        }, level)

        # ERROR 立即同步一次守护日志环（节流 1s），确保崩溃前最后日志能进 LogService
        if level == "ERROR":
            now = time.time()
            if now - self._last_ring_sync_ts >= 1.0:
                self._last_ring_sync_ts = now
                self._send_runtime_snapshot()

        return ok

    def _send_monitor(self, tag: str, message: str):
        """发送监视钩子日志指令（脱敏后入环缓冲 + 队列，不再附带快照）。"""
        safe_msg = sanitize_text(f"[{tag}] {message}")
        with self._ring_lock:
            self._ring_buffer.append((time.time(), "MONITOR", safe_msg))
        self._put_or_drop({
            "type": "monitor",
            "level": "INFO",
            "message": safe_msg,
            "timestamp": time.time(),
        }, "INFO")

    def _send_runtime_snapshot(self):
        """把起居注快照 + 守护日志环尾部推送给 LogService（崩溃分析用）。"""
        try:
            snap = self._chronicle.get_crash_snapshot()
            ring = self.dump_ring_buffer()[-100:]
            self._queue.put_nowait({
                "type": "runtime_snapshot",
                "timestamp": time.time(),
                "emergency_count": self._emergency_count,
                "last_heartbeat": self._last_success_ts,
                "chronicle_snapshot": snap,
                "ring_buffer_data": ring,
            })
        except Exception:
            pass

    def _emergency_write(self, level: str, message: str):
        """应急降级：直接写日志文件（绕过队列，确保关键日志落盘）。"""
        self._emergency_count += 1
        if not self._log_path:
            return
        try:
            now = datetime.now()
            ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
            entry = f"[{ts}] [{level}] {sanitize_text(str(message))}\n"

            # 每 10 次应急写入前追加一条警告
            if self._emergency_count == 1 or self._emergency_count % 10 == 0:
                warn_entry = (
                    f"[{ts}] [WARN] [EMERGENCY] 日志队列不可用，"
                    f"已降级为文件直写 (第{self._emergency_count}次)\n"
                )
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(warn_entry + entry)
            else:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(entry)
        except Exception:
            pass

    @property
    def emergency_count(self) -> int:
        return self._emergency_count

    @property
    def last_heartbeat(self) -> float:
        return self._last_success_ts


# ============================================================================
#  SystemHealthMonitor — LogService 内的独立系统监视线程 (v2.1.0)
# ============================================================================

class SystemHealthMonitor(threading.Thread):
    """系统健康监视线程（在 LogService 进程内运行）(v2.1.0 崩溃分析增强)。

    职责：
      - 主进程 PID 存活检测（每 3 秒）
      - 日志队列背压监控
      - 监视心跳超时检测
      - 崩溃时写入系统快照 ★ 含起居注 lineage + 自动分析报告
      - ★ v2.1.0 守护日志环数据合并
    """

    CHECK_INTERVAL = 3.0  # 检测间隔（秒）
    # 心跳超时（秒）：心跳来源 = LogClient.heartbeat()（主窗口定时器，默认 5s 一次）。
    # 只要主事件循环在转就会持续 ping，待机空闲不应触发；真超时说明主线程卡死。
    HEARTBEAT_TIMEOUT = 15.0
    QUEUE_BACKPRESSURE_THRESHOLD = 500  # 队列积压阈值
    MAX_CONSECUTIVE_MISSES = 3  # 连续不可达次数才判定崩溃

    def __init__(self, main_pid: int, log_queue: multiprocessing.Queue, log_mgr: LogManager):
        super().__init__(daemon=True, name="SysHealthMonitor")
        self._main_pid = main_pid
        self._log_queue = log_queue
        self._log_mgr = log_mgr
        self._running = True
        self._crash_detected = False
        self._last_heartbeat = time.time()
        self._emergency_count = 0
        self._heartbeat_timeouts = 0
        # ★ v2.1.0: 起居注快照数据
        self._chronicle_snapshot: dict = {}
        # ★ v2.1.0: 守护日志环数据
        self._ring_buffer_data: list = []

    def stop(self):
        """通知线程停止。"""
        self._running = False

    def update_heartbeat(self, timestamp: float):
        """更新主进程心跳时间（heartbeat 指令或监视条目均可刷新）。"""
        if timestamp > self._last_heartbeat:
            self._last_heartbeat = timestamp

    def update_emergency_info(self, emergency_count: int, last_heartbeat: float,
                              chronicle_snapshot: dict = None,
                              ring_buffer_data: list = None):
        """更新应急统计信息。

        ★ v2.1.0: 接收起居注快照 + 守护日志环数据
        """
        self._emergency_count = emergency_count
        if last_heartbeat > self._last_heartbeat:
            self._last_heartbeat = last_heartbeat
        if chronicle_snapshot is not None:
            self._chronicle_snapshot = chronicle_snapshot
        if ring_buffer_data is not None:
            self._ring_buffer_data = ring_buffer_data

    @property
    def crash_detected(self) -> bool:
        return self._crash_detected

    def run(self):
        """线程主循环。"""
        # 启动后等待 5 秒，避免启动期间误判
        time.sleep(5)

        consecutive_miss = 0

        while self._running:
            try:
                # ── ① 主进程存活检测 ──────────────────────
                alive = self._is_process_alive(self._main_pid)

                if not alive:
                    consecutive_miss += 1
                    if consecutive_miss >= self.MAX_CONSECUTIVE_MISSES:
                        self._on_main_process_crash()
                        break
                else:
                    consecutive_miss = 0

                # ── ② 队列背压监控 ────────────────────────
                try:
                    qsize = self._log_queue.qsize()
                    if qsize > self.QUEUE_BACKPRESSURE_THRESHOLD:
                        self._log_mgr.warn(
                            f"[SYS] 日志队列积压: {qsize} 条 (阈值: {self.QUEUE_BACKPRESSURE_THRESHOLD})"
                        )
                except NotImplementedError:
                    pass

                # ── ③ 心跳超时检测（主窗口 QTimer 定时 ping）─────
                # 心跳由 LogClient.heartbeat() 提供，与日志量无关：
                # 空闲待机也会持续 ping，只有主事件循环卡死/进程异常才会中断。
                elapsed = time.time() - self._last_heartbeat
                if elapsed > self.HEARTBEAT_TIMEOUT and self._last_heartbeat > 0:
                    self._heartbeat_timeouts += 1
                    self._log_mgr.warn(
                        f"[SYS] 主进程心跳中断: {elapsed:.0f}秒未收到心跳 "
                        f"(最后心跳: {datetime.fromtimestamp(self._last_heartbeat).strftime('%H:%M:%S')})"
                        f" — 主事件循环可能被阻塞"
                    )
                    self._last_heartbeat = time.time()

            except Exception as e:
                try:
                    self._log_mgr.warn(f"[SYS] 健康监视异常: {e}")
                except Exception:
                    pass

            time.sleep(self.CHECK_INTERVAL)

    def _on_main_process_crash(self):
        """主进程崩溃处理：排空队列 + 读取运行时快照 + 输出五段式崩溃报告。"""
        self._crash_detected = True

        # ── ① 排空队列，收集为结构化数据 ─────────────────
        drained = 0
        drained_entries: list = []  # [(level, message, ts), ...]
        try:
            while True:
                try:
                    cmd = self._log_queue.get_nowait()
                    if cmd.get("type") in ("log", "monitor"):
                        level = cmd.get("level", "INFO")
                        message = cmd.get("message", "")
                        ts = cmd.get("timestamp", time.time())
                        self._log_mgr.log(level, f"[DRAINED] {message}")
                        drained_entries.append((level, message, ts))
                        drained += 1
                except Exception:
                    break
        except Exception:
            pass

        # ── ② 输出事实快照 + 时间线报告 ────────────────────
        try:
            self._write_crash_report(drained_entries, drained)
        except Exception as e:
            try:
                self._log_mgr.error(f"[SYS] 崩溃报告生成异常: {e}")
            except Exception:
                pass
        try:
            self._log_mgr.flush()
        except Exception:
            pass

    def _write_crash_report(self, drained_entries: list, drained_count: int):
        """五段式崩溃报告：退出事实 / [STATE] / [CRON] / [RING] / 数据源说明。

        只陈述可验证事实（快照、活动链、日志时间线）与数据完整性，
        不再输出猜测式诊断结论。
        """
        mgr = self._log_mgr
        now = time.time()

        mgr.error("═" * 60)
        mgr.error("═══ [SYS] 主进程异常退出 ═══")
        mgr.error("═" * 60)

        # ── ① 退出事实 ─────────────────────────────────────
        mgr.error("── [1] 退出事实 ──")
        mgr.error(f"  PID: {self._main_pid}")
        mgr.error(f"  退出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        if self._last_heartbeat > 0:
            mgr.error(f"  最后心跳: {now - self._last_heartbeat:.0f} 秒前")
        else:
            mgr.error("  最后心跳: (未知)")
        mgr.error(f"  队列残留（已排空）: {drained_count} 条")
        mgr.error(f"  应急写入次数: {self._emergency_count}")
        mgr.error(f"  心跳超时告警次数: {self._heartbeat_timeouts}")

        # ── ② [STATE] 运行时快照 ───────────────────────────
        mgr.error("── [2] [STATE] 运行时快照 ──")
        state = load_runtime_state(mgr.log_dir)
        state_age = None
        if state:
            try:
                state_age = now - float(state.get("ts", now))
            except (TypeError, ValueError):
                state_age = None
            age_text = f"{state_age:.1f} 秒前" if state_age is not None else "时间未知"
            mgr.error(f"  快照时间: {state.get('time', '?')} ({age_text})")
            lc = state.get("lifecycle", {}) or {}
            mgr.error(
                f"  生命周期: 阶段={lc.get('phase') or '(无)'} | 版本={lc.get('version') or '?'}"
                f" | 主题={lc.get('theme') or '?'} | 运行={lc.get('uptime_s', 0)}s"
            )
            ctx = state.get("context", {}) or {}
            mgr.error(
                f"  上下文: 项目={ctx.get('project') or '(无)'}"
                f" | 辩论={ctx.get('debate') or '(无)'}"
                f" | 页面={ctx.get('page') or '(无)'}"
            )
            res = state.get("resources", {}) or {}
            mgr.error(
                f"  资源: RSS={res.get('rss_mb', 0)}MB | 线程={res.get('threads', 0)}"
                f" | 句柄={res.get('handles', 0)} | 日志队列积压={res.get('queue_backlog', 0)}"
                f" | 丢弃日志={res.get('dropped_logs', 0)}"
            )
            health = state.get("health", {}) or {}
            mgr.error(f"  健康: 心跳延迟={health.get('heartbeat_age_s', -1)}s")
            li = health.get("last_issue") or {}
            if li:
                mgr.error(
                    f"  最近异常: [{li.get('level', '?')}] {li.get('message', '')}"
                    f" ({li.get('ts', '?')})"
                )
        else:
            mgr.error("  (runtime_state.json 缺失或不可读)")

        # ── ③ [CRON] 活动操作链 ────────────────────────────
        mgr.error("── [3] [CRON] 活动操作链 ──")
        cs = self._chronicle_snapshot or {}
        contexts = cs.get("contexts", []) if isinstance(cs, dict) else []
        if contexts:
            lineage = cs.get("lineage", "")
            if lineage:
                mgr.error(f"  活跃操作链: {lineage}")
            mgr.error(f"  活跃上下文数量: {cs.get('active_count', len(contexts))}")
            for i, ctx_info in enumerate(contexts):
                status = "⚠ 已报错" if ctx_info.get("has_error") else "运行中"
                thread_id = ctx_info.get("thread_id", "?")
                elapsed = ctx_info.get("elapsed_ms", 0)
                mgr.error(
                    f"    [{i}] {ctx_info.get('category')}·{ctx_info.get('name')} "
                    f"(depth={ctx_info.get('depth')}) [{status}] "
                    f"已运行{elapsed:.0f}ms 线程:{thread_id}"
                )
                for ed in (ctx_info.get("error_details") or [])[:2]:
                    content = str(ed.get("content", "")).replace("\n", " ")[:160]
                    mgr.error(f"       └ {content}")
                metadata = ctx_info.get("metadata") or {}
                if metadata:
                    meta_str = ", ".join(
                        f"{k}={v}" for k, v in list(metadata.items())[:4]
                    )
                    mgr.error(f"       └ 元数据: {meta_str}")
        else:
            mgr.error("  (无活跃操作上下文)")

        # ── ④ [RING] 最近日志 + 10 秒 error/warn 时间线 ────
        mgr.error("── [4] [RING] 最近日志 ──")
        ring_data = self._ring_buffer_data or []
        if ring_data:
            for entry in ring_data[-100:]:
                try:
                    ts, level, msg = entry
                    dt = datetime.fromtimestamp(float(ts)).strftime('%H:%M:%S')
                    mgr.error(f"  [{dt}] [{level}] {str(msg)[:200]}")
                except Exception:
                    continue
        else:
            mgr.error("  (守护日志环为空)")

        # 合并数据源做最近 10 秒 error/warn 时间线
        combined = []
        for level, msg, ts in drained_entries:
            combined.append((float(ts), level, msg))
        for entry in ring_data:
            try:
                ts, level, msg = entry
                combined.append((float(ts), level, msg))
            except Exception:
                continue
        timeline = []
        if combined:
            latest = max(e[0] for e in combined)
            cutoff = latest - 10.0
            timeline = sorted(
                [e for e in combined
                 if e[1] in ("ERROR", "WARN") and e[0] >= cutoff],
                key=lambda x: x[0],
            )
        mgr.error(f"  最近 10 秒 error/warn: {len(timeline)} 条")
        for ts, level, msg in timeline[-20:]:
            dt = datetime.fromtimestamp(ts).strftime('%H:%M:%S')
            mgr.error(f"    [{dt}] [{level}] {str(msg)[:200]}")

        # ── ⑤ 数据源完整性说明 ─────────────────────────────
        mgr.error("── [5] 数据源说明 ──")
        if state:
            age_txt = f"距今 {state_age:.1f}s" if state_age is not None else "时间未知"
            mgr.error(f"  runtime_state.json: 可读 ({age_txt})")
        else:
            mgr.error("  runtime_state.json: 缺失")
        mgr.error(f"  起居注快照: {len(contexts)} 个活跃上下文")
        mgr.error(f"  守护日志环: 最近一次同步 {len(ring_data)} 条")
        mgr.error(f"  队列排空: {drained_count} 条")
        mgr.error("═" * 60)

    @staticmethod
    def _is_process_alive(pid: int) -> bool:
        """检查指定 PID 的进程是否存活。

        Windows: kernel32 OpenProcess + GetExitCodeProcess
        Linux/macOS: os.kill(pid, 0)
        """
        if sys.platform != "win32":
            try:
                os.kill(pid, 0)
                return True
            except (OSError, PermissionError):
                return False

        # ── Windows: kernel32 API ──────────────────────────
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259

        try:
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if handle == 0 or handle is None:
                return False

            exit_code = ctypes.c_ulong()
            result = ctypes.windll.kernel32.GetExitCodeProcess(
                handle, ctypes.byref(exit_code)
            )
            ctypes.windll.kernel32.CloseHandle(handle)

            if result == 0:
                return False
            return exit_code.value == STILL_ACTIVE
        except Exception:
            return False


# ============================================================================
#  LogService — 日志服务独立进程
# ============================================================================

class LogService(multiprocessing.Process):
    """日志服务独立进程。

    主进程通过 multiprocessing.Queue 发送指令，LogService 在独立
    进程中写入日志文件。主窗口崩溃不影响日志写入。

    指令格式:
        {"type": "log", "level": "INFO", "message": "..."}
        {"type": "monitor", "level": "INFO", "message": "[TAG] ...", "timestamp": 1234567890.0}
        {"type": "emergency_info", "emergency_count": 5, "last_heartbeat": 1234567890.0,
         "chronicle_snapshot": {...}, "ring_buffer_data": [...]}  ★ v2.1.0
        {"type": "heartbeat", "timestamp": 1234567890.0}  ★ 只刷新心跳，不写日志
        {"type": "shutdown"}
    """

    def __init__(
        self,
        project_root: str,
        log_queue: multiprocessing.Queue,
        result_queue: multiprocessing.Queue,
        auto_clean_enabled: bool = True,
    ):
        super().__init__(name="StarDebate-LogService", daemon=False)
        self._project_root = project_root
        self._log_queue = log_queue
        self._result_queue = result_queue
        self._auto_clean_enabled = auto_clean_enabled

    def run(self):
        """进程入口：初始化 LogManager → 启动健康监视 → 主循环处理指令。"""
        log_mgr: Optional[LogManager] = None
        health_monitor: Optional[SystemHealthMonitor] = None

        try:
            # ── ① 初始化 LogManager ──────────────────────────
            log_mgr = LogManager(self._project_root)
            log_mgr.info("═══ LogService 已启动 ═══")

            # ── ② 自动清理旧日志（根据配置决定）─────────────
            if self._auto_clean_enabled:
                cleaned = log_mgr.auto_clean()
                if cleaned > 0:
                    log_mgr.info(f"自动清理: 已删除 {cleaned} 个过期日志文件（>7天）")
                else:
                    log_mgr.info("自动清理: 无过期日志文件")
            else:
                log_mgr.info("自动清理: 已关闭（log_settings.json 中 auto_clean=false）")

            log_mgr.info(f"日志文件: {log_mgr.log_path}")

            # ── ③ 发送初始化结果给主进程 ─────────────────────
            self._result_queue.put({
                "log_path": log_mgr.log_path,
                "log_dir": log_mgr.log_dir,
                "status": "ready",
            })

            # ── ④ 启动系统健康监视线程 ───────────────────────
            main_pid = os.getppid()  # LogService 的父进程 = 启动器 = 主进程
            health_monitor = SystemHealthMonitor(main_pid, self._log_queue, log_mgr)
            health_monitor.start()
            log_mgr.info(f"[SYS] 系统健康监视已启动 (监控 PID: {main_pid})")

            # ── ⑤ 主循环：处理日志队列指令 ───────────────────
            log_mgr.info("[SYS] 日志服务进入主循环，等待指令...")

            while True:
                try:
                    # 阻塞等待指令，超时 1 秒以检查健康监视状态
                    cmd = self._log_queue.get(timeout=1.0)

                    cmd_type = cmd.get("type", "")

                    if cmd_type == "shutdown":
                        log_mgr.info("═══ LogService 正常关闭 ═══")
                        break

                    elif cmd_type == "log":
                        level = cmd.get("level", "INFO")
                        message = cmd.get("message", "")
                        log_mgr.log(level, message)

                    elif cmd_type == "monitor":
                        level = cmd.get("level", "INFO")
                        message = cmd.get("message", "")
                        timestamp = cmd.get("timestamp", time.time())
                        log_mgr.log(level, message)
                        # 更新健康监视心跳
                        if health_monitor:
                            health_monitor.update_heartbeat(timestamp)

                    elif cmd_type == "heartbeat":
                        # 轻量心跳：不写日志，只刷新健康监视时间戳
                        if health_monitor:
                            health_monitor.update_heartbeat(
                                cmd.get("timestamp", time.time())
                            )

                    elif cmd_type == "emergency_info":
                        emergency_count = cmd.get("emergency_count", 0)
                        last_heartbeat = cmd.get("last_heartbeat", time.time())
                        chronicle_snapshot = cmd.get("chronicle_snapshot", {})
                        ring_buffer_data = cmd.get("ring_buffer_data", [])
                        if health_monitor:
                            health_monitor.update_emergency_info(
                                emergency_count, last_heartbeat,
                                chronicle_snapshot, ring_buffer_data
                            )

                    elif cmd_type == "runtime_snapshot":
                        # 主进程定时/ERROR 即时的运行时快照 + 日志环尾部
                        if health_monitor:
                            health_monitor.update_emergency_info(
                                cmd.get("emergency_count", 0),
                                cmd.get("last_heartbeat", time.time()),
                                cmd.get("chronicle_snapshot", {}),
                                cmd.get("ring_buffer_data", []),
                            )

                    else:
                        log_mgr.warn(f"[SYS] 未知指令类型: {cmd_type}")

                except Exception:
                    # 超时或其他异常，检查是否需要退出
                    if health_monitor and health_monitor.crash_detected:
                        # 主进程已崩溃，健康监视已写入快照
                        break
                    continue

        except Exception as e:
            # LogService 自身异常：尝试写入错误信息
            try:
                if log_mgr:
                    log_mgr.error(f"[SYS] LogService 内部异常: {e}")
            except Exception:
                pass
            # 通知主进程初始化失败
            try:
                self._result_queue.put({
                    "log_path": "",
                    "status": "error",
                    "error": str(e),
                })
            except Exception:
                pass

        finally:
            # ── 清理 ──────────────────────────────────────────
            if health_monitor:
                health_monitor.stop()
                health_monitor.join(timeout=3)
            if log_mgr:
                try:
                    log_mgr.info("[SYS] LogService 进程退出")
                except Exception:
                    pass
                try:
                    log_mgr.close()
                except Exception:
                    pass


# ============================================================================
#  模块导出
# ============================================================================

__all__ = [
    "LogService",
    "LogClient",
    "SystemHealthMonitor",
    "ActivityChronicle",
    "ChronicleContext",
]
