"""存储 — 存储占用概览与缓存清理（Fluent）。

页面分三段：顶部环形图展示 6 类占用占比，中部可展开的分类明细，
底部建议 / 谨慎两档清理项。扫描与清理都在线程池里执行，UI 只负责展示。
"""

from __future__ import annotations

import logging
import time
import traceback

from PyQt5.QtCore import Qt, QThreadPool, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    FluentIcon,
    IndeterminateProgressBar,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    TransparentToolButton,
)

from components.dialogs.popup_dialog import CustomDialog
from components.theme.theme_colors import tc
from workers.shell.settings.fluent import SettingsPageBase, hint_label, page_icon
from workers.shell.settings.fluent.storage_ring import StorageRing
from workers.platform.storage import (
    CAUTIOUS_KEYS,
    SAFE_KEYS,
    StorageCleanWorker,
    StorageScanWorker,
    save_config,
)
from workers.platform.storage import paths as storage_paths
from workers.platform.storage.storage_scanner import TIER_CAUTIOUS, TIER_SAFE

_logger = logging.getLogger("StarDebate.settings.storage_page")

PAGE_INFO = {
    "id": "storage_page",
    "name": "存储",
    "icon": "storage.svg",
    "order": 65,
    "author": "StarDebate",
    "version": "1.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "config/storage_settings.json",
    "auto_save": False,
}

# 分类展示元信息：key → (图标 svg, 颜色 token)
_CATEGORY_META = {
    "debate": ("debate.svg", "accent_blue"),
    "app": ("folder.svg", "accent_green"),
    "cache": ("trash.svg", "accent_yellow"),
    "config": ("form.svg", "accent_purple"),
    "plugin": ("extension.svg", "accent_pink"),
    "chromium": ("browser.svg", "accent_teal"),
}

_SCAN_CACHE_SECONDS = 60


# ══════════════════════════════════════════════════════════════
#  页面契约
# ══════════════════════════════════════════════════════════════

def get_default_config() -> dict:
    from workers.platform.app_config.config_paths import get_page_defaults
    data = get_page_defaults("storage")
    if data:
        out = dict(data)
        out["checked_items"] = list(out.get("checked_items", list(SAFE_KEYS)))
        out["last_scan_ts"] = float(out.get("last_scan_ts", 0.0))
        return out
    return {
        "version": "1.0.0",
        "checked_items": list(SAFE_KEYS),
        "last_scan_ts": 0.0,
    }


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return _build_page_impl(parent_dialog, current_config)
    except BaseException:
        traceback.print_exc()
        _logger.exception("存储页构建失败")
        return SettingsPageBase(parent_dialog, "存储", "页面加载失败，请查看日志后重试。")


def collect_config(page_widget: QWidget) -> dict:
    checked = getattr(page_widget, "_checked_keys", None)
    if checked is None:
        return get_default_config()
    defaults = get_default_config()
    return {
        "version": defaults.get("version", "1.0.0"),
        "checked_items": sorted(checked),
        "last_scan_ts": float(getattr(page_widget, "_last_scan_at", 0.0)),
    }


# ══════════════════════════════════════════════════════════════
#  工具
# ══════════════════════════════════════════════════════════════

def _label(text: str, size: int, color: str, bold: bool = False) -> BodyLabel:
    label = BodyLabel(text)
    weight = "600" if bold else "400"
    label.setStyleSheet(
        f"font-size: {size}px; font-weight: {weight}; color: {color};"
        " background: transparent;"
    )
    return label


def _caption(text: str, color: str | None = None, elide: bool = False) -> CaptionLabel:
    """次要文字。

    ``elide=True`` 时忽略 sizeHint（用于被 _elide() 截断过的长文本，
    避免长路径把所在行撑宽）；其它场景保持正常策略，否则文字会被
    挤压到 0 宽而与相邻控件重叠。
    """
    label = CaptionLabel(text)
    label.setStyleSheet(
        f"font-size: 12px; color: {color or tc('muted')}; background: transparent;"
    )
    label.setWordWrap(False)
    if elide:
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def _separator(parent=None) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("storageSeparator")
    line.setFixedHeight(1)
    line.setStyleSheet(
        f"#storageSeparator {{ background-color: {tc('border_dim')}; border: none; }}"
    )
    return line


