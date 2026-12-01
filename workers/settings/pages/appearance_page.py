"""外观设置页：主题卡片预览与导航栏标签开关（Fluent）。"""

from __future__ import annotations

import json
import logging
import os
import traceback

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor, QMouseEvent, QPainter, QPen
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, FlowLayout

from components.res_path import get_resource_root
from workers.settings.fluent import SettingsPageBase, hint_label, switch_row

_logger = logging.getLogger("StarDebate.settings.appearance")

PAGE_INFO = {
    "id": "appearance",
    "name": "外观",
    "icon": "appearance.svg",
    "order": 40,
    "author": "StarDebate",
    "version": "3.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "",
    "auto_save": False,
}


def get_default_config() -> dict:
    from workers.app_config.config_paths import get_config_path
    try:
        config_path = get_config_path("config/config.json")
        if os.path.isfile(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            theme = data.get("theme", "notion_dark")
            theme_dir = os.path.join(get_resource_root(), "style", "themes", theme)
            if os.path.isdir(theme_dir):
                return {
                    "theme": theme,
                    "show_nav_labels": data.get("show_nav_labels", True),
                }
    except (json.JSONDecodeError, OSError):
        pass
    return {"theme": "notion_dark", "show_nav_labels": True}


class ThemeCard(CardWidget):
    """主题预览卡片；点击只改变待保存的选中状态。"""

    clicked = pyqtSignal(str)

    CARD_WIDTH = 195
    CARD_HEIGHT = 232
    PREVIEW_WIDTH = 163
    PREVIEW_HEIGHT = 120

    def __init__(self, theme_id: str, theme_data: dict, is_current: bool, parent=None):
        super().__init__(parent)
        self._theme_id = theme_id
        self._theme_data = theme_data
        self._is_current = is_current
        self._selected = is_current
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self._build()

    def _build(self):
        colors = self._theme_data.get("colors", {})
        base = colors.get("base", "#1e1e2e")
        surface = colors.get("surface", "#181825")
        overlay = colors.get("overlay", "#313244")
        text_color = colors.get("text", "#cdd6f4")
        subtext = colors.get("subtext", "#a6adc8")
        accents = [
            colors.get("accent_green", "#a6e3a1"),
            colors.get("accent_purple", "#2E6DDE"),
            colors.get("accent_blue", "#89b4fa"),
            colors.get("accent_yellow", "#f9e2ab"),
            colors.get("accent_red", "#f38ba8"),
        ]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        preview = QWidget()
        preview.setObjectName("themePreview")
        preview.setFixedSize(self.PREVIEW_WIDTH, self.PREVIEW_HEIGHT)
        preview.setStyleSheet(
            f"#themePreview {{"
            f" background-color: {base};"
            f" border: 1px solid {overlay};"
            f" border-radius: 8px;"
            f" }}"
        )
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(0)

        title_bar = QLabel("  ★ StarDebate")
        title_bar.setFixedHeight(20)
        title_bar.setStyleSheet(
            f"background-color: {surface}; color: {subtext}; font-size: 11px;"
            "border-top-left-radius: 7px; border-top-right-radius: 7px; padding: 2px 8px;"
        )
        preview_layout.addWidget(title_bar)

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        sidebar = QLabel("\n".join(["─"] * 8))
        sidebar.setFixedWidth(24)
        sidebar.setStyleSheet(
            f"background-color: {surface}; color: {subtext}; font-size: 11px;"
            "padding: 2px 0; border: none;"
        )
        body_layout.addWidget(sidebar)
        content = QLabel("辩论论点\n论据支撑\n反驳推演")
        content.setStyleSheet(
            f"background-color: {base}; color: {text_color}; font-size: 11px;"
            "padding: 6px; border: none;"
        )
        body_layout.addWidget(content, 1)
        preview_layout.addWidget(body, 1)

        swatches = QWidget()
        swatch_layout = QHBoxLayout(swatches)
        swatch_layout.setContentsMargins(6, 2, 6, 2)
        swatch_layout.setSpacing(3)
        for color in accents:
            dot = QLabel()
            dot.setFixedSize(6, 6)
            dot.setStyleSheet(f"background-color: {color}; border-radius: 3px; border: none;")
            swatch_layout.addWidget(dot)
        swatch_layout.addStretch()
        preview_layout.addWidget(swatches)
        layout.addWidget(preview, alignment=Qt.AlignCenter)

        name_label = QLabel(self._theme_data.get("name", self._theme_id))
        name_label.setAlignment(Qt.AlignCenter)
        name_label.setStyleSheet(
            f"color: {text_color}; font-size: 13px; font-weight: bold; background: transparent;"
        )
        layout.addWidget(name_label)

        theme_type = self._theme_data.get("type", "dark")
        status = "浅色" if theme_type == "light" else "深色"
        if self._is_current:
            status += " · 当前使用"
        status_label = QLabel(status)
        status_label.setAlignment(Qt.AlignCenter)
        status_label.setStyleSheet(
            f"color: {subtext}; font-size: 11px; background: transparent;"
        )
        layout.addWidget(status_label)

        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        colors = self._theme_data.get("colors", {})
        background = QColor(colors.get("base" if self._selected else "overlay", "#1e1e2e"))
        border = QColor(colors.get("accent_purple", "#2E6DDE")) if self._selected else background
        painter.setBrush(background)
        painter.setPen(QPen(border, 2 if self._selected else 1))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)

    def set_selected(self, selected: bool):
        self._selected = selected
        self.update()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._theme_id)
        super().mousePressEvent(event)

    @property
    def theme_id(self) -> str:
        return self._theme_id


