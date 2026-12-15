"""StardebateExportDialog — .stardebate 文件导出独立窗口（v2）

分区顺序即用户决策顺序（自上而下）：
    说明行 → 赛事摘要 → 导出范围 → 安全设置 → 保存位置
固定底栏（不随内容滚动）：已选统计 + 保护方式 + 取消 / 导出

设计约束（改这个文件前先读）：
  1. 全部样式来自 style/qss_templates/stardebate_format.qss 的 #stdebExportDialog
     作用域，本文件**不出现任何色值字面量**（颜色只经 @key@ 或 tc()）。
  2. 校验一律实时：行内文案 + 底栏状态行 + 主按钮置灰；弹窗只用于"导出成功/导出异常"。
  3. 勾选与单选的指示器自绘（QLabel + QSS 动态属性 on + 白色勾号 SVG）：
     icon/checkbox/ 的两套模板只能单色着色，做不出"蓝实底 + 白勾"。
  4. 底栏按钮用 QPushButton 而非 StarButton：StarButton 的 paintEvent 只画背景，
     无法表达描边（取消）与真正的 disabled 态。
"""

from workers.diagnostics.ops_trace import trace_feature  # noqa: E402
import ctypes
import json
import os
import re
import sys
import time

from PyQt5.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QIcon, QPainterPath, QRegion
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from components.dialogs.popup_dialog import CustomDialog
from components.graphics.svg_renderer import SvgRenderer
from components.resources.res_path import resolve_resource
from components.theme.placeholder_color import apply_placeholder_color
from components.theme.theme_colors import tc
from components.widgets.title_bar import TitleBar
from workers.platform.app_config.config_paths import get_config_path

from .stardebate_compiler import StardebateCompiler, collect_debate_data

# ── 分组 ────────────────────────────────────────────────────────────────
GROUP_CORE = "核心资料"
GROUP_ANALYSIS = "分析与训练"

# (模块 ID, 显示名, 分组, 默认勾选)
ALL_MODULES: list[tuple] = [
    ("basic", "辩论信息", GROUP_CORE, True),
    ("speech_pro", "正方一辩稿", GROUP_CORE, True),
    ("speech_con", "反方一辩稿", GROUP_CORE, True),
    ("ref_doc_pro", "正方资料稿", GROUP_CORE, False),
    ("ref_doc_con", "反方资料稿", GROUP_CORE, False),
    ("notes", "便签数据", GROUP_CORE, False),
    ("analysis_pro", "正方AI分析", GROUP_ANALYSIS, False),
    ("analysis_con", "反方AI分析", GROUP_ANALYSIS, False),
    ("framework", "辩论框架", GROUP_ANALYSIS, False),
    ("cross_exam", "模拟质询", GROUP_ANALYSIS, False),
    ("accept_exam_pro", "正方接质", GROUP_ANALYSIS, False),
    ("accept_exam_con", "反方接质", GROUP_ANALYSIS, False),
    ("training", "训练记录", GROUP_ANALYSIS, False),
]

PASSWORD_MIN = 6
PASSWORD_MAX = 32


# ── 图标工具 ────────────────────────────────────────────────────────────

def _svg_path(name: str) -> str:
    """按 icon/common → icon/welcome_guide 顺序兜底查找 SVG。

    历史上 material / expand / tournament 三个图标只存在于 welcome_guide，
    所以跨目录引用必须走兜底，不能只查 common。
    """
    for sub in ("common", "welcome_guide"):
        path = resolve_resource(f"icon/{sub}/{name}")
        if os.path.isfile(path):
            return path
    return ""


def _svg_pixmap(name: str, size: int, color_key: str = "subtext"):
    """渲染主题色单色图标；找不到文件返回 None。"""
    path = _svg_path(name)
    if not path:
        return None
    try:
        return SvgRenderer.render(path, size, mode="mono", color=tc(color_key))
    except Exception:
        return None


def _icon(name: str, size: int, color_key: str = "subtext") -> QIcon:
    pix = _svg_pixmap(name, size, color_key)
    return QIcon(pix) if pix is not None else QIcon()


# ── 单行省略标签 ───────────────────────────────────────────────

class _ElidedLabel(QLabel):
    """单行标签：超宽时用省略号，完整文本挂 tooltip（避免硬裁切）。"""

    def __init__(self, parent=None, object_name: str = ""):
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self._full = ""
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(False)

    def setFullText(self, text: str):
        self._full = text
        self.setToolTip(text)
        self._relayout()

    def fullText(self) -> str:
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self):
        avail = self.width()
        if avail <= 0:
            self.setText(self._full)
            return
        text = self.fontMetrics().elidedText(self._full, Qt.ElideRight, avail)
        if self.text() != text:
            self.setText(text)


# ── 自绘指示器 ──────────────────────────────────────────────────────────

class _Indicator(QLabel):
    """16px 指示器：方（多选）/ 圆（单选），选中态由 QSS 的动态属性 on 驱动。

    选中后叠加一枚白色勾号（icon/common/check.svg 单色着色），
    这样"蓝实底 + 白勾"只靠 QSS + 一张 SVG 就能表达，不必画 paintEvent。
    """

    def __init__(self, kind: str = "check", parent=None):
        super().__init__(parent)
        self.setObjectName("stdebCheckDot" if kind == "check" else "stdebRadioDot")
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._checked = False
        self._tick = None

    def _tick_pixmap(self):
        if self._tick is None:
            # 注意：不能用 icon/common/check.svg —— 那个图标自带圆圈，
            # 叠在方框上会让多选框看起来是圆的。
            self._tick = _svg_pixmap("check_mark.svg", 11, "white")
        return self._tick

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool):
        checked = bool(checked)
        if self._checked == checked:
            return
        self._checked = checked
        self.setProperty("on", checked)
        self._repolish()
        tick = self._tick_pixmap()
        if checked and tick is not None:
            self.setPixmap(tick)
        else:
            self.clear()
        self.update()

    def refresh_theme(self):
        """主题切换后重取勾号颜色。"""
        self._tick = None
        if self._checked:
            tick = self._tick_pixmap()
            if tick is not None:
                self.setPixmap(tick)

    def _repolish(self):
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)