def _elide(text: str, limit: int = 68) -> str:
    """保留尾部（路径的最后几级更有信息量）。"""
    if len(text) <= limit:
        return text
    return "…" + text[-(limit - 1):]


def _percent(value: int, total: int) -> str:
    if total <= 0:
        return "0%"
    return f"{value / total * 100:.1f}%"


# ══════════════════════════════════════════════════════════════
#  小控件
# ══════════════════════════════════════════════════════════════

class _ClickableHeader(QWidget):
    clicked = pyqtSignal()

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt 接口
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _LegendRow(QWidget):
    """环形图右侧的图例行。"""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self._dot = QFrame(self)
        self._dot.setObjectName("storageLegendDot")
        self._dot.setFixedSize(12, 12)
        layout.addWidget(self._dot, 0, Qt.AlignVCenter)

        self._name = _label(name, 15, tc("text"))
        self._name.setMinimumWidth(120)
        layout.addWidget(self._name, 0, Qt.AlignVCenter)

        layout.addStretch(1)

        self._percent = _label("0%", 12, tc("muted"))
        self._percent.setFixedWidth(56)
        self._percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self._percent, 0, Qt.AlignVCenter)

        self._size = _label("—", 14, tc("subtext"))
        self._size.setFixedWidth(96)
        self._size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self._size, 0, Qt.AlignVCenter)

    def update_value(self, size: int, percent: str, color: str) -> None:
        self._size.setText(storage_paths.human_size(size))
        self._percent.setText(percent)
        self._dot.setStyleSheet(
            f"#storageLegendDot {{ background-color: {color}; border-radius: 6px; }}"
        )


class _CategoryRow(QWidget):
    """可展开的分类明细行。"""

    def __init__(self, key: str, title: str, icon_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName("storageCategoryRow")
        self._key = key
        self._expanded = False
        self._on_toggle = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = _ClickableHeader(self)
        row = QHBoxLayout(header)
        row.setContentsMargins(6, 12, 6, 12)
        row.setSpacing(12)

        icon_label = QLabel(header)
        icon_label.setFixedSize(24, 24)
        icon_label.setStyleSheet("background: transparent;")
        icon_label.setPixmap(page_icon(icon_name).pixmap(24, 24))
        row.addWidget(icon_label, 0, Qt.AlignVCenter)

        self._title = _label(title, 17, tc("text"), bold=True)
        self._title.setMinimumWidth(110)
        row.addWidget(self._title, 0, Qt.AlignVCenter)

        self._desc = _caption("—", elide=True)
        row.addWidget(self._desc, 1, Qt.AlignVCenter)

        self._size = _label("—", 16, tc("text"), bold=True)
        self._size.setMinimumWidth(96)
        self._size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self._size, 0, Qt.AlignVCenter)

        self._toggle = TransparentToolButton(FluentIcon.CHEVRON_RIGHT, header)
        self._toggle.setFixedSize(28, 28)
        self._toggle.clicked.connect(self.toggle)
        row.addWidget(self._toggle, 0, Qt.AlignVCenter)

        header.clicked.connect(self.toggle)
        self._header = header
        outer.addWidget(header)

        self._content = QWidget(self)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(42, 0, 8, 10)
        self._content_layout.setSpacing(4)
        self._content.setVisible(False)
        outer.addWidget(self._content)

    # ── 展开 / 收起 ────────────────────────────────────────
    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self._content.setVisible(expanded)
        self._toggle.setIcon(
            FluentIcon.CHEVRON_DOWN_MED if expanded else FluentIcon.CHEVRON_RIGHT
        )
        if self._on_toggle is not None:
            self._on_toggle()

    def bind_height_refresh(self, callback) -> None:
        self._on_toggle = callback

    # ── 数据 ────────────────────────────────────────────────
    def update_report(self, category) -> None:
        self._desc.setText(_elide(category.description, 60))
        self._size.setText(storage_paths.human_size(category.size))
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        entries = category.entries or []
        if not entries:
            self._content_layout.addWidget(_caption("该分类下暂无可展示的位置"))
            return
        for entry in entries:
            self._content_layout.addWidget(self._build_entry_row(entry))

    def _build_entry_row(self, entry) -> QWidget:
        holder = QWidget(self._content)
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(10)

        name = _label(_elide(entry.name, 40), 14, tc("text"))
        name.setMinimumWidth(140)
        row.addWidget(name, 0, Qt.AlignVCenter)

        note = _caption(_elide(entry.note or entry.path, 64), elide=True)
        row.addWidget(note, 1, Qt.AlignVCenter)

        size = _label(storage_paths.human_size(entry.size), 14, tc("subtext"))
        size.setFixedWidth(88)
        size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(size, 0, Qt.AlignVCenter)

        open_button = PushButton("打开", holder)
        open_button.setFixedSize(80, 34)
        open_button.setStyleSheet("font-size: 13px;")
        open_button.clicked.connect(
            lambda _checked=False, path=entry.path: storage_paths.open_in_explorer(path)
        )
        row.addWidget(open_button, 0, Qt.AlignVCenter)
        return holder


