"""关于 — 应用信息、更新入口与配置备份管理（Fluent）。"""

from __future__ import annotations

import json
import logging
import os
import sys
import traceback

from PyQt5.QtCore import QRectF, QTimer, Qt, QUrl
from PyQt5.QtGui import QColor, QDesktopServices, QFontMetrics, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, PushButton

from components.widgets.loading_button import LoadingPrimaryPushButton, LoadingPushButton
from components.dialogs.popup_dialog import CustomDialog
from components.resources.res_path import get_resource_root
from components.graphics.svg_renderer import SvgRenderer
from components.theme.theme_colors import tc
from workers.platform.github.constants import GITHUB_URL
from workers.shell.settings.fluent import ButtonRow, SettingsPageBase, info_row, switch_row
from workers.platform.updater.update_utils import (
    compare_versions,
    delete_backup,
    get_update_beta_channel,
    get_update_check_cache,
    is_beta_version,
    list_backups,
    restore_config_from_backup,
)

_logger = logging.getLogger("StarDebate.settings.about_page")


def _hook_github_entry(func: str, success: bool = True, result=None) -> None:
    """监视钩子：关于页 GitHub 仓库入口相关函数执行。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        if mgr is not None:
            mgr.log_function_call("settings.about_page", func, success, result=result)
    except Exception:
        _logger.debug("GitHub 入口监视钩子失败", exc_info=True)


PAGE_INFO = {
    "id": "about_page",
    "name": "关于",
    "icon": "about.svg",
    "order": 90,
    "author": "StarDebate",
    "version": "3.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "config/config.json",
    "auto_save": True,
}

_BETA_CONFIRM_MESSAGE = (
    "开启后，软件将在正式版之外同时接收测试版更新（版本号 v6.4.401 式）。\n\n"
    "• 测试版包含尚未充分验证的新功能，可能存在 Bug 或不稳定情况\n"
    "• 建议在升级前备份重要的辩论项目\n"
    "• 可随时在设置 → 关于中关闭，回到稳定更新通道"
)


def get_default_config() -> dict:
    return {
        "version": "1.2.0",
        "developer_mode": False,
        "disabled_features": ["debug_console"],
    }


class VersionCard(QWidget):
    """关于页顶部的版本与更新卡片。

    背景与边框由 paintEvent 按当前主题实时绘制，文字与按钮使用子控件；
    不设置容器 stylesheet，避免背景色被后代 QLabel 继承成色块。
    """

    _CARD_RADIUS = 12
    _LOGO_SIZE = 160

    def __init__(self, version: str, on_check=None, parent=None):
        super().__init__(parent)
        self._version = str(version or "").strip().lstrip("vV") or "0.0.0"

        outer = QHBoxLayout(self)
        outer.setContentsMargins(32, 24, 32, 24)
        outer.setSpacing(24)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)

        self._title_label = BodyLabel("当前版本", self)
        self._version_label = BodyLabel(f"v{self._version}", self)
        self._status_label = BodyLabel(self._compose_status_text(), self)
        self._status_label.setTextFormat(Qt.RichText)
        self._status_label.setWordWrap(True)
        self._status_label.setMaximumWidth(400)
        # 只设最小高度：窄窗口下允许折成更多行，避免文案被裁切。
        self._status_label.setMinimumHeight(40)

        # 宽度不写死：loading 按钮按实际生效字体实测最小宽度（只增不减）。
        self._check_button = LoadingPrimaryPushButton("检查更新", self)
        self._check_button.setObjectName("versionCheckButton")
        self._check_button.setFixedHeight(36)
        self._check_button.setMinimumWidth(112)
        if on_check is not None:
            self._check_button.clicked.connect(on_check)

        left.addWidget(self._title_label)
        left.addSpacing(2)
        left.addWidget(self._version_label)
        left.addSpacing(8)
        left.addWidget(self._status_label)
        left.addSpacing(14)
        left.addWidget(self._check_button, 0, Qt.AlignLeft)
        left.addStretch(1)
        outer.addLayout(left, 1)

        self._logo_label = QLabel(self)
        self._logo_label.setFixedSize(self._LOGO_SIZE, self._LOGO_SIZE)
        self._logo_label.setAlignment(Qt.AlignCenter)
        self._logo_label.setPixmap(self._load_logo())
        outer.addWidget(self._logo_label, 0, Qt.AlignVCenter)

        self._apply_label_colors()
        self._apply_button_style()
        self.setMinimumHeight(180)

    # ── 内容 ────────────────────────────────────────────────────────

    def _load_logo(self) -> QPixmap:
        """渲染应用 Logo；native 模式保留 SVG 原有的蓝色。"""
        svg_path = os.path.join(get_resource_root(), "icon", "common", "main.svg")
        try:
            return SvgRenderer.render(svg_path, self._LOGO_SIZE, mode="native")
        except Exception:
            _logger.debug("版本卡片 Logo 渲染失败", exc_info=True)
            return QPixmap()

    def _compose_status_text(self) -> str:
        """按当前版本形态与更新通道生成状态文案。

        先看当前安装的是测试版还是正式版，再叠加「更新尝鲜」通道：
        版本形态决定主文案（测试版 / 正式版），通道决定可获取的另一类版本。
        """
        try:
            cache = get_update_check_cache()
        except Exception:
            cache = None
        if cache and not cache.get("is_latest", True):
            latest = str(cache.get("latest_version", "")).strip().lstrip("vV")
            if latest and compare_versions(latest, self._version) > 0:
                return f"发现新版本 v{latest}，<br>点击检查更新查看。"
        try:
            beta_channel = get_update_beta_channel()
        except Exception:
            beta_channel = False
        try:
            beta_installed = is_beta_version(self._version)
        except Exception:
            beta_installed = False
        if beta_installed:
            return "已是最新测试版本。如需获取正式版<br>可随时检查更新。"
        if beta_channel:
            return "已是最新正式版。如需获取测试版<br>可随时检查更新。"
        return "已是最新正式版，<br>可随时检查更新。"

    # ── 刷新 ────────────────────────────────────────────────────────

    def refresh_status(self) -> None:
        """检查结果缓存更新后刷新状态文案。"""
        self._status_label.setText(self._compose_status_text())
        # 文案行数可能变化（窄窗口折行），通知父布局重算卡片高度。
        self._status_label.updateGeometry()
        self.updateGeometry()

    def refresh_theme(self) -> None:
        """主题切换后重新取色并重绘。"""
        self._apply_label_colors()
        self._apply_button_style()
        self.update()

    def _apply_label_colors(self) -> None:
        self._title_label.setStyleSheet(
            f"color: {tc('subtext')}; background: transparent; font-size: 13px;"
        )
        self._version_label.setStyleSheet(
            f"color: {tc('accent_blue')}; background: transparent; "
            "font-size: 28px; font-weight: 700;"
        )
        self._status_label.setStyleSheet(
            f"color: {tc('subtext')}; background: transparent; font-size: 14px;"
        )

    def _apply_button_style(self) -> None:
        accent = tc("accent_blue")
        hover = tc("accent_blue_hover", accent)
        pressed = tc("accent_blue_pressed", accent)
        self._check_button.setStyleSheet(
            f"""
            #versionCheckButton {{
                background-color: {accent};
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                font-size: 14px;
                padding: 0px;
            }}
            #versionCheckButton:hover {{ background-color: {hover}; }}
            #versionCheckButton:pressed {{ background-color: {pressed}; }}
            """
        )

    def set_check_enabled(self, enabled: bool) -> None:
        """邻居任务（文件完整性）占用时置灰检查更新按钮。"""
        self._check_button.setEnabled(bool(enabled))

    # ── 绘制 ────────────────────────────────────────────────────────

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(QColor(tc("border")), 1))
            painter.setBrush(QColor(tc("surface")))
            painter.drawRoundedRect(rect, self._CARD_RADIUS, self._CARD_RADIUS)
        finally:
            painter.end()


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return _build_page_impl(parent_dialog, current_config)
    except BaseException:
        traceback.print_exc()
        _logger.exception("关于页构建失败")
        return SettingsPageBase(parent_dialog, "关于", "页面加载失败，请查看日志后重试。")


def _build_page_impl(parent_dialog, current_config: dict) -> QWidget:
    page = SettingsPageBase(parent_dialog, "关于", "查看应用信息与版本管理")

    page._version_card = VersionCard(
        current_config.get("version", "1.2.0"),
        on_check=lambda: _on_github_check(parent_dialog),
        parent=page,
    )
    page.add_widget(page._version_card)
    _bind_version_card(page, parent_dialog)

    app_group = page.add_group("应用信息")
    for title, content in (
        ("应用名称", "StarDebate 辩之星"),
        ("开发者", "Oblivion"),
    ):
        app_group.addSettingCard(info_row("about.svg", title, content))

    github_row = ButtonRow("github.svg", "GitHub 仓库", GITHUB_URL, "打开仓库")
    github_row.clicked.connect(lambda: _on_open_github_repo(parent_dialog))
    app_group.addSettingCard(github_row)

    about_group = page.add_group("关于 StarDebate")
    for title, content in (
        ("平台定位", "辩论模拟训练平台"),
        ("技术栈", "PyQt5 + DeepSeek API"),
        ("功能模块", "AI辩论分析 / 模拟质询 / 立论驳论训练 / 插件系统"),
    ):
        about_group.addSettingCard(info_row("about.svg", title, content))

    oss_group = page.add_group("开源组件声明")
    for title, content in (
        ("PyQt5", "GUI 框架（基于 GPL-3.0 许可）"),
        ("SiliconUI", "UI 组件库（GPL-3.0，内嵌修改版）\n作者：ChinaIce, rainzee wang"),
        ("PyQt-Fluent-Widgets", "Fluent Design 组件库（GPL-3.0）\n作者：zhiyiYo"),
    ):
        oss_group.addSettingCard(info_row("about.svg", title, content))

    _build_update_group(page, parent_dialog, current_config)
    _build_integrity_group(page, parent_dialog)
    _build_backup_group(page, parent_dialog)
    _build_developer_group(page, parent_dialog, current_config)
    return page


def _get_main_window(parent_dialog):
    if hasattr(parent_dialog, "parent") and parent_dialog.parent():
        return parent_dialog.parent()
    return getattr(parent_dialog, "_mw", None)


def _get_integrity_manager(parent_dialog):
    mw = _get_main_window(parent_dialog)
    if mw is not None:
        if hasattr(mw, "_integrity_mgr"):
            return mw._integrity_mgr
        try:
            from workers.platform.integrity.manager import IntegrityManager
            mw._integrity_mgr = IntegrityManager(mw)
            updater = getattr(mw, "_updater_mgr", None)
            if updater is not None:
                mw._integrity_mgr.inject_log_client(getattr(updater, "_log_client", None))
            return mw._integrity_mgr
        except Exception:
            _logger.debug("创建 IntegrityManager 失败", exc_info=True)
    return None


def _is_update_busy(updater) -> bool:
    """更新检查或下载在飞（均需屏蔽完整性检查）。"""
    return bool(updater
                and (getattr(updater, "is_checking", False)
                     or getattr(updater, "_github_updating", False)
                     or getattr(updater, "_updating", False)))


def _build_integrity_group(page: SettingsPageBase, parent_dialog) -> None:
    group = page.add_group("文件完整性")
    manager = _get_integrity_manager(parent_dialog)
    updater = _get_updater_manager(parent_dialog)
    available = bool(getattr(sys, "frozen", False)) and manager is not None
    page._integrity_summary = info_row(
        "integrity.svg", "检查状态",
        manager.summary_text() if manager else "完整性服务不可用",
    )
    group.addSettingCard(page._integrity_summary)
    check_row = ButtonRow(
        "integrity.svg", "检查并修复应用文件",
        "仅 EXE 版可用；先检查本地清单，再复核云端。不会修改个人配置。",
        "开始检查", True, button_type=LoadingPushButton,
    )
    check_row.button.setEnabled(available)
    check_row.clicked.connect(lambda: manager and manager.start_check(parent_dialog))
    group.addSettingCard(check_row)
    page._integrity_row = check_row
    card = getattr(page, "_version_card", None)

    def sync_state():
        """两个按钮的双向互斥：自己转圈，邻居置灰 + tooltip。"""
        busy_update = _is_update_busy(updater)
        busy_integrity = bool(manager and manager.busy)
        if check_row.is_loading():
            busy_integrity = True
        if card is not None:
            if busy_update:
                card._check_button.set_loading(True)
            else:
                card._check_button.set_loading(False)
                card.set_check_enabled(not busy_integrity)
                card._check_button.setToolTip(
                    "文件完整性检查或修复正在进行" if busy_integrity else "")
        if available and manager is not None:
            if busy_integrity and not check_row.is_loading():
                check_row.set_loading(True)
            elif not busy_integrity:
                check_row.set_loading(False)
            check_row.button.setEnabled(not busy_update)
            check_row.button.setToolTip(
                "检查更新正在进行" if busy_update else "")

    def refresh():
        if manager:
            page._integrity_summary.contentLabel.setText(manager.summary_text())
        sync_state()

    def start_loading():
        check_row.set_loading(True)
        sync_state()

    def start_update_loading():
        if card is not None:
            card._check_button.set_loading(True)
        sync_state()

    if manager:
        manager.check_finished.connect(refresh)
        manager.repair_finished.connect(refresh)
        manager.check_started.connect(start_loading)
        manager.task_finished.connect(refresh)
    if updater is not None:
        try:
            updater.github_check_started.connect(start_update_loading)
            updater.github_check_finished.connect(refresh)
        except Exception:
            _logger.debug("订阅更新检查生命周期信号失败", exc_info=True)
    original_activate = page.on_page_activated

    def on_activate():
        original_activate()
        refresh()

    page.on_page_activated = on_activate


def _build_update_group(page: SettingsPageBase, parent_dialog, current_config: dict) -> None:
    group = page.add_group("更新管理")
    select_row = ButtonRow("update.svg", "本地更新", "选择本地补丁包进行更新", "选择更新包", True)
    select_row.clicked.connect(lambda: _on_select_update(parent_dialog))
    group.addSettingCard(select_row)

    page._auto_check_switch = switch_row(
        "update.svg", "启动时自动检查更新", "每次启动时检查 GitHub 发布页",
        current_config.get("auto_check_github_update", True),
        _on_auto_check_toggled,
    )
    group.addSettingCard(page._auto_check_switch)

    page._beta_switch = switch_row(
        "update.svg", "更新尝鲜（接收测试版更新）",
        "开启后除正式版外同时接收测试版更新；测试版可能存在 Bug，可随时关闭",
        bool(current_config.get("update_beta_channel", False)),
        lambda checked: _on_beta_channel_toggled(
            checked, page._beta_switch, parent_dialog, page),
    )
    group.addSettingCard(page._beta_switch)

    page._ignored_host_card = None
    _refresh_ignored_list(page, parent_dialog)


def _build_backup_group(page: SettingsPageBase, parent_dialog) -> None:
    group = page.add_group("配置备份管理")
    entries_card = CardWidget()
    entries_layout = QVBoxLayout(entries_card)
    entries_layout.setContentsMargins(20, 16, 20, 16)
    entries_layout.setSpacing(6)
    group.addSettingCard(entries_card)

    page._backup_card = entries_card
    page._backup_entries_layout = entries_layout
    page._backup_cleanup_row = ButtonRow(
        "trash.svg", "一键清理全部", "删除全部配置备份，操作前会再次确认", "一键清理全部"
    )
    page._backup_cleanup_row.clicked.connect(
        lambda: _on_cleanup_all_backups(parent_dialog, page)
    )
    page._backup_cleanup_btn = page._backup_cleanup_row.button
    group.addSettingCard(page._backup_cleanup_row)
    _refresh_backup_list(page, parent_dialog)


def _build_developer_group(page: SettingsPageBase, parent_dialog, current_config: dict) -> None:
    group = page.add_group("开发者模式")
    page._dev_mode_btn = switch_row(
        "about.svg", "启用开发者模式", "启用开发者模式后可使用调试台等开发工具",
        current_config.get("developer_mode", False),
    )
    page._dev_mode_btn.checkedChanged.connect(
        lambda checked: _on_dev_mode_toggled(parent_dialog, page._dev_mode_btn, checked)
    )
    group.addSettingCard(page._dev_mode_btn)

    disabled = current_config.get("disabled_features", ["debug_console"])
    page._dev_mode_features = disabled
    feature_names = {"debug_console": "调试台"}
    disabled_text = "、".join(feature_names.get(item, item) for item in disabled) or "无"
    group.addSettingCard(info_row(
        "about.svg", "禁用功能名单", f"关闭开发者模式后隐藏：{disabled_text}"
    ))
    group.addSettingCard(info_row(
        "about.svg", "重启提示", "更改开发者模式后需要重启才能生效"
    ))


def collect_config(page_widget: QWidget) -> dict:
    from workers.platform.app_config.config_paths import get_config_path

    save_path = get_config_path("config/config.json")
    try:
        with open(save_path, "r", encoding="utf-8") as f:
            full = json.load(f)
    except Exception:
        full = get_default_config()

    button = getattr(page_widget, "_dev_mode_btn", None)
    if button is not None:
        full["developer_mode"] = button.isChecked()
    full["disabled_features"] = getattr(page_widget, "_dev_mode_features", ["debug_console"])
    return full


def _get_updater_manager(parent_dialog):
    mw = None
    if hasattr(parent_dialog, "parent") and parent_dialog.parent():
        mw = parent_dialog.parent()
    elif hasattr(parent_dialog, "_mw"):
        mw = getattr(parent_dialog, "_mw", None)
    if mw is not None:
        if hasattr(mw, "_updater_mgr"):
            return mw._updater_mgr
        try:
            from workers.platform.updater import UpdateManager
            mw._updater_mgr = UpdateManager(mw)
            return mw._updater_mgr
        except Exception:
            _logger.debug("创建 UpdateManager 失败", exc_info=True)
    return None


def _bind_version_card(page: QWidget, parent_dialog) -> None:
    """订阅检查结果缓存更新，检查完成后就地刷新卡片文案。"""
    card = getattr(page, "_version_card", None)
    if card is None:
        return
    manager = _get_updater_manager(parent_dialog)
    if manager is None:
        return
    try:
        manager.check_cache_updated.connect(card.refresh_status)
    except Exception:
        _logger.debug("订阅检查缓存更新信号失败", exc_info=True)


def _on_select_update(parent_dialog) -> None:
    manager = _get_updater_manager(parent_dialog)
    if manager:
        manager.show_manual_install()


def _on_github_check(parent_dialog) -> None:
    manager = _get_updater_manager(parent_dialog)
    if manager:
        manager.check_github()


def _on_open_github_repo(parent_dialog) -> None:
    """在默认浏览器中打开 GitHub 仓库主页；失败时给出可复制地址的兜底。"""
    opened = False
    try:
        opened = bool(QDesktopServices.openUrl(QUrl(GITHUB_URL)))
    except Exception:
        _logger.warning("打开 GitHub 仓库失败", exc_info=True)
    _hook_github_entry("_on_open_github_repo", opened, result=GITHUB_URL)
    if not opened:
        _show_github_open_failure(parent_dialog)


def _show_github_open_failure(parent_dialog) -> None:
    """浏览器调用失败时显示仓库地址，并提供复制入口。"""
    result = CustomDialog.warning(
        parent_dialog,
        "打开失败",
        "无法通过默认浏览器打开仓库主页。\n\n"
        f"仓库地址：{GITHUB_URL}\n\n"
        "可复制地址后在浏览器中手动打开。",
        buttons=[("复制地址", "copy"), ("关闭", "close")],
    )
    _hook_github_entry("_show_github_open_failure", True, result=result)
    if result == "copy":
        _copy_github_url(parent_dialog)


def _copy_github_url(parent_dialog) -> None:
    """把仓库地址写入剪贴板。"""
    success = False
    try:
        QApplication.clipboard().setText(GITHUB_URL)
        success = True
    except Exception:
        _logger.warning("复制 GitHub 仓库地址失败", exc_info=True)
    _hook_github_entry("_copy_github_url", success, result=GITHUB_URL)
    if success:
        CustomDialog.information(parent_dialog, "已复制", "仓库地址已复制到剪贴板。")


def _on_auto_check_toggled(checked: bool) -> None:
    _write_config_flag("auto_check_github_update", checked)


def _on_beta_channel_toggled(checked: bool, checkbox, parent_dialog, page=None) -> None:
    if checked:
        QTimer.singleShot(0, lambda: _confirm_and_enable_beta(checkbox, parent_dialog, page))
        return
    _write_config_flag("update_beta_channel", False)
    _refresh_version_card(page)
    manager = _get_updater_manager(parent_dialog)
    if manager:
        manager.check_github()


def _confirm_and_enable_beta(checkbox, parent_dialog, page=None) -> None:
    if not checkbox.isChecked():
        return
    ok = CustomDialog.confirm(
        parent_dialog, "开启更新尝鲜？", _BETA_CONFIRM_MESSAGE,
        ok_text="开启尝鲜", cancel_text="取消",
    )
    if not ok:
        checkbox.blockSignals(True)
        checkbox.setChecked(False)
        checkbox.blockSignals(False)
        return
    _write_config_flag("update_beta_channel", True)
    _refresh_version_card(page)
    manager = _get_updater_manager(parent_dialog)
    if manager:
        manager.check_github()


def _refresh_version_card(page) -> None:
    """通道切换后立即刷新卡片文案（不等网络检查结果）。"""
    card = getattr(page, "_version_card", None)
    if card is not None:
        card.refresh_status()


def _write_config_flag(key: str, value) -> None:
    from workers.platform.app_config.config_paths import get_config_path
    try:
        cfg_path = get_config_path("config/config.json")
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg[key] = value
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        _logger.warning("保存配置项 %s 失败", key, exc_info=True)


def _refresh_ignored_list(page: SettingsPageBase, parent_dialog) -> None:
    old = getattr(page, "_ignored_container_widget", None)
    host = getattr(page, "_ignored_host_card", None)
    if old is not None and host is not None:
        host.layout().removeWidget(old)
        old.deleteLater()
        page._ignored_container_widget = None

    manager = _get_updater_manager(parent_dialog)
    if manager is None:
        return
    container = manager.show_ignored_in_settings(page)
    if not container:
        return
    if host is None:
        host = CardWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(20, 16, 20, 16)
        host_layout.addWidget(BodyLabel("已忽略的补丁"))
        page._ignored_host_card = host
        page.add_widget(host)
    host.layout().addWidget(container)
    page._ignored_container_widget = container


def _on_dev_mode_toggled(parent_dialog, button, checked: bool) -> None:
    if checked:
        result = CustomDialog.warning(
            parent_dialog,
            "开启开发者模式",
            "开发者功能仅供漏洞排查、插件开发等场景使用。\n"
            "使用开发者功能所造成软件问题作者概不负责。\n\n"
            "确定要开启开发者模式吗？",
            buttons=[("取消", "cancel"), ("确定开启", "ok")],
        )
        if result != "ok":
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            return
    mode_label = "开启" if checked else "关闭"
    CustomDialog.information(
        parent_dialog,
        "需要重启",
        f"已{mode_label}开发者模式，需要重启软件才能生效。\n\n"
        "请点击设置页面的「保存」按钮保存配置，然后重启 StarDebate。",
    )


def _get_main_window(parent_dialog):
    if hasattr(parent_dialog, "parent") and parent_dialog.parent():
        return parent_dialog.parent()
    if hasattr(parent_dialog, "_mw"):
        return getattr(parent_dialog, "_mw", None)
    return None


def _get_backup_file_list(backup_path: str) -> list[str]:
    files = []
    if not os.path.isdir(backup_path):
        return files
    for root, _dirs, filenames in os.walk(backup_path):
        rel = os.path.relpath(root, backup_path)
        for filename in sorted(filenames):
            files.append(f"  ├ {filename}" if rel == "." else f"  ├ {rel}/{filename}")
    return files if files else ["  (空)"]


def _refresh_backup_list(page: QWidget, parent_dialog) -> None:
    entries_layout = getattr(page, "_backup_entries_layout", None)
    if entries_layout is None:
        return
    while entries_layout.count():
        item = entries_layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()

    backups = list_backups()
    cleanup_button = getattr(page, "_backup_cleanup_btn", None)
    if cleanup_button is not None:
        cleanup_button.setVisible(bool(backups))
    if not backups:
        entries_layout.addWidget(BodyLabel("暂无配置备份，更新后将自动备份旧配置"))
        card = getattr(page, "_backup_card", None)
        if card is not None:
            entries_layout.activate()
            card.setFixedHeight(max(entries_layout.sizeHint().height() + 32, 64))
        return

    rows = []
    for backup in backups:
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(8)
        name_label = BodyLabel(backup["name"].replace("_config", ""))
        size_label = BodyLabel(f"{backup['size_mb']} MB")
        time_label = BodyLabel(backup["created_time"])
        row.addWidget(name_label)
        row.addWidget(size_label)
        row.addWidget(time_label, 1)

        delete_button = PushButton("删除")
        delete_button.setFixedSize(76, 36)
        delete_button.clicked.connect(
            lambda _checked=False, subdir=backup["name"]: _on_delete_backup(parent_dialog, subdir, page)
        )
        restore_button = PushButton("恢复")
        restore_button.setFixedSize(76, 36)
        restore_button.clicked.connect(
            lambda _checked=False, subdir=backup["name"]: _on_restore_backup(parent_dialog, subdir)
        )
        row.addWidget(delete_button)
        row.addWidget(restore_button)
        entries_layout.addWidget(row_widget)
        rows.append((name_label, size_label))

    # 列宽按标签实际生效字体实测（QSS 字体优先于 setFont，不能按点数估算），
    # 取本批最宽文本 + 16px 余量；与历史样本取大，避免刷新时列宽来回抖动。
    def _apply_column_widths() -> None:
        try:
            name_need = max(QFontMetrics(label.font()).horizontalAdvance(label.text())
                            for label, _ in rows)
            size_need = max(QFontMetrics(label.font()).horizontalAdvance(label.text())
                            for _, label in rows)
        except RuntimeError:
            return  # 刷新间隙旧标签已被销毁
        page._backup_name_col = max(name_need + 16, getattr(page, "_backup_name_col", 110))
        page._backup_size_col = max(size_need + 16, getattr(page, "_backup_size_col", 60))
        for name_label, size_label in rows:
            name_label.setFixedWidth(page._backup_name_col)
            size_label.setFixedWidth(page._backup_size_col)

    # 标签挂到页面上并应用 QSS 后字体才会变，因此先算一次、polish 后再重算一次。
    _apply_column_widths()
    QTimer.singleShot(0, _apply_column_widths)

    # 条目卡片高度必须跟随内容，否则 SettingCardGroup 会把卡片拉满整组，
    # 条目被垂直居中，上下出现大片空白。
    card = getattr(page, "_backup_card", None)
    if card is not None:
        entries_layout.activate()
        card.setFixedHeight(max(entries_layout.sizeHint().height() + 32, 64))


def _on_delete_backup(parent_dialog, backup_subdir: str, page: QWidget) -> None:
    confirmed = CustomDialog.confirm(
        parent_dialog, "删除配置备份",
        f"确定删除备份「{backup_subdir}」？\n\n此操作不可撤销。",
    )
    if not confirmed:
        return
    if delete_backup(backup_subdir):
        _refresh_backup_list(page, parent_dialog)
        CustomDialog.information(parent_dialog, "删除完成", f"已删除备份「{backup_subdir}」")
    else:
        CustomDialog.error(parent_dialog, "删除失败", f"无法删除备份「{backup_subdir}」，请检查文件权限。")


def _on_restore_backup(parent_dialog, backup_subdir: str) -> None:
    from workers.platform.updater.update_utils import get_backups_dir
    backup_path = os.path.join(get_backups_dir(), backup_subdir)
    if not os.path.isdir(backup_path):
        CustomDialog.error(parent_dialog, "恢复失败", "备份目录不存在。")
        return
    file_list = _get_backup_file_list(backup_path)
    file_text = "\n".join(file_list)
    file_count = sum(1 for item in file_list if "├" in item and "(空)" not in item)
    confirmed = CustomDialog.confirm(
        parent_dialog,
        "恢复配置备份",
        f"即将恢复备份「{backup_subdir}」，\n"
        f"将覆盖当前 config/ 目录中的以下 {file_count} 个文件：\n\n{file_text}\n\n"
        "当前配置将被覆盖，此操作不可撤销。",
        ok_text="确定并重启",
    )
    if not confirmed:
        return
    if not restore_config_from_backup(backup_subdir):
        CustomDialog.error(parent_dialog, "恢复失败", "配置恢复失败，请检查日志。")
        return
    CustomDialog.information(
        parent_dialog, "恢复完成",
        "配置已成功恢复，需要重启才能生效。\n\n点击「确定」后将自动关闭应用。",
    )
    main_window = _get_main_window(parent_dialog)
    if main_window:
        main_window.close()


def _on_cleanup_all_backups(parent_dialog, page: QWidget) -> None:
    backups = list_backups()
    if not backups:
        return
    total_count = len(backups)
    total_size = sum(backup["size_mb"] for backup in backups)
    confirmed = CustomDialog.confirm(
        parent_dialog,
        "清理全部备份",
        f"确定删除全部 {total_count} 个配置备份？\n"
        f"这将释放约 {total_size:.1f} MB 空间。\n\n"
        "建议保留至少一个备份，以防需要回退配置。\n此操作不可撤销。",
    )
    if not confirmed:
        return
    success_count = sum(1 for backup in backups if delete_backup(backup["name"]))
    _refresh_backup_list(page, parent_dialog)
    if success_count == total_count:
        CustomDialog.information(
            parent_dialog, "清理完成",
            f"已成功清理全部 {total_count} 个配置备份，释放 {total_size:.1f} MB 空间。",
        )
    else:
        CustomDialog.warning(
            parent_dialog, "部分清理失败",
            f"成功清理 {success_count}/{total_count} 个备份，部分文件可能正在使用中。",
        )
