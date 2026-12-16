"""API 配置设置页（Fluent）。

v3.1 的多服务商分桶结构保持不变；界面改用 SettingCard 行，
测试连接、网页版登录与 Chromium 安装的线程/信号链路保持原状。
"""

import logging
import os
import threading

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QButtonGroup, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, CardWidget, RadioButton

from components.theme.theme_colors import tc
from workers.shell.settings.api_providers import (
    API_PROVIDERS,
    DEFAULT_ACTIVE_PROVIDER,
    PROVIDER_CUSTOM,
    default_providers_section,
    get_provider,
    migrate_config,
    web_supported,
)
from workers.shell.settings.fluent import (
    ButtonRow,
    ComboBoxRow,
    SettingsPageBase,
    add_row,
    button_row,
    combo_row,
    info_row,
    line_edit_row,
    spin_row,
    switch_row,
)
from workers.shell.settings.fluent.icons import page_icon

_logger = logging.getLogger("StarDebate.settings.api_config")


def _hook_ai_settings(func: str, success: bool = True, result=None):
    """监视钩子：AI 总开关相关函数执行。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        if mgr is not None:
            mgr.log_function_call(
                "settings.api_config", func, success, result=result,
            )
    except Exception:
        _logger.debug("AI 设置监视钩子失败", exc_info=True)

# 主窗口引用缓存（用于刷新标题栏登录按钮）
_main_window_ref = None


class _LoginSignal(QObject):
    """跨线程登录完成信号（用信号槽代替 QTimer.singleShot，更可靠）"""
    done = pyqtSignal(object, object, bool)  # page, btn, success


_login_signal = _LoginSignal()
_login_signal.done.connect(
    lambda p, b, s: _on_login_done(p, b, s)
)


def _get_main_window():
    """获取主窗口引用（优先用缓存，兜底用 topLevelWidgets 查找）"""
    global _main_window_ref
    if _main_window_ref is not None:
        return _main_window_ref
    try:
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            _logger.debug("get_main_window: QApplication.instance() 为空")
            return None
        for w in app.topLevelWidgets():
            meta = type(w).__name__
            if hasattr(w, '_refresh_web_login_btn'):
                _logger.debug("get_main_window: 找到主窗口 %s", meta)
                _main_window_ref = w
                return w
            _logger.debug("get_main_window: 略过顶层窗口 %s", meta)
        _logger.debug("get_main_window: 未找到主窗口")
    except Exception as e:
        _logger.debug("get_main_window 异常: %s", e)
    return None


# ═══════════════════════════════════════
#  页面元信息
# ═══════════════════════════════════════

PAGE_INFO = {
    "id": "api_config",
    "name": "API 配置",
    "icon": "api.svg",
    "order": 10,
    "author": "StarDebate",
    "version": "4.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    # 置空：保存必须走 AppConfigManager.save_api_config()（字段级加密 + 原子写）。
    # 框架默认 save_config() 会明文 json.dump 到该文件，等于绕过加密。
    "save_path": "",
    "auto_save": True,
}


def get_default_config() -> dict:
    """默认配置（v3.1 分桶结构，唯一来源：config.defaults.json 的 api 分区）"""
    from workers.shell.settings.api_providers import default_api_config
    cfg = default_api_config()
    cfg.setdefault("active_provider", DEFAULT_ACTIVE_PROVIDER)
    cfg.setdefault("providers", default_providers_section())
    return cfg


# ── Provider Type 选项 ──
PROVIDER_OPTIONS = [
    ("auto", "自动检测", "无 API Key 时自动使用网页版"),
    ("api", "API 模式", "使用 API Key 连接 AI 服务"),
    ("web", "网页版", "通过浏览器访问 AI 网站（无需 API Key）"),
]


def _get_ptype(page) -> str:
    """获取当前选中的 provider_type"""
    grp = getattr(page, "_provider_radio_group", None)
    if grp:
        btn = grp.checkedButton()
        if btn and hasattr(btn, "_ptype"):
            return btn._ptype
    return "auto"


def _get_active_provider(page) -> str:
    """获取当前选中的服务商 ID"""
    return getattr(page, "_active_provider", DEFAULT_ACTIVE_PROVIDER)


def _web_available(page) -> bool:
    """当前服务商是否支持网页版（仅 DeepSeek 有网页版 Provider）"""
    return web_supported(_get_active_provider(page))


def _show_api_card(page, show: bool):
    """显示/隐藏 API 设置卡片"""
    card = getattr(page, "_api_card_container", None)
    if card:
        card.setVisible(show)


def _show_web_card(page, show: bool):
    """显示/隐藏网页版设置卡片"""
    card = getattr(page, "_web_card_container", None)
    if card:
        card.setVisible(show)


def _show_chromium_card(page, show: bool):
    """显示/隐藏 Chromium 引擎卡片"""
    card = getattr(page, "_chromium_card_container", None)
    if card:
        card.setVisible(show)


def _apply_web_availability(page):
    """根据活动服务商锁定/解锁 AI 来源选项。

    非 DeepSeek 服务商无网页版：置灰「自动检测」「网页版」并强制 API 模式；
    切回 DeepSeek 时恢复可选，但不自动恢复 web（避免隐性状态复活）。
    """
    radios = getattr(page, "_provider_radios", None)
    if not radios:
        return
    available = _web_available(page)
    for key in ("auto", "web"):
        rb = radios.get(key)
        if rb:
            rb.setEnabled(available)

    api_rb = radios.get("api")
    if not available and api_rb is not None and not api_rb.isChecked():
        # 非 DeepSeek 且当前选中 web/auto → 强制落回 API 模式
        api_rb.setChecked(True)
    _on_provider_changed(page)


def _notify_content_height_changed(page):
    """卡片显隐后通知设置对话框重算内容区高度。

    SettingsDialog 会把内容区 min/max 高度钳到页面初始 sizeHint；AI 来源
    切换（尤其「自动检测」同时显示 Web + Chromium 卡片）会改变所需高度约
    244px，不重算就会把卡片压缩重叠。build_page 阶段页面尚未挂到父链，
    此处会安全跳过。
    """
    w = page.parentWidget()
    while w is not None:
        if hasattr(w, "refresh_content_height"):
            try:
                w.refresh_content_height()
            except Exception:
                pass
            return
        w = w.parentWidget()


def _on_provider_changed(page):
    """AI 来源变化时更新卡片可见性"""
    ptype = _get_ptype(page)
    if not _web_available(page):
        ptype = "api"  # 非 DeepSeek 锁定 API 模式

    _show_api_card(page, ptype in ("auto", "api"))
    web_visible = _web_available(page) and ptype in ("auto", "web")
    _show_web_card(page, web_visible)
    _show_chromium_card(page, web_visible)
    _notify_content_height_changed(page)


# ═══════════════════════════════════════
#  AI 总开关
# ═══════════════════════════════════════


def _get_show_ai_status_button() -> bool:
    """读取「显示导航栏 AI 状态按钮」偏好（config.json）。"""
    mw = _get_main_window()
    if mw is None:
        return False
    try:
        return bool(
            mw._app_cfg.load_full_config().get("show_ai_status_button", False)
        )
    except Exception:
        _logger.debug("读取 show_ai_status_button 失败", exc_info=True)
        return False


def _on_pause_ai_toggled(page, checked: bool):
    """设置页「暂停 AI」开关。"""
    try:
        from workers.ai.control.ai_notify import show_ai_infobar
        from workers.ai.control.ai_state import get_ai_state

        get_ai_state().set_paused(bool(checked), source="settings")
        parent = getattr(page, "_parent_dialog", None) or page.window()
        show_ai_infobar(parent, bool(checked))
        _hook_ai_settings("_on_pause_ai_toggled", True, result=f"paused={bool(checked)}")
    except Exception:
        _logger.exception("切换 AI 暂停状态失败")
        _hook_ai_settings("_on_pause_ai_toggled", False)


def _on_show_ai_button_toggled(page, checked: bool):
    """设置页「在导航栏显示 AI 状态按钮」开关。"""
    try:
        from workers.ai.control.ai_notify import show_ai_button_infobar

        mw = _get_main_window()
        if mw is not None:
            try:
                mw._app_cfg.save_config(show_ai_status_button=bool(checked))
            except Exception:
                _logger.debug("保存 show_ai_status_button 失败", exc_info=True)
            setter = getattr(mw, "set_ai_status_button_visible", None)
            if callable(setter):
                setter(bool(checked))
        parent = getattr(page, "_parent_dialog", None) or page.window()
        show_ai_button_infobar(parent, bool(checked))
        _hook_ai_settings(
            "_on_show_ai_button_toggled", True, result=f"visible={bool(checked)}"
        )
    except Exception:
        _logger.exception("切换 AI 状态按钮显示失败")
        _hook_ai_settings("_on_show_ai_button_toggled", False)


def _build_ai_switch_group(page, parent_dialog):
    """构建页面顶部的「AI 总开关」分组。"""
    page._parent_dialog = parent_dialog

    from workers.ai.control.ai_state import get_ai_state

    group = page.add_group("AI 总开关")

    page._pause_ai_switch = switch_row(
        "ai_status.svg",
        "暂停 AI",
        "暂停期间不发起任何 AI 请求（含连接测试与插件调用），重启后自动恢复",
        get_ai_state().is_paused(),
        lambda checked: _on_pause_ai_toggled(page, checked),
    )
    add_row(group, page._pause_ai_switch)

    page._show_ai_button_switch = switch_row(
        "ai_status.svg",
        "在左侧导航栏显示 AI 状态按钮",
        "开启后可在「设置」按钮上方一键暂停/恢复 AI（重启后仍保留）",
        _get_show_ai_status_button(),
        lambda checked: _on_show_ai_button_toggled(page, checked),
    )
    add_row(group, page._show_ai_button_switch)
    return group


def _build_provider_radios(parent, page, current_config):
    """构建 AI 来源单选组（Fluent RadioButton）。"""
    card = CardWidget()
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(6)
    title = BodyLabel("AI 来源")
    title.setStyleSheet("font-weight: bold;")
    layout.addWidget(title)

    group = QButtonGroup(page)
    page._provider_radio_group = group
    page._provider_radios = {}
    ptype = current_config.get("provider_type", "auto")

    for index, (key, label, description) in enumerate(PROVIDER_OPTIONS):
        radio = RadioButton(label, card)
        radio._ptype = key
        radio.setStyleSheet(f"RadioButton {{ font-size: 16px; color: {tc('text')}; }}")
        if key == ptype:
            radio.setChecked(True)
        group.addButton(radio, index)
        layout.addWidget(radio)
        if description:
            hint = CaptionLabel(description, card)
            hint.setContentsMargins(28, 0, 0, 0)
            hint.setStyleSheet(
                f"font-size: 12px; color: {tc('muted')}; background: transparent;"
            )
            layout.addWidget(hint)
        page._provider_radios[key] = radio

    group.buttonClicked.connect(lambda _button: _on_provider_changed(page))
    return card


# ── 服务商切换与模型选择辅助 ──

_MODEL_CUSTOM_VALUE = "__custom__"


def _log_provider_switch(old_id: str, new_id: str):
    """服务商切换写入调试监视（命中"与 API 有关"钩子规则）"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        if mgr.is_monitor_enabled("api_watch"):
            mgr.log_api_result(
                endpoint=f"provider:{new_id}", method="SWITCH", status_code=200,
                request_summary=(
                    f"API 服务商切换 | {API_PROVIDERS.get(old_id, {}).get('name', old_id)}"
                    f" → {API_PROVIDERS.get(new_id, {}).get('name', new_id)}"
                ),
            )
    except Exception:
        pass


