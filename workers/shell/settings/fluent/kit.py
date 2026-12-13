"""Fluent 设置页公共骨架与无自动持久化的控件工厂。

所有工厂都显式使用 ``configItem=None``：Fluent 的 *SettingCard 一旦拿到
ConfigItem 就会读写 qfluentwidgets 自己的配置文件，这与 StarDebate 现有的
``PAGE_CONFIG.save_path`` + ``collect_config()`` 契约冲突。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Sequence

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    DoubleSpinBox,
    LineEdit,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    SettingCard,
    SettingCardGroup,
    SpinBox,
    SwitchSettingCard,
    TitleLabel,
)

from components.theme.theme_colors import tc

from .icons import page_icon

_logger = logging.getLogger("StarDebate.settings.fluent")

DEFAULT_ICON = "form.svg"


def _prepare_card(card: SettingCard) -> SettingCard:
    """解除 SettingCard 的固定高度、放大字号并允许描述换行。"""
    card.setMinimumHeight(96)
    card.setMaximumHeight(16777215)
    card.iconLabel.setFixedSize(24, 24)
    card.contentLabel.setWordWrap(True)
    card.contentLabel.setTextFormat(Qt.PlainText)
    card.contentLabel.setMinimumWidth(360)
    card.titleLabel.setTextFormat(Qt.PlainText)
    card.titleLabel.setStyleSheet(
        f"font-size: 18px; font-weight: 600; color: {tc('text')};"
        " background: transparent;"
    )
    card.contentLabel.setStyleSheet(
        f"font-size: 14px; color: {tc('subtext')}; background: transparent;"
    )
    card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
    # Fluent 默认把标题/描述区放在末尾 stretch 之前且不给 stretch，
    # 文字区只拿到 sizeHint 宽度，右侧控件一宽就提前换行。
    # 让文字列吃掉剩余宽度，右侧控件保持自身宽度。
    for index in range(card.hBoxLayout.count()):
        item = card.hBoxLayout.itemAt(index)
        if item.spacerItem() is not None:
            card.hBoxLayout.setStretch(index, 0)
    card.hBoxLayout.setStretchFactor(card.vBoxLayout, 1)
    return card


class FluentSettingCardGroup(SettingCardGroup):
    """让布局系统能读到卡片组的真实内容高度。"""

    def sizeHint(self) -> QSize:
        width = max(self.width(), 600)
        height = self.cardLayout.heightForWidth(width) + 46
        return QSize(width, max(height, self.minimumHeight()))

    def minimumSizeHint(self) -> QSize:
        return QSize(240, 60)


class SettingsPageBase(QWidget):
    """设置页骨架：页标题、描述和卡片分组容器。"""

    def __init__(self, parent=None, title: str = "", description: str = ""):
        super().__init__(parent)
        self.setObjectName("fluentSettingsPage")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 24)
        outer.setSpacing(12)

        if title:
            label = TitleLabel(self)
            label.setText(title)
            outer.addWidget(label)

        if description:
            desc = BodyLabel(self)
            desc.setText(description)
            desc.setWordWrap(True)
            outer.addWidget(desc)

        self.content_layout = QVBoxLayout()
        self.content_layout.setContentsMargins(0, 8, 0, 0)
        self.content_layout.setSpacing(16)
        outer.addLayout(self.content_layout)
        # 页面被 QScrollArea 拉高时，多余空间必须落在底部，
        # 否则 QVBoxLayout 会把它均分到标题与内容之间，造成内容整体下移。
        outer.addStretch(1)

        self._logger = _logger

    def add_group(self, title: str) -> FluentSettingCardGroup:
        group = FluentSettingCardGroup(title, self)
        self.content_layout.addWidget(group)
        return group

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        self.content_layout.addWidget(widget, stretch)

    def content_height_hint(self) -> int:
        layout = self.layout()
        if layout is None:
            return super().sizeHint().height()
        layout.invalidate()
        layout.activate()
        return max(layout.sizeHint().height(), 100)

    def sizeHint(self) -> QSize:
        return QSize(760, self.content_height_hint())

    def minimumSizeHint(self) -> QSize:
        return QSize(360, 100)

    def on_page_activated(self) -> None:
        """页面被选中时的轻量刷新钩子。"""


def card_group(title: str, parent=None) -> FluentSettingCardGroup:
    return FluentSettingCardGroup(title, parent)


def info_row(icon_name: str, title: str, content: str = "") -> SettingCard:
    """只读信息行，应用与设置行一致的尺寸与字号。"""
    card = SettingCard(page_icon(icon_name or DEFAULT_ICON), title, content or None)
    return _prepare_card(card)


def add_row(group: FluentSettingCardGroup, row: QWidget) -> QWidget:
    group.addSettingCard(row)
    return row


def switch_row(icon_name: str, title: str, description: str = "",
               checked: bool = False,
               on_changed: Callable[[bool], None] | None = None) -> SwitchSettingCard:
    card = _prepare_card(
        SwitchSettingCard(
            page_icon(icon_name or DEFAULT_ICON),
            title,
            description or None,
            configItem=None,
        )
    )
    card.setChecked(bool(checked))
    if on_changed is not None:
        card.checkedChanged.connect(on_changed)
    return card


class ComboBoxRow(SettingCard):
    valueChanged = pyqtSignal(object)

    def __init__(self, icon_name: str, title: str, description: str = "",
                 options: Sequence[Any] = (), current: Any = None):
        super().__init__(page_icon(icon_name or DEFAULT_ICON), title, description or None)
        _prepare_card(self)
        self.comboBox = ComboBox(self)
        self.comboBox.setFixedHeight(54)
        self.comboBox.setFixedWidth(220)
        for option in options:
            self.comboBox.addItem(str(option), userData=option)
        index = self.comboBox.findData(current)
        if index >= 0:
            self.comboBox.setCurrentIndex(index)
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.comboBox.currentIndexChanged.connect(self._emit_value)

    def _emit_value(self, _index: int) -> None:
        self.valueChanged.emit(self.comboBox.currentData())

    def value(self) -> Any:
        return self.comboBox.currentData()


class SpinBoxRow(SettingCard):
    valueChanged = pyqtSignal(int)

    def __init__(self, icon_name: str, title: str, description: str = "",
                 value: int = 0, minimum: int = 0, maximum: int = 100,
                 step: int = 1, suffix: str = ""):
        super().__init__(page_icon(icon_name or DEFAULT_ICON), title, description or None)
        _prepare_card(self)
        self.spinBox = SpinBox(self)
        self.spinBox.setFixedHeight(54)
        self.spinBox.setFixedWidth(170)
        self.spinBox.setRange(minimum, maximum)
        self.spinBox.setSingleStep(step)
        self.spinBox.setValue(value)
        if suffix:
            self.spinBox.setSuffix(suffix)
        self.hBoxLayout.addWidget(self.spinBox, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.spinBox.valueChanged.connect(self.valueChanged.emit)

    def value(self) -> int:
        return self.spinBox.value()


class DoubleSpinBoxRow(SettingCard):
    valueChanged = pyqtSignal(float)

    def __init__(self, icon_name: str, title: str, description: str = "",
                 value: float = 0.0, minimum: float = 0.0,
                 maximum: float = 100.0, decimals: int = 2,
                 step: float = 0.1, suffix: str = ""):
        super().__init__(page_icon(icon_name or DEFAULT_ICON), title, description or None)
        _prepare_card(self)
        self.spinBox = DoubleSpinBox(self)
        self.spinBox.setFixedHeight(54)
        self.spinBox.setFixedWidth(170)
        self.spinBox.setRange(minimum, maximum)
        self.spinBox.setDecimals(decimals)
        self.spinBox.setSingleStep(step)
        self.spinBox.setValue(value)
        if suffix:
            self.spinBox.setSuffix(suffix)
        self.hBoxLayout.addWidget(self.spinBox, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.spinBox.valueChanged.connect(self.valueChanged.emit)

    def value(self) -> float:
        return self.spinBox.value()


class LineEditRow(SettingCard):
    textChanged = pyqtSignal(str)

    def __init__(self, icon_name: str, title: str, description: str = "",
                 text: str = "", placeholder: str = "",
                 password: bool = False, read_only: bool = False):
        super().__init__(page_icon(icon_name or DEFAULT_ICON), title, description or None)
        _prepare_card(self)
        edit_type = PasswordLineEdit if password else LineEdit
        self.lineEdit = edit_type(self)
        self.lineEdit.setText(text)
        self.lineEdit.setPlaceholderText(placeholder)
        self.lineEdit.setReadOnly(read_only)
        self.lineEdit.setFixedHeight(54)
        self.lineEdit.setMinimumWidth(340)
        self.lineEdit.setMaximumWidth(520)
        self.hBoxLayout.addWidget(self.lineEdit, 1, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.lineEdit.textChanged.connect(self.textChanged.emit)

    def text(self) -> str:
        return self.lineEdit.text()


class ButtonRow(SettingCard):
    clicked = pyqtSignal()

    def __init__(self, icon_name: str, title: str, description: str = "",
                 text: str = "确定", primary: bool = False, button_type=None):
        """button_type：传入按钮类（如 components.widgets.loading_button.LoadingPushButton）
        可替换默认实现；缺省 None 时沿用 primary 选择逻辑。"""
        super().__init__(page_icon(icon_name or DEFAULT_ICON), title, description or None)
        _prepare_card(self)
        if button_type is None:
            button_type = PrimaryPushButton if primary else PushButton
        self.button = button_type(text, self)
        self.button.setFixedHeight(54)
        self.button.setMinimumWidth(150)
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.button.clicked.connect(self.clicked.emit)

    def set_loading(self, loading: bool) -> None:
        """透传给支持转圈态的按钮；不支持时静默忽略。"""
        setter = getattr(self.button, "set_loading", None)
        if callable(setter):
            setter(bool(loading))

    def is_loading(self) -> bool:
        getter = getattr(self.button, "is_loading", None)
        return bool(getter()) if callable(getter) else False


def combo_row(icon_name: str, title: str, description: str = "",
              options: Sequence[Any] = (), current: Any = None) -> ComboBoxRow:
    return ComboBoxRow(icon_name, title, description, options, current)


def spin_row(icon_name: str, title: str, description: str = "",
             value: int = 0, minimum: int = 0, maximum: int = 100,
             step: int = 1, suffix: str = "") -> SpinBoxRow:
    return SpinBoxRow(icon_name, title, description, value, minimum, maximum, step, suffix)


def double_spin_row(icon_name: str, title: str, description: str = "",
                    value: float = 0.0, minimum: float = 0.0,
                    maximum: float = 100.0, decimals: int = 2,
                    step: float = 0.1, suffix: str = "") -> DoubleSpinBoxRow:
    return DoubleSpinBoxRow(
        icon_name, title, description, value, minimum, maximum, decimals, step, suffix
    )


def line_edit_row(icon_name: str, title: str, description: str = "",
                  text: str = "", placeholder: str = "",
                  password: bool = False, read_only: bool = False) -> LineEditRow:
    return LineEditRow(
        icon_name, title, description, text, placeholder, password, read_only
    )


def button_row(icon_name: str, title: str, description: str = "",
               text: str = "确定", primary: bool = False,
               button_type=None) -> ButtonRow:
    """button_type：可选按钮类（如 LoadingPushButton），缺省 None 按 primary 选择。"""
    return ButtonRow(icon_name, title, description, text, primary, button_type)


def hint_label(text: str, parent=None) -> CaptionLabel:
    label = CaptionLabel(text, parent)
    label.setWordWrap(True)
    return label
