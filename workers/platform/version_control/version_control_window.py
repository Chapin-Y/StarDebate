"""版本管理窗口 — 时间线为主 + 可收起详情侧栏

布局（对应 UI 设计稿 v2）：
  TitleBar(42) — 图标 + 标题 + 最小化/最大化/关闭
  工具条(56)   — 当前项目 / 分支 / 版本数 / 刷新 / 拉取 / 推送 / 远程设置
  主体         — 左：提交行 + 版本时间线；右：可收起详情/diff
  状态栏(32)   — 最近自动存档 / 保留数 / 未推送数 / 打开项目文件夹

远程仓库配置在「设置 → 远程仓库」页面（工具条齿轮按钮跳转）。
"""
import os
import re
import time

from PyQt5.QtCore import QEvent, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import (
    QColor, QDesktopServices, QFont, QIcon, QTextCharFormat,
)
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QListView, QMenu, QAction, QPushButton, QScrollArea, QSizePolicy,
    QSplitter,
    QStackedWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from components.dialogs.popup_dialog import CustomDialog
from components.graphics.svg_renderer import SvgRenderer
from components.resources.icon_loader import load_common_icon, common_icon_path
from components.resources.res_path import resolve_resource
from components.theme.placeholder_color import apply_placeholder_color
from components.theme.theme_colors import tc
from components.widgets.shadow_container import ShadowContainer
from components.widgets.star_button import StarButton
from components.widgets.title_bar import TitleBar

from . import vcs_engine

# 时间线条目类型
_ROLE_KIND = Qt.UserRole          # "commit" | "checkpoint"
_ROLE_ID = Qt.UserRole + 1        # sha 或 checkpoint_id
_ROLE_META = Qt.UserRole + 2      # dict: message/time/vnum 等


def _load_qss() -> str:
    """加载 version_control.qss 模板并用 tc() 替换 @key@ 占位符。"""
    try:
        path = resolve_resource("style/qss_templates/version_control.qss")
    except Exception:
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))))),
            "style", "qss_templates", "version_control.qss")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""

    def _sub(match: re.Match) -> str:
        try:
            return tc(match.group(1))
        except Exception:
            return "#888888"

    return re.sub(r"@([a-zA-Z_][a-zA-Z0-9_]*)@", _sub, text)


def _fmt_time(t: float) -> str:
    """时间显示：1 小时内用相对时间，当天/昨天用中文前缀，更早用月-日。"""
    try:
        delta = max(0.0, time.time() - float(t))
        then = time.localtime(t)
        now = time.localtime()
    except Exception:
        return "?"
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    try:
        same_day = (then.tm_year, then.tm_yday) == (now.tm_year, now.tm_yday)
        yesterday = (then.tm_year, then.tm_yday) == (
            now.tm_year, now.tm_yday - 1)
    except Exception:
        same_day = yesterday = False
    clock = time.strftime("%H:%M", then)
    if same_day:
        return f"今天 {clock}"
    if yesterday:
        return f"昨天 {clock}"
    return time.strftime("%m-%d %H:%M", then)


def _fmt_full_time(t: float) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    except Exception:
        return "?"


def _fmt_clock(t: float) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(t))
    except Exception:
        return "--:--"


class _ElidedLabel(QLabel):
    """按当前宽度自动省略的 QLabel；完整文本放在 tooltip。"""

    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(text, parent)
        self._full_text = text
        self._elide_mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(text)
        self._update_elided()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._update_elided()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elided()

    def _update_elided(self):
        width = max(0, self.width() - 2)
        if width <= 0:
            return
        text = getattr(self, "_full_text", "")
        mode = getattr(self, "_elide_mode", Qt.ElideRight)
        elided = self.fontMetrics().elidedText(text, mode, width)
        if self.text() != elided:
            QLabel.setText(self, elided)


