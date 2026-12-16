"""SVG 渲染器设置页（Fluent）。

颜色配置嵌入在 style/themes/<name>/theme.json 的 svg_renderer 字段中，
此页面只读展示主题映射，并管理渲染模式与缓存。
"""

from __future__ import annotations

import json
import logging
import os
import traceback

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, PushButton

from components.resources.res_path import get_resource_root
from components.graphics.svg_renderer import SvgRenderer
from workers.shell.settings.fluent import (
    ButtonRow,
    SettingsPageBase,
    combo_row,
    spin_row,
    switch_row,
)

_logger = logging.getLogger("StarDebate.settings.pages.svg")

PAGE_INFO = {
    "id": "svg_renderer",
    "name": "SVG",
    "icon": "svg.svg",
    "order": 55,
    "author": "StarDebate",
    "version": "2.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "config/svg_renderer.json",
    "auto_save": True,
}

_MODE_LABELS = {
    "mono": "单色 (Mono) — 全 SVG 使用一种颜色",
    "dual": "双色 (Dual) — 按 data-color 区分主/辅色",
    "native": "原生 (Native) — 保留 SVG 原始颜色",
}


def get_default_config() -> dict:
    from workers.platform.app_config.config_paths import get_page_defaults
    data = get_page_defaults("svg_renderer")
    if data:
        return dict(data)
    return {"mode": "mono", "cache_enabled": True, "cache_max": 256}


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        config = current_config or get_default_config()
        page = SettingsPageBase(
            parent_dialog,
            "SVG 渲染器设置",
            "管理 SVG 图标的渲染模式与主题颜色映射。颜色配置嵌入在各主题的 theme.json 中。",
        )

        mode_group = page.add_group("渲染模式")
        page._mode_row = combo_row(
            "svg.svg", "渲染模式", "模式更改在下次应用启动时生效", options=[]
        )
        for key, label in _MODE_LABELS.items():
            page._mode_row.comboBox.addItem(label, userData=key)
        mode_index = page._mode_row.comboBox.findData(config.get("mode", "mono"))
        if mode_index >= 0:
            page._mode_row.comboBox.setCurrentIndex(mode_index)
        mode_group.addSettingCard(page._mode_row)

        page.add_widget(_build_current_theme_card())
        page.add_widget(_build_all_themes_card())
        page.add_widget(_build_preview_card(page))

        cache_group = page.add_group("缓存管理")
        page._cache_cb = switch_row(
            "svg.svg", "启用缓存", "缓存已渲染的 SVG 图标，减少重复绘制",
            config.get("cache_enabled", True),
        )
        page._cache_max_spin = spin_row(
            "svg.svg", "缓存上限", "超出上限时按最近使用顺序淘汰",
            config.get("cache_max", 256), 16, 2048, 16,
        )
        page._cache_clear_row = ButtonRow(
            "trash.svg", "清空缓存", f"当前缓存: {SvgRenderer.get_cache_size()}", "清空缓存"
        )
        page._cache_clear_row.clicked.connect(lambda: _on_clear_cache(page))
        cache_group.addSettingCard(page._cache_cb)
        cache_group.addSettingCard(page._cache_max_spin)
        cache_group.addSettingCard(page._cache_clear_row)

        reset_group = page.add_group("重置")
        reset_row = ButtonRow(
            "refresh.svg", "恢复默认设置", "恢复单色模式、启用缓存并将上限设为 256", "恢复默认"
        )
        reset_row.clicked.connect(lambda: _on_reset(page))
        reset_group.addSettingCard(reset_row)

        QTimer.singleShot(100, lambda: _refresh_preview(page))
        return page
    except BaseException:
        traceback.print_exc()
        _logger.exception("SVG 设置页构建失败")
        return SettingsPageBase(parent_dialog, "SVG 渲染器设置", "页面加载失败，请查看日志后重试。")


def _read_only_card(title: str, lines: list[str]) -> CardWidget:
    card = CardWidget()
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(8)
    heading = BodyLabel(title)
    heading.setStyleSheet("font-weight: bold;")
    layout.addWidget(heading)
    for line in lines:
        label = BodyLabel(line)
        label.setWordWrap(True)
        layout.addWidget(label)
    return card


