"""WelcomeGuideComponents — 引导页可复用的卡片和 SVG 渲染组件。

包含：
  - render_svg_themed()   主题色着色 SVG
  - resolve_icon_path()   icon/common 优先、icon/welcome_guide 兜底
  - ClickableCard()       功能速览可点击卡片
  - GuideStepCard()       快速上手步骤卡片（原生控件 + 真按钮）
  - WelcomeVersionBadge() 左上角常驻「最近编辑版本」悬浮卡片
"""

import os

from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QGraphicsDropShadowEffect, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal, QRectF, QPointF
from PyQt5.QtGui import (
    QPainter, QColor, QPixmap, QFont, QFontMetrics, QPen, QPolygonF,
)
from PyQt5.QtSvg import QSvgRenderer

from components.theme.theme_colors import tc
from components.resources.res_path import get_resource_root
from components.widgets.star_button import StarButton
from components.graphics.svg_renderer import SvgRenderer


# 「最近编辑版本」——欢迎页（除更新日志外 4 页）最近一次改版的版本号，写死展示
WELCOME_GUIDE_EDITED_VERSION = "v6.7.0-beta5"


def render_svg_themed(svg_path, size=28, color_key="accent_blue"):
    """渲染 SVG 到 QPixmap，主题色着色。"""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    r = QSvgRenderer(svg_path)
    if not r.isValid():
        return pix
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    if p.isActive():
        r.render(p, QRectF(0, 0, size, size))
    p.end()
    tinted = QPixmap(size, size)
    tinted.fill(Qt.transparent)
    p = QPainter(tinted)
    p.setRenderHint(QPainter.Antialiasing)
    if p.isActive():
        p.drawPixmap(0, 0, pix)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(0, 0, size, size, QColor(tc(color_key, "#2E6DDE")))
    p.end()
    return tinted


def resolve_icon_path(svg_name: str) -> str:
    """按 icon/common → icon/welcome_guide 顺序查找 SVG。

    历史遗留：material / expand / tournament 三张图标只存在于
    icon/welcome_guide/，旧代码写死 icon/common/ 导致卡片显示「?」。
    """
    root = get_resource_root()
    for sub in ("common", "welcome_guide"):
        path = os.path.join(root, "icon", sub, svg_name)
        if os.path.isfile(path):
            return path
    return ""


