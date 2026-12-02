"""
changelog_card.py — 版本卡片与时间线行（GitHub Release 观感）
==============================================================
结构::

    ●─┐  ┌────────────────────────────────────────────────────┐
    │  │  │ v6.7.0-beta.1  [测试版]                 6 项变更  │   header
    │  │  ├────────────────────────────────────────────────────┤   分隔线
    │  │  │ (新增) 设置新增「存储」页：…                        │
    ○──┘  └────────────────────────────────────────────────────┘

时间线由每行的 _TimelineSpine 自己绘制（不跨控件查询几何，避免 paintEvent
里调用 mapTo 触发布局重入）。行的底部预留 ROW_GAP，使竖线在卡片间连续。
"""

from __future__ import annotations

import html as html_mod

from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QWidget, QLabel,
)

from components.theme.theme_colors import tc
from .changelog_model import ChangelogVersion, TYPE_LABELS
from .changelog_style import code_style_attr

# 卡片顶部内边距 + header 半高 → 时间线圆点的纵向位置
HEADER_DOT_OFFSET = 27
# 行底部留白（卡片间距，同时让时间线连续）
ROW_GAP = 14
# 时间线轴宽
SPINE_WIDTH = 30

_BADGE_OBJECT = {
    "new": "changelogBadgeNew",
    "opt": "changelogBadgeOpt",
    "fix": "changelogBadgeFix",
    "refactor": "changelogBadgeRefactor",
}


def rich_text(text: str) -> str:
    """把带反引号的文本转成 QLabel 富文本（反引号片段→行内代码）。"""
    pieces = []
    for index, segment in enumerate(text.split("`")):
        escaped = html_mod.escape(segment, quote=False)
        if index % 2 == 1 and escaped:
            pieces.append(
                f'<span style="{code_style_attr()}">&nbsp;{escaped}&nbsp;</span>'
            )
        else:
            pieces.append(escaped)
    return "".join(pieces)


class _StatusBadge(QLabel):
    """header 上的状态标签（最新 / 测试版）。"""

    def __init__(self, text: str, object_name: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName(object_name)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(20)


class _TypeBadge(QLabel):
    """条目左侧的类型标签，固定宽度保证正文起行对齐。"""

    def __init__(self, type_key: str, parent=None):
        super().__init__(TYPE_LABELS.get(type_key, "新增"), parent)
        self.setObjectName(_BADGE_OBJECT.get(type_key, "changelogBadgeNew"))
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(48, 20)


class ChangelogItemRow(QWidget):
    """一条更新项：类型标签 + 正文。"""

    def __init__(self, item, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(_TypeBadge(item.type), 0, Qt.AlignTop)

        body = QLabel()
        body.setObjectName("changelogItemText")
        body.setTextFormat(Qt.RichText)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.setText(rich_text(item.text))
        row.addWidget(body, 1)


class VersionCard(QFrame):
    """单个版本卡片。"""

    def __init__(self, version: ChangelogVersion, is_latest: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("changelogCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_Hover, True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 16)
        root.setSpacing(9)

        root.addWidget(self._build_header(version, is_latest))

        sep = QFrame()
        sep.setObjectName("changelogSep")
        sep.setFixedHeight(1)
        sep.setFrameShape(QFrame.NoFrame)
        root.addWidget(sep)

        for item in version.items:
            root.addWidget(ChangelogItemRow(item))

    @staticmethod
    def _build_header(version: ChangelogVersion, is_latest: bool) -> QWidget:
        header = QWidget()
        header.setFixedHeight(26)
        lay = QHBoxLayout(header)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        name = QLabel(version.version)
        name.setObjectName("changelogVersion")
        name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(name)

        if version.prerelease:
            lay.addWidget(_StatusBadge("测试版", "changelogBadgePrerelease"))
        elif is_latest:
            lay.addWidget(_StatusBadge("最新", "changelogBadgeLatest"))

        lay.addStretch(1)

        count = QLabel(f"{len(version.items)} 项变更")
        count.setObjectName("changelogCount")
        lay.addWidget(count)
        return header


class _TimelineSpine(QWidget):
    """单行的时间线轴：竖线 + 圆点。"""

    def __init__(self, is_first: bool = False, parent=None):
        super().__init__(parent)
        self.setFixedWidth(SPINE_WIDTH)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._is_first = is_first

    def set_first(self, value: bool) -> None:
        if self._is_first != value:
            self._is_first = value
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        border = QColor(tc("muted"))
        accent = QColor(tc("accent_blue"))
        center_x = SPINE_WIDTH // 2
        y = HEADER_DOT_OFFSET

        top = y if self._is_first else 0
        if self.height() > top:
            painter.fillRect(center_x - 1, top, 2, self.height() - top, border)

        if self._is_first:
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(QPoint(center_x, y), 5, 5)
        else:
            painter.setPen(QPen(QColor(tc("subtext")), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPoint(center_x, y), 4, 4)
        painter.end()


class ChangelogRow(QWidget):
    """时间线轴 + 版本卡片，底部留 ROW_GAP 供竖线贯通。"""

    def __init__(self, version: ChangelogVersion, is_latest: bool = False,
                 is_first: bool = False, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.spine = _TimelineSpine(is_first)
        row.addWidget(self.spine)

        holder = QWidget()
        holder.setObjectName("changelogHolder")
        holder_lay = QVBoxLayout(holder)
        holder_lay.setContentsMargins(0, 0, 0, 0)
        holder_lay.setSpacing(0)
        self.card = VersionCard(version, is_latest)
        holder_lay.addWidget(self.card)
        holder_lay.addSpacing(ROW_GAP)
        row.addWidget(holder, 1)


class EmptyCard(QFrame):
    """数据缺失/损坏时的占位卡片。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("changelogEmptyCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 28, 16, 28)
        lay.setSpacing(6)

        title = QLabel("暂无更新日志")
        title.setObjectName("changelogEmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        title.setMinimumHeight(26)
        lay.addWidget(title)

        desc = QLabel("更新日志文件缺失或已损坏，请尝试重新安装或检查更新")
        desc.setObjectName("changelogEmptyDesc")
        desc.setAlignment(Qt.AlignCenter)
        desc.setWordWrap(True)
        desc.setMinimumHeight(22)
        lay.addWidget(desc)
