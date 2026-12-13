# -*- coding: utf-8 -*-
"""GlossaryService — 从 SpeechEditorManager 抽出的协作对象（纯搬迁，无行为改动）

状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；
通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。
"""

from typing import TYPE_CHECKING

from components.theme.theme_colors import tc
import os
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QDialog, QTextEdit, QListWidget, QListWidgetItem, QFrame
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QTextCharFormat, QColor, QTextCursor
from components.dialogs.popup_dialog import CustomDialog
from components.widgets.star_button import StarButton
from components.graphics.svg_renderer import SvgRenderer
from components.widgets.title_bar import TitleBar
from components.resources.res_path import get_resource_path
from ..speech_editor_widget import SpeechEditor
from ..bind_source_dialog import BindSourceDialog

if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import
    from ..speech_editor_manager import SpeechEditorManager as _HostCls


def source_key(source: dict):
    """来源去重键：同类型 + 同一标识即视为同一条来源。

    合并新增与解除绑定必须用同一口径，否则会出现“解除了但下次又算作新来源”
    或“重复绑定”的错位。类型未知时返回 None，由调用方跳过。
    """
    if not isinstance(source, dict):
        return None
    src_type = source.get("type")
    if src_type == "material":
        return ("material", source.get("file_path", ""))
    if src_type == "note":
        return ("note", str(source.get("note_id", "")))
    if src_type == "speech":
        return ("speech", source.get("file_path", ""))
    return None


def merge_sources(existing: list, added: list, removed: list) -> tuple[list, int]:
    """按 source_key 口径合并“新增”与“解除”，返回 (新列表, 实际解除条数)。

    纯函数，不碰 UI 与持久化，使“解绑后到底写了什么”可被单测直接断言。
    先解除再新增：同一轮里先解后重绑（用户改主意）不会产生重复项。
    """
    current = [s for s in (existing or []) if isinstance(s, dict)]

    removed_count = 0
    if removed:
        removed_keys = {
            key for key in (source_key(s) for s in removed) if key is not None
        }
        kept = [s for s in current if source_key(s) not in removed_keys]
        removed_count = len(current) - len(kept)
        current = kept

    keys = {key for key in (source_key(s) for s in current) if key is not None}
    for source in added or []:
        key = source_key(source)
        if key is None or key in keys:
            continue
        current.append(source)
        keys.add(key)
    return current, removed_count


