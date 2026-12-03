# -*- coding: utf-8 -*-
"""兼容属性 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

from PyQt5.QtWidgets import QPushButton
from PyQt5.QtWidgets import QSplitter
from PyQt5.QtGui import QFontMetrics


class PanelVisibilityMixin:
    """既有属性名的兼容 property（_xxx_visible / _xxx_cards）与
导航/面板禁用、按钮自适应宽度等工具方法。"""

    @property
    def _speech_writer_visible(self) -> bool:
        return self._speech_writer_mgr.visible

    @_speech_writer_visible.setter
    def _speech_writer_visible(self, value: bool):
        self._speech_writer_mgr._visible = value

    @property
    def _speech_writer_cards_scroll(self):
        return self._speech_writer_mgr.cards_scroll

    @property
    def _speech_writer_cards(self) -> list:
        return self._speech_writer_mgr.cards

    @property
    def _ai_expand_visible(self) -> bool:
        return self._ai_expand_mgr.visible

    @_ai_expand_visible.setter
    def _ai_expand_visible(self, value: bool):
        self._ai_expand_mgr.visible = value

    @property
    def _ai_expand_cards(self) -> list:
        return self._ai_expand_mgr.cards

    @property
    def _notes_visible(self) -> bool:
        return self._notes_mgr.visible

    @_notes_visible.setter
    def _notes_visible(self, value: bool):
        self._notes_mgr._visible = value

    @property
    def _training_visible(self):
        return self._train_mgr._visible

    @_training_visible.setter
    def _training_visible(self, value):
        self._train_mgr._visible = value

    def _auto_size_button(self, btn: QPushButton, text: str, height: int,
                          padding_h: int = 24, min_width: int = 40):
        """根据文字实际宽度自动设置按钮最小宽度"""
        fm = QFontMetrics(btn.font())
        text_width = fm.horizontalAdvance(text)
        btn.setFixedHeight(height)
        btn.setMinimumWidth(max(min_width, text_width + padding_h))

    def _set_nav_disabled_state(self, disabled: bool):
        """设置全部导航按钮的禁用状态"""
        self._nav_mgr.set_all_disabled(disabled)
        self._top_nav_mgr.set_all_disabled(disabled)

    def _set_left_panel_disabled(self, disabled: bool):
        """设置左侧面板的禁用状态"""
        self._tree_panel.setEnabled(not disabled)
        self._structure_mgr.set_panel_disabled(disabled)
        if disabled:
            self._tree_panel.setStyleSheet(
                "#treePanel { background-color: #1a1a28; }"
                "QTreeWidget { background-color: #181825; color: #585b70; }"
            )
        else:
            self._tree_panel.setStyleSheet("")
            self.style().unpolish(self._tree_panel)
            self.style().polish(self._tree_panel)
            hsplitter = self.findChild(QSplitter)
            if hsplitter:
                left_vsplit = hsplitter.widget(0)
                if left_vsplit:
                    left_vsplit.setVisible(True)
