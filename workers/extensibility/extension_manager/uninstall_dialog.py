"""扩展包对话框基类与卸载确认对话框。

ExtDialogBase 提供无边框圆角容器、标题栏与按钮区，供卸载确认与详情
对话框复用；样式一律取 components.theme.theme_colors.tc()，不硬编码色值。

UninstallDialog 在卸载前展示级联影响与覆盖文件移除说明：
  - 取消为默认焦点，危险确认按钮右对齐
  - 依赖项存在时强制展示受影响列表
"""
from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap,
)
from PyQt5.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from components.theme.theme_colors import tc
from components.resources.icon_loader import load_common_icon


def _close_pixmap(size: int = 12, color: str = "") -> QPixmap:
    """自绘关闭叉号：icon/common/cross.svg 是质询图标，不能当关闭用。"""
    color = color or tc("text")
    scale = 2
    pix = QPixmap(size * scale, size * scale)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.7 * scale)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    pad = 3 * scale
    end = size * scale - pad
    painter.drawLine(pad, pad, end, end)
    painter.drawLine(end, pad, pad, end)
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


class ChipLabel(QLabel):
    """依赖 / 版本等短标签。"""

    def __init__(self, text: str, tone: str = "normal", parent=None):
        super().__init__(text, parent)
        if tone == "danger":
            fg = tc("accent_red")
        elif tone == "accent":
            fg = tc("accent_blue")
        else:
            fg = tc("subtext")
        self.setStyleSheet(
            "QLabel {"
            f"  color: {fg};"
            f"  background-color: {tc('surface')};"
            f"  border: 1px solid {tc('overlay')};"
            "  border-radius: 6px;"
            "  padding: 3px 8px;"
            "  font-size: 9pt;"
            "}"
        )


