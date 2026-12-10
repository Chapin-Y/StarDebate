# -*- coding: utf-8 -*-
"""KeywordService — 从 SpeechEditorManager 抽出的协作对象（纯搬迁，无行为改动）

状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；
通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。
"""

from typing import TYPE_CHECKING

import os
import json
from PyQt5.QtWidgets import QVBoxLayout, QLabel, QDialog, QLineEdit, QTextEdit, QDialogButtonBox
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from components.dialogs.popup_dialog import CustomDialog
from workers.platform.common.project_files import (
    empty_speech_record,
    ensure_speech_record,
    write_project_json,
)
from ..speech_editor_widget import KeywordCard, AddKeywordButton
from ..speech_model import read_speech_record

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


class KeywordService:
    """SpeechEditorManager 的 _keyword 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    def _add_keyword_dialog(self, side: str):
        """弹出添加关键词对话框"""
        label = self._host._side_label(side)
        dlg = QDialog(self._host._mw)
        dlg.setWindowTitle(f"添加关键词 - {label}一辩稿")
        dlg.setFixedSize(420, 320)
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        layout = QVBoxLayout(dlg)
        layout.setSpacing(10)

        lbl_word = QLabel("关键词名称 *")
        lbl_word.setFont(QFont("Microsoft YaHei", 10))
        edit_word = QLineEdit()
        edit_word.setObjectName("lineEdit")
        edit_word.setPlaceholderText("输入关键词，如：定义权、因果链...")
        edit_word.setFont(QFont("Microsoft YaHei", 11))

        lbl_note = QLabel("注释说明")
        lbl_note.setFont(QFont("Microsoft YaHei", 10))
        edit_note = QTextEdit()
        edit_note.setObjectName("textEdit")
        edit_note.setPlaceholderText("对该关键词的补充说明...")
        edit_note.setFont(QFont("Microsoft YaHei", 11))
        edit_note.setFixedHeight(80)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).clicked.connect(dlg.accept)
        btns.button(QDialogButtonBox.Cancel).clicked.connect(dlg.reject)

        layout.addWidget(lbl_word)
        layout.addWidget(edit_word)
        layout.addWidget(lbl_note)
        layout.addWidget(edit_note)
        layout.addWidget(btns)

        pg = self._host._mw.geometry()
        dlg.move(
            pg.x() + (pg.width() - 420) // 2,
            pg.y() + (pg.height() - 280) // 2,
        )

        if dlg.exec_() == QDialog.Accepted:
            word = edit_word.text().strip()
            if not word:
                CustomDialog.warning(self._host._mw, "提示", "关键词名称不能为空")
                return
            note = edit_note.toPlainText().strip()
            keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con
            keywords.insert(0, {"word": word, "note": note, "reference": ""})
            self._refresh_keyword_bar(side)
            self._save_keywords_to_file(side)
            self._host._mw._update_status(f"{label} 已添加关键词: {word}")

    def _delete_keyword(self, side: str, idx: int):
        """删除关键词"""
        keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con
        if idx < 0 or idx >= len(keywords):
            return
        word = keywords[idx]["word"]
        label = self._host._side_label(side)
        result = CustomDialog.question(
            self._host._mw,
            "确认删除",
            f"确定要删除关键词「{word}」吗？",
            buttons=[("否", "no"), ("是", "yes")])
        if result == "yes":
            del keywords[idx]
            self._refresh_keyword_bar(side)
            self._save_keywords_to_file(side)
            self._host._mw._update_status(f"{label} 已删除关键词: {word}")

    def _edit_keyword_dialog(self, side: str, idx: int):
        """弹出编辑关键词对话框"""
        keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con
        if idx < 0 or idx >= len(keywords):
            return
        kw = keywords[idx]
        label = self._host._side_label(side)

        dlg = QDialog(self._host._mw)
        dlg.setWindowTitle(f"编辑关键词 - {label}一辩稿")
        dlg.setFixedSize(420, 480)
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        layout = QVBoxLayout(dlg)
        layout.setSpacing(10)

        lbl_word = QLabel("关键词名称 *")
        lbl_word.setFont(QFont("Microsoft YaHei", 10))
        edit_word = QLineEdit(kw["word"])
        edit_word.setObjectName("lineEdit")
        edit_word.setFont(QFont("Microsoft YaHei", 11))

        lbl_note = QLabel("注释说明")
        lbl_note.setFont(QFont("Microsoft YaHei", 10))
        edit_note = QTextEdit()
        edit_note.setObjectName("textEdit")
        edit_note.setPlaceholderText("对该关键词的补充说明...")
        edit_note.setPlainText(kw.get("note", ""))
        edit_note.setFont(QFont("Microsoft YaHei", 11))
        edit_note.setFixedHeight(80)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).clicked.connect(dlg.accept)
        btns.button(QDialogButtonBox.Cancel).clicked.connect(dlg.reject)

        layout.addWidget(lbl_word)
        layout.addWidget(edit_word)
        layout.addWidget(lbl_note)
        layout.addWidget(edit_note)
        layout.addWidget(btns)

        pg = self._host._mw.geometry()
        dlg.move(
            pg.x() + (pg.width() - 420) // 2,
            pg.y() + (pg.height() - 280) // 2,
        )

        if dlg.exec_() == QDialog.Accepted:
            word = edit_word.text().strip()
            if not word:
                CustomDialog.warning(self._host._mw, "提示", "关键词名称不能为空")
                return
            kw["word"] = word
            kw["note"] = edit_note.toPlainText().strip()
            self._refresh_keyword_bar(side)
            self._save_keywords_to_file(side)
            self._host._mw._update_status(f"{label} 已更新关键词: {word}")

    def _refresh_keyword_bar(self, side: str):
        """重建关键词卡片栏"""
        flow = self._host._keyword_flow_pro if side == "pro" else self._host._keyword_flow_con
        keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con

        # 修复搬迁前已有的隐患：关键词栏 UI 已移除，`init_keyword_flows()` 在
        # ui_assembly 里是无参空操作，_keyword_flow_* 始终为 None；而
        # load_stardebate_data 会无条件调到此处，导入 .stardebate 即 AttributeError。
        # 与 init_keyword_flows 的“保留为向后兼容空操作”语义保持一致。
        if flow is None:
            return

        # 清空旧卡片
        while flow.count():
            item = flow.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # 重建卡片
        for idx, kw in enumerate(keywords):
            card = KeywordCard(kw["word"], kw.get("note", ""), side)
            card.clicked.connect(
                lambda i=idx, s=side: self._edit_keyword_dialog(s, i)
            )
            card.edit_requested.connect(
                lambda i=idx, s=side: self._edit_keyword_dialog(s, i)
            )
            card.delete_requested.connect(
                lambda i=idx, s=side: self._delete_keyword(s, i)
            )
            flow.addWidget(card)

        # 添加按钮
        btn_add = AddKeywordButton()
        btn_add.clicked.connect(lambda s=side: self._add_keyword_dialog(s))
        flow.addWidget(btn_add)

        # 更新滚动区高度
        bar = self._host._keyword_bar_pro if side == "pro" else self._host._keyword_bar_con
        container = bar.widget()
        if container:
            flow.invalidate()
            container.updateGeometry()
            viewport_w = bar.viewport().width()
            if viewport_w > 0:
                needed_h = (
                    flow.heightForWidth(viewport_w)
                    + flow.contentsMargins().top()
                    + flow.contentsMargins().bottom()
                    + 8
                )
            else:
                hint = container.sizeHint()
                needed_h = hint.height() + 8
            max_h = bar.maximumHeight()
            bar.setFixedHeight(min(max(needed_h, bar.minimumHeight()), max_h))

    def _save_keywords_to_file(self, side: str):
        """将关键词数据写入一辩稿 JSON 文件（仅更新 keywords 字段）"""
        if not self._host._mw.current_debate_path:
            self._host._mw._update_status("保存关键词失败：未关联辩论文件")
            return
        speech_file = self._host.get_speech_filename(side)
        if not speech_file:
            self._host._mw._update_status("保存关键词失败：无法生成文件路径")
            return
        data, status = read_speech_record(speech_file)
        label = self._host._side_label(side)
        if status in ("invalid", "error"):
            self._host._mw._update_status(
                f"{label}关键词保存已取消：一辩稿不是合法的 JSON 对象"
            )
            return
        if status == "json":
            record = dict(data)
        elif status == "text_fallback":
            # 纯文本脏文件：保留原文并按标准五字段重建，不能只写 keywords。
            record = ensure_speech_record({"content": data.get("content", "")})
        else:
            record = empty_speech_record()

        keywords = self._host.keywords_pro if side == "pro" else self._host.keywords_con
        record["keywords"] = keywords
        try:
            write_project_json(speech_file, record)
        except OSError as e:
            self._host._mw._update_status(f"保存关键词失败: {str(e)}")

    def init_keyword_flows(self, flow_pro=None, flow_con=None):
        """关键词卡片栏已从编辑器移除，此方法保留为向后兼容空操作"""