class _CleanRow(QWidget):
    """清理项勾选行。"""

    toggled = pyqtSignal(str, bool)

    def __init__(self, item, checked: bool, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)

        self.checkbox = CheckBox(item.title, self)
        self.checkbox.setChecked(bool(checked) and bool(item.enabled))
        self.checkbox.setEnabled(bool(item.enabled))
        self.checkbox.setStyleSheet(f"font-size: 15px; color: {tc('text')};")
        text_column.addWidget(self.checkbox)

        self._detail = _caption(
            item.detail, tc("muted") if item.enabled else tc("warning"), elide=True
        )
        text_column.addWidget(self._detail)
        layout.addLayout(text_column, 1)

        self._size = _label(storage_paths.human_size(item.size), 14, tc("subtext"))
        self._size.setMinimumWidth(90)
        self._size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self._size, 0, Qt.AlignVCenter)

        self.checkbox.toggled.connect(
            lambda state, key=item.key: self.toggled.emit(key, bool(state))
        )

    def update_item(self, item, checked: bool) -> None:
        self.checkbox.blockSignals(True)
        self.checkbox.setChecked(bool(checked) and bool(item.enabled))
        self.checkbox.setEnabled(bool(item.enabled))
        self.checkbox.blockSignals(False)
        self._size.setText(storage_paths.human_size(item.size))
        self._detail.setText(item.detail)
        color = tc("muted") if item.enabled else tc("warning")
        self._detail.setStyleSheet(
            f"font-size: 12px; color: {color}; background: transparent;"
        )


class _SectionHeader(QWidget):
    """清理区的小标题行（建议清理 / 谨慎清理）。"""

    def __init__(self, title: str, caption: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 8, 6, 4)
        layout.setSpacing(10)
        layout.addWidget(_label(title, 15, tc("text"), bold=True), 0, Qt.AlignVCenter)
        layout.addWidget(_caption(caption, elide=True), 1, Qt.AlignVCenter)
        self._total = _label("—", 14, tc("subtext"))
        self._total.setMinimumWidth(90)
        self._total.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self._total, 0, Qt.AlignVCenter)

    def set_total(self, size: int) -> None:
        self._total.setText(storage_paths.human_size(size))


# ══════════════════════════════════════════════════════════════
#  页面构建
# ══════════════════════════════════════════════════════════════

_CATEGORY_NAME = {
    "debate": "辩论文件",
    "app": "应用本体",
    "cache": "缓存与临时",
    "config": "配置与数据",
    "plugin": "插件",
    "chromium": "网页 AI 浏览器",
}


