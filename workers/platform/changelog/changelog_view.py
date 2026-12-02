"""
changelog_view.py — 更新日志视图（滚动列表 + 时间线 + 分批加载）
================================================================
对齐 GitHub Releases 列表页的行为：
  - 首批渲染最近 10 个版本，底部「显示更早的版本」每次再补 10 个
  - 左侧时间线由每行自绘（见 changelog_card._TimelineSpine），不做跨控件几何查询
  - 卡片悬停底色微亮，无位移动画

用法::

    view = ChangelogView(log_client=mw._log_client)
    view.refresh_theme()      # 主题切换后重建配色（保留已展开批次）
    view.reload()             # 重新读盘并回到首批
"""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QFrame, QLabel,
)

from components.widgets.star_button import StarButton
from .changelog_model import BATCH_SIZE, load_changelog
from .changelog_card import ChangelogRow, EmptyCard
from .changelog_style import load_changelog_qss


class ChangelogView(QWidget):
    """更新日志组件：可独立嵌入任意容器。"""

    def __init__(self, log_client=None, batch_size: int = BATCH_SIZE, parent=None):
        super().__init__(parent)
        self.setObjectName("changelogView")
        self._log = log_client
        self._batch = max(1, batch_size)
        self._data = load_changelog(log_client)
        self._loaded = 0
        self._rows = []

        self._build_ui()
        self.setStyleSheet(load_changelog_qss())
        self._render_until(self._batch)
        self._log_state("构造完成")

    # ── 公开 API ──────────────────────────────────────────────

    def reload(self) -> None:
        """重新读盘，回到首批（每次打开日志页时调用）。"""
        self._data = load_changelog(self._log)
        self._reset_rows()
        self._render_until(self._batch)
        self._log_state("重新加载")

    def refresh_theme(self) -> None:
        """主题切换后重建配色，保留当前已展开的批次数量。"""
        keep = max(self._loaded, self._batch)
        self.setStyleSheet(load_changelog_qss())
        self._reset_rows()
        self._render_until(keep)
        self._log_state("主题刷新")

    # ── 构建 ──────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("changelogScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        content = QWidget()
        content.setObjectName("changelogContent")
        self._content_lay = QVBoxLayout(content)
        self._content_lay.setContentsMargins(0, 6, 10, 0)
        self._content_lay.setSpacing(0)

        self._rows_box = QWidget()
        self._rows_box.setObjectName("changelogColumn")
        self._rows_lay = QVBoxLayout(self._rows_box)
        self._rows_lay.setContentsMargins(0, 0, 0, 0)
        self._rows_lay.setSpacing(0)
        self._content_lay.addWidget(self._rows_box)

        self._footer = self._build_footer()
        self._content_lay.addWidget(self._footer)
        self._content_lay.addStretch(1)

        self._scroll.setWidget(content)
        root.addWidget(self._scroll)

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("changelogFooter")
        lay = QHBoxLayout(footer)
        lay.setContentsMargins(30, 6, 0, 18)
        lay.setSpacing(10)
        lay.addStretch(1)

        self._footer_hint = QLabel("")
        self._footer_hint.setObjectName("changelogFooterHint")
        lay.addWidget(self._footer_hint)

        self._more_btn = StarButton("显示更早的版本", layout_mode="text_only")
        self._more_btn.setObjectName("changelogMoreBtn")
        self._more_btn.setFixedHeight(32)
        self._more_btn.clicked.connect(self._on_load_more)
        lay.addWidget(self._more_btn)

        lay.addStretch(1)
        return footer

    # ── 渲染 ──────────────────────────────────────────────────

    def _reset_rows(self) -> None:
        while self._rows_lay.count():
            item = self._rows_lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._rows = []
        self._loaded = 0

    def _render_until(self, target: int) -> None:
        """渲染到已加载版本数达到 target（或数据耗尽）。"""
        if not self._data:
            self._show_empty()
            return

        latest = self._data.latest_version
        while self._loaded < target and self._loaded < len(self._data):
            version = self._data.versions[self._loaded]
            row = ChangelogRow(
                version,
                is_latest=(version.version == latest),
                is_first=(self._loaded == 0),
            )
            self._rows_lay.addWidget(row)
            # 运行时重建的行必须显式显示：setParent 会让控件变为隐藏
            row.show()
            self._rows.append(row)
            self._loaded += 1

        self._update_footer()

    def _show_empty(self) -> None:
        self._footer.setVisible(False)
        card = EmptyCard()
        self._rows_lay.addWidget(card)
        card.show()

    def _update_footer(self) -> None:
        total = len(self._data)
        remaining = total - self._loaded
        if remaining > 0:
            self._footer_hint.setText(f"更早的 {remaining} 个版本")
            self._more_btn.setVisible(True)
        else:
            self._footer_hint.setText(f"已显示全部 {total} 个版本")
            self._more_btn.setVisible(False)

    # ── 事件 ──────────────────────────────────────────────────

    def _on_load_more(self) -> None:
        self._log_f("_on_load_more", f"loaded={self._loaded}")
        self._render_until(self._loaded + self._batch)

    # ── 监视钩子 ──────────────────────────────────────────────

    def _log_f(self, func: str, detail: str = "") -> None:
        if self._log is None:
            return
        try:
            self._log.info(f"[CHANGELOG] {func} {detail}".rstrip())
        except Exception:
            pass

    def _log_state(self, action: str) -> None:
        if self._log is None:
            return
        try:
            self._log.info(
                f"[CHANGELOG] {action}: 版本 {len(self._data)} / 已渲染 {self._loaded}"
            )
        except Exception:
            pass