def _collect_current_model(page) -> str:
    """从 UI 读取当前模型名（下拉选中值或自定义输入值）。"""
    provider_id = _get_active_provider(page)
    preset = get_provider(provider_id)
    custom_row = getattr(page, "_model_custom_row", None)
    custom_text = custom_row.text().strip() if custom_row is not None else ""
    if not preset["models"]:
        return custom_text
    combo = getattr(page, "_model_combo", None)
    if combo is None:
        return preset["default_model"]
    value = combo.currentData()
    if value == _MODEL_CUSTOM_VALUE:
        return custom_text
    return value or preset["default_model"]


def _collect_current_url(page) -> str:
    """从 UI 读取当前 API 端点（预置服务商取预设值）"""
    pid = _get_active_provider(page)
    if pid == PROVIDER_CUSTOM:
        edit = getattr(page, "_endpoint_edit", None)
        return edit.text().strip() if edit is not None and hasattr(edit, "text") else ""
    return get_provider(pid)["api_url"]


def _sync_active_bucket(page):
    """将当前 UI 状态写回活动服务商的配置桶（切换前/保存前调用）"""
    pid = _get_active_provider(page)
    buckets = getattr(page, "_providers_cfg", None)
    if buckets is None:
        return
    bucket = buckets.setdefault(pid, {})
    key_edit = getattr(page, "_edit_key", None)
    if key_edit is not None and hasattr(key_edit, "text"):
        bucket["api_key"] = key_edit.text().strip()
    bucket["model"] = _collect_current_model(page)
    if pid == PROVIDER_CUSTOM:
        bucket["api_url"] = _collect_current_url(page)


