"""调试台 V2 自绘 UI 组件库。

提供参考设计稿所需的定制控件：
    - icon() / group_icon()    SVG 图标加载（跟随主题，每次重渲染）
    - LevelBadge               日志级别胶囊徽章
    - StatusDot                状态圆点
    - StarToggle               iOS 风格开关
    - ToastBar                 顶部/内联提示条
    - StatCard                 指标卡片（数值 + 标题）
    - AnchorPanel              锚定在按钮下方的下拉面板基类
    - CardFrame                圆角卡片容器
    - section_label / field_row 小工具

所有颜色取自 theme_colors.tc()，不硬编码 hex。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QLabel, QFrame, QVBoxLayout, QHBoxLayout, QSizePolicy,
    QGraphicsDropShadowEffect,
)
from PyQt5.QtCore import Qt, QRectF, QSize, QPoint, pyqtSignal, QObject, QEvent
from PyQt5.QtGui import QFont, QPainter, QColor, QPainterPath, QIcon, QFontMetrics, QPixmap

from components.theme.theme_colors import tc


# ═══════════════════════════════════════════════════════════
#  图标
# ═══════════════════════════════════════════════════════════

GROUP_ICON_SVG = {
    "variable": "debug_var.svg",
    "function": "debug_func.svg",
    "plugin": "debug_plugin.svg",
    "api": "api.svg",
    "ai": "debug_ai.svg",
}

# 监视分类 → 主题色 key（总览页圆点、详情栏状态点共用，避免多处硬编码）
CATEGORY_ACCENT = {
    "variable": "accent_blue",
    "function": "accent_purple",
    "plugin": "accent_green",
    "api": "accent_yellow",
    "ai": "accent_red",
}


def icon(svg_name: str, size: int = 16, color_key: str = "text") -> QIcon:
    """加载 icon/common 下的 SVG，并按语义色渲染。

    默认 text 与共享图标加载器一致；subtext/accent_blue 等语义色用于
    导航、标题和状态图标，主题切换后由调用方重新取图标。
    """
    try:
        from components.resources.icon_loader import load_common_icon
        ic = load_common_icon(svg_name, size=size)
        if ic is None:
            return QIcon()
        if not color_key or color_key == "text":
            return ic
        src = ic.pixmap(size, size)
        if src.isNull():
            return ic
        tinted = QPixmap(src.size())
        tinted.fill(Qt.transparent)
        painter = QPainter(tinted)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.drawPixmap(0, 0, src)
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(tinted.rect(), QColor(tc(color_key)))
        painter.end()
        return QIcon(tinted)
    except Exception:
        return QIcon()


def group_icon(category: str, size: int = 14,
               color_key: str = "text") -> QIcon:
    return icon(GROUP_ICON_SVG.get(category, "log.svg"), size=size,
                color_key=color_key)


class _HoverIconFilter(QObject):
    """鼠标进入/离开时切换按钮图标着色（QSS 的 color 不影响 QIcon）。

    图标在进入/离开瞬间按当前主题重新渲染，主题切换后无需重装修过滤器。
    """

    def __init__(self, btn, svg_name, size, normal_key, hover_key):
        super().__init__(btn)
        self._btn = btn
        self._svg = svg_name
        self._size = size
        self._normal_key = normal_key
        self._hover_key = hover_key

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Enter:
            self._btn.setIcon(icon(self._svg, self._size, self._hover_key))
        elif event.type() == QEvent.Leave:
            self._btn.setIcon(icon(self._svg, self._size, self._normal_key))
        return False


def set_hover_icon(btn, svg_name: str, size: int = 16,
                   normal_key: str = "subtext",
                   hover_key: str = "accent_blue") -> None:
    """给按钮装图标：常态 normal_key 着色，悬浮时切到 hover_key。

    与 debugGhostBtn 等 QSS 的 :hover { color: @accent_blue@ } 保持一致。
    """
    try:
        btn.setIcon(icon(svg_name, size, normal_key))
        filt = _HoverIconFilter(btn, svg_name, size, normal_key, hover_key)
        btn.setAttribute(Qt.WA_Hover, True)
        btn.installEventFilter(filt)
    except Exception:
        pass


# ── emoji → SVG 映射（日志/命令输出文本里的 status 图标）──────────
EMOJI_SVG = {
    "✅": "check.svg",
    "✔": "check.svg",
    "✓": "check.svg",
    "❌": "cross.svg",
    "✗": "cross.svg",
    "⚠": "warning.svg",
    "⚠️": "warning.svg",
    "⏱": "debug_play.svg",
    "⏸": "debug_pause.svg",
    "▶": "debug_play.svg",
    "🌙": "appearance.svg",
    "☀": "appearance.svg",
    "🔧": "wrench.svg",
    "🟢": "check.svg",
    "🔴": "cross.svg",
}


def emoji_svg_map() -> dict:
    """返回 emoji → SVG 文件名的映射（供文本渲染替换）。"""
    return dict(EMOJI_SVG)


def strip_emoji(text: str) -> str:
    """从文本中移除所有已映射的 emoji（用于纯文本导出/显示）。"""
    for e in sorted(EMOJI_SVG, key=len, reverse=True):
        text = text.replace(e, "")
    return text.strip()


def draw_text_with_emoji(painter: QPainter, rect: QRectF, text: str,
                         font: QFont, color: QColor, icon_size: int = 12):
    """绘制文本，遇到已映射 emoji 时用主题色 SVG 图标替代。

    返回实际使用的文本（已剔除 emoji），图标按出现顺序在文本起点依次绘制。
    注意：仅处理行首/词间 emoji，保持简单；复杂排版交给专用 widget。
    """
    painter.save()
    painter.setFont(font)
    painter.setPen(color)
    fm = QFontMetrics(font)
    x = rect.left()
    y = rect.top()
    fm_h = fm.height()
    for token in text.split(" "):
        svg = EMOJI_SVG.get(token)
        if svg:
            ic = icon(svg, icon_size)
            pm = ic.pixmap(icon_size, icon_size)
            if not pm.isNull():
                iy = y + (rect.height() - icon_size) / 2
                painter.drawPixmap(int(x), int(iy), pm)
                x += icon_size + 2
        else:
            w = fm.horizontalAdvance(token)
            painter.drawText(QRectF(x, y, w + 2, rect.height()),
                             Qt.AlignLeft | Qt.AlignVCenter, token)
            x += w + fm.horizontalAdvance(" ")
    painter.restore()


# 级别配色键
LEVEL_COLOR_KEY = {
    "DEBUG": "muted",
    "INFO": "accent_blue",
    "WARN": "accent_yellow",
    "ERROR": "accent_red",
}


# ═══════════════════════════════════════════════════════════
#  级别胶囊徽章
# ═══════════════════════════════════════════════════════════

class LevelBadge(QLabel):
    """日志级别胶囊徽章：mantle 底 + 同色 1px 描边 + 同色文字（改版：66×22 风格）。"""

    def __init__(self, level: str = "INFO", parent=None):
        super().__init__(parent)
        self.setObjectName("debugLevelBadgeChip")
        self.setAlignment(Qt.AlignCenter)
        f = QFont("Consolas", 10)
        f.setBold(True)
        self.setFont(f)
        self.setFixedHeight(22)
        self.set_level(level)

    def set_level(self, level: str):
        level = (level or "INFO").upper()
        self._level = level
        key = LEVEL_COLOR_KEY.get(level, "accent_blue")
        color = tc(key)
        self.setText(level)
        fm = QFontMetrics(self.font())
        self.setFixedWidth(max(fm.horizontalAdvance(level) + 20, 66))
        self.setStyleSheet(
            f"QLabel {{ background-color: {tc('mantle')}; color: {color}; "
            f"border: 1px solid {color}; border-radius: 5px; "
            f"padding: 0 6px; }}"
        )


# ═══════════════════════════════════════════════════════════
#  状态圆点
# ═══════════════════════════════════════════════════════════

class StatusDot(QWidget):
    """纯色/描边小圆点。"""

    def __init__(self, color_key: str = "accent_green", size: int = 7,
                 filled: bool = True, parent=None):
        super().__init__(parent)
        self._key = color_key
        self._size = size
        self._filled = filled
        self.setFixedSize(size, size)

    def set_color(self, color_key: str):
        self._key = color_key
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(tc(self._key))
        r = QRectF(0.4, 0.4, self._size - 0.8, self._size - 0.8)
        if self._filled:
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawEllipse(r)
        else:
            p.setPen(c)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)


# ═══════════════════════════════════════════════════════════
#  iOS 风格开关
# ═══════════════════════════════════════════════════════════

class StarToggle(QWidget):
    """原型规格开关：42×24、18px 滑块、1px 描边，无过渡动画。"""

    toggled = pyqtSignal(bool)

    W, H = 42, 24

    def __init__(self, checked: bool = True, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool):
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self.update()
        self.toggled.emit(checked)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setChecked(not self._checked)

    def enterEvent(self, event):
        self._hovered = True
        self.update()

    def leaveEvent(self, event):
        self._hovered = False
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        path = QPainterPath()
        path.addRoundedRect(r, (self.H - 1) / 2, (self.H - 1) / 2)
        track = QColor(tc("accent_blue" if self._checked else "toggle_off"))
        border = QColor(tc("accent_blue" if self._checked else "border"))
        p.fillPath(path, track)
        p.setPen(border)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        knob_x = self.W - 20 if self._checked else 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tc("white")))
        p.drawEllipse(QRectF(knob_x, 3, 18, 18))


# ═══════════════════════════════════════════════════════════
#  提示条（toast）
# ═══════════════════════════════════════════════════════════

class ToastBar(QFrame):
    """轻量提示条，可由外部定位。用于命令执行成功/失败提示。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugToast")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(8)
        self._dot = StatusDot("accent_green", 7)
        lay.addWidget(self._dot)
        self._title = QLabel("")
        self._title.setObjectName("debugToastTitle")
        self._title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        lay.addWidget(self._title)
        self._sub = QLabel("")
        self._sub.setObjectName("debugToastSub")
        self._sub.setFont(QFont("Microsoft YaHei", 10))
        lay.addWidget(self._sub)
        lay.addStretch()
        self.hide()

    def show_message(self, title: str, sub: str = "", ok: bool = True):
        key = "accent_green" if ok else "accent_red"
        self._dot.set_color(key)
        self._title.setText(title)
        self._sub.setText(sub)
        c = QColor(tc(key))
        self.setStyleSheet(
            f"QFrame#debugToast {{ background-color: {tc('overlay')}; "
            f"border: 1px solid {c.name()}; border-radius: 10px; }}"
        )
        self._title.setStyleSheet(
            f"QLabel {{ color: {tc(key)}; background: transparent; }}"
        )
        self._sub.setStyleSheet(
            f"QLabel {{ color: {tc('subtext')}; background: transparent; }}"
        )
        self.show()
        self.raise_()


