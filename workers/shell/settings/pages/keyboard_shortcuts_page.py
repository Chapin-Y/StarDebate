"""快捷键设置页（Fluent）：浏览、搜索、录制与重置快捷键。"""

from __future__ import annotations

import logging
import traceback

from PyQt5.QtCore import QSize, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, PushButton, SearchLineEdit, StrongBodyLabel

from components.theme.theme_colors import tc
from workers.shell.settings.fluent import SettingsPageBase

_logger = logging.getLogger("StarDebate.settings.keyboard_shortcuts")

PAGE_INFO = {
    "id": "keyboard_shortcuts",
    "name": "快捷键",
    "icon": "keyboard.svg",
    "order": 45,
    "author": "StarDebate",
    "version": "2.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "",
    # collect_config() 会调用 ShortcutManager.save_config()；框架随后因
    # save_path 为空跳过文件写入，但保存按钮已能触发快捷键落盘。
    "auto_save": True,
}


def get_default_config() -> dict:
    return {}


class KeyRecorderButton(PushButton):
    """点击进入录键模式，捕获键盘组合键。"""

    key_recorded = pyqtSignal(str)

    def __init__(self, current_keys: str, parent=None):
        super().__init__(parent)
        self._current_keys = current_keys
        self._recording = False
        self.setFixedHeight(36)
        self.setMinimumWidth(160)
        self.clicked.connect(self._toggle_recording)
        self.setText(current_keys if current_keys else "点击录制")

    def setText(self, text: str):
        super().setText(text)
        # 组合键长度差异大（Ctrl+C ~ Ctrl+Shift+Alt+X），按文字宽度自适应，
        # 避免固定宽度导致文字被截断。
        if hasattr(self, "fontMetrics"):
            width = self.fontMetrics().horizontalAdvance(text) + 48
            self.setMinimumWidth(max(160, width))

    def _toggle_recording(self):
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        self._recording = True
        self.setText("按下组合键...")
        self.setStyleSheet(
            f"background-color: {tc('accent_green')};"
            f"color: {tc('base')}; border: none;"
        )
        self.grabKeyboard()
        self.setFocus()

    def _stop_recording(self):
        self._recording = False
        self.releaseKeyboard()
        self.setText(self._current_keys if self._current_keys else "点击录制")
        self.setStyleSheet("")

    def keyPressEvent(self, event: QKeyEvent):
        if not self._recording:
            super().keyPressEvent(event)
            return
        from workers.shell.shortcuts.shortcut_manager import key_event_to_sequence
        sequence = key_event_to_sequence(event)
        if sequence is None:
            return
        self._current_keys = sequence
        self._stop_recording()
        self.setText(sequence)
        self.key_recorded.emit(sequence)

    def focusOutEvent(self, event):
        if self._recording:
            self._stop_recording()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        if self._recording:
            self._stop_recording()
        super().hideEvent(event)

    def set_current_keys(self, keys: str):
        self._current_keys = keys
        if not self._recording:
            self.setText(keys if keys else "点击录制")


class ShortcutRow(QWidget):
    """单行快捷键条目：功能名 + 当前键位 + 录制 + 重置。"""

    shortcut_changed = pyqtSignal(str, str)
    shortcut_reset = pyqtSignal(str)

    def __init__(self, data: dict, parent=None):
        super().__init__(parent)
        self._data = data
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(12)

        description = data.get("description", "")
        source = data.get("source", "")
        if source.startswith("plugin:"):
            description = f"[{source.split(':', 1)[1]}] {description}"
        self._description_label = BodyLabel(description)
        self._description_label.setWordWrap(True)
        self._description_label.setMinimumWidth(180)
        layout.addWidget(self._description_label, 1)

        self._keys_label = BodyLabel()
        self._keys_label.setMinimumWidth(160)
        self._keys_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._keys_label)

        self._recorder = KeyRecorderButton(data.get("keys", ""), self)
        self._recorder.key_recorded.connect(self._on_recorded)
        layout.addWidget(self._recorder, 0)

        reset_button = PushButton("重置", self)
        reset_button.setFixedSize(76, 36)
        reset_button.clicked.connect(lambda: self.shortcut_reset.emit(self._data["id"]))
        layout.addWidget(reset_button)
        self.update_display(data.get("keys", ""), data.get("has_conflict", False))

    def _on_recorded(self, keys: str):
        self._keys_label.setText(keys)
        self._keys_label.setStyleSheet(f"color: {tc('accent_green')};")
        self.shortcut_changed.emit(self._data["id"], keys)

    @property
    def shortcut_id(self) -> str:
        return self._data["id"]

    def update_display(self, keys: str, has_conflict: bool = False):
        self._data["keys"] = keys
        self._data["has_conflict"] = has_conflict
        self._keys_label.setText(keys if keys else "(未设置)")
        color = tc("accent_red") if has_conflict else tc("text")
        self._keys_label.setStyleSheet(f"color: {color};")
        self._recorder.set_current_keys(keys)


