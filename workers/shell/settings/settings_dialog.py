"""设置对话框主体。

外壳保留自定义 TitleBar、PageRegistry、延迟构建和高度钳制；左侧导航与
页面内容使用 PyQt-Fluent-Widgets。旧式页面通过 ui_kit="legacy" 兜底。
"""

import ctypes
import json
import logging
import os
import sys

from PyQt5.QtCore import QEvent, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    NavigationItemPosition,
    PrimaryPushButton,
    PushButton,
)

from components.resources.res_path import get_resource_root
from components.theme.theme_colors import tc
from components.widgets.title_bar import TitleBar
from .fluent import FluentSettingsNav, apply_theme
from .settings_page_base import PageRegistry, SettingsPageInfo

_logger = logging.getLogger("StarDebate.settings")


class SizeAwareStackedWidget(QStackedWidget):
    """QStackedWidget 子类，sizeHint/minimumSizeHint 仅反映当前页尺寸。

    原生 QStackedWidget 取所有子页的最大尺寸导致内容少的页面也分配相同高度。
    """

    def sizeHint(self):
        w = self.currentWidget()
        if w is not None:
            return w.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self):
        w = self.currentWidget()
        if w is not None:
            return w.minimumSizeHint()
        return super().minimumSizeHint()

    def setCurrentIndex(self, index: int):
        super().setCurrentIndex(index)
        self.updateGeometry()  # 通知父布局重新询问尺寸


