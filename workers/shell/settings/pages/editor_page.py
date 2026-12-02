"""编辑器设置页 — 项目树文件名简化 + 自动保存设置。"""

from __future__ import annotations

import logging
import traceback

from PyQt5.QtWidgets import QWidget

from workers.shell.settings.fluent import SettingsPageBase, switch_row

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
    return {
        "font_size": 14,
        "tab_size": 4,
        "simplify_tree_names": True,
        "auto_save_on_switch": True,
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
        group.addSettingCard(page._simplify)
        group.addSettingCard(page._auto_save)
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
    return config