class ShortcutCard(CardWidget):
    """分类卡片，向布局系统报告真实内容高度。"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title_label = StrongBodyLabel(title)
        self.title_label.setStyleSheet("font-weight: bold;")
        self.rows_layout = QVBoxLayout(self)
        self.rows_layout.setContentsMargins(20, 16, 20, 16)
        self.rows_layout.setSpacing(2)
        self.rows_layout.addWidget(self.title_label)

    def sizeHint(self) -> QSize:
        return QSize(720, self.layout().sizeHint().height() + 8)

    def minimumSizeHint(self) -> QSize:
        return QSize(360, 60)


class KeyboardShortcutsPage(SettingsPageBase):
    """快捷键页面主体。"""

    def __init__(self, parent_dialog, current_config: dict):
        super().__init__(parent_dialog, "快捷键", "浏览、搜索、录制修改所有快捷键")
        self._parent_dialog = parent_dialog
        self._current_config = current_config
        self._rows: dict[str, ShortcutRow] = {}
        self._cards: dict[str, ShortcutCard] = {}

        search_row = QWidget(self)
        search_layout = QHBoxLayout(search_row)
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.setSpacing(8)
        self._search_input = SearchLineEdit(search_row)
        self._search_input.setPlaceholderText("搜索功能、快捷键或分类...")
        self._search_input.setFixedHeight(36)
        self._search_input.textChanged.connect(self._on_search_changed)
        search_layout.addWidget(self._search_input, 1)
        reset_all_button = PushButton("全部重置", search_row)
        reset_all_button.setFixedSize(132, 36)
        reset_all_button.clicked.connect(self._on_reset_all)
        search_layout.addWidget(reset_all_button)
        self.add_widget(search_row)

        self._cards_layout = QVBoxLayout()
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(12)
        self.content_layout.addLayout(self._cards_layout)
        self._load_shortcuts()

    def _load_shortcuts(self):
        from workers.shell.shortcuts import get_shortcut_manager
        manager = get_shortcut_manager()
        shortcuts = manager.get_all_shortcuts()
        conflicts = manager.get_conflicts()
        conflict_ids = set()
        for first, second in conflicts:
            conflict_ids.add(first)
            conflict_ids.add(second)

        for row in self._rows.values():
            row.deleteLater()
        self._rows.clear()
        while self._cards_layout.count():
            item = self._cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._cards.clear()

        groups: dict[str, list[dict]] = {}
        for shortcut in shortcuts:
            shortcut["has_conflict"] = shortcut["id"] in conflict_ids
            groups.setdefault(shortcut.get("category") or "其他", []).append(shortcut)

        for category in sorted(groups):
            card = ShortcutCard(category, self)
            for shortcut in groups[category]:
                row = ShortcutRow(shortcut, card)
                row.shortcut_changed.connect(self._on_shortcut_changed)
                row.shortcut_reset.connect(self._on_shortcut_reset)
                self._rows[shortcut["id"]] = row
                card.rows_layout.addWidget(row)
            self._cards[category] = card
            self._cards_layout.addWidget(card)
        self._on_search_changed(self._search_input.text())

    def _on_search_changed(self, text: str):
        query = text.strip().lower()
        matched_categories = set()
        for shortcut_id, row in self._rows.items():
            data = row._data
            haystack = " ".join((
                data.get("description", ""),
                data.get("keys", ""),
                data.get("category", ""),
                data.get("source", ""),
            )).lower()
            matched = not query or query in haystack
            row.setVisible(matched)
            if matched:
                matched_categories.add(data.get("category") or "其他")
        # 不能用 row.isVisible() 判断：页面首次构建时父级尚未显示，
        # 所有行都是不可见，会把分类卡片全部隐藏且不再恢复。
        for category, card in self._cards.items():
            card.setVisible(category in matched_categories)
        QTimer.singleShot(0, self._refresh_height)

    def _refresh_height(self):
        dialog = self._parent_dialog
        if dialog is not None and hasattr(dialog, "refresh_content_height"):
            dialog.refresh_content_height()

    def _on_shortcut_changed(self, shortcut_id: str, new_keys: str):
        try:
            from workers.shell.shortcuts import get_shortcut_manager
            manager = get_shortcut_manager()
            manager.update_shortcut_keys(shortcut_id, new_keys)
            self._refresh_conflict_states()
        except Exception:
            _logger.exception("更新快捷键失败: %s", shortcut_id)

    def _on_shortcut_reset(self, shortcut_id: str):
        try:
            from workers.shell.shortcuts import get_shortcut_manager
            manager = get_shortcut_manager()
            manager.reset_to_default(shortcut_id)
            row = self._rows.get(shortcut_id)
            if row is not None:
                row.update_display(manager.get_effective_keys(shortcut_id))
            self._refresh_conflict_states()
        except Exception:
            _logger.exception("重置快捷键失败: %s", shortcut_id)

    def _on_reset_all(self):
        try:
            from workers.shell.shortcuts import get_shortcut_manager
            manager = get_shortcut_manager()
            manager.reset_all_defaults()
            for shortcut_id, row in self._rows.items():
                row.update_display(manager.get_effective_keys(shortcut_id))
            self._refresh_conflict_states()
        except Exception:
            _logger.exception("重置全部快捷键失败")

    def _refresh_conflict_states(self):
        from workers.shell.shortcuts import get_shortcut_manager
        manager = get_shortcut_manager()
        conflict_ids = set()
        for first, second in manager.get_conflicts():
            conflict_ids.add(first)
            conflict_ids.add(second)
        for shortcut_id, row in self._rows.items():
            row.update_display(
                manager.get_effective_keys(shortcut_id),
                shortcut_id in conflict_ids,
            )

    def on_page_activated(self):
        if any(row._recorder._recording for row in self._rows.values()):
            return
        self._load_shortcuts()
        self._refresh_height()

    def collect_config(self) -> dict:
        from workers.shell.shortcuts import get_shortcut_manager
        get_shortcut_manager().save_config()
        return {}


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return KeyboardShortcutsPage(parent_dialog, current_config)
    except BaseException:
        traceback.print_exc()
        _logger.exception("快捷键设置页构建失败")
        return SettingsPageBase(parent_dialog, "快捷键", "页面加载失败，请查看日志后重试。")


def collect_config(page_widget: QWidget) -> dict:
    if isinstance(page_widget, KeyboardShortcutsPage):
        return page_widget.collect_config()
    return {}