def _build_page_impl(parent_dialog, current_config: dict) -> QWidget:
    page = SettingsPageBase(
        parent_dialog, "存储",
        "查看辩论作品、应用本体与缓存占用，清理可再生的缓存与临时文件",
    )
    page._parent_dialog = parent_dialog
    page._snapshot = None
    page._last_scan_at = 0.0
    page._scan_worker = None
    page._clean_worker = None
    page._pool = QThreadPool.globalInstance()

    saved = current_config if isinstance(current_config, dict) else {}
    checked = saved.get("checked_items")
    if not isinstance(checked, list):
        checked = list(SAFE_KEYS)
    page._checked_keys = {str(key) for key in checked}
    page._last_scan_at = 0.0

    _build_overview(page)
    _build_categories(page)
    _build_cleanup(page)

    page.add_widget(hint_label(
        "辩论作品、配置文件、训练 / 练习记录、插件与网页 AI 登录态不会出现在清理列表。"
    ))
    page.on_page_activated = lambda: _ensure_scan(page)
    return page


def _build_overview(page: SettingsPageBase) -> None:
    card = CardWidget(page)
    card.setObjectName("storageOverviewCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 18)
    layout.setSpacing(8)

    header = QHBoxLayout()
    header.setSpacing(12)
    header.addWidget(_label("存储概览", 18, tc("text"), bold=True), 0, Qt.AlignVCenter)
    header.addStretch(1)
    page._rescan_btn = PushButton(FluentIcon.SYNC, "重新扫描", card)
    page._rescan_btn.setFixedHeight(36)
    page._rescan_btn.clicked.connect(lambda: _start_scan(page, force=True))
    header.addWidget(page._rescan_btn, 0, Qt.AlignVCenter)
    layout.addLayout(header)

    page._scan_progress = IndeterminateProgressBar(card)
    page._scan_progress.setVisible(False)
    layout.addWidget(page._scan_progress)

    page._status_label = _caption("尚未扫描")
    layout.addWidget(page._status_label)

    body = QHBoxLayout()
    body.setSpacing(28)
    page._ring = StorageRing(card)
    body.addWidget(page._ring, 0, Qt.AlignVCenter)

    legend_host = QWidget(card)
    legend = QVBoxLayout(legend_host)
    legend.setContentsMargins(0, 6, 0, 0)
    legend.setSpacing(6)
    page._legend_rows = {}
    for key in _CATEGORY_META:
        row = _LegendRow(_CATEGORY_NAME[key], legend_host)
        page._legend_rows[key] = row
        legend.addWidget(row)
    legend.addStretch(1)
    page._scan_time_label = _caption("上次扫描：—")
    legend.addWidget(page._scan_time_label)
    body.addWidget(legend_host, 1)
    layout.addLayout(body)

    page.add_widget(card)


def _build_categories(page: SettingsPageBase) -> None:
    card = CardWidget(page)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 18)
    layout.setSpacing(0)
    layout.addWidget(_label("分类明细", 18, tc("text"), bold=True))
    layout.addSpacing(4)

    page._category_rows = {}
    first = True
    for key, (icon_name, _color_token) in _CATEGORY_META.items():
        if not first:
            layout.addWidget(_separator(card))
        first = False
        row = _CategoryRow(key, _CATEGORY_NAME[key], icon_name, card)
        row.bind_height_refresh(lambda: _after_layout_change(page))
        page._category_rows[key] = row
        layout.addWidget(row)
    page.add_widget(card)


