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
from ..speech_model import read_speech_record

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


class SpeechIOService:
    """SpeechEditorManager 的 _io 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    def read_side_content(self, side: str) -> str:
        """从磁盘读一侧正文，**不触碰编辑器**。

        另一侧没有常驻编辑器（``edit_pro_speech`` / ``edit_con_speech`` 是同一个
        控件），AI 投喂与段落 diff 只能靠它拿到真实正文。文件缺失 / 非法时一律
        返回空串，绝不抛错打断调用方。
        """
        speech_file = self.get_speech_filename(side)
        if not speech_file or not os.path.isfile(speech_file):
            return ""
        data, status = read_speech_record(speech_file)
        if status in ("invalid", "error"):
            return ""
        return data.get("content", "") or ""

    def _load_speech_data(self, side: str):
        """从对应侧独立文件加载一辩稿数据到编辑框，同时加载自定义词汇索引。

        v6.9.0 起段落与结构树都不再落盘：段落由正文 ``# 标题`` 行实时派生，
        左栏大纲直接读编辑器，载入路径不再触碰结构树管理器。
        """
        speech_file = self.get_speech_filename(side)

        # 清空当前侧数据
        if side == "pro":
            self._host.custom_glossary_pro.clear()
            self._host.paragraphs_pro.clear()
        else:
            self._host.custom_glossary_con.clear()
            self._host.paragraphs_con.clear()

        if speech_file and os.path.isfile(speech_file):
            data, status = read_speech_record(speech_file)
            if status in ("invalid", "error"):
                label = self._host._side_label(side)
                self._host._mw._update_status(f"{label}一辩稿加载失败: 文件内容不是有效的一辩稿")
                self._host._editor.clear()
                self._host._content_by_side[side] = ""
                return
            if status == "text_fallback":
                label = self._host._side_label(side)
                self._host._mw._update_status(
                    f"{label}一辩稿不是合法 JSON，已按纯文本载入；保存后将重建为标准格式"
                )

            # 阻止 textChanged 触发
            content = data.get("content", "") or ""
            self._host._content_by_side[side] = content
            self._host._editor.blockSignals(True)
            with self._host._get_merger(side).suspend():
                self._host._editor.setPlainText(content)
            self._host._editor.blockSignals(False)

            # 加载自定义词汇索引
            custom_glossary = data.get("custom_glossary", {})
            if isinstance(custom_glossary, dict):
                if side == "pro":
                    self._host.custom_glossary_pro = custom_glossary
                else:
                    self._host.custom_glossary_con = custom_glossary

            # 加载段落数据：v2 起段落不落盘，一律由标题行实时解析
            self._host._editor.refresh_outline()
            self._host._on_outline_changed()

            # blockSignals 期间同时跳过了 textChanged / blockCountChanged，
            # 排版与左槽序号都得等文档布局完成后再补一次——否则首帧序号会整个
            # 画不出来（以前是靠合并器 500ms 后那次意外重写意外带出来的）。
            _editor = self._host._editor

            def _settle_after_load():
                _editor._relayout_blocks()
                _editor.refresh_outline()

            QTimer.singleShot(0, _settle_after_load)

            self._host._apply_glossary_highlights(self._host._editor)
            # 补回被 blockSignals 跳过的字数统计
            self._host._on_speech_count_update(side)
            # 旧数据迁移检测
            QTimer.singleShot(100, lambda s=side: self._host._maybe_migrate_glossary(s))
            return
        self._host._editor.clear()
        self._host._content_by_side[side] = ""

    def _on_save_speech(self, side: str, silent: bool = False):
        """保存指定侧一辩稿。

        Args:
            side: pro / con。
            silent: True 表示自动写盘（不弹成功弹窗、不刷重状态栏），
                仅用于「停笔 2s 自动保存」路径。
        """
        if not self._host._mw.current_debate_path:
            if not silent:
                CustomDialog.warning(self._host._mw, "提示", "当前没有关联的辩论文件")
            return

        speech_file = self.get_speech_filename(side)
        if not speech_file:
            return

        label = self._host._side_label(side)
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )

        # 读取旧记录：保存只更新业务字段，保留 framework 等未知字段，
        # 避免"先存框架、再存一辩稿"时把思维导图覆盖掉。
        existing, load_status = read_speech_record(speech_file)
        if load_status in ("invalid", "error"):
            self._host._mw._update_status(
                f"{label}一辩稿保存已取消：文件不是合法的一辩稿 JSON"
            )
            return

        # ── 段落只算不存（v2 契约：正文是唯一真相）──
        # 按 side 取正文：当前侧读编辑器（未保存的修改也要落盘），另一侧读缓存 /
        # 磁盘——直接读编辑器会把当前侧正文写进另一侧的文件里。
        content = self._host.side_content(side).strip()
        # 纯文本脏文件：若编辑器为空（未载入），保留原文，避免保存动作清空正文。
        if load_status == "text_fallback" and not content:
            content = (existing.get("content") or "").strip()
        if self._host._editor is not None and side == self._host._current_side:
            self._host._editor.refresh_outline()
            self._host._on_outline_changed()
        paragraphs = self._host.get_paragraphs(side)

        if load_status == "json":
            speech_data = dict(existing)
        elif load_status == "text_fallback":
            speech_data = ensure_speech_record({"content": existing.get("content", "")})
        else:
            speech_data = empty_speech_record()
        # v2：旧文件里的 paragraphs 是同一份正文的第二份副本，保存时清掉；
        # structure_tree / keywords 属于已下线的双真相链路，一并停写。
        for legacy_key in ("paragraphs", "structure_tree", "keywords"):
            speech_data.pop(legacy_key, None)
        speech_data.update({
            "schema_version": 2,
            "content": content,
            "custom_glossary": custom_glossary,
        })

        try:
            write_project_json(speech_file, speech_data)
            self._host._content_by_side[side] = content
            if not silent:
                # 刷新树控件
                project_path = self._host._mw._get_current_project_path()
                if project_path:
                    self._host._mw._build_tree_from_path(project_path)
                glossary_count = len(custom_glossary)
                para_count = len(paragraphs)
                self._host._mw._update_status(
                    f"{label}一辩稿已保存（{glossary_count} 条索引, "
                    f"{para_count} 个段落）: "
                    f"{os.path.basename(speech_file)}"
                )
                CustomDialog.information(
                    self._host._mw, "保存成功",
                    f"{label}一辩稿已保存\n"
                    f"自定义索引：{glossary_count} 条\n"
                    f"结构化段落：{para_count} 段"
                )
            if hasattr(self._host, "mark_saved"):
                self._host.mark_saved()
        except OSError as e:
            if not silent:
                CustomDialog.error(
                    self._host._mw, "保存失败",
                    f"无法保存{label}一辩稿:\n{str(e)}"
                )
            else:
                self._host._mw._update_status(f"自动保存失败: {e}")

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
            dict or None: {"content": str, "custom_glossary": dict}
        """
        side = self._host._current_side
        if side == "pro":
            if not self._host.edit_pro_speech:
                return None
            return {
                "content": self._host.edit_pro_speech.toPlainText(),
                "custom_glossary": self._host.custom_glossary_pro,
            }
        else:
            if not self._host.edit_con_speech:
                return None
            return {
                "content": self._host.edit_con_speech.toPlainText(),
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
                content = data.get("content", "") or ""
                self._host._content_by_side[side] = content
                self._host._editor.setPlainText(content)

    def load_stardebate_data(self, side: str, data: dict):
        """从 .stardebate 文件加载一辩稿数据到编辑器。

        Args:
            side: "pro" 或 "con"
            data: {"content": "", "custom_glossary": {...}}
        """
        self._host._content_by_side[side] = data.get("content", "") or ""
        if side == "pro":
            self._host.custom_glossary_pro = (
                data.get("custom_glossary", {})
                if isinstance(data.get("custom_glossary"), dict)
                else {}
            )
            if self._host.edit_pro_speech:
                self._host.edit_pro_speech.setPlainText(data.get("content", ""))
                self._host._apply_glossary_highlights(self._host.edit_pro_speech)
        else:
            self._host.custom_glossary_con = (
                data.get("custom_glossary", {})
                if isinstance(data.get("custom_glossary"), dict)
                else {}
            )
            if self._host.edit_con_speech:
                self._host.edit_con_speech.setPlainText(data.get("content", ""))
                self._host._apply_glossary_highlights(self._host.edit_con_speech)

        self._host._current_side = side
        self._host._centre_stack.setCurrentIndex(self._host.CENTRE_STACK_INDEX)
        self._host._mw._update_status(f"已加载{self._host._side_label(side)}一辩稿 [.stardebate]")
