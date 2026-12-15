"""调试台主窗口 — DebugConsoleWindow（V2 全局三栏组装器）

参考设计稿结构：
    标题栏（图标 + 调试 ▼ | CONSOLE | 窗口按钮）
    胶囊标签栏（调试 / 日志 / 监视 / 命令参考 + 右侧 Ctrl+1/2/3/4）
    工具栏（清空 | 暂停 | 自动滚动 toggle | 级别 | 搜索框 | 导出 | 配置）
    ┌──────────────────────────────────────────────┐
    │ 监视目标树 │ 中栏内容(QStackedWidget) │ 日志详情 │   ← 全局恒定
    └──────────────────────────────────────────────┘
    命令栏（>_ | 历史 | 输入框 | ▶ 执行）
    状态栏（● 调试运行中 | 共 N 条 | 监视 N 项 | 会话已保存 | 日志路径）

中栏随标签切换：日志列表 / 监视视图 / 命令参考。
所有面板为锚定在触发按钮下方的下拉浮层。
"""

import sys
import os
import json
import ctypes
from typing import Optional
from datetime import datetime

from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QLabel,
    QLineEdit, QComboBox, QFrame, QSplitter, QSizePolicy,
    QMenu, QAction, QApplication, QPushButton, QStackedWidget,
    QScrollArea,
)
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QEvent
from PyQt5.QtGui import QFont, QKeyEvent, QIcon

from qfluentwidgets import InfoBar, InfoBarPosition, SwitchButton

from components.theme.theme_colors import tc, refresh
from components.widgets.title_bar import TitleBar
from components.resources.res_path import get_resource_root
from components.dialogs.popup_dialog import CustomDialog

from . import ui_metrics as M
from .log_manager import LogManager
from .log_entry import LogEntry
from .command_handler import CommandHandler
from .tool_registry import ToolRegistry
from .tool_runner import ToolRunner
from .suggest_popup import SuggestPopup
from .debug_monitor_manager import DebugMonitorManager, MONITOR_TYPES, MONITOR_LABELS
from .debug_mode_dialog import DebugModeDialog
from .watch_rule_registry import WatchRuleRegistry
from .watch_event_bus import WatchEventBus
from .ai_stats_collector import AIStatsCollector
from .session_manager import SessionManager

from .widgets import (
    MonitorTreeWidget, LogOutputWidget, LogStreamWidget, LogDetailWidget,
    MonitoringView, AIDashboardWidget, CommandReferenceWidget,
)
from .widgets.debug_ui_kit import (
    icon, StatusDot, LEVEL_COLOR_KEY, sync_window_corners,
)
from .widgets.panels import (
    ExportPanel, SessionPanel, ThemePanel, CommandHistoryPanel,
    LevelFilterPanel, SearchPanel, WatchManagePanel,
)

_QSS_TEMPLATES = (
    "debug_console.qss",
    "debug_console_layout.qss",
    "debug_console_toolbar.qss",
    "debug_console_panels.qss",
    "title_bar.qss",
)

_TAB_NAMES = ["调试", "日志", "监视", "命令参考"]


def render_debug_console_qss(root: str, theme_dir: str) -> str:
    """渲染调试台 QSS：多份模板 + 当前主题 theme.json 上色。"""
    colors = {}
    try:
        with open(os.path.join(theme_dir, "theme.json"), "r", encoding="utf-8") as f:
            colors = json.load(f).get("colors", {})
    except Exception:
        pass
    # QSS 里的图片资源（如复选框对勾）需要绝对路径，打包后 CWD 不可靠，
    # 因此把 icon/common 目录注入为 @icon_dir@ 占位符。
    icon_dir = os.path.join(root, "icon", "common").replace("\\", "/")
    chunks = []
    for name in _QSS_TEMPLATES:
        path = os.path.join(root, "style", "qss_templates", name)
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception:
            continue
        for key, val in colors.items():
            text = text.replace(f"@{key}@", val)
        text = text.replace("@icon_dir@", icon_dir)
        chunks.append(text)
    return "\n".join(chunks)


class _TabButton(QPushButton):
    """胶囊标签按钮（选中态蓝底/蓝框）。"""

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("debugTabBtn")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(M.TAB_BTN_H)