def _discover_themes() -> list[dict]:
    themes_root = os.path.join(get_resource_root(), "style", "themes")
    themes = []
    if not os.path.isdir(themes_root):
        return themes
    for entry in sorted(os.listdir(themes_root)):
        theme_json = os.path.join(themes_root, entry, "theme.json")
        if not os.path.isfile(theme_json):
            continue
        try:
            with open(theme_json, "r", encoding="utf-8") as f:
                themes.append({"id": entry, "data": json.load(f)})
        except (json.JSONDecodeError, OSError):
            continue
    return themes


class AppearancePage(SettingsPageBase):
    def __init__(self, parent_dialog, current_config: dict):
        super().__init__(parent_dialog, "外观", "选择您喜欢的界面主题，点击卡片即可选中")
        self._parent_dialog = parent_dialog
        self._current_theme = current_config.get("theme", "notion_dark")
        self._selected_theme = self._current_theme
        self._cards: dict[str, ThemeCard] = {}
        self._themes_data = _discover_themes()

        self._cards_inner = QWidget()
        self._flow_layout = FlowLayout(self._cards_inner, needAni=False, isTight=True)
        self._flow_layout.setContentsMargins(4, 4, 4, 4)
        self._flow_layout.setSpacing(16)
        for theme in self._themes_data:
            card = ThemeCard(
                theme["id"], theme["data"], theme["id"] == self._current_theme, self._cards_inner
            )
            card.clicked.connect(self._on_card_clicked)
            self._cards[theme["id"]] = card
            self._flow_layout.addWidget(card)
        self.add_widget(self._cards_inner)
        self.add_widget(hint_label("切换主题后点击「保存」即可生效，界面配色将立即更新。"))

        nav_group = self.add_group("导航栏")
        self._nav_labels_switch = switch_row(
            "appearance.svg",
            "显示导航栏按钮名称",
            "控制左侧和右侧导航栏中按钮下方的文字标签是否可见",
            current_config.get("show_nav_labels", True),
            self._on_nav_labels_toggled,
        )
        nav_group.addSettingCard(self._nav_labels_switch)

    def _on_card_clicked(self, theme_id: str):
        if theme_id == self._selected_theme:
            return
        previous = self._cards.get(self._selected_theme)
        if previous is not None:
            previous.set_selected(False)
        self._selected_theme = theme_id
        current = self._cards.get(theme_id)
        if current is not None:
            current.set_selected(True)

    def _on_nav_labels_toggled(self, checked: bool):
        try:
            main_window = self._parent_dialog.parent() if self._parent_dialog else None
            if main_window is None:
                return
            nav_manager = getattr(main_window, "_nav_mgr", None)
            if nav_manager is not None:
                nav_manager.set_labels_visible(checked)
            app_config = getattr(main_window, "_app_cfg", None)
            if app_config is not None:
                app_config.save_config(show_nav_labels=checked)
        except Exception:
            _logger.exception("切换导航栏标签显示失败")

    def collect_config(self) -> dict:
        return {"theme": self._selected_theme}


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return AppearancePage(parent_dialog, current_config)
    except BaseException:
        traceback.print_exc()
        _logger.exception("外观设置页构建失败")
        return SettingsPageBase(parent_dialog, "外观", "页面加载失败，请查看日志后重试。")


def collect_config(page_widget: QWidget) -> dict:
    if isinstance(page_widget, AppearancePage):
        return page_widget.collect_config()
    return get_default_config()