def _rebuild_model_combo(page, provider_id: str, select_model: str = ""):
    """按服务商重建模型下拉选项，并恢复上次选择的模型。"""
    combo = getattr(page, "_model_combo", None)
    custom_row = getattr(page, "_model_custom_row", None)
    if combo is None:
        return
    preset = get_provider(provider_id)
    models = list(preset["models"])

    combo.blockSignals(True)
    combo.clear()
    for model in models:
        combo.addItem(model, userData=model)
    combo.addItem("自定义…", userData=_MODEL_CUSTOM_VALUE)

    if select_model and select_model in models:
        combo.setCurrentIndex(models.index(select_model))
        custom_visible = False
    elif select_model:
        combo.setCurrentIndex(len(models))
        custom_visible = True
    else:
        combo.setCurrentIndex(0)
        custom_visible = not models
    combo.blockSignals(False)

    if custom_row is not None:
        custom_row.setVisible(custom_visible)
        custom_row.lineEdit.setText(select_model if custom_visible else "")


def _on_model_combo_changed(page, value):
    """模型下拉切换：选择「自定义…」时显示手输框。"""
    custom_row = getattr(page, "_model_custom_row", None)
    if custom_row is None:
        return
    custom_row.setVisible(value == _MODEL_CUSTOM_VALUE)
    if value == _MODEL_CUSTOM_VALUE:
        custom_row.lineEdit.setFocus()


