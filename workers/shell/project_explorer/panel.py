# -*- coding: utf-8 -*-
"""项目浏览器面板的两个附属控件：标题/搜索工具条与状态页。

- ``ExplorerHeader``：设计稿第 1 节的 32px 标题行 + 30px 搜索行。
  三个图标按钮（显示全部文件 / 刷新 / 更多菜单）与搜索框都在这里，树控件不参与。
- ``ExplorerStatusPage``：无项目、搜索无结果两种空状态（设计稿第 3 节）。

图标一律走 ``load_common_icon``（SVG 主题化渲染），不使用 emoji。
按钮宽高按 ``button_auto_size`` 的实测文本反推，不写死像素。
"""

from __future__ import annotations

from PyQt5.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from components.resources.icon_loader import load_common_icon
from components.theme.placeholder_color import apply_placeholder_color
from components.widgets.button_auto_size import set_fixed_size_by_text

ICON_BTN = 24
HEADER_H = 32
#: 搜索行最小高度；真实高度按输入框实测 minimumSizeHint 反推（禁止写死）
SEARCH_H = 30
#: 搜索框与行之间的上下留白
SEARCH_PAD_V = 3


def _icon_button(svg_name: str, tooltip: str, parent=None) -> QPushButton:
    """24×24 纯图标按钮；SVG 缺失时退回文字，避免出现空按钮。"""
    btn = QPushButton(parent)
    btn.setObjectName("peIconBtn")
    btn.setToolTip(tooltip)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setFixedSize(ICON_BTN, ICON_BTN)
    icon = load_common_icon(svg_name)
    if icon is not None:
        btn.setIcon(icon)
    else:
        btn.setText(tooltip[:1])
    return btn


class ExplorerHeader(QWidget):
    """标题行 + 搜索行。"""

    search_changed = pyqtSignal(str)
    refresh_clicked = pyqtSignal()
    show_all_toggled = pyqtSignal(bool)
    collapse_all_clicked = pyqtSignal()
    reveal_project_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("peHeader")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── 标题行 32px ──
        title_row = QWidget()
        title_row.setObjectName("peTitleRow")
        title_row.setFixedHeight(HEADER_H)
        row = QHBoxLayout(title_row)
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(4)

        title = QLabel("项目浏览器")
        title.setObjectName("treeTitle")
        row.addWidget(title)
        row.addStretch(1)

        self.btn_show_all = _icon_button("eye.svg", "显示全部文件（含 .git 等隐藏项）")
        self.btn_show_all.setCheckable(True)
        self.btn_show_all.toggled.connect(self.show_all_toggled.emit)
        row.addWidget(self.btn_show_all)

        self.btn_refresh = _icon_button("refresh.svg", "刷新项目树")
        self.btn_refresh.clicked.connect(self.refresh_clicked.emit)
        row.addWidget(self.btn_refresh)

        self.btn_more = _icon_button("more.svg", "更多操作")
        self.btn_more.clicked.connect(self._show_menu)
        row.addWidget(self.btn_more)

        # ── 搜索行 ──
        search_row = QWidget()
        search_row.setObjectName("peSearchRow")
        self._search_row = search_row
        srow = QHBoxLayout(search_row)
        srow.setContentsMargins(8, SEARCH_PAD_V, 8, SEARCH_PAD_V)
        srow.setSpacing(0)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("peSearch")
        self.search_input.setPlaceholderText("搜索辩论或文件")
        self.search_input.setClearButtonEnabled(True)
        apply_placeholder_color(self.search_input)
        search_icon = load_common_icon("search.svg")
        if search_icon is not None:
            self.search_input.addAction(search_icon, QLineEdit.LeadingPosition)
        self.search_input.textChanged.connect(self.search_changed.emit)
        srow.addWidget(self.search_input)

        outer.addWidget(title_row)
        outer.addWidget(search_row)

        # 行高按实测反推：QSS 字号/内边距在 polish 后才生效，立即算一次 + 事件循环后再算一次
        self._sync_search_row_height()
        QTimer.singleShot(0, self._sync_search_row_height)

    def _sync_search_row_height(self) -> None:
        """让搜索行高度适配输入框的实测最小高度。

        背景：``main.qss`` 全局 ``QLineEdit { padding: 6px 4px }`` 会把上下内边距带进来，
        输入框 minimumSizeHint 实测 38px；行高若写死 30px，底部会被裁掉（历史 bug）。
        """
        need = self.search_input.minimumSizeHint().height()
        if need <= 0:
            return
        if self.search_input.height() != need:
            self.search_input.setFixedHeight(need)
        row_h = max(SEARCH_H, need + SEARCH_PAD_V * 2)
        if self._search_row.height() != row_h:
            self._search_row.setFixedHeight(row_h)
        self.updateGeometry()

    # ---- 对外 ----

    def focus_search(self) -> None:
        self.search_input.setFocus(Qt.ShortcutFocusReason)
        self.search_input.selectAll()

    def clear_search(self) -> None:
        if self.search_input.text():
            self.search_input.clear()

    def search_text(self) -> str:
        return self.search_input.text().strip()

    def set_show_all(self, checked: bool) -> None:
        """程序化同步「显示全部文件」的勾选态，不重复发信号。"""
        blocked = self.btn_show_all.blockSignals(True)
        self.btn_show_all.setChecked(bool(checked))
        self.btn_show_all.blockSignals(blocked)

    # ---- 更多菜单 ----

    def _show_menu(self) -> None:
        menu = QMenu(self)
        menu.setObjectName("treeContextMenu")
        action_collapse = menu.addAction("折叠全部")
        action_collapse.triggered.connect(self.collapse_all_clicked.emit)
        action_reveal = menu.addAction("在资源管理器中打开项目")
        action_reveal.triggered.connect(self.reveal_project_clicked.emit)
        menu.addSeparator()
        action_refresh = menu.addAction("刷新")
        action_refresh.triggered.connect(self.refresh_clicked.emit)
        pos: QPoint = self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height()))
        menu.exec_(pos)


