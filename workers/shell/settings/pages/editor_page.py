"""编辑器设置页 — 项目树文件名简化 + 自动保存设置。"""

from __future__ import annotations

import logging
import traceback

from PyQt5.QtWidgets import QWidget

from workers.shell.settings.fluent import SettingsPageBase, switch_row, combo_row

_logger = logging.getLogger("StarDebate.settings.pages.editor")

PAGE_INFO = {
    "id": "editor",
    "name": "编辑器",
    "icon": "editor.svg",
    "order": 60,
    "author": "StarDebate",
    "version": "2.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "",
    "auto_save": False,
}


def get_default_config() -> dict:
    from workers.platform.app_config.config_paths import get_page_defaults
    data = get_page_defaults("editor")
    if data:
        return dict(data)
    return {
        "font_size": 14,
        "tab_size": 4,
        "simplify_tree_names": True,
        "auto_save_on_switch": True,
        # 稿纸流新增
        "auto_save_typing": True,
        "hide_heading_marks": True,
        "reading_line_height": "标准",
        "speech_reading_speed": 250,
    }


def build_page(parent_dialog, current_config: dict) -> QWidget:
    """构建编辑器页面；开关变更仍即时写入主配置。"""
    try:
        page = SettingsPageBase(
            parent_dialog,
            "编辑器",
            "调整一辩稿编辑器的显示选项与行为设置",
        )
        mw = parent_dialog.parent()
        full_cfg = mw._app_cfg.load_full_config()
        group = page.add_group("编辑行为")

        def _on_simplify_toggle(checked: bool):
            try:
                mw._app_cfg.save_config(simplify_tree_names=checked)
                explorer = getattr(mw, "_project_explorer", None)
                current_path = explorer.get_current_project_path() if explorer else ""
                if current_path:
                    mw._build_tree_from_path(current_path)
            except Exception:
                _logger.exception("切换项目树文件名简化失败")

        def _on_auto_save_toggle(checked: bool):
            try:
                mw._app_cfg.save_config(auto_save_on_switch=checked)
            except Exception:
                _logger.exception("切换自动保存设置失败")

        page._simplify = switch_row(
            "editor.svg",
            "简化项目树文件名显示",
            "开启后项目树只显示简化后的文件名。例如：辩论_一辩稿.json → 一辩稿",
            full_cfg.get("simplify_tree_names", True),
            _on_simplify_toggle,
        )
        page._auto_save = switch_row(
            "editor.svg",
            "切换文件时自动保存",
            "开启后切换正方/反方一辩稿时自动保存当前内容；关闭时弹窗询问",
            full_cfg.get("auto_save_on_switch", True),
            _on_auto_save_toggle,
        )

        def _apply_to_editor():
            """把稿纸流偏好推给已建好的编辑器（无则忽略）。"""
            try:
                mgr = getattr(mw, "_speech_mgr", None)
                if mgr is not None and hasattr(mgr, "apply_editor_preferences"):
                    mgr.apply_editor_preferences()
            except Exception:
                _logger.exception("应用编辑器偏好失败")

        def _persist(**kwargs):
            try:
                mw._app_cfg.save_config(**kwargs)
            except Exception:
                _logger.exception("保存编辑器偏好失败")
            _apply_to_editor()

        page._auto_save_typing = switch_row(
            "editor.svg",
            "停笔自动保存",
            "停止输入 2 秒后自动写盘，顶部保存状态会显示「已保存」",
            full_cfg.get("auto_save_typing", True),
            lambda checked: _persist(auto_save_typing=checked),
        )
        page._hide_marks = switch_row(
            "editor.svg",
            "隐藏标题语法标记",
            "隐藏行首的 # / ##（文本仍在，可编辑可复制，导出时自动剔除）",
            full_cfg.get("hide_heading_marks", True),
            lambda checked: _persist(hide_heading_marks=checked),
        )
        page._line_height = combo_row(
            "editor.svg",
            "正文字间距",
            "越大越适合长时间朗读与改稿",
            ["紧凑", "标准", "宽松"],
            full_cfg.get("reading_line_height", "标准"),
        )
        page._line_height.valueChanged.connect(
            lambda value: _persist(reading_line_height=value)
        )
        page._reading_speed = combo_row(
            "speech.svg",
            "口播语速",
            "用于估算「约 X:XX」的时长提示",
            [200, 250, 300],
            full_cfg.get("speech_reading_speed", 250),
        )
        page._reading_speed.valueChanged.connect(
            lambda value: _persist(speech_reading_speed=value)
        )

        group.addSettingCard(page._simplify)
        group.addSettingCard(page._auto_save)
        group.addSettingCard(page._auto_save_typing)

        paper_group = page.add_group("稿纸流")
        paper_group.addSettingCard(page._hide_marks)
        paper_group.addSettingCard(page._line_height)
        paper_group.addSettingCard(page._reading_speed)
        return page
    except BaseException:
        traceback.print_exc()
        _logger.exception("编辑器设置页构建失败")
        return SettingsPageBase(
            parent_dialog,
            "编辑器",
            "页面加载失败，请查看日志后重试。",
        )


def collect_config(page_widget: QWidget) -> dict:
    config = get_default_config()
    simplify = getattr(page_widget, "_simplify", None)
    auto_save = getattr(page_widget, "_auto_save", None)
    if simplify is not None:
        config["simplify_tree_names"] = simplify.isChecked()
    if auto_save is not None:
        config["auto_save_on_switch"] = auto_save.isChecked()
    auto_save_typing = getattr(page_widget, "_auto_save_typing", None)
    if auto_save_typing is not None:
        config["auto_save_typing"] = auto_save_typing.isChecked()
    hide_marks = getattr(page_widget, "_hide_marks", None)
    if hide_marks is not None:
        config["hide_heading_marks"] = hide_marks.isChecked()
    line_height = getattr(page_widget, "_line_height", None)
    if line_height is not None:
        config["reading_line_height"] = line_height.value()
    reading_speed = getattr(page_widget, "_reading_speed", None)
    if reading_speed is not None:
        config["speech_reading_speed"] = reading_speed.value()
    return config
