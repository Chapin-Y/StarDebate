"""设置页 Fluent UI 公共组件。"""

from .icons import invalidate_cache as invalidate_icon_cache
from .icons import page_icon
from .kit import (
    ButtonRow,
    ComboBoxRow,
    DoubleSpinBoxRow,
    FluentSettingCardGroup,
    LineEditRow,
    SettingsPageBase,
    SpinBoxRow,
    add_row,
    button_row,
    card_group,
    combo_row,
    double_spin_row,
    hint_label,
    info_row,
    line_edit_row,
    spin_row,
    switch_row,
)
from .nav import FluentSettingsNav
from .theme_bridge import apply_theme, current_mode, invalidate_cache

__all__ = [
    "ButtonRow",
    "ComboBoxRow",
    "DoubleSpinBoxRow",
    "FluentSettingCardGroup",
    "FluentSettingsNav",
    "LineEditRow",
    "SettingsPageBase",
    "SpinBoxRow",
    "add_row",
    "apply_theme",
    "button_row",
    "card_group",
    "combo_row",
    "current_mode",
    "double_spin_row",
    "hint_label",
    "info_row",
    "invalidate_cache",
    "invalidate_icon_cache",
    "line_edit_row",
    "page_icon",
    "spin_row",
    "switch_row",
]