def _build_cleanup(page: SettingsPageBase) -> None:
    card = CardWidget(page)
    page._cleanup_card = card
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 16, 20, 18)
    layout.setSpacing(2)
    layout.addWidget(_label("清理缓存", 18, tc("text"), bold=True))
    layout.addSpacing(4)

    page._safe_header = _SectionHeader("建议清理", "可安全重建，默认全选", card)
    layout.addWidget(page._safe_header)
    page._safe_rows_host = QWidget(card)
    page._safe_rows_layout = QVBoxLayout(page._safe_rows_host)
    page._safe_rows_layout.setContentsMargins(0, 0, 0, 0)
    page._safe_rows_layout.setSpacing(0)
    layout.addWidget(page._safe_rows_host)

    layout.addWidget(_separator(card))

    page._cautious_header = _SectionHeader(
        "谨慎清理", "删除后需重新下载或影响功能，默认不选", card
    )
    layout.addWidget(page._cautious_header)
    page._cautious_rows_host = QWidget(card)
    page._cautious_rows_layout = QVBoxLayout(page._cautious_rows_host)
    page._cautious_rows_layout.setContentsMargins(0, 0, 0, 0)
    page._cautious_rows_layout.setSpacing(0)
    layout.addWidget(page._cautious_rows_host)

    layout.addWidget(_separator(card))
    page._clean_hint = _caption("正在使用的日志文件会被自动跳过，可重启应用后再清理。")
    layout.addWidget(page._clean_hint)

    footer = QHBoxLayout()
    footer.setContentsMargins(0, 6, 0, 0)
    footer.setSpacing(12)
    page._clean_summary = _caption("尚未扫描")
    footer.addWidget(page._clean_summary, 1, Qt.AlignVCenter)
    page._clean_btn = PrimaryPushButton("立即清理", card)
    page._clean_btn.setFixedHeight(40)
    page._clean_btn.setMinimumWidth(170)
    page._clean_btn.setEnabled(False)
    page._clean_btn.clicked.connect(lambda: _on_clean_clicked(page))
    footer.addWidget(page._clean_btn, 0, Qt.AlignVCenter)
    layout.addLayout(footer)

    page.add_widget(card)


# ══════════════════════════════════════════════════════════════
#  扫描
# ══════════════════════════════════════════════════════════════

def _after_layout_change(page: SettingsPageBase) -> None:
    """分类展开 / 内容变化后重算设置页内容区高度。

    新增子控件在第一次 activate 时 sizeHint 往往还是旧的（控件尚未 polish），
    因此除了立即重算，还要在事件循环空转后再算一次；否则内容区仍钳在旧高度，
    QVBoxLayout 会把底部「清理缓存」卡片压扁，各行文字互相重叠。
    """
    def _refresh() -> None:
        parent = getattr(page, "_parent_dialog", None)
        if parent is not None and hasattr(parent, "refresh_content_height"):
            try:
                parent.refresh_content_height()
            except Exception:
                _logger.debug("重算内容区高度失败", exc_info=True)
        page.updateGeometry()

    _refresh()
    QTimer.singleShot(0, _refresh)


def _ensure_scan(page: SettingsPageBase) -> None:
    if page._scan_worker is not None:
        return
    if page._snapshot is not None and time.time() - page._last_scan_at < _SCAN_CACHE_SECONDS:
        return
    _start_scan(page)


def _start_scan(page: SettingsPageBase, force: bool = False) -> None:
    if page._scan_worker is not None or page._clean_worker is not None:
        return
    if (not force and page._snapshot is not None
            and time.time() - page._last_scan_at < _SCAN_CACHE_SECONDS):
        return

    page._status_label.setText("正在扫描…")
    page._scan_progress.setVisible(True)
    page._rescan_btn.setEnabled(False)

    worker = StorageScanWorker()
    worker.signals.progress.connect(page._status_label.setText)
    # lambda 不是 QObject 方法，必须显式 Queued 才能回到 GUI 线程执行
    worker.signals.finished.connect(
        lambda snapshot: _on_scan_finished(page, snapshot), type=Qt.QueuedConnection
    )
    worker.signals.failed.connect(
        lambda error: _on_scan_failed(page, error), type=Qt.QueuedConnection
    )
    page._scan_worker = worker
    page._pool.start(worker)


def _on_scan_finished(page: SettingsPageBase, snapshot) -> None:
    page._scan_worker = None
    page._snapshot = snapshot
    page._last_scan_at = time.time()
    page._scan_progress.setVisible(False)
    page._rescan_btn.setEnabled(True)
    page._status_label.setText(
        f"扫描完成 · {storage_paths.human_size(snapshot.total_size)}"
    )

    for item in snapshot.clean_items:
        if not item.enabled:
            page._checked_keys.discard(item.key)

    _apply_snapshot(page)
    save_config(page._checked_keys, page._last_scan_at)
    _after_layout_change(page)


