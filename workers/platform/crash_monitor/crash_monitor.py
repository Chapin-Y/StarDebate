"""崩溃弹窗 — 独立进程监控 + stderr 重定向 + 诊断式崩溃弹窗

CrashMonitor 进程职责：
  - 接收主进程 PID、日志文件路径与轻量会话上下文
  - 每 1 秒检测主进程是否存活（连续 3 次失败判定崩溃）
  - 主进程异常退出时弹出 CrashPopup 弹窗
  - 主进程正常退出（通过 Event 通知）时静默退出

CrashPopup 自身运行在独立进程，不依赖主进程日志队列：
  - 从日志尾部的「崩溃自动分析」块读取退出时间/错误分布/建议
  - 分析块尚未写完时显示「诊断分析中…」旋转动画并轮询最多 20 秒
  - 主题色来自 theme.json，整体读取失败则回退 notion_light 硬编码色

StderrToLogRedirector：
  - 替换 sys.stderr，将 Python 错误输出同步写入日志文件
  - 直接写文件路径（无中间层），确保崩溃时数据可靠落盘
"""

import os
import re
import sys
import io
import time
import ctypes
import multiprocessing
from typing import Dict, Optional, Tuple

from PyQt5.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QFrame, QScrollArea, QWidget,
)
from PyQt5.QtCore import (
    Qt, QThread, QTimer, QPointF, QUrl, QPropertyAnimation, QEasingCurve,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QIcon, QPixmap, QPainter, QColor, QFont, QFontDatabase, QDesktopServices,
)
from PyQt5.QtSvg import QSvgRenderer

from workers.platform.github.constants import GITHUB_URL

from .crash_diagnostics import (
    build_diagnostics,
    load_theme_colors,
    render_qss,
)


# ════════════════════════════════════════════════════════════
#  stderr → 日志文件 重定向器（直接写文件，不依赖 LogManager）
# ════════════════════════════════════════════════════════════

class StderrToLogRedirector(io.TextIOBase):
    """将 sys.stderr 的输出直接写入日志文件。

    Python 异常 traceback 默认输出到 stderr。
    安装后所有错误信息会同时：
      1. 写入原始 stderr（终端可见）
      2. 直接追加写入日志文件路径（绕过中间层，崩溃时可靠）
    """

    def __init__(self, log_file_path: str):
        super().__init__()
        self._log_path = log_file_path
        self._original_stderr = sys.stderr
        self._buffer = ""

    def install(self):
        """安装重定向：替换 sys.stderr。"""
        sys.stderr = self

    def uninstall(self):
        """卸载重定向：恢复原始 stderr 并冲刷缓冲区。"""
        self.flush()
        sys.stderr = self._original_stderr

    def write(self, s: str) -> int:
        # 写入原始 stderr（终端保留输出）
        if self._original_stderr is not None:
            written = self._original_stderr.write(s)
            self._original_stderr.flush()
        else:
            written = len(s)

        # 累积行，每遇到完整行就写入日志文件
        self._buffer += s
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            line = line.rstrip("\r")
            if line.strip():  # 跳过纯空行
                self._write_to_log(line)

        return written

    def flush(self):
        if self._original_stderr is not None:
            self._original_stderr.flush()
        # 冲刷缓冲区中的残留内容
        if self._buffer.strip():
            self._write_to_log(self._buffer.rstrip("\r\n"))
            self._buffer = ""

    # 匹配已格式化的日志行：[HH:MM:SS.mmm] [LEVEL] ...
    _MONITOR_LINE_RE = re.compile(
        r'^\[\d{2}:\d{2}:\d{2}\.\d{3}\]\s'
        r'\[(INFO|WARN|ERROR|DEBUG|VAR|FUNC|API|AI|PLUGIN|MON|ATH|CFG|SYS|CRON)\b'
    )

    def _write_to_log(self, line: str):
        """直接写文件（open → write → close，确保即时落盘）。

        对已含时间戳+级别的格式化监视行，直接写入不再附加 [ERROR]。
        """
        if not self._log_path:
            return
        try:
            if self._MONITOR_LINE_RE.match(line):
                # 来自 _monitor() 的预格式化行，直接写入
                entry = f"{line}\n"
            else:
                now = time.strftime("%H:%M:%S")
                timestamp = f"{now}.{int(time.time() * 1000) % 1000:03d}"
                entry = f"[{timestamp}] [ERROR] {line}\n"
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(entry)
        except Exception:
            pass

    def fileno(self):
        if self._original_stderr is not None:
            return self._original_stderr.fileno()
        raise OSError("原始 stderr 不可用")

    def readable(self):
        return False

    def seekable(self):
        return False


# ════════════════════════════════════════════════════════════
#  监控进程入口
# ════════════════════════════════════════════════════════════

def _monitor_main(pid: int, log_path: str, project_root: str,
                  stop_event: multiprocessing.Event,
                  crash_context: Optional[dict] = None):
    """监控进程的主函数（在子进程中运行）。

    Args:
        pid: 主进程 PID
        log_path: 本次运行的日志文件完整路径
        project_root: 项目根目录
        stop_event: 正常退出的停止信号
        crash_context: 主进程传入的轻量会话信息（文件大小/启动时间）
    """
    try:
        # 等待主进程完全启动（避免启动期间误判）
        time.sleep(2)

        poll_interval = 1.0  # 每秒检查一次
        max_consecutive_misses = 3  # 连续3次检测不到才判定崩溃

        consecutive_miss = 0
        crashed = False

        while not stop_event.is_set():
            alive = _is_process_alive(pid)

            if not alive:
                consecutive_miss += 1
                if consecutive_miss >= max_consecutive_misses:
                    crashed = True
                    break
            else:
                consecutive_miss = 0

            # 带超时的 wait，避免永久阻塞
            stop_event.wait(timeout=poll_interval)

        # 如果崩溃且不是正常退出信号触发的
        if crashed and not stop_event.is_set():
            _show_crash_popup(log_path, project_root, crash_context)
    except Exception as e:
        # 子进程异常时写入 stderr 方便调试
        sys.stderr.write(f"[CrashMonitor] 监控进程异常: {e}\n")
        sys.stderr.flush()