def _make_shadow(widget, blur=18, dy=4, alpha=42):
    """给卡片挂柔和阴影（深浅主题共用，靠透明度适配）。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)
    return effect


class ClickableCard(QFrame):
    """可点击的功能卡片。"""

    clicked = pyqtSignal(str)

    def __init__(self, svg_name, title, desc, action):
        super().__init__()
        self._action = action
        self._svg_path = resolve_icon_path(svg_name)
        self.setObjectName("welcomeCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(152, 140)
        self.setToolTip(f"{title} — {desc}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignCenter)

        self._icon_lbl = QLabel()
        self._icon_lbl.setObjectName("welcomeCardIcon")
        self._icon_lbl.setFixedSize(34, 34)
        self._icon_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._icon_lbl, 0, Qt.AlignCenter)

        t = QLabel(title)
        t.setObjectName("welcomeCardTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t, 0, Qt.AlignCenter)

        d = QLabel(desc)
        d.setObjectName("welcomeCardDesc")
        d.setAlignment(Qt.AlignCenter)
        d.setWordWrap(True)
        lay.addWidget(d, 0, Qt.AlignCenter)

        self.refresh_theme()

    def refresh_theme(self):
        """主题切换后重渲染图标（文字颜色由 QSS 负责）。"""
        if self._svg_path:
            self._icon_lbl.setPixmap(render_svg_themed(self._svg_path, 32))
        else:
            self._icon_lbl.setText("?")
        self._icon_lbl.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._action)
        super().mousePressEvent(event)


class GuideStepCard(QFrame):
    """快速上手步骤卡片 — 原生控件，跳转为真实按钮。"""

    jump = pyqtSignal(str)

    def __init__(self, number: int, title: str, desc: str,
                 button_text: str, action: str):
        super().__init__()
        self._action = action
        self.setObjectName("welcomeStepCard")

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)

        num = QLabel(str(number))
        num.setObjectName("welcomeStepNum")
        num.setFixedSize(36, 36)
        num.setAlignment(Qt.AlignCenter)
        h.addWidget(num, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(4)
        col.setContentsMargins(0, 0, 0, 0)

        t = QLabel(title)
        t.setObjectName("welcomeStepTitle")
        col.addWidget(t)

        d = QLabel(desc)
        d.setObjectName("welcomeStepDesc")
        d.setWordWrap(True)
        col.addWidget(d)

        h.addLayout(col, 1)

        self._btn = StarButton(button_text, layout_mode="text_only",
                               accent=tc("accent_blue"))
        self._btn.setObjectName("welcomeStepJumpBtn")
        # 先设字号让 StarButton 按新字号算理想宽度，再按字体高度锁高度
        btn_font = QFont("Microsoft YaHei", 11)
        self._btn.setFont(btn_font)
        self._btn.setFixedHeight(max(34, QFontMetrics(btn_font).height() + 16))
        self._btn.setMinimumWidth(120)
        self._btn.clicked.connect(self._emit_jump)
        h.addWidget(self._btn, 0, Qt.AlignVCenter)

    def _emit_jump(self):
        self.jump.emit(self._action)

    def refresh_theme(self):
        """主题切换后刷新按钮绘制（accent 色两套主题一致）。"""
        self._btn.update()


class WelcomeVersionBadge(QFrame):
    """左上角常驻悬浮版本卡片 — 最近编辑版本（写死）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icon_size = 44
        self.setObjectName("welcomeVersionCard")
        self.setAttribute(Qt.WA_StyledBackground, True)

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 12, 18, 12)
        h.setSpacing(12)

        self._icon_lbl = QLabel()
        self._icon_lbl.setObjectName("welcomeVersionIcon")
        self._icon_lbl.setFixedSize(self._icon_size, self._icon_size)
        self._icon_lbl.setAlignment(Qt.AlignCenter)
        h.addWidget(self._icon_lbl, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(0)
        col.setContentsMargins(0, 0, 0, 0)

        # 显式设置字号，便于按字体度量反推卡片宽高（避免长版本号被截断）
        label_font = QFont("Microsoft YaHei", 10)
        value_font = QFont("Microsoft YaHei", 13)
        value_font.setBold(True)

        label = QLabel("最近编辑版本")
        label.setObjectName("welcomeVersionLabel")
        label.setFont(label_font)
        col.addWidget(label)

        value = QLabel(WELCOME_GUIDE_EDITED_VERSION)
        value.setObjectName("welcomeVersionValue")
        value.setFont(value_font)
        col.addWidget(value)

        h.addLayout(col, 1)

        fm_label = QFontMetrics(label_font)
        fm_value = QFontMetrics(value_font)
        text_w = max(fm_label.horizontalAdvance(label.text()),
                     fm_value.horizontalAdvance(value.text()))
        card_w = 14 + self._icon_size + 12 + text_w + 18
        card_h = max(84, fm_label.height() + fm_value.height() + 32)
        self.setFixedSize(card_w, card_h)

        _make_shadow(self, blur=18, dy=4, alpha=46)
        self.refresh_theme()

    def refresh_theme(self):
        """原生色渲染应用 Logo（不跟随 mono 着色）。"""
        logo = os.path.join(get_resource_root(), "icon", "common", "main.svg")
        if os.path.isfile(logo):
            self._icon_lbl.setPixmap(
                SvgRenderer.render(logo, self._icon_size, mode="native")
            )
        self._icon_lbl.update()


class _CheckIndicator(QWidget):
    """复选框方块：选中时绿底白勾，未选中时描边方框。"""

    def __init__(self, owner, size=20, parent=None):
        super().__init__(parent)
        self._owner = owner
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        rect = QRectF(1.0, 1.0, w - 2.0, w - 2.0)

        if self._owner.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(tc("accent_green")))
            painter.drawRoundedRect(rect, 4, 4)

            pen = QPen(QColor("#FFFFFF"), 2.4)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            s = w / 20.0
            points = [
                QPointF(5.0 * s, 10.3 * s),
                QPointF(8.6 * s, 13.8 * s),
                QPointF(15.0 * s, 6.8 * s),
            ]
            painter.drawPolyline(QPolygonF(points))
        else:
            border = tc("accent_blue") if self._owner.isHovered() else tc("border")
            painter.setPen(QPen(QColor(border), 1.2))
            painter.setBrush(QColor(tc("base")))
            painter.drawRoundedRect(rect, 4, 4)
        painter.end()


class GuideCheckBox(QWidget):
    """自绘复选框 — 选中时保证白色对勾完整显示（替代 QCheckBox::indicator）。"""

    toggled = pyqtSignal(bool)

    def __init__(self, text: str, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("welcomeDontShowCheck")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(8)

        self._indicator = _CheckIndicator(self, 20)
        lay.addWidget(self._indicator, 0, Qt.AlignVCenter)

        self._label = QLabel(text)
        self._label.setObjectName("welcomeDontShowText")
        self._label.setFont(QFont("Microsoft YaHei", 10))
        lay.addWidget(self._label, 0, Qt.AlignVCenter)

    def isChecked(self) -> bool:
        return self._checked

    def isHovered(self) -> bool:
        return self._hovered

    def setChecked(self, checked: bool):
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self._indicator.update()
            self.toggled.emit(self._checked)

    def toggle(self):
        self.setChecked(not self._checked)

    def refresh_theme(self):
        self._indicator.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle()
            event.accept()
            return
        super().mousePressEvent(event)

    def enterEvent(self, event):
        self._hovered = True
        self._indicator.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._indicator.update()
        super().leaveEvent(event)