class ContentSizedScrollArea(QScrollArea):
    """QScrollArea 子类，sizeHint 跟随内容 widget 的尺寸而非视口。

    窗口模式：sizeHint = 内容原始高度，配合底部撑板实现紧凑布局。
    最大化模式：sizePolicy 切换为 Expanding + 解除 maxHeight，内容撑满视图。

    保留 setWidgetResizable(True) 让 Qt 自动管理宽度。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # Preferred: 高度锚定 sizeHint，不自动膨胀；空间不足时可收缩（出滚动条）
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def sizeHint(self):
        w = self.widget()
        if w is not None:
            return w.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self):
        w = self.widget()
        if w is not None:
            hs = w.minimumSizeHint()
            if hs.isValid() and hs.height() > 0:
                return hs
        return super().minimumSizeHint()


class SettingsDialog(QDialog):
    """IDE 风格设置对话框"""

    # 保存完成信号 (用于主窗口刷新版本号等)
    saved = pyqtSignal()
    # 主题变更信号 (theme_name: str)
    theme_changed = pyqtSignal(str)

    def __init__(self, parent=None, app_version: str = "1.2.0",
                 initial_plugin_id: str = "",
                 theme_change_callback: callable = None,
                 initial_page_id: str = ""):
        super().__init__(parent)
        self._app_version = app_version
        self._pages: list[SettingsPageInfo] = []
        self._nav_interface: FluentSettingsNav | None = None
        self._legacy_qss = ""
        self._current_page: SettingsPageInfo | None = None
        self._plugin_callbacks: dict[str, callable] = {}  # plugin_id → collect_config 回调
        self._initial_plugin_id = initial_plugin_id
        self._initial_page_id = initial_page_id
        self._theme_change_callback = theme_change_callback
        self._pending_theme = None  # 待应用的 theme_name
        self._page_sh = None  # 当前页面原始大小提示高度，用于最大化/还原切换

        self.setWindowTitle("⚙️ 设置 - StarDebate")
        self.resize(1230, 870)
        self.setMinimumSize(680, 480)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        # 透明背景：顶层窗口自身不绘制 QSS 背景，四角才能露出桌面；
        # 底色与圆角改由内部 #settingsDialogPanel 承载。
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        if parent:
            pg = parent.geometry()
            self.move(
                pg.x() + (pg.width() - self.width()) // 2,
                pg.y() + (pg.height() - self.height()) // 2,
            )

        try:
            apply_theme()
        except Exception:
            _logger.exception("Fluent 主题桥接失败，使用库默认主题")
        self._setup_ui()
        self._load_style()
        self._scan_and_build_pages()

    # ═══════════════════════════════════════
    #  UI 构建
    # ═══════════════════════════════════════

    def _setup_ui(self):
        """构建对话框主布局。

        顶层窗口启用 WA_TranslucentBackground 后自身不绘制 QSS 背景，
        由 _panel 承载底色与圆角；贴边的标题栏与底栏需各自带同角度圆角。
        """
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._panel = QWidget()
        self._panel.setObjectName("settingsDialogPanel")
        self._panel.setAttribute(Qt.WA_StyledBackground, True)
        root.addWidget(self._panel)

        main_layout = QVBoxLayout(self._panel)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── 自定义标题栏（SVG 齿轮图标，随主题色重绘）──
        self._title_bar = TitleBar(
            self._panel, "设置", "",
            icon_path=os.path.join(
                get_resource_root(), "icon", "nav_bar", "settings.svg"
            ),
        )
        # 模态对话框不需要最小化（最小化后主界面被模态锁住且无任务栏入口可恢复）；
        # 最大化保留（已有最大化布局适配）。
        self._title_bar._min_btn.setVisible(False)
        main_layout.addWidget(self._title_bar)

        # ── 主体区域（左侧导航 + 右侧内容）──
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # 左侧 Fluent 导航栏（固定宽度，中文页名完整显示）
        self._nav_container = QWidget()
        self._nav_container.setObjectName("settingsNav")
        self._nav_container.setFixedWidth(200)
        self._nav_interface = FluentSettingsNav(self._nav_container)
        self._nav_interface.current_page_changed.connect(self._on_nav_route)

        nav_outer = QVBoxLayout(self._nav_container)
        nav_outer.setContentsMargins(0, 0, 0, 0)
        nav_outer.addWidget(self._nav_interface)

        body.addWidget(self._nav_container)

        # 分隔线
        sep = QFrame()
        sep.setObjectName("settingsVertSep")
        sep.setFrameShape(QFrame.VLine)
        sep.setFixedWidth(1)
        body.addWidget(sep)

        # 右侧内容区
        right_area = QWidget()
        right_area.setObjectName("settingsRightArea")
        # 必须带选择器：无限定 background-color 会被子 QLabel 继承，造成文字黑底
        right_area.setStyleSheet(
            f"#settingsRightArea {{ background-color: {tc('base')}; }}"
        )
        right_layout = QVBoxLayout(right_area)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self._scroll_area = ContentSizedScrollArea()
        self._scroll_area.setObjectName("settingsContentScroll")
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_area.setFrameShape(QFrame.NoFrame)

        self._content_stack = SizeAwareStackedWidget()
        self._content_stack.setObjectName("settingsContentStack")
        self._scroll_area.setWidget(self._content_stack)

        right_layout.addWidget(self._scroll_area, stretch=0)

        # 底部撑板：窗口模式吸收多余空间；最大化时隐藏
        self._bottom_spacer = QWidget()
        self._bottom_spacer.setObjectName("settingsBottomSpacer")
        self._bottom_spacer.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        right_layout.addWidget(self._bottom_spacer, stretch=1)
        body.addWidget(right_area, stretch=1)
        main_layout.addLayout(body, stretch=1)

        # ── 底部状态栏 ──
        footer = QFrame()
        footer.setObjectName("settingsFooter")
        footer.setStyleSheet(
            f"#settingsFooter {{"
            f" background-color: {tc('surface')};"
            f" border-top: 1px solid {tc('border')};"
            f" }}"
        )
        footer.setFixedHeight(48)
        ft_layout = QHBoxLayout(footer)
        ft_layout.setContentsMargins(16, 0, 16, 0)
        ft_layout.setSpacing(12)

        lbl_info = BodyLabel(f"v{self._app_version}")
        lbl_info.setObjectName("settingsFooterInfo")
        ft_layout.addWidget(lbl_info)
        ft_layout.addStretch()

        self._btn_test = PushButton("测试连接")
        self._btn_test.setFixedSize(112, 34)
        self._btn_test.clicked.connect(self._on_test_connection)
        ft_layout.addWidget(self._btn_test)

        btn_cancel = PushButton("取消")
        btn_cancel.setFixedSize(76, 34)
        btn_cancel.clicked.connect(self.reject)
        ft_layout.addWidget(btn_cancel)

        btn_save = PrimaryPushButton("保存")
        btn_save.setFixedSize(88, 34)
        btn_save.clicked.connect(self._on_save)
        ft_layout.addWidget(btn_save)

        main_layout.addWidget(footer)

        self._footer = footer
        self._footer_info = lbl_info
        self._btn_save = btn_save

    # ═══════════════════════════════════════
    #  页面扫描与构建
    # ═══════════════════════════════════════

    def _scan_and_build_pages(self):
        """扫描内置设置页 + 加载插件设置页，构建导航按钮"""
        # 1. 扫描内置页面
        PageRegistry.scan_builtin_pages()

        # 2. 自动扫描插件 settings.py
        PageRegistry.scan_plugin_pages()

        # 3. 获取所有页面（含插件注册的）
        all_raw = PageRegistry.get_all_pages()

        self._pages.clear()
        for raw in all_raw:
            info = PageRegistry.create_page_info(raw)
            self._pages.append(info)

        # 4. 构建导航按钮
        self._build_nav_buttons()

        # 5. 默认选中第一页；支持 initial_page_id / initial_plugin_id 直达
        if self._pages:
            target_idx = 0
            if self._initial_page_id:
                for i, info in enumerate(self._pages):
                    if info.page_id == self._initial_page_id:
                        target_idx = i
                        break
            elif self._initial_plugin_id:
                target_page_id = f"plugin_{self._initial_plugin_id}_settings"
                for i, info in enumerate(self._pages):
                    if info.page_id == target_page_id:
                        target_idx = i
                        break
            self._select_page(target_idx)

    def _build_nav_buttons(self):
        """构建 Fluent 导航项；内置页在顶部，插件页在滚动区。"""
        if self._nav_interface is None:
            return
        if not self._pages:
            self._nav_interface.addItemHeader("没有可用的设置页")
            return

        has_builtin = any(not p.plugin_id for p in self._pages)
        separator_added = False
        for info in self._pages:
            is_plugin = bool(info.plugin_id)
            if is_plugin and has_builtin and not separator_added:
                self._nav_interface.add_plugin_separator()
                separator_added = True

            tooltip = info.name
            if info.author:
                tooltip = f"{info.name}\n{info.author} v{info.version}"
            self._nav_interface.add_page(
                info.page_id,
                info.name,
                info.icon,
                tooltip,
                position=NavigationItemPosition.SCROLL if is_plugin else NavigationItemPosition.TOP,
            )

    def _on_nav_route(self, page_id: str):
        for index, info in enumerate(self._pages):
            if info.page_id == page_id:
                self._select_page(index)
                return
        _logger.warning("导航目标不存在: %s", page_id)

    def _select_page(self, index: int):
        """选择并显示指定页面（延迟构建）"""
        if index < 0 or index >= len(self._pages):
            return

        info = self._pages[index]
        if self._nav_interface is not None:
            self._nav_interface.select_page(info.page_id)
        self._current_page = info

        widget = info.build_widget(self)
        if widget is None:
            err_widget = QLabel(f"页面加载失败: {info.name}")
            err_widget.setAlignment(Qt.AlignCenter)
            err_widget.setStyleSheet(f"color: {tc('accent_red')}; padding: 40px;")
            self._content_stack.addWidget(err_widget)
            self._content_stack.setCurrentWidget(err_widget)
            _logger.error("设置页构建失败: %s", info.page_id)
            return

        # 样式作用域下沉到页面：Fluent 页不叠加 SiUI QSS，legacy 页独立兜底。
        widget.setStyleSheet(self._legacy_qss if info.ui_kit == "legacy" else "")

        idx_in_stack = self._content_stack.indexOf(widget)
        if idx_in_stack < 0:
            self._content_stack.addWidget(widget)
            idx_in_stack = self._content_stack.indexOf(widget)
        self._content_stack.setCurrentIndex(idx_in_stack)

        if hasattr(widget, "on_page_activated"):
            try:
                widget.on_page_activated()
            except Exception:
                _logger.exception("页面激活回调失败: %s", info.page_id)

        self._update_content_height(widget)
        QTimer.singleShot(0, self.refresh_content_height)

        self._footer_info.setText(f"v{self._app_version}  |  {info.name}")
        self._btn_test.setVisible(info.page_id == "api_config")

    def _update_content_height(self, widget):
        """按页面当前内容重算内容区高度钳制，并触发布局重算。"""
        if widget is None:
            return
        lay = widget.layout()
        if lay is not None:
            lay.invalidate()
            lay.activate()
        if hasattr(widget, "content_height_hint"):
            self._page_sh = int(widget.content_height_hint())
        else:
            self._page_sh = widget.sizeHint().height()
        # 最小高度不能等于整页内容高度：Fluent 日志页可达 2500px+，
        # 会把对话框撑出屏幕且让 QScrollArea 无法收缩出滚动条。
        self._content_stack.setMinimumHeight(min(self._page_sh, 240))
        if not self.isMaximized():
            self._content_stack.setMaximumHeight(self._page_sh)

        w: QWidget = self._content_stack
        while w:
            w.updateGeometry()
            w = w.parentWidget()

    def refresh_content_height(self):
        """页面内部可见性变化后由页面调用，重算内容区高度。

        API 配置页切换 AI 来源会显示/隐藏 Web 与 Chromium 卡片，页面所需
        高度变化约 244px。若不重算，内容区仍钳在旧高度，QVBoxLayout 会
        压缩 SiPanelCard 的绝对定位子控件，造成文字重叠。
        """
        self._update_content_height(self._content_stack.currentWidget())

    # ═══════════════════════════════════════
    #  保存操作
    # ═══════════════════════════════════════

    def _on_save(self):
        """保存所有设置页，检查主题变更"""
        saved_count = 0
        error_pages = []
        new_theme = None

        for info in self._pages:
            try:
                # 外观页：仅收集配置检测主题变更（文件名匹配 appearance_page.py）
                if info.page_id in ("appearance", "appearance_page"):
                    cfg = info.collect_config()
                    if cfg:
                        new_theme = cfg.get("theme")
                    continue

                if not info.auto_save:
                    continue

                if info.save_config():
                    saved_count += 1
                else:
                    if info.save_path:
                        error_pages.append(info.name)
            except Exception as e:
                error_pages.append(f"{info.name}({e})")

        if error_pages:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(
                self, "保存提示",
                f"以下页面保存失败:\n" + "\n".join(error_pages) +
                f"\n\n已成功保存 {saved_count} 个页面。"
            )
        else:
            self._update_status(f"已保存 {saved_count} 个设置页")

        # 主题变更：通过回调保存并应用（save_config 内部保存到 config.json）
        if new_theme and self._theme_change_callback:
            self._theme_change_callback(new_theme)

        # 告知主窗口保存完成
        self.saved.emit()
        self.accept()

    def _on_test_connection(self):
        """测试 API 连接（委托给当前 API 配置页的处理）"""
        if self._current_page and self._current_page.page_id == "api_config":
            widget = self._current_page._widget
            if widget and hasattr(widget, '_btn_test'):
                widget._btn_test.click()  # 触发 API 配置页的测试逻辑

    def _update_status(self, msg: str):
        """更新底部状态信息"""
        self._footer_info.setText(msg)

    # ═══════════════════════════════════════
    #  公开 API
    # ═══════════════════════════════════════

    def navigate_to_plugin_page(self, plugin_id: str):
        """导航到指定插件的设置页（公开 API）"""
        target_page_id = f"plugin_{plugin_id}_settings"
        for i, info in enumerate(self._pages):
            if info.page_id == target_page_id:
                self._select_page(i)
                return True
        return False

    def get_page_config(self, page_id: str) -> dict | None:
        """获取指定页面的配置"""
        for info in self._pages:
            if info.page_id == page_id:
                return info.collect_config()
        return None

    def get_all_configs(self) -> dict[str, dict]:
        """获取所有页面的配置"""
        result = {}
        for info in self._pages:
            cfg = info.collect_config()
            if cfg is not None:
                result[info.page_id] = cfg
        return result

    def get_version_from_about(self) -> str:
        """从关于页获取版本号"""
        cfg = self.get_page_config("about_page")
        if cfg:
            return cfg.get("version", self._app_version)
        return self._app_version

    # ═══════════════════════════════════════
    #  窗口事件
    # ═══════════════════════════════════════

    def nativeEvent(self, event_type, message):
        """Windows: 处理无边框窗口的边缘拖拽缩放"""
        if sys.platform != 'win32':
            return False, 0
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0084:  # WM_NCHITTEST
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

    def changeEvent(self, event):
        """监听窗口最大化/还原，切换布局模式"""
        if event.type() == QEvent.WindowStateChange:
            if self.isMaximized():
                self._on_enter_maximize()
            else:
                self._on_exit_maximize()
            self._sync_corners()
        super().changeEvent(event)

    def _sync_corners(self):
        """最大化时归零圆角，避免圆角处漏出桌面。

        QSS 用 [winMaximized="true"] 区分状态，动态属性变化需手动触发重算。
        """
        state = "true" if self.isMaximized() else "false"
        # 导航与内容滚动区贴着面板边缘承载左右描边，也必须跟随刷新，
        # 否则最大化后左右两条 1px 线会残留在屏幕边缘。
        for w in (self._panel, self._title_bar, self._footer,
                  self._nav_container, self._scroll_area):
            if w is None or w.property("winMaximized") == state:
                continue
            w.setProperty("winMaximized", state)
            w.style().unpolish(w)
            w.style().polish(w)
            w.update()

    def _on_enter_maximize(self):
        """最大化：隐藏底部撑板 + 内容撑满视图"""
        self._bottom_spacer.hide()
        self._scroll_area.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding
        )
        self._content_stack.setMaximumHeight(16777215)

    def _on_exit_maximize(self):
        """还原：显示底部撑板 + 恢复内容高度钳制"""
        self._bottom_spacer.show()
        self._scroll_area.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred
        )
        if self._page_sh is not None:
            self._content_stack.setMaximumHeight(self._page_sh)

    # ═══════════════════════════════════════
    #  样式加载
    # ═══════════════════════════════════════

    def _load_style(self):
        """标题栏与 legacy 页分别加载样式，Fluent 页不叠加项目 QSS。"""
        from components.resources.res_path import get_resource_root
        from workers.platform.app_config.config_paths import get_config_path

        project_root = get_resource_root()
        theme_name = "notion_dark"
        config_path = get_config_path("config/config.json")
        if os.path.isfile(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    theme_name = json.load(f).get("theme", "notion_dark")
            except (json.JSONDecodeError, OSError):
                _logger.warning("读取主题配置失败，使用 notion_dark", exc_info=True)

        theme_dir = os.path.join(project_root, "style", "themes", theme_name)
        if not os.path.isdir(theme_dir):
            theme_dir = os.path.join(project_root, "style", "themes", "notion_dark")

        title_qss = self._read_qss(theme_dir, "title_bar.qss")
        if title_qss:
            self._title_bar.setStyleSheet(title_qss)

        legacy_parts = []
        for qss_name in ("settings.qss", "star_spinbox.qss", "svg_renderer.qss"):
            qss = self._read_qss(theme_dir, qss_name)
            if qss:
                legacy_parts.append(qss)
        self._legacy_qss = "\n".join(legacy_parts)
        if not self._legacy_qss:
            self._apply_fallback_style()

    @staticmethod
    def _read_qss(theme_dir: str, qss_name: str) -> str:
        qss_path = os.path.join(theme_dir, qss_name)
        if not os.path.isfile(qss_path):
            return ""
        try:
            with open(qss_path, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            _logger.warning("读取 QSS 失败: %s", qss_path, exc_info=True)
            return ""


    def _apply_fallback_style(self):
        """备用内联样式"""
        C = {
            "base": tc("base"), "surface": tc("surface"), "overlay": tc("overlay"),
            "crust": tc("crust"), "text": tc("text"), "subtext": tc("subtext"),
            "muted": tc("muted"), "border": tc("border"), "divider": tc("divider"),
            "accent_blue": tc("accent_blue"), "accent_lavender": tc("accent_lavender"),
        }
        qss = """
            QWidget {
                color: {text};
                font-family: "Microsoft YaHei";
            }
            /* 背景只作用于设置对话框的容器：无限定的 background-color 会被所有子控件继承，
               把未显式设色的控件（含主题预览里的色条区）染成本主题底色 */
            #settingsRightArea, #settingsContentScroll, #settingsContentStack, #settingsPage {
                background-color: {base};
            }
            /* 标题栏 */
            #titleBar {
                background-color: {surface};
                border-bottom: 1px solid {overlay};
            }
            #titleIcon { color: {accent_blue}; background: transparent; border: none; font-size: 22px; }
            #titleLabel { color: {text}; background: transparent; border: none; font-size: 16px; }
            #titleDragArea { background: transparent; }
            #minBtn, #maxBtn, #closeBtn { background: transparent; border: none; border-radius: 0px; color: transparent; }
            #settingsNav {
                background-color: {surface};
            }
            #settingsNavScroll {
                background-color: {surface};
            }
            #settingsNavInner {
                background-color: {surface};
            }
            #settingsNavSep {
                color: {border};
                font-size: 11px;
                padding: 4px 0;
            }
            #settingsNavEmpty {
                color: {muted};
                font-size: 12px;
                padding: 20px;
            }
            #settingsVertSep {
                background-color: {overlay};
            }
            #settingsContentScroll {
                background-color: {base};
            }
            #settingsSectionTitle {
                color: {accent_blue};
                font-size: 20px;
                font-weight: bold;
            }
            #settingsSectionDesc {
                color: {muted};
                font-size: 13px;
                margin-bottom: 4px;
            }
            #settingsCard {
                background-color: {surface};
                border: 1px solid {overlay};
                border-radius: 10px;
            }
            #settingsLabel {
                color: {subtext};
                font-size: 13px;
                font-weight: bold;
            }
            #settingsValueLabel {
                color: {text};
                font-size: 14px;
            }
            #settingsHint {
                color: {muted};
                font-size: 12px;
            }
            #settingsInput {
                background-color: {crust};
                border: 1px solid {overlay};
                border-radius: 8px;
                padding: 7px 14px;
                color: {text};
                font-size: 13px;
            }
            #settingsInput:focus {
                border: 1px solid {accent_blue};
            }
            #settingsCombo {
                background-color: {crust};
                border: 1px solid {overlay};
                border-radius: 8px;
                padding: 5px 10px;
                color: {text};
                font-size: 13px;
            }
            #settingsCombo:focus {
                border: 1px solid {accent_blue};
            }
            #settingsCombo QAbstractItemView {
                background-color: {crust};
                border: 1px solid {divider};
                border-radius: 6px;
                color: {text};
                selection-background-color: {accent_blue};
                selection-color: {base};
            }
            #settingsSpin {
                background-color: {crust};
                border: 1px solid {overlay};
                border-radius: 8px;
                padding: 5px 10px;
                color: {text};
                font-size: 13px;
            }
            #settingsSpin:focus {
                border: 1px solid {accent_blue};
            }
            #settingsSep {
                color: {divider};
            }
            #settingsFooter {
                background-color: {surface};
                border-top: 1px solid {overlay};
            }
            #settingsFooterInfo {
                color: {muted};
                font-size: 12px;
                background: transparent;
            }
        """
        for key, val in C.items():
            qss = qss.replace("{" + key + "}", val)
        self._legacy_qss = qss