def _is_process_alive(pid: int) -> bool:
    """检查指定 PID 的进程是否存活。

    Windows: 使用 kernel32 OpenProcess + GetExitCodeProcess
    Linux/macOS: os.kill(pid, 0)
    """
    if sys.platform != 'win32':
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


# ════════════════════════════════════════════════════════════
#  崩溃弹窗（独立进程中的 PyQt 窗口）
# ════════════════════════════════════════════════════════════

def _prepare_popup_environment():
    """创建 QApplication 前清除主进程继承来的 Qt 缩放环境变量。

    siui 包导入时会执行 `reload_scale_factor()`，把 Windows DPI 比例写入
    `QT_SCALE_FACTOR`（本机为 1.5）。崩溃监控进程由 multiprocessing spawn，
    会继承该环境变量，导致弹窗按 1.5 倍缩放——只有从主程序启动的弹窗会放大，
    独立测试工具不会有这个问题。必须在 QApplication 构造前清除。
    """
    os.environ.pop("QT_SCALE_FACTOR", None)


def _show_crash_popup(log_path: str, project_root: str,
                      crash_context: Optional[dict] = None):
    """在独立进程中显示崩溃弹窗。"""
    _prepare_popup_environment()

    # 仅设 OS 级 DPI 感知（不设 AA_EnableHighDpiScaling），按物理像素精确渲染
    if sys.platform == "win32":
        try:
            for _aware in (2, 1):
                try:
                    ctypes.windll.shcore.SetProcessDpiAwareness(_aware)
                    break
                except Exception:
                    continue
            else:
                ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("StarDebate Crash Monitor")

    font_path = os.path.join(
        project_root, "style", "font", "HarmonyOS_SansSC",
        "HarmonyOS_SansSC_Regular.ttf"
    )
    if os.path.isfile(font_path):
        fid = QFontDatabase.addApplicationFont(font_path)
        if fid >= 0:
            app.setFont(QFont("HarmonyOS Sans SC", 11))

    popup = CrashPopup(log_path, project_root, crash_context=crash_context)
    popup.show()
    popup.raise_()
    popup.activateWindow()

    sys.exit(app.exec_())


def show_startup_failure_dialog(log_path: str, project_root: str,
                                failures: list[tuple[str, str]],
                                crash_context: Optional[dict] = None):
    """在主进程中显示启动失败弹窗（不创建新进程）。"""
    popup = CrashPopup(
        log_path, project_root,
        startup_failures=failures,
        crash_context=crash_context,
    )
    popup.exec_()


def _load_crash_monitor_qss(project_root: str,
                            colors: Optional[Dict[str, str]] = None) -> str:
    """加载并渲染弹窗专用 QSS 模板（跟随当前主题）。"""
    if colors is None:
        colors, _ = load_theme_colors(project_root)
    template = os.path.join(
        project_root, "style", "qss_templates", "crash_monitor_popup.qss"
    )
    return render_qss(template, colors)


