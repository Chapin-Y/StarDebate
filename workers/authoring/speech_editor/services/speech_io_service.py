# -*- coding: utf-8 -*-
"""SpeechIOService — 从 SpeechEditorManager 抽出的协作对象（纯搬迁，无行为改动）

状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；
通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。
"""

from typing import TYPE_CHECKING

import os
import json
from PyQt5.QtCore import QTimer
from components.dialogs.popup_dialog import CustomDialog
from workers.platform.common.project_files import (
    derive_debate_root,
    empty_speech_record,
    ensure_speech_record,
    is_derived_file,
    speech_path,
    write_project_json,
)
from ..paragraph_manager import split_content_to_paragraphs
from ..speech_model import read_speech_record

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


class SpeechIOService:
    """SpeechEditorManager 的 _io 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    def _load_speech_data(self, side: str):
        """从对应侧独立文件加载一辩稿数据到编辑框，同时加载自定义词汇索引和结构树"""
        speech_file = self.get_speech_filename(side)

        # 清空当前侧数据
        if side == "pro":
            self._host.custom_glossary_pro.clear()
            self._host.keywords_pro.clear()
            self._host.paragraphs_pro.clear()
        else:
            self._host.custom_glossary_con.clear()
            self._host.keywords_con.clear()
            self._host.paragraphs_con.clear()

        # 加载结构树数据
        self._host._mw._structure_mgr.load_data(side)
        if self._host._mw._structure_mgr.current_side == side:
            self._host._mw._structure_mgr._refresh_tree(side)

        if speech_file and os.path.isfile(speech_file):
            data, status = read_speech_record(speech_file)
            if status in ("invalid", "error"):
                label = self._host._side_label(side)
                self._host._mw._update_status(f"{label}一辩稿加载失败: 文件内容不是有效的一辩稿")
                self._host._editor.clear()
                return
            if status == "text_fallback":
                label = self._host._side_label(side)
                self._host._mw._update_status(
                    f"{label}一辩稿不是合法 JSON，已按纯文本载入；保存后将重建为标准格式"
                )

            # 阻止 textChanged 触发
            self._host._editor.blockSignals(True)
            with self._host._get_merger(side).suspend():
                self._host._editor.setPlainText(data.get("content", ""))
            self._host._editor.blockSignals(False)

            # 加载自定义词汇索引
            custom_glossary = data.get("custom_glossary", {})
            if isinstance(custom_glossary, dict):
                if side == "pro":
                    self._host.custom_glossary_pro = custom_glossary
                else:
                    self._host.custom_glossary_con = custom_glossary

            # 加载关键词卡片数据（仅供存储，UI已移除）
            kws = data.get("keywords", [])
            if isinstance(kws, list):
                if side == "pro":
                    self._host.keywords_pro = kws
                else:
                    self._host.keywords_con = kws

            # 加载段落数据
            loaded_paras = data.get("paragraphs", [])
            if isinstance(loaded_paras, list) and loaded_paras:
                if side == "pro":
                    self._host.paragraphs_pro = loaded_paras
                else:
                    self._host.paragraphs_con = loaded_paras
            else:
                content = self._host._editor.toPlainText().strip()
                leaf_slugs = self._host._mw._structure_mgr.get_leaf_slugs(side)
                auto_paras = split_content_to_paragraphs(content, leaf_slugs)
                if side == "pro":
                    self._host.paragraphs_pro = auto_paras
                else:
                    self._host.paragraphs_con = auto_paras

            self._host._apply_glossary_highlights(self._host._editor)
            # 补回被 blockSignals 跳过的字数统计
            self._host._on_speech_count_update(side)
            # 旧数据迁移检测
            QTimer.singleShot(100, lambda s=side: self._host._maybe_migrate_glossary(s))
            return
        self._host._editor.clear()

    def _on_save_speech(self, side: str):
        """保存指定侧一辩稿（含自定义词汇索引和结构树）"""
        if not self._host._mw.current_debate_path:
            CustomDialog.warning(self._host._mw, "提示", "当前没有关联的辩论文件")
            return

        speech_file = self.get_speech_filename(side)
        if not speech_file:
            return

        label = self._host._side_label(side)
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        structure_data = self._host._mw._structure_mgr._get_data(side)
        keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con

        # 读取旧记录：保存只更新五个业务字段，保留 framework 等未知字段，
        # 避免"先存框架、再存一辩稿"时把思维导图覆盖掉。
        existing, load_status = read_speech_record(speech_file)
        if load_status in ("invalid", "error"):
            self._host._mw._update_status(
                f"{label}一辩稿保存已取消：文件不是合法的一辩稿 JSON"
            )
            return

        # ── 自动生成/更新 paragraphs ──
        content = self._host._editor.toPlainText().strip() if self._host._editor else ""
        # 纯文本脏文件：若编辑器为空（未载入），保留原文，避免保存动作清空正文。
        if load_status == "text_fallback" and not content:
            content = (existing.get("content") or "").strip()
        leaf_slugs = self._host._mw._structure_mgr.get_leaf_slugs(side)
        paragraphs = split_content_to_paragraphs(content, leaf_slugs)
        if side == "pro":
            self._host.paragraphs_pro = paragraphs
        else:
            self._host.paragraphs_con = paragraphs

        if load_status == "json":
            speech_data = dict(existing)
        elif load_status == "text_fallback":
            speech_data = ensure_speech_record({"content": existing.get("content", "")})
        else:
            speech_data = empty_speech_record()
        speech_data.update({
            "content": content,
            "paragraphs": paragraphs,
            "custom_glossary": custom_glossary,
            "structure_tree": structure_data,
            "keywords": keywords,
        })

        try:
            write_project_json(speech_file, speech_data)
            # 刷新树控件
            project_path = self._host._mw._get_current_project_path()
            if project_path:
                self._host._mw._build_tree_from_path(project_path)
            glossary_count = len(custom_glossary)
            struct_count = len(structure_data)
            kw_count = len(keywords)
            para_count = len(paragraphs)
            self._host._mw._update_status(
                f"{label}一辩稿已保存（{glossary_count} 条索引, "
                f"{struct_count} 个章节, {kw_count} 个关键词, "
                f"{para_count} 个段落）: "
                f"{os.path.basename(speech_file)}"
            )
            CustomDialog.information(
                self._host._mw, "保存成功",
                f"{label}一辩稿已保存\n"
                f"自定义索引：{glossary_count} 条\n"
                f"结构树章节：{struct_count} 个\n"
                f"关键词卡片：{kw_count} 个\n"
                f"结构化段落：{para_count} 段"
            )
        except OSError as e:
            CustomDialog.error(
                self._host._mw, "保存失败",
                f"无法保存{label}一辩稿:\n{str(e)}"
            )

    def derive_debate_path(self, speech_file: str, suffix: str | None = None):
        """从一辩稿文件路径反推真实辩论主文件并缓存到 mw。

        ``suffix`` 仅为兼容旧调用保留；真实规则由
        ``workers.platform.common.project_files`` 统一处理，避免"先点击
        附属文件、再把附属文件当主文件"造成双重后缀。
        """
        root, changed = derive_debate_root(speech_file)
        if not root:
            return
        # 防御：输入明明是附属文件、归一化后却仍指向自己，说明规则未命中。
        # 宁可保持现状，也不要把附属文件写成新的主文件。
        if not changed and is_derived_file(speech_file):
            return
        self._host._mw.current_debate_path = root
        if os.path.isfile(root):
            try:
                with open(root, "r", encoding="utf-8") as f:
                    self._host._mw.current_debate_data = json.load(f)
            except (json.JSONDecodeError, OSError):
                self._host._mw.current_debate_data = None
        else:
            self._host._mw.current_debate_data = None

    def get_current_data(self) -> dict | None:
        """获取当前活跃侧的编辑器数据，用于保存到 .stardebate。

        Returns:
            dict or None: {"content": str, "keywords": list, "custom_glossary": dict}
        """
        side = self._host._current_side
        if side == "pro":
            if not self._host.edit_pro_speech:
                return None
            return {
                "content": self._host.edit_pro_speech.toPlainText(),
                "keywords": self._host.keywords_pro,
                "custom_glossary": self._host.custom_glossary_pro,
            }
        else:
            if not self._host.edit_con_speech:
                return None
            return {
                "content": self._host.edit_con_speech.toPlainText(),
                "keywords": self._host.keywords_con,
                "custom_glossary": self._host.custom_glossary_con,
            }

    def get_speech_filename(self, side: str) -> str | None:
        """根据当前辩论文件路径，生成正方/反方独立的一辩稿文件名"""
        return speech_path(self._host._mw.current_debate_path, side)

    def import_speech_writer_text(self, text: str, side: str):
        """将 AI 写稿文本导入到对应立场的一辩稿编辑器"""
        if not self._host._editor:
            CustomDialog.warning(self._host._mw, "提示", "编辑器尚未初始化")
            return

        current = self._host._editor.toPlainText().strip()
        label = "正方" if side == "pro" else "反方"

        if current:
            result = CustomDialog.question(
                self._host._mw, "确认导入",
                f"{label}一辩稿已有内容，是否替换？\n选择「否」将在末尾追加。",
                buttons=[("取消", "cancel"), ("否", "no"), ("是", "yes")])
            if result == "cancel":
                return
            elif result == "yes":
                self._host._editor.setPlainText(text)
            else:
                self._host._editor.setPlainText(current + "\n\n" + text)
        else:
            self._host._editor.setPlainText(text)

        # 自动切到该立场
        self._host._switch_side(side)
        self._host._centre_stack.setCurrentIndex(self._host.CENTRE_STACK_INDEX)
        self._host._mw._update_status(f"已将AI写稿内容导入{label}一辩稿")

    def load_speech_from_file(self, side: str):
        """从文件加载一辩稿（供质询/接质等场景使用）"""
        if not self._host._mw.current_debate_path or not self._host._editor:
            return
        speech_file = speech_path(self._host._mw.current_debate_path, side)
        if speech_file and os.path.isfile(speech_file):
            data, status = read_speech_record(speech_file)
            if status == "text_fallback":
                self._host._mw._update_status("一辩稿不是合法 JSON，已按纯文本载入")
            if status in ("json", "text_fallback"):
                self._host._editor.setPlainText(data.get("content", ""))

    def load_stardebate_data(self, side: str, data: dict):
        """从 .stardebate 文件加载一辩稿数据到编辑器。

        Args:
            side: "pro" 或 "con"
            data: {"content": "", "keywords": [...], "custom_glossary": {...}
        """
        if side == "pro":
            self._host.keywords_pro = data.get("keywords", []) if isinstance(data.get("keywords"), list) else []
            self._host.custom_glossary_pro = (
                data.get("custom_glossary", {})
                if isinstance(data.get("custom_glossary"), dict)
                else {}
            )
            if self._host.edit_pro_speech:
                self._host.edit_pro_speech.setPlainText(data.get("content", ""))
                self._host._apply_glossary_highlights(self._host.edit_pro_speech)
            self._host._refresh_keyword_bar("pro")
            if self._host.speech_tabs:
                self._host.speech_tabs.setCurrentIndex(0)
        else:
            self._host.keywords_con = data.get("keywords", []) if isinstance(data.get("keywords"), list) else []
            self._host.custom_glossary_con = (
                data.get("custom_glossary", {})
                if isinstance(data.get("custom_glossary"), dict)
                else {}
            )
            if self._host.edit_con_speech:
                self._host.edit_con_speech.setPlainText(data.get("content", ""))
                self._host._apply_glossary_highlights(self._host.edit_con_speech)
            self._host._refresh_keyword_bar("con")
            if self._host.speech_tabs:
                self._host.speech_tabs.setCurrentIndex(1)

        self._host._current_side = side
        self._host._centre_stack.setCurrentIndex(self._host.CENTRE_STACK_INDEX)
        self._host._mw._update_status(f"已加载{self._host._side_label(side)}一辩稿 [.stardebate]")
