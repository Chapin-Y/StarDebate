"""扩展包详情对话框。

展示 manifest 元数据、依赖与覆盖文件清单，不提供重新载入。
数据由 panel_manager 注入（info + describe_dependencies 结果），
本模块不反向依赖 manager，避免循环导入。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)

from components.theme.theme_colors import tc
from .uninstall_dialog import ChipLabel, ExtDialogBase


class ExtDetailDialog(ExtDialogBase):
    """只读详情窗口。"""

    def __init__(self, parent, info, deps: list[dict] | None = None):
        super().__init__(parent, "扩展包详情", "about.svg", width=600)
        deps = deps or []

        self._content_layout.addLayout(self._build_title_row(info))
        self._content_layout.addWidget(self._line("作者", info.author or "未知"))

        if info.description:
            desc = QLabel(info.description, self)
            desc.setWordWrap(True)
            desc.setStyleSheet(
                f"color: {tc('subtext')}; background-color: transparent;"
                " font-size: 10pt;")
            self._content_layout.addWidget(desc)

        if deps:
            self._content_layout.addWidget(self._build_deps_block(deps))

        if info.overrides:
            self._content_layout.addWidget(self._build_overrides_block(info))

        self.add_button("关闭", primary=True, on_click=self.accept)

    # ── 区块 ─────────────────────────────────────────────

    def _build_title_row(self, info) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        name = QLabel(info.name, self)
        name.setStyleSheet(
            f"color: {tc('text')}; background-color: transparent;"
            " font-size: 12pt; font-weight: 600;")
        row.addWidget(name)
        row.addWidget(ChipLabel(f"v{info.version}", tone="accent", parent=self))
        row.addStretch()
        return row

    def _line(self, key: str, value: str) -> QWidget:
        line = QWidget(self)
        line.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(line)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        label = QLabel(f"{key}:", line)
        label.setStyleSheet(
            f"color: {tc('muted')}; background-color: transparent;"
            " font-size: 10pt;")
        text = QLabel(value, line)
        text.setWordWrap(True)
        text.setStyleSheet(
            f"color: {tc('text')}; background-color: transparent;"
            " font-size: 10pt;")
        lay.addWidget(label)
        lay.addWidget(text, 1)
        return line

    def _build_deps_block(self, deps: list[dict]) -> QWidget:
        block = QWidget(self)
        block.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(block)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        title = QLabel("依赖：", block)
        title.setStyleSheet(
            f"color: {tc('muted')}; background-color: transparent;"
            " font-size: 9pt;")
        lay.addWidget(title)

        chips = QWidget(block)
        chips.setStyleSheet("background: transparent;")
        chip_layout = QHBoxLayout(chips)
        chip_layout.setContentsMargins(0, 0, 0, 0)
        chip_layout.setSpacing(6)
        for dep in deps:
            tone = "danger" if dep.get("state") == "missing" else "normal"
            state_text = {"ok": "已启用", "disabled": "未启用",
                          "missing": "未安装"}.get(dep.get("state"), "")
            chip_layout.addWidget(ChipLabel(
                f"{dep.get('name', dep.get('id', ''))}  {state_text}",
                tone=tone, parent=chips))
        chip_layout.addStretch()
        lay.addWidget(chips)
        return block

    def _build_overrides_block(self, info) -> QWidget:
        block = QWidget(self)
        block.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(block)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        title = QLabel(f"覆盖文件（{len(info.overrides)}）：", block)
        title.setStyleSheet(
            f"color: {tc('muted')}; background-color: transparent;"
            " font-size: 9pt;")
        lay.addWidget(title)

        scroll = QScrollArea(block)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background-color: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background-color: transparent; }"
            "QScrollBar:vertical { width: 6px; background: transparent;"
            " margin: 2px 0; }"
            "QScrollBar::handle:vertical {"
            f"  background-color: {tc('overlay')}; border-radius: 3px;"
            " min-height: 20px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical"
            " { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical"
            " { background: none; }"
        )

        inner = QFrame()
        inner.setStyleSheet(
            "QFrame {"
            f"  background-color: {tc('surface')};"
            f"  border: 1px solid {tc('overlay')};"
            "  border-radius: 8px;"
            "}"
        )
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(12, 8, 12, 8)
        inner_lay.setSpacing(4)

        rows = []
        for item in info.overrides:
            target = item.get("target", "")
            source = item.get("source", "")
            row = QLabel(f"{target}  ←  {source}", inner)
            row.setWordWrap(True)
            row.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.setStyleSheet(
                f"color: {tc('text')}; background-color: transparent;"
                " font-size: 9pt;")
            inner_lay.addWidget(row)
            rows.append(row)
        inner_lay.addStretch()

        # 按换行后的实际高度设置滚动区高度，避免内容被裁或出现难看滚动条
        available_w = max(120, self.width() - 48 - 24 - 12)
        total_h = 0
        for row in rows:
            fm = row.fontMetrics()
            rect = fm.boundingRect(
                0, 0, available_w, 10000, int(Qt.TextWordWrap), row.text())
            total_h += rect.height() + 4
        scroll.setFixedHeight(min(240, max(56, total_h + 22)))

        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return block