def _build_current_theme_card() -> CardWidget:
    theme_name = SvgRenderer.get_theme_name()
    cm = SvgRenderer.get_color_map()
    mono_hex = cm.colors.get(cm.mono_color_key, "N/A")
    primary_hex = cm.colors.get(cm.dual_primary_key, "N/A")
    accent_hex = cm.colors.get(cm.dual_accent_key, "N/A")
    colors_text = "  ".join(
        f"{key}={value}" for key, value in sorted(cm.colors.items())[:12]
    )
    return _read_only_card(
        f"当前主题: {theme_name} — 颜色来源: theme.json",
        [
            f"单色 → {cm.mono_color_key} ({mono_hex})",
            f"双色 → primary: {cm.dual_primary_key} ({primary_hex})  |  accent: {cm.dual_accent_key} ({accent_hex})",
            f"可用的主题色键: {colors_text}",
        ],
    )


def _build_all_themes_card() -> CardWidget:
    lines = ["颜色配置嵌入在各主题的 theme.json 中，修改请直接编辑该文件。"]
    themes_dir = os.path.join(get_resource_root(), "style", "themes")
    if os.path.isdir(themes_dir):
        for theme_dir_name in sorted(os.listdir(themes_dir)):
            theme_path = os.path.join(themes_dir, theme_dir_name, "theme.json")
            if not os.path.isfile(theme_path):
                continue
            try:
                with open(theme_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                continue
            name = data.get("name", theme_dir_name)
            colors_data = data.get("colors", {})
            svg_cfg = data.get("svg_renderer", {})
            mono = svg_cfg.get("mono", {}).get("color", "无")
            dual_p = svg_cfg.get("dual", {}).get("primary", "无")
            dual_a = svg_cfg.get("dual", {}).get("accent", "无")
            lines.append(
                f"{name}: 单色 {mono} ({colors_data.get(mono, '无')})  |  "
                f"双色 {dual_p} ({colors_data.get(dual_p, '无')}) + {dual_a} ({colors_data.get(dual_a, '无')})"
            )
    return _read_only_card("各主题 SVG 渲染配置一览 (只读)", lines)


def _build_preview_card(page: SettingsPageBase) -> CardWidget:
    card = CardWidget()
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(12)
    layout.addWidget(BodyLabel("渲染预览"))

    preview_row = QHBoxLayout()
    preview_row.setSpacing(18)
    page._preview_widgets = []
    for size in (16, 24, 32):
        label = QLabel()
        label.setFixedSize(size + 12, size + 12)
        label.setAlignment(Qt.AlignCenter)
        preview_row.addWidget(label)
        page._preview_widgets.append((label, size))
    preview_row.addStretch()
    layout.addLayout(preview_row)

    button_row = QHBoxLayout()
    button_row.setSpacing(8)
    for text in ("快速刷题", "添加稿件", "设置"):
        button = PushButton(text)
        button.setFixedHeight(32)
        button_row.addWidget(button)
    button_row.addStretch()
    layout.addLayout(button_row)
    return card


def _refresh_preview(page: QWidget) -> None:
    try:
        icon_path = os.path.join(get_resource_root(), "icon", "message_box", "info_circle.svg")
        if not os.path.isfile(icon_path):
            return
        for label, size in getattr(page, "_preview_widgets", []):
            pixmap = SvgRenderer.icon(icon_path, size)
            label.setPixmap(pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    except Exception:
        _logger.debug("SVG 预览刷新失败", exc_info=True)


def _on_clear_cache(page: QWidget) -> None:
    SvgRenderer.clear_cache()
    row = getattr(page, "_cache_clear_row", None)
    if row is not None:
        row.setContent(f"当前缓存: {SvgRenderer.get_cache_size()}")


def _on_reset(page: QWidget) -> None:
    mode_row = getattr(page, "_mode_row", None)
    if mode_row is not None:
        index = mode_row.comboBox.findData("mono")
        if index >= 0:
            mode_row.comboBox.setCurrentIndex(index)
    cache_cb = getattr(page, "_cache_cb", None)
    if cache_cb is not None:
        cache_cb.setChecked(True)
    cache_spin = getattr(page, "_cache_max_spin", None)
    if cache_spin is not None:
        cache_spin.spinBox.setValue(256)


def collect_config(page_widget: QWidget) -> dict:
    config = get_default_config()
    mode_row = getattr(page_widget, "_mode_row", None)
    if mode_row is not None:
        config["mode"] = mode_row.value() or "mono"
    cache_cb = getattr(page_widget, "_cache_cb", None)
    if cache_cb is not None:
        config["cache_enabled"] = cache_cb.isChecked()
    cache_spin = getattr(page_widget, "_cache_max_spin", None)
    if cache_spin is not None:
        config["cache_max"] = cache_spin.value()
    return config