def _on_active_provider_changed(page, new_id):
    """服务商下拉切换：同步桶、刷新端点/Key/模型/网页版锁。"""
    old_id = _get_active_provider(page)
    if new_id == old_id or new_id not in API_PROVIDERS:
        return

    _sync_active_bucket(page)
    page._active_provider = new_id
    bucket = page._providers_cfg.get(new_id) or {}
    preset = get_provider(new_id)

    endpoint_edit = getattr(page, "_endpoint_edit", None)
    if endpoint_edit is not None:
        if new_id == PROVIDER_CUSTOM:
            endpoint_edit.setReadOnly(False)
            endpoint_edit.setText(bucket.get("api_url", ""))
        else:
            endpoint_edit.setReadOnly(True)
            endpoint_edit.setText(preset["api_url"])

    key_edit = getattr(page, "_edit_key", None)
    if key_edit is not None:
        key_edit.setText(bucket.get("api_key", ""))

    _rebuild_model_combo(page, new_id, bucket.get("model", ""))
    _apply_web_availability(page)
    _log_provider_switch(old_id, new_id)


def _build_test_config(page) -> dict:
    """按当前 UI 状态构建连接测试配置"""
    pid = _get_active_provider(page)
    preset = get_provider(pid)
    key_edit = getattr(page, "_edit_key", None)
    return {
        "api_url": _collect_current_url(page) or preset["api_url"],
        "api_key": key_edit.text().strip() if key_edit is not None else "",
        "model": _collect_current_model(page) or preset["default_model"],
    }


