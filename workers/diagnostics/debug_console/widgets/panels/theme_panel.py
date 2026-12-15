"""主题与外观面板（锚定下拉）— ThemePanel

参考设计稿 16：
    主题单选卡片（notion_dark / notion_light / light）
    日志字号
    界面密度
    强调色圆点
"""

from __future__ import annotations

import json
import os

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from components.resources.res_path import get_resource_root
from ..debug_ui_kit import AnchorPanel, muted_label, hline, StatusDot, panel_header


class ThemePanel(AnchorPanel):
    """主题外观面板。"""

    theme_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent, width=320)
        self._current = ""
        self._setup()
        self.refresh()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(panel_header("主题与外观", "跟随当前主题"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(10)

        body_lay.addWidget(muted_label("主题"))
        self._cards_box = QVBoxLayout()
        self._cards_box.setSpacing(6)
        body_lay.addLayout(self._cards_box)

        body_lay.addWidget(hline())
        body_lay.addWidget(muted_label("日志字号"))
        self._font_lbl = muted_label("10", mono=True)
        body_lay.addWidget(self._font_lbl)

        body_lay.addWidget(muted_label("界面密度"))
        self._density_lbl = muted_label("标准", mono=True)
        body_lay.addWidget(self._density_lbl)

        body_lay.addWidget(hline())
        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        color_row.addWidget(muted_label("强调色"))
        color_row.addStretch()
        for key in ("accent_blue", "accent_green", "accent_yellow", "accent_red"):
            color_row.addWidget(StatusDot(key, 10))
        body_lay.addLayout(color_row)
        self._accent_card = None
        lay.addWidget(body)

    def refresh(self):
        while self._cards_box.count():
            it = self._cards_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        themes_dir = os.path.join(get_resource_root(), "style", "themes")
        if not os.path.isdir(themes_dir):
            return
        for d in sorted(os.listdir(themes_dir)):
            tp = os.path.join(themes_dir, d, "theme.json")
            if not os.path.isfile(tp):
                continue
            try:
                with open(tp, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                name = meta.get("name", d)
                ttype = meta.get("type", "")
            except Exception:
                name, ttype = d, ""
            from ..debug_ui_kit import icon as svg_icon
            btn = QPushButton(f"{name}   ({d})")
            btn.setObjectName("debugThemeCard")
            btn.setIcon(svg_icon("appearance.svg", 16, "subtext"))
            btn.setCheckable(True)
            btn.setChecked(d == self._current)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(34)
            btn.clicked.connect(lambda _=False, dn=d: self.theme_selected.emit(dn))
            self._cards_box.addWidget(btn)

    def set_current(self, name: str):
        self._current = name
        self.refresh()
