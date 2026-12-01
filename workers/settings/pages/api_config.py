"""
API 配置设置页 — 使用 PyQt-SiliconUI 重构版组件
v3.0: 新增 Web AI 网页版支持（AI 来源 + 登录管理 + Chromium 检测）
v3.1: 新增多服务商支持（DeepSeek / 通义千问 / Kimi / 智谱 GLM / 自定义），
      分桶存储 API Key 与模型选择，网页版仅限 DeepSeek。
"""

import logging

from PyQt5.QtCore import Qt, QObject, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QButtonGroup,
)

# PyQt-SiliconUI 重构版组件
from siui.components.widgets import SiLabel
from siui.components.editbox import SiCapsuleLineEdit
from siui.components.button import (
    SiPushButtonRefactor, SiProgressPushButton,
    SiRadioButtonR, SiToggleButtonRefactor,
)
from siui.components.combobox import SiComboBox
from siui.core import SiColor, SiGlobal

from components.theme_colors import tc
from components.icon_loader import load_common_icon, load_common_svg_bytes
from siui.components.spinbox.spinbox import SiIntSpinBox

# 服务商预设注册表
from workers.settings.api_providers import (
    API_PROVIDERS,
    DEFAULT_ACTIVE_PROVIDER,
    PROVIDER_CUSTOM,
    PROVIDER_DEEPSEEK,
    default_providers_section,
    get_provider,
    migrate_config,
    web_supported,
)

# 共享设置页工具函数
from workers.settings.pages._page_utils import (
    safe_set_style_data,
    safe_create_card,
    add_silabel,
    make_transparent_row,
)

_logger = logging.getLogger("StarDebate.settings.api_config")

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
    "version": "3.1.0",
    "ui_kit": "legacy",
}

PAGE_CONFIG = {
    "save_path": "config/api_config.json",
    "auto_save": True,
}


def get_default_config() -> dict:
    """默认配置（v3.1 分桶结构）"""
    return {
        "active_provider": DEFAULT_ACTIVE_PROVIDER,
        "providers": default_providers_section(),
        "provider_type": "api",
        "max_tokens": 4096,
        "temperature": 0.7,
        "webai_timeout": 60,
        "webai_max_retries": 2,
    }


def _val(text: str, fallback: str = "未配置") -> str:
    return text if text else fallback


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


def _build_provider_radios(parent, page, current_config):
    """构建 AI 来源单选组（SiRadioButtonR ×3）"""
    container = make_transparent_row(parent)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 4, 0, 4)
    layout.setSpacing(4)

    group = QButtonGroup(parent)
    page._provider_radio_group = group
    page._provider_radios = {}

    ptype = current_config.get("provider_type", "auto")

    for idx, (key, label, desc) in enumerate(PROVIDER_OPTIONS):
        rb = SiRadioButtonR(parent)
        rb.setText(label)
        rb.adjustSize()
        rb._ptype = key

        # [1] 先设置全部主题色（一定要在 setChecked 之前）
        safe_set_style_data(rb, "text_color", tc("text"))
        safe_set_style_data(rb, "indicator_idle_color", tc("overlay"))
        safe_set_style_data(rb, "indicator_idle_strike_color", tc("surface"))
        safe_set_style_data(rb, "indicator_hover_strike_color", tc("hover"))
        safe_set_style_data(rb, "indicator_flash_color", tc("border"))
        safe_set_style_data(rb, "indicator_flash_strike_color", tc("white"))
        safe_set_style_data(rb, "indicator_selected_color", tc("selected_bg"))
        safe_set_style_data(rb, "indicator_selected_strike_color", tc("accent_blue"))

        # [2] 再触发选中（此时 style_data 已正确，_onToggled 能读到主题色）
        if key == ptype:
            rb.setChecked(True)

        # [3] 强制刷新：文字 QSS + 圆点颜色
        #    SiRadioButtonR._initStyle() / _indi_color 均只在构造时初始化一次，
        #    不会自动跟踪 style_data 的变化，需要手动刷新
        rb._initStyle()  # 刷新文字颜色
        rb._indi_color = QColor(tc("selected_bg" if rb.isChecked() else "overlay"))
        rb._indi_strike_color = QColor(tc("accent_blue" if rb.isChecked() else "surface"))
        rb.update()

        group.addButton(rb, idx)
        page._provider_radios[key] = rb
        layout.addWidget(rb)

        # 描述标签
        if desc:
            desc_lbl = SiLabel(parent)
            desc_lbl.setText(desc)
            desc_lbl.setStyleSheet(f"color: {tc('muted')}; font-size: 11px;")
            desc_lbl.setMinimumHeight(16)
            layout.addWidget(desc_lbl)

    group.buttonClicked.connect(lambda: _on_provider_changed(page))
    return container


# ── 服务商切换与模型选择辅助 ──

_MODEL_CUSTOM_VALUE = "__custom__"
_COMBO_FIXED_WIDTH = 320  # 服务商/模型下拉统一固定宽度，防止文字被裁剪


