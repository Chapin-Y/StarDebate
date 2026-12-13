# -*- coding: utf-8 -*-
"""SideSwitchService — 从 SpeechEditorManager 抽出的协作对象（纯搬迁，无行为改动）

状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；
通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。
"""

from typing import TYPE_CHECKING

from components.dialogs.popup_dialog import CustomDialog

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


class SideSwitchService:
    """SpeechEditorManager 的 _side_switch 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    @property
    def current_side(self) -> str:
        """获取当前编辑的 side（只读代理到 host.model）"""
        return self._host.model.current_side

    def _on_speech_count_update(self, side: str):
        """刷新标题行右侧的 HUD（本节 / 全文 / 口播时长）。"""
        host = self._host
        if getattr(host, "_editor", None) is None:
            return
        if hasattr(host, "_update_hud"):
            host._update_hud()
            return
        if host._lbl_word:
            count = len(host._editor.toPlainText())
            host._lbl_word.setText(f"{count} 字")

    def _save_current_and_switch(self, new_side: str):
        """根据设置决定自动保存或弹窗询问，然后切换立场"""
        # 判断是否有改动
        full_cfg = getattr(self._host._mw, '_app_cfg', None)
        auto_save = True
        if full_cfg:
            try:
                cfg = full_cfg.load_full_config()
                auto_save = cfg.get("auto_save_on_switch", True)
            except Exception:
                auto_save = True

        if auto_save:
            self._host._on_save_speech(self._host._current_side)
            self._host._load_speech_data(new_side)
            self._switch_side(new_side)
        else:
            result = CustomDialog.question(
                self._host._mw,
                "保存更改",
                f"当前{self._host._side_label(self._host._current_side)}一辩稿尚未保存，是否保存？",
                buttons=[("不保存", "no"), ("取消", "cancel"), ("保存", "yes")],
            )
            if result == "cancel":
                return
            if result == "yes":
                self._host._on_save_speech(self._host._current_side)
            self._host._load_speech_data(new_side)
            self._switch_side(new_side)

    def _switch_side(self, new_side: str):
        """切换到指定立场，更新编辑器数据和所有 UI。"""
        self._host._current_side = new_side

        # 立场标题 + 色点（不再用 emoji 当作功能图标）
        label_text = self._host._side_label(new_side)
        if self._host._lbl_side:
            self._host._lbl_side.setText(f"{label_text}一辩稿")
        dot = getattr(self._host, "_side_dot", None)
        if dot is not None:
            dot.setProperty("side", new_side)
            dot.style().unpolish(dot)
            dot.style().polish(dot)

        # 更新按钮连接的 side
        if self._host._btn_save:
            self._host._btn_save.clicked.disconnect()
            self._host._btn_save.clicked.connect(lambda: self._host._on_save_speech(new_side))
        if self._host._btn_view:
            self._host._btn_view.clicked.disconnect()
            self._host._btn_view.clicked.connect(lambda: self._host._mw._analysis_mgr.view_analysis(new_side))
        if self._host._btn_ai:
            self._host._btn_ai.clicked.disconnect()
            self._host._btn_ai.clicked.connect(lambda: self._host._mw._analysis_mgr.start_analysis(new_side))

        # 更新词汇索引
        self._host._apply_glossary_highlights(self._host._editor)
        self._on_speech_count_update(new_side)

    def get_current_side(self) -> str:
        """获取当前活跃的 side ("pro" 或 "con")。"""
        return self._host._current_side
