"""调试模式设置弹窗 — DebugModeDialog

独立弹出窗口，用于配置 5 项监视开关。
包含自定义 TitleBar、总开关、5 项监视复选框、恢复默认/保存按钮。
"""

import sys
import ctypes
import os
import json
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QLabel,
    QCheckBox, QFrame, QSizePolicy, QScrollArea,
)
from PyQt5.QtCore import Qt, QEvent
from PyQt5.QtGui import QFont

from components.widgets.title_bar import TitleBar
from components.widgets.star_button import StarButton
from .debug_monitor_manager import (
    DebugMonitorManager, MONITOR_TYPES, MONITOR_LABELS,
)
from .widgets.debug_ui_kit import sync_window_corners

# ── 监视项描述 ──────────────────────────────────────

MONITOR_DESCRIPTIONS = {
    "variable_watch": "记录所有变量赋值操作，捕获变量名和新值。\n输出格式: [VAR] 文件:行号 → name = value",
    "function_watch": "记录所有def函数的调用、返回值和异常信息。\n输出格式: [FUNC] 模块:函数名 → 结果/异常",
    "plugin_watch": "记录插件和功能模块的加载成功/失败状态。\n输出格式: [PLUGIN] 成功/失败 插件名 → 状态",
    "api_watch": "记录所有HTTP API请求的端点、参数、响应状态码、\n耗时和网络错误信息。输出格式: [API] 请求/成功/错误",
    "ai_watch": "记录AI功能的业务逻辑调用、返回内容和错误信息。\n输出格式: [AI] 功能名 → 耗时 | 结果/错误",
}

MONITOR_WARNINGS = {
    "variable_watch": "高频变量变化可能产生大量日志，谨慎开启。",
    "function_watch": "大量函数调用可能影响运行性能。",
    "plugin_watch": "",
    "api_watch": "",
    "ai_watch": "",
}

MONITOR_ORDER = list(MONITOR_TYPES)