def _style_combo(combo):
    """统一修复 SiComboBox 在真实环境下的两个显示问题：

    1. value_label 截断：关闭 AdjustSizeOnTextChanged（其度量在高 DPI +
       全局字体下偏窄），改为固定宽度占满框内可用区，文字天然左对齐。
    2. 菜单选项文字空白：菜单是独立顶层 Popup 窗口，不在页面控件树内，
       页面级样式刷新覆盖不到，必须显式对菜单做递归样式刷新。
    """
    try:
        from siui.core import Si
        vl = combo.value_label
        vl.setSiliconWidgetFlag(Si.AdjustSizeOnTextChanged, False)
        vl.setFixedWidth(_COMBO_FIXED_WIDTH - 48)
        combo.setFixedWidth(_COMBO_FIXED_WIDTH)
    except Exception:
        _logger.warning("SiComboBox 宽度修复失败", exc_info=True)
    try:
        from siui.core import SiGlobal
        SiGlobal.siui.reloadStyleSheetRecursively(combo.menu())
    except Exception:
        _logger.warning("SiComboBox 菜单样式刷新失败", exc_info=True)


def _log_provider_switch(old_id: str, new_id: str):
    """服务商切换写入调试监视（命中"与 API 有关"钩子规则）"""
    try:
        from workers.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        if mgr.is_monitor_enabled("api_watch"):
            mgr.log_api_result(
                endpoint=f"provider:{new_id}", method="SWITCH", status_code=200,
                request_summary=(
                    f"API 服务商切换 | {get_provider_name(old_id)}"
                    f" → {get_provider_name(new_id)}"
                ),
            )
    except Exception:
        pass


def _collect_current_model(page) -> str:
    """从 UI 读取当前模型名（下拉选中值或自定义输入值）"""
    pid = _get_active_provider(page)
    preset = get_provider(pid)
    edit = getattr(page, "_model_edit", None)
    if not preset["models"]:
        # 自定义服务商：无预设清单，纯手输
        return edit.text().strip() if edit is not None else ""
    combo = getattr(page, "_model_combo", None)
    if combo is None:
        return preset["default_model"]
    value = combo.menu().value()
    if value == _MODEL_CUSTOM_VALUE:
        return edit.text().strip() if edit is not None else ""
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
    """按服务商重建模型下拉选项，并恢复上次选择的模型"""
    combo = getattr(page, "_model_combo", None)
    edit = getattr(page, "_model_edit", None)
    if combo is None or edit is None:
        return

    preset = get_provider(provider_id)
    models = list(preset["models"])

    # 清空菜单（siui SiMenu 无原生 clear，必须手动销毁旧选项）
    # 注意：SiDenseVContainer.removeWidget() 只把控件从数组里 pop 出来，
    # 既不 hide 也不 delete —— 旧选项仍是 body_ 的可见子控件，会与新选项
    # 叠在同一坐标形成文字残影（反复重建一次叠一层）。
    menu = combo.menu()
    for opt in list(menu.options()):
        try:
            menu.body_.removeWidget(opt)
        except Exception:
            pass
        if opt in menu.options_:
            menu.options_.remove(opt)
        try:
            opt.hide()
            opt.setParent(None)
            opt.deleteLater()
        except Exception:
            pass
    menu.current_index = None
    menu.current_value = None
    try:
        menu.body_.arrangeWidget()  # 重排空容器，避免残留尺寸参与动画
    except Exception:
        pass

    if not models:
        # 自定义服务商：隐藏下拉，仅手输
        combo.setVisible(False)
        edit.setVisible(True)
        edit.setText(select_model or "")
        return

    for model in models:
        combo.addOption(model, value=model)
    combo.addOption("自定义…", value=_MODEL_CUSTOM_VALUE)

    if select_model in models:
        combo.menu().setIndex(models.index(select_model))
        combo.value_label.setText(select_model)
        edit.setVisible(False)
        edit.setText("")
    elif select_model:
        combo.menu().setIndex(len(models))  # "自定义…"
        combo.value_label.setText("自定义…")
        edit.setVisible(True)
        edit.setText(select_model)
    else:
        combo.menu().setIndex(0)
        combo.value_label.setText(models[0])
        edit.setVisible(False)
        edit.setText("")

    # 新增选项后刷新菜单样式（菜单是独立 Popup 窗口，页面级刷新覆盖不到）
    try:
        from siui.core import SiGlobal
        SiGlobal.siui.reloadStyleSheetRecursively(menu)
    except Exception:
        pass


def _on_model_combo_changed(page, value):
    """模型下拉切换：选"自定义…"时显示手输框"""
    edit = getattr(page, "_model_edit", None)
    if edit is None:
        return
    if value == _MODEL_CUSTOM_VALUE:
        edit.setVisible(True)
        edit.setFocus()
    else:
        edit.setVisible(False)
        edit.setText("")