class ExplorerStatusPage(QWidget):
    """空状态 / 搜索无结果；也用于「未打开项目」引导。"""

    open_project_requested = pyqtSignal()
    new_project_requested = pyqtSignal()
    clear_filter_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("peStatusPage")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(0)
        layout.addStretch(1)

        self._icon = QLabel()
        self._icon.setObjectName("peStatusIcon")
        self._icon.setAlignment(Qt.AlignCenter)
        self._icon.setFixedHeight(32)
        layout.addWidget(self._icon)

        self._title = QLabel()
        self._title.setObjectName("peStatusTitle")
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setWordWrap(True)
        self._title.setContentsMargins(0, 16, 0, 0)
        layout.addWidget(self._title)

        self._desc = QLabel()
        self._desc.setObjectName("peStatusDesc")
        self._desc.setAlignment(Qt.AlignCenter)
        self._desc.setWordWrap(True)
        self._desc.setMinimumHeight(18)
        self._desc.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(self._desc)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 22, 0, 0)
        button_row.setSpacing(8)
        button_row.addStretch(1)

        self.btn_primary = QPushButton("打开项目", self)
        self.btn_primary.setObjectName("pePrimaryBtn")
        self.btn_primary.setCursor(Qt.PointingHandCursor)
        set_fixed_size_by_text(self.btn_primary, "打开项目", min_w=120, min_h=32)
        self.btn_primary.clicked.connect(self.open_project_requested.emit)
        button_row.addWidget(self.btn_primary)

        self.btn_secondary = QPushButton("新建项目", self)
        self.btn_secondary.setObjectName("peSecondaryBtn")
        self.btn_secondary.setCursor(Qt.PointingHandCursor)
        set_fixed_size_by_text(self.btn_secondary, "新建项目", min_w=120, min_h=32)
        self.btn_secondary.clicked.connect(self.new_project_requested.emit)
        button_row.addWidget(self.btn_secondary)

        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.addStretch(1)

    # ---- 三种状态 ----

    def show_no_project(self) -> None:
        self._set_icon("folder.svg")
        self._title.setText("还没有打开项目")
        self._desc.setText("打开项目后，这里会按辩论分组显示所有文件")
        self._bind_primary(self.open_project_requested, "打开项目")
        self.btn_secondary.setText("新建项目")
        set_fixed_size_by_text(self.btn_secondary, "新建项目", min_w=120, min_h=32)
        self.btn_secondary.show()

    def show_no_result(self, keyword: str) -> None:
        self._set_icon("filter.svg")
        self._title.setText(f"没有匹配「{keyword}」的辩论或文件")
        self._desc.setText("可以换个关键词，或清除筛选查看全部")
        self._bind_primary(self.clear_filter_requested, "清除筛选")
        self.btn_secondary.hide()

    def show_hint(self, title: str, desc: str = "") -> None:
        self._set_icon("info.svg")
        self._title.setText(title)
        self._desc.setText(desc)
        self._bind_primary(self.clear_filter_requested, "刷新")
        self.btn_secondary.hide()

    # ---- 内部 ----

    def _set_icon(self, svg_name: str) -> None:
        icon = load_common_icon(svg_name, size=32)
        if icon is None:
            self._icon.clear()
            return
        self._icon.setPixmap(icon.pixmap(32, 32))

    def _bind_primary(self, signal, text: str) -> None:
        try:
            self.btn_primary.clicked.disconnect()
        except TypeError:
            pass
        self.btn_primary.setText(text)
        set_fixed_size_by_text(self.btn_primary, text, min_w=120, min_h=32)
        self.btn_primary.clicked.connect(signal.emit)
