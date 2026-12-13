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
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QDialog, QTextBrowser, QFrame, QApplication, QLineEdit, QCheckBox,
    QButtonGroup,
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QTextCursor, QKeySequence
from PyQt5.QtWidgets import QShortcut

from components.dialogs.popup_dialog import CustomDialog
from components.theme.theme_colors import tc
from components.widgets.context_menu import MenuItem, sep, show_menu
from components.widgets.star_button import StarButton
from components.widgets.title_bar import TitleBar
from components.undo.undo_commands import TextEditCommandMerger
from components.resources.icon_loader import load_common_icon, common_icon_path

from .speech_editor_widget import SpeechEditor
from .speech_model import SpeechEditorModel, read_speech_record
from .hover_card import HoverCard
from .outline import (
    build_outline_context,
    insert_titles_by_blank_lines,
    outline_paragraphs,
    parse_outline,
)
from .export_preview_dialog import ExportPreviewDialog
from .services.side_switch_service import SideSwitchService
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
        # 下面的 paragraphs_* / custom_glossary_* / _current_side 均以 property
        # 代理到本模型，因此既有的读写代码与外部调用方（ui_assembly 捕获容器引用）
        # 语义完全不变。keywords_* 已在 v6.9.0 整体下线。
        self.model = SpeechEditorModel()

        # ---- 两侧正文缓存 ----
        # 另一侧没有常驻编辑器（edit_pro_speech / edit_con_speech 是同一个控件），
        # 它的正文只能住在这里；由 io 服务在载入 / 保存 / 切换时维护。
        self._content_by_side: dict[str, str] = {}

        # ---- 职责簇（无状态协作对象，状态只住在 self.model 与本类控件上）----
        self._side_switch = SideSwitchService(self)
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
        self._lbl_word: QLabel | None = None  # 字数统计（兼容别名，指向 HUD 标签）
        self._empty_placeholder: QWidget | None = None  # 空状态占位

        # ---- 稿纸流新控件 ----
        self._lbl_stats: QLabel | None = None      # 本节/全文/口播时长 HUD
        self._chip_save: QLabel | None = None      # 保存状态 chip
        self._side_dot: QLabel | None = None       # 立场色点
        self._notice_bar: QWidget | None = None    # 未加标题提示条
        self._notice_label: QLabel | None = None
        self._find_bar: QWidget | None = None      # 查找栏
        self._find_input = None
        self._lbl_find_count: QLabel | None = None
        self._chk_find_scope = None
        self._scope_group = None
        self._scope_buttons: dict = {}
        self._lbl_scope: QLabel | None = None
        self._ai_scope = "本节"                     # AI/统计作用域：整篇 / 本节 / 选中

        # 自动写盘：停止输入 2s 后静默保存（与「切换文件时自动保存」是两件事）
        self._autosave_on = True
        self._autosave_timer = QTimer()
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(2000)
        self._autosave_timer.timeout.connect(self._on_autosave_timeout)

        # ---- 向后兼容别名（指向单编辑器）----
        self.edit_pro_speech: SpeechEditor | None = None
        self.edit_con_speech: SpeechEditor | None = None
        self.speech_tabs = None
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

    def refresh_editor_theme(self):
        """主题热切换后重刷高亮颜色与 gutter 绘制。"""
        if self._editor is not None:
            self._editor.refresh_theme()
        if self._chip_save is not None:
            self._set_chip_state(self._chip_save.property("state") or "idle")
        # 主题切换会换字体/字号，按新字体重新量一遍控件宽度
        self._refit_controls()
        # 路径图标按新主题色重渲（StarButton 内部矢量渲染）
        for btn in (getattr(self, "btn_back_to_detail", None),
                    getattr(self, "_btn_find", None),
                    getattr(self, "_btn_focus", None),
                    getattr(self, "_btn_glossary", None),
                    getattr(self, "_btn_find_prev", None),
                    getattr(self, "_btn_find_next", None),
                    getattr(self, "_btn_find_close", None)):
            if btn is not None:
                btn.refresh_icon()

    def apply_editor_preferences(self):
        """从设置页同步行距、口播语速、标记隐藏与停笔自动保存。"""
        editor = self._editor
        if editor is None:
            return
        cfg = {}
        try:
            cfg = self._mw._app_cfg.load_full_config() or {}
        except Exception:
            cfg = {}
        editor.set_line_height_preset(cfg.get("reading_line_height", "标准"))
        editor.set_chars_per_minute(cfg.get("speech_reading_speed", 250))
        editor.set_hide_marks(cfg.get("hide_heading_marks", True))
        self._autosave_on = bool(cfg.get("auto_save_typing", True))
        if not self._autosave_on and self._autosave_timer is not None:
            self._autosave_timer.stop()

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
        """构建「稿纸流」一辩稿页面（centre_stack 第2页），返回 page_speech

        行高与间距对齐设计稿 ``speech-editor-variants.html`` 的 A 版，
        页面本身铺满中央区（不限宽）；控件高度取设计稿值，宽度一律按
        实际生效字体实时测量，不写死像素（否则换字体/高 DPI 就裁字）。

        ┌─────── #speechPage 铺满中央区, padding 16/12/16/12 ───────┐
        │ Row A 30  返回 · 保存状态 · 查找 · 专注 · 索引         │
        │ Row B 30  立场 · 本节/全文字数 · 口播时长             │
        │ Row C 40  未加标题提示条（条件）                       │
        │ Row D     稿纸编辑区（序号槽 40px + 正文，min 400）     │
        │ Row E 40  查找栏（条件）                              │
        │ Row F 32  保存 · AI 作用域 · 本次字数 · 分析/导出      │
        └───────────────────────────────────────────────────┘
        """
        page_speech = QWidget()
        page_speech.setObjectName("speechPage")
        speech_layout = QVBoxLayout(page_speech)
        speech_layout.setSpacing(8)
        speech_layout.setContentsMargins(16, 12, 16, 12)

        speech_layout.addLayout(self._build_row_a())
        speech_layout.addLayout(self._build_row_b())

        self._notice_bar = self._build_notice_bar()
        speech_layout.addWidget(self._notice_bar)

        speech_layout.addWidget(self._build_editor_area(), 1)

        self._find_bar = self._build_find_bar()
        speech_layout.addWidget(self._find_bar)

        speech_layout.addLayout(self._build_row_f())

        self._centre_stack.addWidget(page_speech)
        self._page = page_speech
        self._wire_shortcuts()
        self.apply_editor_preferences()
        QTimer.singleShot(0, self._refresh_notice_bar)
        # QSS 字体晚于 setFont 生效，polish 后必须再量一次，否则按钮仍按
        # 构造期字体算宽度，文字会被裁掉（见规则 05：禁按点数估算像素）。
        QTimer.singleShot(0, self._refit_controls)
        return page_speech

    def _refit_controls(self):
        """polish / 主题切换后按当前生效字体重新测量所有自适应控件。"""
        page = getattr(self, "_page", None)
        if page is None:
            return
        for btn in page.findChildren(StarButton):
            refit = getattr(btn, "refit", None)
            if refit is not None:
                refit()
        for label in (
            getattr(self, "_chip_save", None),
            getattr(self, "_lbl_find_count", None),
        ):
            if label is not None:
                label.updateGeometry()

    # ── Row A：工具条 ───────────────────────────────────

    def _build_row_a(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self.btn_back_to_detail = StarButton(
            "返回辩论详情", ratio_h=0.75, text_align=Qt.AlignLeft
        )
        back_path = common_icon_path("back.svg")
        if os.path.isfile(back_path):
            self.btn_back_to_detail.setIcon(back_path)
        self.btn_back_to_detail.setFixedHeightAutoWidth(30)
        self.btn_back_to_detail.clicked.connect(
            lambda: self._centre_stack.setCurrentIndex(1)
        )
        row.addWidget(self.btn_back_to_detail)
        row.addStretch()

        # 保存状态 chip：未修改 / 未保存 / 已保存
        self._chip_save = QLabel("未修改")
        self._chip_save.setObjectName("speechSaveChip")
        # 宽度下限取设计稿 92，实际随文字变长（不能写死，否则换字体就裁字）
        self._chip_save.setMinimumWidth(92)
        self._chip_save.setFixedHeight(24)
        self._chip_save.setAlignment(Qt.AlignCenter)
        self._chip_save.setProperty("state", "idle")
        row.addWidget(self._chip_save)

        self._btn_find = self._make_tool_button("查找", "search.svg", 88)
        self._btn_find.clicked.connect(lambda: self._toggle_find_bar())
        row.addWidget(self._btn_find)

        self._btn_focus = self._make_tool_button("专注", "focus.svg", 72, checkable=True)
        self._btn_focus.toggled.connect(self._on_focus_toggled)
        row.addWidget(self._btn_focus)

        self._btn_glossary = self._make_tool_button(
            "索引", "index.svg", 72, checkable=True, checked=True
        )
        self._btn_glossary.setToolTip("切换辩论词汇索引标记\n开启后索引词显示淡黄底与点状下划线")
        self._btn_glossary.clicked.connect(self._toggle_glossary)
        row.addWidget(self._btn_glossary)
        return row

    def _make_tool_button(self, text, svg_name, width, checkable=False, checked=False):
        """工具按钮：高度锁 30，宽度取 max(设计稿宽度, 文字实际所需)。"""
        btn = StarButton(
            text, ratio_h=0.75, text_align=Qt.AlignLeft,
            checkable=checkable, checked=checked, icon_size=14,
        )
        icon_path = common_icon_path(svg_name)
        if os.path.isfile(icon_path):
            btn.setIcon(icon_path)
        btn.setFixedHeightAutoWidth(30)
        btn.setMinimumWidth(width)
        return btn

    # ── Row B：标题行 + 统计 ────────────────────────────

    def _build_row_b(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self._side_dot = QLabel()
        self._side_dot.setObjectName("speechSideDot")
        self._side_dot.setFixedSize(8, 8)
        self._side_dot.setProperty("side", "pro")
        row.addWidget(self._side_dot)

        self._lbl_side = QLabel("正方一辩稿")
        self._lbl_side.setObjectName("speechDocTitle")
        row.addWidget(self._lbl_side)
        row.addStretch()

        self._lbl_stats = QLabel("本节 —  ·  全文 0 字  ·  约 0:00")
        self._lbl_stats.setObjectName("speechDocStats")
        row.addWidget(self._lbl_stats)

        # 向后兼容：旧代码读 _lbl_word
        self._lbl_word = self._lbl_stats
        self._lbl_word_pro = self._lbl_stats
        self._lbl_word_con = self._lbl_stats
        return row

    # ── Row C：未加标题提示条 ───────────────────────────

    def _build_notice_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("speechNotice")
        bar.setFixedHeight(40)
        bar.setVisible(False)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(8)

        icon = QLabel()
        icon.setObjectName("speechNoticeIcon")
        icon.setFixedSize(15, 15)
        warn = load_common_icon("warning.svg", size=15)
        if warn is not None:
            icon.setPixmap(warn.pixmap(15, 15))
        layout.addWidget(icon)

        self._notice_label = QLabel("检测到正文未加标题")
        self._notice_label.setObjectName("speechNoticeText")
        layout.addWidget(self._notice_label)
        layout.addStretch()

        self._btn_split_titles = StarButton("按空行分段", ratio_h=0.75)
        self._btn_split_titles.setFixedHeightAutoWidth(26)
        self._btn_split_titles.setMinimumWidth(96)
        self._btn_split_titles.clicked.connect(self._apply_blank_line_titles)
        layout.addWidget(self._btn_split_titles)

        self._btn_ignore_notice = StarButton("忽略", ratio_h=0.75)
        self._btn_ignore_notice.setFixedHeightAutoWidth(26)
        self._btn_ignore_notice.setMinimumWidth(56)
        self._btn_ignore_notice.clicked.connect(lambda: bar.setVisible(False))
        layout.addWidget(self._btn_ignore_notice)
        return bar

    # ── Row D：稿纸编辑区 ───────────────────────────────

    def _build_editor_area(self) -> QWidget:
        self._editor = SpeechEditor()
        self._merger = TextEditCommandMerger(self._editor, self._undo_stack, self._editor)
        self._merger.start()
        self._editor.setObjectName("speechEditor")
        self._editor.setPlaceholderText("用 # 标题 分节，例如：\n# 开篇立论\n\n主席、评委、各位观众，大家好。")
        self._editor.setContextMenuPolicy(Qt.CustomContextMenu)
        self._editor.customContextMenuRequested.connect(
            lambda pos: self._on_speech_context_menu(pos, self._current_side)
        )

        self._editor.textChanged.connect(self._on_editor_changed)
        self._editor.outline_changed.connect(self._on_outline_changed)
        self._editor.cursorPositionChanged.connect(self._update_scope_label)
        self._editor.selectionChanged.connect(self._update_scope_label)

        # 向后兼容别名
        self.edit_pro_speech = self._editor
        self.edit_con_speech = self._editor

        # 左栏结构树退化为「只读大纲」：由正文标题行驱动，点击跳转
        structure_mgr = getattr(self._mw, "_structure_mgr", None)
        if structure_mgr is not None and hasattr(structure_mgr, "set_outline_provider"):
            structure_mgr.set_outline_provider(self._outline_for_side)
            structure_mgr.set_outline_jump_handler(self._on_outline_jump)
        return self._editor

    def _outline_for_side(self, side: str):
        """给左栏大纲提供当前侧的正文大纲；非当前侧返回 None（用缓存）。"""
        if self._editor is None or side != self._current_side:
            return None
        return self._editor.outline()

    def _on_outline_jump(self, section_id: str):
        if self._editor is not None:
            self._editor.goto_section(section_id)

    # ── Row E：查找栏 ───────────────────────────────────

    def _build_find_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("speechFindBar")
        bar.setFixedHeight(40)
        bar.setVisible(False)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(8)

        self._find_input = QLineEdit()
        self._find_input.setObjectName("speechFindInput")
        self._find_input.setFixedSize(240, 30)
        self._find_input.setPlaceholderText("查找…")
        self._find_input.textChanged.connect(self._on_find_text_changed)
        self._find_input.returnPressed.connect(lambda: self._find_step(forward=True))
        layout.addWidget(self._find_input)

        self._btn_find_prev = StarButton("", ratio_h=0.75, icon_size=13)
        _prev_icon = common_icon_path("chevron_up.svg")
        if os.path.isfile(_prev_icon):
            self._btn_find_prev.setIcon(_prev_icon)
        self._btn_find_prev.setFixedSize(24, 24)
        self._btn_find_prev.setToolTip("上一个")
        self._btn_find_prev.clicked.connect(lambda: self._find_step(forward=False))
        layout.addWidget(self._btn_find_prev)

        self._btn_find_next = StarButton("", ratio_h=0.75, icon_size=13)
        _next_icon = common_icon_path("chevron_down.svg")
        if os.path.isfile(_next_icon):
            self._btn_find_next.setIcon(_next_icon)
        self._btn_find_next.setFixedSize(24, 24)
        self._btn_find_next.setToolTip("下一个")
        self._btn_find_next.clicked.connect(lambda: self._find_step(forward=True))
        layout.addWidget(self._btn_find_next)

        self._lbl_find_count = QLabel("0/0")
        self._lbl_find_count.setObjectName("speechFindCount")
        self._lbl_find_count.setMinimumWidth(34)
        layout.addWidget(self._lbl_find_count)

        self._chk_find_scope = QCheckBox("仅本节")
        self._chk_find_scope.setObjectName("speechFindScope")
        self._chk_find_scope.setChecked(True)
        self._chk_find_scope.toggled.connect(lambda _: self._on_find_text_changed())
        layout.addWidget(self._chk_find_scope)

        layout.addStretch()
        self._btn_find_close = StarButton("", ratio_h=0.75, icon_size=13)
        _close_icon = common_icon_path("close.svg")
        if os.path.isfile(_close_icon):
            self._btn_find_close.setIcon(_close_icon)
        self._btn_find_close.setFixedSize(28, 28)
        self._btn_find_close.setToolTip("关闭查找")
        self._btn_find_close.clicked.connect(lambda: self._toggle_find_bar(False))
        layout.addWidget(self._btn_find_close)
        return bar

    # ── Row F：底部操作行 ───────────────────────────────

    def _build_row_f(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self._btn_save = StarButton(
            "保存", ratio_h=0.75, accent=tc("accent_blue")
        )
        self._btn_save.setFixedHeightAutoWidth(32)
        self._btn_save.setMinimumWidth(96)
        self._btn_save.clicked.connect(lambda: self._on_save_speech(self._current_side))
        row.addWidget(self._btn_save)

        # AI / 统计作用域：整篇 · 本节 · 选中（互斥由 _on_scope_changed 控制，
        # StarButton 不是 QAbstractButton，不能用 QButtonGroup 托管）
        self._scope_group = None
        seg = QFrame()
        seg.setObjectName("speechScopeSeg")
        seg.setMinimumWidth(216)
        seg.setFixedHeight(30)
        seg_layout = QHBoxLayout(seg)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)
        self._scope_buttons = {}
        for index, name in enumerate(("整篇", "本节", "选中")):
            btn = StarButton(name, ratio_h=0.6, checkable=True, checked=(name == "本节"))
            btn.setObjectName("speechScopeBtn")
            btn.setFixedHeightAutoWidth(22)
            btn.clicked.connect(lambda n=name: self._on_scope_changed(n))
            seg_layout.addWidget(btn)
            self._scope_buttons[name] = btn
        self._ai_scope = "本节"
        row.addWidget(seg)

        self._lbl_scope = QLabel("本次约 0 字")
        self._lbl_scope.setObjectName("speechScopeCount")
        row.addWidget(self._lbl_scope)
        row.addStretch()

        btn_view = StarButton("查看分析", ratio_h=0.75)
        btn_view.setFixedHeightAutoWidth(32)
        btn_view.setMinimumWidth(104)
        btn_view.clicked.connect(lambda: self._mw._analysis_mgr.view_analysis(self._current_side))
        self._btn_view = btn_view
        row.addWidget(btn_view)

        btn_ai = StarButton("AI分析", ratio_h=0.75)
        btn_ai.setFixedHeightAutoWidth(32)
        btn_ai.setMinimumWidth(88)
        btn_ai.clicked.connect(lambda: self._mw._analysis_mgr.start_analysis(self._current_side))
        self._btn_ai = btn_ai
        row.addWidget(btn_ai)

        btn_export = StarButton("预览导出", ratio_h=0.75)
        btn_export.setFixedHeightAutoWidth(32)
        btn_export.setMinimumWidth(104)
        btn_export.setToolTip("预览一辩稿导出效果并导出为 .docx / .pdf")
        btn_export.clicked.connect(self._on_open_export_preview)
        self._btn_export = btn_export
        row.addWidget(btn_export)
        return row

    def _wire_shortcuts(self):
        """Ctrl+S 保存 / Ctrl+F 查找 / Ctrl+Shift+F 专注 / Alt+↑↓ 整节移动。"""
        for seq, handler in (
            ("Ctrl+S", lambda: self._on_save_speech(self._current_side)),
            ("Ctrl+F", lambda: self._toggle_find_bar(True)),
            ("Ctrl+Shift+F", lambda: self._btn_focus.toggle()),
        ):
            shortcut = QShortcut(QKeySequence(seq), self._editor)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(handler)

        for seq, delta in (("Alt+Up", -1), ("Alt+Down", 1)):
            shortcut = QShortcut(QKeySequence(seq), self._editor)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda d=delta: self._move_section(d))

    # ── 编辑器事件 ─────────────────────────────────────

    def _on_editor_changed(self):
        """编辑内容变化：字数、脏标记、自动写盘、AI 作用域。"""
        side = self._current_side
        self._on_speech_count_update(side)
        self._update_scope_label()
        self._set_chip_state("unsaved")
        self._refresh_notice_bar()
        if self._autosave_on and self._autosave_timer is not None:
            self._autosave_timer.start()

    def _on_outline_changed(self):
        """大纲变化：刷 HUD / 作用域字数，并把最新大纲推给左栏只读面板。

        v6.9.0 起段落不再回写模型缓存（``paragraphs_pro/con`` 只是恒空的兼容槽位），
        取段落一律走 ``get_paragraphs()`` 的大纲派生。
        """
        if self._editor is None:
            return
        self._update_hud()
        self._update_scope_label()
        self._notify_outline_panel()

    def _update_hud(self):
        if self._editor is None or self._lbl_stats is None:
            return
        outline = self._editor.outline()
        section = self._editor.current_section()
        section_name = section.name if section else "—"
        self._lbl_stats.setText(
            f"本节 {section_name}  ·  全文 {outline.total_chars} 字  ·  "
            f"约 {outline.duration(self._editor.chars_per_minute)}"
        )

    def _update_scope_label(self):
        if self._editor is None or self._lbl_scope is None:
            return
        chars = self._editor.section_scope_chars(self._ai_scope)
        self._lbl_scope.setText(f"本次约 {chars} 字")
        self._update_hud()

    def _on_scope_changed(self, name: str):
        self._ai_scope = name
        for label, btn in self._scope_buttons.items():
            btn.setChecked(label == name)
        self._update_scope_label()

    def ai_context_scope(self) -> tuple:
        """返回 (作用域名, 本次要投喂的正文)，供 AI 面板构造 prompt。"""
        if self._editor is None:
            return self._ai_scope, ""
        return self._ai_scope, self._editor.scope_text(self._ai_scope)

    def _on_focus_toggled(self, checked: bool):
        if self._editor is not None:
            self._editor.set_focus_mode(checked)

    def _move_section(self, delta: int):
        if self._editor is None:
            return
        if self._editor.move_current_section(delta):
            self._mw._update_status("已移动当前节" if delta > 0 else "已上移当前节")
            self._set_chip_state("unsaved")
            if self._autosave_timer is not None:
                self._autosave_timer.start()

    # ── 保存状态 ───────────────────────────────────────

    def _set_chip_state(self, state: str):
        if self._chip_save is None:
            return
        texts = {"idle": "未修改", "unsaved": "● 未保存", "saved": "✓ 已保存"}
        self._chip_save.setText(texts.get(state, "未修改"))
        self._chip_save.setProperty("state", state)
        self._chip_save.style().unpolish(self._chip_save)
        self._chip_save.style().polish(self._chip_save)

    def _on_autosave_timeout(self):
        if not self._autosave_on or self._editor is None or not self._mw.current_debate_path:
            return
        self._io._on_save_speech(self._current_side, silent=True)
        self._set_chip_state("saved")

    def mark_saved(self):
        self._set_chip_state("saved")

    # ── 未加标题提示条 ─────────────────────────────────

    def _refresh_notice_bar(self):
        if self._notice_bar is None or self._editor is None:
            return
        outline = self._editor.outline()
        text = self._editor.toPlainText().strip()
        if not outline.has_headings and text:
            blocks = max(1, len([b for b in text.split("\n\n") if b.strip()]))
            self._notice_label.setText(f"检测到 {blocks} 段正文未加标题")
            self._notice_bar.setVisible(True)
        else:
            self._notice_bar.setVisible(False)

    def _apply_blank_line_titles(self):
        if self._editor is None:
            return
        new_text = insert_titles_by_blank_lines(self._editor.toPlainText())
        self._replace_document(new_text)
        self._mw._update_status("已按空行分段写入标题行")

    def _replace_document(self, new_text: str):
        """整体替换正文但保留一次撤销（走 QUndo 栈而不是 setPlainText）。"""
        if self._editor is None or new_text == self._editor.toPlainText():
            return
        cursor = self._editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.Document)
        cursor.insertText(new_text)
        cursor.endEditBlock()
        self._editor.setTextCursor(cursor)
        self._editor.refresh_outline()
        self._refresh_notice_bar()

    def _notify_outline_panel(self):
        """把最新大纲推给左栏结构树（只读大纲视图）。"""
        try:
            manager = self._mw._structure_mgr
            if hasattr(manager, "refresh_from_outline"):
                manager.refresh_from_outline(self._editor.outline())
        except Exception:
            pass

    # ── 查找 ───────────────────────────────────────────

    def _toggle_find_bar(self, show: bool | None = None):
        if self._find_bar is None:
            return
        visible = (not self._find_bar.isVisible()) if show is None else bool(show)
        self._find_bar.setVisible(visible)
        if visible:
            cursor = self._editor.textCursor()
            if cursor.hasSelection():
                self._find_input.setText(cursor.selectedText())
            self._find_input.setFocus()
            self._find_input.selectAll()
            self._on_find_text_changed()
        else:
            self._editor.setFocus()

    def _find_scope_range(self) -> tuple:
        text = self._editor.toPlainText()
        if not self._chk_find_scope.isChecked():
            return 0, len(text)
        section = self._editor.current_section()
        if section is None:
            return 0, len(text)
        return section.body_start, section.char_end

    def _on_find_text_changed(self):
        needle = self._find_input.text()
        if not needle:
            self._lbl_find_count.setText("0/0")
            return
        text = self._editor.toPlainText()
        start, end = self._find_scope_range()
        count = text.count(needle, start, end) if start < end else 0
        self._lbl_find_count.setText(f"0/{count}" if count else "0/0")

    def _find_step(self, forward: bool):
        needle = self._find_input.text()
        if not needle:
            return
        text = self._editor.toPlainText()
        start, end = self._find_scope_range()
        cursor = self._editor.textCursor()
        if forward:
            idx = text.find(needle, max(cursor.selectionEnd(), start), end)
            if idx == -1:
                idx = text.find(needle, start, end)
        else:
            idx = text.rfind(needle, start, max(cursor.selectionStart() - 1, start))
            if idx == -1:
                idx = text.rfind(needle, start, end)
        if idx == -1:
            self._lbl_find_count.setText("0/0")
            return
        hit = QTextCursor(self._editor.document())
        hit.setPosition(idx)
        hit.setPosition(idx + len(needle), QTextCursor.KeepAnchor)
        self._editor.setTextCursor(hit)
        self._editor.centerCursor()
        total = text.count(needle, start, end) if start < end else 0
        index = text.count(needle, start, idx) + 1
        self._lbl_find_count.setText(f"{index}/{total}")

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
            else:
                self.custom_glossary_con = (
                    data.get("custom_glossary", {})
                    if isinstance(data.get("custom_glossary"), dict)
                    else {}
                )

            # 加载编辑器内容
            self._editor.blockSignals(True)
            self._editor.setPlainText(data.get("content", ""))
            self._editor.blockSignals(False)

            self._apply_glossary_highlights(self._editor)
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
            self._switch_side("pro")
            self._centre_stack.setCurrentIndex(self.CENTRE_STACK_INDEX)
            self._mw._update_status(f"已加载一辩稿(旧格式): {fname}")
            return True

        return False

    # ========== 词汇索引管理 ==========

    def _toggle_glossary(self):
        """切换词汇索引开关（不再改写文档，只让高亮器生效/失效）。"""
        self._glossary_enabled = not self._glossary_enabled
        edit = self._editor
        if edit is None:
            return
        if self._glossary_enabled:
            self._apply_glossary_highlights(edit)
        else:
            edit.set_glossary_terms({})
            edit.set_bound_terms_cache([])
        if self._btn_glossary is not None:
            self._btn_glossary.setChecked(self._glossary_enabled)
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

    # ── .stardebate 编辑器集成 ────────────────────────────────────

    def load_stardebate_data(self, side: str, data: dict):
        self._io.load_stardebate_data(side, data)

    def get_current_data(self) -> dict | None:
        return self._io.get_current_data()

    def get_current_side(self) -> str:
        return self._side_switch.get_current_side()

    # ── 两侧正文 / 大纲（AI 投喂与 diff 的唯一入口）──

    def _monitor(self, monitor_type: str, message: str, *, target: str = "",
                 value: str = "", success: bool = True):
        """向起居注投递一条监视日志（失败静默，绝不影响主流程）。"""
        try:
            from workers.diagnostics.debug_console.debug_monitor_manager import (
                DebugMonitorManager,
            )
            mgr = DebugMonitorManager.instance()
            if mgr and mgr.is_monitor_enabled(monitor_type):
                mgr._emit_monitor_log(
                    monitor_type, message, target=target, value=value,
                    success=success,
                )
        except Exception:
            pass

    def side_content(self, side: str) -> str:
        """按 side 取正文。

        当前侧永远读编辑器（未保存的修改也要能被 AI 看到）；另一侧读缓存，
        缓存缺失时回落到磁盘。缓存由 io 服务在载入 / 保存 / 切换时维护。
        """
        editor = self._editor
        if editor is not None and side == self._current_side:
            return editor.toPlainText()
        cached = self._content_by_side.get(side)
        if cached is not None:
            return cached
        text = self._io.read_side_content(side)
        self._content_by_side[side] = text
        self._monitor(
            "variable_watch",
            f"另一侧正文回填磁盘 side={side} len={len(text)}",
            target="_content_by_side", value=side,
        )
        return text

    def side_outline(self, side: str):
        """按 side 取大纲：当前侧用编辑器实时解析，另一侧由缓存正文解析。"""
        editor = self._editor
        if editor is not None and side == self._current_side:
            return editor.outline()
        return parse_outline(self.side_content(side))

    # ── 段落公共 API（供 debate_claw 插件等外部模块使用）──

    def get_paragraphs(self, side: str) -> list:
        """获取指定侧的段落数据（由大纲派生，不再走等分启发式）。

        Args:
            side: "pro" 或 "con"

        Returns:
            list[dict]: paragraphs 数组，形状与旧插件契约一致
        """
        return outline_paragraphs(self.side_outline(side))

    def get_paragraph_context_text(self, side: str) -> str:
        """获取 AI 常驻上下文（大纲级，不包含正文）。

        两侧统一走 outline：一节一行（id + 名称 + 字数 + 时长），
        正文由 ``read_speech_paragraph(id)`` 按需读取。
        """
        editor = self._editor
        current_id = ""
        if editor is not None and side == self._current_side:
            section = editor.current_section()
            current_id = section.id if section else ""
        cpm = editor.chars_per_minute if editor is not None else 250
        outline = self.side_outline(side)
        self._monitor(
            "ai_watch",
            f"AI 大纲投喂 side={side} 节数={len(outline.sections)}",
            target="get_paragraph_context_text", value=side,
            success=bool(outline.sections),
        )
        return build_outline_context(outline, cpm, current_id=current_id)

    def read_speech_paragraph(self, paragraph_id: str, side: str = "") -> str:
        """AI 工具接口：按 id 读取单节正文（不带标题行、不带 ``#``）。"""
        side = side or self._current_side
        section = self.side_outline(side).find(paragraph_id)
        body = section.body.strip() if section is not None else ""
        self._monitor(
            "ai_watch",
            f"AI 读取单节 side={side} id={paragraph_id} 命中={section is not None}",
            target="read_speech_paragraph", value=paragraph_id,
            success=section is not None,
        )
        return body

    def apply_paragraph_diff(
        self, side: str, paragraph_id: str, new_texts: list,
    ) -> str:
        """接受 AI diff 后更新指定节的正文（保留 ``# 标题`` 行）。

        v6.9.0 之前这里用 ``rebuild_content_from_paragraphs`` 重建全文，
        而段落模型不含标题行，会直接把大纲结构冲掉。现在改为只替换目标节的
        body 区间，标题行、其他节与尾部空白全部原样保留。

        Args:
            side: "pro" 或 "con"
            paragraph_id: 目标节 id
            new_texts: 替换后的子段落数组 (list[str])

        Returns:
            str: 替换后的完整 content 文本
        """
        edit = self._editor
        if edit is None:
            self._monitor(
                "ai_watch", "AI diff 应用失败：编辑器未初始化",
                target="apply_paragraph_diff", value=paragraph_id, success=False,
            )
            return ""
        if side != self._current_side:
            # 另一侧没有常驻编辑器，不能把当前侧文档当成它的正文改写。
            self._mw._update_status(f"请先切换到{self._side_label(side)}再应用修改")
            self._monitor(
                "ai_watch",
                f"AI diff 跳过：side={side} 非当前侧（当前 {self._current_side}）",
                target="apply_paragraph_diff", value=paragraph_id, success=False,
            )
            return self.side_content(side)

        new_body = "\n\n".join(t.strip() for t in new_texts if str(t).strip())
        text = edit.toPlainText()
        section = edit.outline().find(paragraph_id)
        if section is None:
            # 旧 id（para_N / 结构树 slug）不再支持：段落模型不含标题行，
            # 用它重建全文会把大纲整个冲掉。宁可不改，也不能破坏文档。
            self._mw._update_status(f"未找到节「{paragraph_id}」，已跳过本次修改")
            self._monitor(
                "ai_watch", f"AI diff 未命中节 id={paragraph_id}",
                target="apply_paragraph_diff", value=paragraph_id, success=False,
            )
            return text

        tail_sep = "\n\n" if section.char_end < len(text) else ""
        new_text = (
            text[:section.body_start]
            + (new_body + tail_sep if new_body else "")
            + text[section.char_end:]
        )

        self._replace_document(new_text)
        label = self._side_label(side)
        self._mw._update_status(f"已更新{label}一辩稿段落 [{paragraph_id}]")
        self._monitor(
            "ai_watch", f"AI diff 已应用 side={side} id={paragraph_id}",
            target="apply_paragraph_diff", value=paragraph_id,
        )
        return new_text