def _on_active_provider_changed(page, new_id):
    """服务商下拉切换：同步桶、刷新端点/Key/模型/网页版锁"""
    old_id = _get_active_provider(page)
    if new_id == old_id or new_id not in API_PROVIDERS:
        return

    _sync_active_bucket(page)  # 先把旧服务商的 UI 值存回旧桶
    page._active_provider = new_id
    bucket = page._providers_cfg.get(new_id) or {}
    preset = get_provider(new_id)

    # ── 端点 ──
    lbl = getattr(page, "_endpoint_label", None)
    edit = getattr(page, "_endpoint_edit", None)
    if new_id == PROVIDER_CUSTOM:
        if lbl is not None:
            lbl.setVisible(False)
        if edit is not None:
            edit.setVisible(True)
            edit.setText(bucket.get("api_url", ""))
    else:
        if edit is not None:
            edit.setVisible(False)
        if lbl is not None:
            lbl.setVisible(True)
            lbl.setText(preset["api_url"])

    # ── API Key（来自新服务商的桶） ──
    key_edit = getattr(page, "_edit_key", None)
    if key_edit is not None and hasattr(key_edit, "setText"):
        key_edit.setText(bucket.get("api_key", ""))

    # ── 模型 ──
    _rebuild_model_combo(page, new_id, bucket.get("model", ""))

    # ── 网页版可用性（仅 DeepSeek） ──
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
    """构建 API 设置卡片"""
    card = safe_create_card(parent)

    if card is None:
        from PyQt5.QtWidgets import QFrame, QLabel, QFormLayout
        card = QFrame(parent)
        card.setObjectName("settingsCard")
        card.setStyleSheet(
            f"background-color: {tc('surface')}; border: 1px solid {tc('border')}; "
            f"border-radius: 10px; padding: 16px;"
        )
        # fallback 分支：从活动服务商的桶读取（迁移后无顶层扁平键）
        _active = _get_active_provider(page)
        _bucket = (page._providers_cfg.get(_active) or {}) if hasattr(page, "_providers_cfg") else {}
        _preset = get_provider(_active)
        _url = _bucket.get("api_url") or _preset["api_url"]
        _key = _bucket.get("api_key", "")
        _model = _bucket.get("model") or _preset["default_model"]
        fl = QFormLayout(card)
        fl.setSpacing(8)
        url_lbl = QLabel("API 端点")
        url_lbl.setStyleSheet(f"font-weight: bold; color: {tc('text')};")
        fl.addRow(url_lbl, QLabel(_val(_url)))
        key_lbl = QLabel("API Key")
        key_lbl.setStyleSheet(f"font-weight: bold; color: {tc('text')};")
        api_key_input = QLineEdit(_key)
        api_key_input.setEchoMode(QLineEdit.Password)
        api_key_input.setObjectName("settingsInput")
        fl.addRow(key_lbl, api_key_input)
        model_lbl = QLabel("模型")
        model_lbl.setStyleSheet(f"font-weight: bold; color: {tc('text')};")
        fl.addRow(model_lbl, QLabel(_val(_model)))
        page._edit_key = api_key_input
        return card

    # ── 服务商（下拉选择，主导控件） ──
    provider_row_widget = make_transparent_row(card)
    provider_row = QHBoxLayout(provider_row_widget)
    provider_row.setContentsMargins(0, 0, 0, 0)
    provider_row.setSpacing(12)
    add_silabel(provider_row_widget, "服务商", SiColor.TEXT_B, min_height=18)

    try:
        combo_provider = SiComboBox(provider_row_widget)
        active_id = _get_active_provider(page)
        for idx, (pid, preset) in enumerate(API_PROVIDERS.items()):
            combo_provider.addOption(preset["name"], value=pid)
            if pid == active_id:
                combo_provider.menu().setIndex(idx)
        # setIndex 不触发 indexChanged，需手动同步显示文本
        combo_provider.value_label.setText(get_provider(active_id)["name"])
        combo_provider.setFixedHeight(36)
        _style_combo(combo_provider)
        combo_provider.valueChanged.connect(
            lambda v: _on_active_provider_changed(page, v)
        )
        page._provider_combo = combo_provider
        provider_row.addWidget(combo_provider)
        provider_row.addStretch()
        card.addWidget(provider_row_widget)
    except Exception:
        _logger.warning("服务商下拉创建失败", exc_info=True)
        page._provider_combo = None

    # ── API 端点（预置服务商只读，自定义可编辑；同行互斥显示） ──
    add_silabel(card, "API 端点", SiColor.TEXT_B)

    endpoint_row_widget = make_transparent_row(card)
    endpoint_row = QHBoxLayout(endpoint_row_widget)
    endpoint_row.setContentsMargins(0, 0, 0, 0)
    lbl_endpoint = add_silabel(
        endpoint_row_widget, "", SiColor.TEXT_D, word_wrap=True, min_height=18
    )
    try:
        edit_endpoint = SiCapsuleLineEdit(endpoint_row_widget)
        edit_endpoint.setTitle("")
        safe_set_style_data(edit_endpoint, "title_background_color", tc("surface"))
        safe_set_style_data(edit_endpoint, "text_background_color", tc("base"))
        safe_set_style_data(edit_endpoint, "text_color", tc("text"))
        safe_set_style_data(edit_endpoint, "title_color_idle", tc("muted"))
        safe_set_style_data(edit_endpoint, "title_color_focused", tc("text"))
        try:
            edit_endpoint._initStyleSheet()
        except Exception:
            pass
        edit_endpoint.setPlaceholderText("https://your-proxy.example.com/v1/chat/completions")
        edit_endpoint.setMinimumHeight(36)
    except Exception:
        _logger.warning("SiCapsuleLineEdit(端点) 创建失败，回退 QLineEdit", exc_info=True)
        edit_endpoint = QLineEdit(endpoint_row_widget)
        edit_endpoint.setPlaceholderText("https://your-proxy.example.com/v1/chat/completions")
        edit_endpoint.setObjectName("settingsInput")
    endpoint_row.addWidget(lbl_endpoint)
    endpoint_row.addWidget(edit_endpoint, stretch=1)
    card.addWidget(endpoint_row_widget)
    page._endpoint_label = lbl_endpoint
    page._endpoint_edit = edit_endpoint

    # 初始按活动服务商设置端点显示形态
    if _get_active_provider(page) == PROVIDER_CUSTOM:
        lbl_endpoint.setVisible(False)
        edit_endpoint.setText((page._providers_cfg.get(PROVIDER_CUSTOM) or {}).get("api_url", ""))
    else:
        edit_endpoint.setVisible(False)
        lbl_endpoint.setText(get_provider(_get_active_provider(page))["api_url"])

    # ── API Key（可编辑，读取活动服务商的桶） ──
    add_silabel(card, "API Key", SiColor.TEXT_B)

    key_row_widget = make_transparent_row(card)
    key_row = QHBoxLayout(key_row_widget)
    key_row.setContentsMargins(0, 0, 0, 0)
    key_row.setSpacing(8)

    active_key = (page._providers_cfg.get(_get_active_provider(page)) or {}).get("api_key", "")

    try:
        edit_key = SiCapsuleLineEdit(card)
        edit_key.setTitle("")
        safe_set_style_data(edit_key, "title_background_color", tc("surface"))
        safe_set_style_data(edit_key, "text_background_color", tc("base"))
        safe_set_style_data(edit_key, "text_color", tc("text"))
        safe_set_style_data(edit_key, "title_color_idle", tc("muted"))
        safe_set_style_data(edit_key, "title_color_focused", tc("text"))
        safe_set_style_data(edit_key, "text_indicator_color_editing", tc("accent_blue"))
        try:
            edit_key._initStyleSheet()
        except Exception:
            pass
        edit_key.setPlaceholderText("sk-...")
        edit_key.setEchoMode(QLineEdit.EchoMode.Password)
        edit_key.setText(active_key)
        edit_key.setMinimumHeight(36)
        key_row.addWidget(edit_key, stretch=1)
    except Exception:
        _logger.warning("SiCapsuleLineEdit 创建失败，回退 QLineEdit", exc_info=True)
        edit_key = QLineEdit(card)
        edit_key.setPlaceholderText("sk-...")
        edit_key.setEchoMode(QLineEdit.EchoMode.Password)
        edit_key.setText(active_key)
        edit_key.setObjectName("settingsInput")
        key_row.addWidget(edit_key, stretch=1)

    try:
        btn_toggle_key = SiPushButtonRefactor.withText("显示", card)
        btn_toggle_key.setMinimumHeight(36)
        btn_toggle_key.setMinimumWidth(60)
        safe_set_style_data(btn_toggle_key, "button_color", tc("overlay"))
        safe_set_style_data(btn_toggle_key, "background_color", tc("border"))
        safe_set_style_data(btn_toggle_key, "text_color", tc("text"))

        key_visible = False
        def toggle_key():
            nonlocal key_visible
            key_visible = not key_visible
            le = edit_key
            cursor_pos = le.cursorPosition()
            current_text = le.text()
            le.setEchoMode(
                QLineEdit.EchoMode.Normal if key_visible
                else QLineEdit.EchoMode.Password
            )
            le.setText(current_text)
            le.setCursorPosition(cursor_pos)
            btn_toggle_key.setText("隐藏" if key_visible else "显示")

        btn_toggle_key.clicked.connect(toggle_key)
    except Exception:
        _logger.warning("SiPushButtonRefactor(切换) 创建失败", exc_info=True)
        btn_toggle_key = None

    if btn_toggle_key is not None:
        key_row.addWidget(btn_toggle_key)
    card.addWidget(key_row_widget)

    # ── 模型（下拉选择预设模型 + 自定义输入） ──
    try:
        row_model = make_transparent_row(card)
        row_model_layout = QHBoxLayout(row_model)
        row_model_layout.setContentsMargins(0, 0, 0, 0)
        add_silabel(row_model, "模型", SiColor.TEXT_B, min_height=18)

        active_id = _get_active_provider(page)
        active_bucket = page._providers_cfg.get(active_id) or {}

        # 自定义模型输入框（自定义服务商或选择"自定义…"时显示）
        edit_model = SiCapsuleLineEdit(card)
        edit_model.setTitle("")
        safe_set_style_data(edit_model, "title_background_color", tc("surface"))
        safe_set_style_data(edit_model, "text_background_color", tc("base"))
        safe_set_style_data(edit_model, "text_color", tc("text"))
        safe_set_style_data(edit_model, "title_color_idle", tc("muted"))
        safe_set_style_data(edit_model, "title_color_focused", tc("text"))
        try:
            edit_model._initStyleSheet()
        except Exception:
            pass
        edit_model.setPlaceholderText("输入模型名称，如 qwen-plus")
        edit_model.setMinimumHeight(36)
        page._model_edit = edit_model
        row_model_layout.addWidget(edit_model, stretch=1)

        # 预设模型下拉
        combo_model = SiComboBox(row_model)
        page._model_combo = combo_model
        combo_model.setFixedHeight(36)
        _style_combo(combo_model)
        combo_model.valueChanged.connect(
            lambda v: _on_model_combo_changed(page, v)
        )
        row_model_layout.addWidget(combo_model)
        row_model_layout.addStretch()
        _rebuild_model_combo(page, active_id, active_bucket.get("model", ""))
        card.addWidget(row_model)
    except Exception:
        _logger.warning("模型行创建失败", exc_info=True)
        page._model_combo = None
        page._model_edit = None

    # ── 测试连接 ──
    try:
        test_row_widget = make_transparent_row(card)
        test_row = QHBoxLayout(test_row_widget)
        test_row.setContentsMargins(0, 0, 0, 0)
        test_row.addStretch()

        btn_test = SiPushButtonRefactor.withText("测试连接", card)
        btn_test.setMinimumHeight(36)
        safe_set_style_data(btn_test, "button_color", tc("accent_blue"))
        safe_set_style_data(btn_test, "background_color", tc("accent_blue_deep"))
        safe_set_style_data(btn_test, "text_color", tc("white"))
        safe_set_style_data(btn_test, "hover_color", tc("accent_blue_hover"))
        safe_set_style_data(btn_test, "click_color", tc("accent_blue_pressed"))

        if hasattr(edit_key, "text"):
            def on_test():
                from components.popup_dialog import CustomDialog
                key = edit_key.text().strip()
                if not key:
                    CustomDialog.warning(parent, "提示", "请先填写 API Key")
                    return
                test_config = _build_test_config(page)
                if not test_config.get("api_url"):
                    CustomDialog.warning(parent, "提示", "自定义服务商需要先填写 API 端点")
                    return
                from workers.settings.api_test_worker import APITestWorker
                btn_test.setEnabled(False)
                btn_test.setText("测试中...")
                worker = APITestWorker(test_config)

                def on_result(success, msg):
                    btn_test.setEnabled(True)
                    btn_test.setText("测试连接")
                    if success:
                        CustomDialog.information(parent, "连接成功", msg)
                    else:
                        CustomDialog.warning(parent, "连接失败", msg)

                worker.test_finished.connect(on_result)
                worker.start()
                page._test_worker = worker

            btn_test.clicked.connect(on_test)
            test_row.addWidget(btn_test)
            card.addWidget(test_row_widget)
    except Exception:
        _logger.warning("测试按钮创建失败", exc_info=True)

    page._edit_key = edit_key
    return card