def _on_scan_failed(page: SettingsPageBase, error: str) -> None:
    page._scan_worker = None
    page._scan_progress.setVisible(False)
    page._rescan_btn.setEnabled(True)
    page._status_label.setText("扫描失败")
    _logger.warning("存储扫描失败: %s", error)
    _show_info(page, "error", "扫描失败", f"无法统计存储占用：{error}")


def _apply_snapshot(page: SettingsPageBase) -> None:
    snapshot = page._snapshot
    if snapshot is None:
        return
    total = snapshot.total_size

    segments = []
    for key, (_icon, color_token) in _CATEGORY_META.items():
        category = snapshot.category(key)
        if category is None:
            continue
        color = tc(color_token)
        segments.append((color, category.size))
        legend = page._legend_rows.get(key)
        if legend is not None:
            legend.update_value(
                category.size, _percent(category.size, total), color
            )
        row = page._category_rows.get(key)
        if row is not None:
            row.update_report(category)

    page._ring.set_segments(segments)
    page._ring.set_text(storage_paths.human_size(total), "StarDebate 已用")
    page._scan_time_label.setText(
        "上次扫描：" + time.strftime("%H:%M:%S", time.localtime(snapshot.scanned_at))
    )

    _rebuild_clean_rows(page)
    safe_total = sum(
        item.size for item in snapshot.clean_items if item.tier == TIER_SAFE
    )
    cautious_total = sum(
        item.size for item in snapshot.clean_items if item.tier == TIER_CAUTIOUS
    )
    page._safe_header.set_total(safe_total)
    page._cautious_header.set_total(cautious_total)
    _update_clean_summary(page)


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


def _rebuild_clean_rows(page: SettingsPageBase) -> None:
    snapshot = page._snapshot
    if snapshot is None:
        return
    _clear_layout(page._safe_rows_layout)
    _clear_layout(page._cautious_rows_layout)

    for keys, host, layout in (
        (SAFE_KEYS, page._safe_rows_host, page._safe_rows_layout),
        (CAUTIOUS_KEYS, page._cautious_rows_host, page._cautious_rows_layout),
    ):
        for key in keys:
            item = snapshot.clean_item(key)
            if item is None:
                continue
            checked = key in page._checked_keys and item.enabled
            row = _CleanRow(item, checked, host)
            row.toggled.connect(
                lambda item_key, state, page_ref=page: _on_item_toggled(
                    page_ref, item_key, state
                )
            )
            layout.addWidget(row)


def _on_item_toggled(page: SettingsPageBase, key: str, checked: bool) -> None:
    if checked:
        page._checked_keys.add(key)
    else:
        page._checked_keys.discard(key)
    save_config(page._checked_keys, page._last_scan_at)
    _update_clean_summary(page)


def _update_clean_summary(page: SettingsPageBase) -> None:
    snapshot = page._snapshot
    if snapshot is None:
        return
    selected = [
        item for item in snapshot.clean_items
        if item.key in page._checked_keys and item.enabled
    ]
    selected_size = sum(item.size for item in selected)
    page._clean_summary.setText(
        f"共 {storage_paths.human_size(snapshot.total_size)} · "
        f"可清理 {storage_paths.human_size(snapshot.cleanable_size)} · "
        f"已选 {len(selected)} 项 {storage_paths.human_size(selected_size)}"
    )

    if selected:
        text = (
            f"立即清理 · 已选 {len(selected)} 项 · "
            f"{storage_paths.human_size(selected_size)}"
        )
    else:
        text = "立即清理"
    page._clean_btn.setText(text)
    width = page._clean_btn.fontMetrics().horizontalAdvance(text) + 56
    page._clean_btn.setMinimumWidth(max(170, width))
    # 0 字节的勾选项没有清理价值，避免按钮可点却弹“无可清理内容”
    page._clean_btn.setEnabled(selected_size > 0 and page._clean_worker is None)