# ── 可点击的模块行 ──────────────────────────────────────────────────────

class _ModuleRow(QWidget):
    """一行 = [指示器 | 名称 | 右侧大小]，整行可点。"""

    toggled = pyqtSignal(bool)

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setObjectName("stdebModuleRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(28)

        lo = QHBoxLayout(self)
        lo.setContentsMargins(0, 0, 0, 0)
        lo.setSpacing(8)

        self._dot = _Indicator("check", self)
        self._lbl_name = QLabel(name, self)
        self._lbl_name.setObjectName("stdebModuleName")
        self._lbl_name.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._lbl_size = QLabel("", self)
        self._lbl_size.setObjectName("stdebModuleSize")
        self._lbl_size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._lbl_size.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        lo.addWidget(self._dot)
        lo.addWidget(self._lbl_name, 1)
        lo.addWidget(self._lbl_size)

    def name(self) -> str:
        return self._lbl_name.text()

    def isChecked(self) -> bool:
        return self._dot.isChecked()

    def setChecked(self, checked: bool):
        self._dot.setChecked(checked)

    def setSizeText(self, text: str):
        self._lbl_size.setText(text)

    def setSizeVisible(self, visible: bool):
        self._lbl_size.setVisible(visible)

    def refresh_theme(self):
        self._dot.refresh_theme()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dot.setChecked(not self._dot.isChecked())
            self.toggled.emit(self._dot.isChecked())
        super().mousePressEvent(event)


# ── 保护方式单选卡 ──────────────────────────────────────────────────────

class _SecurityCard(QFrame):
    """互斥保护方式卡片：标题 + 徽标 + 副描述，整卡可点。"""

    clicked = pyqtSignal()

    def __init__(self, title: str, desc: str, badge: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("stdebRadioCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("on", False)

        lo = QVBoxLayout(self)
        lo.setContentsMargins(14, 12, 14, 12)
        lo.setSpacing(6)

        # 描述不参与最小宽度计算：否则长描述会把左卡撑宽、右卡被压窄
        _ignore_w = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._dot = _Indicator("radio", self)
        lbl_title = QLabel(title, self)
        lbl_title.setObjectName("stdebRadioTitle")
        top.addWidget(self._dot)
        top.addWidget(lbl_title, 1)
        if badge:
            lbl_badge = QLabel(badge, self)
            lbl_badge.setObjectName("stdebRecBadge")
            top.addWidget(lbl_badge)
        lo.addLayout(top)

        lbl_desc = QLabel(desc, self)
        lbl_desc.setObjectName("stdebRadioDesc")
        lbl_desc.setWordWrap(True)
        lbl_desc.setSizePolicy(_ignore_w)
        lo.addWidget(lbl_desc, 1)

        # 子控件不拦截鼠标，整卡的点击落到 QFrame 自己身上
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def isOn(self) -> bool:
        return bool(self.property("on"))

    def setOn(self, on: bool):
        on = bool(on)
        if self.isOn() == on:
            return
        self.setProperty("on", on)
        self._dot.setChecked(on)
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()

    def refresh_theme(self):
        self._dot.refresh_theme()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


# ══════════════════════════════════════════════════════════════════════
#  主窗口
# ══════════════════════════════════════════════════════════════════════

class StardebateExportDialog(QWidget):
    """导出 .stardebate 文件 — 独立窗口（TitleBar 通用控件）"""

    closed = pyqtSignal()
    obj_name = "stdebExportDialog"

    MODE_BUILTIN = "builtin"
    MODE_PASSWORD = "password"

    # 切换保护方式时窗口高度的过渡时长（ms）
    ANIM_MS = 170

    def __init__(self, parent=None):
        super().__init__(None)
        self._mw = parent
        # 记录打开时的辩论上下文，供主界面再次点菜单时判断是否重建
        self._opened_debate_path = (
            getattr(parent, "current_debate_path", None) if parent is not None else None
        )
        self._compiler: StardebateCompiler | None = None
        self._rows: dict[str, _ModuleRow] = {}
        self._module_sizes: dict[str, int] = {}
        self._module_names: dict[str, str] = {}
        self._security_mode: str = self.MODE_BUILTIN
        self._password_visible: bool = False
        self._exporting: bool = False
        self._config = self._load_config()

        self.setWindowTitle("导出 .stardebate 辩论文件")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setObjectName(self.obj_name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(640, 720)
        self.setMinimumSize(640, 560)

        self._setup_ui()
        self._apply_style()
        self._prefill_save_path()
        self._refresh_debate_info()
        self._refresh_size_estimate()
        self._apply_security_mode(self.MODE_BUILTIN)
        self._fit_content()
        self._move_to_center()

    def _apply_style(self):
        """把 qss 模板挂到本窗口上。

        ⚠️ 不能依赖应用级样式表：`ConfigManager.apply_style()` 是
        `main_window.setStyleSheet(qss)`，而本窗口是 parent=None 的独立顶层窗口，
        继承不到主窗口的样式表（删掉这段，整个对话框会退回 Qt 默认外观，
        连勾选指示器都不可见）。这是一代控件的普遍前提：顶层弹窗自持样式。
        """
        path = resolve_resource("style/qss_templates/stardebate_format.qss")
        if not os.path.isfile(path):
            return
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        # 与 apply_style() 同构：@key@ → 当前主题色；tc() 自带兜底色，
        # 不会把字面量 @key@ 注入样式表（那会让整条属性失效）。
        qss = re.sub(
            r"@([a-zA-Z0-9_]+)@",
            lambda m: tc(m.group(1)) or m.group(0),
            raw,
        )
        self._base_qss = qss
        self._border_maximized = None
        self.setStyleSheet(qss)
        self._update_rounded_mask()

    # ══════════════════════════════════════════════════════════════════
    #  窗口事件
    # ══════════════════════════════════════════════════════════════════

    def changeEvent(self, event):
        etype = event.type()
        if etype == QEvent.WindowStateChange and getattr(self, "_title_bar", None):
            self._title_bar.update_max_btn()
        elif etype == QEvent.StyleChange:
            # 全局 QSS 重刷（主题切换）后，勾号着色与指示器属性需要重取
            for row in getattr(self, "_rows", {}).values():
                row.refresh_theme()
            for card in getattr(self, "_sec_cards", {}).values():
                card.refresh_theme()
        super().changeEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_rounded_mask()

    def showEvent(self, event):
        super().showEvent(event)
        # 构造期还没上屏，量到的高度比实际多十几像素；上屏后校正一次
        if not getattr(self, "_fitted_on_show", False):
            self._fitted_on_show = True
            QTimer.singleShot(0, lambda: self._fit_content(animated=False))

    def _update_rounded_mask(self):
        # 样式模板整串挂在窗口自身，不能直接 setStyleSheet 覆盖，
        # 否则会清掉全部样式；以保存的基准串追加状态规则。
        maximized = self.isMaximized()
        if getattr(self, "_border_maximized", None) != maximized:
            self._border_maximized = maximized
            base = getattr(self, "_base_qss", "")
            if maximized:
                self.setStyleSheet(
                    base + f"\n#{self.obj_name} {{ border: none; border-radius: 0px; }}"
                )
            else:
                self.setStyleSheet(base)
        if maximized:
            self.clearMask()
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 12, 12)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def nativeEvent(self, event_type, message):
        """Windows: 无边框窗口边缘拖拽缩放 (6px)"""
        if sys.platform != "win32":
            return False, 0
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0084:  # WM_NCHITTEST
                x, y = msg.lParam & 0xFFFF, (msg.lParam >> 16) & 0xFFFF
                g = self.geometry()
                b = 6
                l, r, t, bt = (
                    x < g.left() + b,
                    x > g.right() - b,
                    y < g.top() + b,
                    y > g.bottom() - b,
                )
                if t and l:
                    return True, 13
                if t and r:
                    return True, 14
                if bt and l:
                    return True, 16
                if bt and r:
                    return True, 17
                if l:
                    return True, 10
                if r:
                    return True, 11
                if t:
                    return True, 12
                if bt:
                    return True, 15
            return False, 0
        except Exception:
            return False, 0

    # ══════════════════════════════════════════════════════════════════
    #  UI 构建
    # ══════════════════════════════════════════════════════════════════

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._build_title_bar()

        scroll = QScrollArea(self)
        scroll.setObjectName("stdebContentScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._content_widget = self._build_content()
        scroll.setWidget(self._content_widget)
        self._scroll = scroll
        layout.addWidget(scroll, 1)

        # 底栏固定在窗口底部，不参与滚动
        layout.addWidget(self._build_footer())

    def _build_title_bar(self):
        self._title_bar = TitleBar(
            parent=self, title="导出 .stardebate 辩论文件", icon=""
        )
        self._title_bar.setObjectName("stdebTitleBar")
        self.layout().insertWidget(0, self._title_bar)
        self._set_title_bar_icon()

    def _set_title_bar_icon(self):
        pix = _svg_pixmap("STDB.svg", 22, "accent_blue")
        if pix is not None:
            self._title_bar._icon_label.setPixmap(pix)
            self._title_bar._icon_label.setFixedWidth(30)

    def _build_content(self) -> QWidget:
        w = QWidget()
        w.setObjectName("stdebContent")
        lo = QVBoxLayout(w)
        lo.setContentsMargins(24, 14, 24, 20)
        lo.setSpacing(18)

        lo.addWidget(self._build_hero())
        lo.addWidget(self._build_debate_info_card())
        lo.addLayout(self._build_scope_header())
        lo.addWidget(self._build_export_scope_card())
        lo.addLayout(self._build_security_header())
        lo.addWidget(self._build_security_card())
        lo.addLayout(self._build_save_path_header())
        lo.addWidget(self._build_save_path_row())
        lo.addStretch()
        return w

    # ── 说明行 ───────────────────────────────────────────────────────

    def _build_hero(self) -> QWidget:
        w = QWidget()
        lo = QVBoxLayout(w)
        lo.setContentsMargins(0, 0, 0, 0)
        lo.setSpacing(2)
        # TitleBar 只画图标与窗口按钮（它不渲染 title 文字），
        # 所以窗口标题与副标题落在这里，避免顶部只剩一个图标。
        title = QLabel("导出数据", w)
        title.setObjectName("stdebHeroTitle")
        sub = QLabel("选择需要保存的内容与加密方式", w)
        sub.setObjectName("stdebHeroSub")
        lo.addWidget(title)
        lo.addWidget(sub)
        return w

    # ── 区块标题 ─────────────────────────────────────────────────────

    def _section_header(self, title: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        lbl = QLabel(title)
        lbl.setObjectName("stdebSectionTitle")
        row.addWidget(lbl)
        row.addStretch()
        return row

    # ── 赛事摘要 ─────────────────────────────────────────────────────

    def _build_debate_info_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("stdebDebateInfoCard")
        lo = QHBoxLayout(card)
        lo.setContentsMargins(14, 12, 14, 12)
        lo.setSpacing(12)

        icon = QLabel(card)
        icon.setObjectName("stdebInfoIcon")
        icon.setFixedSize(20, 20)
        pix = _svg_pixmap("tournament.svg", 18, "accent_blue")
        if pix is not None:
            icon.setPixmap(pix)
            icon.setAlignment(Qt.AlignCenter)
        else:
            icon.hide()
        lo.addWidget(icon)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)
        self._lbl_info_main = _ElidedLabel(card, "stdebInfoMain")
        self._lbl_info_sub = _ElidedLabel(card, "stdebInfoSub")
        text_box.addWidget(self._lbl_info_main)
        text_box.addWidget(self._lbl_info_sub)
        lo.addLayout(text_box, 1)

        self._lbl_ext = QLabel(".stardebate", card)
        self._lbl_ext.setObjectName("stdebExtBadge")
        self._lbl_ext.setAlignment(Qt.AlignCenter)
        lo.addWidget(self._lbl_ext)
        return card

    # ── 导出范围 ─────────────────────────────────────────────────────

    def _build_scope_header(self) -> QHBoxLayout:
        row = self._section_header("导出范围")
        self._lbl_scope_count = QLabel("已选 0 / 0 项")
        self._lbl_scope_count.setObjectName("stdebSectionHint")
        row.addWidget(self._lbl_scope_count)

        for text, slot in (("全选", self._select_all), ("清空", self._clear_all)):
            btn = QPushButton(text)
            btn.setObjectName("stdebLinkBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFlat(True)
            btn.clicked.connect(slot)
            row.addWidget(btn)
        return row

    def _build_export_scope_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("stdebScopeCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(0)

        groups = {GROUP_CORE: [], GROUP_ANALYSIS: []}
        for mod_id, name, group, is_main in ALL_MODULES:
            groups.setdefault(group, []).append((mod_id, name, is_main))

        defaults = set(self._config.get("default_selected_modules") or [])

        for col, group in enumerate((GROUP_CORE, GROUP_ANALYSIS)):
            head = QLabel(group, card)
            head.setObjectName("stdebGroupLabel")
            grid.addWidget(head, 0, col)
            for row_idx, (mod_id, name, is_main) in enumerate(groups[group], start=1):
                row = _ModuleRow(name, card)
                checked = bool(is_main or mod_id in defaults)
                row.setChecked(checked)
                row.setSizeVisible(checked)
                row.toggled.connect(
                    lambda on, mid=mod_id: self._on_module_toggled(mid, on)
                )
                self._rows[mod_id] = row
                self._module_sizes[mod_id] = 0
                self._module_names[mod_id] = name
                grid.addWidget(row, row_idx, col)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return card

    # ── 安全设置 ─────────────────────────────────────────────────────

    def _build_security_header(self) -> QHBoxLayout:
        row = self._section_header("安全设置")
        hint = QLabel("选择文件的保护方式")
        hint.setObjectName("stdebSectionHint")
        row.addWidget(hint)
        return row

    def _build_security_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("stdebSecurityCard")
        lo = QVBoxLayout(card)
        lo.setContentsMargins(14, 12, 14, 12)
        lo.setSpacing(12)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self._sec_cards = {
            self.MODE_BUILTIN: _SecurityCard(
                "内置密钥",
                "自动加密，仅可在 StarDebate 内打开",
                badge="推荐",
                parent=card,
            ),
            self.MODE_PASSWORD: _SecurityCard(
                "密码加密",
                "密码 + 内置密钥双重认证",
                parent=card,
            ),
        }
        for mode, sec_card in self._sec_cards.items():
            sec_card.clicked.connect(lambda m=mode: self._apply_security_mode(m))
            cards_row.addWidget(sec_card, 1)
        # 两卡取相同最小宽度：否则布局按各自标题的 sizeHint 分配，
        # 会出现「左卡 338px / 右卡 204px」然后右边描述被挤成两三行。
        _min_w = max(c.minimumSizeHint().width() for c in self._sec_cards.values())
        for sec_card in self._sec_cards.values():
            sec_card.setMinimumWidth(_min_w)
        lo.addLayout(cards_row)

        self._pwd_panel = self._build_password_panel(card)
        self._pwd_panel.setVisible(False)
        lo.addWidget(self._pwd_panel)
        return card

    def _build_password_panel(self, parent=None) -> QFrame:
        panel = QFrame(parent)
        panel.setObjectName("stdebPwdPanel")
        lo = QVBoxLayout(panel)
        lo.setContentsMargins(14, 12, 14, 12)
        lo.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        lbl = QLabel("设置文件密码")
        lbl.setObjectName("stdebFieldTitle")
        hint = QLabel(f"{PASSWORD_MIN}-{PASSWORD_MAX} 位，区分大小写")
        hint.setObjectName("stdebFieldHint")
        head.addWidget(lbl)
        head.addStretch()
        head.addWidget(hint)
        lo.addLayout(head)

        inputs = QHBoxLayout()
        inputs.setSpacing(10)

        self._input_pwd = QLineEdit(panel)
        self._input_pwd.setObjectName("stdebPwdEdit")
        self._input_pwd.setEchoMode(QLineEdit.Password)
        self._input_pwd.setMinimumHeight(36)
        self._input_pwd.setPlaceholderText("请输入密码")
        self._input_pwd.textChanged.connect(self._on_password_changed)

        # 显示/隐藏密码：用 QLineEdit 的行内 action，避免自绘眼睛按钮
        eye_action = self._input_pwd.addAction(
            _icon("eye.svg", 16, "muted"), QLineEdit.TrailingPosition
        )
        eye_action.setToolTip("显示/隐藏密码")
        eye_action.triggered.connect(self._toggle_password_visible)

        self._input_pwd_confirm = QLineEdit(panel)
        self._input_pwd_confirm.setObjectName("stdebPwdEdit")
        self._input_pwd_confirm.setEchoMode(QLineEdit.Password)
        self._input_pwd_confirm.setMinimumHeight(36)
        self._input_pwd_confirm.setClearButtonEnabled(False)
        self._input_pwd_confirm.setPlaceholderText("再次输入密码")
        self._input_pwd_confirm.textChanged.connect(self._on_password_changed)

        inputs.addWidget(self._input_pwd, 1)
        inputs.addWidget(self._input_pwd_confirm, 1)
        lo.addLayout(inputs)

        self._lbl_pwd_status = QLabel("", panel)
        self._lbl_pwd_status.setObjectName("stdebPwdStatus")
        self._lbl_pwd_status.setWordWrap(True)
        lo.addWidget(self._lbl_pwd_status)

        warn = QFrame(panel)
        warn.setObjectName("stdebWarnStrip")
        warn_lo = QHBoxLayout(warn)
        warn_lo.setContentsMargins(10, 7, 10, 7)
        warn_lo.setSpacing(6)
        warn_icon = QLabel(warn)
        warn_icon.setFixedSize(14, 14)
        warn_pix = _svg_pixmap("warning.svg", 14, "accent_yellow")
        if warn_pix is not None:
            warn_icon.setPixmap(warn_pix)
        warn_text = QLabel("密码无法找回，请务必牢记；文件仅 StarDebate 可读", warn)
        warn_text.setObjectName("stdebWarnText")
        warn_text.setWordWrap(True)
        warn_lo.addWidget(warn_icon)
        warn_lo.addWidget(warn_text, 1)
        lo.addWidget(warn)

        for w in (self._input_pwd, self._input_pwd_confirm):
            apply_placeholder_color(w, QColor(tc("subtext")))
        return panel

    # ── 保存位置 ─────────────────────────────────────────────────────

    def _build_save_path_header(self) -> QHBoxLayout:
        row = self._section_header("保存位置")
        hint = QLabel("导出文件将写入此路径")
        hint.setObjectName("stdebSectionHint")
        row.addWidget(hint)
        return row

    def _build_save_path_row(self) -> QWidget:
        w = QWidget()
        lo = QHBoxLayout(w)
        lo.setContentsMargins(0, 0, 0, 0)
        lo.setSpacing(10)

        self._input_save_path = QLineEdit(w)
        self._input_save_path.setObjectName("stdebPathEdit")
        self._input_save_path.setMinimumHeight(38)
        self._input_save_path.setPlaceholderText("选择保存位置…")
        self._input_save_path.textChanged.connect(self._validate)
        apply_placeholder_color(self._input_save_path, QColor(tc("subtext")))

        btn = QPushButton("浏览", w)
        btn.setObjectName("stdebBrowseBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setIcon(_icon("folder.svg", 15, "subtext"))
        btn.setFixedHeight(38)
        btn.setMinimumWidth(88)
        btn.clicked.connect(self._browse_save_path)

        lo.addWidget(self._input_save_path, 1)
        lo.addWidget(btn)
        return w

    # ── 固定底栏 ─────────────────────────────────────────────────────

    def _build_footer(self) -> QFrame:
        footer = QFrame()
        footer.setObjectName("stdebFooter")
        self._footer = footer

        lo = QHBoxLayout(footer)
        lo.setContentsMargins(24, 12, 24, 12)
        lo.setSpacing(12)

        stat_box = QVBoxLayout()
        stat_box.setContentsMargins(0, 0, 0, 0)
        stat_box.setSpacing(2)
        self._lbl_footer_stat = QLabel("0 项 · —")
        self._lbl_footer_stat.setObjectName("stdebFooterStat")
        # 副行可能很长（保护方式描述），用省略标签避免被右侧按钮裁切
        self._lbl_footer_sub = _ElidedLabel(footer, "stdebFooterSub")
        self._lbl_footer_sub.setFullText(".stardebate · 内置密钥保护")
        stat_box.addWidget(self._lbl_footer_stat)
        stat_box.addWidget(self._lbl_footer_sub)
        lo.addLayout(stat_box, 1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("stdebCancelBtn")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(38)
        btn_cancel.setMinimumWidth(84)
        btn_cancel.clicked.connect(self.close)
        lo.addWidget(btn_cancel)

        self._btn_export = QPushButton("加密导出")
        self._btn_export.setObjectName("stdebExportBtn")
        self._btn_export.setCursor(Qt.PointingHandCursor)
        self._btn_export.setFixedHeight(38)
        self._btn_export.setMinimumWidth(132)
        self._btn_export.setDefault(True)
        self._btn_export.clicked.connect(self._on_export)
        lo.addWidget(self._btn_export)
        return footer

    # ══════════════════════════════════════════════════════════════════
    #  数据填充
    # ══════════════════════════════════════════════════════════════════

    def _refresh_debate_info(self):
        mw = self._mw
        data = getattr(mw, "current_debate_data", None)
        if not data:
            self._lbl_info_main.setFullText("尚未打开辩论文件")
            self._lbl_info_sub.setFullText("请先在项目树中打开一个辩论文件")
            self._lbl_ext.setVisible(False)
            return

        pro = str(data.get("pro") or "—")
        con = str(data.get("con") or "—")
        self._lbl_info_main.setFullText(f"正方 {pro} ： 反方 {con}")

        # 赛制放前面：论点往往是整句立场，太长会把赛制信息挤掉
        parts = []
        fmt = data.get("format") or {}
        if isinstance(fmt, dict) and fmt:
            positions = fmt.get("positions") or []
            team_size = fmt.get("team_size") or 0
            desc = str(fmt.get("name") or "未知赛制")
            if positions or team_size:
                desc += f"（{len(positions)} 辩位，{team_size} 人/方）"
            parts.append(desc)
        else:
            parts.append("赛制未指定")

        args_pro, args_con = data.get("pro_args"), data.get("con_args")
        if args_pro or args_con:
            parts.append(f"论点 {args_pro or '—'} / {args_con or '—'}")

        self._lbl_info_sub.setFullText(" · ".join(parts))
        self._lbl_ext.setVisible(True)

    def _format_size(self, size_bytes: int) -> str:
        if size_bytes <= 0:
            return "—"
        if size_bytes < 1024:
            return f"{size_bytes} B"
        if size_bytes < 1024 * 1024:
            return f"{size_bytes / 1024:.1f} KB"
        return f"{size_bytes / (1024 * 1024):.2f} MB"

    def _estimate_module_size(self, mod_id: str) -> int:
        """估算单个模块的 JSON 序列化大小（读本地已落盘数据，不触发 AI）。"""
        mw = self._mw
        if not mw:
            return 0
        try:
            from workers.platform.common.project_files import (
                related_path, resolve_debate_root, speech_path,
            )

            data = None
            dp = resolve_debate_root(getattr(mw, "current_debate_path", None))
            pd = os.path.dirname(dp) if dp else None

            def _read_file(fp: str | None):
                if not fp or not os.path.isfile(fp):
                    return None
                with open(fp, "r", encoding="utf-8") as f:
                    return json.load(f)

            def _read(name: str):
                if not pd:
                    return None
                return _read_file(os.path.join(pd, name))

            def _read_related(suffix: str):
                return _read_file(related_path(dp, suffix)) if dp else None

            if mod_id == "basic":
                data = getattr(mw, "current_debate_data", None)
            elif mod_id in ("speech_pro", "speech_con"):
                side = "pro" if "pro" in mod_id else "con"
                data = _read_file(speech_path(dp, side)) or _read(f"speech_{side}.json")
            elif mod_id in ("ref_doc_pro", "ref_doc_con"):
                label = "正方" if "pro" in mod_id else "反方"
                data = (
                    _read_related(f"_{label}资料稿")
                    or _read_related("_资料稿")
                    or _read(f"ref_doc_{label}.json")
                )
            elif mod_id in ("analysis_pro", "analysis_con"):
                side = "pro" if "pro" in mod_id else "con"
                label = "正方" if side == "pro" else "反方"
                data = (
                    _read_related(f"_{label}一辩稿_分析")
                    or _read(f"analysis_{side}.json")
                )
            elif mod_id == "framework":
                try:
                    data = mw._framework_mgr.data
                except Exception:
                    data = None
            elif mod_id == "cross_exam":
                data = _read_related("_质询模拟") or _read("cross_exam.json")
            elif mod_id in ("accept_exam_pro", "accept_exam_con"):
                label = "正方" if "pro" in mod_id else "反方"
                data = (
                    _read_related(f"_接质模拟_{label}")
                    or _read(f"accept_exam_{label}.json")
                )
            elif mod_id == "notes":
                data = _read("sticky_notes.json")

            if data is not None:
                return len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except Exception:
            pass
        return 0

    def _refresh_size_estimate(self):
        for mod_id, row in self._rows.items():
            if not row.isChecked():
                continue
            size = self._estimate_module_size(mod_id)
            self._module_sizes[mod_id] = size
            row.setSizeText(self._format_size(size))
        self._validate()

    # ══════════════════════════════════════════════════════════════════
    #  交互
    # ══════════════════════════════════════════════════════════════════

    def _selected_modules(self) -> list[str]:
        return [mid for mid, row in self._rows.items() if row.isChecked()]

    def _on_module_toggled(self, mod_id: str, checked: bool):
        row = self._rows.get(mod_id)
        if row is None:
            return
        if checked:
            size = self._estimate_module_size(mod_id)
            self._module_sizes[mod_id] = size
            row.setSizeText(self._format_size(size))
            row.setSizeVisible(True)
        else:
            self._module_sizes[mod_id] = 0
            row.setSizeText("")
            row.setSizeVisible(False)
        self._validate()

    def _select_all(self):
        for row in self._rows.values():
            if not row.isChecked():
                row.setChecked(True)
        self._refresh_size_estimate()

    def _clear_all(self):
        for row in self._rows.values():
            if row.isChecked():
                row.setChecked(False)
                row.setSizeVisible(False)
        for mid in self._module_sizes:
            self._module_sizes[mid] = 0
        self._validate()

    def _apply_security_mode(self, mode: str):
        mode = mode if mode in (self.MODE_BUILTIN, self.MODE_PASSWORD) else self.MODE_BUILTIN
        self._security_mode = mode
        for key, sec_card in self._sec_cards.items():
            sec_card.setOn(key == mode)
        self._pwd_panel.setVisible(mode == self.MODE_PASSWORD)
        if mode == self.MODE_BUILTIN:
            self._input_pwd.clear()
            self._input_pwd_confirm.clear()
        self._validate()
        # 延迟一帧再算高度：setVisible 后同一调用栈里量到的 sizeHint 还是旧值，
        # 会算出“展开时的高度”导致收起后缩不回去（实测：立即算=1121，延后算=931）。
        QTimer.singleShot(0, self._fit_after_mode_switch)

    def _fit_after_mode_switch(self):
        """保护方式切换后重算窗口高度（双向自适应 + 过渡动画）。"""
        self._fit_content(animated=True)

    def _on_password_changed(self, _text: str = ""):
        self._validate()

    def _toggle_password_visible(self):
        self._password_visible = not self._password_visible
        echo = QLineEdit.Normal if self._password_visible else QLineEdit.Password
        self._input_pwd.setEchoMode(echo)
        self._input_pwd_confirm.setEchoMode(echo)
        for edit in (self._input_pwd, self._input_pwd_confirm):
            for act in edit.actions():
                act.setToolTip("隐藏密码" if self._password_visible else "显示密码")

    def _password_strength(self, text: str) -> str:
        score = 0
        if len(text) >= 6:
            score += 20
        if len(text) >= 10:
            score += 15
        if re.search(r"[A-Z]", text):
            score += 15
        if re.search(r"[a-z]", text):
            score += 15
        if re.search(r"[0-9]", text):
            score += 15
        if re.search(r'[!@#$%^&*(),.?":{}|<>]', text):
            score += 20
        score = min(score, 100)
        for threshold, label in ((30, "弱"), (60, "中等"), (80, "强")):
            if score < threshold:
                return label
        return "非常强"

    def _check_password(self) -> tuple[bool, str]:
        """返回 (是否通过, 失败原因)。非密码模式恒通过。"""
        if self._security_mode != self.MODE_PASSWORD:
            return True, ""
        pwd = self._input_pwd.text()
        confirm = self._input_pwd_confirm.text()
        if not pwd:
            return False, "请设置密码"
        if len(pwd) < PASSWORD_MIN:
            return False, f"密码至少 {PASSWORD_MIN} 位"
        if len(pwd) > PASSWORD_MAX:
            return False, f"密码最长 {PASSWORD_MAX} 位"
        if not confirm:
            return False, "请再次输入密码"
        if pwd != confirm:
            return False, "两次输入的密码不一致"
        return True, ""

    # ── 校验（唯一状态源）────────────────────────────────────────────

    def _validate(self, *_):
        selected = self._selected_modules()
        path = self._input_save_path.text().strip()
        pwd_ok, pwd_msg = self._check_password()

        total = sum(s for s in self._module_sizes.values() if s > 0)
        self._lbl_footer_stat.setText(
            f"{len(selected)} 项 · {self._format_size(total)}"
        )
        self._lbl_scope_count.setText(f"已选 {len(selected)} / {len(self._rows)} 项")

        if not selected:
            sub, warn = "尚未选择导出内容", True
        elif not path:
            sub, warn = "尚未选择保存位置", True
        elif not pwd_ok:
            sub, warn = pwd_msg, True
        elif self._security_mode == self.MODE_PASSWORD:
            sub, warn = ".stardebate · 密码加密", False
        else:
            sub, warn = ".stardebate · 内置密钥保护", False
        self._set_label_warn(self._lbl_footer_sub, warn, sub)

        # 密码区状态行：一致性 + 强度合并成一行
        if self._security_mode == self.MODE_PASSWORD:
            pwd = self._input_pwd.text()
            confirm = self._input_pwd_confirm.text()
            if not pwd:
                status, status_warn = "", False
            elif len(pwd) < PASSWORD_MIN:
                status, status_warn = f"密码至少 {PASSWORD_MIN} 位", True
            elif len(pwd) > PASSWORD_MAX:
                status, status_warn = f"密码最长 {PASSWORD_MAX} 位", True
            elif confirm and pwd != confirm:
                status, status_warn = "两次输入的密码不一致", True
            elif not confirm:
                status, status_warn = "", False
            else:
                status = f"两次密码一致 · 强度：{self._password_strength(pwd)}"
                status_warn = False
            self._set_label_warn(self._lbl_pwd_status, status_warn, status)
        ready = bool(selected) and bool(path) and pwd_ok and not self._exporting
        self._btn_export.setEnabled(ready)
        self._btn_export.setText(
            "密码加密导出" if self._security_mode == self.MODE_PASSWORD else "加密导出"
        )

    @staticmethod
    def _set_label_warn(label, warn: bool, text: str):
        if isinstance(label, _ElidedLabel):
            if label.fullText() != text:
                label.setFullText(text)
        elif label.text() != text:
            label.setText(text)
        if bool(label.property("warn")) != bool(warn):
            label.setProperty("warn", warn)
            style = label.style()
            if style is not None:
                style.unpolish(label)
                style.polish(label)
            label.update()

    # ── 保存位置 ─────────────────────────────────────────────────────

    def _default_file_name(self) -> str:
        data = getattr(self._mw, "current_debate_data", None)
        stamp = time.strftime("%Y%m%d")
        if data:
            pro, con = data.get("pro"), data.get("con")
            if pro and con:
                return f"{pro}vs{con}_{stamp}.stardebate"
        return f"辩论导出_{stamp}.stardebate"

    def _prefill_save_path(self):
        """有上次导出目录时预填「目录 + 默认文件名」，否则留空由用户指定。"""
        last = (self._config.get("last_export_path") or "").strip()
        if last and os.path.isdir(last):
            self._input_save_path.setText(
                os.path.join(last, self._default_file_name())
            )
            # 长路径默认滚到末尾只能看到文件名，这里让用户先看到目录
            self._input_save_path.setCursorPosition(0)

    def _browse_save_path(self):
        current = self._input_save_path.text().strip()
        initial = current or self._default_file_name()
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存 .stardebate 文件",
            initial,
            "StarDebate 文件 (*.stardebate);;所有文件 (*)",
        )
        if path:
            self._input_save_path.setText(path)
            self._input_save_path.setCursorPosition(0)
            self._config["last_export_path"] = os.path.dirname(path)
            self._save_config()

    # ══════════════════════════════════════════════════════════════════
    #  导出
    # ══════════════════════════════════════════════════════════════════

    @trace_feature("导出辩论")
    def _on_export(self):
        if self._exporting:
            return
        mw = self._mw
        if not mw or not getattr(mw, "current_debate_data", None):
            CustomDialog.warning(self, "提示", "请先在项目树中打开一个辩论文件。")
            return

        selected = self._selected_modules()
        save_path = self._input_save_path.text().strip()
        pwd_ok, pwd_msg = self._check_password()
        if not selected or not save_path or not pwd_ok:
            # 正常情况下按钮已置灰，这里只兜底
            CustomDialog.warning(self, "提示", pwd_msg or "导出条件尚未满足。")
            return
        if not save_path.lower().endswith(".stardebate"):
            save_path += ".stardebate"

        password = (
            self._input_pwd.text()
            if self._security_mode == self.MODE_PASSWORD
            else None
        )

        self._exporting = True
        self._btn_export.setText("导出中…")
        self._btn_export.setEnabled(False)
        QApplication.processEvents()

        try:
            modules = collect_debate_data(mw, set(selected))
            if not modules:
                CustomDialog.warning(self, "导出失败", "没有可导出的数据。")
                self._reset_export_btn()
                return
            if self._compiler is None:
                self._compiler = StardebateCompiler()
            app_ver = (
                mw._app_cfg.get_app_version()
                if hasattr(mw, "_app_cfg")
                else "1.0.0"
            )
            file_bytes = self._compiler.pack(
                modules, password=password, app_version=app_ver
            )
            with open(save_path, "wb") as f:
                f.write(file_bytes)
            size_kb = len(file_bytes) / 1024
            pwd_info = "密码保护 + 内置密钥双重认证" if password else "内置密钥保护"
            CustomDialog.information(
                self,
                "导出成功",
                f"辩论文件已加密导出\n━━━━━━━━━━━━━━━\n"
                f"文件: {os.path.basename(save_path)}\n"
                f"大小: {size_kb:.1f} KB\n"
                f"模块: {len(modules)} 个\n"
                f"保护: {pwd_info}",
            )
            self._config["default_selected_modules"] = sorted(selected)
            self._save_config()
            self.close()
        except ImportError as e:
            CustomDialog.error(self, "缺少依赖", str(e))
            self._reset_export_btn()
        except Exception as e:
            CustomDialog.error(self, "导出失败", f"导出过程中发生错误:\n{str(e)}")
            self._reset_export_btn()

    def _reset_export_btn(self):
        self._exporting = False
        self._validate()

    # ══════════════════════════════════════════════════════════════════
    #  尺寸 / 位置 / 配置
    # ══════════════════════════════════════════════════════════════════

    def _fit_content(self, animated: bool = False):
        """按内容高度自适应窗口高度；超过屏高 85% 时由滚动条接管。

        双向：内容变矮时窗口也缩回去（早期实现用了 grow_only，导致展开密码后
        切回内置密钥窗口收不回来，底部留一大片空白）。
        """
        if not hasattr(self, "_content_widget") or self.isMaximized():
            return
        # 先清整棵布局树的 sizeHint 缓存：只 invalidate 根布局不够，
        # 安全设置卡的子布局会缓存旧高度，导致密码面板收起后窗口缩不回去。
        for lay in self._content_widget.findChildren(QLayout):
            lay.invalidate()
        layout = self._content_widget.layout()
        if layout is not None:
            layout.invalidate()
            self._content_widget.updateGeometry()
            layout.activate()
        screen = QApplication.primaryScreen()
        max_h = int(screen.availableGeometry().height() * 0.85) if screen else 900
        need = (
            self._content_widget.sizeHint().height()
            + self._footer.sizeHint().height()
            + (self._title_bar.height() if getattr(self, "_title_bar", None) else 42)
            + 6
        )
        target = max(min(need, max_h), self.minimumHeight())
        if target == self.height():
            return
        # 窗口还没上屏时（构造阶段）直接设尺寸，不做动画
        if animated and self.isVisible():
            self._animate_height(target)
        else:
            self.resize(self.width(), target)
            self._move_to_center()

    def _animate_height(self, target_h: int):
        """高度过渡：围绕当前中心点增长/收缩，避免“闪一下就变”。"""
        start = self.geometry()
        cx = start.x() + start.width() // 2
        cy = start.y() + start.height() // 2
        end = QRect(
            cx - start.width() // 2,
            cy - target_h // 2,
            start.width(),
            target_h,
        )
        prev = getattr(self, "_height_anim", None)
        if prev is not None:
            try:
                prev.stop()
            except RuntimeError:
                pass  # 底层对象已被销毁
        anim = QPropertyAnimation(self, b"geometry", self)
        anim.setDuration(self.ANIM_MS)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.start()
        self._height_anim = anim

    def _move_to_center(self):
        # mw 可能不是窗口（测试桩/插件自定义宿主），取不到几何就保持原位
        mw = self._mw
        if mw is None or not hasattr(mw, "geometry"):
            return
        try:
            pg = mw.geometry()
        except Exception:
            return
        self.move(
            pg.x() + (pg.width() - self.width()) // 2,
            pg.y() + (pg.height() - self.height()) // 2,
        )

    def _load_config(self) -> dict:
        defaults = {
            "default_selected_modules": [m[0] for m in ALL_MODULES if m[3]],
            "last_export_path": "",
        }
        path = get_config_path("config/stardebate_format_config.json")
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
            except Exception:
                pass
        return defaults

    def _save_config(self):
        path = get_config_path("config/stardebate_format_config.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, ensure_ascii=False, indent=4)
        except Exception:
            pass