def _build_web_card(parent, page):
    """构建网页版设置卡片"""
    card = safe_create_card(parent)
    if card is None:
        card = QWidget(parent)
        card.setStyleSheet(
            f"background-color: {tc('surface')}; border: 1px solid {tc('border')}; "
            f"border-radius: 10px; padding: 16px;"
        )
        return card

    # ── 登录状态 ──
    page._web_status_label = SiLabel(card)
    page._web_status_label.setMinimumHeight(20)
    page._web_status_label.setWordWrap(True)
    page._web_status_label.setStyleSheet(f"color: {tc('muted')}; font-size: 12px;")
    card.addWidget(page._web_status_label)

    # ── 登录按钮 (SiToggleButtonRefactor) ──
    try:
        btn_login = SiToggleButtonRefactor(card)
        btn_login.setText("登录 DeepSeek 网页版")
        login_svg = load_common_svg_bytes("key.svg")
        if login_svg:
            btn_login.setSvgIcon(login_svg)
        btn_login.setMinimumHeight(36)
        safe_set_style_data(btn_login, "button_color", tc("accent_blue"))
        safe_set_style_data(btn_login, "text_color", tc("white"))
        safe_set_style_data(btn_login, "toggled_button_color", tc("accent_green"))
        safe_set_style_data(btn_login, "toggled_text_color", tc("white"))
        # 直接覆盖内部变量（动画属性），跳过动画延迟，确保初始渲染正确
        btn_login._button_rect_color = QColor(tc("accent_blue"))
        btn_login._text_color = QColor(tc("white"))
        # 同步动画目标值
        btn_login.reloadStyleData()
        btn_login.adjustSize()
        page._btn_web_login = btn_login
        card.addWidget(btn_login)
    except Exception:
        _logger.warning("SiToggleButtonRefactor(登录) 创建失败", exc_info=True)
        page._btn_web_login = None

    # ── 清除登录状态 ──
    try:
        btn_logout = SiPushButtonRefactor.withText("清除登录状态", card)
        trash_svg = load_common_svg_bytes("trash.svg")
        if trash_svg:
            btn_logout.setSvgIcon(trash_svg)
        btn_logout.setMinimumHeight(36)
        safe_set_style_data(btn_logout, "button_color", tc("overlay"))
        safe_set_style_data(btn_logout, "background_color", tc("border"))
        safe_set_style_data(btn_logout, "text_color", tc("text"))
        page._btn_web_logout = btn_logout
        card.addWidget(btn_logout)
    except Exception:
        _logger.warning("SiPushButtonRefactor(清除登录) 创建失败", exc_info=True)
        page._btn_web_logout = None

    return card