class GlossaryService:
    """SpeechEditorManager 的 _glossary 职责簇。"""

    def __init__(self, host: "_HostCls"):
        self._host = host

    def _add_custom_glossary(self, word: str, side: str):
        """弹出对话框添加自定义词汇解释"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        # 修复搬迁前已有的隐患：本方法内 `edit` 从未绑定，命中确认分支即 NameError；
        # 按 _delete/_edit/_manage 三个兄弟方法的同一写法补齐。
        edit = self._host.edit_pro_speech if side == "pro" else self._host.edit_con_speech

        dialog = QDialog(self._host._mw)
        dialog.setWindowTitle(f"添加自定义索引 - 「{word}」")
        dialog.setFixedSize(440, 330)
        dialog.setWindowFlags(
            Qt.FramelessWindowHint |
            (dialog.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        )
        dialog.setAttribute(Qt.WA_TranslucentBackground)
        pg = self._host._mw.geometry()
        dialog.move(
            pg.x() + (pg.width() - 440) // 2,
            pg.y() + (pg.height() - 300) // 2,
        )

        # 外层圆角容器
        container = QFrame(dialog)
        container.setObjectName("addGlossaryContainer")
        container.setStyleSheet(f"""
            #addGlossaryContainer {{
                background-color: {tc("base")};
                border: 1px solid {tc("border")};
                border-radius: 10px;
            }}
        """)

        main_layout = QVBoxLayout(dialog)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # ── 使用 components.widgets.title_bar.TitleBar ──
        title_bar = TitleBar(dialog, title="添加自定义索引", icon="")
        title_bar._min_btn.setVisible(False)
        title_bar._max_btn.setVisible(False)
        _icon_pix = SvgRenderer.render(get_resource_path("icon/index/index.svg"), 18, mode="mono",
                                        color=tc("accent_blue"))
        if _icon_pix and not _icon_pix.isNull():
            title_bar._icon_label.setPixmap(_icon_pix)
            title_bar._icon_label.setFixedSize(24, 24)
        title_bar.setStyleSheet(f"""
            TitleBar {{
                background-color: {tc("surface")};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
        """)
        # 关闭 → reject
        title_bar._close_btn.clicked.disconnect()
        title_bar._close_btn.clicked.connect(dialog.reject)
        layout.addWidget(title_bar)

        # 内容区域
        content_widget = QWidget()
        content_widget.setObjectName("addGlossaryContent")
        content_widget.setStyleSheet("border: none; background: transparent;")
        content_layout = QVBoxLayout(content_widget)
        content_layout.setSpacing(12)
        content_layout.setContentsMargins(20, 8, 20, 16)

        lbl_word = QLabel(f"词语：{word}")
        lbl_word.setFont(QFont("Microsoft YaHei", 12, QFont.Bold))

        lbl_hint = QLabel("请输入该词语在辩论语境中的解释：")
        lbl_hint.setFont(QFont("Microsoft YaHei", 10))

        text_edit = QTextEdit()
        text_edit.setObjectName("textEdit")
        text_edit.setPlaceholderText("在此输入自定义解释（将作为悬浮提示显示）...")
        text_edit.setFont(QFont("Microsoft YaHei", 11))
        text_edit.setMinimumHeight(100)

        btn_row = QHBoxLayout()
        btn_cancel = StarButton("取消", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_cancel.clicked.connect(dialog.reject)
        btn_ok = StarButton("确认添加", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_ok.setObjectName("primaryBtn")
        btn_ok.clicked.connect(dialog.accept)
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)

        content_layout.addWidget(lbl_word)
        content_layout.addWidget(lbl_hint)
        content_layout.addWidget(text_edit)
        content_layout.addLayout(btn_row)
        layout.addWidget(content_widget, 1)

        if dialog.exec_() == QDialog.Accepted:
            explanation = text_edit.toPlainText().strip()
            if explanation:
                # 新格式：使用 dict 结构
                if word in custom_glossary and isinstance(custom_glossary[word], dict):
                    custom_glossary[word]["explanation"] = explanation
                else:
                    custom_glossary[word] = {"explanation": explanation, "sources": []}
                self._apply_glossary_highlights(edit)
                self._host._mw._update_status(f"已为「{word}」添加自定义索引")

    def _apply_glossary_highlights(self, edit):
        """扫描文本框，为自定义词汇索引添加高亮（accent 色 + 加粗）"""
        if not self._host._glossary_enabled:
            edit.setToolTip("")
            return

        if edit is self._host.edit_con_speech:
            custom_glossary = self._host.custom_glossary_con
        else:
            custom_glossary = self._host.custom_glossary_pro
        # 单编辑器模式：根据当前 side 获取对应词汇表
        if edit is self._host._editor:
            custom_glossary = (
                self._host.custom_glossary_pro if self._host._current_side == "pro"
                else self._host.custom_glossary_con
            )

        if not custom_glossary:
            edit.set_bound_terms_cache([])
            return

        text = edit.toPlainText()

        # 新格式：accent 色 + 加粗（去掉下划线）
        accent_color = QColor(tc("accent"))
        fmt_base = QTextCharFormat()
        fmt_base.setFontWeight(QFont.Bold)
        fmt_base.setForeground(accent_color)

        edit._begin_batch_update()
        saved_cursor_pos = edit.textCursor().position()

        # 重置格式
        edit.blockSignals(True)
        edit.setPlainText(text)

        # 重新应用格式（全程 blockSignals，防止 mergeCharFormat 误触 textChanged）
        for term, entry in custom_glossary.items():
            if not term:
                continue

            # 获取解释文字（兼容新旧格式）
            if isinstance(entry, str):
                explanation = entry
            else:
                explanation = entry.get("explanation", "")

            term_len = len(term)
            idx = 0
            while True:
                idx = text.find(term, idx)
                if idx == -1:
                    break
                fmt = QTextCharFormat(fmt_base)
                if explanation:
                    fmt.setToolTip(
                        self._host._wrap_tooltip_text(f"{term}: {explanation}")
                    )
                cursor = QTextCursor(edit.document())
                cursor.setPosition(idx)
                cursor.movePosition(
                    QTextCursor.Right, QTextCursor.KeepAnchor, term_len
                )
                cursor.mergeCharFormat(fmt)
                idx += term_len

        edit.blockSignals(False)

        cursor = edit.textCursor()
        cursor.setPosition(min(saved_cursor_pos, len(text)))
        edit.setTextCursor(cursor)
        edit._end_batch_update()

        # 更新索引缓存（供 paintEvent 绘制图标）
        cache = self._build_bound_terms_cache(self._host._current_side)
        edit.set_bound_terms_cache(cache)

    def _bind_source_for_term(self, word: str, side: str):
        """弹出绑定弹窗，将资料/便签绑定到指定词汇"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        # 确保当前词已存在
        if word not in custom_glossary:
            custom_glossary[word] = {"explanation": "", "sources": []}
        entry = custom_glossary[word]
        if isinstance(entry, str):
            entry = {"explanation": entry, "sources": []}
            custom_glossary[word] = entry

        dlg = BindSourceDialog(
            word,
            self._host._mw,
            self._host._mw,
            bound_sources=entry.get("sources", []),
        )
        if dlg.exec_() == QDialog.Accepted:
            result = dlg.get_result()
            # 合并解释
            if result.get("explanation"):
                if entry.get("explanation"):
                    entry["explanation"] = result["explanation"]
                else:
                    entry["explanation"] = result["explanation"]

            # 来源合并与解除统一走 merge_sources（source_key 口径）
            entry["sources"], removed_count = merge_sources(
                entry.get("sources", []),
                result.get("sources", []),
                result.get("removed_sources") or [],
            )

            self._apply_glossary_highlights(self._host._editor)
            message = f"已为「{word}」绑定 {len(entry['sources'])} 个来源"
            if removed_count:
                message += f"，解除 {removed_count} 个"
            self._host._mw._update_status(message)

    def _build_bound_terms_cache(self, side: str) -> list[tuple]:
        """构建索引词位置缓存，供 SpeechEditor.paintEvent 使用

        Returns:
            [(term, start, end, has_sources), ...]
        """
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        text = self._host._editor.toPlainText() if self._host._editor else ""

        if not custom_glossary or not text:
            return []

        cache = []
        for term, value in custom_glossary.items():
            if not term:
                continue
            has_sources = False
            if isinstance(value, dict):
                sources = value.get("sources", [])
                has_sources = len(sources) > 0

            term_len = len(term)
            idx = 0
            while True:
                idx = text.find(term, idx)
                if idx == -1:
                    break
                cache.append((term, idx, idx + term_len, has_sources))
                idx += term_len

        return cache

    def _delete_custom_glossary(self, word: str, side: str):
        """删除自定义词汇解释"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        edit = self._host.edit_pro_speech if side == "pro" else self._host.edit_con_speech

        result = CustomDialog.question(
            self._host._mw,
            "确认删除",
            f"确定要删除「{word}」的自定义索引吗？",
            buttons=[("否", "no"), ("是", "yes")])
        if result != "yes":
            return

        custom_glossary.pop(word, None)
        self._apply_glossary_highlights(edit)
        self._host._mw._update_status(f"已删除「{word}」的自定义索引")

    def _edit_custom_glossary(self, word: str, side: str):
        """编辑已有的自定义词汇解释"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        edit = self._host.edit_pro_speech if side == "pro" else self._host.edit_con_speech
        old_data = custom_glossary.get(word, "")
        old_explanation = (old_data.get("explanation", "")
                          if isinstance(old_data, dict) else old_data)

        dialog = QDialog(self._host._mw)
        dialog.setWindowTitle(f"编辑自定义索引 - 「{word}」")
        dialog.setFixedSize(440, 330)
        dialog.setWindowFlags(
            Qt.FramelessWindowHint |
            (dialog.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        )
        dialog.setAttribute(Qt.WA_TranslucentBackground)
        pg = self._host._mw.geometry()
        dialog.move(
            pg.x() + (pg.width() - 440) // 2,
            pg.y() + (pg.height() - 300) // 2,
        )

        # 外层圆角容器
        container = QFrame(dialog)
        container.setObjectName("editGlossaryContainer")
        container.setStyleSheet(f"""
            #editGlossaryContainer {{
                background-color: {tc("base")};
                border: 1px solid {tc("border")};
                border-radius: 10px;
            }}
        """)

        main_layout = QVBoxLayout(dialog)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # ── 使用 components.widgets.title_bar.TitleBar ──
        title_bar = TitleBar(dialog, title="编辑自定义索引", icon="")
        title_bar._min_btn.setVisible(False)
        title_bar._max_btn.setVisible(False)
        _icon_pix = SvgRenderer.render(get_resource_path("icon/index/index.svg"), 18, mode="mono",
                                        color=tc("accent_blue"))
        if _icon_pix and not _icon_pix.isNull():
            title_bar._icon_label.setPixmap(_icon_pix)
            title_bar._icon_label.setFixedSize(24, 24)
        title_bar.setStyleSheet(f"""
            TitleBar {{
                background-color: {tc("surface")};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
        """)
        # 关闭 → reject
        title_bar._close_btn.clicked.disconnect()
        title_bar._close_btn.clicked.connect(dialog.reject)
        layout.addWidget(title_bar)

        # 内容区域
        content_widget = QWidget()
        content_widget.setObjectName("editGlossaryContent")
        content_widget.setStyleSheet("border: none; background: transparent;")
        content_layout = QVBoxLayout(content_widget)
        content_layout.setSpacing(12)
        content_layout.setContentsMargins(20, 8, 20, 16)

        lbl_word = QLabel(f"词语：{word}")
        lbl_word.setFont(QFont("Microsoft YaHei", 12, QFont.Bold))

        lbl_hint = QLabel("修改该词语在辩论语境中的解释：")
        lbl_hint.setFont(QFont("Microsoft YaHei", 10))

        text_edit = QTextEdit()
        text_edit.setObjectName("textEdit")
        text_edit.setPlainText(old_explanation)
        text_edit.setFont(QFont("Microsoft YaHei", 11))
        text_edit.setMinimumHeight(100)

        btn_row = QHBoxLayout()
        btn_cancel = StarButton("取消", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_cancel.clicked.connect(dialog.reject)
        btn_ok = StarButton("保存修改", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_ok.setObjectName("primaryBtn")
        btn_ok.clicked.connect(dialog.accept)
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)

        layout.addWidget(lbl_word)
        layout.addWidget(lbl_hint)
        layout.addWidget(text_edit)
        layout.addLayout(btn_row)

        if dialog.exec_() == QDialog.Accepted:
            explanation = text_edit.toPlainText().strip()
            if explanation:
                # 保持已有 sources 数据
                if word in custom_glossary and isinstance(custom_glossary[word], dict):
                    custom_glossary[word]["explanation"] = explanation
                else:
                    custom_glossary[word] = {"explanation": explanation, "sources": []}
            else:
                if word in custom_glossary and isinstance(custom_glossary[word], dict):
                    custom_glossary[word]["explanation"] = ""
                else:
                    custom_glossary.pop(word, None)
            self._apply_glossary_highlights(edit)
            self._host._mw._update_status(f"已更新「{word}」的自定义索引")

    def _manage_clear_all(self, side: str, parent_dialog: QDialog):
        label = self._host._side_label(side)
        result = CustomDialog.question(
            self._host._mw,
            "确认清空",
            f"确定要清空{label}一辩稿的全部自定义索引吗？",
            buttons=[("否", "no"), ("是", "yes")])
        if result != "yes":
            return
        if side == "pro":
            self._host.custom_glossary_pro.clear()
        else:
            self._host.custom_glossary_con.clear()
        parent_dialog.accept()
        edit = self._host.edit_pro_speech if side == "pro" else self._host.edit_con_speech
        self._apply_glossary_highlights(edit)
        self._host._mw._update_status(f"已清空{label}全部自定义索引")

    def _manage_custom_glossary(self, side: str):
        """管理所有自定义索引（查看、编辑、删除）"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        edit = self._host.edit_pro_speech if side == "pro" else self._host.edit_con_speech

        dialog = QDialog(self._host._mw)
        label = self._host._side_label(side)
        dialog.setWindowTitle(f"管理自定义索引 - {label}一辩稿")
        dialog.setFixedSize(520, 420)
        dialog.setWindowFlags(
            Qt.FramelessWindowHint |
            (dialog.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        )
        dialog.setAttribute(Qt.WA_TranslucentBackground)
        pg = self._host._mw.geometry()
        dialog.move(
            pg.x() + (pg.width() - 520) // 2,
            pg.y() + (pg.height() - 420) // 2,
        )

        # 外层圆角容器
        container = QFrame(dialog)
        container.setObjectName("manageGlossaryContainer")
        container.setStyleSheet(f"""
            #manageGlossaryContainer {{
                background-color: {tc("base")};
                border: 1px solid {tc("border")};
                border-radius: 10px;
            }}
        """)

        main_layout = QVBoxLayout(dialog)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)

        layout = QVBoxLayout(container)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # ── 使用 components.widgets.title_bar.TitleBar ──
        title_bar = TitleBar(dialog, title=f"管理自定义索引 - {label}一辩稿", icon="")
        title_bar._min_btn.setVisible(False)
        title_bar._max_btn.setVisible(False)
        # 设置图标
        from components.resources.res_path import get_resource_root
        _index_icon_path = os.path.join(
            get_resource_root(),
            "icon", "index", "index.svg",
        )
        _icon_pix = SvgRenderer.render(_index_icon_path, 18, mode="mono",
                                        color=tc("accent_blue"))
        if _icon_pix and not _icon_pix.isNull():
            title_bar._icon_label.setPixmap(_icon_pix)
            title_bar._icon_label.setFixedSize(24, 24)
        title_bar.setStyleSheet(f"""
            TitleBar {{
                background-color: {tc("surface")};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
        """)
        # 关闭 → reject
        title_bar._close_btn.clicked.disconnect()
        title_bar._close_btn.clicked.connect(dialog.reject)
        layout.addWidget(title_bar)

        # 内容区域
        content_widget = QWidget()
        content_widget.setObjectName("manageGlossaryContent")
        content_widget.setStyleSheet("border: none; background: transparent;")
        content_layout = QVBoxLayout(content_widget)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(16, 8, 16, 14)

        lbl_title = QLabel(
            f"{label}一辩稿 · 自定义索引（共 {len(custom_glossary)} 条）"
        )
        lbl_title.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))

        list_widget = QListWidget()
        list_widget.setFont(QFont("Microsoft YaHei", 10))
        list_widget.setSpacing(4)

        if custom_glossary:
            for term, entry in custom_glossary.items():
                # 兼容新旧格式
                if isinstance(entry, dict):
                    expl = entry.get("explanation", "")
                    sc = len(entry.get("sources", []))
                    tip = expl if expl else f"暂无解释 · 已绑定 {sc} 个来源"
                else:
                    expl = str(entry)
                    tip = expl
                    sc = 0
                suffix = f" [{sc}个来源]" if sc else ""
                item = QListWidgetItem(f"📌 {term}{suffix}")
                item.setData(Qt.UserRole, term)
                item.setToolTip(self._host._wrap_tooltip_text(tip))
                list_widget.addItem(item)
        else:
            item = QListWidgetItem("（暂无自定义索引，可在编辑框右键添加）")
            item.setFlags(Qt.NoItemFlags)
            list_widget.addItem(item)

        btn_row = QHBoxLayout()
        btn_edit = StarButton("编辑选中", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_edit.clicked.connect(
            lambda: self._manage_edit_selected(list_widget, side, dialog)
        )
        btn_del = StarButton("删除选中", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_del.clicked.connect(
            lambda: self._manage_delete_selected(list_widget, side, dialog)
        )
        btn_clear = StarButton("清空全部", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_clear.clicked.connect(lambda: self._manage_clear_all(side, dialog))
        btn_close = StarButton("关闭", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_close.setObjectName("primaryBtn")
        btn_close.clicked.connect(dialog.accept)

        btn_row.addWidget(btn_edit)
        btn_row.addWidget(btn_del)
        btn_row.addStretch()
        btn_row.addWidget(btn_clear)
        btn_row.addWidget(btn_close)

        content_layout.addWidget(lbl_title)
        content_layout.addWidget(list_widget)
        content_layout.addLayout(btn_row)
        layout.addWidget(content_widget, 1)

        dialog.exec_()
        self._apply_glossary_highlights(edit)

    def _manage_delete_selected(self, list_widget, side: str, parent_dialog: QDialog):
        selected = list_widget.currentItem()
        if not selected or not selected.data(Qt.UserRole):
            return
        word = selected.data(Qt.UserRole)
        parent_dialog.accept()
        self._delete_custom_glossary(word, side)

    def _manage_edit_selected(self, list_widget, side: str, parent_dialog: QDialog):
        selected = list_widget.currentItem()
        if not selected or not selected.data(Qt.UserRole):
            return
        word = selected.data(Qt.UserRole)
        parent_dialog.accept()
        self._edit_custom_glossary(word, side)

    def _maybe_migrate_glossary(self, side: str):
        """检测并提示迁移旧格式自定义索引（value 为 str → dict）"""
        custom_glossary = (
            self._host.custom_glossary_pro if side == "pro" else self._host.custom_glossary_con
        )
        needs_migration = any(
            isinstance(v, str) for v in custom_glossary.values()
        )
        if not needs_migration:
            return

        label = self._host._side_label(side)
        old_count = sum(1 for v in custom_glossary.values() if isinstance(v, str))
        result = CustomDialog.question(
            self._host._mw,
            "检测到旧版索引",
            f"{label}一辩稿中检测到 {old_count} 条旧版格式的索引。\n\n"
            f"是否升级为新格式以支持资料和便签绑定？\n"
            f"（升级后原有索引仍可正常使用）",
            buttons=[("稍后", "later"), ("现在升级", "upgrade")],
        )
        if result != "upgrade":
            return

        # 执行迁移
        migrated = 0
        for term, value in list(custom_glossary.items()):
            if isinstance(value, str):
                custom_glossary[term] = {
                    "explanation": value,
                    "sources": [],
                }
                migrated += 1

        self._apply_glossary_highlights(self._host._editor)
        self._host._mw._update_status(f"已迁移 {label} {migrated} 条索引为新格式")
        CustomDialog.information(
            self._host._mw, "升级完成",
            f"已成功升级 {label} {migrated} 条索引。\n"
            f"现在悬浮索引词可显示更多来源信息。"
        )

    def _schedule_glossary_refresh(self, edit):
        """防抖：延迟 800ms 后刷新词汇高亮"""
        if self._host._glossary_scan_timer:
            self._host._glossary_scan_timer.stop()
        self._host._glossary_scan_timer = QTimer(self._host._mw)
        self._host._glossary_scan_timer.setSingleShot(True)
        self._host._glossary_scan_timer.timeout.connect(
            lambda e=edit: self._apply_glossary_highlights(e)
        )
        self._host._glossary_scan_timer.start(800)

    def _get_word_under_cursor(self, edit, pos: int) -> tuple:
        """获取光标/指定位置处的完整中文词语及其范围"""
        if pos < 0 or pos >= len(edit.toPlainText()):
            return "", -1, -1
        text = edit.toPlainText()
        start, end = pos, pos
        while (
            start > 0
            and text[start - 1].strip()
            and text[start - 1] not in "，。；：！？、\n\r\t "
        ):
            start -= 1
        while (
            end < len(text)
            and text[end].strip()
            and text[end] not in "，。；：！？、\n\r\t "
        ):
            end += 1
        return text[start:end], start, end
