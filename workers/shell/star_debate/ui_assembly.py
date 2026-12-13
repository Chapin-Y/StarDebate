"""StarDebate ★ 辩之星 — UI 面板组装 Mixin
============================================================================
将 StarDebateWindow 的 _setup_ui 及所有子页面构建 / 信号连接方法抽离至此。
与 GlueCodeMixin 通过多重继承组合。
============================================================================
"""
from components.theme.theme_colors import tc, refresh
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QSplitter, QTreeWidget,
    QStackedWidget, QProgressBar,
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont

# ── 共享工具 ──────────────────────────────────────────────────────────
from workers.platform.common import FlowLayout, AILoadingBar

# ── UI 构建所需的组件类 ───────────────────────────────────────────────
from components.widgets.title_bar import TitleBar
from workers.ai.structure import StructureTreeManager
from workers.authoring.speech_editor import SpeechEditorManager, SpeechEditor
from workers.materials.ref_doc import RefDocManager
from workers.authoring.stardebate_format import StardebateModulePanel


class UIAssemblyMixin:
    """UI 面板组装 — 将所有管理器构建的面板组装到主布局。

    此类仅包含 _setup_ui 及子页面构建方法，不包含任何业务逻辑或面板切换。
    """

    # =====================================================================
    # _setup_ui — 核心 UI 组装（仅组装，不含业务逻辑）
    # =====================================================================
    def _setup_ui(self):
        """构建界面布局 — 将所有管理器构建的面板组装到一起"""
        from components.widgets.shadow_container import ShadowContainer

        container = ShadowContainer(self)
        self._shadow_container = container
        self.setCentralWidget(container)
        content = container.get_content()

        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        # ── 自定义标题栏（替代原生标题栏，融合顶部菜单栏）─────────
        self._title_bar = TitleBar(self, "StarDebate", "★",
                                   icon_path="icon/common/main.png")
        main_layout.addWidget(self._title_bar)

        # ★ 将菜单栏注入标题栏（TopNavManager → TitleBar 注入区）
        self._top_nav_mgr.inject_into_titlebar(self._title_bar)
        self.btn_file = self._top_nav_mgr.get_button("file_menu")
        self.btn_edit = self._top_nav_mgr.get_button("edit_menu")
        self.btn_view = self._top_nav_mgr.get_button("view_menu")
        self.btn_help = self._top_nav_mgr.get_button("help_btn")

        # ── Web DeepSeek 登录按钮（标题栏右侧） ──
        from PyQt5.QtWidgets import QPushButton
        self._web_login_btn = QPushButton("登录网页 DeepSeek")
        self._web_login_btn.setObjectName("webLoginBtn")
        self._web_login_btn.setFixedHeight(28)
        self._web_login_btn.setCursor(Qt.PointingHandCursor)
        self._web_login_btn.setStyleSheet(
            f"QPushButton {{"
            f"  background: transparent;"
            f"  color: {tc('accent_blue')};"
            f"  border: 1px solid {tc('accent_blue')};"
            f"  border-radius: 4px;"
            f"  padding: 2px 10px;"
            f"  font-size: 11px;"
            f"}}"
            f"QPushButton:hover {{"
            f"  background: {tc('selected_bg')};"
            f"}}"
            f"QPushButton:disabled {{"
            f"  color: {tc('muted')}; border-color: {tc('border')};"
            f"}}"
        )
        self._web_login_btn.setVisible(False)  # 初始隐藏，根据 provider_type 控制
        self._title_bar.get_right_section().insertWidget(0, self._web_login_btn)

        # ── 中间内容区域：QSplitter ──────────────────────────────────
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(2)
        self._hsplitter = splitter

        # ── 左侧面板：项目浏览器（标题行 + 搜索行 + 语义树）─────────
        tree_panel = QFrame()
        tree_panel.setObjectName("treePanel")
        # 设计稿 2026-12-13：最小 480 / 默认 720（用户反馈 360 下标题被截，要求至少两倍）
        tree_panel.setMinimumWidth(480)
        self._tree_panel = tree_panel
        tree_layout = QVBoxLayout(tree_panel)
        tree_layout.setContentsMargins(10, 10, 10, 10)
        tree_layout.setSpacing(0)

        # 标题行/搜索行/树/空状态 均由 ProjectExplorerManager 统一装配
        self._project_explorer.build_panel(tree_layout)
        QTimer.singleShot(0, self._restore_left_panel_width)

        # ── 结构树面板（StructureTreeManager）────────────────────────
        self._structure_mgr = StructureTreeManager(self)
        self._structure_mgr.build_ui()
        self._structure_panel = self._structure_mgr
        self.structure_tree = self._structure_mgr.structure_tree

        # ── 赛程面板（TournamentManager 可能为None）──────────────────
        if self._tournament_mgr is not None:
            format_panel = self._tournament_mgr.build_panel()
            format_panel.setVisible(False)
        else:
            format_panel = QFrame()
        self._format_panel = format_panel

        # ── 左侧垂直分栏 ─────────────────────────────────────────────
        left_vsplit = QSplitter(Qt.Vertical)
        left_vsplit.setHandleWidth(2)
        left_vsplit.setObjectName("leftVerticalSplitter")
        left_vsplit.addWidget(tree_panel)                # 0: 项目树
        left_vsplit.addWidget(self._structure_mgr)       # 1: 结构树
        left_vsplit.addWidget(format_panel)              # 2: 赛程面板
        left_vsplit.setStretchFactor(0, 1)
        left_vsplit.setStretchFactor(1, 1)
        left_vsplit.setStretchFactor(2, 1)

        # ── 中央功能区：QStackedWidget ───────────────────────────────
        center_panel = QFrame()
        center_panel.setObjectName("centerPanel")
        center_layout = QVBoxLayout(center_panel)
        center_layout.setContentsMargins(16, 16, 16, 16)

        self.centre_stack = QStackedWidget()

        # 资料稿管理器（需提前创建，供详情页按钮连接）
        self._ref_doc_mgr = RefDocManager()

        # 第 0 页 - 空状态欢迎页
        self._build_page_empty()

        # 第 1 页 - 辩论详情展示
        self._build_page_detail()

        # 第 2 页 - 一辩稿编辑（SpeechEditorManager）
        self._speech_mgr = SpeechEditorManager(self, self.centre_stack)
        self._speech_mgr.build_ui()
        self._nav_mgr.register_module_builder("speech_editor", lambda: self._speech_mgr.build_right_nav_button())

        # 向后兼容别名
        self._setup_speech_compat_aliases()

        # 第 3 页 - AI 分析结果展示
        if self._analysis_mgr is not None:
            self._analysis_mgr.build_ui()
        else:
            self.centre_stack.addWidget(QWidget())

        # 第 4、5 页 - 资料稿管理器
        self._ref_doc_mgr.build_ui(self, self.centre_stack)

        # 第 6 页 - 模拟质询
        if self._cross_mgr is not None:
            self._cross_mgr.build_ui()
        else:
            self.centre_stack.addWidget(QWidget())

        # 第 7 页 - 模拟接质
        if self._accept_mgr is not None:
            self._accept_mgr.build_ui()
        else:
            self.centre_stack.addWidget(QWidget())

        # 第 8 页 - 辩论框架（思维导图）
        if self._framework_mgr is not None:
            self._framework_mgr.build_ui()
        else:
            self.centre_stack.addWidget(QWidget())

        # 第 9 页 - 立论驳论编辑器
        self._build_page_exercise_editor()

        # 介绍与引导页（注入 centre_stack 末尾，不干扰既有索引）
        welcome_mgr = getattr(self, '_welcome_guide_mgr', None)
        if welcome_mgr is not None:
            welcome_mgr.inject_into_centre_stack(self.centre_stack)

        center_layout.addWidget(self.centre_stack)

        # ── 左侧导航栏（NavBarManager 注册表驱动）────────────────────
        nav_panel = self._nav_mgr.build("left")
        self._setup_left_nav_refs()

        # ── 右侧功能面板 ─────────────────────────────────────────────
        # AI写稿面板（可能为None）
        if self._speech_writer_mgr is not None:
            speech_writer_panel = self._speech_writer_mgr.build_panel()
        else:
            speech_writer_panel = QFrame()
        self._speech_writer_panel = speech_writer_panel

        # AI扩写面板（可能为None）
        if self._ai_expand_mgr is not None:
            ai_expand_panel = self._ai_expand_mgr.build_panel()
            self._ai_expand_panel = self._ai_expand_mgr.panel
            self._ai_expand_cards_scroll = self._ai_expand_mgr.cards_scroll
            self._ai_expand_cards_scroll.installEventFilter(self)
        else:
            ai_expand_panel = QFrame()
            self._ai_expand_panel = ai_expand_panel
            self._ai_expand_cards_scroll = None

        # 便签面板（可能为None）
        if self._notes_mgr is not None:
            notes_panel = self._notes_mgr.build_panel()
        else:
            notes_panel = QFrame()
        self._notes_panel = notes_panel

        # AI一辩稿展示面板（立论驳论专用）
        self._build_ex_ai_speech_panel()

        # 模拟训练面板（可能为None）
        if self._train_mgr is not None:
            training_panel = self._train_mgr.build_panel()
        else:
            training_panel = QFrame()
        self._training_panel = training_panel

        # ── 资料池：页面注入中心功能区（可能为None）─────────────────
        if self._material_pool_mgr is not None:
            self._material_pool_mgr.set_centre_stack(self.centre_stack)

        # ── 资料池左侧文件列表面板（可能为None）────────────────────
        if self._material_pool_mgr is not None:
            file_panel = self._material_pool_mgr.build_file_list_panel()
            search_bar = self._material_pool_mgr.build_search_bar()
            self._title_bar.get_right_section().addWidget(search_bar)
        else:
            file_panel = QFrame()
            file_panel.setVisible(False)
        self._material_pool_file_panel = file_panel
        left_vsplit.addWidget(file_panel)
        left_vsplit.setStretchFactor(left_vsplit.count() - 1, 1)

        # ── 右侧导航栏 ──────────────────────────────────────────────
        right_nav_panel = self._nav_mgr.build("right")
        self._setup_right_nav_refs()

        # ── 插件管理面板（可能为None）─────────────────────────────
        if self._plugin_panel_mgr is not None:
            plugin_panel = self._plugin_panel_mgr.build_panel()
            plugin_panel.setVisible(False)
        else:
            plugin_panel = QFrame()
            plugin_panel.setVisible(False)
        self._plugin_panel = plugin_panel

        # ── 插件注册面板容器 ─────────────────────────────────────────
        self._plugin_left_stack = QStackedWidget()
        self._plugin_left_stack.setObjectName("pluginLeftStack")
        self._plugin_left_stack.setMinimumWidth(0)
        self._plugin_left_stack.setVisible(False)
        empty_left = QWidget()
        empty_left.setMinimumWidth(0)
        empty_left.setMaximumWidth(0)
        self._plugin_left_stack.addWidget(empty_left)
        self._plugin_left_panel_map: dict[str, int] = {}

        self._plugin_right_stack = QStackedWidget()
        self._plugin_right_stack.setObjectName("pluginRightStack")
        self._plugin_right_stack.setMinimumWidth(0)
        self._plugin_right_stack.setVisible(False)
        empty_right = QWidget()
        empty_right.setMinimumWidth(0)
        empty_right.setMaximumWidth(0)
        self._plugin_right_stack.addWidget(empty_right)
        self._plugin_right_panel_map: dict[str, int] = {}

        # ── .stardebate 模块浏览面板 ─────────────────────────────────
        self._stdb_module_panel = None  # 由 StarDebate_app 在 _setup_ui 之后创建并插入 left_vsplit

        # ── Splitter 组装 ────────────────────────────────────────────
        splitter.addWidget(left_vsplit)                      # 0
        splitter.addWidget(self._ex_ai_speech_panel)         # 1
        splitter.addWidget(self._plugin_left_stack)           # 2
        splitter.addWidget(center_panel)                      # 3
        splitter.addWidget(speech_writer_panel)               # 4
        splitter.addWidget(ai_expand_panel)                   # 5
        splitter.addWidget(notes_panel)                       # 6
        splitter.addWidget(training_panel)                    # 7
        splitter.addWidget(plugin_panel)                      # 8
        splitter.addWidget(self._plugin_right_stack)          # 9
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setStretchFactor(3, 3)
        splitter.setStretchFactor(4, 1)
        splitter.setStretchFactor(5, 1)
        splitter.setStretchFactor(6, 1)
        splitter.setStretchFactor(7, 1)
        splitter.setStretchFactor(8, 1)
        splitter.setStretchFactor(9, 0)

        # ── 中间容器：左导航 + splitter + 右导航 ────────────────────
        content_wrapper = QWidget()
        content_wrapper_layout = QHBoxLayout(content_wrapper)
        content_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        content_wrapper_layout.setSpacing(0)
        content_wrapper_layout.addWidget(self._nav_mgr.left_panel)
        content_wrapper_layout.addWidget(splitter, 1)
        content_wrapper_layout.addWidget(self._nav_mgr.right_panel)

        # ── 底部状态栏 ──────────────────────────────────────────────
        status_bar = QFrame()
        status_bar.setObjectName("statusBar")
        status_bar.setFixedHeight(36)
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(16, 0, 16, 0)

        # 状态标签（可点击，用于更新提示）
        self.status_label = QLabel("就绪")
        self.status_label.setFont(QFont("Microsoft YaHei", 9))
        self.status_label.setCursor(Qt.PointingHandCursor)
        status_layout.addWidget(self.status_label)
        status_layout.addStretch()

        # 下载进度条 + 字节数标签（默认隐藏，更新下载时显示）
        self._build_status_progress_widgets(status_layout)

        self._ai_loading_bar = AILoadingBar(self)

        app_version = self._app_cfg.load_full_config().get("version", "1.0.0")
        self.version_label = QLabel(f"v{app_version}")
        self.version_label.setFont(QFont("Microsoft YaHei", 9))
        status_layout.addWidget(self._ai_loading_bar)
        status_layout.addStretch()
        status_layout.addWidget(self.version_label)

        # ── 顶层组装 ─────────────────────────────────────────────────
        main_layout.addWidget(content_wrapper)
        main_layout.addWidget(status_bar)

        # ── 信号连接 ─────────────────────────────────────────────────
        self._connect_signals()

    # =====================================================================
    # UI 子页面构建（私有）
    # =====================================================================

    def _build_page_empty(self):
        """第 0 页 - 空状态欢迎页 (含错误卡片)"""
        page_empty = QWidget()
        empty_layout = QVBoxLayout(page_empty)
        empty_layout.setAlignment(Qt.AlignCenter)

        # ── 欢迎文字 ────────────────────────────────────────
        self.debate_area = QLabel("StarDebate ★ 辩之星\n与你一起专业备赛「AI专业备赛助手」")
        self.debate_area.setFont(QFont("Microsoft YaHei", 18, QFont.Bold))
        self.debate_area.setStyleSheet(f"color: {tc("border")};")
        self.debate_area.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.debate_area)

        # ── 错误卡片（内嵌在欢迎语下方，默认隐藏）──────────────
        self._error_card = self._build_error_card()
        empty_layout.addWidget(self._error_card)
        empty_layout.setAlignment(self._error_card, Qt.AlignCenter)

        self.centre_stack.addWidget(page_empty)

    def _build_error_card(self):
        """构建错误卡片组件（默认隐藏，有错误时通过外部调用显示）。"""
        from components.widgets.error_card import ErrorCardWidget
        card = ErrorCardWidget(self)
        card.setVisible(False)
        return card

    def _build_page_detail(self):
        """第 1 页 - 辩论详情展示页"""
        page_detail = QWidget()
        page_detail.setObjectName("detailPage")
        detail_layout = QVBoxLayout(page_detail)
        detail_layout.setSpacing(12)

        self.lbl_debate_file = QLabel("")
        self.lbl_debate_file.setObjectName("label")
        self.lbl_debate_file.setFont(QFont("Microsoft YaHei", 9))

        self.lbl_format_info = QLabel("")
        self.lbl_format_info.setObjectName("label")
        self.lbl_format_info.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))

        # 正方区域
        pro_frame = QFrame()
        pro_frame.setObjectName("proFrame")
        pro_layout = QVBoxLayout(pro_frame)
        pro_layout.setContentsMargins(14, 14, 14, 14)
        lbl_pro_hdr = QLabel("🟢 正方")
        lbl_pro_hdr.setObjectName("detailProHeader")
        lbl_pro_hdr.setFont(QFont("Microsoft YaHei", 14, QFont.Bold))
        self.lbl_pro = QLabel("—")
        self.lbl_pro.setObjectName("label")
        self.lbl_pro.setFont(QFont("Microsoft YaHei", 12, QFont.Bold))
        self.lbl_pro.setWordWrap(True)
        self.lbl_pro_args = QLabel("—")
        self.lbl_pro_args.setObjectName("label")
        self.lbl_pro_args.setFont(QFont("Microsoft YaHei", 11))
        self.lbl_pro_args.setWordWrap(True)
        pro_layout.addWidget(lbl_pro_hdr)
        pro_layout.addWidget(self.lbl_pro)
        pro_layout.addWidget(self.lbl_pro_args)

        # 反方区域
        con_frame = QFrame()
        con_frame.setObjectName("conFrame")
        con_layout = QVBoxLayout(con_frame)
        con_layout.setContentsMargins(14, 14, 14, 14)
        lbl_con_hdr = QLabel("🔴 反方")
        lbl_con_hdr.setObjectName("label")
        lbl_con_hdr.setFont(QFont("Microsoft YaHei", 14, QFont.Bold))
        self.lbl_con = QLabel("—")
        self.lbl_con.setObjectName("detailConName")
        self.lbl_con.setFont(QFont("Microsoft YaHei", 12, QFont.Bold))
        self.lbl_con.setWordWrap(True)
        self.lbl_con_args = QLabel("—")
        self.lbl_con_args.setObjectName("label")
        self.lbl_con_args.setFont(QFont("Microsoft YaHei", 11))
        self.lbl_con_args.setWordWrap(True)
        con_layout.addWidget(lbl_con_hdr)
        con_layout.addWidget(self.lbl_con)
        con_layout.addWidget(self.lbl_con_args)

        detail_layout.addWidget(self.lbl_debate_file)
        detail_layout.addWidget(self.lbl_format_info)
        detail_layout.addWidget(pro_frame)
        detail_layout.addWidget(con_frame)

        # 详情页入口按钮（一辩稿按钮连接在 _setup_speech_compat_aliases 中重写）
        btn_detail_speech = QPushButton("创建 / 编辑一辩稿")
        btn_detail_speech.setObjectName("primaryBtn")
        btn_detail_speech.setCursor(Qt.PointingHandCursor)
        btn_detail_speech.setFixedHeight(36)
        btn_detail_speech.clicked.connect(lambda: None)  # 稍后重连
        detail_layout.addWidget(btn_detail_speech)

        btn_detail_ref = QPushButton("创建 / 编辑资料稿")
        btn_detail_ref.setObjectName("primaryBtn")
        btn_detail_ref.setCursor(Qt.PointingHandCursor)
        btn_detail_ref.setFixedHeight(36)
        btn_detail_ref.clicked.connect(self._ref_doc_mgr._on_open_ref_doc)
        detail_layout.addWidget(btn_detail_ref)

        btn_detail_cross = QPushButton("模拟质询")
        btn_detail_cross.setObjectName("primaryBtn")
        btn_detail_cross.setCursor(Qt.PointingHandCursor)
        btn_detail_cross.setFixedHeight(36)
        btn_detail_cross.clicked.connect(self._cross_mgr.start_cross_exam)
        detail_layout.addWidget(btn_detail_cross)

        btn_detail_accept = QPushButton("模拟接质")
        btn_detail_accept.setObjectName("primaryBtn")
        btn_detail_accept.setCursor(Qt.PointingHandCursor)
        btn_detail_accept.setFixedHeight(36)
        btn_detail_accept.clicked.connect(self._accept_mgr.open_page)
        detail_layout.addWidget(btn_detail_accept)

        # 指定赛制按钮（特殊引用保存）
        self.btn_assign_format = QPushButton("指定赛制")
        self.btn_assign_format.setObjectName("primaryBtn")
        self.btn_assign_format.setCursor(Qt.PointingHandCursor)
        self.btn_assign_format.setFixedHeight(36)
        self.btn_assign_format.clicked.connect(self._on_assign_format_from_detail)
        detail_layout.addWidget(self.btn_assign_format)

        detail_layout.addStretch()
        self.centre_stack.addWidget(page_detail)

    def _build_page_exercise_editor(self):
        """第 9 页 - 立论驳论编辑器"""
        page_exercise_editor = QWidget()
        page_exercise_editor.setObjectName("exerciseEditorPage")
        ex_edit_layout = QVBoxLayout(page_exercise_editor)
        ex_edit_layout.setSpacing(4)
        ex_edit_layout.setContentsMargins(8, 8, 8, 8)

        ex_edit_header = QHBoxLayout()
        self._lbl_ex_edit_title = QLabel("立论稿编辑")
        self._lbl_ex_edit_title.setFont(QFont("Microsoft YaHei", 14, QFont.Bold))
        self._lbl_ex_edit_title.setStyleSheet(f"color: {tc("accent_blue")};")
        ex_edit_header.addWidget(self._lbl_ex_edit_title)
        ex_edit_header.addStretch()

        for label, text in [("+定义", "定义："), ("+标准", "标准："), ("+论点", "论点：")]:
            btn = QPushButton(label)
            btn.setObjectName("smallBtn")
            btn.setCursor(Qt.PointingHandCursor)
            self._auto_size_button(btn, label, 24, padding_h=16, min_width=30)
            insert_text = text
            btn.clicked.connect(lambda checked, t=insert_text: self._exercise_editor.insertPlainText(t))
            ex_edit_header.addWidget(btn)

        self._btn_ex_insert_def = ex_edit_header.itemAt(1).widget() if ex_edit_header.count() > 1 else None
        self._btn_ex_insert_std = ex_edit_header.itemAt(2).widget() if ex_edit_header.count() > 2 else None
        self._btn_ex_insert_arg = ex_edit_header.itemAt(3).widget() if ex_edit_header.count() > 3 else None

        ex_edit_layout.addLayout(ex_edit_header)

        self._exercise_editor = SpeechEditor()
        self._exercise_editor.setPlaceholderText("在此撰写你的辩稿...")
        self._exercise_editor.textChanged.connect(self._train_mgr._on_exercise_editor_changed)
        ex_edit_layout.addWidget(self._exercise_editor, stretch=1)

        ex_status_bar = QHBoxLayout()
        self._lbl_ex_editor_status = QLabel("字数: 0  |  行: 0")
        self._lbl_ex_editor_status.setFont(QFont("Microsoft YaHei", 9))
        self._lbl_ex_editor_status.setStyleSheet(f"color: {tc("muted")};")
        ex_status_bar.addWidget(self._lbl_ex_editor_status)
        ex_status_bar.addStretch()
        ex_edit_layout.addLayout(ex_status_bar)

        self.centre_stack.addWidget(page_exercise_editor)

    def _build_ex_ai_speech_panel(self):
        """AI一辩稿展示面板（立论驳论专用，默认隐藏）"""
        panel = QFrame()
        panel.setObjectName("exAISpeechPanel")
        panel.setMinimumWidth(480)
        panel.setVisible(False)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        header = QFrame()
        header.setObjectName("notesHeader")
        header.setFixedHeight(46)
        hd = QHBoxLayout(header)
        hd.setContentsMargins(12, 4, 12, 4)
        self._lbl_ex_ai_title = QLabel("AI一辩稿")
        self._lbl_ex_ai_title.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
        self._lbl_ex_ai_title.setStyleSheet(f"color: {tc("accent_red")};")
        hd.addWidget(self._lbl_ex_ai_title)
        hd.addStretch()

        self._btn_ex_ai_copy = QPushButton("复制全文")
        self._btn_ex_ai_copy.setObjectName("smallBtn")
        self._btn_ex_ai_copy.setCursor(Qt.PointingHandCursor)
        self._auto_size_button(self._btn_ex_ai_copy, "复制全文", 28)
        self._btn_ex_ai_copy.clicked.connect(self._train_mgr._on_ex_ai_speech_copy)
        hd.addWidget(self._btn_ex_ai_copy)
        lay.addWidget(header)

        self._ex_ai_speech_editor = SpeechEditor()
        self._ex_ai_speech_editor.setReadOnly(True)
        self._ex_ai_speech_editor.setPlaceholderText("AI生成的对手一辩稿将在此展示...")
        lay.addWidget(self._ex_ai_speech_editor, stretch=1)
        self._ex_ai_speech_panel = panel

    def _setup_speech_compat_aliases(self):
        """设置一辩稿编辑器的向后兼容别名"""
        self.edit_pro_speech = self._speech_mgr.edit_pro_speech
        self.edit_con_speech = self._speech_mgr.edit_con_speech
        self.speech_tabs = None  # Tab 已移除
        self.btn_back_to_detail = self._speech_mgr.btn_back_to_detail

        self._speech_mgr.init_keyword_flows()

        self._keyword_bar_pro = None
        self._keyword_bar_con = None
        self._lbl_word_pro = self._speech_mgr._lbl_word
        self._lbl_word_con = self._speech_mgr._lbl_word

        self._custom_glossary_pro = self._speech_mgr.custom_glossary_pro
        self._custom_glossary_con = self._speech_mgr.custom_glossary_con
        self._keywords_pro = self._speech_mgr.keywords_pro
        self._keywords_con = self._speech_mgr.keywords_con

        self._on_create_speech = self._speech_mgr._on_create_speech
        self._load_speech_data = self._speech_mgr._load_speech_data
        self._on_speech_count_update = self._speech_mgr._on_speech_count_update
        self._on_save_speech = self._speech_mgr._on_save_speech
        self._import_speech_writer_text = self._speech_mgr.import_speech_writer_text
        self._refresh_keyword_bar = lambda s: None  # 已移除

        # 一辩稿详情页按钮连接（需要在 speech_mgr 创建后）
        detail_page = self.centre_stack.widget(1)
        if detail_page:
            for btn in detail_page.findChildren(QPushButton):
                if btn.text() == "创建 / 编辑一辩稿":
                    btn.clicked.disconnect()
                    btn.clicked.connect(self._speech_mgr._on_create_speech)

    def _setup_left_nav_refs(self):
        """设置左侧导航按钮的向后兼容引用"""
        self.btn_toggle_project_tree = self._nav_mgr.get_button("project_tree")
        self.btn_toggle_structure_tree = self._nav_mgr.get_button("structure_tree")
        self.btn_toggle_match_schedule = self._nav_mgr.get_button("match_schedule")
        self.btn_toggle_stdb_browser = self._nav_mgr.get_button("stardebate_browser")
        self.btn_new_debate = self._nav_mgr.get_button("new_debate")
        self.btn_framework = self._nav_mgr.get_button("framework")
        self.btn_create_speech = self._nav_mgr.get_button("create_speech")
        self.btn_ref_doc = self._nav_mgr.get_button("ref_doc")
        self.btn_ref_cards = self._nav_mgr.get_button("ref_cards")
        self.btn_settings = self._nav_mgr.get_button("settings")
        self.btn_ai_status = self._nav_mgr.get_button("ai_status")
        self._ai_status_label = self._nav_mgr.get_label("ai_status")
        self._left_plugin_btns_layout = self._nav_mgr.plugin_left_layout

    def _setup_right_nav_refs(self):
        """设置右侧导航按钮的向后兼容引用"""
        self._btn_toggle_speech_writer = self._nav_mgr.get_button("speech_writer")
        self._btn_toggle_ai_expand = self._nav_mgr.get_button("ai_expand")
        self._btn_toggle_notes = self._nav_mgr.get_button("notes")
        self._btn_toggle_training = self._nav_mgr.get_button("training")
        self.btn_ai_framework = self._nav_mgr.get_button("ai_framework")
        self.btn_cross_exam = self._nav_mgr.get_button("cross_exam")
        self.btn_accept_exam = self._nav_mgr.get_button("accept_exam")
        self._btn_toggle_plugins = self._nav_mgr.get_button("plugin_manager")
        self._right_plugin_btns_layout = self._nav_mgr.plugin_right_layout

    def _connect_signals(self):
        """连接全部信号"""
        # 左侧导航
        self.btn_toggle_project_tree.clicked.connect(self._toggle_project_tree)
        self.btn_toggle_structure_tree.clicked.connect(self._toggle_structure_tree)
        self.btn_toggle_match_schedule.clicked.connect(self._toggle_match_schedule)
        self.btn_toggle_stdb_browser.clicked.connect(self._toggle_stdb_browser)
        self.btn_new_debate.clicked.connect(self._on_new_debate)
        self.btn_ref_doc.clicked.connect(self._ref_doc_mgr._on_open_ref_doc)
        self.btn_ref_cards.clicked.connect(self._ref_doc_mgr._on_show_ref_cards)
        self.btn_framework.clicked.connect(self._on_framework)
        self.btn_settings.clicked.connect(self._on_open_settings)
        if self.btn_ai_status is not None:
            self.btn_ai_status.clicked.connect(self._on_toggle_ai_paused)

        # AI 全局状态（暂停/恢复）
        self._init_ai_status()

        # 右侧导航
        self.btn_ai_framework.clicked.connect(self._framework_mgr.start_ai_framework)
        self._btn_toggle_plugins.clicked.connect(self._toggle_plugins_panel)

        # 树控件（点击已在 build_panel 内连接）

        # 词汇索引信号（委托 speech_mgr）
        self._speech_mgr.setup_signal_connections()

        # 资料稿表格列宽比
        QTimer.singleShot(0, self._ref_doc_mgr.apply_column_ratio)

        # 插件导航按钮初始化
        self._left_nav_btns = self._nav_mgr.plugin_left_btns
        self._right_nav_btns = self._nav_mgr.plugin_right_btns
        for delay in (200, 800):
            QTimer.singleShot(delay, lambda: (
                self._nav_mgr.rebuild_plugin_buttons(self._plugin_manager),
                self._top_nav_mgr.rebuild_plugin_buttons(self._plugin_manager)
            ))

    # ═══════════════════════════════════════════════════════════════════
    #  状态栏进度控制（供 UpdateManager._show_github_status 调用）
    # ═══════════════════════════════════════════════════════════════════

    def _build_status_progress_widgets(self, status_layout):
        """构建状态栏下载进度条与字节数标签（默认隐藏，更新下载时显示）。

        独立成方法，方便 tools/test_status_progress.py 直接复用同一套构建逻辑。
        """
        self._dl_progress_bar = QProgressBar()
        self._dl_progress_bar.setObjectName("dlProgressBar")
        self._dl_progress_bar.setFixedWidth(320)
        self._dl_progress_bar.setFixedHeight(12)
        self._dl_progress_bar.setTextVisible(False)
        self._dl_progress_bar.setRange(0, 100)
        self._dl_progress_bar.setValue(0)
        self._dl_progress_bar.setVisible(False)
        self._dl_progress_bar.setStyleSheet(
            f"QProgressBar {{"
            f"  background: {tc('overlay')};"
            f"  border: 1px solid {tc('border')};"
            f"  border-radius: 4px;"
            f"}}"
            f"QProgressBar::chunk {{"
            f"  background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
            f"    stop:0 {tc('accent_blue')}, stop:1 {tc('accent_green')});"
            f"  border-radius: 3px;"
            f"}}"
        )
        status_layout.addWidget(self._dl_progress_bar)

        # 下载字节数标签（进度条旁）
        # 宽度不用固定像素：全局 QSS 会覆盖 setFont，只有运行时按实际字体测量才不截断
        self._dl_size_label = QLabel("")
        self._dl_size_label.setFont(QFont("Microsoft YaHei", 9))
        self._dl_size_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._dl_size_label.setFixedWidth(self._dl_size_label_width())
        self._dl_size_label.setVisible(False)
        status_layout.addWidget(self._dl_size_label)

    def _dl_size_label_width(self) -> int:
        """按当前实际字体测量字节数标签所需的固定宽度（含最宽文本余量）。"""
        fm = self._dl_size_label.fontMetrics()
        # _fmt_size 的最宽常见形态：左侧 "1023.9 KB"、右侧 "1023.9 MB"
        return fm.horizontalAdvance("1023.9 KB/1023.9 MB") + 16

    def _show_status_progress(self, text: str, received: int, total: int):
        """状态栏下载进度（字节模式：进度条 + 字节数标签）。"""
        from workers.platform.updater.update_manager import _fmt_size
        pct = int(received / max(total, 1) * 100)
        self._apply_status_progress(
            text, pct, size_text=f"{_fmt_size(received)}/{_fmt_size(total)}",
        )

    def _show_status_steps(self, text: str, done: int, total: int):
        """有步骤但无字节的进度（比对文件数、 N 个补丁）：只画条，不显示字节标签。"""
        pct = int(done / max(total, 1) * 100)
        self._apply_status_progress(text, pct)

    def _show_status_busy(self, text: str):
        """不确定进度：进度条切忙碌滚动，隐藏字节标签。"""
        self._apply_status_progress(text, busy=True)

    def _apply_status_progress(self, text: str, pct: int = 0,
                               size_text: str | None = None,
                               busy: bool = False):
        """统一刷新状态栏进度。

        Args:
            pct: 0-100，busy=True 时忽略。
            size_text: 字节信息文本；None 表示本阶段没有字节概念 → 隐藏标签
                （绝不显示伪造的 0 B/100 B）。
            busy: 不确定进度，进度条用 setRange(0, 0) 滚动。
        """
        bar = getattr(self, '_dl_progress_bar', None)
        if bar is not None:
            if busy:
                bar.setRange(0, 0)
            else:
                bar.setRange(0, 100)
                bar.setValue(max(0, min(100, int(pct))))
            bar.setVisible(True)

        label = getattr(self, '_dl_size_label', None)
        if label is not None:
            if size_text:
                label.setText(size_text)
                # 常规按最宽形态取固定宽度（避免抖动），超长文本再单独放宽兜底
                need = label.fontMetrics().horizontalAdvance(size_text) + 16
                label.setFixedWidth(max(self._dl_size_label_width(), need))
                label.setVisible(True)
            else:
                label.setText("")
                label.setVisible(False)

        if getattr(self, 'status_label', None):
            self.status_label.setText(text)

    def _hide_status_progress(self):
        """隐藏状态栏下载进度条。"""
        if hasattr(self, '_dl_progress_bar') and self._dl_progress_bar:
            self._dl_progress_bar.setRange(0, 100)   # 复位忙碌态，避免下次残留
            self._dl_progress_bar.setValue(0)
            self._dl_progress_bar.setVisible(False)
        if hasattr(self, '_dl_size_label') and self._dl_size_label:
            self._dl_size_label.setText("")
            self._dl_size_label.setVisible(False)

    # ══════════════════════════════════════════════════════════
    #  左侧项目浏览器面板宽度（默认 360，可拖拽并记入 config）
    # ══════════════════════════════════════════════════════════

    PE_PANEL_DEFAULT_W = 720
    PE_PANEL_MIN_W = 480
    PE_PANEL_MAX_W = 1200

    def _restore_left_panel_width(self):
        """把左栏宽度恢复为 config 里的值（首次为 720），只在启动时执行一次。"""
        try:
            width = int(self._app_cfg.load_full_config().get(
                "pe_panel_width", self.PE_PANEL_DEFAULT_W
            ))
        except Exception:
            width = self.PE_PANEL_DEFAULT_W
        # 一次性迁移：360 是旧默认值（窄栏会把标题截成「一辩稿 · …」）
        if width == 360:
            width = self.PE_PANEL_DEFAULT_W
        width = max(self.PE_PANEL_MIN_W, min(width, self.PE_PANEL_MAX_W))

        splitter = getattr(self, "_hsplitter", None)
        if splitter is None or splitter.count() < 2:
            return
        sizes = splitter.sizes()
        if not sizes or sizes[0] <= 0:
            return
        delta = width - sizes[0]
        if abs(delta) < 4:
            self._bind_left_panel_width(splitter)
            return
        sizes[0] = width
        # 差额从中央面板扣/补（索引 3，见 Splitter 组装），不动隐藏面板
        center_idx = 3
        if 0 <= center_idx < len(sizes):
            sizes[center_idx] = max(360, sizes[center_idx] - delta)
        splitter.setSizes(sizes)
        self._bind_left_panel_width(splitter)

    def _bind_left_panel_width(self, splitter):
        """拖拽后把左栏宽度写回 config（1.2s 防抖，避免高频 IO）。"""
        if getattr(self, "_pe_width_timer", None) is None:
            self._pe_width_timer = QTimer(self)
            self._pe_width_timer.setSingleShot(True)
            self._pe_width_timer.setInterval(1200)
            self._pe_width_timer.timeout.connect(self._save_left_panel_width)
        try:
            splitter.splitterMoved.disconnect(self._on_left_panel_resized)
        except TypeError:
            pass
        splitter.splitterMoved.connect(self._on_left_panel_resized)

    def _on_left_panel_resized(self, *_args):
        timer = getattr(self, "_pe_width_timer", None)
        if timer is not None:
            timer.start()

    def _save_left_panel_width(self):
        splitter = getattr(self, "_hsplitter", None)
        if splitter is None or splitter.count() < 1:
            return
        width = splitter.sizes()[0]
        if width < self.PE_PANEL_MIN_W:
            return
        try:
            self._app_cfg.save_config(pe_panel_width=int(width))
        except Exception:
            pass
