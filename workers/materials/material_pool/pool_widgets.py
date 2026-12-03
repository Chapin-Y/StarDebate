"""pool_widgets.py — 资料池检索页/详情页共用的轻量控件。

只放两页共用的小部件与工厂函数，业务逻辑仍在 manager 与 search_meta。
所有颜色走 objectName + QSS / tc()，图标在 showEvent 时按当前主题重新取色，
不保存构造时的颜色快照（参见 nav-icon-theme-refresh 的教训）。
"""
from PyQt5.QtWidgets import (
    QPushButton, QLabel, QFrame, QVBoxLayout, QSizePolicy,
)
from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QFont, QFontMetrics

from components.theme.theme_colors import tc
from components.resources.icon_loader import load_common_icon


def theme_signature() -> tuple:
    """主题特征值：切换主题后据此重渲染图标与卡片。"""
    return (tc("accent_blue"), tc("base"), tc("surface"), tc("text"))


class PoolIconButton(QPushButton):
    """带主题化 SVG 图标的按钮；showEvent 时检测主题变化并重新取色。"""

    def __init__(self, text: str = "", svg_name: str = "",
                 parent=None, icon_size: int = 14):
        super().__init__(text, parent)
        self._svg_name = svg_name
        self._icon_size = icon_size
        self._sig = None
        self.setCursor(Qt.PointingHandCursor)
        self.refresh_icon()

    def refresh_icon(self):
        if not self._svg_name:
            self._sig = theme_signature()
            return
        icon = load_common_icon(self._svg_name, size=self._icon_size)
        if icon is not None:
            self.setIcon(icon)
            self.setIconSize(QSize(self._icon_size, self._icon_size))
        self._sig = theme_signature()

    def showEvent(self, event):
        if self._sig != theme_signature():
            self.refresh_icon()
        super().showEvent(event)


class PoolBadge(QLabel):
    """结果卡 / 标题旁的徽章；objectName 决定配色，文案由 search_meta 提供。"""

    _KIND_NAMES = {"ai": "AI", "fulltext": "Full", "bm25": "BM25"}

    def __init__(self, kind: str, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName(f"poolBadge{self._KIND_NAMES.get(kind, 'BM25')}")
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)


def make_badge(kind: str, text: str) -> PoolBadge:
    return PoolBadge(kind, text)


def make_rail_card(title: str):
    """右侧栏卡片：返回 (QFrame, 内容布局)，标题已加入布局首行。"""
    card = QFrame()
    card.setObjectName("poolRailCard")
    ly = QVBoxLayout(card)
    ly.setContentsMargins(12, 10, 12, 10)
    ly.setSpacing(6)
    head = QLabel(title)
    head.setObjectName("poolRailTitle")
    head.setWordWrap(True)
    ly.addWidget(head)
    return card, ly


def make_rail_row(key: str, value: str) -> QFrame:
    """右侧栏「键 —— 值」一行。"""
    from PyQt5.QtWidgets import QHBoxLayout
    row = QFrame()
    row.setObjectName("poolRailRow")
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    k = QLabel(key)
    k.setObjectName("poolRailKey")
    v = QLabel(value)
    v.setObjectName("poolRailValue")
    v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    h.addWidget(k)
    h.addStretch(1)
    h.addWidget(v)
    return row


def make_score_bar(ratio: float, kind: str):
    """检索评分条；kind 取 ai / bm25，决定条形颜色与 objectName。"""
    from PyQt5.QtWidgets import QProgressBar
    bar = QProgressBar()
    bar.setObjectName("poolScoreBarAI" if kind == "ai" else "poolScoreBarBM25")
    bar.setRange(0, 1000)
    bar.setValue(max(0, min(1000, int(round(max(0.0, min(1.0, ratio)) * 1000)))))
    bar.setTextVisible(False)
    bar.setFixedHeight(6)
    bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return bar


def elide_label(text: str, object_name: str, max_width: int | None = None) -> QLabel:
    """单行省略标签：宽度固定时按 QFontMetrics 实测截断。"""
    lbl = QLabel(text)
    lbl.setObjectName(object_name)
    if max_width:
        lbl.setMaximumWidth(max_width)
        fm = QFontMetrics(lbl.font())
        lbl.setText(fm.elidedText(text, Qt.ElideRight, max_width - 8))
    return lbl


def hline() -> QFrame:
    line = QFrame()
    line.setObjectName("poolHLine")
    line.setFrameShape(QFrame.HLine)
    line.setFixedHeight(1)
    return line


def bold_font(size_pt: int) -> QFont:
    return QFont("Microsoft YaHei", size_pt, QFont.Bold)
