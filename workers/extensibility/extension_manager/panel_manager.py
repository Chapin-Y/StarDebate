"""StarDebate ★ 扩展包管理面板（中心区页面）
============================================================================
Fluent 卡片式扩展包管理页：

  - 顶部工具栏：返回 / 标题副标题 / 导入扩展包 / 打开文件夹
  - 统计行：共 N 个 · M 个已启用 · 覆盖 K 个文件
  - 筛选行：搜索名称或作者 + 四档状态筛选
  - 卡片列表：CardWidget + SwitchButton + 更多菜单（查看详情 / 卸载…）
  - 卸载链路：更多菜单 → 级联影响确认 → InfoBar 结果反馈
  - 状态：空（无包 / 无匹配）与轻量错误重试

所有颜色取自 components.theme.theme_colors.tc()，不硬编码主题色值。
============================================================================
"""
import os

from PyQt5.QtCore import Qt, QPoint, QRectF, QSize, QTimer
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from qfluentwidgets import (
    CardWidget, InfoBar, InfoBarPosition, PrimaryPushButton,
    PushButton, SearchLineEdit, SwitchButton, TransparentToolButton,
)

from components.theme.theme_colors import tc
from components.resources.icon_loader import common_icon_path, load_common_icon
from workers.extensibility.extension_manager import get_manager as get_ext_manager


# ── 通用小部件 ────────────────────────────────────────────────────────────

def _label(text: str, parent, color: str, pt: int = 9,
           bold: bool = False, wrap: bool = False) -> QLabel:
    """统一文本标签：显式透明背景 + 主题色。"""
    label = QLabel(text, parent)
    label.setWordWrap(wrap)
    label.setStyleSheet(f"color: {color}; background-color: transparent;")
    font = label.font()
    font.setPointSize(pt)
    font.setBold(bold)
    label.setFont(font)
    return label


def _chip(text: str, parent, tone: str = "normal") -> QLabel:
    """版本 / 依赖短标签。"""
    colors = {
        "normal": tc("subtext"),
        "accent": tc("accent_blue"),
        "warning": tc("accent_yellow"),
        "danger": tc("accent_red"),
    }
    label = _label(text, parent, colors.get(tone, tc("subtext")), pt=9)
    label.setStyleSheet(
        f"color: {colors.get(tone, tc('subtext'))};"
        f" background-color: {tc('surface')};"
        f" border: 1px solid {tc('overlay')};"
        " border-radius: 6px; padding: 2px 7px;"
    )
    return label


def _rgba(color: str, alpha: float) -> str:
    """把 hex 颜色转成 QSS 可用的 rgba()。"""
    c = QColor(color)
    return (f"rgba({c.red()}, {c.green()}, {c.blue()}, "
            f"{int(max(0.0, min(1.0, alpha)) * 255)})")


def _render_svg_pixmap(svg_name: str, color: str, size: int = 16) -> QPixmap:
    """把 icon/common 下的 SVG 渲染成指定颜色的 pixmap。"""
    path = common_icon_path(svg_name)
    if not path or not os.path.isfile(path):
        return QPixmap()
    try:
        from PyQt5.QtSvg import QSvgRenderer
    except Exception:
        return QPixmap()
    renderer = QSvgRenderer(path)
    if not renderer.isValid():
        return QPixmap()

    scale = 2
    pix = QPixmap(size * scale, size * scale)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter)
    painter.end()
    painter = QPainter(pix)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pix.rect(), QColor(color))
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


class _MenuButton(QPushButton):
    """菜单项按钮：悬浮时图标随文字一起切换颜色。

    QSS 下 QIcon.Active 不会被 QStyleSheetStyle 采用，需显式换图。
    """

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self._icon_normal = QIcon()
        self._icon_active = QIcon()

    def set_hover_icons(self, normal: QIcon, active: QIcon):
        self._icon_normal = normal or QIcon()
        self._icon_active = active or QIcon()
        if not self._icon_normal.isNull():
            self.setIcon(self._icon_normal)

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self._icon_active.isNull():
            self.setIcon(self._icon_active)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if not self._icon_normal.isNull():
            self.setIcon(self._icon_normal)


def _set_btn_icon(btn, svg_name: str, size: int = 14):
    """给按钮设置主题 SVG；文件缺失时保持无图标，不抛错。"""
    icon = load_common_icon(svg_name, size)
    if icon is not None and not icon.isNull():
        btn.setIcon(icon)
        btn.setIconSize(QSize(size, size))


