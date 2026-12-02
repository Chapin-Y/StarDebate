"""github_dialog_parts.py — 在线更新弹窗的部件构建与摘要解析。

职责：
  1. 从 Release body 解析「## 摘要」区块，返回最多 3 条供弹窗展示
  2. 构建版本头、元信息卡、摘要卡、测试版警示条、底部操作区等复用部件

所有颜色交给 style/qss_templates/github_update_dialog.qss 通过 objectName 控制，
不在部件内硬编码 hex；仅按钮 accent 与图标着色沿用现有主题机制。
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from PyQt5.QtWidgets import QWidget

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from components.resources.icon_loader import load_common_icon
from components.widgets.star_button import StarButton
from components.theme.theme_colors import tc

logger = logging.getLogger("StarDebate.updater.github_dialog")

SUMMARY_HEADING = "## 摘要"
SUMMARY_MAX = 3

_HEADING_RE = re.compile(r"^#{2}\s*摘要\s*$")
_BULLET_RE = re.compile(r"^[-*•]\s+(.+)$")
_NEXT_HEADING_RE = re.compile(r"^#{1,6}\s+")


def parse_release_summary(notes: str) -> list[str]:
    """从 Release body 解析「## 摘要」区块，返回最多 3 条纯文本。

    缺失、条数为 0 或解析失败时返回空列表，绝不抛异常。
    """
    if not notes:
        return []
    try:
        lines = notes.splitlines()
        start = None
        for i, line in enumerate(lines):
            if _HEADING_RE.match(line.strip()):
                start = i
                break
        if start is None:
            return []
        items = []
        for line in lines[start + 1:]:
            stripped = line.strip()
            if not stripped:
                continue
            if _NEXT_HEADING_RE.match(stripped):
                break
            m = _BULLET_RE.match(stripped)
            if m:
                items.append(m.group(1).strip())
            elif items:
                break
        return [i for i in items if i][:SUMMARY_MAX]
    except Exception:
        logger.warning("解析 Release「## 摘要」区块失败", exc_info=True)
        return []


def fmt_size(size_bytes: int) -> str:
    """格式化文件大小。"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / 1024 / 1024:.1f} MB"


def estimate_duration(size_bytes: int) -> str:
    """按约 2 MB/s 粗估下载耗时。"""
    if size_bytes <= 0:
        return "约 1 秒"
    seconds = max(1, int(round(size_bytes / (2 * 1024 * 1024))))
    if seconds < 60:
        return f"约 {seconds} 秒"
    minutes = seconds // 60
    return f"约 {minutes} 分钟"


def make_link_button(text: str, object_name: str,
                     on_click: Callable[[], None] | None = None,
                     parent: QWidget | None = None) -> QPushButton:
    """弱操作文字链接（跳过此版本 / 查看完整更新日志 / 返回摘要）。"""
    btn = QPushButton(text, parent)
    btn.setObjectName(object_name)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setFlat(True)
    if on_click is not None:
        btn.clicked.connect(on_click)
    return btn


def make_badge(text: str, object_name: str,
               parent: QWidget | None = None) -> QLabel:
    """圆角徽章标签（测试版等）。"""
    label = QLabel(text, parent)
    label.setObjectName(object_name)
    label.setAlignment(Qt.AlignCenter)
    return label


def make_icon_label(svg_name: str, size: int,
                    parent: QWidget | None = None) -> QLabel:
    """用主题色渲染 SVG 图标为 QLabel（透明底）。"""
    label = QLabel(parent)
    label.setObjectName("ghVersionIcon")
    label.setAlignment(Qt.AlignCenter)
    icon: QIcon | None = load_common_icon(svg_name, size=size)
    if icon is not None and not icon.isNull():
        label.setPixmap(icon.pixmap(size, size))
    label.setFixedSize(size, size)
    return label


def build_version_header(current_ver: str, target_ver: str, is_beta: bool,
                         on_skip: Callable[[], None] | None,
                         parent: QWidget | None = None) -> QWidget:
    """版本头：图标 + 大版本号 + 测试版徽章 + 弱版本链 + 跳过此版本。"""
    root = QWidget(parent)
    root.setObjectName("ghVersionHeader")
    outer = QHBoxLayout(root)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(12)

    icon_label = make_icon_label("new_version.svg", 48, root)
    outer.addWidget(icon_label, 0, Qt.AlignTop)

    text_col = QVBoxLayout()
    text_col.setSpacing(4)

    # 首行：大版本号 + 测试版徽章
    ver_row = QHBoxLayout()
    ver_row.setSpacing(8)
    ver_label = QLabel(f"v{target_ver}" if target_ver else "新版本", root)
    ver_label.setObjectName("ghVersionLabel")
    ver_row.addWidget(ver_label)
    if is_beta:
        ver_row.addWidget(make_badge("测试版", "ghBetaBadge", root))
    ver_row.addStretch(1)
    text_col.addLayout(ver_row)

    # 次行：弱版本链
    chain_text = f"当前 v{current_ver}" if current_ver else "当前版本"
    if target_ver:
        chain_text += f" → v{target_ver}"
    chain_label = QLabel(chain_text, root)
    chain_label.setObjectName("ghVersionChain")
    chain_label.setWordWrap(True)
    text_col.addWidget(chain_label)

    outer.addLayout(text_col, 1)

    # 右侧弱入口：跳过此版本
    skip_btn = make_link_button("跳过此版本", "ghSkipLink", on_skip, root)
    outer.addWidget(skip_btn, 0, Qt.AlignTop)

    root.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    return root


