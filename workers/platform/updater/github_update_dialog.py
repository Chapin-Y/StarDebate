"""GitHub 更新信息对话框 — 现代卡片版。

在检测到 GitHub 新版本时展示：
  - 版本头（图标 + 大版本号 + 测试版徽章 + 弱版本链 + 跳过此版本）
  - 元信息卡（下载量 / 文件变更 / 预计耗时 / 自动备份 / 自动重启）
  - 摘要卡（Release body「## 摘要」的 3 条）
  - 「查看完整更新日志」同弹窗切换全文

信号通过 __init__ 的 callable 回调传递，保持与旧版一致：
    download_clicked(chain):  用户点击「立即更新」
    ignore_clicked(version):  用户点击「跳过此版本」
"""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyQt5.QtWidgets import QWidget

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from components.resources.res_path import get_resource_root
from components.widgets.title_bar import TitleBar
from workers.platform.app_config.config_paths import get_config_path
from workers.platform.updater import github_dialog_parts as parts

logger = logging.getLogger("StarDebate.updater.github_dialog")

_PROJECT_ROOT = get_resource_root()

# ── 专用 QSS 缓存（主题切换时重建）──────────────────────────────────────
_qss_cache: str | None = None
_qss_theme: str | None = None


def _load_github_dialog_qss() -> str:
    """加载 github_update_dialog.qss（模板替换 + 主题缓存）。"""
    global _qss_cache, _qss_theme

    try:
        cfg_path = get_config_path("config/config.json")
        with open(cfg_path, "r", encoding="utf-8") as f:
            theme = json.load(f).get("theme", "notion_dark")
    except Exception:
        theme = "notion_dark"

    if _qss_cache is not None and _qss_theme == theme:
        return _qss_cache

    theme_dir = os.path.join(_PROJECT_ROOT, "style", "themes", theme)
    cached = os.path.join(theme_dir, "github_update_dialog.qss")
    if os.path.isfile(cached):
        try:
            with open(cached, "r", encoding="utf-8") as f:
                _qss_cache = f.read()
                _qss_theme = theme
                return _qss_cache
        except Exception:
            pass

    template_path = os.path.join(
        _PROJECT_ROOT, "style", "qss_templates", "github_update_dialog.qss")
    if not os.path.isfile(template_path):
        _qss_cache = ""
        _qss_theme = theme
        return ""

    try:
        with open(template_path, "r", encoding="utf-8") as f:
            qss = f.read()
    except Exception:
        _qss_cache = ""
        _qss_theme = theme
        return ""

    colors = {}
    theme_json = os.path.join(theme_dir, "theme.json")
    if os.path.isfile(theme_json):
        try:
            with open(theme_json, "r", encoding="utf-8") as f:
                raw = json.load(f).get("colors", {})
            colors = {f"@{k}@": v for k, v in raw.items()}
        except Exception:
            pass

    for key, value in colors.items():
        qss = qss.replace(key, value)

    _qss_cache = qss
    _qss_theme = theme
    return qss


class _NotesScrollArea(QScrollArea):
    """全文滚动区：sizeHint 高度跟随内部 QTextBrowser 文档高度。

    用于全文模式自适应窗口高度——内容短则收缩，内容长则由窗口
    外层的上限 clamp + 本组件自身滚动兜底。
    """

    def __init__(self, browser: QTextBrowser, parent=None):
        super().__init__(parent)
        self._browser = browser
        self.setWidget(browser)

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        try:
            doc_h = int(self._browser.document().size().height()) + 8
        except Exception:
            doc_h = base.height()
        return QSize(base.width(), doc_h)


