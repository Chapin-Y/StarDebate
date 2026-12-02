"""
设置页通用工具函数

提供多个设置页共用的辅助函数，消除约 page 与 api_config 等页面间的重复代码。
"""

import logging

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from siui.components.widgets import SiLabel
from siui.core import SiColor
from siui.components.container import SiPanelCard
from siui.gui.font import SiFont

from components.theme.theme_colors import tc

_logger = logging.getLogger("StarDebate.settings.page_utils")


def safe_set_style_data(target, attr, color_str: str):
    """安全设置 SiUI style_data 属性，失败时静默跳过。"""
    try:
        setattr(target.style_data, attr, QColor(color_str))
    except Exception:
        _logger.warning("无法设置 style_data.%s", attr, exc_info=True)


def safe_create_card(page) -> QWidget | None:
    """尝试创建 SiPanelCard，失败时返回 None。"""
    try:
        card = SiPanelCard(page, direction=QBoxLayout.TopToBottom)
        safe_set_style_data(card, "background_fore_color", tc("surface"))
        safe_set_style_data(card, "background_back_color", tc("surface"))
        cl = card.layout()
        if cl is not None and hasattr(cl, "setSpacing"):
            cl.setSpacing(0)
        if hasattr(card, "muteStretchWidget"):
            card.muteStretchWidget()
        card.setContentsMargins(20, 18, 20, 18)
        return card
    except Exception:
        _logger.exception("创建 SiPanelCard 失败")
        return None


def add_silabel(parent, text: str, color_key=SiColor.TEXT_B,
                word_wrap: bool = False, min_height: int | None = None,
                font_size: int | None = None) -> SiLabel | None:
    """添加带 fallback 的 SiLabel，支持自定义字号。"""
    try:
        lbl = SiLabel(parent)
        lbl.setText(text)
        lbl.setTextColor(lbl.getColor(color_key))
        lbl.setStyleSheet("background: transparent;")
        if font_size is not None:
            lbl.setFont(SiFont.getFont(size=font_size))
        if word_wrap:
            lbl.setWordWrap(True)
        if min_height is not None:
            lbl.setMinimumHeight(min_height)
        # SiPanelCard.addWidget() 或父容器的 layout().addWidget()
        if hasattr(parent, "addWidget"):
            parent.addWidget(lbl)
        elif parent.layout() is not None:
            parent.layout().addWidget(lbl)
        return lbl
    except Exception:
        _logger.warning("SiLabel(%s) 创建失败", text[:20], exc_info=True)
        return None


def make_transparent_row(parent) -> QWidget:
    """创建透明背景的行容器。"""
    row = QWidget(parent)
    row.setAttribute(Qt.WA_StyledBackground, True)
    row.setStyleSheet("background: transparent;")
    return row


def add_subheading(parent, text: str) -> SiLabel | None:
    """添加带前置间距的次级标题，用于分隔卡片内的功能分组。"""
    container = QWidget(parent)
    container.setAttribute(Qt.WA_StyledBackground, True)
    container.setStyleSheet("background: transparent;")
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 18, 0, 4)
    layout.setSpacing(0)
    label = SiLabel(container)
    label.setText(text)
    label.setTextColor(tc("accent_blue"))
    label.setFont(SiFont.getFont(size=13))
    label.setStyleSheet("background: transparent;")
    label.setFixedHeight(22)
    layout.addWidget(label)
    if hasattr(parent, "addWidget"):
        parent.addWidget(container)
    elif parent.layout() is not None:
        parent.layout().addWidget(container)
    return label


def add_log_switch_row(card, label_text: str, checked: bool,
                       description: str = ""):
    """构建日志设置专用开关行：主说明与次级描述在左侧纵向排列。"""
    row = make_transparent_row(card)
    row_layout = QHBoxLayout(row)
    row_layout.setContentsMargins(0, 10, 0, 4)
    row_layout.setSpacing(12)

    text_container = QWidget(row)
    text_container.setAttribute(Qt.WA_StyledBackground, True)
    text_container.setStyleSheet("background: transparent;")
    text_layout = QVBoxLayout(text_container)
    text_layout.setContentsMargins(0, 0, 0, 0)
    text_layout.setSpacing(2)

    label = SiLabel(text_container)
    label.setText(label_text)
    label.setTextColor(tc("text"))
    label.setFont(SiFont.getFont(size=14))
    label.setStyleSheet("background: transparent;")
    label.setFixedHeight(24)
    text_layout.addWidget(label)

    if description:
        desc = SiLabel(text_container)
        desc.setText(description)
        desc.setTextColor(desc.getColor(SiColor.TEXT_C))
        desc.setFont(SiFont.getFont(size=12))
        desc.setStyleSheet("background: transparent;")
        desc.setWordWrap(True)
        text_layout.addWidget(desc)

    row_layout.addWidget(text_container, stretch=1)

    from siui.components.button import SiSwitchRefactor
    sw = SiSwitchRefactor(row)
    sw.setChecked(checked)
    sw._progress = 1.0 if checked else 0.0
    accent_color = tc("accent_blue")
    safe_set_style_data(sw, "background_color_starting", accent_color)
    safe_set_style_data(sw, "background_color_ending", accent_color)
    safe_set_style_data(sw, "frame_color", tc("border"))
    safe_set_style_data(sw, "thumb_color_checked", "white")
    safe_set_style_data(sw, "thumb_color_unchecked", tc("muted"))
    row_layout.addWidget(sw, alignment=Qt.AlignVCenter)
    card.addWidget(row)
    return sw


def add_advanced_field(parent, title: str, widget) -> None:
    """将阈值输入框归入高级选项分组，并提供明显的区块起点。"""
    add_subheading(parent, f"── 高级选项 · {title} ──")
    parent.addWidget(widget)


def make_sep() -> QFrame:
    """创建水平分隔线。"""
    sep = QFrame()
    sep.setFrameShape(QFrame.HLine)
    sep.setStyleSheet(f"color: {tc('border')};")
    sep.setFixedHeight(2)
    return sep