def _build_chromium_card(parent, page):
    """构建 Chromium 引擎状态卡片"""
    card = safe_create_card(parent)
    if card is None:
        card = QWidget(parent)
        card.setStyleSheet(
            f"background-color: {tc('surface')}; border: 1px solid {tc('border')}; "
            f"border-radius: 10px; padding: 16px;"
        )
        return card

    # ── Chromium 状态标签 ──
    page._chromium_status_label = SiLabel(card)
    page._chromium_status_label.setMinimumHeight(20)
    page._chromium_status_label.setWordWrap(True)
    page._chromium_status_label.setStyleSheet(f"color: {tc('muted')}; font-size: 12px;")
    card.addWidget(page._chromium_status_label)

    # ── 安装按钮 (SiProgressPushButton) ──
    try:
        btn_install = SiProgressPushButton(card)
        btn_install.setText("安装 Chromium")
        dl_svg = load_common_svg_bytes("download.svg")
        if dl_svg:
            btn_install.setSvgIcon(dl_svg)
        btn_install.setMinimumHeight(36)
        safe_set_style_data(btn_install, "button_color", tc("accent_blue"))
        safe_set_style_data(btn_install, "text_color", tc("white"))
        safe_set_style_data(btn_install, "progress_color", tc("accent_green"))
        safe_set_style_data(btn_install, "complete_color", tc("accent_green"))
        btn_install._progress_rect_color = QColor(tc("accent_green"))
        btn_install.reloadStyleData()
        btn_install.adjustSize()
        page._btn_chromium_install = btn_install
        card.addWidget(btn_install)
    except Exception:
        _logger.warning("SiProgressPushButton(安装Chromium) 创建失败", exc_info=True)
        page._btn_chromium_install = None

    return card