def _set_btn_icon_colored(btn, svg_name: str, color: str, size: int = 14):
    """按指定颜色渲染 SVG 并设为按钮图标（跟随按钮文字色）。"""
    pix = _render_svg_pixmap(svg_name, color, size)
    if pix.isNull():
        return
    btn.setIcon(QIcon(pix))
    btn.setIconSize(QSize(size, size))


def _state_button(parent, text: str, on_click) -> QPushButton:
    """空态 / 错误态按钮：高度与宽度按字体实测。"""
    btn = PushButton(text, parent)
    btn.setFixedHeight(max(32, btn.fontMetrics().height() + 14))
    btn.setMinimumWidth(btn.fontMetrics().horizontalAdvance(text) + 36)
    btn.clicked.connect(on_click)
    return btn


def _icon_button(parent, svg_name: str, size: int = 16,
                 button_size: int = 28, tooltip: str = "") -> QPushButton:
    """无边框图标按钮。"""
    btn = QPushButton(parent)
    btn.setFixedSize(button_size, button_size)
    btn.setCursor(Qt.PointingHandCursor)
    if tooltip:
        btn.setToolTip(tooltip)
    icon = load_common_icon(svg_name, size)
    if icon is not None and not icon.isNull():
        btn.setIcon(icon)
        btn.setIconSize(QSize(size, size))
    btn.setStyleSheet(
        "QPushButton { background-color: transparent; border: none;"
        " border-radius: 6px; }"
        f"QPushButton:hover {{ background-color: {tc('overlay')}; }}"
    )
    return btn