class GitHubUpdateDialog(QDialog):
    """GitHub 更新信息对话框（现代卡片版）。"""

    download_clicked = None
    ignore_clicked = None

    def __init__(self, parent: QWidget | None, release_chain: list[dict],
                 on_download=None, on_ignore=None):
        super().__init__(parent)
        self._chain = release_chain
        self._latest = release_chain[-1] if release_chain else {}
        self._is_beta = bool(self._latest.get("prerelease", False))
        self.download_clicked = on_download
        self.ignore_clicked = on_ignore
        self._full_visible = False

        self.setObjectName("githubUpdateDialog")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setWindowModality(Qt.ApplicationModal)
        self._setup_ui()

        qss = _load_github_dialog_qss()
        if qss:
            self.setStyleSheet(qss)

        QTimer.singleShot(0, self._deferred_init)

    # ── UI ──────────────────────────────────────────────────────────────

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── 标题栏 ────────────────────────────────────────────────
        chain_len = len(self._chain)
        if chain_len == 1:
            title_text = "发现测试版更新" if self._is_beta else "发现新版本"
        else:
            title_text = f"发现 {chain_len} 个更新"
        main_icon = os.path.join(_PROJECT_ROOT, "icon", "common", "main.png")
        self._title_bar = TitleBar(self, title=title_text, icon_path=main_icon, compact=True)
        main_layout.addWidget(self._title_bar)

        # ── 内容区 ────────────────────────────────────────────────
        content = QFrame()
        content.setObjectName("ghDialogContent")
        self._content_lay = QVBoxLayout(content)
        self._content_lay.setContentsMargins(24, 20, 24, 16)
        self._content_lay.setSpacing(12)

        self._content_lay.addWidget(self._build_summary_panel(), 0)
        self._content_lay.addWidget(self._build_full_panel(), 1)
        self._full_panel.setVisible(False)  # 默认摘要模式
        self._action_bar = parts.build_action_bar(
            on_later=self._on_later, on_update=self._on_update, parent=content)
        self._action_bar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._content_lay.addWidget(self._action_bar)

        main_layout.addWidget(content, 1)

    def _build_summary_panel(self) -> QWidget:
        self._summary_panel = QWidget()
        self._summary_panel.setObjectName("ghSummaryPanel")
        self._summary_panel.setSizePolicy(
            QSizePolicy.Preferred, QSizePolicy.Fixed)
        lay = QVBoxLayout(self._summary_panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        current_ver = self._chain[0].get("current_version", "") if self._chain else ""
        target_ver = self._latest.get("version", "")

        lay.addWidget(parts.build_version_header(
            current_ver, target_ver, self._is_beta, self._on_skip,
            parent=self._summary_panel))
        lay.addWidget(self._build_meta_card())

        # 摘要卡：Release body「## 摘要」的 3 条
        notes = self._latest.get("release_notes", "")
        summary = parts.parse_release_summary(notes)
        if summary:
            lay.addWidget(parts.build_highlight_card(summary, parent=self._summary_panel))
        else:
            logger.warning("Release body 无「## 摘要」区块，隐藏摘要卡")

        if self._is_beta:
            lay.addWidget(parts.build_beta_warning(parent=self._summary_panel))

        full_log_link = parts.make_link_button(
            "查看完整更新日志", "ghFullLogLink", self._show_full,
            parent=self._summary_panel)
        lay.addWidget(full_log_link, 0, Qt.AlignLeft)
        # 末尾弹性吸收任何多余高度，避免上方控件间距被平均拉大
        lay.addStretch(1)

        return self._summary_panel

    def _build_full_panel(self) -> QWidget:
        self._full_panel = QWidget()
        self._full_panel.setObjectName("ghFullPanel")
        lay = QVBoxLayout(self._full_panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self._back_link = parts.make_link_button(
            "返回摘要", "ghBackLink", self._show_summary, parent=self._full_panel)
        lay.addWidget(self._back_link, 0, Qt.AlignLeft)

        self._notes_browser = QTextBrowser()
        self._notes_browser.setObjectName("ghNotesText")
        self._notes_browser.setOpenExternalLinks(True)
        # 按控件宽度换行并禁用水平滚动条，避免出现底部横向白条
        self._notes_browser.setLineWrapMode(QTextEdit.WidgetWidth)
        self._notes_browser.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._notes_browser.setMarkdown(
            self._latest.get("release_notes", "暂无更新说明"))

        self._notes_scroll = _NotesScrollArea(self._notes_browser, self._full_panel)
        self._notes_scroll.setObjectName("ghNotesScroll")
        self._notes_scroll.setWidgetResizable(True)
        self._notes_scroll.setFrameShape(QFrame.NoFrame)
        self._notes_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self._notes_scroll, 1)

        return self._full_panel

    def _build_meta_card(self) -> QFrame:
        latest = self._latest
        chain_len = len(self._chain)
        is_manifest = latest.get("diff_size") is not None

        if is_manifest:
            size_bytes = latest.get("diff_size", 0)
            member_count = latest.get("member_count", 0)
            deleted_count = latest.get("deleted_count", 0)
            size_text = f"需下载 {parts.fmt_size(size_bytes)}"
            member_text = f"{member_count} 个文件变更"
            if deleted_count:
                member_text += f"，另删 {deleted_count} 个"
            duration_text = parts.estimate_duration(size_bytes)
            type_text = "差分更新"
        else:
            total_size = sum(e.get("size", 0) for e in self._chain)
            size_text = f"需下载 {parts.fmt_size(total_size)}"
            member_text = f"{chain_len} 个补丁" if chain_len > 1 else "1 个补丁"
            duration_text = parts.estimate_duration(total_size)
            type_text = "增量补丁"

        return parts.build_meta_card(
            size_text, member_text, duration_text, type_text, parent=self)

    # ── 模式切换 ────────────────────────────────────────────────────────

    def _show_summary(self):
        self._full_visible = False
        self._full_panel.setVisible(False)
        self._summary_panel.setVisible(True)
        self._refresh_size()

    def _show_full(self):
        self._full_visible = True
        self._summary_panel.setVisible(False)
        self._full_panel.setVisible(True)
        self._refresh_size()

    # ── 回调 ────────────────────────────────────────────────────────────

    def _on_update(self):
        if callable(self.download_clicked):
            self.download_clicked(self._chain)
        self.accept()

    def _on_later(self):
        self.reject()

    def _on_skip(self):
        ver = self._latest.get("version", "")
        if ver and callable(self.ignore_clicked):
            self.ignore_clicked(ver)
        self.reject()

    # ── 尺寸与居中 ──────────────────────────────────────────────────────

    def _deferred_init(self):
        self._show_summary()
        self._center_on_parent()
        # 首帧 sizeHint 可能尚未稳定（QSS polish / DPI 缩放），多次校正
        QTimer.singleShot(0, self._refresh_size)
        QTimer.singleShot(0, self._center_on_parent)
        QTimer.singleShot(120, self._refresh_size)
        QTimer.singleShot(120, self._center_on_parent)

    def _refresh_size(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        sw, sh = avail.width(), avail.height()

        dialog_w = min(840, max(720, int(sw * 0.72)))
        self.setFixedWidth(int(dialog_w))

        if self._full_visible:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            # 先按弹窗内容宽度重排文档，得到真实内容高度
            m = self._content_lay.contentsMargins()
            notes_width = max(200, int(dialog_w - m.left() - m.right() - 16))
            doc = self._notes_browser.document()
            doc.setTextWidth(notes_width)
            doc_h = int(doc.size().height()) + 8

            # 固定部分：标题栏 + 边距 + 返回链接 + 面板间距 + 内容间距 + 操作栏
            fixed = (self._title_bar.height()
                     + m.top() + m.bottom()
                     + self._back_link.sizeHint().height()
                     + self._full_panel.layout().spacing()
                     + self._content_lay.spacing()
                     + self._action_bar.sizeHint().height())
            cap = int(sh * 0.8)
            # 长说明直接占满上限（滚动查看），短说明收缩并留一点余量，
            # 避免文档高度在高 DPI 下略低估导致内容被截断
            notes_len = len(self._latest.get("release_notes", ""))
            if notes_len > 400:
                target = cap
            else:
                target = int(min(fixed + doc_h + 8, cap))
            self.setFixedHeight(target)
            self._content_lay.activate()
        else:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            # 先固定面板宽度，让 wordWrap 标签按真实宽度计算
            m = self._content_lay.contentsMargins()
            panel_w = max(200, int(dialog_w - m.left() - m.right()))
            self._summary_panel.setFixedWidth(panel_w)
            self._summary_panel.layout().activate()
            self._content_lay.activate()
            # content 布局的 totalSizeHint 使用 heightForWidth（与实际渲染一致），
            # 不受 QSS pt 在高 DPI 下 QWidget.sizeHint 虚高的影响
            total = (self._title_bar.height()
                     + self._content_lay.totalSizeHint().height())
            self.setFixedHeight(int(min(total, sh * 0.8)))
            self._content_lay.activate()

    def _center_on_parent(self):
        if self.parent() and self.parent().isVisible():
            pg = self.parent().geometry()
            self.move(
                pg.x() + (pg.width() - self.width()) // 2,
                pg.y() + (pg.height() - self.height()) // 2,
            )
        else:
            screen = QApplication.primaryScreen()
            if screen:
                sg = screen.geometry()
                self.move(
                    (sg.width() - self.width()) // 2,
                    (sg.height() - self.height()) // 2,
                )