def _build_api_card(parent, page, current_config):
    """服务商、端点、密钥、模型与测试连接。"""
    group = parent.add_group("服务商与凭据")
    active_id = _get_active_provider(page)
    active_bucket = page._providers_cfg.get(active_id) or {}
    preset = get_provider(active_id)

    provider_row = ComboBoxRow(
        "api.svg", "服务商", "切换服务商时会分别保存各自的密钥与模型"
    )
    for provider_id, provider in API_PROVIDERS.items():
        provider_row.comboBox.addItem(provider["name"], userData=provider_id)
    index = provider_row.comboBox.findData(active_id)
    if index >= 0:
        provider_row.comboBox.setCurrentIndex(index)
    provider_row.valueChanged.connect(
        lambda value: _on_active_provider_changed(page, value)
    )
    page._provider_combo = provider_row.comboBox
    group.addSettingCard(provider_row)

    endpoint_row = line_edit_row(
        "api.svg", "API 端点",
        "预置服务商使用官方端点；自定义服务商可填写代理地址",
        preset["api_url"] if active_id != PROVIDER_CUSTOM
        else active_bucket.get("api_url", ""),
        "https://your-proxy.example.com/v1/chat/completions",
        read_only=active_id != PROVIDER_CUSTOM,
    )
    page._endpoint_edit = endpoint_row.lineEdit
    group.addSettingCard(endpoint_row)

    key_row = line_edit_row(
        "key.svg", "API Key",
        "密钥按服务商分桶保存；点击右侧按钮可切换明文显示",
        active_bucket.get("api_key", ""), "sk-...", password=True,
    )
    page._edit_key = key_row.lineEdit
    group.addSettingCard(key_row)

    model_row = combo_row(
        "api.svg", "模型", "选择预设模型，或选择「自定义…」手动输入模型名",
        options=[], current=None,
    )
    page._model_combo = model_row.comboBox
    model_row.valueChanged.connect(
        lambda value: _on_model_combo_changed(page, value)
    )
    group.addSettingCard(model_row)

    page._model_custom_row = line_edit_row(
        "api.svg", "自定义模型", "填写服务商支持的模型名称，例如 qwen-plus",
        "", "输入模型名称",
    )
    page._model_custom_row.setVisible(False)
    group.addSettingCard(page._model_custom_row)
    _rebuild_model_combo(page, active_id, active_bucket.get("model", ""))

    test_row = button_row(
        "check.svg", "连接测试", "使用当前服务商、端点与模型发起一次真实请求",
        "测试连接", primary=True,
    )
    page._btn_test = test_row.button
    test_row.clicked.connect(lambda: _on_test_clicked(page, parent))
    group.addSettingCard(test_row)

    page._credential_state_row = info_row(
        "key.svg", "凭据存储", _credential_state_text(current_config)
    )
    group.addSettingCard(page._credential_state_row)
    return group


def _on_test_clicked(page, parent):
    from components.dialogs.popup_dialog import CustomDialog

    button = getattr(page, "_btn_test", None)
    key_edit = getattr(page, "_edit_key", None)
    key = key_edit.text().strip() if key_edit is not None else ""
    if not key:
        CustomDialog.warning(parent, "提示", "请先填写 API Key")
        return
    test_config = _build_test_config(page)
    if not test_config.get("api_url"):
        CustomDialog.warning(parent, "提示", "自定义服务商需要先填写 API 端点")
        return

    from workers.shell.settings.api_test_worker import APITestWorker

    if button is not None:
        button.setEnabled(False)
        button.setText("测试中...")
    worker = APITestWorker(test_config)

    def on_result(success, message):
        # 对话框可能在请求期间已关闭，控件被销毁时直接忽略回调。
        try:
            if button is not None:
                button.setEnabled(True)
                button.setText("测试连接")
            if success:
                CustomDialog.information(parent, "连接成功", message)
            else:
                CustomDialog.warning(parent, "连接失败", message)
        except RuntimeError:
            _logger.debug("测试回调到达时设置页已销毁")
        except Exception:
            _logger.exception("处理连接测试结果失败")

    worker.test_finished.connect(on_result)
    worker.start()
    page._test_worker = worker


def _label_row(icon_name: str, title: str, label: QWidget):
    from qfluentwidgets import SettingCard

    card = SettingCard(page_icon(icon_name), title, None)
    card.setMinimumHeight(50)
    card.setMaximumHeight(16777215)
    card.hBoxLayout.addWidget(label, 1, Qt.AlignRight)
    card.hBoxLayout.addSpacing(16)
    return card


def _build_web_card(parent, page):
    """网页版登录状态与操作。"""
    group = parent.add_group("网页版登录")
    page._web_status_label = BodyLabel("检测中...", group)
    page._web_status_label.setWordWrap(True)
    group.addSettingCard(_label_row("key.svg", "登录状态", page._web_status_label))

    login_row = ButtonRow(
        "key.svg", "DeepSeek 网页版",
        "登录后可免 API Key 使用网页版", "登录 DeepSeek 网页版", True,
    )
    page._btn_web_login = login_row.button
    login_row.clicked.connect(lambda: _on_login_clicked(page))
    group.addSettingCard(login_row)

    logout_row = ButtonRow(
        "trash.svg", "清除登录状态", "删除本地保存的浏览器会话", "清除登录状态"
    )
    page._btn_web_logout = logout_row.button
    logout_row.clicked.connect(lambda: _on_logout_clicked(page))
    group.addSettingCard(logout_row)
    return group


