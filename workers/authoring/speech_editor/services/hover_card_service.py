# -*- coding: utf-8 -*-
"""HoverCardService — 从 SpeechEditorManager 抽出的协作对象（纯搬迁，无行为改动）

状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；
通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。
"""

from typing import TYPE_CHECKING

import os
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QTextCursor
from ..speech_editor_widget import SpeechEditor
from ..hover_card import HoverCard

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


class HoverCardService:
    """SpeechEditorManager 的 _hover 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    def _get_or_create_hover_card(self) -> HoverCard:
        """获取或创建 HoverCard 实例"""
        if self._host._hover_card is None:
            self._host._hover_card = HoverCard(self._host._mw)
            self._host._hover_card.open_source_requested.connect(
                self._host._on_hover_card_open_source
            )
        return self._host._hover_card

    def _on_hide_hover_requested(self):
        """隐藏悬浮卡片"""
        if self._host._hover_card:
            self._host._hover_card.schedule_hide()

    def _on_hover_card_open_source(self, source: dict):
        """悬浮卡片上点击"打开"按钮"""
        self._host._open_source_preview(source)

    def _on_hover_requested(self, term: str, start_pos: int,
                            end_pos: int):
        """悬浮卡片请求显示（由 SpeechEditor.hover_requested 信号触发）"""
        side = self._host._current_side

        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )

        entry = custom_glossary.get(term)
        if not entry:
            self._on_hide_hover_requested()
            return

        # 兼容旧格式
        if isinstance(entry, str):
            explanation = entry
            sources = []
        else:
            explanation = entry.get("explanation", "")
            sources_raw = entry.get("sources", [])

            # 检查来源是否仍有效
            sources = []
            for s in sources_raw:
                src_type = s.get("type", "")
                deleted = False
                if src_type == "material":
                    fp = s.get("file_path", "")
                    if not os.path.isfile(fp):
                        deleted = True
                elif src_type == "note":
                    note_id = s.get("note_id", -1)
                    try:
                        notes = self._host._mw._notes_mgr.notes_data
                        exists = any(n.get("id") == note_id for n in notes)
                        if not exists:
                            deleted = True
                    except Exception:
                        pass
                elif src_type == "speech":
                    fp = s.get("file_path", "")
                    if not os.path.isfile(fp):
                        deleted = True
                info = dict(s)
                if deleted:
                    info["deleted"] = True
                sources.append(info)

        word_screen_rect = self._calc_word_screen_rect(self._host._editor, start_pos, end_pos)

        card = self._get_or_create_hover_card()
        card.load_data(term, explanation, sources)
        card.show_at(word_screen_rect)

    def refresh_hover_card_theme(self):
        """主题切换时刷新 HoverCard 的颜色（由 AppConfigManager 调用）"""
        if self._host._hover_card is not None:
            self._host._hover_card.refresh_theme_colors()

    @staticmethod
    def _calc_word_screen_rect(editor, start_pos: int, end_pos: int) -> QRect:
        """计算高亮词在屏幕上的矩形区域

        通过 QTextCursor 定位到词的起止位置，获取 viewport 坐标，
        再通过 mapToGlobal 转换为全局屏幕坐标。
        """
        cursor = QTextCursor(editor.document())
        cursor.setPosition(start_pos)
        start_rect = editor.cursorRect(cursor)
        cursor.setPosition(end_pos)
        end_rect = editor.cursorRect(cursor)

        # 词的矩形：从 start 左上角 到 end 右下角
        vp_rect = QRect(
            start_rect.left(),
            start_rect.top(),
            end_rect.right() - start_rect.left(),
            max(start_rect.height(), end_rect.height())
        )

        # viewport 坐标 → 全局屏幕坐标
        global_tl = editor.viewport().mapToGlobal(vp_rect.topLeft())
        return QRect(global_tl, vp_rect.size())