# ═══════════════════════════════════════════════════════════
#  指标卡片
# ═══════════════════════════════════════════════════════════

class StatCard(QFrame):
    """指标卡（改版）：标签在上 / 大数字居中 / 说明在下。样式由 #debugStatCard 驱动。"""

    def __init__(self, title: str, accent_key: str = "accent_blue",
                 value: str = "0", sub: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("debugStatCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._title = title
        self._accent_key = accent_key
        self._value = value
        self._sub = sub
        self.setMinimumHeight(104)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(7)

        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("debugStatTitle")
        self._title_lbl.setFont(QFont("Microsoft YaHei", 10))
        self._title_lbl.setWordWrap(False)
        lay.addWidget(self._title_lbl)

        self._val_lbl = QLabel(value)
        self._val_lbl.setObjectName("debugStatValue")
        f = QFont("Consolas", 15, QFont.Bold)
        self._val_lbl.setFont(f)
        self._val_lbl.setMinimumHeight(26)
        lay.addWidget(self._val_lbl)

        self._sub_lbl = QLabel(sub)
        self._sub_lbl.setObjectName("debugStatSub")
        self._sub_lbl.setFont(QFont("Microsoft YaHei", 10))
        # 必须先入布局（重挂父级）再切可见性：
        # 无父 QLabel 调 setVisible(True) 会立刻把自己显示成一个独立顶层窗口，
        # 于是打开调试台时会先闪出几个只有一行字的游离小窗口。
        lay.addWidget(self._sub_lbl)
        self._sub_lbl.setVisible(bool(sub))

        self._refresh_colors()

    def _refresh_colors(self):
        self._val_lbl.setStyleSheet(
            f"QLabel {{ color: {tc(self._accent_key)}; background: transparent; }}"
        )
        self._title_lbl.setStyleSheet(
            f"QLabel {{ color: {tc('subtext')}; background: transparent; }}"
        )
        self._sub_lbl.setStyleSheet(
            f"QLabel {{ color: {tc('muted')}; background: transparent; }}"
        )

    def set_value(self, value: str):
        self._value = str(value)
        self._val_lbl.setText(self._value)

    def set_sub(self, sub: str):
        self._sub = sub
        self._sub_lbl.setText(sub)
        self._sub_lbl.setVisible(bool(sub))

    def set_accent(self, key: str):
        self._accent_key = key
        self._refresh_colors()

    def refresh_theme(self):
        self._refresh_colors()


# ═══════════════════════════════════════════════════════════
#  圆角卡片
# ═══════════════════════════════════════════════════════════

class CardFrame(QFrame):
    """圆角卡片容器，样式由 QSS 的 #debugCardFrame 驱动。"""

    def __init__(self, parent=None, radius: float = 8.0, bg_key: str = "surface"):
        super().__init__(parent)
        self.setObjectName("debugCardFrame")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._radius = radius
        self._bg_key = bg_key


# ═══════════════════════════════════════════════════════════
#  锚定下拉面板
# ═══════════════════════════════════════════════════════════

class AnchorPanel(QFrame):
    """锚定在触发按钮下方的下拉面板。

    - 作为主窗口子控件存在（不是独立窗口）
    - show_at(anchor_widget) 自动定位到锚点下方并左对齐
    - 点击外部区域自动隐藏（由主窗口 eventFilter 或 installEventFilter 处理）
    """

    def __init__(self, parent=None, width: int = 320):
        super().__init__(parent)
        self.setObjectName("debugAnchorPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(width)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(tc("base")))
        self.setGraphicsEffect(shadow)
        self.hide()

    def show_at(self, anchor: QWidget, above: bool = False):
        """锚定显示：默认在锚点下方，above=True 时在锚点上方（如命令栏按钮）。"""
        if self.parent() is None:
            return
        parent = self.parentWidget()
        self.adjustSize()
        try:
            if above:
                pt = anchor.mapTo(parent, anchor.rect().topLeft())
                x = pt.x()
                y = pt.y() - self.height() - 8
            else:
                pt = anchor.mapTo(parent, anchor.rect().bottomLeft())
                x = pt.x()
                y = pt.y() + 8
        except Exception:
            return
        # 边界钳制
        x = max(4, min(x, parent.width() - self.width() - 4))
        if y < 4:
            y = 4
        if y + self.height() > parent.height() - 4:
            y = max(4, parent.height() - self.height() - 4)
        self.move(x, y)
        self.show()
        self.raise_()


# ═══════════════════════════════════════════════════════════
#  小工具
# ═══════════════════════════════════════════════════════════

def section_label(text: str, size: int = 11, bold: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("debugSectionLabel")
    f = QFont("Microsoft YaHei", size)
    f.setBold(bold)
    lbl.setFont(f)
    lbl.setStyleSheet(f"QLabel {{ color: {tc('text')}; background: transparent; }}")
    return lbl


def muted_label(text: str, mono: bool = False) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("debugMutedLabel")
    lbl.setFont(QFont("Consolas" if mono else "Microsoft YaHei", 10))
    lbl.setStyleSheet(f"QLabel {{ color: {tc('muted')}; background: transparent; }}")
    return lbl


def panel_header(title: str, hint: str = "") -> QWidget:
    """原型统一浮层头：42px，mantle 底 + 底部分隔线。"""
    head = QWidget()
    head.setObjectName("debugPanelHead")
    head.setFixedHeight(42)
    lay = QHBoxLayout(head)
    lay.setContentsMargins(12, 0, 12, 0)
    lay.setSpacing(10)
    title_lbl = QLabel(title)
    title_lbl.setObjectName("debugPanelHeadTitle")
    title_lbl.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
    lay.addWidget(title_lbl)
    lay.addStretch()
    if hint:
        hint_lbl = QLabel(hint)
        hint_lbl.setObjectName("debugMutedHint")
        hint_lbl.setFont(QFont("Microsoft YaHei", 10))
        lay.addWidget(hint_lbl)
    return head


def panel_footer(left: QWidget = None, right: QWidget = None) -> QWidget:
    """原型统一浮层底栏：46px，左侧/右侧操作两端对齐。"""
    foot = QWidget()
    foot.setObjectName("debugPopoverFoot")
    foot.setFixedHeight(46)
    lay = QHBoxLayout(foot)
    lay.setContentsMargins(10, 0, 10, 0)
    lay.setSpacing(8)
    if left is not None:
        lay.addWidget(left)
    lay.addStretch()
    if right is not None:
        lay.addWidget(right)
    return foot


def hline() -> QFrame:
    line = QFrame()
    line.setObjectName("debugHLine")
    line.setFixedHeight(1)
    line.setStyleSheet(f"QFrame#debugHLine {{ background-color: {tc('border')}; border: none; }}")
    return line


# ═══════════════════════════════════════════════════════════
#  圆角窗口
# ═══════════════════════════════════════════════════════════

def sync_window_corners(window, maximized: bool, widgets=()):
    """切换调试台窗口的最大化圆角状态。

    窗口开了 WA_TranslucentBackground 后，QSS 的 border-radius 才真正生效；
    贴边的不透明容器（标题栏/状态栏/按钮栏）必须各自带同角度圆角，否则会把
    窗口四角盖成直角。最大化时窗口铺满屏幕，圆角会漏出桌面，需统一归零。

    QSS 用 ``[winMaximized="true"]`` 属性选择器区分两种状态，这里给窗口与
    贴边容器同步属性并重算样式（动态属性变化不会自动触发重新匹配）。
    """
    state = "true" if maximized else "false"
    for w in (window, *widgets):
        if w is None or w.property("winMaximized") == state:
            continue
        w.setProperty("winMaximized", state)
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()