class DebugConsoleWindow(QDialog):
    """调试台独立窗口（V2）。"""

    closed = pyqtSignal()

    def __init__(self, parent=None):
        # 不把主窗口设为 Qt parent：Windows 的 owned window 会永远浮在
        # 属主窗口之上。主窗口仅作为数据引用保留（self._main_window）。
        super().__init__(None)
        self._main_window = parent
        self.setWindowTitle("调试台 - StarDebate")
        self.resize(M.WINDOW_W, M.WINDOW_H)
        self.setMinimumSize(M.WINDOW_MIN_W, M.WINDOW_MIN_H)
        # 独立顶层窗口：进任务栏 + Alt+Tab + 正常 z-order；最小化/最大化提示
        # 位确保无边框窗口仍能正常最小化到任务栏（不缩成标题栏小矩形）。
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint
            | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint
        )
        # 透明背景：否则无边框窗口的四角会被窗口底色填成直角，
        # QSS 的 #debugConsolePanel { border-radius } 形同虚设。
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        # 关闭后销毁，下次从菜单打开即重建全新调试台
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        if parent:
            pg = parent.geometry()
            self.move(pg.x() + (pg.width() - self.width()) // 2,
                      pg.y() + (pg.height() - self.height()) // 2)

        # ── 数据层 ──
        project_root = get_resource_root()
        self._reused_logger = False
        if parent and hasattr(parent, "_bg_log_mgr") and parent._bg_log_mgr is not None:
            self._log_mgr = parent._bg_log_mgr
            self._reused_logger = True
        else:
            self._log_mgr = LogManager(project_root)
        self._log_mgr.set_log_callback(self._on_log_entry)
        if parent:
            parent._debug_log_mgr = self._log_mgr

        self._monitor_mgr = DebugMonitorManager.instance(project_root)
        self._monitor_mgr.set_log_manager(self._log_mgr)
        self._monitor_mgr.config_changed.connect(self._on_monitor_config_changed)

        self._watch_registry = WatchRuleRegistry.instance()
        # ★ 监视事件总线：主进程结构化镜像 + SQLite 跨会话历史
        #   监视目标树的真实数据源（不再读没有写入方的 LogManager）
        self._watch_bus = WatchEventBus.instance(project_root)
        self._rule_hl_cache = None
        self._ai_collector = AIStatsCollector.instance()
        self._session_mgr = SessionManager.instance()

        self._cmd_handler = CommandHandler()
        self._tool_registry = ToolRegistry.instance()
        self._tool_registry.reset()  # 每次打开调试台都需重新 @scan
        self._tool_runner = ToolRunner(self)
        self._cmd_handler.bind_tools(
            self._tool_registry, self._tool_runner, self._confirm_tool_execution)
        self._tool_runner.started.connect(self._on_tool_started)
        self._tool_runner.output.connect(self._on_tool_output)
        self._tool_runner.finished.connect(self._on_tool_finished)
        self._tool_runner.failed.connect(self._on_tool_failed)
        self._refresh_plugin_commands()

        # ── 状态 ──
        self._paused = False
        self._log_level_index = 0
        self._pending: list[LogEntry] = []
        self._timer_seconds = 0
        self._timer: Optional[QTimer] = None
        self._panels: dict[str, QWidget] = {}
        self._current_tab = 0

        self._setup_ui()
        self._load_style()

        self._log_mgr.info("═══ StarDebate 调试台界面已打开 ═══")
        if not self._reused_logger:
            if parent and hasattr(parent, "_app_cfg"):
                try:
                    self._log_mgr.info(f"StarDebate 版本: {parent._app_cfg.get_app_version()}")
                except Exception:
                    pass
                try:
                    self._log_mgr.info(f"当前主题: {parent._app_cfg.get_theme_name()}")
                except Exception:
                    pass
            self._log_mgr.info(f"日志文件: {self._log_mgr.log_path}")
            self._log_mgr.auto_clean()

        # 首屏载入已有日志
        self._log_output.reload_all()

        QTimer.singleShot(100, lambda: self._cmd_input.setFocus())

    # ═══════════════════════════════════════════════════
    #  UI 构建
    # ═══════════════════════════════════════════════════

    def _setup_ui(self):
        # 顶层窗口在 WA_TranslucentBackground 下不会绘制 QSS 背景，
        # 必须由内部容器承载 #debugConsolePanel 的底色与圆角。
        self._panel = QWidget()
        self._panel.setObjectName("debugConsolePanel")
        self._panel.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._panel)

        root = QVBoxLayout(self._panel)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_titlebar())
        root.addWidget(self._build_tabbar())
        root.addWidget(self._build_toolbar())

        # 三栏
        self._splitter = QSplitter(Qt.Horizontal)
        self._splitter.setObjectName("debugMainSplitter")
        self._splitter.setChildrenCollapsible(False)

        self._monitor_tree = MonitorTreeWidget(self._watch_registry)
        self._monitor_tree.category_selected.connect(self._on_category_selected)
        self._monitor_tree.target_selected.connect(self._on_target_selected)
        self._monitor_tree.manage_requested.connect(self._on_open_watch_manage)
        self._splitter.addWidget(self._monitor_tree)

        self._stack = QStackedWidget()
        self._stack.setObjectName("debugCenterStack")
        self._log_output = LogOutputWidget(self._log_mgr)
        self._log_output.entry_selected.connect(self._on_log_selected)
        self._log_output.count_changed.connect(lambda _: self._update_statusbar())
        self._stack.addWidget(self._log_output)  # page 0 调试

        self._log_stream = LogStreamWidget()
        self._log_stream.count_changed.connect(lambda _: self._update_statusbar())
        self._stack.addWidget(self._log_stream)  # page 1 日志

        self._monitor_view = MonitoringView(self._watch_registry, self._log_mgr)
        # Top 5 点击 / 首次自动选中：只更新右栏详情，中栏留在总览
        self._monitor_view.target_activated.connect(self._on_top5_target_activated)
        self._monitor_view.auto_target_selected.connect(self._on_top5_target_activated)
        self._stack.addWidget(self._monitor_view)

        self._cmd_ref = CommandReferenceWidget()
        self._cmd_ref.command_selected.connect(self._on_command_ref_selected)
        self._stack.addWidget(self._cmd_ref)
        self._splitter.addWidget(self._stack)

        self._log_detail = LogDetailWidget()
        self._log_detail.collapsed.connect(self._on_detail_collapsed)
        self._splitter.addWidget(self._log_detail)

        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setStretchFactor(2, 0)
        self._splitter.setSizes([M.LEFT_W, M.WINDOW_W - M.LEFT_W - M.RIGHT_W, M.RIGHT_W])
        root.addWidget(self._splitter, 1)

        # InfoBar 覆盖层：独立于 splitter 的普通 QWidget，避免被当成第 4 个窗格
        self._toast_host = QWidget(self)
        self._toast_host.setObjectName("debugToastHost")
        self._toast_host.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._toast_host.raise_()
        self._toast_host.hide()

        root.addWidget(self._build_command_bar())
        # 状态栏贴窗口底边，需保留引用以便最大化时取消其底部圆角
        self._status_bar = self._build_statusbar()
        root.addWidget(self._status_bar)

        # 监视数据刷新防抖：日志涌入时只在静默后聚合一次
        self._monitor_debounce = QTimer(self)
        self._monitor_debounce.setSingleShot(True)
        self._monitor_debounce.setInterval(600)
        self._monitor_debounce.timeout.connect(self._refresh_monitor_data)

    def _build_titlebar(self) -> QWidget:
        try:
            from components.resources.icon_loader import common_icon_path
            dbg_icon_path = common_icon_path("wrench.svg")
        except Exception:
            dbg_icon_path = ""
        self._title_bar = TitleBar(self, "调试台", "", icon_path=dbg_icon_path)
        self._btn_debug_menu = QPushButton("调试  ▾")
        self._btn_debug_menu.setObjectName("debugTitleMenuBtn")
        self._btn_debug_menu.setCursor(Qt.PointingHandCursor)
        self._btn_debug_menu.setFixedHeight(24)
        self._debug_menu = QMenu(self)
        self._debug_menu.setObjectName("debugMonitorMenu")
        self._setup_debug_menu()
        self._btn_debug_menu.clicked.connect(self._on_show_debug_menu)
        self._title_bar.get_menu_section().addWidget(self._btn_debug_menu)

        # CONSOLE 小标
        console_lbl = QLabel("CONSOLE")
        console_lbl.setObjectName("debugConsoleTag")
        console_lbl.setFont(QFont("Consolas", 8, QFont.Bold))
        self._title_bar.get_menu_section().addWidget(console_lbl)
        return self._title_bar

    def _build_tabbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("debugTabBar")
        bar.setFixedHeight(M.TAB_H)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 5, 12, 5)
        lay.setSpacing(6)

        self._tab_buttons: list[_TabButton] = []
        prefixes = ["▤", "≡", "+", ">"]
        for i, name in enumerate(_TAB_NAMES):
            btn = _TabButton(f"{prefixes[i]}  {name}")
            btn.clicked.connect(lambda _=False, idx=i: self._switch_tab(idx))
            lay.addWidget(btn)
            self._tab_buttons.append(btn)
        self._tab_buttons[0].setChecked(True)

        lay.addStretch()
        hint = QLabel("Ctrl+1 / 2 / 3 / 4  切换")
        hint.setObjectName("debugMutedHint")
        hint.setFont(QFont("Consolas", 8))
        lay.addWidget(hint)
        return bar

    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("debugToolbar")
        bar.setFixedHeight(M.TOOLBAR_H)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        # 清空
        self._btn_clear = QPushButton("清空")
        self._btn_clear.setObjectName("debugToolIconBtn")
        self._btn_clear.setCursor(Qt.PointingHandCursor)
        self._btn_clear.setIcon(icon("debug_clear.svg", 14))
        self._btn_clear.setFixedHeight(M.TOOL_BTN_H)
        self._btn_clear.clicked.connect(self._on_clear)
        lay.addWidget(self._btn_clear)

        # 暂停（可切换）
        self._btn_pause = QPushButton("暂停")
        self._btn_pause.setObjectName("debugToolIconBtn")
        self._btn_pause.setCheckable(True)
        self._btn_pause.setCursor(Qt.PointingHandCursor)
        self._btn_pause.setIcon(icon("debug_pause.svg", 14))
        self._btn_pause.setFixedHeight(M.TOOL_BTN_H)
        self._btn_pause.toggled.connect(self._on_toggle_pause)
        lay.addWidget(self._btn_pause)

        lay.addSpacing(4)
        # 自动滚动开关（Fluent SwitchButton，文字由控件自带）
        self._toggle_auto = SwitchButton()
        self._toggle_auto.setOnText("自动滚动")
        self._toggle_auto.setOffText("自动滚动")
        self._toggle_auto.setChecked(True)
        self._toggle_auto.checkedChanged.connect(self._on_auto_scroll)
        lay.addWidget(self._toggle_auto)

        lay.addSpacing(8)
        # 级别下拉（胶囊）
        self._btn_level = QPushButton("全部级别  ▾")
        self._btn_level.setObjectName("debugLevelPill")
        self._btn_level.setCursor(Qt.PointingHandCursor)
        self._btn_level.setFixedHeight(M.LEVEL_SELECT_H)
        self._btn_level.clicked.connect(
            lambda: self._show_panel("level", self._btn_level))
        lay.addWidget(self._btn_level)

        # 搜索框（占剩余）
        self._search = QLineEdit()
        self._search.setObjectName("debugToolbarSearch")
        self._search.setPlaceholderText("搜索日志 / 目标 / 调用...")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(M.SEARCH_H)
        self._search.textChanged.connect(self._on_search_text)
        self._search.installEventFilter(self)
        lay.addWidget(self._search, 1)

        # 导出
        self._btn_export = QPushButton("导出")
        self._btn_export.setObjectName("debugToolIconBtn")
        self._btn_export.setCursor(Qt.PointingHandCursor)
        self._btn_export.setIcon(icon("export.svg", 14))
        self._btn_export.setFixedHeight(M.TOOL_BTN_H)
        self._btn_export.clicked.connect(self._on_open_export)
        lay.addWidget(self._btn_export)

        # 配置
        self._btn_config = QPushButton("配置")
        self._btn_config.setObjectName("debugToolIconBtn")
        self._btn_config.setCursor(Qt.PointingHandCursor)
        self._btn_config.setIcon(icon("debug_config.svg", 14))
        self._btn_config.setFixedHeight(M.TOOL_BTN_H)
        self._btn_config.clicked.connect(self._on_open_config)
        lay.addWidget(self._btn_config)

        return bar

    def _build_command_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("debugCmdBar")
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ★ 执行中进度条（STATE 20）：浮在命令栏上沿的细条
        from PyQt5.QtWidgets import QProgressBar
        self._cmd_progress = QProgressBar(bar)
        self._cmd_progress.setObjectName("debugCmdProgress")
        self._cmd_progress.setFixedHeight(3)
        self._cmd_progress.setTextVisible(False)
        self._cmd_progress.setRange(0, 0)  # 不确定进度
        self._cmd_progress.setVisible(False)
        lay.addWidget(self._cmd_progress)

        inner = QWidget()
        inner.setObjectName("debugCmdBarInner")
        lay.addWidget(inner)
        bar.setFixedHeight(M.COMMAND_H)
        lay2 = QHBoxLayout(inner)
        lay2.setContentsMargins(12, 14, 12, 14)
        lay2.setSpacing(8)

        prompt = QLabel(">_")
        prompt.setObjectName("debugPrompt")
        prompt.setFont(QFont("Consolas", 12, QFont.Bold))
        lay2.addWidget(prompt)

        self._btn_history = QPushButton("历史")
        self._btn_history.setObjectName("debugGhostBtn")
        self._btn_history.setCursor(Qt.PointingHandCursor)
        self._btn_history.setIcon(icon("debug_history.svg", 13))
        self._btn_history.setFixedHeight(M.CMD_BTN_H)
        self._btn_history.clicked.connect(self._on_open_history)
        lay2.addWidget(self._btn_history)

        self._cmd_input = QLineEdit()
        self._cmd_input.setObjectName("debugConsoleInput")
        self._cmd_input.setPlaceholderText("输入命令，Tab 补全 · @ 工具 · ↑↓ 历史")
        self._cmd_input.setFont(QFont("Consolas", 10))
        self._cmd_input.setFixedHeight(M.CMD_INPUT_H)
        self._cmd_input.returnPressed.connect(self._on_execute_command)
        self._cmd_input.textChanged.connect(self._on_input_text_changed)
        self._cmd_input.installEventFilter(self)
        lay2.addWidget(self._cmd_input, 1)

        self._suggest_popup = SuggestPopup(self, self._cmd_input)
        self._suggest_popup._main_window = self._main_window

        self._btn_execute = QPushButton("执行")
        self._btn_execute.setObjectName("debugExecuteBtn")
        self._btn_execute.setCursor(Qt.PointingHandCursor)
        self._btn_execute.setIcon(icon("debug_play.svg", 12))
        self._btn_execute.setFixedHeight(M.CMD_BTN_H)
        self._btn_execute.setMinimumWidth(84)
        self._btn_execute.clicked.connect(self._on_execute_clicked)
        lay2.addWidget(self._btn_execute)

        return bar

    def _build_statusbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("debugStatusBar")
        bar.setFixedHeight(M.STATUS_H)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(14)

        self._status_dot = StatusDot("accent_green", 6)
        lay.addWidget(self._status_dot)
        self._status_run = QLabel("调试运行中")
        self._status_run.setObjectName("debugStatusLbl")
        self._status_run.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(self._status_run)

        self._status_count = QLabel("共 0 条日志")
        self._status_count.setObjectName("debugStatusLbl")
        self._status_count.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(self._status_count)

        self._status_monitor = QLabel("监视 0 项")
        self._status_monitor.setObjectName("debugStatusLbl")
        self._status_monitor.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(self._status_monitor)

        lay.addStretch()

        self._status_saved = QLabel("")
        self._status_saved.setObjectName("debugStatusAccent")
        self._status_saved.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(self._status_saved)

        self._status_path = QLabel("")
        self._status_path.setObjectName("debugStatusPath")
        self._status_path.setFont(QFont("Consolas", 8))
        lay.addWidget(self._status_path)

        return bar

    def _setup_debug_menu(self):
        self._debug_menu.clear()
        self._debug_menu.setFont(QFont("Microsoft YaHei", 10))
        act = QAction("调试模式设置...", self._debug_menu)
        act.triggered.connect(self._on_open_debug_mode_dialog)
        self._debug_menu.addAction(act)
        self._debug_menu.addSeparator()
        a1 = QAction("全部启用", self._debug_menu)
        a1.triggered.connect(self._on_enable_all)
        self._debug_menu.addAction(a1)
        a2 = QAction("全部禁用", self._debug_menu)
        a2.triggered.connect(self._on_disable_all)
        self._debug_menu.addAction(a2)
        self._debug_menu.addSeparator()
        self._monitor_actions: dict[str, QAction] = {}
        for mtype in MONITOR_TYPES:
            label = MONITOR_LABELS.get(mtype, mtype)
            action = QAction(f"监视{label}", self._debug_menu)
            action.setCheckable(True)
            action.toggled.connect(
                lambda checked, mt=mtype: self._toggle_monitor(mt, checked))
            self._debug_menu.addAction(action)
            self._monitor_actions[mtype] = action

    # ═══════════════════════════════════════════════════
    #  样式
    # ═══════════════════════════════════════════════════

    def _get_theme_dir(self) -> str:
        root = get_resource_root()
        name = self._get_theme_name()
        return os.path.join(root, "style", "themes", name)

    def _get_theme_name(self) -> str:
        try:
            if self._main_window and hasattr(self._main_window, "_app_cfg"):
                return self._main_window._app_cfg.get_theme_name()
        except Exception:
            pass
        try:
            cfg = os.path.join(get_resource_root(), "config", "config.json")
            with open(cfg, "r", encoding="utf-8") as f:
                return json.load(f).get("theme", "notion_dark")
        except Exception:
            return "notion_dark"

    def _load_style(self):
        refresh()
        # 同步 Fluent 主题，使 InfoBar 跟随项目明暗模式与强调色
        try:
            from workers.shell.settings.fluent.theme_bridge import apply_theme
            apply_theme()
        except Exception:
            pass
        qss = render_debug_console_qss(get_resource_root(), self._get_theme_dir())
        if qss:
            self.setStyleSheet(qss)
            self._sync_corners()
        # 图标在主题切换后需重取
        self._btn_clear.setIcon(icon("debug_clear.svg", 14))
        self._btn_pause.setIcon(icon("debug_pause.svg", 14))
        self._btn_export.setIcon(icon("export.svg", 14))
        self._btn_config.setIcon(icon("debug_config.svg", 14))
        self._btn_history.setIcon(icon("debug_history.svg", 13))
        self._btn_execute.setIcon(icon(
            "cross.svg" if self._tool_runner.is_running() else "debug_play.svg", 12))
        # 补全浮层是独立顶层窗口，不会继承主窗口 QSS，需单独重渲染
        if hasattr(self, "_suggest_popup"):
            self._suggest_popup.refresh_theme()

    def _sync_corners(self):
        """按最大化状态切换圆角：最大化时归零，避免四角漏出桌面。"""
        panel = getattr(self, "_panel", None)
        if panel is None:
            return
        sync_window_corners(
            panel, self.isMaximized(),
            (getattr(self, "_title_bar", None), getattr(self, "_status_bar", None)),
        )

    # ═══════════════════════════════════════════════════
    #  标签 / 栏切换
    # ═══════════════════════════════════════════════════

    def _switch_tab(self, idx: int):
        self._current_tab = idx
        self._stack.setCurrentIndex(idx)
        for i, b in enumerate(self._tab_buttons):
            b.setChecked(i == idx)
        if idx == 0:
            # 右栏回到日志详情
            cur = self._log_output._list.currentItem()
            if cur is not None:
                self._on_log_selected(cur.data(Qt.UserRole))
            else:
                self._log_detail.show_plain("日志详情", "选中一条日志查看详情")
        elif idx == 1:
            # 日志页：右栏显示文件信息，不占据调试页的日志详情
            self._log_detail.show_plain(
                "日志详情", "日志页实时尾随 .log 文件；点击「切换文件」选择其他日志")
        elif idx == 2:
            self._monitor_view.show_overview()
            self._refresh_monitor_data()
            self._sync_monitor_detail()
        elif idx == 3:
            self._cmd_ref.refresh()
            self._log_detail.show_plain("命令参考", "点击任意命令查看说明与用法")
        # 调试页专属按钮：日志页（文件视图）下置灰
        debug_only = idx != 1
        self._btn_clear.setEnabled(debug_only)
        self._btn_level.setEnabled(debug_only)
        self._btn_export.setEnabled(debug_only)
        self._update_statusbar()

    def _on_category_selected(self, cat: str):
        # 点击分类 → 切到「监视」标签并显示该类视图
        if self._current_tab != 2:
            self._switch_tab(2)
        self._refresh_monitor_data()
        self._monitor_view.show_category(cat)
        label = MONITOR_LABELS.get(cat + "_watch", cat)
        if cat == "ai":
            snap = self._ai_collector.snapshot()
            self._log_detail.show_plain(
                "AI 调用详情",
                f"调用 {snap['calls']} 次\n"
                f"Token {snap['total_tokens']}（输入 {snap['prompt_tokens']} / 输出 {snap['completion_tokens']}）\n"
                f"平均延迟 {snap['avg_duration_ms']:.0f}ms · 错误率 {snap['error_rate']}%\n"
                f"按模型: {', '.join(snap['by_model'].keys()) or '暂无'}")
        else:
            agg = self._monitor_view.aggregate()
            data = agg.get("categories", {}).get(cat, {})
            n = len(data.get("targets", {}))
            self._log_detail.show_plain(
                f"{label}详情",
                f"当前查看「{label}」类别，共 {n} 个目标，命中 {data.get('count', 0)} 次。\n"
                f"点击左侧具体目标可查看最新值与耗时。")

    def _on_target_selected(self, cat: str, name: str):
        """左侧树点击目标：切到监视页 → 回到监视总览 → 展示详情。

        先点分类再点子节点时，原本会停留在该分类专属页；这里显式切回
        总览，让 Top 5 高亮与右侧详情同时可见。
        """
        # 先设选中，避免 show_overview() 里的首次逻辑自动选中 Top 1
        self._monitor_view.select_target(cat, name)
        if self._current_tab != 2:
            self._switch_tab(2)
        else:
            self._monitor_view.show_overview()
        self._refresh_monitor_data()
        self._show_target_detail(cat, name)

    def _on_top5_target_activated(self, cat: str, name: str):
        """总览页 Top 5 点击 / 首次自动选中：只更新右栏，不切页。"""
        self._show_target_detail(cat, name)

    def _sync_monitor_detail(self):
        """按 Top 5 当前选中恢复右栏；无选中时显示引导提示。"""
        sel = self._monitor_view.selected_target()
        if sel:
            self._show_target_detail(*sel)
        else:
            self._log_detail.show_plain(
                "监视详情",
                "点击左侧分类或目标查看该类别的最新值、命中次数与耗时")

    def _show_target_detail(self, cat: str, name: str):
        """把目标统计（当前会话）+ 跨会话历史填入右栏详情。"""
        agg = self._monitor_view.aggregate()
        data = agg.get("categories", {}).get(cat, {}).get("targets", {}).get(name, {})
        history = self._watch_bus.history(cat, name, limit=8)
        summary = self._watch_bus.summary(cat, name)
        self._log_detail.show_monitor(
            cat, name, data, history=history, summary=summary)

    def _on_command_ref_selected(self, cmd: str, desc: str):
        self._log_detail.show_plain(
            "命令详情", f"命令: {cmd}\n\n{desc or '无描述'}", [cmd])

    def _on_log_selected(self, entry):
        self._log_detail.set_entry(entry)

    def _on_detail_collapsed(self, collapsed: bool):
        sizes = self._splitter.sizes()
        if collapsed:
            self._splitter.setSizes([sizes[0], sizes[1] + sizes[2] - M.DETAIL_COLLAPSED_W,
                                     M.DETAIL_COLLAPSED_W])
        else:
            self._splitter.setSizes([sizes[0], max(sizes[1] - M.RIGHT_W, 240), M.RIGHT_W])

    # ═══════════════════════════════════════════════════
    #  日志回调
    # ═══════════════════════════════════════════════════

    def _on_log_entry(self, entry: str):
        se = self._log_mgr.structured_entries
        structured = se[-1] if se else None
        if self._paused:
            self._pending.append(structured or LogEntry.from_raw(entry))
            return
        self._log_output.append_entry(entry, structured)
        self._update_statusbar()
        # 防抖刷新监视树/视图（避免每条日志都做全量聚合）
        if hasattr(self, "_monitor_debounce"):
            self._monitor_debounce.start()

    def _flush_pending(self):
        pend = self._pending
        self._pending = []
        for e in pend:
            self._log_output.append_entry(e, e)
        self._update_statusbar()

    # ═══════════════════════════════════════════════════
    #  工具栏动作
    # ═══════════════════════════════════════════════════

    def _on_clear(self):
        if self._current_tab == 1:
            return  # 日志页是文件视图，不可清空
        self._log_output.clear()
        self._log_mgr.info("日志显示区已清空")

    def _on_toggle_pause(self, checked: bool):
        self._paused = checked
        self._btn_pause.setText("继续" if checked else "暂停")
        self._btn_pause.setIcon(
            icon("debug_play.svg" if checked else "debug_pause.svg", 14))
        if self._current_tab == 1:
            self._log_stream.set_paused(checked)
        else:
            self._log_output.set_paused(checked)
        if checked:
            self._log_mgr.info("日志刷新已暂停")
            self._status_run.setText("已暂停")
            self._status_dot.set_color("accent_yellow")
        else:
            self._log_mgr.info("日志刷新已恢复")
            self._flush_pending()
            self._status_run.setText("调试运行中")
            self._status_dot.set_color("accent_green")

    def _on_auto_scroll(self, on: bool):
        if self._current_tab == 1:
            self._log_stream.set_auto_scroll(on)
        else:
            self._log_output.set_auto_scroll(on)
        # ★ 自动滚动 toast（STATE 15）：复用顶部 toast
        self._show_toast(
            f"自动滚动已{'开启' if on else '关闭'}",
            "新日志将自动滚动到底部" if on else "新日志不再自动滚动",
            ok=on)

    def _on_search_text(self, text: str):
        kw = text.strip()
        if self._current_tab == 1:
            self._log_stream.set_search(kw)
            self._status_saved.setText(f"日志流搜索 {kw}" if kw else "")
        elif self._current_tab == 0:
            n = self._log_output.set_search(kw)
            if kw:
                self._status_saved.setText(f"搜索 {kw} · {n} 处")
            else:
                self._status_saved.setText("")

    def _on_open_export(self):
        self._ensure_panels()
        self._panels["export"].update_range(self._log_output.total_count())
        self._show_panel("export", self._btn_export)

    def _on_open_config(self):
        self._ensure_panels()
        self._panels["session"].set_theme_name(self._get_theme_name())
        self._panels["session"].refresh()
        self._show_panel("session", self._btn_config)

    def _on_open_history(self):
        self._ensure_panels()
        self._panels["history"].set_history(self._cmd_handler._history)
        self._show_panel("history", self._btn_history)

    def _on_open_watch_manage(self):
        self._ensure_panels()
        self._panels["watch"].refresh()
        self._show_panel("watch", self._monitor_tree.add_button())

    # ═══════════════════════════════════════════════════
    #  面板
    # ═══════════════════════════════════════════════════

    def _ensure_panels(self):
        if self._panels:
            return
        self._panels["export"] = ExportPanel(self._log_mgr, self)
        self._panels["export"].exported.connect(self._on_export_done)
        self._panels["session"] = SessionPanel(self._session_mgr, self)
        self._panels["session"].session_saved.connect(self._on_session_saved)
        self._panels["session"].session_restored.connect(self._on_session_restored)
        self._panels["session"].session_deleted.connect(self._on_session_deleted)
        self._panels["theme"] = ThemePanel(self)
        self._panels["theme"].theme_selected.connect(self._on_theme_selected)
        self._panels["history"] = CommandHistoryPanel(self)
        self._panels["history"].command_selected.connect(self._cmd_input.setText)
        self._panels["level"] = LevelFilterPanel(self)
        self._panels["level"].level_selected.connect(self._on_level_filter)
        self._panels["search"] = SearchPanel(self)
        self._panels["search"].search_changed.connect(self._on_search_panel)
        self._panels["search"].next_clicked.connect(self._log_output.next_match)
        self._panels["search"].prev_clicked.connect(self._log_output.prev_match)
        self._panels["watch"] = WatchManagePanel(self._watch_registry, self)
        self._panels["watch"].rules_changed.connect(self._refresh_monitor_data)

    def _show_panel(self, name: str, anchor: QWidget):
        self._ensure_panels()
        for n, p in self._panels.items():
            if n != name:
                p.hide()
        panel = self._panels.get(name)
        if panel is None:
            return
        if panel.isVisible():
            panel.hide()
            return
        panel.adjustSize()
        # 命令栏按钮（历史/搜索）向上弹出，其余向下
        above = name in ("history",)
        panel.show_at(anchor, above=above)
        if name == "level":
            counts = {0: self._log_output.total_count()}
            for i, lvl in enumerate(["DEBUG", "INFO", "WARN", "ERROR"], 1):
                counts[i] = len([e for e in self._log_output._all_entries
                                 if e.level == lvl])
            panel.set_counts(counts, self._log_level_index)
        elif name == "theme":
            panel.set_current(self._get_theme_name())

    def _on_level_filter(self, idx: int):
        self._log_level_index = idx
        self._btn_level.setText(
            ["全部级别", "DEBUG", "INFO", "WARN", "ERROR"][idx] + "  ▾")
        self._log_output.set_level_filter(idx)
        if idx == 0:
            self._status_saved.setText("")
        else:
            self._status_saved.setText(
                f"已筛选 {['', 'DEBUG', 'INFO', 'WARN', 'ERROR'][idx]}")

    def _on_search_panel(self, kw: str, case: bool):
        self._search.setText(kw)
        n = self._log_output.set_search(kw)
        rows = [e.raw for e in self._log_output._all_entries if kw and kw in e.raw]
        self._panels["search"].set_results(n, rows)

    def _on_export_done(self, path: str):
        self._log_mgr.info(f"结构化导出成功: {path}")
        self._show_toast("导出成功", os.path.basename(path))

    def _on_session_saved(self, name: str):
        self._session_mgr.save(name, self._collect_ui_state())
        self._panels["session"].refresh()
        self._log_mgr.info(f"会话已保存: {name}")
        self._status_saved.setText("会话配置已保存")

    def _on_session_restored(self, name: str):
        state = self._session_mgr.load(name)
        if state:
            self._apply_ui_state(state)
            self._log_mgr.info(f"会话已恢复: {name}")
            self._status_saved.setText(f"已恢复 {name}")
        else:
            self._log_mgr.warn(f"会话不存在: {name}")

    def _on_session_deleted(self, name: str):
        self._session_mgr.delete(name)
        self._panels["session"].refresh()
        self._log_mgr.info(f"会话已删除: {name}")

    def _on_theme_selected(self, name: str):
        try:
            if self._main_window and hasattr(self._main_window, "_app_cfg"):
                self._main_window._app_cfg.switch_theme(name)
            self._load_style()
            self._panels["theme"].set_current(name)
            self._log_mgr.info(f"主题已切换: {name}")
        except Exception as e:
            self._log_mgr.error(f"切换主题失败: {e}")

    def _collect_ui_state(self) -> dict:
        return {
            "watch_rules": self._watch_registry.rules,
            "level_index": self._log_level_index,
            "auto_scroll": self._toggle_auto.isChecked(),
            "splitter_sizes": list(self._splitter.sizes()),
            "theme": self._get_theme_name(),
        }

    def _apply_ui_state(self, state: dict):
        for r in list(self._watch_registry.rules):
            self._watch_registry.remove_rule(r["id"])
        for r in state.get("watch_rules", []):
            self._watch_registry.add_rule(r.get("category", "variable"), r.get("name", ""))
        if state.get("splitter_sizes"):
            self._splitter.setSizes(state["splitter_sizes"])
        if "auto_scroll" in state:
            self._toggle_auto.setChecked(state["auto_scroll"])
        if "level_index" in state:
            self._on_level_filter(state["level_index"])
        self._refresh_monitor_data()

    # ═══════════════════════════════════════════════════
    #  命令执行
    # ═══════════════════════════════════════════════════

    def _on_execute_clicked(self):
        """执行按钮：运行中变为取消。"""
        if self._tool_runner.is_running():
            name = self._tool_runner.current_name
            self._tool_runner.cancel()
            self._show_toast(f"正在取消 @{name}", "", ok=False)
            return
        self._on_execute_command()

    def _on_execute_command(self):
        self._suggest_popup.hide()
        cmd_line = self._cmd_input.text().strip()
        if not cmd_line:
            return
        is_tool_cmd = cmd_line.startswith("@")
        if is_tool_cmd and self._tool_runner.is_running():
            self._log_mgr.warn(
                f"工具 @{self._tool_runner.current_name} 正在运行，先取消或等待完成")
            return
        self._cmd_input.clear()
        self._cmd_handler.add_history(cmd_line)
        self._log_mgr.info(f"> {cmd_line}")
        # ★ 执行中进度（STATE 20）：先显示再同步执行，保证至少可见 300ms
        self._cmd_progress.setVisible(True)
        self._cmd_progress.setRange(0, 0)
        QApplication.processEvents()
        import time
        t0 = time.perf_counter()
        success = self._cmd_handler.execute(
            cmd_line, log_fn=self._cmd_log_fn, mw=self._main_window)
        elapsed = (time.perf_counter() - t0) * 1000
        # 异步工具已接管进度条 / 按钮状态，由 finished 信号恢复
        if self._tool_runner.is_running():
            return
        QTimer.singleShot(max(300 - int(elapsed), 0),
                          lambda: self._cmd_progress.setVisible(False))
        # @ 指令的结果由 handler / runner 自己写入日志，不再重复 toast
        if is_tool_cmd:
            return
        if success:
            self._show_toast(f"{cmd_line} 执行完成", f"耗时 {elapsed:.0f}ms", ok=True)
        else:
            self._show_toast(f"{cmd_line} 执行失败", f"耗时 {elapsed:.0f}ms", ok=False)

    def _cmd_log_fn(self, level: str, message: str):
        if message.startswith("[TOOL"):
            lvl = level.upper()
            target = ""
            if message.startswith("[TOOL @"):
                target = message[len("[TOOL "):].split("]", 1)[0]
            if lvl == "ERROR":
                self._log_mgr.error(message, source="TOOL", target=target)
            elif lvl == "WARN":
                self._log_mgr.warn(message, source="TOOL", target=target)
            elif lvl == "DEBUG":
                self._log_mgr.debug(message, source="TOOL", target=target)
            else:
                self._log_mgr.info(message, source="TOOL", target=target)
            return

        if level == "__CLEAR__":
            self._log_output.clear()
        elif level == "__LEVEL__":
            lvl_map = {"DEBUG": 1, "INFO": 2, "WARN": 3, "ERROR": 4}
            self._on_level_filter(lvl_map.get(message.upper(), 0))
        elif level == "__DIALOG_INFO__":
            CustomDialog.information(self, "提示", message)
        elif level == "__TIMER_START__":
            self._start_timer(int(message))
        elif level == "__TIMER_STOP__":
            self._stop_timer()
        else:
            lvl = level.upper()
            if lvl in LEVEL_COLOR_KEY:
                getattr(self._log_mgr, lvl.lower(), self._log_mgr.info)(message)
            else:
                self._log_mgr.info(message)

    # ── tools 执行回调 ────────────────────────────────────────

    def _confirm_tool_execution(self, tool, args: str) -> bool:
        """危险脚本二次确认。"""
        message = (
            f"脚本: {tool.path}\n"
            f"参数: {args or '（无）'}\n\n"
            f"{tool.desc}\n\n"
            "该脚本可能改写工程文件或执行不可逆操作，确认执行？"
        )
        return CustomDialog.confirm(
            self, "执行危险工具", message,
            ok_text="确认执行", cancel_text="取消",
        )

    def _on_tool_started(self, name: str, cmdline: str):
        self._set_tool_busy(True)
        self._show_toast(f"已启动 @{name}", "输出将实时写入日志")

    def _on_tool_output(self, level: str, text: str, name: str):
        target = f"@{name}"
        message = f"[TOOL {target}] {text}"
        if level == "ERROR":
            self._log_mgr.error(message, source="TOOL", target=target)
        elif level == "WARN":
            self._log_mgr.warn(message, source="TOOL", target=target)
        else:
            self._log_mgr.info(message, source="TOOL", target=target)

    def _on_tool_finished(self, name: str, code: int, elapsed_ms: int,
                          state: str):
        self._set_tool_busy(False)
        target = f"@{name}"
        if state == "ok":
            self._log_mgr.info(
                f"[TOOL {target}] 执行完成 · 退出码 {code} · {elapsed_ms}ms",
                source="TOOL", target=target)
            self._show_toast(f"@{name} 执行完成", f"耗时 {elapsed_ms}ms", ok=True)
        elif state == "timeout":
            self._log_mgr.error(
                f"[TOOL {target}] 执行超时，已自动终止 · {elapsed_ms}ms",
                source="TOOL", target=target)
            self._show_toast(f"@{name} 执行超时", "已自动终止", ok=False)
        elif state == "cancelled":
            self._log_mgr.warn(
                f"[TOOL {target}] 已取消 · {elapsed_ms}ms",
                source="TOOL", target=target)
            self._show_toast(f"@{name} 已取消", "", ok=False)
        else:
            self._log_mgr.error(
                f"[TOOL {target}] 执行失败 · 退出码 {code} · {elapsed_ms}ms",
                source="TOOL", target=target)
            self._show_toast(f"@{name} 执行失败", f"退出码 {code}", ok=False)

    def _on_tool_failed(self, message: str):
        # finished 信号随后会恢复按钮状态，这里只记录原因
        self._log_mgr.error(f"[TOOL] {message}", source="TOOL")

    def _set_tool_busy(self, busy: bool):
        """切换命令栏的执行 / 取消态。"""
        self._cmd_progress.setVisible(busy)
        if busy:
            self._cmd_progress.setRange(0, 0)
        self._btn_execute.setText("取消" if busy else "执行")
        self._btn_execute.setIcon(
            icon("cross.svg" if busy else "debug_play.svg", 12))
        if busy:
            self._status_run.setText("工具运行中")
            self._status_dot.set_color("accent_yellow")
        else:
            self._status_run.setText("已暂停" if self._paused else "调试运行中")
            self._status_dot.set_color(
                "accent_yellow" if self._paused else "accent_green")

    def _refresh_plugin_commands(self):
        try:
            mw = self._main_window
            if mw and hasattr(mw, "_plugin_manager"):
                cmds = mw._plugin_manager.get_enabled_console_commands()
                self._cmd_handler.set_plugin_commands(cmds)
        except Exception:
            pass

    def _on_input_text_changed(self, text: str):
        if text.strip():
            self._suggest_popup.show_suggestions(text)
        else:
            self._suggest_popup.hide()

    # ═══════════════════════════════════════════════════
    #  计时器
    # ═══════════════════════════════════════════════════

    def _start_timer(self, seconds: int):
        self._stop_timer()
        self._timer_seconds = seconds
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._timer_tick)
        self._timer.start(1000)
        mins, secs = divmod(seconds, 60)
        self._log_mgr.info(f"倒计时开始: {mins:02d}:{secs:02d}")

    def _stop_timer(self):
        if self._timer:
            self._timer.stop()
            self._timer = None
        self._timer_seconds = 0

    def _timer_tick(self):
        self._timer_seconds -= 1
        if self._timer_seconds <= 0:
            self._log_mgr.info("时间到！")
            self._show_toast("倒计时结束", "", ok=True)
            self._stop_timer()
            return
        if self._timer_seconds % 10 == 0 or self._timer_seconds <= 5:
            mins, secs = divmod(self._timer_seconds, 60)
            self._log_mgr.info(f"剩余: {mins:02d}:{secs:02d}")

    # ═══════════════════════════════════════════════════
    #  消息提示（InfoBar：内置滑入 + 淡出动画）
    # ═══════════════════════════════════════════════════

    def _show_toast(self, title: str, sub: str = "", ok: bool = True):
        """在日志区右上角显示 InfoBar，接口与旧 toast 保持一致。"""
        content = sub or ""
        try:
            self._toast_host.setGeometry(self._splitter.geometry())
            factory = InfoBar.success if ok else InfoBar.error
            factory(
                title, content,
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT, duration=3200,
                parent=self._toast_host,
            )
            self._toast_host.show()
            self._toast_host.raise_()
        except Exception:
            # 提示失败不影响主流程，退回状态栏文本
            self._status_saved.setText(f"{title} {content}".strip())

    def _hide_toast(self):
        """关闭当前所有 InfoBar（截图工具清理状态用）。"""
        try:
            from qfluentwidgets import InfoBar as _InfoBar
            for bar in self._toast_host.findChildren(_InfoBar):
                bar.close()
            self._toast_host.hide()
        except Exception:
            pass

    # ═══════════════════════════════════════════════════
    #  监视数据
    # ═══════════════════════════════════════════════════

    def _refresh_monitor_data(self) -> dict:
        """刷新监视目标树 / 监视页 / 规则高亮。

        数据源是主进程结构化事件镜像（DebugMonitorManager 投递队列时同步写入），
        不再读没有写入方的 LogManager —— 这是面板长期为 0 的直接原因。
        """
        events = self._watch_bus.events()
        agg = self._watch_registry.aggregate(events=events)
        self._monitor_tree.set_aggregate(agg)
        self._monitor_view.refresh(events=events)
        self._sync_rule_highlights()
        self._update_statusbar()
        return agg

    def _sync_rule_highlights(self):
        """把启用中的监视规则名同步给日志列表做行内高亮（仅在变化时更新）。"""
        try:
            names = self._watch_registry.active_names()
            if names == self._rule_hl_cache:
                return
            self._rule_hl_cache = names
            self._log_output.set_rule_highlights(sorted(names))
        except Exception:
            pass

    def _on_monitor_config_changed(self, config: dict):
        self._refresh_monitor_data()

    def _update_statusbar(self):
        if getattr(self, "_current_tab", 0) == 1:
            n = self._log_stream._list.count()
            self._status_count.setText(f"日志流 {n} 行")
        else:
            n = self._log_output.total_count()
            self._status_count.setText(f"共 {n} 条日志")
        # 用监视页缓存的总数，避免每条日志都做全量聚合（性能）
        agg = self._monitor_view.aggregate() if hasattr(self, "_monitor_view") else {}
        total_targets = agg.get("totals", {}).get("targets", 0)
        self._status_monitor.setText(f"监视 {total_targets} 项")
        if getattr(self, "_current_tab", 0) == 1:
            log_path = self._log_stream._path
        else:
            log_path = self._log_mgr.log_path
        root = get_resource_root()
        rel = os.path.relpath(log_path, root) if log_path else ""
        self._status_path.setText(rel)

    # ═══════════════════════════════════════════════════
    #  调试菜单
    # ═══════════════════════════════════════════════════

    def _on_show_debug_menu(self):
        self._setup_debug_menu()
        for mtype, action in self._monitor_actions.items():
            action.blockSignals(True)
            action.setChecked(self._monitor_mgr.is_monitor_enabled(mtype))
            action.blockSignals(False)
        pos = self._btn_debug_menu.mapToGlobal(self._btn_debug_menu.rect().bottomLeft())
        self._debug_menu.exec_(pos)

    def _on_open_debug_mode_dialog(self):
        dlg = DebugModeDialog(self, self._monitor_mgr)
        dlg.exec_()

    def _on_enable_all(self):
        self._monitor_mgr.enable_all()
        self._log_mgr.info("调试模式: 已启用全部监视")
        self._refresh_monitor_data()

    def _on_disable_all(self):
        self._monitor_mgr.disable_all()
        self._log_mgr.info("调试模式: 已禁用全部监视")
        self._refresh_monitor_data()

    def _toggle_monitor(self, mtype: str, checked: bool):
        self._monitor_mgr.set_monitor(mtype, checked)
        label = MONITOR_LABELS.get(mtype, mtype)
        self._log_mgr.info(f"监视{label}: {'已开启' if checked else '已关闭'}")
        self._refresh_monitor_data()

    # ═══════════════════════════════════════════════════
    #  事件
    # ═══════════════════════════════════════════════════

    def keyPressEvent(self, event: QKeyEvent):
        mods = event.modifiers()
        if mods == Qt.ControlModifier:
            if event.key() == Qt.Key_1:
                self._switch_tab(0)
                return
            if event.key() == Qt.Key_2:
                self._switch_tab(1)
                return
            if event.key() == Qt.Key_3:
                self._switch_tab(2)
                return
            if event.key() == Qt.Key_4:
                self._switch_tab(3)
                return
            if event.key() == Qt.Key_F:
                self._ensure_panels()
                self._show_panel("search", self._search)
                return
            if event.key() == Qt.Key_L:
                self._on_clear()
                return
        if event.key() == Qt.Key_Escape:
            for p in self._panels.values():
                p.hide()
            # 补全浮层可见时，Esc 先关浮层；否则取消运行中的工具
            if (not self._suggest_popup.isVisible()
                    and self._tool_runner.is_running()):
                self._tool_runner.cancel()
                return
        if self._suggest_popup.isVisible():
            if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Tab,
                               Qt.Key_Enter, Qt.Key_Return, Qt.Key_Escape):
                self._suggest_popup.eventFilter(self._suggest_popup._list, event)
                return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.focusWidget() is self._cmd_input:
                if self._suggest_popup.isVisible():
                    self._suggest_popup.apply_to_input(execute=True)
                else:
                    self._on_execute_command()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        # 注意：工具栏搜索框在命令栏之前构造，early event 时 _cmd_input 尚未存在
        cmd_input = getattr(self, "_cmd_input", None)
        if cmd_input is not None and obj is cmd_input and event.type() == event.KeyPress:
            key = event.key()
            if self._suggest_popup.isVisible():
                if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Tab,
                           Qt.Key_Escape, Qt.Key_Right):
                    self._suggest_popup.eventFilter(self._suggest_popup._list, event)
                    return True
                if key in (Qt.Key_Return, Qt.Key_Enter):
                    return False
            else:
                if key == Qt.Key_Up:
                    cmd = self._cmd_handler.history_up()
                    if cmd is not None:
                        self._cmd_input.setText(cmd)
                    return True
                if key == Qt.Key_Down:
                    cmd = self._cmd_handler.history_down()
                    if cmd is not None:
                        self._cmd_input.setText(cmd)
                    return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        # 点击空白处关闭下拉面板
        for p in getattr(self, "_panels", {}).values():
            if p.isVisible() and not p.geometry().contains(event.pos()):
                p.hide()
        super().mousePressEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self._title_bar.update_max_btn()
            self._sync_corners()
        super().changeEvent(event)

    def nativeEvent(self, event_type, message):
        if sys.platform != 'win32':
            return False, 0
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0084:
                x = msg.lParam & 0xFFFF
                y = (msg.lParam >> 16) & 0xFFFF
                g = self.geometry()
                b = 6
                left, right = x < g.left() + b, x > g.right() - b
                top, bottom = y < g.top() + b, y > g.bottom() - b
                if top and left:
                    return True, 13
                if top and right:
                    return True, 14
                if bottom and left:
                    return True, 16
                if bottom and right:
                    return True, 17
                if left:
                    return True, 10
                if right:
                    return True, 11
                if top:
                    return True, 12
                if bottom:
                    return True, 15
            return False, 0
        except Exception:
            return False, 0

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 面板跟随主窗口保持在可视区
        for p in getattr(self, "_panels", {}).values():
            if p.isVisible():
                p.hide()
        # InfoBar 覆盖层跟随 splitter 几何
        if hasattr(self, "_toast_host"):
            self._toast_host.setGeometry(self._splitter.geometry())
            self._toast_host.raise_()

    def closeEvent(self, event):
        try:
            if self._tool_runner.is_running():
                self._tool_runner.cancel()
            self._suggest_popup.hide()
        except Exception:
            pass
        try:
            self._stop_timer()
        except Exception:
            pass
        try:
            self._ai_collector.flush()
        except Exception:
            pass
        try:
            self._watch_bus.flush()  # 落盘未提交的监视事件
        except Exception:
            pass
        try:
            self._log_mgr.info("═══ 调试台界面已关闭（后台日志继续运行）═══")
        except Exception:
            pass
        self.closed.emit()
        super().closeEvent(event)