def _build_timeout_card(parent, page, current_config):
    """构建超时与重试设置卡片"""
    card = safe_create_card(parent)
    if card is None:
        card = QWidget(parent)
        card.setStyleSheet(
            f"background-color: {tc('surface')}; border: 1px solid {tc('border')}; "
            f"border-radius: 10px; padding: 16px;"
        )
        return card

    # 单次超时
    try:
        row_t = make_transparent_row(card)
        row_tl = QHBoxLayout(row_t)
        row_tl.setContentsMargins(0, 0, 0, 0)
        add_silabel(row_t, "单次超时", SiColor.TEXT_B, min_height=18)

        edit_timeout = SiIntSpinBox(card)
        edit_timeout.setMinimum(10)
        edit_timeout.setMaximum(300)
        edit_timeout.setSingleStep(5)
        edit_timeout.setValue(int(current_config.get("webai_timeout", 60)))
        edit_timeout.setMinimumWidth(200)
        edit_timeout.setMaximumWidth(300)
        edit_timeout.setFixedHeight(40)
        # 设置内层输入框颜色以跟随主题
        edit_timeout.lineEdit().setStyleSheet(
            f"color: {tc('text')}; background: transparent; border: none;"
        )
        row_tl.addWidget(edit_timeout)
        add_silabel(row_t, "秒", SiColor.TEXT_D, min_height=18)
        row_tl.addStretch()
        page._edit_timeout = edit_timeout
        card.addWidget(row_t)
    except Exception:
        _logger.warning("超时设置行创建失败", exc_info=True)

    # 最大重试
    try:
        row_r = make_transparent_row(card)
        row_rl = QHBoxLayout(row_r)
        row_rl.setContentsMargins(0, 0, 0, 0)
        add_silabel(row_r, "最大重试", SiColor.TEXT_B, min_height=18)

        edit_retry = SiIntSpinBox(card)
        edit_retry.setMinimum(0)
        edit_retry.setMaximum(10)
        edit_retry.setSingleStep(1)
        edit_retry.setValue(int(current_config.get("webai_max_retries", 2)))
        edit_retry.setMinimumWidth(200)
        edit_retry.setMaximumWidth(300)
        edit_retry.setFixedHeight(40)
        # 设置内层输入框颜色以跟随主题
        edit_retry.lineEdit().setStyleSheet(
            f"color: {tc('text')}; background: transparent; border: none;"
        )
        row_rl.addWidget(edit_retry)
        add_silabel(row_r, "次", SiColor.TEXT_D, min_height=18)
        row_rl.addStretch()
        page._edit_retry = edit_retry
        card.addWidget(row_r)
    except Exception:
        _logger.warning("重试设置行创建失败", exc_info=True)

    return card


# ── 刷新状态辅助 ──

def _format_logged_in_text(state_path: str) -> str:
    """格式化已登录状态文本（含 session 有效期）"""
    import os, time as _time
    if os.path.exists(state_path):
        mtime = os.path.getmtime(state_path)
        age_days = (_time.time() - mtime) / 86400
        remain_days = max(0, 30 - age_days)
        return f"已登录  |  Session 剩余约 {remain_days:.0f} 天"
    return "已登录"