class _MoreMenu(QFrame):
    """卡片右上角「更多」弹出菜单（Qt.Popup，点击外部自动关闭）。"""

    ITEM_HEIGHT = 40
    MIN_WIDTH = 216

    def __init__(self, anchor: QWidget, items: list, checked_text: str = ""):
        super().__init__(
            anchor.window(),
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setObjectName("extMoreMenu")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(2)

        widest = self.MIN_WIDTH
        for text, svg_name, color, callback, danger in items:
            if text == "-":
                sep_row = QWidget(self)
                sep_row.setStyleSheet("background-color: transparent;")
                sep_lay = QHBoxLayout(sep_row)
                sep_lay.setContentsMargins(8, 3, 8, 3)
                sep = QFrame(sep_row)
                sep.setFixedHeight(1)
                sep.setStyleSheet(
                    f"background-color: {tc('overlay')}; border: none;")
                sep_lay.addWidget(sep)
                lay.addWidget(sep_row)
                continue

            btn = _MenuButton(text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(self.ITEM_HEIGHT)

            if danger:
                # 常态与普通项一致，悬浮时图标与文字一起变红
                normal_color = tc("text")
                hover_color = tc("accent_red")
                hover_bg = _rgba(tc("accent_red"), 0.16)
                if svg_name:
                    btn.set_hover_icons(
                        load_common_icon(svg_name, 16),
                        QIcon(_render_svg_pixmap(svg_name, hover_color, 16)))
            else:
                normal_color = color
                hover_color = color
                hover_bg = tc("overlay")
                icon = load_common_icon(svg_name, 16) if svg_name else None
                if icon is not None and not icon.isNull():
                    btn.setIcon(icon)
            btn.setIconSize(QSize(16, 16))

            checked = bool(checked_text) and text == checked_text
            if checked:
                base_bg = _rgba(tc("accent_blue"), 0.14)
                extra = (f" border-left: 3px solid {tc('accent_blue')};"
                         " padding-left: 11px;")
            else:
                base_bg = "transparent"
                extra = " padding-left: 14px;"

            btn.setStyleSheet(
                "QPushButton {"
                f"  color: {normal_color};"
                f"  background-color: {base_bg};"
                "  border: none; border-radius: 8px;"
                f"  text-align: left; font-size: 13px;{extra}"
                "}"
                f"QPushButton:hover {{ color: {hover_color};"
                f" background-color: {hover_bg}; }}"
            )
            btn.clicked.connect(
                lambda _checked=False, cb=callback: self._activate(cb))
            lay.addWidget(btn)
            widest = max(
                widest, btn.fontMetrics().horizontalAdvance(text) + 96)

        self.setFixedWidth(widest)
        self.adjustSize()
        pos = anchor.mapToGlobal(
            QPoint(anchor.width() - self.width(), anchor.height() + 6))
        screen = QApplication.desktop().availableGeometry(anchor)
        if pos.x() + self.width() > screen.right():
            pos.setX(screen.right() - self.width())
        if pos.x() < screen.left():
            pos.setX(screen.left())
        if pos.y() + self.height() > screen.bottom():
            pos.setY(anchor.mapToGlobal(QPoint(0, 0)).y()
                     - self.height() - 6)
        self.move(pos)

    def paintEvent(self, event):
        """自绘圆角背景：Popup 顶层窗口下 QSS 圆角不可靠。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, QColor(tc("surface")))
        painter.setPen(QPen(QColor(tc("overlay")), 1))
        painter.drawPath(path)
        painter.end()

    def _activate(self, callback):
        self.close()
        if callback is not None:
            # 延后一帧，等 Popup 释放鼠标抓取后再弹模态框
            QTimer.singleShot(0, callback)


class _FilterButton(QPushButton):
    """筛选下拉按钮：点击展开与「更多」同款菜单，行高完全可控。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._options = []
        self._index = 0
        self._menu = None
        self.on_change = None
        self.setCursor(Qt.PointingHandCursor)
        self._apply_style()
        self.clicked.connect(self._open_menu)

    def _apply_style(self):
        self.setStyleSheet(
            "QPushButton {"
            f"  color: {tc('text')};"
            f"  background-color: {tc('surface')};"
            f"  border: 1px solid {tc('overlay')};"
            "  border-radius: 6px;"
            "  text-align: left; padding-left: 12px; font-size: 9pt;"
            "}"
            f"QPushButton:hover {{ border-color: {tc('accent_blue')}; }}"
        )

    def refresh_theme(self):
        self._apply_style()

    def set_options(self, options: list, index: int = 0):
        self._options = list(options)
        self.set_current_index(index)

    def current_index(self) -> int:
        return self._index

    def current_text(self) -> str:
        return self._options[self._index] if self._options else ""

    def set_current_index(self, index: int):
        if not self._options:
            return
        self._index = max(0, min(index, len(self._options) - 1))
        self.setText(f"{self.current_text()}  ▾")

    def _open_menu(self):
        items = [
            (text, "", tc("text"), (lambda t=text: self._pick(t)), False)
            for text in self._options
        ]
        self._menu = _MoreMenu(self, items, checked_text=self.current_text())
        self._menu.show()

    def _pick(self, text: str):
        if text in self._options:
            self.set_current_index(self._options.index(text))
        if callable(self.on_change):
            self.on_change(self._index)


# ── 管理面板 ──────────────────────────────────────────────────────────────

class ExtensionPanelManager:
    """扩展包管理面板管理器（中心区页面）。"""

    def __init__(self, main_window):
        self._mw = main_window
        self._page = None
        self._scroll_content = None
        self._card_layout = None
        self._stats_label = None
        self._search_edit = None
        self._filter_combo = None
        self._ext_mgr = get_ext_manager()

    # ── 页面构建 ─────────────────────────────────────────

    def build_page(self) -> QWidget:
        """构建扩展包管理页面，返回 QWidget。由 centre_stack 调用。"""
        self._sync_fluent_theme()
        page = QWidget()
        page.setObjectName("extensionManagerPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        layout.addWidget(self._build_toolbar(page))
        layout.addWidget(self._build_stats_row(page))
        layout.addWidget(self._build_filter_row(page))
        layout.addWidget(self._build_list_area(page), stretch=1)

        self._page = page
        self._hook("build_page")
        return page

    def _sync_fluent_theme(self):
        """把项目主题同步给 qfluentwidgets（页面未经过设置对话框时）。"""
        try:
            from workers.shell.settings.fluent.theme_bridge import apply_theme
            apply_theme()
        except Exception:
            pass

    def refresh_theme(self):
        """主题切换后刷新内联颜色与卡片列表。"""
        if self._page is None:
            return
        self._sync_fluent_theme()
        if self._stats_label is not None:
            self._stats_label.setStyleSheet(
                f"color: {tc('muted')}; background-color: transparent;")
        if self._filter_combo is not None:
            self._filter_combo.refresh_theme()
        self.refresh_list()
        self._hook("refresh_theme")

    def _build_toolbar(self, page) -> QWidget:
        toolbar = QWidget(page)
        toolbar.setObjectName("extToolbar")
        lay = QHBoxLayout(toolbar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        back_btn = PushButton("返回", toolbar)
        _set_btn_icon(back_btn, "back.svg", 14)
        # 按字体实测高度，避免大字号下按钮文字被裁
        btn_h = max(36, back_btn.fontMetrics().height() + 16)
        back_btn.setFixedHeight(btn_h)
        back_btn.setMinimumWidth(
            back_btn.fontMetrics().horizontalAdvance("返回") + 52)
        back_btn.clicked.connect(self._on_back)
        lay.addWidget(back_btn)

        lay.addStretch()

        import_btn = PrimaryPushButton("导入扩展包", toolbar)
        # 主按钮为强调色底，图标取与文字一致的本体底色
        _set_btn_icon_colored(import_btn, "extension.svg", tc("base"), 14)
        btn_h = max(btn_h, import_btn.fontMetrics().height() + 16)
        import_btn.setFixedHeight(btn_h)
        import_btn.setMinimumWidth(
            import_btn.fontMetrics().horizontalAdvance("导入扩展包") + 56)
        import_btn.clicked.connect(self._on_install_extension)
        lay.addWidget(import_btn)

        folder_btn = TransparentToolButton(parent=toolbar)
        folder_btn.setToolTip("打开扩展包目录")
        folder_btn.setFixedSize(btn_h, btn_h)
        _set_btn_icon(folder_btn, "folder.svg", 16)
        folder_btn.clicked.connect(self._on_open_folder)
        lay.addWidget(folder_btn)
        return toolbar

    def _build_stats_row(self, page) -> QWidget:
        self._stats_label = _label("共 0 个扩展包", page, tc("muted"), 9)
        self._stats_label.setObjectName("extStatsLabel")
        self._stats_label.setFixedHeight(20)
        return self._stats_label

    def _build_filter_row(self, page) -> QWidget:
        row = QWidget(page)
        row.setObjectName("extFilterRow")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self._search_edit = SearchLineEdit(row)
        self._search_edit.setPlaceholderText("搜索名称或作者")
        self._search_edit.setFixedWidth(280)
        self._search_edit.textChanged.connect(self.refresh_list)
        lay.addWidget(self._search_edit, 0)

        self._filter_icon = QLabel(row)
        self._filter_icon.setFixedSize(16, 16)
        self._filter_icon.setStyleSheet("background-color: transparent;")
        icon = load_common_icon("filter.svg", 14)
        if icon is not None and not icon.isNull():
            self._filter_icon.setPixmap(icon.pixmap(14, 14))
        lay.addWidget(self._filter_icon)

        self._filter_combo = _FilterButton(row)
        self._filter_combo.set_options(
            ["全部状态", "已启用", "已禁用", "启动被跳过"])
        self._filter_combo.setFixedWidth(140)
        self._filter_combo.on_change = lambda _idx: self.refresh_list()
        lay.addWidget(self._filter_combo)
        lay.addStretch(1)

        # 搜索框与筛选框统一按字体实测高度
        row_h = max(36,
                    self._search_edit.fontMetrics().height() + 16,
                    self._filter_combo.fontMetrics().height() + 16)
        self._search_edit.setFixedHeight(row_h)
        self._filter_combo.setFixedHeight(row_h)
        return row

    def _build_list_area(self, page) -> QWidget:
        scroll = QScrollArea(page)
        scroll.setObjectName("extensionScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
        )

        self._scroll_content = QWidget()
        self._scroll_content.setObjectName("extensionScrollContent")
        self._card_layout = QVBoxLayout(self._scroll_content)
        self._card_layout.setContentsMargins(0, 0, 0, 0)
        self._card_layout.setSpacing(8)
        self._card_layout.setAlignment(Qt.AlignTop)

        scroll.setWidget(self._scroll_content)
        return scroll

    # ── 列表刷新 ─────────────────────────────────────────

    def refresh_list(self):
        """按搜索词与筛选档重建卡片列表。"""
        if self._card_layout is None:
            return
        self._clear_cards()
        try:
            all_infos = self._ext_mgr.get_all()
        except Exception as exc:
            if self._stats_label is not None:
                self._stats_label.setText("—")
            self._show_error_state(str(exc))
            self._hook("refresh_list", False, str(exc))
            return

        self._update_stats(all_infos)
        infos = [i for i in all_infos if self._match(i)]
        if not all_infos:
            self._show_empty_state(
                "暂无扩展包", "点击「导入扩展包」开始安装", show_import=True)
            return
        if not infos:
            self._show_empty_state(
                "没有匹配的扩展包", "试试更换关键词或筛选条件", show_clear=True)
            return

        for info in infos:
            self._card_layout.addWidget(self._create_card(info))
        self._card_layout.addStretch()
        self._hook("refresh_list", True, f"shown={len(infos)}")

    def _clear_cards(self):
        while self._card_layout.count() > 0:
            item = self._card_layout.takeAt(0)
            widget = item.widget() if item else None
            if widget is not None:
                # 先移出布局并隐藏，避免同帧内旧卡片与新卡片叠加
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _match(self, info) -> bool:
        keyword = self._search_edit.text().strip().lower() \
            if self._search_edit else ""
        if keyword and keyword not in f"{info.name} {info.author}".lower():
            return False
        mode = self._filter_combo.current_index() if self._filter_combo else 0
        if mode == 1:
            return bool(info.enabled)
        if mode == 2:
            return not info.enabled
        if mode == 3:
            return bool(info.enabled) and not info.effective
        return True

    def _update_stats(self, infos: list):
        if self._stats_label is None:
            return
        enabled = sum(1 for i in infos if i.enabled)
        files = sum(i.override_count for i in infos)
        self._stats_label.setText(
            f"共 {len(infos)} 个扩展包 · {enabled} 个已启用 · 覆盖 {files} 个文件")

    # ── 卡片 ─────────────────────────────────────────────

    def _create_card(self, info) -> QWidget:
        card = CardWidget()
        card.setObjectName("extCard")
        card.setBorderRadius(12)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        icon_label = QLabel(card)
        icon_label.setFixedSize(22, 22)
        icon_label.setStyleSheet("background: transparent;")
        icon = load_common_icon("extension.svg", 20)
        if icon is not None and not icon.isNull():
            icon_label.setPixmap(icon.pixmap(20, 20))
        top.addWidget(icon_label)
        top.addWidget(_label(info.name, card, tc("text"), 12, bold=True))
        top.addWidget(_chip(f"v{info.version}", card, "accent"))
        top.addStretch()

        status_text, status_color = self._status_of(info)
        top.addWidget(_label(status_text, card, status_color, 9))

        switch = SwitchButton(card)
        switch.setOnText("")
        switch.setOffText("")
        switch.setFixedWidth(44)
        switch.setChecked(bool(info.enabled))
        switch.checkedChanged.connect(
            lambda checked, eid=info.ext_id:
            self._on_switch_toggled(eid, checked))
        top.addWidget(switch)

        more_btn = _icon_button(card, "more.svg", 16, 28, "更多操作")
        more_btn.clicked.connect(lambda: self._show_more_menu(info, more_btn))
        top.addWidget(more_btn)
        lay.addLayout(top)

        meta = (f"{info.author or '未知作者'}    ·    "
                f"覆盖 {info.override_count} 个文件")
        lay.addWidget(_label(meta, card, tc("muted"), 9))

        if info.description:
            lay.addWidget(
                _label(info.description, card, tc("subtext"), 10, wrap=True))

        deps = self._ext_mgr.describe_dependencies(info.ext_id)
        if deps:
            dep_row = QHBoxLayout()
            dep_row.setSpacing(6)
            dep_row.addWidget(_label("依赖", card, tc("muted"), 9))
            for dep in deps[:6]:
                tone = {"ok": "normal", "disabled": "warning",
                        "missing": "danger"}.get(dep["state"], "normal")
                dep_row.addWidget(_chip(dep["name"], card, tone))
            if len(deps) > 6:
                dep_row.addWidget(_chip(f"+{len(deps) - 6}", card))
            dep_row.addStretch()
            lay.addLayout(dep_row)

        if not info.enabled:
            lay.addWidget(_label(
                "已禁用 · 重启后将不再加载", card, tc("accent_yellow"), 9))
        elif not info.effective:
            lay.addWidget(_label(
                f"启动时被跳过：{info.skip_reason}", card,
                tc("accent_red"), 9, wrap=True))
        return card

    def _status_of(self, info):
        if not info.enabled:
            return "已禁用", tc("muted")
        if not info.effective:
            return "启动被跳过", tc("accent_red")
        return "已启用", tc("accent_green")

    # ── 空态 / 错误态 ─────────────────────────────────────

    def _state_box(self, title: str, hint: str, color: str) -> tuple:
        box = QFrame()
        box.setObjectName("extStateBox")
        box.setStyleSheet(
            "#extStateBox {"
            f"  background-color: {tc('surface')};"
            f"  border: 1px dashed {tc('overlay')};"
            "  border-radius: 10px;"
            "}"
        )
        lay = QVBoxLayout(box)
        lay.setContentsMargins(24, 32, 24, 32)
        lay.setSpacing(10)

        title_label = _label(title, box, color, 12, bold=True)
        title_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(title_label)

        # 换行标签必须占满整行宽度，否则高度按单行计算导致文字重叠
        hint_label = _label(hint, box, tc("muted"), 9, wrap=True)
        hint_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint_label)
        return box, lay

    def _show_empty_state(self, title: str, hint: str,
                          show_import: bool = False,
                          show_clear: bool = False):
        box, lay = self._state_box(title, hint, tc("text"))
        if show_import:
            btn = _state_button(box, "导入扩展包", self._on_install_extension)
            lay.addWidget(btn, 0, Qt.AlignHCenter)
        if show_clear:
            btn = _state_button(box, "清除筛选", self._clear_filters)
            lay.addWidget(btn, 0, Qt.AlignHCenter)
        self._card_layout.addWidget(box)
        self._card_layout.addStretch()

    def _show_error_state(self, message: str):
        box, lay = self._state_box("无法读取扩展包列表", message, tc("accent_red"))
        retry = _state_button(box, "重试", self.refresh_list)
        lay.addWidget(retry, 0, Qt.AlignHCenter)
        self._card_layout.addWidget(box)
        self._card_layout.addStretch()

    def _clear_filters(self):
        # 屏蔽搜索框信号，避免清空时触发一次全量重建
        if self._search_edit:
            self._search_edit.blockSignals(True)
            self._search_edit.setText("")
            self._search_edit.blockSignals(False)
        if self._filter_combo:
            self._filter_combo.set_current_index(0)
        self.refresh_list()

    # ── 更多菜单 / 详情 ───────────────────────────────────

    def _show_more_menu(self, info, anchor):
        menu = _MoreMenu(anchor, [
            ("查看详情", "about.svg", tc("text"),
             lambda: self._show_detail(info), False),
            ("-", "", "", None, False),
            ("卸载扩展包…", "trash.svg", tc("accent_red"),
             lambda: self._on_uninstall(info), True),
        ])
        # 持有引用，避免 Python 包装器提前回收导致菜单闪退
        self._more_menu = menu
        menu.show()

    def _show_detail(self, info):
        from .detail_dialog import ExtDetailDialog
        deps = self._ext_mgr.describe_dependencies(info.ext_id)
        dlg = ExtDetailDialog(self._mw, info, deps)
        dlg.exec_()
        self._hook("show_detail", True, info.ext_id)

    # ── 启用 / 禁用 ───────────────────────────────────────

    def _on_switch_toggled(self, ext_id: str, checked: bool):
        info = self._ext_mgr.get(ext_id)
        if info is None:
            return
        if checked:
            check = self._ext_mgr.check_enable(ext_id)
            if not check.get("ok"):
                self._show_conflict_dialog(info, check)
                self.refresh_list()
                return
            self._ext_mgr.set_enabled(ext_id, True)
            self._info_bar("success", "已启用",
                           f"「{info.name}」将在重启后生效")
        else:
            plan = self._ext_mgr.check_disable(ext_id)
            dependents = plan.get("dependents", [])
            if dependents:
                from PyQt5.QtWidgets import QDialog
                from .dep_graph_dialog import DepGraphDialog
                labels = {ext_id: info.name}
                for dep in dependents:
                    labels[dep["id"]] = dep["name"]
                dlg = DepGraphDialog(
                    self._mw, plan["levels"], plan["edges"], labels, ext_id)
                if dlg.exec_() != QDialog.Accepted:
                    self.refresh_list()
                    return
                closed = self._ext_mgr.set_enabled(
                    ext_id, False, cascade=True)
                self._info_bar("warning", "已关闭",
                               f"共关闭 {len(closed)} 个扩展包，重启后生效")
            else:
                self._ext_mgr.set_enabled(ext_id, False)
                self._info_bar("success", "已禁用",
                               f"「{info.name}」将在重启后生效")
        self.refresh_list()
        self._hook("toggle_extension", True, f"{ext_id}={checked}")

    def _show_conflict_dialog(self, info, check: dict):
        """启用被拒绝时展示冲突详情。"""
        from components.dialogs.popup_dialog import CustomDialog

        other_id = check.get("conflict_with", "")
        other = self._ext_mgr.get(other_id) if other_id else None
        other_name = other.name if other else other_id
        targets = check.get("targets", [])
        if targets:
            lines = "\n".join(f"  •  {t}" for t in targets)
            message = (
                f"与已启用的「{other_name}」覆盖同一本体文件：\n\n"
                f"{lines}\n\n"
                f"请先禁用「{other_name}」后再启用「{info.name}」。")
        else:
            message = check.get("reason", "无法启用该扩展包")
        CustomDialog.warning(self._mw, "无法启用", message)

    # ── 卸载 ─────────────────────────────────────────────

    def _on_uninstall(self, info):
        from .uninstall_dialog import UninstallDialog
        plan = self._ext_mgr.check_disable(info.ext_id)
        dlg = UninstallDialog(
            self._mw, info.name, plan.get("dependents", []),
            info.override_count)
        dlg.exec_()
        if not dlg.get_result().get("confirmed"):
            return

        result = self._ext_mgr.delete_extension(
            info.ext_id, cascade=True, return_details=True)
        if not result.get("success"):
            self._info_bar("error", "卸载失败",
                           result.get("error", "未知错误"))
            self._hook("uninstall_extension", False,
                       result.get("error", ""))
            return

        disabled = result.get("disabled", [])
        if disabled:
            content = (f"已卸载「{info.name}」，同时停用 "
                       f"{len(disabled)} 个扩展包（重启后生效）")
        else:
            content = f"已卸载「{info.name}」（重启后生效）"
        self._info_bar("success", "卸载成功", content)
        self.refresh_list()
        self._hook("uninstall_extension", True,
                   f"{info.ext_id},disabled={len(disabled)}")

    # ── 安装 / 目录 / 返回 ────────────────────────────────

    def _on_install_extension(self):
        from PyQt5.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self._page.parent() if self._page else None,
            "选择扩展包文件", "",
            "扩展包文件 (*.sep);;所有文件 (*.*)")
        if not file_path:
            return

        result = self._ext_mgr.install_extension(file_path)
        if not result.get("success"):
            self._info_bar("error", "安装失败",
                           result.get("error", "未知错误"))
            self._hook("install_extension", False,
                       result.get("error", ""))
            return
        self.refresh_list()
        if result.get("enabled") is False:
            blocked = result.get("blocked_reason", "")
            self._info_bar("warning", "已安装但未启用", blocked)
        else:
            self._info_bar("success", "安装成功", "扩展包将在重启后生效")
        self._hook("install_extension", True)

    def _on_open_folder(self):
        """打开扩展包文件夹。"""
        self._ext_mgr.open_extension_folder()
        self._hook("open_folder")

    def _on_back(self):
        """返回欢迎页。"""
        if self._mw and hasattr(self._mw, "centre_stack"):
            self._mw.centre_stack.setCurrentIndex(0)
        self._hook("back")

    # ── 反馈 / 监视 ───────────────────────────────────────

    def _info_bar(self, level: str, title: str, content: str):
        """右上角 InfoBar；失败回退状态栏。"""
        try:
            kwargs = dict(
                orient=Qt.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=4000, parent=self._mw)
            if level == "error":
                InfoBar.error(title, content, **kwargs)
            elif level == "warning":
                InfoBar.warning(title, content, **kwargs)
            else:
                InfoBar.success(title, content, **kwargs)
            return
        except Exception:
            pass
        if self._mw and hasattr(self._mw, "_update_status"):
            self._mw._update_status(f"{title}：{content}")

    def _hook(self, name: str, success: bool = True, detail: str = ""):
        """功能监视钩子（异常不阻断主流程）。"""
        try:
            from workers.diagnostics.debug_console.debug_monitor_manager import (
                DebugMonitorManager,
            )
            mgr = DebugMonitorManager.instance()
            if mgr.is_monitor_enabled("function_watch"):
                mgr.log_function_call(
                    "extension_manager.panel", name, success, result=detail)
        except Exception:
            pass