def _build_chromium_card(parent, page):
    """Chromium 安装状态与操作。"""
    group = parent.add_group("Chromium 引擎")
    page._chromium_status_label = BodyLabel("检测中...", group)
    page._chromium_status_label.setWordWrap(True)
    group.addSettingCard(
        _label_row("download.svg", "安装状态", page._chromium_status_label)
    )

    install_row = ButtonRow(
        "download.svg", "安装 Chromium",
        "网页版需要 Playwright Chromium（约 130MB）", "安装 Chromium", True,
    )
    page._btn_chromium_install = install_row.button
    install_row.clicked.connect(lambda: _on_install_chromium(page))
    group.addSettingCard(install_row)
    return group


def _build_timeout_card(parent, page, current_config):
    """网页版超时与重试。"""
    group = parent.add_group("网页版超时与重试")
    page._edit_timeout = spin_row(
        "api.svg", "单次超时", "网页版单次请求的最长等待时间",
        int(current_config.get("webai_timeout", 60)), 10, 300, 5, " 秒",
    )
    page._edit_retry = spin_row(
        "api.svg", "最大重试", "请求失败后的最大重试次数",
        int(current_config.get("webai_max_retries", 2)), 0, 10, 1, " 次",
    )
    group.addSettingCard(page._edit_timeout)
    group.addSettingCard(page._edit_retry)
    return group


def _format_logged_in_text(state_path: str) -> str:
    """格式化已登录状态文本（含 session 有效期）"""
    import os, time as _time
    if os.path.exists(state_path):
        mtime = os.path.getmtime(state_path)
        age_days = (_time.time() - mtime) / 86400
        remain_days = max(0, 30 - age_days)
        return f"已登录  |  Session 剩余约 {remain_days:.0f} 天"
    return "已登录"


def _set_status(label, text: str, color: str) -> None:
    if label is None:
        return
    label.setText(text)
    label.setStyleSheet(f"color: {color};")


def _lazy_refresh_status_once(page) -> None:
    """轻量刷新状态（页面切入时调用，不启动 Chrome / 子进程）。"""
    try:
        from workers.ai.web.web_ai_manager import get_web_ai_manager

        manager = get_web_ai_manager()
        authenticated = manager.is_authenticated("deepseek")
        label = getattr(page, "_web_status_label", None)
        button = getattr(page, "_btn_web_login", None)
        if authenticated:
            _set_status(
                label,
                _format_logged_in_text(manager.get_state_path("deepseek")),
                tc("accent_green"),
            )
            if button is not None:
                button.setChecked(True)
                button.setText("已登录 · 点击登出")
        else:
            _set_status(label, "未登录  |  请先登录 DeepSeek 网页版", tc("warning"))
            if button is not None:
                button.setChecked(False)
                button.setText("登录 DeepSeek 网页版")
    except Exception:
        _logger.debug("刷新网页版登录状态失败", exc_info=True)

    try:
        from workers.ai.web.chromium_checker import get_chromium_checker

        installed = get_chromium_checker().is_chromium_installed_fast()
        label = getattr(page, "_chromium_status_label", None)
        button = getattr(page, "_btn_chromium_install", None)
        if installed:
            _set_status(label, "Chromium 已安装", tc("accent_green"))
            if button is not None:
                button.setEnabled(False)
                button.setText("Chromium 已安装")
        else:
            _set_status(
                label,
                "Chromium 未安装  |  需下载 ~130MB（仅网页版需要）",
                tc("warning"),
            )
            if button is not None:
                button.setEnabled(True)
                button.setText("安装 Chromium")
    except Exception:
        _logger.debug("刷新 Chromium 状态失败", exc_info=True)


def _refresh_web_status(page) -> None:
    _lazy_refresh_status_once(page)


def _refresh_chromium_status(page) -> None:
    try:
        from workers.ai.web.chromium_checker import get_chromium_checker

        checker = get_chromium_checker()
        installed = checker.is_chromium_installed()
        version = checker.get_chromium_version() if installed else ""
        label = getattr(page, "_chromium_status_label", None)
        button = getattr(page, "_btn_chromium_install", None)
        if installed:
            _set_status(label, f"Chromium 已安装  {version}", tc("accent_green"))
            if button is not None:
                button.setEnabled(False)
                button.setText("Chromium 已安装")
        else:
            _set_status(
                label,
                "Chromium 未安装  |  需下载 ~130MB（仅网页版需要）",
                tc("warning"),
            )
            if button is not None:
                button.setEnabled(True)
                button.setText("安装 Chromium")
    except Exception:
        _logger.debug("刷新 Chromium 状态失败", exc_info=True)