def build_meta_card(size_text: str, member_text: str, duration_text: str,
                    type_text: str, parent: QWidget | None = None) -> QFrame:
    """元信息卡：主行（下载量/文件数/耗时）+ 次行（类型/备份/重启）。"""
    card = QFrame(parent)
    card.setObjectName("ghMetaCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 12, 16, 12)
    lay.setSpacing(6)

    main_parts = [p for p in (size_text, member_text, duration_text) if p]
    main_label = QLabel("  |  ".join(main_parts), card)
    main_label.setObjectName("ghMetaMain")
    main_label.setWordWrap(True)
    lay.addWidget(main_label)

    sub_parts = [p for p in (type_text, "配置自动备份（如涉及）", "完成后自动重启") if p]
    sub_label = QLabel(" · ".join(sub_parts), card)
    sub_label.setObjectName("ghMetaSub")
    sub_label.setWordWrap(True)
    lay.addWidget(sub_label)

    card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    return card


def build_highlight_card(items: list[str],
                         parent: QWidget | None = None) -> QFrame:
    """摘要卡：标题「本次更新」+ 最多 3 条短句。"""
    card = QFrame(parent)
    card.setObjectName("ghHighlightCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 12, 16, 12)
    lay.setSpacing(8)

    title = QLabel("本次更新", card)
    title.setObjectName("ghHighlightTitle")
    lay.addWidget(title)

    for idx, item in enumerate(items, 1):
        row = QHBoxLayout()
        row.setSpacing(10)
        dot = QLabel(f"{idx:02d}", card)
        dot.setObjectName("ghHighlightIndex")
        dot.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        row.addWidget(dot, 0, Qt.AlignTop)

        text = QLabel(item, card)
        text.setObjectName("ghHighlightItem")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(text, 1)
        lay.addLayout(row)

    card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    return card


def build_beta_warning(parent: QWidget | None = None) -> QFrame:
    """测试版风险警示条（仅测试版调用）。"""
    card = QFrame(parent)
    card.setObjectName("ghBetaWarn")
    lay = QHBoxLayout(card)
    lay.setContentsMargins(14, 10, 14, 10)
    lay.setSpacing(8)

    icon = QLabel("!", card)
    icon.setObjectName("ghBetaWarnIcon")
    icon.setAlignment(Qt.AlignCenter)
    lay.addWidget(icon, 0, Qt.AlignTop)

    text = QLabel(
        "此版本为测试版，包含尚未充分验证的新功能，升级前建议备份重要项目。",
        card,
    )
    text.setObjectName("ghBetaWarnText")
    text.setWordWrap(True)
    lay.addWidget(text, 1)

    card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    return card


def build_action_bar(on_later: Callable[[], None] | None,
                     on_update: Callable[[], None] | None,
                     parent: QWidget | None = None) -> QWidget:
    """底部操作区：次按钮「稍后提醒」+ 主按钮「立即更新」。"""
    bar = QWidget(parent)
    bar.setObjectName("ghActionBar")
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)

    lay.addStretch(1)

    btn_later = StarButton(
        "稍后提醒", layout_mode="text_only", ratio_h=0.72, auto_size=True,
        text_color=tc("text"),
    )
    btn_later.setObjectName("ghLaterBtn")
    btn_later.setFixedHeight(36)
    btn_later.setMinimumWidth(96)
    if on_later is not None:
        btn_later.clicked.connect(on_later)
    lay.addWidget(btn_later)

    btn_update = StarButton(
        "立即更新", layout_mode="text_only", ratio_h=0.72,
        auto_size=True, accent=tc("accent"),
    )
    btn_update.setObjectName("ghUpdateBtn")
    btn_update.setFixedHeight(36)
    btn_update.setMinimumWidth(120)
    if on_update is not None:
        btn_update.clicked.connect(on_update)
    lay.addWidget(btn_update)

    return bar