# ══════════════════════════════════════════════════════════════
#  清理
# ══════════════════════════════════════════════════════════════

def _on_clean_clicked(page: SettingsPageBase) -> None:
    snapshot = page._snapshot
    if snapshot is None or page._clean_worker is not None:
        return
    selected = [
        item for item in snapshot.clean_items
        if item.key in page._checked_keys and item.enabled and item.size > 0
    ]
    if not selected:
        CustomDialog.information(
            page._parent_dialog, "无可清理内容",
            "所选项当前没有可释放的空间，请重新扫描后再试。",
        )
        return

    total = sum(item.size for item in selected)
    lines = [
        f" • {item.title}（{item.detail}）  {storage_paths.human_size(item.size)}"
        for item in selected
    ]
    message = (
        "将永久删除以下内容，无法通过应用内撤销恢复。\n\n"
        + "\n".join(lines)
        + f"\n\n共 {len(selected)} 项 · 预计释放 {storage_paths.human_size(total)}\n\n"
        "正在使用的日志文件会被自动跳过，可重启应用后再清理。"
    )
    if not CustomDialog.confirm(
        page._parent_dialog, "确认清理", message,
        ok_text="确认清理", cancel_text="取消",
    ):
        return

    page._clean_btn.setEnabled(False)
    page._rescan_btn.setEnabled(False)
    page._scan_progress.setVisible(True)
    page._status_label.setText("正在清理…")

    worker = StorageCleanWorker([item.key for item in selected])
    worker.signals.progress.connect(page._status_label.setText)
    worker.signals.finished.connect(
        lambda outcome: _on_clean_finished(page, outcome), type=Qt.QueuedConnection
    )
    worker.signals.failed.connect(
        lambda error: _on_clean_failed(page, error), type=Qt.QueuedConnection
    )
    page._clean_worker = worker
    page._pool.start(worker)


def _on_clean_finished(page: SettingsPageBase, outcome) -> None:
    page._clean_worker = None
    page._scan_progress.setVisible(False)
    page._rescan_btn.setEnabled(True)
    page._status_label.setText(f"清理完成，释放 {outcome.freed_text}")

    if outcome.skipped:
        _show_info(
            page, "warning", "清理完成（部分跳过）",
            f"已释放 {outcome.freed_text}，{len(outcome.skipped)} 项被跳过："
            + "；".join(outcome.skipped[:3]),
        )
    else:
        _show_info(
            page, "success", "清理完成",
            f"已释放 {outcome.freed_text}，共 {len(outcome.removed)} 项。",
        )
    _start_scan(page, force=True)


def _on_clean_failed(page: SettingsPageBase, error: str) -> None:
    page._clean_worker = None
    page._scan_progress.setVisible(False)
    page._rescan_btn.setEnabled(True)
    page._status_label.setText("清理失败")
    _logger.warning("存储清理失败: %s", error)
    _show_info(page, "error", "清理失败", f"清理过程中出现错误：{error}")
    _update_clean_summary(page)


def _show_info(page: SettingsPageBase, level: str, title: str, content: str) -> None:
    """优先用 InfoBar 提示，失败时退回项目自绘弹窗。"""
    window = page.window()
    try:
        if level == "error":
            InfoBar.error(title, content, orient=Qt.Horizontal, isClosable=True,
                          position=InfoBarPosition.TOP_RIGHT, duration=6000, parent=window)
        elif level == "warning":
            InfoBar.warning(title, content, orient=Qt.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP_RIGHT, duration=6000, parent=window)
        else:
            InfoBar.success(title, content, orient=Qt.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP_RIGHT, duration=5000, parent=window)
        return
    except Exception:
        _logger.debug("InfoBar 提示失败，退回弹窗", exc_info=True)
    parent = getattr(page, "_parent_dialog", None)
    if level == "error":
        CustomDialog.error(parent, title, content)
    elif level == "warning":
        CustomDialog.warning(parent, title, content)
    else:
        CustomDialog.information(parent, title, content)