def _lazy_refresh_status_once(page):
    """轻量刷新状态（页面切入时调用，不启动 Chrome / 子进程）"""
    # 登录状态（文件 mtime 检测，不启动 Chrome）
    from workers.web_ai.web_ai_manager import get_web_ai_manager
    wm = get_web_ai_manager()
    is_auth = wm.is_authenticated("deepseek")
    status_label = getattr(page, "_web_status_label", None)
    btn_login = getattr(page, "_btn_web_login", None)
    if status_label:
        if is_auth:
            state_path = wm.get_state_path("deepseek")
            status_label.setText(_format_logged_in_text(state_path))
            status_label.setStyleSheet(f"color: {tc('accent_green')}; font-size: 12px;")
            if btn_login:
                btn_login.setChecked(True)
                safe_set_style_data(btn_login, "toggled_button_color", tc("accent_green"))
                safe_set_style_data(btn_login, "toggled_text_color", tc("white"))
                btn_login._button_rect_color = QColor(tc("accent_green"))
                btn_login._text_color = QColor(tc("white"))
                btn_login.reloadStyleData()
        else:
            status_label.setText("未登录  |  请先登录 DeepSeek 网页版")
            status_label.setStyleSheet(f"color: {tc('warning')}; font-size: 12px;")
            if btn_login:
                btn_login.setChecked(False)
                safe_set_style_data(btn_login, "button_color", tc("accent_blue"))
                safe_set_style_data(btn_login, "text_color", tc("white"))
                btn_login._button_rect_color = QColor(tc("accent_blue"))
                btn_login._text_color = QColor(tc("white"))
                btn_login.reloadStyleData()

    # Chromium 状态（文件系统扫描，不调用子进程）
    from workers.web_ai.chromium_checker import get_chromium_checker
    checker = get_chromium_checker()
    installed = checker.is_chromium_installed_fast()
    status_label = getattr(page, "_chromium_status_label", None)
    btn_install = getattr(page, "_btn_chromium_install", None)
    if status_label:
        if installed:
            status_label.setText("Chromium 已安装")
            status_label.setStyleSheet(f"color: {tc('accent_green')}; font-size: 12px;")
            if btn_install:
                btn_install.setEnabled(False)
                btn_install.setProgress(1.0)
                btn_install.setText("Chromium 已安装")
        else:
            status_label.setText("Chromium 未安装  |  需下载 ~130MB（仅网页版需要）")
            status_label.setStyleSheet(f"color: {tc('warning')}; font-size: 12px;")
            if btn_install:
                btn_install.setEnabled(True)
                btn_install.setProgress(0.0)
                btn_install.setText("安装 Chromium")


def _refresh_web_status(page):
    """刷新网页版登录状态"""
    from workers.web_ai.web_ai_manager import get_web_ai_manager

    status_label = getattr(page, "_web_status_label", None)
    btn_login = getattr(page, "_btn_web_login", None)

    if not status_label:
        return

    try:
        wm = get_web_ai_manager()
        state_path = wm.get_state_path("deepseek")
        is_auth = wm.is_authenticated("deepseek")

        if is_auth:
            check_icon = load_common_icon("check.svg")
            status_label.setText(_format_logged_in_text(state_path))
            status_label.setStyleSheet(f"color: {tc('accent_green')}; font-size: 12px;")

            if btn_login:
                btn_login.setChecked(True)
                # 选中态应修改 toggled_* 属性（_onButtonToggled(True) 读取这些值）
                safe_set_style_data(btn_login, "toggled_button_color", tc("accent_green"))
                safe_set_style_data(btn_login, "toggled_text_color", tc("white"))
                btn_login._button_rect_color = QColor(tc("accent_green"))
                btn_login._text_color = QColor(tc("white"))
                btn_login.reloadStyleData()
        else:
            warn_icon = load_common_icon("warning.svg")
            status_label.setText("未登录  |  请先登录 DeepSeek 网页版")
            status_label.setStyleSheet(f"color: {tc('warning')}; font-size: 12px;")

            if btn_login:
                btn_login.setChecked(False)
                safe_set_style_data(btn_login, "button_color", tc("accent_blue"))
                safe_set_style_data(btn_login, "text_color", tc("white"))
                btn_login._button_rect_color = QColor(tc("accent_blue"))
                btn_login._text_color = QColor(tc("white"))
                btn_login.reloadStyleData()
    except Exception:
        status_label.setText("检测中...")
        status_label.setStyleSheet(f"color: {tc('muted')}; font-size: 12px;")


def _refresh_chromium_status(page):
    """刷新 Chromium 安装状态"""
    from workers.web_ai.chromium_checker import get_chromium_checker

    status_label = getattr(page, "_chromium_status_label", None)
    btn_install = getattr(page, "_btn_chromium_install", None)

    if not status_label:
        return

    try:
        checker = get_chromium_checker()
        installed = checker.is_chromium_installed()
        version = checker.get_chromium_version() if installed else ""

        if installed:
            check_icon = load_common_icon("check.svg")
            status_label.setText(f"Chromium 已安装  {version}")
            status_label.setStyleSheet(f"color: {tc('accent_green')}; font-size: 12px;")
            if btn_install:
                btn_install.setEnabled(False)
                btn_install.setProgress(1.0)
                btn_install.setText("Chromium 已安装")
        else:
            warn_icon = load_common_icon("warning.svg")
            status_label.setText("Chromium 未安装  |  需下载 ~130MB（仅网页版需要）")
            status_label.setStyleSheet(f"color: {tc('warning')}; font-size: 12px;")
            if btn_install:
                btn_install.setEnabled(True)
                btn_install.setProgress(0.0)
                btn_install.setText("安装 Chromium")
    except Exception:
        status_label.setText("检测中...")
        status_label.setStyleSheet(f"color: {tc('muted')}; font-size: 12px;")