def _on_login_clicked(page):
    """登录按钮点击：自动登录（临时线程，不阻塞 UI）"""
    from components.dialogs.popup_dialog import CustomDialog
    from workers.ai.web.web_ai_manager import get_web_ai_manager
    wm = get_web_ai_manager()

    btn = getattr(page, "_btn_web_login", None)
    if btn is None:
        return

    if wm.is_authenticated("deepseek"):
        result = CustomDialog.question(
            page, "确认登出", "确定要清除 DeepSeek 登录状态吗？\n下次使用将需要重新登录。"
        )
        if result:
            wm.logout("deepseek")
        _refresh_web_status(page)
        _refresh_title_bar_login_btn()
        return

    # 未登录 → 在临时线程中执行 provider.try_auto_login
    btn.setEnabled(False)
    btn.setText("登录中...")

    import threading
    provider = wm.get_provider("deepseek")
    state_path = wm.get_state_path("deepseek")

    def _run():
        try:
            ok = provider.try_auto_login(state_path)
            # 用信号线程安全地回到主线程回调（比 QTimer.singleShot 更可靠）
            _login_signal.done.emit(page, btn, ok)
        except Exception as e:
            _logger.error("登录线程异常: %s", e, exc_info=True)
            _login_signal.done.emit(page, btn, False)

    threading.Thread(target=_run, daemon=True).start()


def _refresh_title_bar_login_btn():
    """同步刷新主界面标题栏的登录按钮"""
    mw = _get_main_window()
    if mw is None:
        return
    try:
        mw._refresh_web_login_btn()
    except Exception:
        pass


def _on_login_done(page, btn, success: bool, error: str = ""):
    """登录完成回调（在主线程执行，由信号触发）"""
    try:
        _refresh_title_bar_login_btn()
        _refresh_web_status(page)

        if btn is not None:
            btn.setEnabled(True)
            btn.setText("登录 DeepSeek 网页版")

        if not success and error and "未完成" not in error and "取消" not in error:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(page, "登录失败", error)
    except Exception as e:
        _logger.error("登录完成回调异常: %s", e, exc_info=True)


def _on_logout_clicked(page):
    """清除登录状态按钮"""
    from components.dialogs.popup_dialog import CustomDialog
    result = CustomDialog.question(
        page, "确认清除", "确定要清除 DeepSeek 登录状态吗？\n下次使用将需要重新登录。"
    )
    if not result:
        return

    from workers.ai.web.web_ai_manager import get_web_ai_manager
    wm = get_web_ai_manager()
    wm.logout("deepseek")
    _refresh_web_status(page)
    _refresh_title_bar_login_btn()


def _on_install_chromium(page):
    """安装 Chromium 按钮"""
    btn = getattr(page, "_btn_chromium_install", None)
    if btn is None:
        return

    from workers.ai.web.chromium_checker import get_chromium_checker
    checker = get_chromium_checker()

    if checker.is_playwright_installed() and checker.is_chromium_installed():
        return  # 已安装

    btn.setEnabled(False)

    def on_progress(pct: float, text: str):
        try:
            btn.setText(f"下载中 {int(pct * 100)}%")
        except Exception:
            pass

    from PyQt5.QtCore import QThread, pyqtSignal

    class InstallThread(QThread):
        progress = pyqtSignal(float, str)
        finished = pyqtSignal(bool)

        def run(self):
            try:
                checker = get_chromium_checker()
                if not checker.is_playwright_installed():
                    ok = checker.install_playwright(
                        lambda p, t: self.progress.emit(p * 0.3, t)
                    )
                    if not ok:
                        self.finished.emit(False)
                        return
                ok = checker.install_chromium(
                    lambda p, t: self.progress.emit(0.3 + p * 0.7, t)
                )
                self.finished.emit(ok)
            except Exception:
                self.finished.emit(False)

    thread = InstallThread(page)
    thread.progress.connect(on_progress)

    def on_done(success):
        try:
            btn.setEnabled(True)
            if success:
                btn.setText("Chromium 已安装")
            else:
                btn.setText("安装失败，点击重试")
            _refresh_chromium_status(page)
        except RuntimeError:
            _logger.debug("安装回调到达时设置页已销毁")
        except Exception:
            _logger.exception("处理 Chromium 安装结果失败")

    thread.finished.connect(on_done)
    thread.start()
    page._install_thread = thread


# ═══════════════════════════════════════
#  主构建函数
# ═══════════════════════════════════════