class _IntegrityOfflineWorker(QThread):
    """崩溃弹窗独立进程内的纯本地检查，不联网、不修复。"""

    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, root: str, parent=None):
        super().__init__(parent)
        self.root = root

    def run(self):
        try:
            from workers.platform.integrity.cache import export_report
            from workers.platform.integrity.scanner import load_local_manifest, scan_files
            manifest, source = load_local_manifest(self.root)
            if manifest is None:
                raise RuntimeError("没有本地校验清单，无法离线检查")
            result = scan_files(manifest, self.root)
            result["source"] = source
            result["report_path"] = export_report(result, self.root)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class CrashPopup(QDialog):
    """诊断式崩溃弹窗：日志卡片 + 崩溃概要 + 建议 + 三个操作入口。"""

    def __init__(self, log_path: str, project_root: str, parent=None,
                 startup_failures: list[tuple[str, str]] = None,
                 crash_context: Optional[dict] = None):
        super().__init__(parent)
        self._log_path = log_path or ""
        self._project_root = project_root or ""
        self._startup_failures = startup_failures or []
        self._crash_context = crash_context if isinstance(crash_context, dict) else {}
        self._integrity_worker = None
        self._poll_timer = None
        self._poll_count = 0
        self._spinner_timer = None
        self._spinner_angle = 0
        self._spinner_pixmap = QPixmap()
        self._diagnostics: Dict[str, object] = {}
        self._copy_state = "idle"
        self._github_state = "idle"
        self._github_feedback_anim = None
        self._github_feedback_target = 0
        self._github_feedback_animating = False

        self._colors, self._used_fallback = load_theme_colors(self._project_root)
        if not self._startup_failures:
            self._diagnostics = build_diagnostics(
                self._log_path, self._project_root, self._crash_context
            )

        is_startup_fail = bool(self._startup_failures)
        title = "StarDebate - 启动失败" if is_startup_fail else "StarDebate - 程序崩溃检测"
        self.setWindowTitle(title)
        self.setWindowFlags(
            Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Dialog
        )
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setObjectName("crashPopup")

        self.resize(640, 780)  # 临时值；_auto_resize() 按内容重新计算

        qss = _load_crash_monitor_qss(self._project_root, self._colors)
        if qss:
            self.setStyleSheet(qss)

        self._setup_ui(title)
        self._auto_resize(recenter=True)

        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._reset_copy_button)

        QTimer.singleShot(0, self._initial_auto_resize)
        if not is_startup_fail:
            self._start_diagnostics()

    # ── 工具方法 ──────────────────────────────────────────

    def _center_on_screen(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geometry = screen.geometry()
        self.move(
            (geometry.width() - self.width()) // 2,
            (geometry.height() - self.height()) // 2,
        )

    def _auto_resize(self, recenter: bool = False):
        """按内容 sizeHint 计算宽高，并钳制到屏幕可用区域。"""
        if not hasattr(self, "_content_widget"):
            return
        self.layout().activate()
        self._content_widget.layout().activate()

        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        hint = self._content_widget.sizeHint()

        # 宽度跟随内容（22px = 垂直滚动条预留），只受屏幕可用区域约束，不设固定上限。
        width = max(560, hint.width() + 22)
        if available:
            width = min(width, max(560, available.width() - 48))
        if self._github_feedback_animating:
            width = self.width()  # 反馈条过渡期间只动高度，避免横向抖动

        # 高度用 heightForWidth(width) 取「该宽度下真正需要的高度」，
        # 避免 sizeHint 在自动换行场景下虚高/虚低；超出屏幕时由滚动区接管。
        content_h = self._content_widget.heightForWidth(width)
        if content_h <= 0:
            content_h = hint.height()
        height = max(420, 42 + content_h)
        if available:
            height = min(height, max(420, available.height() - 48))

        if (self.width(), self.height()) != (width, height):
            self.setFixedSize(width, height)
        if recenter:
            self._center_on_screen()

    def _initial_auto_resize(self):
        """show() 后布局稳定再做一次计算，并应用 DWM 圆角。"""
        self._auto_resize(recenter=True)
        self._apply_window_rounded_corners()

    def _hook(self, func_name: str, result=""):
        """最小监视钩子：受 debug_monitor.json 开关控制，任何失败静默。"""
        try:
            from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
            manager = DebugMonitorManager.instance(self._project_root)
            manager.log_function_call("crash_popup", func_name, True, result=result)
        except Exception:
            pass

    def _load_svg_pixmap(self, svg_name: str, size: int = 24,
                         color: str = None) -> QPixmap:
        """加载 icon/common/ 下 SVG，渲染为指定大小并可选着色。"""
        svg_path = os.path.join(self._project_root, "icon", "common", svg_name)
        if not os.path.isfile(svg_path):
            return QPixmap()
        renderer = QSvgRenderer(svg_path)
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        if painter.isActive():
            renderer.render(painter)
            painter.end()

        if color:
            colored = QPixmap(size, size)
            colored.fill(Qt.transparent)
            painter = QPainter(colored)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.drawPixmap(0, 0, pix)
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(colored.rect(), QColor(color))
            painter.end()
            pix = colored
        return pix

    @staticmethod
    def _repolish(widget: QWidget):
        style = widget.style()
        if style:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()

    # ── UI 构建 ──────────────────────────────────────────

    def _setup_ui(self, title: str):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        title_bar = QFrame()
        title_bar.setObjectName("crashTitleBar")
        title_bar.setFixedHeight(42)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(16, 0, 12, 0)
        title_layout.setSpacing(10)

        title_icon = QLabel()
        # 保留 main.svg 原始蓝底白星，不做单色重着色
        title_pix = self._load_svg_pixmap("main.svg", 20)
        if not title_pix.isNull():
            title_icon.setPixmap(title_pix)
        title_icon.setFixedSize(24, 24)
        title_layout.addWidget(title_icon)

        title_label = QLabel(title)
        title_label.setObjectName("crashTitleLabel")
        title_layout.addWidget(title_label)
        title_layout.addStretch()

        close_btn = QPushButton("×")
        close_btn.setObjectName("crashCloseBtn")
        close_btn.setFixedSize(36, 28)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        title_layout.addWidget(close_btn)
        main_layout.addWidget(title_bar)

        scroll = QScrollArea()
        scroll.setObjectName("crashScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.viewport().setObjectName("crashViewport")
        self._scroll_area = scroll

        content = QWidget()
        content.setObjectName("crashContent")
        self._content_widget = content
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        scroll.setWidget(content)
        main_layout.addWidget(scroll, 1)

        self._build_warning(layout)
        self._build_log_card(layout)
        self._build_summary(layout)
        self._build_suggestions(layout)
        self._build_actions(layout)
        layout.addStretch()

    def _build_warning(self, layout: QVBoxLayout):
        warn_row = QHBoxLayout()
        warn_row.setSpacing(12)
        warn_icon = QLabel()
        warn_icon.setFixedSize(32, 32)
        warn_icon.setAlignment(Qt.AlignCenter)
        warn_pix = self._load_svg_pixmap(
            "warning.svg", 28, color=self._colors["accent_red"]
        )
        if not warn_pix.isNull():
            warn_icon.setPixmap(warn_pix)
        warn_row.addWidget(warn_icon)

        if self._startup_failures:
            warn_text = QLabel("核心功能初始化失败，无法继续运行")
        else:
            warn_text = QLabel("检测到主程序异常退出")
        warn_text.setObjectName("crashWarnText")
        warn_text.setWordWrap(True)
        warn_row.addWidget(warn_text, 1)
        layout.addLayout(warn_row)

        if self._startup_failures:
            fail_list = QFrame()
            fail_list.setObjectName("crashFailList")
            fail_layout = QVBoxLayout(fail_list)
            fail_layout.setContentsMargins(12, 10, 12, 10)
            fail_layout.setSpacing(4)
            for mod_name, err_desc in self._startup_failures:
                line = QLabel(f"• {mod_name}: {err_desc}")
                line.setObjectName("crashFailText")
                line.setWordWrap(True)
                fail_layout.addWidget(line)
            layout.addWidget(fail_list)
            desc_text = "以下是本次运行的日志文件，可帮助诊断问题："
        else:
            desc_text = (
                "程序似乎意外崩溃了。以下是本次运行的日志文件，"
                "可帮助诊断问题："
            )
        desc = QLabel(desc_text)
        desc.setObjectName("crashDesc")
        desc.setWordWrap(True)
        layout.addWidget(desc)

    def _build_log_card(self, layout: QVBoxLayout):
        info = self._diagnostics.get("log", {}) if self._diagnostics else {}
        if not info:
            from .crash_diagnostics import log_file_info
            info = log_file_info(self._log_path, self._crash_context)

        card = QFrame()
        card.setObjectName("crashLogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(6)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        icon = QLabel()
        icon.setFixedWidth(20)
        file_pix = self._load_svg_pixmap(
            "file.svg", 16, color=self._colors["text"]
        )
        if not file_pix.isNull():
            icon.setPixmap(file_pix)
        name_row.addWidget(icon)

        name = QLabel(info.get("name", "（无日志文件）"))
        name.setObjectName("crashLogName")
        name.setWordWrap(True)
        name_row.addWidget(name, 1)

        self._log_time_label = QLabel(info.get("created_time", ""))
        self._log_time_label.setObjectName("crashLogPath")
        self._log_time_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        name_row.addWidget(self._log_time_label)
        card_layout.addLayout(name_row)

        path_label = QLabel(info.get("path", "日志文件路径不可用"))
        path_label.setObjectName("crashLogPath")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card_layout.addWidget(path_label)

        size_label = QLabel(f"大小 {info.get('size', '—')}")
        size_label.setObjectName("crashLogPath")
        card_layout.addWidget(size_label)
        layout.addWidget(card)

    def _build_summary(self, layout: QVBoxLayout):
        layout.addWidget(self._section_title("崩溃概要"))
        card = QFrame()
        card.setObjectName("crashSummaryCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(7)

        self._value_labels = {}
        if self._startup_failures:
            rows = [
                ("exception", "异常类型", "启动失败"),
                ("exception_detail", "", f"失败 {len(self._startup_failures)} 个核心模块"),
                ("exit_time", "发生时间", ""),
                ("native", "底层事件", "启动失败，无崩溃事件"),
            ]
        else:
            data = self._diagnostics
            rows = [
                ("exception", "异常类型", str(data.get("exception_type", "—"))),
                ("exception_detail", "", str(data.get("exception_detail", ""))),
                ("exit_time", "发生时间", str(data.get("exit_time", "—"))),
                ("log_name", "日志文件", str(data.get("log", {}).get("name", "—"))),
                ("native", "底层事件", str(data.get("native_status", "—"))),
            ]

        for row, (key, label_text, value_text) in enumerate(rows):
            if label_text:
                key_label = QLabel(label_text)
                key_label.setObjectName("crashSummaryKey")
                grid.addWidget(key_label, row, 0)
            value = QLabel(value_text)
            value.setObjectName(
                "crashSummaryPending" if key == "exception_detail" else "crashSummaryValue"
            )
            value.setWordWrap(True)
            grid.addWidget(value, row, 1)
            self._value_labels[key] = value

        self._diagnosing_row = QWidget()
        diag_layout = QHBoxLayout(self._diagnosing_row)
        diag_layout.setContentsMargins(0, 0, 0, 0)
        diag_layout.setSpacing(8)
        self._spinner_label = QLabel()
        self._spinner_label.setFixedSize(18, 18)
        self._spinner_label.setAlignment(Qt.AlignCenter)
        self._spinner_pixmap = self._load_svg_pixmap(
            "spinner.svg", 16, color=self._colors["accent_blue"]
        )
        if not self._spinner_pixmap.isNull():
            self._render_spinner_frame()
        diag_layout.addWidget(self._spinner_label)
        pending_text = QLabel("诊断分析中…")
        pending_text.setObjectName("crashSummaryPending")
        diag_layout.addWidget(pending_text)
        diag_layout.addStretch()
        self._diagnosing_row.setVisible(bool(self._startup_failures) is False)
        grid.addWidget(self._diagnosing_row, len(rows), 0, 1, 2)

        if self._startup_failures:
            first_mod, first_err = self._startup_failures[0]
            self._value_labels["exception_detail"].setText(
                f"{first_mod}: {first_err}"[:120]
            )

        layout.addWidget(card)

    def _build_suggestions(self, layout: QVBoxLayout):
        """固定三步操作指引：崩溃后用户该做什么，而不是日志里的诊断建议。"""
        layout.addWidget(self._section_title("建议的下一步"))
        texts = [
            "复制日志内容，粘贴给开发者或提交到 Issue。",
            "如需自行排查，打开日志文件夹查看历史记录。",
            "怀疑文件损坏时，再运行离线完整性检查。",
        ]

        for index, text in enumerate(texts, start=1):
            row = QHBoxLayout()
            row.setSpacing(12)
            badge = QLabel(str(index))
            badge.setObjectName("crashSuggestionBadge")
            badge.setFixedSize(26, 26)
            badge.setAlignment(Qt.AlignCenter)
            row.addWidget(badge)

            label = QLabel(text)
            label.setObjectName("crashSuggestion")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            layout.addLayout(row)

    def _build_actions(self, layout: QVBoxLayout):
        guide = QLabel(
            "建议先复制日志，再将内容发送给开发者；打开日志文件夹可查看历史记录。"
        )
        guide.setObjectName("crashGuide")
        guide.setWordWrap(True)
        layout.addWidget(guide)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        self._copy_btn = QPushButton()
        self._copy_btn.setObjectName("crashCopyBtn")
        self._copy_btn.setCursor(Qt.PointingHandCursor)
        self._copy_btn.setMinimumHeight(36)
        self._reset_copy_button()
        self._copy_btn.clicked.connect(self._on_copy_log)
        btn_row.addWidget(self._copy_btn, 1)

        folder_btn = QPushButton("打开日志文件夹")
        folder_btn.setObjectName("crashOpenFolderBtn")
        folder_btn.setCursor(Qt.PointingHandCursor)
        folder_btn.setMinimumHeight(36)
        folder_pix = self._load_svg_pixmap(
            "folder.svg", 16, color=self._colors["text"]
        )
        if not folder_pix.isNull():
            folder_btn.setIcon(QIcon(folder_pix))
            folder_btn.setIconSize(folder_pix.size())
        folder_btn.clicked.connect(self._on_open_log_folder)
        btn_row.addWidget(folder_btn, 1)
        layout.addLayout(btn_row)

        divider = QFrame()
        divider.setObjectName("crashDivider")
        divider.setFrameShape(QFrame.HLine)
        layout.addWidget(divider)

        footer_row = QHBoxLayout()
        footer_row.setSpacing(12)
        integrity_btn = QPushButton("离线校验文件完整性")
        integrity_btn.setObjectName("crashIntegrityBtn")
        integrity_btn.setCursor(Qt.PointingHandCursor)
        integrity_btn.setMinimumHeight(36)
        integrity_pix = self._load_svg_pixmap(
            "integrity.svg", 16, color=self._colors["accent_green"]
        )
        if not integrity_pix.isNull():
            integrity_btn.setIcon(QIcon(integrity_pix))
            integrity_btn.setIconSize(integrity_pix.size())
        integrity_btn.clicked.connect(self._on_offline_integrity)
        footer_row.addWidget(integrity_btn, 1)

        self._github_btn = QPushButton("在 GitHub 反馈问题")
        self._github_btn.setObjectName("crashGithubBtn")
        self._github_btn.setCursor(Qt.PointingHandCursor)
        self._github_btn.setMinimumHeight(36)
        github_pix = self._load_svg_pixmap(
            "github.svg", 16, color=self._colors["text"]
        )
        if not github_pix.isNull():
            self._github_btn.setIcon(QIcon(github_pix))
            self._github_btn.setIconSize(github_pix.size())
        self._github_btn.clicked.connect(self._on_open_github)
        footer_row.addWidget(self._github_btn, 1)
        layout.addLayout(footer_row)

        note = QLabel(
            "本弹窗不支持云端校验完整性，如离线校验仍无法修复，建议重新下载安装包"
        )
        note.setObjectName("crashFooterNote")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._github_feedback = self._build_github_feedback()
        layout.addWidget(self._github_feedback)

    def _build_github_feedback(self) -> QFrame:
        """GitHub 三态反馈条：默认隐藏，出现时由高度动画撑开。"""
        frame = QFrame()
        frame.setObjectName("crashGithubInfo")
        frame.setAttribute(Qt.WA_StyledBackground, True)
        frame.setMaximumHeight(0)
        frame.setVisible(False)
        feedback_qss = os.path.join(
            self._project_root, "style", "qss_templates",
            "crash_github_feedback.qss",
        )
        self._github_feedback_qss = render_qss(feedback_qss, self._colors)
        frame.setStyleSheet(self._github_feedback_qss)
        box = QVBoxLayout(frame)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(7)

        self._github_title = QLabel()
        self._github_title.setObjectName("crashGithubTitle")
        self._github_title.setWordWrap(True)
        box.addWidget(self._github_title)

        self._github_body = QLabel()
        self._github_body.setObjectName("crashGithubBody")
        self._github_body.setWordWrap(True)
        box.addWidget(self._github_body)

        self._github_url = QLabel(GITHUB_URL)
        self._github_url.setObjectName("crashGithubUrl")
        self._github_url.setWordWrap(True)
        self._github_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._github_url.setVisible(False)
        box.addWidget(self._github_url)

        self._github_action_row = QWidget()
        action_layout = QHBoxLayout(self._github_action_row)
        action_layout.setContentsMargins(0, 2, 0, 0)
        action_layout.setSpacing(8)
        action_layout.addStretch()

        self._github_copy_before_btn = QPushButton("先复制日志")
        self._github_copy_before_btn.setObjectName("crashGithubPrimaryBtn")
        self._github_copy_before_btn.setCursor(Qt.PointingHandCursor)
        self._github_copy_before_btn.setMinimumHeight(30)
        self._github_copy_before_btn.clicked.connect(self._on_github_copy_then_open)
        action_layout.addWidget(self._github_copy_before_btn)

        self._github_open_anyway_btn = QPushButton("仍要打开")
        self._github_open_anyway_btn.setObjectName("crashGithubSecondaryBtn")
        self._github_open_anyway_btn.setCursor(Qt.PointingHandCursor)
        self._github_open_anyway_btn.setMinimumHeight(30)
        self._github_open_anyway_btn.clicked.connect(self._on_open_github_url)
        action_layout.addWidget(self._github_open_anyway_btn)

        self._github_copy_url_btn = QPushButton("复制")
        self._github_copy_url_btn.setObjectName("crashGithubCopyUrlBtn")
        self._github_copy_url_btn.setCursor(Qt.PointingHandCursor)
        self._github_copy_url_btn.setMinimumHeight(30)
        self._github_copy_url_btn.setFixedWidth(64)
        self._github_copy_url_btn.clicked.connect(self._on_copy_github_url)
        action_layout.addWidget(self._github_copy_url_btn)

        box.addWidget(self._github_action_row)
        return frame

    @staticmethod
    def _section_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("crashSectionTitle")
        return label

    # ── 诊断轮询 / 动画 ──────────────────────────────────

    def _start_diagnostics(self):
        self._render_diagnostics(self._diagnostics)
        if self._diagnostics.get("ready"):
            self._stop_diagnostics()
            return
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(80)
        self._spinner_timer.timeout.connect(self._rotate_spinner)
        self._spinner_timer.start()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self._poll_diagnostics)
        self._poll_timer.start()

    def _poll_diagnostics(self):
        self._poll_count += 1
        data = build_diagnostics(
            self._log_path, self._project_root, self._crash_context
        )
        self._hook("_poll_diagnostics", f"count={self._poll_count},ready={data.get('ready')}")
        timed_out = self._poll_count >= 20
        if data.get("ready") or timed_out:
            self._render_diagnostics(data, timed_out=timed_out and not data.get("ready"))
            self._stop_diagnostics()

    def _render_diagnostics(self, data: Dict[str, object], timed_out: bool = False):
        log_info = data.get("log", {})
        if isinstance(log_info, dict) and log_info:
            self._value_labels["log_name"].setText(str(log_info.get("name", "—")))
            self._log_time_label.setText(str(log_info.get("created_time", "")))

        if timed_out:
            self._value_labels["exception"].setText("日志未完成分析")
            self._value_labels["exception_detail"].setText("可稍后打开日志文件夹查看")
            self._value_labels["exit_time"].setText("—")
            self._value_labels["native"].setText("—")
        else:
            self._value_labels["exception"].setText(str(data.get("exception_type", "—")))
            self._value_labels["exception_detail"].setText(str(data.get("exception_detail", "")))
            self._value_labels["exit_time"].setText(str(data.get("exit_time", "—")))
            self._value_labels["native"].setText(str(data.get("native_status", "—")))

        if not data.get("ready") and not timed_out:
            self._diagnosing_row.setVisible(True)
        else:
            self._stop_diagnostics()

        self._auto_resize()

    def _render_spinner_frame(self):
        """在固定尺寸画布上绕中心绘制当前帧，避免 transformed() 改变画布导致抖动。"""
        frame = QPixmap(self._spinner_label.size())
        frame.fill(Qt.transparent)
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(frame.width() / 2, frame.height() / 2)
        painter.rotate(self._spinner_angle)
        painter.drawPixmap(
            QPointF(
                -self._spinner_pixmap.width() / 2,
                -self._spinner_pixmap.height() / 2,
            ),
            self._spinner_pixmap,
        )
        painter.end()
        self._spinner_label.setPixmap(frame)

    def _rotate_spinner(self):
        if self._spinner_pixmap.isNull():
            return
        self._spinner_angle = (self._spinner_angle + 30) % 360
        self._render_spinner_frame()

    def _stop_diagnostics(self):
        if self._poll_timer:
            self._poll_timer.stop()
            self._poll_timer = None
        if self._spinner_timer:
            self._spinner_timer.stop()
            self._spinner_timer = None
        if hasattr(self, "_diagnosing_row"):
            self._diagnosing_row.setVisible(False)

    # ── GitHub 入口 / 三态反馈 ───────────────────────────

    def _on_open_github(self):
        """每次点击都先提示复制日志，不做持久状态记忆。"""
        self._hook("_on_open_github")
        self._show_github_feedback("need_copy")

    def _apply_github_feedback_style(self):
        """显示后重新应用局部 QSS：隐藏状态下首次设置不会完成 polish。"""
        if not hasattr(self, "_github_feedback") or not self._github_feedback_qss:
            return
        # 先清空再设置：Qt 对相同样式串会跳过重新解析，objectName 切态后必须强制刷新
        self._github_feedback.setStyleSheet("")
        self._github_feedback.setStyleSheet(self._github_feedback_qss)
        self._repolish(self._github_feedback)
        for child in self._github_feedback.findChildren(QWidget):
            self._repolish(child)

    def _show_github_feedback(self, state: str):
        """切换反馈条状态，并用高度动画撑开/收缩。"""
        self._github_state = state
        if self._github_feedback_anim is not None:
            anim = self._github_feedback_anim
            self._github_feedback_anim = None
            anim.stop()

        if state == "idle":
            self._animate_github_feedback(0)
            return

        current = self._github_feedback.maximumHeight()
        if current <= 0 or current >= 16777215:
            current = self._github_feedback.height() if self._github_feedback.isVisible() else 0
        self._github_feedback.setVisible(True)
        self._github_feedback.setMaximumHeight(max(0, current))

        if state == "need_copy":
            self._github_feedback.setObjectName("crashGithubInfo")
            self._github_title.setText("建议先复制日志")
            self._github_body.setText(
                "未附带日志的 Issue 通常需要补充信息，复制后可直接粘贴。"
            )
            self._github_url.setVisible(False)
            self._github_action_row.setVisible(True)
            self._github_copy_before_btn.setVisible(True)
            self._github_open_anyway_btn.setVisible(True)
            self._github_copy_url_btn.setVisible(False)
        elif state == "success":
            self._github_feedback.setObjectName("crashGithubSuccess")
            self._github_title.setText("已在浏览器中打开 GitHub")
            self._github_body.setText(
                "贴出诊断日志前，记得先点击「复制日志到剪贴板」。"
            )
            self._github_url.setVisible(False)
            self._github_action_row.setVisible(False)
        elif state == "failure":
            self._github_feedback.setObjectName("crashGithubWarning")
            self._github_title.setText("浏览器未响应，自动打开失败")
            self._github_body.setText("请复制下面地址后在浏览器中打开：")
            self._github_url.setVisible(True)
            self._github_action_row.setVisible(True)
            self._github_copy_before_btn.setVisible(False)
            self._github_open_anyway_btn.setVisible(False)
            self._github_copy_url_btn.setVisible(True)
        else:  # copy_failed
            self._github_feedback.setObjectName("crashGithubWarning")
            self._github_title.setText("日志复制失败")
            self._github_body.setText(
                "未能读取日志文件；仍可打开 GitHub，或手动打开日志文件夹复制。"
            )
            self._github_url.setVisible(False)
            self._github_action_row.setVisible(True)
            self._github_copy_before_btn.setVisible(False)
            self._github_open_anyway_btn.setVisible(True)
            self._github_copy_url_btn.setVisible(False)

        self._apply_github_feedback_style()
        self._github_feedback.layout().activate()

        target = self._github_feedback.sizeHint().height() if state != "idle" else 0
        self._animate_github_feedback(target)

    def _animate_github_feedback(self, target: int):
        """180ms OutCubic 高度过渡；同步驱动弹窗自动尺寸。"""
        target = max(0, int(target))
        if not self.isVisible():
            self._github_feedback.setMaximumHeight(target)
            self._github_feedback.setVisible(target > 0)
            self._auto_resize()
            return

        current = self._github_feedback.maximumHeight()
        if current >= 16777215:
            current = self._github_feedback.height()
        if current == target:
            self._github_feedback.setMaximumHeight(target)
            self._auto_resize()
            return

        self._github_feedback_target = target
        self._github_feedback_animating = True
        anim = QPropertyAnimation(self._github_feedback, b"maximumHeight", self)
        anim.setDuration(180)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.valueChanged.connect(self._on_github_feedback_tick)
        anim.finished.connect(self._on_github_feedback_anim_finished)
        self._github_feedback_anim = anim
        anim.start()

    def _on_github_feedback_tick(self, _value):
        self._auto_resize()

    def _on_github_feedback_anim_finished(self):
        target = self._github_feedback_target
        self._github_feedback_anim = None
        self._github_feedback_animating = False
        if target <= 0:
            self._github_feedback.setVisible(False)
            self._github_feedback.setMaximumHeight(0)
        else:
            self._github_feedback.setMaximumHeight(16777215)
        self._auto_resize()

    def _collapse_github_feedback(self):
        """复制按钮被点击后收起反馈条（下一次 GitHub 点击重新出现）。"""
        if self._github_feedback.isVisible():
            self._show_github_feedback("idle")

    def _on_github_copy_then_open(self):
        self._hook("_on_github_copy_then_open")
        success = self._copy_log_to_clipboard()
        self._show_copy_feedback(success)
        if success:
            self._on_open_github_url()
        else:
            self._show_github_feedback("copy_failed")

    def _on_open_github_url(self):
        self._hook("_on_open_github_url")
        opened = False
        try:
            opened = bool(QDesktopServices.openUrl(QUrl(GITHUB_URL)))
        except Exception:
            opened = False
        self._show_github_feedback("success" if opened else "failure")

    def _on_copy_github_url(self):
        try:
            QApplication.clipboard().setText(GITHUB_URL)
            self._github_copy_url_btn.setText("已复制")
            QTimer.singleShot(1500, self._reset_github_url_button)
        except Exception:
            pass
        self._hook("_on_copy_github_url")

    def _reset_github_url_button(self):
        if hasattr(self, "_github_copy_url_btn"):
            self._github_copy_url_btn.setText("复制")

    # ── 操作回调 ──────────────────────────────────────────

    def _on_offline_integrity(self):
        """仅检查本地清单覆盖的应用文件，结果写入日志目录。"""
        self._hook("_on_offline_integrity")
        if self._integrity_worker is not None:
            return
        self._integrity_worker = _IntegrityOfflineWorker(self._project_root, self)
        self._integrity_worker.finished.connect(self._on_integrity_result)
        self._integrity_worker.failed.connect(self._on_integrity_failed)
        self._integrity_worker.start()

    def _on_integrity_result(self, result):
        self._hook("_on_integrity_result", f"checked={result.get('checked', 0)}")
        self._integrity_worker = None
        issues = result.get("issues", [])
        missing_runtime = [item for item in result.get("runtime", []) if not item.get("exists")]
        lines = [
            f"检查 {result.get('checked', 0)} 个应用文件，发现 {len(issues)} 个异常。",
            "此检查仅使用本地清单，未联网、未修复任何文件。",
            "",
        ]
        lines.extend(item.get("path", "") for item in issues[:30])
        if len(issues) > 30:
            lines.append(f"另有 {len(issues) - 30} 个异常，详见报告。")
        lines.extend(f"运行库缺失：{item['path']}" for item in missing_runtime)
        if not issues and not missing_runtime:
            lines.append("所有受支持的应用文件均与本地清单一致。")
        lines.extend([
            "",
            f"报告：{result.get('report_path', '')}",
            "可重新打开程序后在 设置→关于→文件完整性 中修复。",
        ])
        self._show_integrity_dialog("\n".join(lines))

    def _on_integrity_failed(self, message):
        self._hook("_on_integrity_failed", message)
        self._integrity_worker = None
        self._show_integrity_dialog(f"检查失败：{message}")

    def _show_integrity_dialog(self, text: str):
        dialog = QDialog(self)
        dialog.setObjectName("crashIntegrityResult")
        dialog.setWindowTitle("文件完整性离线校验")
        dialog.setStyleSheet(self.styleSheet())
        dialog.resize(580, 380)
        layout = QVBoxLayout(dialog)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(label)
        close = QPushButton("关闭")
        close.setObjectName("crashIntegrityBtn")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec_()

    def _on_open_log_folder(self):
        """打开日志文件夹。"""
        self._hook("_on_open_log_folder")
        log_dir = os.path.dirname(self._log_path) if self._log_path else ""
        if log_dir and os.path.isdir(log_dir):
            try:
                os.startfile(log_dir)
            except Exception:
                pass
        elif self._project_root:
            fallback = os.path.join(self._project_root, "docs", "log")
            if os.path.isdir(fallback):
                try:
                    os.startfile(fallback)
                except Exception:
                    pass

    def _copy_log_to_clipboard(self) -> bool:
        """复制日志全文；返回是否成功。"""
        if self._log_path and os.path.isfile(self._log_path):
            try:
                with open(self._log_path, "r", encoding="utf-8", errors="replace") as f:
                    QApplication.clipboard().setText(f.read())
                return True
            except Exception:
                pass
        try:
            QApplication.clipboard().setText("日志文件不可用/读取失败")
        except Exception:
            pass
        return False

    def _show_copy_feedback(self, success: bool):
        """更新复制按钮的可见反馈。"""
        self._copy_state = "success" if success else "failed"
        self._copy_btn.setText(
            "成功复制到剪贴板" if success else "复制失败，请手动选择路径"
        )
        icon_name = "check_mark.svg" if success else "warning.svg"
        feedback_pix = self._load_svg_pixmap(
            icon_name, 16, color=self._colors["white"]
        )
        if not feedback_pix.isNull():
            self._copy_btn.setIcon(QIcon(feedback_pix))
            self._copy_btn.setIconSize(feedback_pix.size())
        self._copy_btn.setObjectName(
            "crashCopyBtnSuccess" if success else "crashCopyBtnFailed"
        )
        self._repolish(self._copy_btn)
        self._copy_reset_timer.start(1500 if success else 2500)

    def _on_copy_log(self):
        """复制日志内容到剪贴板，并收起 GitHub 反馈条。"""
        success = self._copy_log_to_clipboard()
        self._show_copy_feedback(success)
        self._collapse_github_feedback()
        self._hook("_on_copy_log", f"success={success}")

    def _reset_copy_button(self):
        """恢复复制按钮默认文案/图标（构造器与定时器共用）。"""
        self._copy_state = "idle"
        if not hasattr(self, "_copy_btn"):
            return
        self._copy_btn.setText("复制日志到剪贴板")
        copy_pix = self._load_svg_pixmap(
            "copy.svg", 16, color=self._colors["white"]
        )
        if not copy_pix.isNull():
            self._copy_btn.setIcon(QIcon(copy_pix))
            self._copy_btn.setIconSize(copy_pix.size())
        self._copy_btn.setObjectName("crashCopyBtn")
        self._repolish(self._copy_btn)

    # ── 窗口圆角 / 拖拽 ──────────────────────────────────

    def _apply_window_rounded_corners(self):
        """使用 Windows 11 DWM 原生圆角（不依赖 setMask）。"""
        if sys.platform != "win32":
            return
        try:
            DWMWA_WINDOW_CORNER_PREFERENCE = 33
            DWMWCP_ROUND = 2
            hwnd = int(self.winId())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(ctypes.c_int(DWMWCP_ROUND)),
                ctypes.sizeof(ctypes.c_int),
            )
        except Exception:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_github_feedback_style()

    def mousePressEvent(self, event):
        if event.y() < 42 and event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if hasattr(self, '_drag_pos') and event.buttons() == Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if hasattr(self, '_drag_pos'):
            del self._drag_pos
        super().mouseReleaseEvent(event)


# ════════════════════════════════════════════════════════════
#  公共 API
# ════════════════════════════════════════════════════════════

def start_crash_monitor(pid: int, log_path: str, project_root: str,
                        crash_context: Optional[dict] = None) -> Tuple[multiprocessing.Event, multiprocessing.Process]:
    """启动崩溃监控进程。

    Args:
        pid: 主进程 PID
        log_path: 本次运行的日志文件完整路径
        project_root: 项目根目录
        crash_context: 可选轻量会话信息，建议含 log_size_bytes / log_created_at

    Returns:
        (stop_event, monitor_process)
    """
    if not log_path:
        log_path = ""

    stop_event = multiprocessing.Event()

    process = multiprocessing.Process(
        target=_monitor_main,
        args=(pid, log_path, project_root, stop_event, crash_context),
        name="StarDebate-CrashMonitor",
        daemon=False,  # 非守护进程：主进程崩溃时仍存活，才能弹出崩溃窗口
    )

    process.start()

    return stop_event, process
