"""tools 脚本执行器 —— QProcess 异步运行 + 逐行回灌。

源码版与 EXE 版共用一条命令：

    源码: python StarDebate.py --run-tool <脚本> <参数...>
    EXE : StarDebate.exe --run-tool <脚本> <参数...>

Python 层输出由 ``tool_runtime`` 重定向到临时文件，本模块以 120ms 轮询增量读取，
因此不受 ``console=False`` 影响。进程级 stdout/stderr 丢弃，避免 C 层写满管道阻塞。
"""

from __future__ import annotations

import codecs
import os
import shutil
import sys
import tempfile
import time
from typing import Optional

from PyQt5.QtCore import (
    QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal,
)

from components.resources.res_path import get_resource_root

from .tool_registry import ToolInfo


_POLL_INTERVAL_MS = 120
_MAX_LINES = 4000
_MAX_LINE_CHARS = 4000


class ToolRunner(QObject):
    """单个 tools 脚本的异步执行器（同时只允许一个实例运行）。"""

    started = pyqtSignal(str, str)          # (短名, 命令行)
    output = pyqtSignal(str, str, str)      # (level, 文本, 短名)
    finished = pyqtSignal(str, int, int, str)  # (短名, 退出码, 耗时ms, 状态)
    failed = pyqtSignal(str)                # 启动失败原因

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc: Optional[QProcess] = None
        self._tool: Optional[ToolInfo] = None
        self._name = ""
        self._running = False
        self._finished_emitted = False
        self._timed_out = False
        self._cancelled = False
        self._started_at = 0.0
        self._tmpdir = ""
        self._out_path = ""
        self._err_path = ""
        self._pos = {"out": 0, "err": 0}
        self._buffers = {"out": "", "err": ""}
        self._decoders = {
            "out": codecs.getincrementaldecoder("utf-8")("replace"),
            "err": codecs.getincrementaldecoder("utf-8")("replace"),
        }
        self._line_count = 0
        self._truncated = False

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._drain_all)

        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.timeout.connect(self._on_timeout)

    # ── 状态 ──────────────────────────────────────────────────

    def is_running(self) -> bool:
        return self._running

    @property
    def current_name(self) -> str:
        return self._name if self._running else ""

    # ── 启动 ──────────────────────────────────────────────────

    def start(self, tool: ToolInfo, args: list[str]) -> tuple[bool, str]:
        """启动工具脚本。

        Returns:
            (是否成功启动, 失败原因)
        """
        if self._running:
            return False, "已有工具在运行"

        self._reset_state()
        self._tool = tool
        self._name = tool.name
        self._started_at = time.perf_counter()

        try:
            self._tmpdir = tempfile.mkdtemp(prefix="stardebate_tool_")
        except OSError as exc:
            return False, f"创建临时目录失败: {exc}"
        self._out_path = os.path.join(self._tmpdir, "stdout.log")
        self._err_path = os.path.join(self._tmpdir, "stderr.log")

        root = get_resource_root()
        env = QProcessEnvironment.systemEnvironment()
        env.insert("STARDEBATE_TOOL_OUT", self._out_path)
        env.insert("STARDEBATE_TOOL_ERR", self._err_path)
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUNBUFFERED", "1")

        if getattr(sys, "frozen", False):
            program = sys.executable
            argv = ["--run-tool", tool.path] + list(args)
        else:
            program = sys.executable
            entry = os.path.join(root, "StarDebate.py")
            argv = [entry, "--run-tool", tool.path] + list(args)

        proc = QProcess(self)
        proc.setWorkingDirectory(root)
        proc.setProcessEnvironment(env)
        proc.setStandardInputFile(QProcess.nullDevice())
        proc.setStandardOutputFile(QProcess.nullDevice())
        proc.setStandardErrorFile(QProcess.nullDevice())
        proc.finished.connect(self._on_proc_finished)
        proc.errorOccurred.connect(self._on_proc_error)

        self._proc = proc
        self._running = True
        proc.start(program, argv)

        if not proc.waitForStarted(2000):
            self._finalize("failed")
            return False, "进程启动失败"

        self._poll_timer.start()
        self._timeout_timer.start(tool.timeout * 1000)
        self.started.emit(self._name, " ".join([program] + argv))
        return True, ""

    # ── 取消 / 超时 ───────────────────────────────────────────

    def cancel(self):
        """终止当前工具（用户点「取消」或 Esc）。"""
        if not self._running or self._proc is None:
            return
        self._cancelled = True
        self._proc.kill()

    def _on_timeout(self):
        if not self._running or self._proc is None:
            return
        self._timed_out = True
        self._proc.kill()

    # ── 输出读取 ──────────────────────────────────────────────

    def _drain_all(self):
        self._drain(self._out_path, "out", "INFO", final=False)
        self._drain(self._err_path, "err", "ERROR", final=False)

    def _drain(self, path: str, key: str, level: str, final: bool):
        if not path:
            return
        chunk = b""
        try:
            with open(path, "rb") as f:
                f.seek(self._pos[key])
                chunk = f.read()
                self._pos[key] = f.tell()
        except OSError:
            return

        text = self._decoders[key].decode(chunk, final=final)
        buf = self._buffers[key] + text
        parts = buf.split("\n")

        if final:
            self._buffers[key] = ""
            if parts and parts[-1] == "":
                parts.pop()
        else:
            self._buffers[key] = parts.pop() if parts else ""

        for line in parts:
            self._emit_line(level, line)

    def _emit_line(self, level: str, line: str):
        line = line.rstrip("\r")
        if not line:
            return
        if self._line_count >= _MAX_LINES:
            if not self._truncated:
                self._truncated = True
                self.output.emit(
                    "WARN", f"输出超过 {_MAX_LINES} 行，后续内容已截断", self._name)
            return
        self._line_count += 1
        if len(line) > _MAX_LINE_CHARS:
            line = line[:_MAX_LINE_CHARS] + "..."
        self.output.emit(level, line, self._name)

    # ── 进程回调 ──────────────────────────────────────────────

    def _on_proc_finished(self, exit_code: int, _status):
        if self._timed_out:
            state = "timeout"
        elif self._cancelled:
            state = "cancelled"
        elif exit_code == 0:
            state = "ok"
        else:
            state = "failed"
        self._finalize(state, exit_code)

    def _on_proc_error(self, error):
        if error == QProcess.FailedToStart and self._running:
            self.failed.emit("进程启动失败")
            self._finalize("failed")
        # Crashed 等错误随后仍会触发 finished，交给 _on_proc_finished

    def _finalize(self, state: str, exit_code: Optional[int] = None):
        if self._finished_emitted:
            return
        self._finished_emitted = True

        self._poll_timer.stop()
        self._timeout_timer.stop()
        self._drain(self._out_path, "out", "INFO", final=True)
        self._drain(self._err_path, "err", "ERROR", final=True)

        proc = self._proc
        if exit_code is None:
            if proc is not None and proc.state() == QProcess.NotRunning:
                exit_code = proc.exitCode()
            else:
                exit_code = -1

        elapsed_ms = int((time.perf_counter() - self._started_at) * 1000)
        name = self._name
        self._running = False
        self.finished.emit(name, int(exit_code), elapsed_ms, state)

        if proc is not None:
            proc.deleteLater()
        self._proc = None

        tmpdir = self._tmpdir
        if tmpdir:
            QTimer.singleShot(800, lambda: shutil.rmtree(tmpdir, ignore_errors=True))

    def _reset_state(self):
        self._tool = None
        self._name = ""
        self._finished_emitted = False
        self._timed_out = False
        self._cancelled = False
        self._pos = {"out": 0, "err": 0}
        self._buffers = {"out": "", "err": ""}
        self._decoders = {
            "out": codecs.getincrementaldecoder("utf-8")("replace"),
            "err": codecs.getincrementaldecoder("utf-8")("replace"),
        }
        self._line_count = 0
        self._truncated = False
        self._tmpdir = ""
        self._out_path = ""
        self._err_path = ""