def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return _build_page_impl(parent_dialog, current_config)
    except BaseException:
        import traceback

        traceback.print_exc()
        _logger.exception("API 配置页构建失败")
        fallback = SettingsPageBase(
            parent_dialog, "API 配置", "页面加载失败，请查看日志后重试。"
        )
        fallback._api_fallback = True
        return fallback


def _load_page_config(fallback: dict) -> dict:
    """页面数据唯一权威来源：AppConfigManager 的分桶配置（Key 已解密）。

    save_path 置空后框架不再直接读 api_config.json，本函数因此必须自己取值：
    直接 json.load 只能拿到 api_key_enc，输入框会显示为空。
    """
    mw = _get_main_window()
    app_cfg = getattr(mw, "_app_cfg", None) if mw is not None else None
    if app_cfg is not None:
        try:
            return app_cfg.load_bucketed_api_config()
        except Exception:
            _logger.exception("读取分桶 API 配置失败")
    return fallback or get_default_config()


def _credential_state_text(config: dict) -> str:
    """凭据存储状态文案（与服务商无关的总览口径）。"""
    try:
        from workers.platform.secure_store import api_key_vault
        return api_key_vault.state_text(config)
    except Exception:
        _logger.debug("凭据存储状态判定失败", exc_info=True)
        return "未知"


def _build_page_impl(parent_dialog, current_config: dict) -> QWidget:
    _get_main_window()
    current_config = migrate_config(_load_page_config(current_config))
    if not current_config.get("provider_type"):
        current_config["provider_type"] = "api"

    page = SettingsPageBase(
        parent_dialog, "API 配置", "配置 AI 连接方式，支持 API 与网页版"
    )
    active_id = current_config.get("active_provider", DEFAULT_ACTIVE_PROVIDER)
    if active_id not in API_PROVIDERS:
        active_id = DEFAULT_ACTIVE_PROVIDER
    page._active_provider = active_id
    page._providers_cfg = {
        provider_id: dict(bucket or {})
        for provider_id, bucket in (current_config.get("providers") or {}).items()
    }
    for provider_id, empty in default_providers_section().items():
        page._providers_cfg.setdefault(provider_id, dict(empty))

    _build_ai_switch_group(page, parent_dialog)
    page.add_widget(_build_provider_radios(page, page, current_config))
    page._api_card_container = _build_api_card(page, page, current_config)
    page._web_card_container = _build_web_card(page, page)
    page._chromium_card_container = _build_chromium_card(page, page)
    page._timeout_card_container = _build_timeout_card(page, page, current_config)

    _apply_web_availability(page)

    def _on_page_activated():
        _lazy_refresh_status_once(page)

    page.on_page_activated = _on_page_activated
    page._saved_config = {
        "max_tokens": current_config.get("max_tokens", 16384),
        "temperature": current_config.get("temperature", 0.7),
    }
    return page


def collect_config(page_widget: QWidget) -> dict:
    """收集页面所有配置（v3.1 分桶结构）"""
    if getattr(page_widget, "_api_fallback", False):
        _logger.warning("API 配置页处于兜底状态，返回默认配置")
        return get_default_config()

    _sync_active_bucket(page_widget)
    cfg = page_widget._saved_config.copy()

    # 服务商分桶
    cfg["active_provider"] = _get_active_provider(page_widget)
    cfg["providers"] = {
        pid: dict(bucket)
        for pid, bucket in page_widget._providers_cfg.items()
    }

    # Provider 类型（非 DeepSeek 由锁强制为 api）
    cfg["provider_type"] = _get_ptype(page_widget)

    # 超时与重试（SiSpinBox 使用 .value()）
    try:
        t = getattr(page_widget, "_edit_timeout", None)
        if t is not None and hasattr(t, "value"):
            cfg["webai_timeout"] = t.value()
    except Exception:
        cfg["webai_timeout"] = 60

    try:
        r = getattr(page_widget, "_edit_retry", None)
        if r is not None and hasattr(r, "value"):
            cfg["webai_max_retries"] = r.value()
    except Exception:
        cfg["webai_max_retries"] = 2

    # 写入必须走 AppConfigManager（字段级加密 + 原子写）。
    # 返回空 dict：框架拿到空配置不会写文件（save_path 已置空）。
    mw = _get_main_window()
    app_cfg = getattr(mw, "_app_cfg", None) if mw is not None else None
    if app_cfg is not None:
        try:
            app_cfg.save_api_config(cfg)
        except Exception:
            _logger.exception("保存 API 配置失败")
    return {}