class ExtDialogBase(QDialog):
    """扩展包相关对话框的统一外壳。"""

    RADIUS = 12

    def __init__(self, parent, title: str, icon_name: str, width: int = 560):
        super().__init__(parent)
        self.setObjectName("extDialog")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowModality(Qt.ApplicationModal)
        self.setFixedWidth(width)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._container = QFrame(self)
        self._container.setObjectName("extDialogContainer")
        self._container.setStyleSheet(
            "#extDialogContainer {"
            f"  background-color: {tc('base')};"
            f"  border: 1px solid {tc('overlay')};"
            f"  border-radius: {self.RADIUS}px;"
            "}"
        )
        root.addWidget(self._container)

        body = QVBoxLayout(self._container)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_header(title, icon_name))

        self._content_layout = QVBoxLayout()
        self._content_layout.setContentsMargins(24, 18, 24, 8)
        self._content_layout.setSpacing(12)
        body.addLayout(self._content_layout, 1)

        self._btn_layout = QHBoxLayout()
        self._btn_layout.setContentsMargins(24, 6, 24, 20)
        self._btn_layout.setSpacing(10)
        self._btn_layout.addStretch()
        body.addLayout(self._btn_layout)

    # ── 外壳 ─────────────────────────────────────────────

    def _build_header(self, title: str, icon_name: str) -> QWidget:
        header = QFrame()
        header.setObjectName("extDialogHeader")
        header.setFixedHeight(46)
        header.setStyleSheet(
            "#extDialogHeader {"
            f"  background-color: {tc('surface')};"
            f"  border-top-left-radius: {self.RADIUS}px;"
            f"  border-top-right-radius: {self.RADIUS}px;"
            f"  border-bottom: 1px solid {tc('overlay')};"
            "}"
        )
        lay = QHBoxLayout(header)
        lay.setContentsMargins(16, 0, 10, 0)
        lay.setSpacing(8)

        icon_label = QLabel(header)
        icon_label.setFixedSize(18, 18)
        icon_label.setStyleSheet("background: transparent;")
        icon = load_common_icon(icon_name, 18)
        if icon is not None and not icon.isNull():
            icon_label.setPixmap(icon.pixmap(18, 18))
        lay.addWidget(icon_label)

        title_label = QLabel(title, header)
        title_label.setStyleSheet(
            f"color: {tc('text')}; background-color: transparent;"
            " font-size: 10pt; font-weight: 600;"
        )
        lay.addWidget(title_label)
        lay.addStretch()

        close_btn = QPushButton(header)
        close_btn.setFixedSize(28, 28)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setToolTip("关闭")
        close_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none;"
            " border-radius: 6px; }"
            f"QPushButton:hover {{ background-color: {tc('overlay')}; }}"
        )
        close_btn.setIcon(QIcon(_close_pixmap(12)))
        close_btn.setIconSize(QSize(12, 12))
        close_btn.clicked.connect(self.reject)
        lay.addWidget(close_btn)
        return header

    def add_button(self, text: str, *, danger: bool = False,
                   primary: bool = False, on_click=None) -> QPushButton:
        """在按钮区追加按钮，宽度按文字实测。"""
        btn = QPushButton(text, self)
        btn.setCursor(Qt.PointingHandCursor)
        # 按 QSS 实际使用的 10pt 度量，避免 widget 字体与样式字号不一致导致裁字
        font = QFont(btn.font())
        font.setPointSize(10)
        fm = QFontMetrics(font)
        btn.setFixedHeight(max(36, fm.height() + 16))
        btn.setMinimumWidth(fm.horizontalAdvance(text) + 44)
        if danger:
            btn.setStyleSheet(
                "QPushButton {"
                f"  color: {tc('base')};"
                f"  background-color: {tc('accent_red')};"
                "  border: 1px solid transparent;"
                "  border-radius: 6px;"
                "  font-size: 10pt;"
                "}"
                "QPushButton:hover {"
                f"  border-color: {tc('text')};"
                "}"
            )
        elif primary:
            btn.setStyleSheet(
                "QPushButton {"
                f"  color: {tc('base')};"
                f"  background-color: {tc('accent_blue')};"
                "  border: none; border-radius: 6px; font-size: 10pt;"
                "}"
                "QPushButton:hover {"
                f"  background-color: {tc('accent_purple')};"
                "}"
            )
        else:
            btn.setStyleSheet(
                "QPushButton {"
                f"  color: {tc('text')};"
                f"  background-color: {tc('surface')};"
                f"  border: 1px solid {tc('overlay')};"
                "  border-radius: 6px; font-size: 10pt;"
                "}"
                "QPushButton:hover {"
                f"  border-color: {tc('accent_blue')};"
                "}"
            )
        if on_click is not None:
            btn.clicked.connect(on_click)
        self._btn_layout.addWidget(btn)
        return btn

    def _center_on_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        geo = parent.window().geometry()
        self.move(geo.center().x() - self.width() // 2,
                  geo.center().y() - self.height() // 2)

    def showEvent(self, event):
        super().showEvent(event)
        self.adjustSize()
        QTimer.singleShot(0, self._center_on_parent)


class UninstallDialog(ExtDialogBase):
    """卸载确认对话框：展示级联影响与覆盖文件说明。"""

    def __init__(self, parent, ext_name: str, dependents: list[dict],
                 override_count: int = 0):
        super().__init__(parent, "卸载扩展包", "warning.svg", width=560)
        self._confirmed = False
        self._disabled_ids = [d["id"] for d in dependents]

        tip = QLabel(
            f"确定卸载「{ext_name}」吗？此操作不可撤销。", self)
        tip.setWordWrap(True)
        tip.setStyleSheet(
            f"color: {tc('text')}; background-color: transparent;"
            " font-size: 10pt;")
        self._content_layout.addWidget(tip)

        if dependents:
            self._content_layout.addWidget(self._build_dependents_block(dependents))

        if override_count > 0:
            file_text = (
                f"扩展包目录（含其覆盖的 {override_count} 个源文件）"
                "将从磁盘移除，本体文件不受影响。")
        else:
            file_text = "扩展包目录将从磁盘移除，本体文件不受影响。"
        note = QLabel(file_text, self)
        note.setWordWrap(True)
        note.setStyleSheet(
            f"color: {tc('subtext')}; background-color: transparent;"
            " font-size: 9pt;")
        self._content_layout.addWidget(note)

        cancel_btn = self.add_button("取消", on_click=self.reject)
        cancel_btn.setDefault(True)
        cancel_btn.setFocus()
        self.add_button("卸载", danger=True, on_click=self._on_confirm)

    def _build_dependents_block(self, dependents: list[dict]) -> QWidget:
        block = QWidget(self)
        block.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(block)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        title = QLabel("将同时停用以下扩展（依赖此包）：", block)
        title.setStyleSheet(
            f"color: {tc('subtext')}; background-color: transparent;"
            " font-size: 9pt;")
        lay.addWidget(title)

        # 两列网格自动换行，避免依赖者过多时 chip 被裁切
        chips = QWidget(block)
        chips.setStyleSheet("background-color: transparent;")
        chip_layout = QGridLayout(chips)
        chip_layout.setContentsMargins(0, 0, 0, 0)
        chip_layout.setHorizontalSpacing(6)
        chip_layout.setVerticalSpacing(6)
        chip_layout.setColumnStretch(2, 1)

        for idx, dep in enumerate(dependents):
            name = dep.get("name") or dep.get("id", "")
            level = dep.get("level", 1)
            suffix = " 直接依赖" if dep.get("direct") else f" 第 {level} 层"
            chip_layout.addWidget(
                ChipLabel(f"{name}{suffix}", tone="danger", parent=chips),
                idx // 2, idx % 2)
        lay.addWidget(chips)
        return block

    def _on_confirm(self):
        self._confirmed = True
        self.accept()

    def get_result(self) -> dict:
        """返回 {"confirmed": bool, "disabled": [被级联关闭的 id]}。"""
        return {"confirmed": self._confirmed,
                "disabled": list(self._disabled_ids)}