def _on_login_clicked(page):
    """登录按钮点击：自动登录（临时线程，不阻塞 UI）"""
    from components.popup_dialog import CustomDialog
    from workers.web_ai.web_ai_manager import get_web_ai_manager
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
            from components.popup_dialog import CustomDialog
            CustomDialog.warning(page, "登录失败", error)
    except Exception as e:
        _logger.error("登录完成回调异常: %s", e, exc_info=True)


def _on_logout_clicked(page):
    """清除登录状态按钮"""
    from components.popup_dialog import CustomDialog
    result = CustomDialog.question(
        page, "确认清除", "确定要清除 DeepSeek 登录状态吗？\n下次使用将需要重新登录。"
    )
    if not result:
        return

    from workers.web_ai.web_ai_manager import get_web_ai_manager
    wm = get_web_ai_manager()
    wm.logout("deepseek")
    _refresh_web_status(page)
    _refresh_title_bar_login_btn()


def _on_install_chromium(page):
    """安装 Chromium 按钮"""
    btn = getattr(page, "_btn_chromium_install", None)
    if btn is None:
        return

    from workers.web_ai.chromium_checker import get_chromium_checker
    checker = get_chromium_checker()

    if checker.is_playwright_installed() and checker.is_chromium_installed():
        return  # 已安装

    btn.setEnabled(False)
    btn.setProgress(0.0)

    def on_progress(pct: float, text: str):
        try:
            btn.setProgress(pct)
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
        btn.setEnabled(True)
        if success:
            btn.setProgress(1.0)
            btn.setText("Chromium 已安装")
        else:
            btn.setProgress(0.0)
            btn.setText("安装失败，点击重试")
        _refresh_chromium_status(page)

    thread.finished.connect(on_done)
    thread.start()
    page._install_thread = thread


# ═══════════════════════════════════════
#  主构建函数
# ═══════════════════════════════════════

def build_page(parent_dialog, current_config: dict) -> QWidget:
    # 缓存主窗口引用（供 _refresh_title_bar_login_btn 使用）
    _get_main_window()

    # ── v3.1: 迁移旧扁平结构为分桶结构（幂等） ──
    current_config = migrate_config(current_config)
    if not current_config.get("provider_type"):
        current_config["provider_type"] = "api"

    page = QWidget()

    # ── 初始化服务商状态（必须在卡片构建之前） ──
    _active = current_config.get("active_provider", DEFAULT_ACTIVE_PROVIDER)
    if _active not in API_PROVIDERS:
        _active = DEFAULT_ACTIVE_PROVIDER
    page._active_provider = _active
    page._providers_cfg = {
        pid: dict(bucket or {})
        for pid, bucket in (current_config.get("providers") or {}).items()
    }
    for pid, empty in default_providers_section().items():
        page._providers_cfg.setdefault(pid, dict(empty))

    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)

    add_silabel(page, "API 配置", SiColor.TEXT_A)
    add_silabel(page, "配置 AI 连接方式，支持 API 与网页版", SiColor.TEXT_C, word_wrap=True)

    # ── 1. AI 来源 ──
    provider_row = _build_provider_radios(page, page, current_config)
    layout.addWidget(provider_row)

    # ── 2. API 设置 ──
    page._api_card_container = _build_api_card(page, page, current_config)
    layout.addWidget(page._api_card_container)

    # ── 3. 网页版设置 ──
    page._web_card_container = _build_web_card(page, page)
    layout.addWidget(page._web_card_container)

    # ── 4. Chromium 引擎 ──
    page._chromium_card_container = _build_chromium_card(page, page)
    layout.addWidget(page._chromium_card_container)

    # ── 5. 超时与重试 ──
    page._timeout_card_container = _build_timeout_card(page, page, current_config)
    layout.addWidget(page._timeout_card_container)

    layout.addStretch()

    # ── 绑定按钮事件 ──
    if getattr(page, "_btn_web_login", None):
        page._btn_web_login.clicked.connect(lambda: _on_login_clicked(page))

    if getattr(page, "_btn_web_logout", None):
        page._btn_web_logout.clicked.connect(lambda: _on_logout_clicked(page))

    if getattr(page, "_btn_chromium_install", None):
        page._btn_chromium_install.clicked.connect(lambda: _on_install_chromium(page))

    # ── 初始可见性（含网页版可用性锁） ──
    _apply_web_availability(page)

    # ── 页面激活回调（由 settings_dialog 在页面切换时调用） ──
    def _on_page_activated():
        """轻量刷新状态（不启动 Chrome / 子进程）"""
        _lazy_refresh_status_once(page)

    page.on_page_activated = _on_page_activated

    # ── 保存引用 / 配置（公共参数；分桶在 collect_config 时收集） ──
    page._saved_config = {
        "max_tokens": current_config.get("max_tokens", 4096),
        "temperature": current_config.get("temperature", 0.7),
    }

    # ── 安全刷新 SiUI 样式 ──
    try:
        if SiGlobal.siui is not None and hasattr(SiGlobal.siui, "reloadStyleSheetRecursively"):
            SiGlobal.siui.reloadStyleSheetRecursively(page)
    except Exception:
        _logger.warning("SiUI 样式刷新失败（非致命）", exc_info=True)

    return page


def collect_config(page_widget: QWidget) -> dict:
    """收集页面所有配置（v3.1 分桶结构）"""
    # 先把当前 UI 状态写回活动服务商的桶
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

    return cfg