class VersionControlWindow(QDialog):
    """版本管理窗口。manager 持有并调用 refresh_all / set_remote_status。"""

    closed = pyqtSignal()

    def __init__(self, parent, manager):
        # 独立顶层窗口：不把主窗口设为 Qt parent，避免 owned window 永远
        # 浮在主界面之上；主窗口仅保留在 manager._mw / self._mw 作为数据引用。
        super().__init__(None)
        self._mgr = manager
        self._mw = getattr(manager, "_mw", None)
        self._project_dir: str | None = None
        self._commits: list[dict] = []
        self._checkpoints: list[dict] = []
        self._ahead = 0
        self._current_entry: tuple[str, str] | None = None
        self._busy = False

        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint
            | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setObjectName("vcsWindow")
        self.setModal(False)
        self.resize(1030, 710)      # 1000×680 内容 + 15px 阴影边距
        self.setMinimumSize(790, 590)

        self._build_ui()
        self.setStyleSheet(_load_qss())

    # ═══════════════════════════════════════════════════════════
    # UI 构建
    # ═══════════════════════════════════════════════════════════
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._shadow = ShadowContainer(self)
        root.addWidget(self._shadow)
        content = self._shadow.get_content()
        content.setAttribute(Qt.WA_StyledBackground, True)

        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ── 标题栏 ─────────────────────────────────────────────
        icon_path = common_icon_path("version.svg")
        self._title_bar = TitleBar(
            self, title="版本管理", icon="◈",
            icon_path=icon_path if os.path.isfile(icon_path) else "")
        tb_title = QLabel("版本管理")
        tb_title.setObjectName("vcsTitleBarText")
        self._title_bar.get_menu_section().addWidget(tb_title)
        icon_label = getattr(self._title_bar, "_icon_label", None)
        if icon_label is not None:
            icon_label.setFixedSize(22, 22)
            icon_label.setObjectName("vcsTitleIcon")
        lay.addWidget(self._title_bar)

        # ── 工具条 ─────────────────────────────────────────────
        self._toolbar = QFrame()
        self._toolbar.setObjectName("vcsToolbar")
        self._toolbar.setFixedHeight(56)
        tlay = QHBoxLayout(self._toolbar)
        tlay.setContentsMargins(16, 0, 16, 0)
        tlay.setSpacing(8)

        self._project_label = QLabel("当前项目")
        self._project_label.setObjectName("vcsToolbarLabel")
        tlay.addWidget(self._project_label, 0, Qt.AlignVCenter)

        self._project_name = QLabel("—")
        self._project_name.setObjectName("vcsToolbarProject")
        tlay.addWidget(self._project_name, 0, Qt.AlignVCenter)

        self._branch_icon_label = None
        self._branch_pill = self._make_branch_pill()
        tlay.addWidget(self._branch_pill, 0, Qt.AlignVCenter)

        self._meta_sep = QLabel("·")
        self._meta_sep.setObjectName("vcsToolbarMeta")
        tlay.addWidget(self._meta_sep, 0, Qt.AlignVCenter)

        self._meta_label = QLabel("")
        self._meta_label.setObjectName("vcsToolbarMeta")
        tlay.addWidget(self._meta_label, 0, Qt.AlignVCenter)

        self._unbound_widget = QWidget()
        ulay = QHBoxLayout(self._unbound_widget)
        ulay.setContentsMargins(4, 0, 0, 0)
        ulay.setSpacing(4)
        unbound_label = QLabel("未绑定远程")
        unbound_label.setObjectName("vcsUnboundLabel")
        ulay.addWidget(unbound_label)
        self._go_settings_link = QPushButton("前往设置")
        self._go_settings_link.setObjectName("vcsLinkBtn")
        self._go_settings_link.setCursor(Qt.PointingHandCursor)
        self._go_settings_link.clicked.connect(self._on_open_remote_settings)
        ulay.addWidget(self._go_settings_link)
        tlay.addWidget(self._unbound_widget, 0, Qt.AlignVCenter)

        tlay.addStretch(1)

        self._refresh_btn = self._make_icon_button("refresh.svg", "刷新")
        self._refresh_btn.clicked.connect(self.refresh_all)
        tlay.addWidget(self._refresh_btn)

        self._pull_btn = self._make_text_icon_button(
            "pull.svg", "拉取", "vcsToolbarBtn", icon_color="text")
        self._pull_btn.clicked.connect(self._on_pull)
        tlay.addWidget(self._pull_btn)

        self._push_btn = self._make_text_icon_button(
            "push.svg", "推送", "vcsToolbarBtnPrimary", icon_color="white")
        self._push_btn.clicked.connect(self._on_push)
        tlay.addWidget(self._push_btn)

        self._settings_btn = self._make_icon_button("wrench.svg", "远程设置")
        self._settings_btn.clicked.connect(self._on_open_remote_settings)
        tlay.addWidget(self._settings_btn)

        lay.addWidget(self._toolbar)

        # ── 主体 Stack（正常 / 空状态）──────────────────────────
        self._body_stack = QStackedWidget()
        self._body = self._build_body()
        self._empty_widget = self._build_empty_state()
        self._body_stack.addWidget(self._body)
        self._body_stack.addWidget(self._empty_widget)
        lay.addWidget(self._body_stack, 1)

        # ── 状态栏 ─────────────────────────────────────────────
        self._status_bar = QFrame()
        self._status_bar.setObjectName("vcsStatusBar")
        self._status_bar.setFixedHeight(32)
        slay = QHBoxLayout(self._status_bar)
        slay.setContentsMargins(16, 0, 16, 0)
        slay.setSpacing(8)

        self._status_dot = QLabel("●")
        self._status_dot.setObjectName("vcsStatusDot")
        slay.addWidget(self._status_dot)

        self._status_clock = QLabel()
        self._status_clock.setObjectName("vcsStatusClock")
        clock_icon = self._colored_icon("clock.svg", 14, "subtext")
        if not clock_icon.isNull():
            self._status_clock.setPixmap(clock_icon.pixmap(14, 14))
        slay.addWidget(self._status_clock)

        self._status_text = QLabel("打开项目后显示版本状态")
        self._status_text.setObjectName("vcsStatusText")
        slay.addWidget(self._status_text)
        slay.addStretch(1)

        self._open_folder_btn = QPushButton("打开项目文件夹")
        self._open_folder_btn.setObjectName("vcsLinkBtn")
        self._open_folder_btn.setCursor(Qt.PointingHandCursor)
        self._open_folder_btn.clicked.connect(self._on_open_folder)
        slay.addWidget(self._open_folder_btn)

        lay.addWidget(self._status_bar)
        self._empty_widget.hide()

    def _make_branch_pill(self) -> QFrame:
        pill = QFrame()
        pill.setObjectName("vcsBranchPill")
        pill.setFixedHeight(28)
        pill.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        pl = QHBoxLayout(pill)
        pl.setContentsMargins(9, 0, 10, 0)
        pl.setSpacing(5)
        icon = self._colored_icon("version.svg", 14, "subtext")
        if not icon.isNull():
            icon_label = QLabel()
            icon_label.setPixmap(icon.pixmap(14, 14))
            icon_label.setObjectName("vcsBranchIcon")
            self._branch_icon_label = icon_label
            pl.addWidget(icon_label)
        text = QLabel("master")
        text.setObjectName("vcsBranchText")
        pl.addWidget(text)
        return pill

    def _make_icon_button(self, icon_name: str, tooltip: str) -> QToolButton:
        btn = QToolButton()
        btn.setObjectName("vcsIconBtn")
        btn.setToolTip(tooltip)
        btn.setFixedSize(32, 32)
        icon = load_common_icon(icon_name, 16)
        if icon is not None:
            btn.setIcon(icon)
            btn.setIconSize(QSize(16, 16))
        return btn

    @staticmethod
    def _colored_icon(icon_name: str, size: int, color_key: str) -> QIcon:
        """按指定主题色渲染 SVG；失败时回退到默认主题色图标。"""
        path = common_icon_path(icon_name)
        try:
            # SvgRenderer 的 color 只接受 QColor/hex；传 "text" 会被解析成黑色
            pixmap = SvgRenderer.render(
                path, size, mode="mono", color=tc(color_key))
            if not pixmap.isNull():
                return QIcon(pixmap)
        except Exception:
            pass
        return load_common_icon(icon_name, size) or QIcon()

    def _make_text_icon_button(self, icon_name: str, text: str,
                               object_name: str,
                               icon_color: str = "text") -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName(object_name)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(32)
        btn.setMinimumWidth(76)
        icon = self._colored_icon(icon_name, 16, icon_color)
        if not icon.isNull():
            btn.setIcon(icon)
            btn.setIconSize(QSize(16, 16))
        return btn

    def _build_body(self) -> QWidget:
        body = QWidget()
        blay = QHBoxLayout(body)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.setSpacing(0)

        self._splitter = QSplitter(Qt.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(1)
        self._splitter.setStretchFactor(0, 3)
        self._splitter.setStretchFactor(1, 2)

        self._splitter.addWidget(self._build_timeline_panel())
        self._splitter.addWidget(self._build_detail_panel())
        self._splitter.setSizes([600, 400])

        blay.addWidget(self._splitter, 1)

        self._collapsed_strip = QPushButton("‹\n版\n本\n详\n情")
        self._collapsed_strip.setObjectName("vcsCollapsedStrip")
        self._collapsed_strip.setFixedWidth(32)
        self._collapsed_strip.setCursor(Qt.PointingHandCursor)
        self._collapsed_strip.setToolTip("展开版本详情")
        self._collapsed_strip.clicked.connect(self._expand_detail)
        self._collapsed_strip.hide()
        blay.addWidget(self._collapsed_strip)
        return body

    def _build_timeline_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("vcsTimelinePanel")
        panel.setMinimumWidth(420)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QFrame()
        head.setObjectName("vcsTimelineHead")
        head.setFixedHeight(46)
        hlay = QHBoxLayout(head)
        hlay.setContentsMargins(16, 0, 12, 0)
        hlay.setSpacing(6)

        title = QLabel("版本时间线")
        title.setObjectName("vcsSectionTitle")
        hlay.addWidget(title)
        hlay.addStretch(1)

        self._filter_combo = QComboBox()
        self._filter_combo.setObjectName("vcsFilterCombo")
        self._filter_combo.setFixedHeight(28)
        self._filter_combo.addItem("全部", "all")
        self._filter_combo.addItem("里程碑", "commit")
        self._filter_combo.addItem("自动存档", "checkpoint")
        self._filter_combo.currentIndexChanged.connect(
            self._on_filter_changed)
        hlay.addWidget(self._filter_combo)

        self._search_input = QLineEdit()
        self._search_input.setObjectName("vcsSearchInput")
        self._search_input.setPlaceholderText("搜索说明 / 版本号")
        self._search_input.setFixedSize(150, 28)
        apply_placeholder_color(self._search_input)
        self._search_input.textChanged.connect(self._on_filter_changed)
        hlay.addWidget(self._search_input)
        lay.addWidget(head)

        commit_row = QWidget()
        crlay = QHBoxLayout(commit_row)
        crlay.setContentsMargins(16, 0, 16, 12)
        crlay.setSpacing(8)
        self._commit_input = QLineEdit()
        self._commit_input.setObjectName("vcsCommitInput")
        self._commit_input.setPlaceholderText("提交说明：例如「二辩稿定稿」")
        self._commit_input.setFixedHeight(34)
        apply_placeholder_color(self._commit_input)
        self._commit_input.returnPressed.connect(self._on_commit)
        crlay.addWidget(self._commit_input, 1)

        self._commit_btn = StarButton(
            "提交此版本", parent=commit_row, auto_size=True,
            accent=tc("accent_blue"))
        self._commit_btn.setObjectName("vcsPrimaryBtn")
        self._commit_btn.setMinimumWidth(112)
        self._commit_btn.setFixedHeight(34)
        self._commit_btn.clicked.connect(self._on_commit)
        crlay.addWidget(self._commit_btn)
        lay.addWidget(commit_row)

        self._timeline_stack = QStackedWidget()
        self._timeline = QListWidget()
        self._timeline.setObjectName("vcsTimeline")
        self._timeline.setSelectionMode(QAbstractItemView.SingleSelection)
        self._timeline.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._timeline.setResizeMode(QListView.Adjust)
        self._timeline.setVerticalScrollMode(
            QAbstractItemView.ScrollPerPixel)
        self._timeline.itemSelectionChanged.connect(self._on_select_entry)
        self._timeline.setContextMenuPolicy(Qt.CustomContextMenu)
        self._timeline.customContextMenuRequested.connect(
            self._on_timeline_menu)
        self._timeline_stack.addWidget(self._timeline)

        self._timeline_empty = QLabel("还没有版本，先提交第一个里程碑")
        self._timeline_empty.setObjectName("vcsEmptyHint")
        self._timeline_empty.setAlignment(Qt.AlignCenter)
        self._timeline_stack.addWidget(self._timeline_empty)
        lay.addWidget(self._timeline_stack, 1)
        return panel

    def _build_detail_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("vcsDetailPanel")
        panel.setMinimumWidth(320)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QFrame()
        head.setObjectName("vcsDetailHead")
        head.setFixedHeight(46)
        hlay = QHBoxLayout(head)
        hlay.setContentsMargins(14, 0, 10, 0)
        hlay.setSpacing(6)
        title = QLabel("版本详情")
        title.setObjectName("vcsSectionTitle")
        hlay.addWidget(title)
        hlay.addStretch(1)
        self._collapse_btn = QPushButton("收起 ›")
        self._collapse_btn.setObjectName("vcsCollapseBtn")
        self._collapse_btn.setCursor(Qt.PointingHandCursor)
        self._collapse_btn.clicked.connect(self._collapse_detail)
        hlay.addWidget(self._collapse_btn)
        lay.addWidget(head)

        scroll = QScrollArea()
        scroll.setObjectName("vcsDetailScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content.setObjectName("vcsDetailContent")
        clay = QVBoxLayout(content)
        clay.setContentsMargins(16, 16, 16, 16)
        clay.setSpacing(10)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self._detail_dot = QLabel("●")
        self._detail_dot.setObjectName("vcsDetailDot")
        self._detail_dot.setFixedWidth(14)
        self._detail_dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        self._detail_dot.hide()
        title_row.addWidget(self._detail_dot, 0, Qt.AlignTop)
        self._detail_title = QLabel("选择一个版本查看详情")
        self._detail_title.setObjectName("vcsDetailTitle")
        self._detail_title.setWordWrap(True)
        title_row.addWidget(self._detail_title, 1)
        clay.addLayout(title_row)

        self._detail_meta = QLabel("")
        self._detail_meta.setObjectName("vcsDetailMeta")
        self._detail_meta.setWordWrap(True)
        clay.addWidget(self._detail_meta)

        self._file_section = QLabel("变更文件")
        self._file_section.setObjectName("vcsDetailSection")
        clay.addWidget(self._file_section)

        self._file_list = QListWidget()
        self._file_list.setObjectName("vcsFileList")
        self._file_list.setMinimumHeight(108)
        self._file_list.setMaximumHeight(168)
        self._file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._file_list.setResizeMode(QListView.Adjust)
        self._file_list.setVerticalScrollMode(
            QAbstractItemView.ScrollPerPixel)
        clay.addWidget(self._file_list)

        self._diff_section = QLabel("变更内容（只读）")
        self._diff_section.setObjectName("vcsDetailSection")
        clay.addWidget(self._diff_section)

        self._diff_view = QTextEdit()
        self._diff_view.setObjectName("vcsDiffView")
        self._diff_view.setReadOnly(True)
        self._diff_view.setFont(QFont("Consolas", 10))
        self._diff_view.setLineWrapMode(QTextEdit.NoWrap)
        self._diff_view.setMinimumHeight(180)
        self._diff_view.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Expanding)
        clay.addWidget(self._diff_view, 1)

        self._auto_note = QLabel("")
        self._auto_note.setObjectName("vcsAutoNote")
        self._auto_note.setWordWrap(True)
        self._auto_note.hide()
        clay.addWidget(self._auto_note)

        # 自动存档详情里 diff 视图被隐藏，布局中就没有能吸收剩余高度的项，
        # QVBoxLayout 会把多出来的高度均分给 Preferred 策略的 QLabel：
        # 标题/meta/分区标签被拉成等高的大块（蓝竖条被拉长、文字间距过大）。
        # 用一块只在「无 diff」时显示的撑板独占剩余高度。
        self._detail_spacer = QWidget()
        self._detail_spacer.setObjectName("vcsDetailSpacer")
        self._detail_spacer.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._detail_spacer.hide()
        clay.addWidget(self._detail_spacer, 1)

        scroll.setWidget(content)
        lay.addWidget(scroll, 1)

        footer = QFrame()
        footer.setObjectName("vcsDetailFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.setSpacing(8)
        flay.addStretch(1)
        self._restore_btn = StarButton(
            "恢复到此版本", parent=footer, auto_size=True,
            accent=tc("accent_blue"))
        self._restore_btn.setObjectName("vcsPrimaryBtn")
        self._restore_btn.setMinimumWidth(124)
        self._restore_btn.setFixedHeight(36)
        self._restore_btn.setEnabled(False)
        self._restore_btn.clicked.connect(self._on_restore)
        flay.addWidget(self._restore_btn)
        lay.addWidget(footer)
        return panel

    def _build_empty_state(self) -> QWidget:
        empty = QWidget()
        empty.setObjectName("vcsEmptyState")
        lay = QVBoxLayout(empty)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(10)
        lay.addStretch(1)

        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignCenter)
        self._empty_icon_label = icon_label
        icon = load_common_icon("version.svg", 56)
        if icon is not None:
            icon_label.setPixmap(icon.pixmap(56, 56))
        lay.addWidget(icon_label)

        title = QLabel("尚未打开辩论项目")
        title.setObjectName("vcsEmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)

        hint = QLabel("打开一个项目后，这里会显示版本时间线与自动存档")
        hint.setObjectName("vcsEmptyHint")
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)

        actions = QHBoxLayout()
        actions.addStretch(1)
        open_btn = StarButton(
            "打开项目", parent=empty, auto_size=True,
            accent=tc("accent_blue"))
        open_btn.setObjectName("vcsPrimaryBtn")
        open_btn.setMinimumWidth(100)
        open_btn.clicked.connect(self._on_open_project)
        actions.addWidget(open_btn)
        more_btn = QPushButton("了解更多")
        more_btn.setObjectName("vcsGhostBtn")
        more_btn.setCursor(Qt.PointingHandCursor)
        more_btn.clicked.connect(self._on_learn_more)
        actions.addWidget(more_btn)
        actions.addStretch(1)
        lay.addLayout(actions)
        lay.addStretch(1)
        return empty

    # ═══════════════════════════════════════════════════════════
    # 数据刷新
    # ═══════════════════════════════════════════════════════════
    def get_project_dir(self) -> str | None:
        return self._project_dir

    def refresh_all(self):
        """全量刷新：项目、历史、存档、远程状态。"""
        project = self._mgr.get_current_project()
        self._project_dir = (
            project if project and os.path.isdir(project) else None)
        has_project = bool(self._project_dir)
        worker = getattr(self._mgr, "_worker", None)
        if worker is None or not worker.isRunning():
            self._busy = False

        self._body_stack.setCurrentWidget(
            self._body if has_project else self._empty_widget)

        if not has_project:
            self._commits, self._checkpoints = [], []
            self._ahead = 0
            self._project_name.setText("—")
            self._meta_label.setText("")
            self._meta_sep.hide()
            self._branch_pill.hide()
            self._unbound_widget.hide()
            self._pull_btn.hide()
            self._push_btn.hide()
            self._timeline.clear()
            self._timeline_stack.setCurrentWidget(self._timeline_empty)
            self._clear_detail()
            self._update_status_bar()
            return

        self._branch_pill.show()
        self._meta_sep.show()
        self._project_name.setText(os.path.basename(self._project_dir))

        # 首次进入项目：初始化仓库但不自动提交（惰性）
        vcs_engine.ensure_repo(self._project_dir)

        r1 = vcs_engine.list_commits(self._project_dir)
        r2 = vcs_engine.list_checkpoints(self._project_dir)
        self._commits = r1.get("commits", []) if r1.get("success") else []
        self._checkpoints = (
            r2.get("checkpoints", []) if r2.get("success") else [])
        self._ahead = int(r1.get("ahead", 0) or 0)

        self._meta_label.setText(f"本地 {len(self._commits)} 个版本")
        self._populate_timeline()
        self._update_remote_bar()
        self._update_status_bar()

    def _entries(self) -> list[dict]:
        """合并里程碑与自动存档，按时间倒序。"""
        total = len(self._commits)
        entries = []
        for idx, commit in enumerate(self._commits):
            entries.append({
                "kind": "commit",
                "id": commit["sha"],
                "time": commit.get("time", 0),
                "meta": {"vnum": total - idx, **commit},
            })
        for cp in self._checkpoints:
            entries.append({
                "kind": "checkpoint",
                "id": cp["checkpoint_id"],
                # 快照 mtime 带小数，提交时间是整秒；统一取整后再比较，
                # 同一秒内让里程碑排在自动存档前面。
                "time": float(int(cp.get("time", 0) or 0)),
                "meta": dict(cp),
            })
        entries.sort(
            key=lambda e: (e.get("time", 0), e["kind"] == "commit"),
            reverse=True)
        return entries

    def _filtered_entries(self) -> list[dict]:
        kind_filter = self._filter_combo.currentData() or "all"
        needle = self._search_input.text().strip().lower()
        out = []
        for entry in self._entries():
            if kind_filter != "all" and entry["kind"] != kind_filter:
                continue
            meta = entry["meta"]
            haystack = " ".join([
                str(meta.get("message", "")),
                entry["id"],
                f"v{meta.get('vnum', '')}" if entry["kind"] == "commit" else "自动存档",
            ]).lower()
            if needle and needle not in haystack:
                continue
            out.append(entry)
        return out

    def _populate_timeline(self):
        prev = self._current_entry
        self._timeline.blockSignals(True)
        self._timeline.clear()

        entries = self._filtered_entries()
        for entry in entries:
            item = QListWidgetItem()
            item.setData(_ROLE_KIND, entry["kind"])
            item.setData(_ROLE_ID, entry["id"])
            item.setData(_ROLE_META, entry["meta"])
            widget = self._make_timeline_item(entry)
            hint = widget.sizeHint()
            height = max(hint.height(), widget.minimumHeight())
            width = max(240, self._timeline.viewport().width() - 20)
            item.setSizeHint(QSize(width, height))
            self._timeline.addItem(item)
            self._timeline.setItemWidget(item, widget)
            if prev and (entry["kind"], entry["id"]) == prev:
                self._timeline.setCurrentItem(item)

        self._timeline.blockSignals(False)
        self._timeline_stack.setCurrentWidget(
            self._timeline if entries else self._timeline_empty)
        if not entries or not self._timeline.currentItem():
            self._clear_detail()

    def _make_timeline_item(self, entry: dict) -> QWidget:
        meta = entry["meta"]
        widget = QWidget()
        widget.setObjectName("vcsTimelineItem")
        widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        widget.setMinimumHeight(72)
        lay = QHBoxLayout(widget)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        is_auto = entry["kind"] == "checkpoint"
        dot = QLabel("○" if is_auto else "●")
        dot.setObjectName("vcsTimelineDotAuto" if is_auto else "vcsTimelineDot")
        dot.setFixedWidth(16)
        dot.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        lay.addWidget(dot)

        main = QVBoxLayout()
        main.setSpacing(6)
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        tag = QLabel(
            "自动存档" if is_auto
            else f"里程碑 v{meta.get('vnum', '?')}")
        tag.setObjectName(
            "vcsTimelineTagAuto" if is_auto else "vcsTimelineTag")
        row1.addWidget(tag)

        desc_text = (
            _fmt_clock(meta.get("time", 0)) if is_auto
            else (meta.get("message") or "未命名版本"))
        desc = _ElidedLabel(desc_text, mode=Qt.ElideRight)
        desc.setObjectName("vcsTimelineDesc")
        row1.addWidget(desc, 1)

        time_label = QLabel(_fmt_time(meta.get("time", 0)))
        time_label.setObjectName("vcsTimelineTime")
        row1.addWidget(time_label)
        main.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(7)
        if is_auto:
            sha_label = QLabel("—")
        else:
            sha_label = QLabel(str(entry["id"])[:8])
        sha_label.setObjectName("vcsTimelineMeta")
        sha_label.setFont(QFont("Consolas", 9))
        row2.addWidget(sha_label)
        row2.addWidget(self._dot_sep())
        info = QLabel(
            "全量快照" if is_auto else f"{meta.get('file_count', 0)} 个文件")
        info.setObjectName("vcsTimelineMeta")
        row2.addWidget(info)
        row2.addStretch(1)

        if is_auto:
            badge = QLabel("快照")
            badge.setObjectName("vcsTimelineBadge")
        elif meta.get("pushed"):
            badge = QLabel("已推送")
            badge.setObjectName("vcsTimelineBadgePush")
        else:
            badge = QLabel("本地")
            badge.setObjectName("vcsTimelineBadge")
        row2.addWidget(badge)
        main.addLayout(row2)

        lay.addLayout(main, 1)
        return widget

    @staticmethod
    def _dot_sep() -> QLabel:
        sep = QLabel("·")
        sep.setObjectName("vcsTimelineMeta")
        return sep

    def _update_remote_bar(self):
        cred = self._mgr.get_remote_credentials()
        bound = bool(cred.get("bound"))
        self._unbound_widget.setVisible(not bound)
        self._pull_btn.setVisible(bound)
        self._push_btn.setVisible(bound)
        self._pull_btn.setEnabled(not self._busy)
        self._push_btn.setEnabled(not self._busy)
        if bound:
            url = (cred.get("url") or "").strip()
            self._meta_label.setText(f"本地 {len(self._commits)} 个版本")
            self._meta_label.setToolTip(url)

    def _update_status_bar(self):
        has_project = bool(self._project_dir)
        if not has_project:
            self._status_text.setText("打开项目后显示版本状态")
            self._status_dot.setStyleSheet(f"color: {tc('muted')};")
            self._status_clock.hide()
            self._open_folder_btn.setEnabled(False)
            return
        self._status_clock.show()
        self._open_folder_btn.setEnabled(True)
        cred = self._mgr.get_remote_credentials()
        bound = bool(cred.get("bound"))
        if not bound:
            self._status_text.setText(
                f"未绑定远程 · 本地 {len(self._commits)} 个版本")
            self._status_dot.setStyleSheet(f"color: {tc('muted')};")
            return
        self._status_dot.setStyleSheet(f"color: {tc('accent_green')};")
        latest = _fmt_clock(self._checkpoints[0]["time"]) \
            if self._checkpoints else "暂无"
        self._status_text.setText(
            f"最近自动存档 {latest} · 已保留 {len(self._checkpoints)}/50"
            f" · 未推送 {self._ahead} 个提交")

    def set_remote_status(self, text: str, ok: bool):
        """状态栏文本（manager 同步回调）。"""
        self._status_text.setText(text)
        self._status_dot.setStyleSheet(
            f"color: {tc('accent_green') if ok else tc('accent_red')};")

    def refresh_theme(self):
        """主题切换后重载本地 QSS，并重绘图标/详情里的动态颜色。"""
        self.setStyleSheet(_load_qss())
        # placeholder 颜色不受 QSS 控制，必须按控件 palette 重新写入
        apply_placeholder_color(self._search_input)
        apply_placeholder_color(self._commit_input)
        try:
            self._title_bar.refresh_theme_colors()
        except Exception:
            pass

        self._pull_btn.setIcon(self._colored_icon("pull.svg", 16, "text"))
        self._push_btn.setIcon(self._colored_icon("push.svg", 16, "white"))
        for button, name in ((self._refresh_btn, "refresh.svg"),
                             (self._settings_btn, "wrench.svg")):
            icon = load_common_icon(name, 16)
            if icon is not None:
                button.setIcon(icon)

        if self._branch_icon_label is not None:
            self._branch_icon_label.setPixmap(
                self._colored_icon("version.svg", 14, "subtext")
                .pixmap(14, 14))
        self._status_clock.setPixmap(
            self._colored_icon("clock.svg", 14, "subtext").pixmap(14, 14))
        empty_icon = load_common_icon("version.svg", 56)
        if empty_icon is not None:
            self._empty_icon_label.setPixmap(empty_icon.pixmap(56, 56))

        self._update_status_bar()
        self._update_remote_bar()
        if self._current_entry and self._timeline.currentItem() is not None:
            self._on_select_entry()

    # ═══════════════════════════════════════════════════════════
    # 详情
    # ═══════════════════════════════════════════════════════════
    def _on_select_entry(self):
        item = self._timeline.currentItem()
        if item is None:
            self._clear_detail()
            return
        kind = item.data(_ROLE_KIND)
        entry_id = item.data(_ROLE_ID)
        meta = item.data(_ROLE_META) or {}
        self._current_entry = (kind, entry_id)
        self._restore_btn.setEnabled(True)
        self._set_detail_dot(auto=(kind == "checkpoint"), visible=True)
        self._auto_note.hide()
        self._detail_spacer.hide()
        self._file_list.clear()
        self._diff_view.clear()

        if kind == "commit":
            vnum = meta.get("vnum", "?")
            message = meta.get("message") or "未命名版本"
            self._detail_title.setText(f"里程碑 v{vnum} — {message}")
            self._detail_meta.setText(
                f"{_fmt_full_time(meta.get('time', 0))} · "
                f"{str(entry_id)[:8]} · "
                f"{meta.get('file_count', 0)} 个文件")
            self._diff_section.show()
            self._diff_view.show()
            self._show_commit_changes(meta)
        else:
            self._detail_title.setText(
                f"自动存档 {_fmt_clock(meta.get('time', 0))}")
            self._detail_meta.setText(
                f"{_fmt_full_time(meta.get('time', 0))} · "
                f"全量快照 · 不进入 git 历史")
            self._auto_note.setText(
                "恢复后生成一个正式提交。\n"
                "恢复不会丢失现有内容：当前状态会先被保存为一个版本，"
                "可继续推送到远程。")
            self._auto_note.show()
            self._detail_spacer.show()
            self._file_section.setText("快照包含的文件")
            self._diff_section.hide()
            self._diff_view.hide()
            self._file_list.addItem(
                f"全量快照（{meta.get('file_count', 0)} 个文件）")

    def _show_commit_changes(self, meta: dict):
        from workers.platform.version_control import vcs_engine as engine

        sha = meta["sha"]
        parents = meta.get("parents", [])
        self._file_section.setText("变更文件")
        self._file_list.clear()
        if not parents:
            self._file_list.addItem("（首个提交，包含全部文件）")
            self._diff_view.setPlainText("首个提交不提供 diff 对比。")
            return
        result = engine.diff_commits(self._project_dir, parents[0], sha)
        if not result.get("success"):
            self._file_list.addItem(f"读取变更失败: {result.get('error')}")
            return
        changes = result.get("changes", [])
        if not changes:
            self._file_list.addItem("（无文件变更）")
            return
        diff_all = []
        for change in changes:
            self._add_file_row(change)
            if change.get("diff"):
                diff_all.append(change["diff"])
        self._render_diff("\n\n".join(diff_all)
                          if diff_all else "（变更不包含文本差异）")

    def _add_file_row(self, change: dict):
        status = change.get("status", "modified")
        flag_text = {"added": "A", "removed": "D",
                     "modified": "M"}.get(status, "?")
        widget = QWidget()
        widget.setObjectName("vcsFileRow")
        widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(widget)
        lay.setContentsMargins(10, 11, 10, 11)
        lay.setSpacing(8)
        name = _ElidedLabel(
            change.get("path", ""), parent=widget, mode=Qt.ElideMiddle)
        name.setObjectName("vcsFileName")
        name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        name.ensurePolished()
        text_h = name.fontMetrics().height()
        name.setMinimumHeight(text_h + 4)
        lay.addWidget(name, 1)
        flag = QLabel(flag_text)
        flag.setObjectName({
            "added": "vcsFileFlagA",
            "removed": "vcsFileFlagD",
        }.get(status, "vcsFileFlagM"))
        flag.setFixedSize(20, 20)
        flag.setAlignment(Qt.AlignCenter)
        lay.addWidget(flag)

        row_h = max(46, text_h + 30)
        widget.setFixedHeight(row_h)
        item = QListWidgetItem()
        width = max(160, self._file_list.viewport().width() - 2)
        item.setSizeHint(QSize(width, row_h))
        self._file_list.addItem(item)
        self._file_list.setItemWidget(item, widget)

    def _render_diff(self, diff_text: str):
        self._diff_view.clear()
        cursor = self._diff_view.textCursor()
        text_fmt = QTextCharFormat()
        text_fmt.setForeground(QColor(tc("text")))
        add_fmt = QTextCharFormat()
        add_fmt.setForeground(QColor(tc("accent_green")))
        add_fmt.setBackground(QColor(tc("bg_answer")))
        del_fmt = QTextCharFormat()
        del_fmt.setForeground(QColor(tc("accent_red")))
        del_fmt.setBackground(QColor(tc("bg_question")))
        hunk_fmt = QTextCharFormat()
        hunk_fmt.setForeground(QColor(tc("muted")))

        old_ln = new_ln = 0
        for line in (diff_text or "").splitlines():
            if line.startswith("@@"):
                match = re.match(
                    r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                if match:
                    old_ln = int(match.group(1))
                    new_ln = int(match.group(2))
                cursor.insertText(line + "\n", hunk_fmt)
                continue
            if line.startswith(("+++", "---")):
                cursor.insertText(line + "\n", hunk_fmt)
                continue
            if line.startswith("+"):
                prefix = f"{new_ln:>3} "
                new_ln += 1
                fmt = add_fmt
            elif line.startswith("-"):
                prefix = f"{old_ln:>3} "
                old_ln += 1
                fmt = del_fmt
            else:
                prefix = f"{new_ln:>3} "
                old_ln += 1
                new_ln += 1
                fmt = text_fmt
            cursor.insertText(prefix + line + "\n", fmt)

    def _set_detail_dot(self, auto: bool = False, visible: bool = True):
        """详情标题左侧圆点：里程碑实心、自动存档虚线。"""
        self._detail_dot.setVisible(visible)
        if not visible:
            return
        name = "vcsDetailDotAuto" if auto else "vcsDetailDot"
        if self._detail_dot.objectName() != name:
            self._detail_dot.setObjectName(name)
            self._detail_dot.style().unpolish(self._detail_dot)
            self._detail_dot.style().polish(self._detail_dot)

    def _clear_detail(self):
        self._current_entry = None
        self._set_detail_dot(visible=False)
        self._detail_title.setText("选择一个版本查看详情")
        self._detail_meta.setText("")
        self._file_section.setText("变更文件")
        self._file_list.clear()
        self._diff_section.show()
        self._diff_view.show()
        self._diff_view.clear()
        self._auto_note.hide()
        self._detail_spacer.hide()
        self._restore_btn.setEnabled(False)

    def _collapse_detail(self):
        self._splitter.widget(1).hide()
        self._collapsed_strip.show()
        self._splitter.setHandleWidth(0)

    def _expand_detail(self):
        self._splitter.widget(1).show()
        self._collapsed_strip.hide()
        self._splitter.setHandleWidth(1)

    # ═══════════════════════════════════════════════════════════
    # 交互
    # ═══════════════════════════════════════════════════════════
    def _on_filter_changed(self, *_args):
        self._populate_timeline()

    def _on_commit(self):
        if not self._project_dir:
            return
        message = self._commit_input.text().strip()
        if not message:
            CustomDialog.warning(self, "提交说明为空",
                                 "请输入本次提交的说明文字。")
            return
        result = self._mgr.manual_commit(self._project_dir, message)
        if result.get("success") and result.get("changed"):
            self._commit_input.clear()
            self.refresh_all()
            if self._timeline.count() > 0:
                self._timeline.setCurrentRow(0)
        elif result.get("success"):
            CustomDialog.information(
                self, "没有变更",
                "当前项目内容与最新版本一致，无需提交。")
        else:
            CustomDialog.error(self, "提交失败",
                               result.get("error", "未知错误"))

    def _on_restore(self):
        if not self._project_dir or not self._current_entry:
            return
        kind, entry_id = self._current_entry
        if kind == "commit":
            ok = CustomDialog.confirm(
                self, "恢复到此版本",
                f"将项目内容恢复到版本 {entry_id[:8]}？\n\n"
                "恢复会生成一个新提交，不会丢失历史。\n"
                "当前内容会先自动保存为一个版本。")
            if not ok:
                return
            result = self._mgr.restore_commit(self._project_dir, entry_id)
        else:
            ok = CustomDialog.confirm(
                self, "恢复自动存档",
                f"将项目内容恢复到自动存档 {entry_id}？\n\n"
                "恢复会覆盖当前文件内容并生成一次新提交。\n"
                "当前内容会先自动保存为一个版本。")
            if not ok:
                return
            result = self._mgr.restore_checkpoint(
                self._project_dir, entry_id)
        if result.get("success"):
            self.refresh_all()
            self.set_remote_status("已恢复并生成新提交", ok=True)
        else:
            CustomDialog.error(self, "恢复失败",
                               result.get("error", "未知错误"))

    def _on_timeline_menu(self, pos):
        item = self._timeline.itemAt(pos)
        if item is None:
            return
        kind = item.data(_ROLE_KIND)
        entry_id = item.data(_ROLE_ID)
        meta = item.data(_ROLE_META) or {}
        menu = QMenu(self)
        menu.setObjectName("vcsContextMenu")

        act_restore = QAction("恢复到此版本", menu)
        menu.addAction(act_restore)
        act_copy = QAction("复制版本号" if kind == "commit" else "复制存档 ID",
                           menu)
        menu.addAction(act_copy)
        act_discard = None
        if kind == "commit":
            menu.addSeparator()
            act_discard = QAction("永久丢弃此版本之后的全部历史…", menu)
            act_discard.setObjectName("vcsDangerAction")
            menu.addAction(act_discard)

        action = menu.exec_(self._timeline.mapToGlobal(pos))
        if action is act_copy:
            QApplication.clipboard().setText(str(entry_id))
            self.set_remote_status("版本号已复制", ok=True)
        elif action is act_restore:
            self._timeline.setCurrentItem(item)
            self._on_restore()
        elif act_discard is not None and action is act_discard:
            vnum = meta.get("vnum", "?")
            ok = CustomDialog.confirm(
                self, "⚠ 永久丢弃（不可恢复）",
                f"将把分支永久重置到 v{vnum}（{str(entry_id)[:8]}）。\n\n"
                "此版本之后的所有提交将从历史中移除，且无法在软件内找回！\n"
                "确定继续吗？")
            if ok:
                result = self._mgr.discard_after(
                    self._project_dir, entry_id)
                if result.get("success"):
                    self.refresh_all()
                    self.set_remote_status("已丢弃之后的全部历史", ok=True)
                else:
                    CustomDialog.error(self, "操作失败",
                                       result.get("error", "未知错误"))

    # ── 远程操作 ─────────────────────────────────────────────────
    def _on_push(self):
        if not self._project_dir:
            return
        self._set_sync_busy(True)
        self.set_remote_status("正在推送…", ok=True)
        result = self._mgr.push(self._project_dir)
        if not result.get("success") and not result.get("async"):
            self._set_sync_busy(False)
            if result.get("code") == "not_bound":
                self._on_open_remote_settings()
            else:
                CustomDialog.error(self, "推送失败",
                                   result.get("error", "未知错误"))
            self.set_remote_status(
                f"推送失败: {result.get('error')}", ok=False)

    def _on_pull(self):
        if not self._project_dir:
            return
        self._set_sync_busy(True)
        self.set_remote_status("正在拉取…", ok=True)
        result = self._mgr.pull(self._project_dir)
        if not result.get("success") and not result.get("async"):
            self._set_sync_busy(False)
            if result.get("code") == "not_bound":
                self._on_open_remote_settings()
            else:
                CustomDialog.error(self, "拉取失败",
                                   result.get("error", "未知错误"))
            self.set_remote_status(
                f"拉取失败: {result.get('error')}", ok=False)

    def _set_sync_busy(self, busy: bool):
        self._busy = bool(busy)
        for btn in (self._pull_btn, self._push_btn):
            btn.setEnabled(not self._busy)
        if self._busy:
            QTimer.singleShot(4000, self._enable_sync_buttons)

    def _enable_sync_buttons(self):
        if self._mgr._worker is not None and self._mgr._worker.isRunning():
            QTimer.singleShot(1500, self._enable_sync_buttons)
            return
        self._busy = False
        self._update_remote_bar()
        self.refresh_all()

    def _on_open_remote_settings(self):
        result = self._mgr.open_settings()
        if not result.get("success"):
            CustomDialog.error(self, "打开设置失败",
                               result.get("error", "未知错误"))

    def _on_open_project(self):
        opener = getattr(self._mw, "_on_open_project", None)
        if callable(opener):
            opener()
            self.refresh_all()

    def _on_learn_more(self):
        try:
            mgr = getattr(self._mw, "_welcome_guide_mgr", None)
            if mgr is not None and hasattr(mgr, "show_manual"):
                mgr.show_manual()
        except Exception:
            pass

    def _on_open_folder(self):
        if self._project_dir:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(self._project_dir))

    # ── 窗口事件 ─────────────────────────────────────────────────
    def showEvent(self, event):
        super().showEvent(event)
        # 打开窗口时同步一次主题，避免窗口隐藏期间切换主题后仍是旧配色
        try:
            self.refresh_theme()
        except Exception:
            pass
        self.refresh_all()

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            try:
                self._shadow.set_maximized(self.isMaximized())
            except Exception:
                pass
        super().changeEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)
