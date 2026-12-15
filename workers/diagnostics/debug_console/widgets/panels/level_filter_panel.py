"""日志级别筛选面板（锚定下拉）— LevelFilterPanel（改版）

对齐 UI 改版设计稿（状态 07 级别筛选弹层）：
    宽 284；标题「日志级别」+ 右侧「可多选」
    全部级别（复选 + 计数）
    分隔线
    DEBUG / INFO / WARN / ERROR 四行（复选 + 级别徽章 + 计数）
    底部：重置（幽灵按钮） / 应用（主按钮）

选中结果通过 levels_changed(list[str]) 发出：空列表 = 全部级别。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox, QWidget, QFrame,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ..debug_ui_kit import AnchorPanel, LevelBadge, panel_header, panel_footer

_LEVELS = ["DEBUG", "INFO", "WARN", "ERROR"]


class LevelFilterPanel(AnchorPanel):
    """级别筛选面板（多选）。"""

    levels_changed = pyqtSignal(list)   # 选中级别列表；空列表=全部
    level_selected = pyqtSignal(int)    # 兼容旧接口（单选语义）

    def __init__(self, parent=None):
        super().__init__(parent, width=284)
        self._counts: dict = {}
        self._counts_raw: dict = {}
        self._checks: dict[str, QCheckBox] = {}
        self._badges: list[LevelBadge] = []
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(panel_header("日志级别", "可多选"))

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(6, 6, 6, 6)
        bl.setSpacing(2)

        all_row = QWidget()
        all_row.setObjectName("debugCheckRow")
        arl = QHBoxLayout(all_row)
        arl.setContentsMargins(10, 0, 10, 0)
        arl.setSpacing(9)
        self._check_all = QCheckBox("全部级别")
        self._check_all.setObjectName("debugCheckBox")
        self._check_all.setChecked(True)
        self._check_all.setCursor(Qt.PointingHandCursor)
        self._check_all.toggled.connect(self._on_all_toggled)
        arl.addWidget(self._check_all, 1)
        self._count_all = QLabel("0")
        self._count_all.setObjectName("debugLvlCount")
        self._count_all.setFont(QFont("Consolas", 10))
        arl.addWidget(self._count_all)
        all_row.setFixedHeight(38)
        bl.addWidget(all_row)

        sep = QFrame()
        sep.setObjectName("debugMenuSep")
        sep.setFixedHeight(1)
        bl.addSpacing(4)
        bl.addWidget(sep)
        bl.addSpacing(4)

        for lvl in _LEVELS:
            row = QWidget()
            row.setObjectName("debugCheckRow")
            row.setFixedHeight(38)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 0, 10, 0)
            rl.setSpacing(9)
            chk = QCheckBox()
            chk.setObjectName("debugCheckBox")
            chk.setChecked(True)
            chk.setCursor(Qt.PointingHandCursor)
            chk.setFixedWidth(18)
            chk.toggled.connect(self._on_item_toggled)
            self._checks[lvl] = chk
            rl.addWidget(chk)
            badge = LevelBadge(lvl)
            self._badges.append(badge)
            rl.addWidget(badge)
            rl.addStretch()
            cnt = QLabel("0")
            cnt.setObjectName("debugLvlCount")
            cnt.setFont(QFont("Consolas", 10))
            cnt.setFixedWidth(28)
            cnt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            rl.addWidget(cnt)
            self._counts[lvl] = cnt
            bl.addWidget(row)
        lay.addWidget(body)

        btn_reset = QPushButton("重置")
        btn_reset.setObjectName("debugSubtleBtn")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.setFixedHeight(30)
        btn_reset.clicked.connect(self._on_reset)
        btn_apply = QPushButton("应用")
        btn_apply.setObjectName("debugPrimaryBtn")
        btn_apply.setCursor(Qt.PointingHandCursor)
        btn_apply.setFixedHeight(30)
        btn_apply.clicked.connect(self._on_apply)
        lay.addWidget(panel_footer(btn_reset, btn_apply))

    # ── 数据 ──────────────────────────────────────────────

    def set_counts(self, counts: dict, active_levels=None):
        """counts: {0: 全部数, 1: DEBUG 数, ...}；active_levels: set/None(全部)。"""
        self._counts_raw = dict(counts or {})
        self._count_all.setText(str(self._counts_raw.get(0, 0)))
        for i, lvl in enumerate(_LEVELS, 1):
            self._counts[lvl].setText(str(self._counts_raw.get(i, 0)))
        active = set(active_levels or [])
        all_on = (not active) or active == set(_LEVELS)
        self._check_all.blockSignals(True)
        self._check_all.setChecked(all_on)
        self._check_all.blockSignals(False)
        for lvl, chk in self._checks.items():
            chk.blockSignals(True)
            chk.setChecked(all_on or lvl in active)
            chk.blockSignals(False)

    def _on_all_toggled(self, checked: bool):
        for chk in self._checks.values():
            chk.blockSignals(True)
            chk.setChecked(checked)
            chk.blockSignals(False)

    def _on_item_toggled(self, _checked: bool):
        all_on = all(c.isChecked() for c in self._checks.values())
        self._check_all.blockSignals(True)
        self._check_all.setChecked(all_on)
        self._check_all.blockSignals(False)

    def _selected_levels(self) -> list[str]:
        if self._check_all.isChecked() and all(
                c.isChecked() for c in self._checks.values()):
            return []
        return [lvl for lvl in _LEVELS if self._checks[lvl].isChecked()]

    def refresh_theme(self):
        for badge in self._badges:
            badge.set_level(badge._level)

    def _on_reset(self):
        self._check_all.setChecked(True)
        self._on_all_toggled(True)

    def _on_apply(self):
        levels = self._selected_levels()
        self.hide()
        self.levels_changed.emit(levels)
        if not levels:
            self.level_selected.emit(0)
        elif len(levels) == 1:
            self.level_selected.emit(_LEVELS.index(levels[0]) + 1)
        else:
            self.level_selected.emit(-1)