class DebugModeDialog(QDialog):
    """调试模式设置弹窗"""

    def __init__(self, parent=None, monitor_mgr: DebugMonitorManager = None):
        super().__init__(parent)
        self.setWindowTitle("调试模式设置")
        self.setMinimumSize(460, 420)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        # 透明背景：无边框窗口否则会用窗口底色把 QSS 圆角四角填成直角
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._monitor_mgr = monitor_mgr or DebugMonitorManager.instance()
        self._checkboxes: dict[str, QCheckBox] = {}
        self._status_label: QLabel = None

        self._setup_ui()
        self._load_style()
        self._load_current_config()

        # 尺寸由内容自动计算（替代写死的 540x620），算完再居中
        self._apply_auto_size()
        if parent:
            pg = parent.geometry()
            self.move(
                pg.x() + (pg.width() - self.width()) // 2,
                pg.y() + (pg.height() - self.height()) // 2,
            )

    # ═══════════════════════════════════════════════════
    #  UI 构建
    # ═══════════════════════════════════════════════════

    def _setup_ui(self):
        # 顶层窗口在 WA_TranslucentBackground 下不会绘制 QSS 背景，
        # 由内部容器承载 #debugConsolePanel 的底色与圆角。
        self._panel = QWidget()
        self._panel.setObjectName("debugConsolePanel")
        self._panel.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._panel)

        main_layout = QVBoxLayout(self._panel)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── 标题栏 ──
        try:
            from components.resources.icon_loader import common_icon_path
            _icon_path = common_icon_path("wrench.svg")
        except Exception:
            _icon_path = ""
        self._title_bar = TitleBar(self, "调试模式设置", "", icon_path=_icon_path, compact=True)
        main_layout.addWidget(self._title_bar)

        # ── 内容区 ──
        content = QVBoxLayout()
        content.setContentsMargins(20, 16, 20, 16)
        content.setSpacing(10)

        # ★ 5 项监视复选框
        for i, mtype in enumerate(MONITOR_ORDER):
            card = self._create_monitor_card(mtype, i + 1)
            content.addWidget(card)

        content.addStretch()

        # ── 底部按钮栏 ──
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(20, 8, 20, 12)
        btn_layout.setSpacing(10)

        # 已选中计数（原总开关卡片的状态行迁移到这里）
        self._status_label = QLabel("已选中 0/5 项监视")
        self._status_label.setObjectName("monitorStatus")
        self._status_label.setFont(QFont("Microsoft YaHei", 9))
        btn_layout.addWidget(self._status_label)

        btn_layout.addStretch()

        btn_default = StarButton("恢复默认", self, layout_mode="text_only", ratio_h=0.7)
        btn_default.setObjectName("monitorBtnReset")
        btn_default.clicked.connect(self._on_reset_default)
        btn_layout.addWidget(btn_default)

        btn_cancel = StarButton("取消", self, layout_mode="text_only", ratio_h=0.7)
        btn_cancel.setObjectName("monitorBtnCancel")
        btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(btn_cancel)

        btn_save = StarButton("保存并应用", self, layout_mode="text_only", ratio_h=0.7, accent="#89b4fa")
        btn_save.setObjectName("monitorBtnSave")
        btn_save.clicked.connect(self._on_save)
        btn_layout.addWidget(btn_save)

        # 内容区可滚动：5 张卡片在小窗口里放不下，直接铺布局会互相挤压
        self._content_widget = QWidget()
        self._content_widget.setObjectName("monitorContent")
        self._content_widget.setLayout(content)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("monitorScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._content_widget)
        main_layout.addWidget(self._scroll, 1)

        self._btn_widget = QWidget()
        self._btn_widget.setObjectName("monitorBtnBar")
        # 按钮栏贴窗口底边，显式声明样式背景才能让 QSS 圆角裁剪它的底色
        self._btn_widget.setAttribute(Qt.WA_StyledBackground, True)
        self._btn_widget.setLayout(btn_layout)
        # 按钮栏固定高度：否则窗口空间不足时会被 QScrollArea 挤压导致文字被裁
        self._btn_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        main_layout.addWidget(self._btn_widget)

    def _create_card(self, parent_layout=None) -> QFrame:
        """创建统一样式的卡片容器，并加入给定布局。

        必须真正 addWidget：卡片是局部变量，若不进布局，构造函数返回后
        会被 GC 销毁，连带删除卡内的 StarButton（表现为
        ``RuntimeError: wrapped C/C++ object of type StarButton has been deleted``）。
        """
        card = QFrame()
        card.setObjectName("monitorCard")
        if parent_layout is not None:
            parent_layout.addWidget(card)
        return card

    def _create_monitor_card(self, mtype: str, num: int) -> QFrame:
        """创建单个监视项卡片。"""
        card = QFrame()
        card.setObjectName("monitorItemCard")

        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        # 复选框 + 标题
        cb = QCheckBox(f"{num}. 监视{MONITOR_LABELS.get(mtype, mtype)}变化" if mtype == "variable_watch" else
                       f"{num}. 监视{MONITOR_LABELS.get(mtype, mtype)}{'运行结果' if mtype in ('function_watch', 'ai_watch', 'api_watch') else '加载'}")
        cb.setObjectName("monitorCheckbox")
        cb.setFont(QFont("Microsoft YaHei", 11))
        cb.setCursor(Qt.PointingHandCursor)
        cb.toggled.connect(lambda checked, mt=mtype: self._on_monitor_toggled(mt, checked))
        self._checkboxes[mtype] = cb
        layout.addWidget(cb)

        # 描述
        desc = MONITOR_DESCRIPTIONS.get(mtype, "")
        if desc:
            desc_label = QLabel(desc)
            desc_label.setObjectName("monitorDesc")
            desc_label.setFont(QFont("Microsoft YaHei", 9))
            desc_label.setWordWrap(True)
            layout.addWidget(desc_label)

        # 警告
        warn = MONITOR_WARNINGS.get(mtype, "")
        if warn:
            warn_label = QLabel(warn)
            warn_label.setObjectName("monitorWarn")
            warn_label.setFont(QFont("Microsoft YaHei", 9))
            warn_label.setWordWrap(True)
            layout.addWidget(warn_label)

        return card

    # ═══════════════════════════════════════════════════
    #  样式加载
    # ═══════════════════════════════════════════════════

    def _load_style(self):
        """渲染调试台 QSS 模板并上色。

        QSS 已模板化（style/qss_templates + theme.json），主题目录下没有
        .qss 缓存文件；旧实现读 ``<主题>/debug_console.qss`` 恒不存在，
        导致弹窗完全没有样式（深色主题下白底浅字）。
        """
        from components.resources.res_path import get_resource_root
        from workers.platform.app_config.config_paths import get_config_path
        from .debug_console_window import render_debug_console_qss

        project_root = get_resource_root()
        theme_name = "notion_dark"
        try:
            with open(get_config_path("config/config.json"), "r", encoding="utf-8") as f:
                theme_name = json.load(f).get("theme", "notion_dark")
        except Exception:
            pass

        theme_dir = os.path.join(project_root, "style", "themes", theme_name)
        qss = render_debug_console_qss(project_root, theme_dir)
        if qss:
            self.setStyleSheet(qss)
            self._sync_corners()

    def _sync_corners(self):
        """按最大化状态切换圆角：最大化时归零，避免四角漏出桌面。"""
        panel = getattr(self, "_panel", None)
        if panel is None:
            return
        sync_window_corners(
            panel, self.isMaximized(),
            (getattr(self, "_title_bar", None), getattr(self, "_btn_widget", None)),
        )

    # ═══════════════════════════════════════════════════
    #  尺寸自适应
    # ═══════════════════════════════════════════════════

    def _apply_auto_size(self):
        """按内容自动计算窗口宽高。

        宽度：卡片正文最长一行（9pt 等宽测量）+ 卡片内边距 + 内容区边距；
        高度：该宽度下内容的自然高度 + 标题栏 + 按钮栏，夹在屏幕可用范围内。
        这样窗口变宽后描述文字不必挤成多行，也不会出现按钮被裁。
        """
        from PyQt5.QtWidgets import QApplication
        from PyQt5.QtGui import QFontMetrics

        fm = QFontMetrics(QFont("Microsoft YaHei", 9))
        lines = []
        for mtype in MONITOR_ORDER:
            lines.append(MONITOR_LABELS.get(mtype, mtype))
            lines.extend(MONITOR_DESCRIPTIONS.get(mtype, "").splitlines())
            lines.extend(MONITOR_WARNINGS.get(mtype, "").splitlines())
        max_text_w = max((fm.horizontalAdvance(t) for t in lines if t), default=480)

        # 卡片内边距 14*2 + 内容区边距 20*2 + 滚动条/边框余量
        want_w = max_text_w + 14 * 2 + 20 * 2 + 36
        want_w = max(560, min(want_w, 820))

        # 按钮栏不得被压缩：状态文字 + 三按钮自然宽度 + spacing + 左右边距。
        # 否则布局会把按钮压到小于文字宽度，文字被裁掉。
        btn_need = self._status_label.sizeHint().width()
        for btn in self._btn_widget.findChildren(StarButton):
            btn_need += btn.sizeHint().width()
        btn_need += 10 * 4 + 20 * 2
        want_w = max(want_w, btn_need)

        title_h = self._title_bar.sizeHint().height()
        btn_h = self._btn_widget.sizeHint().height()

        inner_w = want_w - 40  # 内容区左右边距
        content_h = 0
        lay = self._content_widget.layout()
        if lay is not None and lay.hasHeightForWidth():
            content_h = lay.heightForWidth(inner_w)
        if content_h <= 0:
            self._content_widget.setFixedWidth(inner_w)
            content_h = self._content_widget.sizeHint().height()
            self._content_widget.setMinimumWidth(0)
            self._content_widget.setMaximumWidth(16777215)

        want_h = content_h + title_h + btn_h + 8

        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            want_w = min(want_w, int(avail.width() * 0.9))
            want_h = min(want_h, int(avail.height() * 0.85))
        want_h = max(420, want_h)

        # 按钮栏固定高度，避免空间不足时被滚动区挤压
        self._btn_widget.setFixedHeight(max(btn_h, 48))
        self.resize(want_w, want_h)

    # ═══════════════════════════════════════════════════
    #  数据加载/保存
    # ═══════════════════════════════════════════════════

    def _load_current_config(self):
        """从 manager 加载当前配置到 UI（只加载 5 项细分监视）。"""
        monitors = self._monitor_mgr.config.get("monitors", {})
        for mtype in MONITOR_TYPES:
            cb = self._checkboxes.get(mtype)
            if cb:
                cb.setChecked(monitors.get(mtype, False))
        self._update_status_label()

    def _on_monitor_toggled(self, mtype: str, checked: bool):
        """单项监视切换：仅刷新计数。"""
        self._update_status_label()

    def _update_status_label(self):
        """更新「已选中 N/5 项监视」计数。"""
        active_count = sum(1 for cb in self._checkboxes.values() if cb.isChecked())
        total = len(self._checkboxes)
        self._status_label.setText(f"已选中 {active_count}/{total} 项监视")

    def _on_save(self):
        """保存 5 项监视配置（总开关由设置页控制，这里不改）。"""
        for mtype in MONITOR_TYPES:
            cb = self._checkboxes.get(mtype)
            if cb:
                self._monitor_mgr.set_monitor(mtype, cb.isChecked())
        self.accept()

    def _on_reset_default(self):
        """恢复 5 项监视的默认值（全部关闭），不动总开关。"""
        for cb in self._checkboxes.values():
            cb.setChecked(False)
        self._update_status_label()

    # ═══════════════════════════════════════════════════
    #  窗口事件
    # ═══════════════════════════════════════════════════

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self._title_bar.update_max_btn()
            self._sync_corners()
        super().changeEvent(event)

    def nativeEvent(self, event_type, message):
        """Windows: 无边框窗口边缘拖拽缩放。"""
        if sys.platform != 'win32':
            return False, 0
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0084:
                x = msg.lParam & 0xFFFF
                y = (msg.lParam >> 16) & 0xFFFF
                g = self.geometry()
                border = 6
                left = x < g.left() + border
                right = x > g.right() - border
                top = y < g.top() + border
                bottom = y > g.bottom() - border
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

    def closeEvent(self, event):
        super().closeEvent(event)
