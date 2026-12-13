"""一辩稿编辑管理器：UI 构建 + 业务编排

管理 StarDebate 的一辩稿编辑功能：
- 单编辑器页面，通过结构树节点切换正反方（centre_stack 第2页）
- 自定义词汇索引（正/反方独立）
- 字数实时统计
- 文件持久化（读写 JSON，正反方分文件存放）

持久数据态住在 ``SpeechEditorModel``，五簇业务逻辑由 ``services/`` 下的
无状态协作对象承担；本类保留同名转发 shim，外部调用点不变。

使用方式：
    mgr = SpeechEditorManager(mw, centre_stack)
    mgr.build_ui()           # 构建 UI 页面（添加到 centre_stack 索引2）
    btn, lbl = mgr.build_right_nav_button()  # 构建右侧导航按钮
"""

import json
import os

from PyQt5.QtWidgets import (
    QUndoStack,
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QDialog, QTextBrowser, QFrame, QApplication,
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QFontInfo

from components.dialogs.popup_dialog import CustomDialog
from components.theme.theme_colors import tc
from components.widgets.context_menu import MenuItem, sep, show_menu
from components.widgets.star_button import StarButton
from components.widgets.title_bar import TitleBar
from components.undo.undo_commands import TextEditCommandMerger
from components.resources.icon_loader import get_module_svg_icon

from .speech_editor_widget import SpeechEditor
from .speech_model import SpeechEditorModel, read_speech_record
from .hover_card import HoverCard
from .paragraph_manager import (
    rebuild_content_from_paragraphs,
    get_paragraph_context,
    update_paragraph_text,
)
from .export_preview_dialog import ExportPreviewDialog
from .services.side_switch_service import SideSwitchService
from .services.keyword_service import KeywordService
from .services.speech_io_service import SpeechIOService
from .services.hover_card_service import HoverCardService
from .services.glossary_service import GlossaryService

# 自定义索引词的长度口径：右键菜单取词、建索引、AI 扩写引用统一走此常量。
# 历史上 20 / 30 / 50 三套阈值并存，导致同一段文字在不同入口被截成不同长度。
MAX_TERM_LEN = 20



class SpeechEditorManager:
    """一辩稿编辑管理器：构建 UI 页面 + 管理正/反方一辩稿的编辑、保存、词汇索引"""

    # ========== 常量 ==========
    CENTRE_STACK_INDEX = 2  # centre_stack 中的页面索引

    def __init__(self, mw, centre_stack):
        """初始化管理器

        Args:
            mw: StarDebateWindow 主窗口实例
            centre_stack: QStackedWidget 中央页面栈
        """
        self._mw = mw
        self._centre_stack = centre_stack

        # ---- 数据层（正/反方持久状态的唯一归属）----
        # 下面的 paragraphs_* / keywords_* / custom_glossary_* / _current_side
        # 均以 property 代理到本模型，因此既有的读写代码与外部调用方
        # （plugins/debate_claw 写入 paragraphs_pro、ui_assembly 捕获容器引用）
        # 语义完全不变。
        self.model = SpeechEditorModel()

        # ---- 职责簇（无状态协作对象，状态只住在 self.model 与本类控件上）----
        self._side_switch = SideSwitchService(self)
        self._keyword = KeywordService(self)
        self._io = SpeechIOService(self)
        self._hover = HoverCardService(self)
        self._glossary = GlossaryService(self)

        # ---- 编辑器控件（延迟构建）----
        self._editor: SpeechEditor | None = None  # 单编辑器
        self._merger: TextEditCommandMerger | None = None
        self._lbl_side: QLabel | None = None  # 顶部立场标签
        self._btn_save: StarButton | None = None
        self._btn_glossary: StarButton | None = None
        self._btn_view: StarButton | None = None
        self._btn_ai: StarButton | None = None
        self._btn_export: StarButton | None = None
        self._lbl_word: QLabel | None = None  # 字数统计
        self._empty_placeholder: QWidget | None = None  # 空状态占位

        # ---- 向后兼容别名（指向单编辑器）----
        self.edit_pro_speech: SpeechEditor | None = None
        self.edit_con_speech: SpeechEditor | None = None
        self.speech_tabs = None
        self._keyword_bar_pro = None
        self._keyword_bar_con = None
        self._keyword_flow_pro = None
        self._keyword_flow_con = None
        self._lbl_word_pro: QLabel | None = None
        self._lbl_word_con: QLabel | None = None

        # ---- 导航按钮 ----
        self.btn_create_speech: StarButton | None = None
        self.btn_back_to_detail: StarButton | None = None

        # ---- 词汇索引开关 ----
        self._glossary_enabled: bool = True
        self._glossary_scan_timer: QTimer | None = None
        self._last_clicked_speech_data: dict | None = None  # 树控件点击时暂存

        # ── 悬浮卡片 ──────────────────────────────────────
        self._hover_card: HoverCard | None = None

        # ── 撤销栈 ──────────────────────────────────────
        self._undo_stack = QUndoStack()
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().register_stack("speech_editor", self._undo_stack)

    # ========== 数据层代理（保持既有属性名与读写语义）==========
    # getter 返回模型内的活对象，setter 为 rebind —— 与重构前的实例属性行为一致。

    @property
    def _current_side(self) -> str:
        return self.model.current_side

    @_current_side.setter
    def _current_side(self, side: str):
        self.model.current_side = side

    @property
    def _has_content(self) -> bool:
        return self.model.has_content

    @_has_content.setter
    def _has_content(self, value: bool):
        self.model.has_content = value

    @property
    def paragraphs_pro(self) -> list:
        return self.model.paragraphs("pro")

    @paragraphs_pro.setter
    def paragraphs_pro(self, value: list):
        self.model.set_paragraphs("pro", value)

    @property
    def paragraphs_con(self) -> list:
        return self.model.paragraphs("con")

    @paragraphs_con.setter
    def paragraphs_con(self, value: list):
        self.model.set_paragraphs("con", value)

    @property
    def keywords_pro(self) -> list:
        return self.model.keywords("pro")

    @keywords_pro.setter
    def keywords_pro(self, value: list):
        self.model.set_keywords("pro", value)

    @property
    def keywords_con(self) -> list:
        return self.model.keywords("con")

    @keywords_con.setter
    def keywords_con(self, value: list):
        self.model.set_keywords("con", value)

    @property
    def custom_glossary_pro(self) -> dict:
        return self.model.glossary("pro")

    @custom_glossary_pro.setter
    def custom_glossary_pro(self, value: dict):
        self.model.set_glossary("pro", value)

    @property
    def custom_glossary_con(self) -> dict:
        return self.model.glossary("con")

    @custom_glossary_con.setter
    def custom_glossary_con(self, value: dict):
        self.model.set_glossary("con", value)

    # ========== 辅助方法 ==========

    @staticmethod
    def _side_label(side: str) -> str:
        """返回 side 的中文标签"""
        return "正方" if side == "pro" else "反方"

    @staticmethod
    def _side_emoji(side: str) -> str:
        """返回 side 的 emoji"""
        return "🟢" if side == "pro" else "🔴"

    def _get_merger(self, side: str) -> "TextEditCommandMerger":
        """返回 TextEditCommandMerger 实例"""
        return self._merger

    @property
    def current_side(self) -> str:
        """获取当前编辑的 side"""
        return self._side_switch.current_side

    @staticmethod
    def _wrap_tooltip_text(text: str, chars_per_line: int = 20) -> str:
        """将纯文本按固定字数强制换行"""
        if not text:
            return text
        if text.strip().startswith("<html"):
            return text
        lines = text.split("\n")
        wrapped_lines = []
        for line in lines:
            if len(line) <= chars_per_line:
                wrapped_lines.append(line)
            else:
                for i in range(0, len(line), chars_per_line):
                    wrapped_lines.append(line[i:i + chars_per_line])
        return "\n".join(wrapped_lines)

    # ========== 旧数据迁移 ==========

    def _maybe_migrate_glossary(self, side: str):
        self._glossary._maybe_migrate_glossary(side)

    # ── 来源绑定 ────────────────────────────────────────

    def _bind_source_for_term(self, word: str, side: str):
        self._glossary._bind_source_for_term(word, side)

    def _open_source_preview(self, source: dict):
        """弹出独立浮动窗口显示来源内容

        Args:
            source: {"type": "material"/"note"/"speech", "title": str, ...}
        """
        import json as _json

        src_type = source.get("type", "")
        title = source.get("title", "来源内容")
        excerpt = source.get("excerpt", "")

        dlg = QDialog(self._mw)
        dlg.setWindowTitle(f"来源预览 — {title}")
        dlg.resize(500, 400)
        dlg.setWindowFlags(
            dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint
        )

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # 标题
        if src_type == "material":
            icon_text = "\U0001F4C4"
        elif src_type == "speech":
            icon_text = "\U0001F4DD"
        else:
            icon_text = "\U0001F4CB"
        lbl_hdr = QLabel(f"{icon_text} {title}")
        lbl_hdr.setFont(QFont("Microsoft YaHei", 12, QFont.Bold))
        lbl_hdr.setStyleSheet(f"color: {tc('accent_blue')}; background: transparent; border: none;")
        layout.addWidget(lbl_hdr)

        # 内容
        browser = QTextBrowser()
        browser.setObjectName("sourcePreview")
        browser.setFont(QFont("Microsoft YaHei", 10))

        # 根据类型加载完整内容
        if src_type == "speech":
            file_path = source.get("file_path", "")
            if os.path.isfile(file_path):
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        data = _json.load(f)
                    browser.setPlainText(data.get("content", "") or "（内容为空）")
                except (_json.JSONDecodeError, OSError):
                    browser.setPlainText("（无法读取文件内容）")
            else:
                browser.setPlainText("（文件不存在）")
        else:
            browser.setPlainText(excerpt if excerpt else "（无内容）")

        browser.setStyleSheet(f"""
            QTextBrowser#sourcePreview {{
                background-color: {tc("surface")};
                color: {tc("text")};
                border: 1px solid {tc("overlay")};
                border-radius: 6px;
                padding: 8px;
            }}
        """)
        layout.addWidget(browser, 1)

        # 关闭按钮
        btn_close = StarButton("关闭", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_close.setObjectName("primaryBtn")
        btn_close.clicked.connect(dlg.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        pg = self._mw.geometry()
        dlg.move(
            pg.x() + (pg.width() - 500) // 2,
            pg.y() + (pg.height() - 400) // 2,
        )
        dlg.exec_()

    # ── 悬浮卡片管理 ────────────────────────────────────

    def _get_or_create_hover_card(self) -> HoverCard:
        return self._hover._get_or_create_hover_card()

    def refresh_hover_card_theme(self):
        self._hover.refresh_hover_card_theme()

    def _on_hover_requested(self, term: str, start_pos: int, end_pos: int):
        self._hover._on_hover_requested(term, start_pos, end_pos)

    def _on_hide_hover_requested(self):
        self._hover._on_hide_hover_requested()

    def _on_hover_card_open_source(self, source: dict):
        self._hover._on_hover_card_open_source(source)

    # ── 索引缓存构建 ────────────────────────────────────

    def _build_bound_terms_cache(self, side: str) -> list[tuple]:
        return self._glossary._build_bound_terms_cache(side)

    # ========== 路径相关 ==========

    def get_speech_filename(self, side: str) -> str | None:
        return self._io.get_speech_filename(side)

    def derive_debate_path(self, speech_file: str, suffix: str | None = None):
        self._io.derive_debate_path(speech_file, suffix)

    # ========== UI 构建 ==========

    def build_ui(self) -> QWidget:
        """构建一辩稿编辑页面（centre_stack 第2页），返回 page_speech

        页面结构：
        ┌──────────────────────────────────────────┐
        │ ← 返回辩论详情                           │  toolbar
        ├──────────────────────────────────────────┤
        │ 🟢 正方一辩稿              [字数]        │  立场标签
        ├──────────────────────────────────────────┤
        │                                          │
        │          SpeechEditor 编辑区              │
        │          （含空状态占位）                  │
        │                                          │
        ├──────────────────────────────────────────┤
        │ [■保存■] [索引] [查看分析] [AI分析]      │  工具栏按钮
        └──────────────────────────────────────────┘
        """
        from PyQt5.QtWidgets import QWidget as _QW

        page_speech = QWidget()
        page_speech.setObjectName("speechPage")
        speech_layout = QVBoxLayout(page_speech)
        speech_layout.setSpacing(10)
        speech_layout.setContentsMargins(10, 10, 10, 10)

        # ---- 顶部工具栏 ----
        speech_toolbar = QHBoxLayout()
        speech_toolbar.setSpacing(8)

        self.btn_back_to_detail = StarButton("← 返回辩论详情", ratio_h=0.75, text_align=Qt.AlignLeft)
        self.btn_back_to_detail.clicked.connect(
            lambda: self._centre_stack.setCurrentIndex(1)
        )

        speech_toolbar.addWidget(self.btn_back_to_detail)
        speech_toolbar.addStretch()

        # ---- 立场标签行 ----
        label_row = QHBoxLayout()
        label_row.setSpacing(8)
        self._lbl_side = QLabel("🟢 正方一辩稿")
        self._lbl_side.setObjectName("speechSideLabel")
        self._lbl_side.setFont(QFont("Microsoft YaHei", 14, QFont.Bold))
        label_row.addWidget(self._lbl_side)
        label_row.addStretch()

        edit_font = QFont("Cascadia Code", 11)
        if QFontInfo(edit_font).family() != "Cascadia Code":
            edit_font = QFont("Consolas", 11)
        self._lbl_word = QLabel("0 字")
        self._lbl_word.setObjectName("speechEditorWordCount")
        self._lbl_word.setFont(edit_font)
        label_row.addWidget(self._lbl_word)

        # ---- 向后兼容别名 ----
        self._lbl_word_pro = self._lbl_word
        self._lbl_word_con = self._lbl_word

        # ---- 编辑器 ----
        self._editor = SpeechEditor()
        self._merger = TextEditCommandMerger(self._editor, self._undo_stack, self._editor)
        self._merger.start()
        self._editor.setObjectName("speechEditor")
        self._editor.setPlaceholderText("请先创建一辩稿...")
        self._editor.setContextMenuPolicy(Qt.CustomContextMenu)
        self._editor.customContextMenuRequested.connect(
            lambda pos: self._on_speech_context_menu(pos, self._current_side)
        )
        self._editor.textChanged.connect(
            lambda: self._on_speech_count_update(self._current_side)
        )

        # ---- 向后兼容别名 ----
        self.edit_pro_speech = self._editor
        self.edit_con_speech = self._editor

        # ---- 空状态占位 ----
        self._build_empty_placeholder()

        # ---- 按钮行 ----
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self._btn_save = StarButton("保存", checkable=False, ratio_h=0.75, text_align=Qt.AlignLeft, accent=tc("accent_blue"))
        self._btn_save.clicked.connect(lambda: self._on_save_speech(self._current_side))

        btn_glossary = StarButton("索引", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_glossary.setToolTip("切换辩论词汇索引高亮\n开启后，鼠标悬停术语将显示解释")
        btn_glossary.clicked.connect(self._toggle_glossary)
        self._btn_glossary = btn_glossary

        btn_view = StarButton("查看分析", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_view.clicked.connect(lambda: self._mw._analysis_mgr.view_analysis(self._current_side))
        self._btn_view = btn_view

        btn_ai = StarButton("AI分析", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_ai.clicked.connect(lambda: self._mw._analysis_mgr.start_analysis(self._current_side))
        self._btn_ai = btn_ai

        btn_export = StarButton(
            "预览导出",
            ratio_h=0.75,
            text_align=Qt.AlignLeft,
            icon=get_module_svg_icon("export"),
        )
        btn_export.clicked.connect(self._on_open_export_preview)
        btn_export.setToolTip("预览一辩稿导出效果并导出为 .docx / .pdf")
        self._btn_export = btn_export

        btn_row.addWidget(self._btn_save)
        btn_row.addStretch()
        btn_row.addWidget(btn_glossary)
        btn_row.addWidget(btn_view)
        btn_row.addWidget(btn_ai)
        btn_row.addWidget(btn_export)

        # ---- 组装 ----
        speech_layout.addLayout(speech_toolbar)
        speech_layout.addLayout(label_row)
        speech_layout.addWidget(self._editor, stretch=1)
        speech_layout.addLayout(btn_row)

        self._centre_stack.addWidget(page_speech)
        return page_speech

    def _build_empty_placeholder(self):
        """构建空状态占位提示（当无一辩稿文件时显示）"""
        from PyQt5.QtWidgets import QLabel as _QL, QVBoxLayout as _VBL
        placeholder = QWidget()
        placeholder.setObjectName("speechEmptyPlaceholder")
        pl_layout = QVBoxLayout(placeholder)
        pl_layout.setAlignment(Qt.AlignCenter)
        lbl_empty = QLabel("请先创建一辩稿")
        lbl_empty.setObjectName("speechEmptyLabel")
        lbl_empty.setFont(QFont("Microsoft YaHei", 16))
        lbl_empty.setAlignment(Qt.AlignCenter)
        lbl_empty.setStyleSheet(f"color: {tc('subtext')};")
        pl_layout.addWidget(lbl_empty)
        self._empty_placeholder = placeholder

    def build_right_nav_button(self) -> tuple:
        """构建右侧导航栏的「一辩稿」按钮，返回 (btn, label)"""
        from PyQt5.QtWidgets import QPushButton
        from workers.shell.nav_bar.nav_bar_manager import NavBarManager

        self.btn_create_speech = QPushButton()
        self.btn_create_speech.setObjectName("navToggleBtn")
        self.btn_create_speech.setToolTip("创建/编辑一辩稿")
        self.btn_create_speech.setCursor(Qt.PointingHandCursor)
        self.btn_create_speech.setFixedSize(50, 50)

        item = self._mw._nav_registry.get_item("create_speech")
        icon = NavBarManager.load_nav_icon(item.icon) if item else None
        if icon is not None:
            NavBarManager._apply_icon_to_button(self.btn_create_speech, icon)
        else:
            self.btn_create_speech.setText("📝")

        self.btn_create_speech.clicked.connect(self._on_create_speech)

        lbl_speech = QLabel("辩稿")
        lbl_speech.setFont(QFont("Microsoft YaHei", 7))
        lbl_speech.setAlignment(Qt.AlignCenter)
        lbl_speech.setObjectName("speechEditorSpeechLabel")

        return self.btn_create_speech, lbl_speech

    def _show_create_speech_dialog(self) -> str | None:
        """弹出立场选择弹窗，返回 "pro" 或 "con"，点取消返回 None"""
        from PyQt5.QtWidgets import QDialog as _QD, QVBoxLayout as _VBL, QHBoxLayout as _HBL, QFrame as _QF, QLabel as _QL
        from components.widgets.title_bar import TitleBar

        dialog = _QD(self._mw)
        dialog.setWindowTitle("创建一辩稿")
        dialog.setFixedSize(420, 320)
        dialog.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        dialog.setAttribute(Qt.WA_TranslucentBackground)
        dialog.setWindowModality(Qt.ApplicationModal)

        # 外层容器
        container = _QF(dialog)
        container.setObjectName("createSpeechDialog")
        container.setStyleSheet(f"""
            #createSpeechDialog {{
                background-color: {tc("base")};
                border: 1px solid {tc("border")};
                border-radius: 10px;
            }}
        """)

        main_layout = _VBL(dialog)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)

        layout = _VBL(container)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # ── TitleBar (compact) ──
        title_bar = TitleBar(dialog, title="创建一辩稿", icon="📝", compact=True)
        title_bar.setStyleSheet(f"""
            TitleBar {{
                background-color: {tc("surface")};
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
            }}
        """)
        title_bar._close_btn.clicked.disconnect()
        title_bar._close_btn.clicked.connect(dialog.reject)
        layout.addWidget(title_bar)

        # ── 提示文字 ──
        content_widget = _QF()
        content_widget.setObjectName("createSpeechContent")
        content_widget.setStyleSheet("border: none; background: transparent;")
        content_layout = _VBL(content_widget)
        content_layout.setSpacing(12)
        content_layout.setContentsMargins(24, 16, 24, 20)

        lbl_prompt = _QL("请选择要创建的一辩稿立场：")
        lbl_prompt.setFont(QFont("Microsoft YaHei", 12))
        lbl_prompt.setStyleSheet(f"color: {tc('text')}; border: none;")

        content_layout.addWidget(lbl_prompt)

        # ── 正方卡片 ──
        card_pro = StarButton("🟢  从正面阐述观点，论证立场合理性\n    构建完整的论证体系",
                              ratio_h=0.85, text_align=Qt.AlignLeft, auto_size=False)
        card_pro.setFixedHeight(72)
        card_pro.setStyleSheet(f"""
            StarButton {{
                background-color: {tc("surface")};
                border: 1px solid {tc("border")};
                border-radius: 8px;
            }}
            StarButton:hover {{
                background-color: {tc("hover")};
            }}
        """)
        card_pro.clicked.connect(lambda: dialog.accept())

        # ── 反方卡片 ──
        card_con = StarButton("🔴  从反面质疑观点，指出逻辑漏洞\n    提出有力的对立论据",
                              ratio_h=0.85, text_align=Qt.AlignLeft, auto_size=False)
        card_con.setFixedHeight(72)
        card_con.setStyleSheet(f"""
            StarButton {{
                background-color: {tc("surface")};
                border: 1px solid {tc("border")};
                border-radius: 8px;
            }}
            StarButton:hover {{
                background-color: {tc("hover")};
            }}
        """)
        card_con.clicked.connect(lambda: dialog.done(2))

        content_layout.addWidget(card_pro)
        content_layout.addWidget(card_con)

        # ── 取消按钮 ──
        btn_cancel = StarButton("取消", ratio_h=0.75, text_align=Qt.AlignLeft)
        btn_cancel.clicked.connect(dialog.reject)
        btn_row = _HBL()
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        content_layout.addLayout(btn_row)
        content_layout.addStretch()

        layout.addWidget(content_widget, 1)

        pg = self._mw.geometry()
        dialog.move(
            pg.x() + (pg.width() - 420) // 2,
            pg.y() + (pg.height() - 320) // 2,
        )

        result = dialog.exec_()
        if result == _QD.Accepted:
            return "pro"
        elif result == 2:
            return "con"
        return None

    # ========== 初始化后回调 ==========

    def init_keyword_flows(self, flow_pro=None, flow_con=None):
        self._keyword.init_keyword_flows(flow_pro, flow_con)

    def setup_signal_connections(self):
        """连接信号（词汇索引高亮刷新 + 悬浮卡片）"""
        if self._editor is None:
            return
        # 编辑时实时刷新词汇高亮
        self._editor.textChanged.connect(
            lambda: self._schedule_glossary_refresh(self._editor)
        )
        # 悬浮卡片请求
        self._editor.hover_requested.connect(self._on_hover_requested)
        self._editor.hide_hover_requested.connect(self._on_hide_hover_requested)

    # ========== 核心操作 ==========

    def _on_create_speech(self):
        """打开/切换到一辩稿编辑页，两方都不存在时弹出立场选择"""
        if not self._mw.current_debate_path:
            CustomDialog.warning(self._mw, "提示", "请先在左侧树控件中选择一个辩论文件")
            return

        # 检测两方文件是否都存在
        pro_file = self.get_speech_filename("pro")
        con_file = self.get_speech_filename("con")
        pro_exists = pro_file and os.path.isfile(pro_file)
        con_exists = con_file and os.path.isfile(con_file)

        if not pro_exists and not con_exists:
            # 两方都不存在 → 弹立场选择窗
            side = self._show_create_speech_dialog()
            if side is None:
                return  # 用户点取消
            self._load_speech_data(side)
            self._switch_side(side)
        elif pro_exists and not con_exists:
            self._load_speech_data("pro")
            self._switch_side("pro")
        elif con_exists and not pro_exists:
            self._load_speech_data("con")
            self._switch_side("con")
        else:
            # 两方都存在，默认加载正方
            self._load_speech_data("pro")
            self._switch_side("pro")

        self._centre_stack.setCurrentIndex(self.CENTRE_STACK_INDEX)
        self._mw._update_status("一辩稿编辑页已打开")

    def _switch_side(self, new_side: str):
        self._side_switch._switch_side(new_side)

    def _save_current_and_switch(self, new_side: str):
        self._side_switch._save_current_and_switch(new_side)

    # ========== 数据加载与保存 ==========

    def _load_speech_data(self, side: str):
        self._io._load_speech_data(side)

    def _on_speech_count_update(self, side: str):
        self._side_switch._on_speech_count_update(side)

    def _on_save_speech(self, side: str):
        self._io._on_save_speech(side)

    # ========== 预览导出 ==========

    def _on_open_export_preview(self):
        """打开导出预览弹窗。"""
        if not self._editor:
            CustomDialog.warning(self._mw, "提示", "编辑器尚未初始化")
            return
        content = self._editor.toPlainText().strip()
        if not content:
            CustomDialog.warning(self._mw, "提示", "当前一辩稿为空，无法预览导出")
            return
        # 从辩论数据中获取当前立场文本，兜底使用"正方"/"反方"
        side_label = self._side_label(self._current_side)
        data = getattr(self._mw, "current_debate_data", None)
        if data:
            key = "pro_args" if self._current_side == "pro" else "con_args"
            stance = data.get(key, "").strip()
            if stance:
                side_label = stance
        dlg = ExportPreviewDialog(content, side_label=side_label, parent=self._mw)
        dlg.exec_()

    def load_speech_from_file(self, side: str):
        self._io.load_speech_from_file(side)

    def import_speech_writer_text(self, text: str, side: str):
        self._io.import_speech_writer_text(text, side)

    # ========== 树控件点击处理 ==========

    def handle_tree_click(self, file_path: str, fname: str) -> bool:
        """处理项目树中一辩稿文件的点击事件，返回 True 表示已处理

        点击时自动检测立场，切换编辑器内容。扩展名为 .json 但内容不是
        合法 JSON 的历史脏文件，会按纯文本正文载入编辑器。
        """
        data, status = read_speech_record(file_path)
        if status in ("missing", "error", "invalid"):
            return False
        text_fallback = status == "text_fallback"

        # ── 分析文件（独立处理，不涉及编辑器切换）──
        if "_正方一辩稿_分析" in fname:
            if text_fallback:
                self._mw._update_status(f"{fname} 不是合法 JSON，无法作为分析结果载入")
                return True
            self.derive_debate_path(file_path)
            analysis_text = data.get("analysis", "")
            self._mw._analysis_mgr._show_analysis_page("pro", "正方", analysis_text)
            self._centre_stack.setCurrentIndex(3)
            self._mw._update_status(f"已加载正方分析: {fname}")
            return True

        elif "_反方一辩稿_分析" in fname:
            if text_fallback:
                self._mw._update_status(f"{fname} 不是合法 JSON，无法作为分析结果载入")
                return True
            self.derive_debate_path(file_path)
            analysis_text = data.get("analysis", "")
            self._mw._analysis_mgr._show_analysis_page("con", "反方", analysis_text)
            self._centre_stack.setCurrentIndex(3)
            self._mw._update_status(f"已加载反方分析: {fname}")
            return True

        # ── 自动检测新旧格式，切换到对应立场 ──
        side = None
        if "_正方一辩稿" in fname:
            side = "pro"
        elif "_反方一辩稿" in fname:
            side = "con"

        if side:
            # 如果当前已有不同立场的未保存内容，先处理切换
            if self._current_side != side:
                # 如果有内容且有未保存变化，按设置处理
                current_text = self._editor.toPlainText().strip()
                # 记录当前文字用于后续比对
                pass

            self.derive_debate_path(file_path)

            # 加载到对应数据侧
            if side == "pro":
                self.custom_glossary_pro = (
                    data.get("custom_glossary", {})
                    if isinstance(data.get("custom_glossary"), dict)
                    else {}
                )
                kws = data.get("keywords", [])
                self.keywords_pro = kws if isinstance(kws, list) else []
            else:
                self.custom_glossary_con = (
                    data.get("custom_glossary", {})
                    if isinstance(data.get("custom_glossary"), dict)
                    else {}
                )
                kws = data.get("keywords", [])
                self.keywords_con = kws if isinstance(kws, list) else []

            # 加载编辑器内容
            self._editor.blockSignals(True)
            self._editor.setPlainText(data.get("content", ""))
            self._editor.blockSignals(False)

            self._apply_glossary_highlights(self._editor)
            self._mw._structure_mgr.load_data(side)
            if self._mw._structure_mgr.current_side == side:
                self._mw._structure_mgr._refresh_tree(side)
            self._switch_side(side)
            self._on_speech_count_update(side)
            self._centre_stack.setCurrentIndex(self.CENTRE_STACK_INDEX)
            suffix = "（按纯文本载入）" if text_fallback else ""
            self._mw._update_status(
                f"已加载{self._side_label(side)}一辩稿: {fname}{suffix}"
            )
            return True

        elif "_一辩稿" in fname:
            # 兼容旧版合并的 _一辩稿.json（无正反方区分）
            self.derive_debate_path(file_path)
            cg = data.get("custom_glossary", {})
            if isinstance(cg, dict):
                self.custom_glossary_pro = (
                    cg.get("pro", {}) if isinstance(cg.get("pro", {}), dict) else {}
                )
                self.custom_glossary_con = (
                    cg.get("con", {}) if isinstance(cg.get("con", {}), dict) else {}
                )
            self._editor.setPlainText(data.get("pro_speech") or data.get("content", ""))
            self._apply_glossary_highlights(self._editor)
            self._mw._structure_mgr.load_legacy_data(data)
            kws = data.get("keywords", {})
            if isinstance(kws, dict):
                self.keywords_pro = (
                    kws.get("pro", []) if isinstance(kws.get("pro"), list) else []
                )
                self.keywords_con = (
                    kws.get("con", []) if isinstance(kws.get("con"), list) else []
                )
            self._switch_side("pro")
            self._centre_stack.setCurrentIndex(self.CENTRE_STACK_INDEX)
            self._mw._update_status(f"已加载一辩稿(旧格式): {fname}")
            return True

        return False

    # ========== 词汇索引管理 ==========

    def _toggle_glossary(self):
        """切换词汇索引开关"""
        self._glossary_enabled = not self._glossary_enabled
        edit = self._editor
        if self._glossary_enabled:
            self._apply_glossary_highlights(edit)
        else:
            text = edit.toPlainText()
            saved_pos = edit.textCursor().position()
            edit._begin_batch_update()
            edit.blockSignals(True)
            edit.setPlainText(text)
            edit.blockSignals(False)
            cursor = edit.textCursor()
            cursor.setPosition(min(saved_pos, len(text)))
            edit.setTextCursor(cursor)
            edit._end_batch_update()
            edit.set_bound_terms_cache([])
        self._mw._update_status(
            f"词汇索引: {'开启' if self._glossary_enabled else '关闭'}"
        )

    def _on_speech_context_menu(self, pos, side: str):
        """编辑一辩稿时的右键菜单。

        结构（对齐 menu_spec.html 完整态）：
            编辑动作 | 词汇索引（仅命中词） | AI 扩写（仅有选中） | 管理索引

        修复项：
            1. 右键点在未选中处时先把光标移过去，否则粘贴会落到旧光标位置；
            2. 去掉了重复的“已有索引”禁用行与重复的绑定项，来源数内联进标签；
            3. 词长阈值统一到 ``MAX_TERM_LEN``（原为 20/30/50 三套并存）；
            4. 菜单载体改为 ``components.widgets.context_menu``，不再用无样式的 QMenu。
        """
        edit = self._editor
        if edit is None:
            return
        custom_glossary = (
            self.custom_glossary_pro if side == "pro" else self.custom_glossary_con
        )

        cursor = edit.textCursor()
        if not cursor.hasSelection():
            # Qt 原生右键会移动光标，自定义菜单必须自己补上
            cursor_at = edit.cursorForPosition(pos)
            edit.setTextCursor(cursor_at)
        selected_text = cursor.selectedText().strip()

        if selected_text:
            word = selected_text[:MAX_TERM_LEN].strip()
        else:
            word, _, _ = self._get_word_under_cursor(edit, edit.textCursor().position())
            word = (word or "").strip()
        has_word = 1 <= len(word) <= MAX_TERM_LEN

        items = self._build_edit_menu_items(edit)

        if has_word:
            items.append(sep())
            entry = custom_glossary.get(word)
            if entry is None:
                items.append(
                    MenuItem(
                        "绑定资料/便签作为来源…",
                        icon="link.svg",
                        tooltip=f"为「{word}」创建索引并绑定资料或便签",
                        on_click=lambda w=word, s=side: self._bind_source_for_term(w, s),
                    )
                )
            else:
                source_count = 0
                if isinstance(entry, dict):
                    source_count = len(entry.get("sources", []))
                bind_label = (
                    f"绑定资料/便签（{source_count} 个来源）…"
                    if source_count
                    else "绑定资料/便签…"
                )
                items.append(
                    MenuItem(
                        bind_label,
                        icon="link.svg",
                        tooltip=f"为「{word}」增加资料或便签来源",
                        on_click=lambda w=word, s=side: self._bind_source_for_term(w, s),
                    )
                )
                delete_tip = f"删除「{word}」的自定义索引"
                if source_count:
                    delete_tip += f"，同时解除 {source_count} 个来源绑定"
                items.append(
                    MenuItem(
                        "删除索引",
                        icon="trash.svg",
                        tooltip=delete_tip,
                        on_click=lambda w=word, s=side: self._delete_custom_glossary(w, s),
                    )
                )

        if selected_text:
            items.append(sep())
            items.append(
                MenuItem(
                    f"AI 扩写「{selected_text}」",
                    icon="analysis.svg",
                    # 标签会被底座末尾省略，全文（含超长选区）靠 tooltip 兜
                    tooltip=f"AI 扩写选中文本（{len(selected_text)} 字）",
                    on_click=lambda t=selected_text: self._mw._on_ai_expand_request(
                        edit, side, t
                    ),
                )
            )

        items.append(sep())
        items.append(
            MenuItem(
                f"管理自定义索引（共 {len(custom_glossary)} 条）",
                icon="definition.svg",
                on_click=lambda s=side: self._manage_custom_glossary(s),
            )
        )

        show_menu(edit.viewport(), pos, items)

    @staticmethod
    def _build_edit_menu_items(edit) -> list:
        """剪切/复制/粘贴/撤销/全选——补回被 CustomContextMenu 顶掉的编辑动作。"""
        read_only = edit.isReadOnly()
        has_selection = edit.textCursor().hasSelection()
        clipboard_has_text = bool(QApplication.clipboard().text())
        has_text = bool(edit.toPlainText())
        can_undo = edit.document().isUndoAvailable()

        return [
            MenuItem(
                "剪切",
                icon="cut.svg",
                shortcut="Ctrl+X",
                enabled=has_selection and not read_only,
                on_click=edit.cut,
            ),
            MenuItem(
                "复制",
                icon="copy.svg",
                shortcut="Ctrl+C",
                enabled=has_selection,
                on_click=edit.copy,
            ),
            MenuItem(
                "粘贴",
                icon="paste.svg",
                shortcut="Ctrl+V",
                enabled=clipboard_has_text and not read_only,
                on_click=edit.paste,
            ),
            sep(),
            MenuItem(
                "撤销",
                icon="undo.svg",
                shortcut="Ctrl+Z",
                enabled=can_undo,
                on_click=edit.undo,
            ),
            MenuItem(
                "全选",
                icon="select_all.svg",
                shortcut="Ctrl+A",
                enabled=has_text,
                on_click=edit.selectAll,
            ),
        ]

    def _get_word_under_cursor(self, edit, pos: int) -> tuple:
        return self._glossary._get_word_under_cursor(edit, pos)

    def _apply_glossary_highlights(self, edit):
        self._glossary._apply_glossary_highlights(edit)

    def _schedule_glossary_refresh(self, edit):
        self._glossary._schedule_glossary_refresh(edit)

    # ========== 自定义词汇索引对话框 ==========

    def _add_custom_glossary(self, word: str, side: str):
        self._glossary._add_custom_glossary(word, side)

    def _edit_custom_glossary(self, word: str, side: str):
        self._glossary._edit_custom_glossary(word, side)

    def _delete_custom_glossary(self, word: str, side: str):
        self._glossary._delete_custom_glossary(word, side)

    def _manage_custom_glossary(self, side: str):
        self._glossary._manage_custom_glossary(side)

    def _manage_edit_selected(self, list_widget, side: str, parent_dialog: QDialog):
        self._glossary._manage_edit_selected(list_widget, side, parent_dialog)

    def _manage_delete_selected(self, list_widget, side: str, parent_dialog: QDialog):
        self._glossary._manage_delete_selected(list_widget, side, parent_dialog)

    def _manage_clear_all(self, side: str, parent_dialog: QDialog):
        self._glossary._manage_clear_all(side, parent_dialog)

    # ========== 关键词卡片管理 ==========

    def _refresh_keyword_bar(self, side: str):
        self._keyword._refresh_keyword_bar(side)

    def _add_keyword_dialog(self, side: str):
        self._keyword._add_keyword_dialog(side)

    def _edit_keyword_dialog(self, side: str, idx: int):
        self._keyword._edit_keyword_dialog(side, idx)

    def _delete_keyword(self, side: str, idx: int):
        self._keyword._delete_keyword(side, idx)

    def _save_keywords_to_file(self, side: str):
        self._keyword._save_keywords_to_file(side)

    # ── .stardebate 编辑器集成 ────────────────────────────────────

    def load_stardebate_data(self, side: str, data: dict):
        self._io.load_stardebate_data(side, data)

    def get_current_data(self) -> dict | None:
        return self._io.get_current_data()

    def get_current_side(self) -> str:
        return self._side_switch.get_current_side()

    # ── 段落公共 API（供 debate_claw 插件等外部模块使用）──

    def get_paragraphs(self, side: str) -> list:
        """获取指定侧的段落数据。

        Args:
            side: "pro" 或 "con"

        Returns:
            list[dict]: paragraphs 数组，格式见 paragraph_manager.py
        """
        return self.paragraphs_pro if side == "pro" else self.paragraphs_con

    def get_paragraph_context_text(self, side: str) -> str:
        """获取段落结构的 AI 上下文摘要文本。"""
        paras = self.get_paragraphs(side)
        return get_paragraph_context(paras)

    def apply_paragraph_diff(
        self, side: str, paragraph_id: str, new_texts: list,
    ) -> str:
        """接受 AI diff 后更新指定段落并重建 content 文本。

        Args:
            side: "pro" 或 "con"
            paragraph_id: 目标段落 id/slug
            new_texts: 替换后的子段落数组 (list[str])

        Returns:
            str: 重建后的完整 content 文本
        """
        if side == "pro":
            paragraphs = self.paragraphs_pro
        else:
            paragraphs = self.paragraphs_con

        updated = update_paragraph_text(paragraphs, paragraph_id, new_texts)
        if side == "pro":
            self.paragraphs_pro = updated
        else:
            self.paragraphs_con = updated

        # 重建 content
        content = rebuild_content_from_paragraphs(updated)

        # 同步到编辑器
        edit = self.edit_pro_speech if side == "pro" else self.edit_con_speech
        edit.setPlainText(content)
        self._apply_glossary_highlights(edit)

        label = self._side_label(side)
        self._mw._update_status(f"已更新{label}一辩稿段落 [{paragraph_id}]")

        return content
