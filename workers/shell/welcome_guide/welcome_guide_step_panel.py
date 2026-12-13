"""WelcomeGuideStepPanel — 步骤式引导面板（5 步骤）。

步骤 0/1/2/4 为 2026-12 重做的极简卡片风；步骤 3 更新日志保持原样。
左上角由 WelcomeVersionBadge 常驻展示「最近编辑版本」。
"""

import os

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QStackedWidget,
    QFrame, QScrollArea, QGridLayout,
)
from PyQt5.QtCore import Qt, pyqtSignal, QTimer
from PyQt5.QtGui import QFont, QFontMetrics

from components.theme.theme_colors import tc
from components.widgets.star_button import StarButton
from components.resources.res_path import get_resource_root
from workers.platform.changelog import ChangelogView
from .welcome_guide_components import (
    ClickableCard, GuideStepCard, GuideCheckBox, WelcomeVersionBadge,
    render_svg_themed, resolve_icon_path,
)


_FEATURE_CARDS = [
    ("debate.svg", "辩论稿编辑器", "创建与编辑辩论稿", "open_debate"),
    ("analysis.svg", "AI 分析", "正反方论点分析", "open_analysis"),
    ("framework.svg", "框架管理", "辩论逻辑结构梳理", "open_framework"),
    ("train.svg", "模拟训练", "实战演练与刷题", "open_training"),
    ("cross.svg", "接质训练", "质询问答练习", "open_cross"),
    ("material.svg", "资料池", "资料管理与AI总结", "open_material"),
    ("speech.svg", "演讲词撰写", "演讲稿辅助撰写", "open_speech"),
    ("expand.svg", "AI 扩写", "AI辅助内容扩展", "open_expand"),
    ("note.svg", "笔记", "辩论笔记记录", "open_notes"),
    ("tournament.svg", "比赛管理", "赛程安排与管理", "open_tournament"),
]

# 第 3 页（快速上手）步骤数据：编号、标题、说明、按钮文案、跳转动作
_GUIDE_STEPS = [
    (1, "新建或打开辩论稿",
     "点击左侧「项目管理器」，创建或打开一个 .stardebate 辩论稿文件，开始你的辩论准备。",
     "前往项目管理器", "open_project"),
    (2, "撰写辩论内容",
     "在编辑器中撰写立论、驳论、结辩等模块内容，支持关键词标记与自定义词典。",
     "前往编辑器", "open_editor"),
    (3, "AI 辅助分析",
     "使用 AI 分析功能，获取论点分析与反驳建议，正反双方全覆盖。",
     "前往 AI 分析", "open_analysis"),
    (4, "梳理辩论框架",
     "通过框架管理器可视化辩论逻辑结构，支持立场、定义、判准、论点、论据、价值 6 类节点。",
     "前往框架管理器", "open_framework"),
    (5, "实战训练",
     "进入模拟训练或接质训练，将理论转化为实战能力。支持立论驳论练习、快速刷题、模拟质询等。",
     "前往训练", "open_training"),
]


class WelcomeGuideStepPanel(QFrame):
    """步骤式引导面板。"""

    finished = pyqtSignal()
    skipped = pyqtSignal()
    completed = pyqtSignal()

    def __init__(self, mw, manager):
        super().__init__()
        self._mw = mw
        self._manager = manager
        self._current_step = 0
        self._total_steps = 5
        self._mode = "first_run"
        self._changelog_only_mode = False
        self._prev_step_before_changelog = 0
        self._feature_cards = []
        self._guide_cards = []
        self._check_icon = None
        self._log = getattr(mw, '_log_client', None)
        self.setObjectName("welcomeGuidePanel")
        if self._log:
            self._log.info("[WELCOME] WelcomeGuideStepPanel 创建完成")
        self._build_ui()

    # ── 对外 API ────────────────────────────────────────────────

    def set_mode(self, mode: str):
        if self._log:
            self._log.info(f"[WELCOME] set_mode: {mode}")
        self._mode = mode
        self._current_step = 0
        self._total_steps = 5
        self._changelog_only_mode = False
        self._restore_nav_controls()
        self._update_step()
        # 步骤 4 每次进入时重新读盘（保持与 config/changelog.json 同步）
        if mode == "update":
            self._reload_changelog()

    def show_changelog_only(self):
        """纯更新日志模式 — 隐藏导航控件与版本卡片，仅显示日志内容。"""
        if not self._changelog_only_mode:
            self._prev_step_before_changelog = self._current_step
        self._changelog_only_mode = True
        self._btn_skip.setVisible(False)
        self._btn_prev.setVisible(False)
        self._btn_next.setVisible(False)
        self._indicator.setVisible(False)
        self._title_lbl.setText("更新日志")
        self._version_badge.setVisible(False)
        self._reload_changelog()
        self._stack.setCurrentIndex(3)
        if self._log:
            self._log.info(f"[WELCOME] 进入纯日志模式，原步骤 {self._prev_step_before_changelog}")

    def refresh_theme(self):
        """主题切换后刷新 4 个步骤页（文字颜色由全局 QSS 重载）。"""
        if self._log:
            self._log.info("[WELCOME] refresh_theme: 重绘引导页卡片与图标")
        if getattr(self, "_cl_view", None) is not None:
            self._cl_view.refresh_theme()
        if self._version_badge is not None:
            self._version_badge.refresh_theme()
        for card in self._feature_cards:
            card.refresh_theme()
        for card in self._guide_cards:
            card.refresh_theme()
        self._render_check_icon()
        self._chk.refresh_theme()
        self._sync_nav_icons()
        for btn in (self._btn_close, self._btn_skip, self._btn_prev, self._btn_next):
            btn.update()
        self.update()

    # ── 内部方法 ────────────────────────────────────────────────

    def _reload_changelog(self):
        """重新读取更新日志数据（监视钩子：功能数据刷新）。"""
        if getattr(self, "_cl_view", None) is None:
            return
        if self._log:
            self._log.info("[WELCOME] 刷新更新日志数据")
        self._cl_view.reload()

    def _restore_nav_controls(self):
        """恢复被纯日志模式隐藏的导航控件。"""
        self._btn_skip.setVisible(True)
        self._btn_prev.setVisible(True)
        self._btn_next.setVisible(True)
        self._indicator.setVisible(True)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(10)

        # 标题栏
        hdr = QHBoxLayout()
        self._title_lbl = QLabel("欢迎使用 StarDebate")
        self._title_lbl.setObjectName("welcomeTitle")
        hdr.addWidget(self._title_lbl)
        hdr.addStretch()
        self._btn_close = StarButton("×", layout_mode="text_only")
        self._btn_close.setObjectName("welcomeCloseBtn")
        self._btn_close.setFixedSize(34, 34)
        self._btn_close.clicked.connect(self._on_close)
        hdr.addWidget(self._btn_close)
        layout.addLayout(hdr)

        # 内容区：QStackedWidget + 左上角常驻版本卡片（覆盖层）
        self._content_area = QWidget()
        self._content_area.setObjectName("welcomeContentArea")
        content_lay = QVBoxLayout(self._content_area)
        content_lay.setContentsMargins(0, 0, 0, 0)
        content_lay.setSpacing(0)

        # 先建卡片，让各页能按卡片实际高度留出顶部避让空间
        self._version_badge = WelcomeVersionBadge(self._content_area)
        self._content_top_margin = 16 + self._version_badge.height() + 16

        self._stack = QStackedWidget()
        self._stack.setObjectName("welcomeStack")
        self._stack.addWidget(self._build_step_welcome())
        self._stack.addWidget(self._build_step_cards())
        self._stack.addWidget(self._build_step_guide())
        self._stack.addWidget(self._build_step_changelog())
        self._stack.addWidget(self._build_step_complete())
        content_lay.addWidget(self._stack)

        self._version_badge.move(16, 16)
        self._version_badge.raise_()

        layout.addWidget(self._content_area, stretch=1)

        # 指示器
        self._indicator = QLabel("步骤 1/5")
        self._indicator.setObjectName("welcomeIndicator")
        self._indicator.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._indicator)

        # 按钮栏
        btn_ly = QHBoxLayout()
        btn_ly.setSpacing(12)
        self._btn_skip = StarButton("跳过", layout_mode="text_only")
        self._btn_skip.setObjectName("smallBtnStar")
        self._btn_skip.clicked.connect(self._on_skip)
        btn_ly.addWidget(self._btn_skip)
        btn_ly.addStretch()
        self._btn_prev = StarButton(
            "上一步", layout_mode="h_left",
            icon=resolve_icon_path("back.svg") or None, icon_color="text",
        )
        self._btn_prev.setObjectName("smallBtnStar")
        self._btn_prev.setIconSize(14)
        self._btn_prev.clicked.connect(self._on_prev)
        btn_ly.addWidget(self._btn_prev)
        self._btn_next = StarButton(
            "下一步", layout_mode="h_right", accent=tc("accent"),
            icon=resolve_icon_path("next.svg") or None, icon_color="#FFFFFF",
        )
        self._btn_next.setObjectName("primaryBtnStar")
        self._btn_next.setIconSize(14)
        self._btn_next.setFixedHeightAutoWidth(36)
        self._btn_next.clicked.connect(self._on_next)
        btn_ly.addWidget(self._btn_next)
        layout.addLayout(btn_ly)

        self._sync_nav_icons()

    # ── 步骤页 ──────────────────────────────────────────────────

    def _build_step_welcome(self):
        page = QWidget()
        page.setObjectName("welcomePage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(12)
        lay.setAlignment(Qt.AlignCenter)

        t = QLabel("StarDebate ★ 辩之星")
        t.setObjectName("welcomeHeroTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)

        ver = getattr(self._manager, '_current_version', "")
        v = QLabel(f"v{ver}")
        v.setObjectName("welcomeHeroVersion")
        v.setAlignment(Qt.AlignCenter)
        lay.addWidget(v)

        s = QLabel("一个专为辩论爱好者打造的智能写作与训练平台")
        s.setObjectName("welcomeHeroSub")
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)

        f = QLabel("● 辩论稿编辑  ● AI 分析  ● 框架管理  ● 模拟训练\n"
                   "● 接质训练    ● 资料池  ● 演讲词撰写  ● AI 扩写\n"
                   "● 笔记        ● 比赛管理")
        f.setObjectName("welcomeFeatureList")
        f.setAlignment(Qt.AlignCenter)
        lay.addWidget(f)
        return page

    def _build_step_cards(self):
        page = QWidget()
        page.setObjectName("welcomePage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(8)

        t = QLabel("核心功能速览 — 点击卡片跳转")
        t.setObjectName("welcomeSectionTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)

        scroll = self._make_scroll()
        container = QWidget()
        container.setObjectName("welcomeScrollBody")
        grid = QGridLayout(container)
        grid.setSpacing(10)
        # 顶部留出版本卡片高度，避免首行卡片被遮挡
        grid.setContentsMargins(0, self._content_top_margin, 0, 0)
        grid.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        for i, (sn, title, desc, act) in enumerate(_FEATURE_CARDS):
            card = ClickableCard(sn, title, desc, act)
            card.clicked.connect(self._on_card_clicked)
            self._feature_cards.append(card)
            grid.addWidget(card, i // 5, i % 5)

        # 所有卡片统一按字体实测尺寸放大，避免高 DPI 下文字被裁切
        fm_title = QFontMetrics(QFont("Microsoft YaHei", 11, QFont.Bold))
        fm_desc = QFontMetrics(QFont("Microsoft YaHei", 10))
        max_title_w = max(fm_title.horizontalAdvance(t) for _, t, _, _ in _FEATURE_CARDS)
        max_desc_w = max(fm_desc.horizontalAdvance(d) for _, _, d, _ in _FEATURE_CARDS)
        card_w = max(152, min(188, max(max_title_w, max_desc_w) + 36))
        card_h = max(140, 22 + 34 + 8 + fm_title.height() + 2 * fm_desc.height() + 8)
        for card in self._feature_cards:
            card.setFixedSize(card_w, card_h)

        scroll.setWidget(container)
        lay.addWidget(scroll, stretch=1)
        return page

    def _build_step_guide(self):
        page = QWidget()
        page.setObjectName("welcomePage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(8)

        t = QLabel("快速上手 — 5 步学会使用 StarDebate")
        t.setObjectName("welcomeSectionTitle")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)

        scroll = self._make_scroll()
        container = QWidget()
        container.setObjectName("welcomeScrollBody")
        col = QVBoxLayout(container)
        col.setContentsMargins(0, self._content_top_margin, 0, 0)
        col.setSpacing(10)
        for num, title, desc, btn_text, action in _GUIDE_STEPS:
            card = GuideStepCard(num, title, desc, btn_text, action)
            card.jump.connect(self._navigate_to)
            self._guide_cards.append(card)
            col.addWidget(card)
        col.addStretch(1)
        scroll.setWidget(container)
        lay.addWidget(scroll, stretch=1)
        return page

    def _build_step_changelog(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self._cl_view = ChangelogView(log_client=self._log)
        lay.addWidget(self._cl_view)
        return page

    def _build_step_complete(self):
        page = QWidget()
        page.setObjectName("welcomePage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(14)
        lay.setAlignment(Qt.AlignCenter)

        self._check_icon = QLabel()
        self._check_icon.setObjectName("welcomeCompleteIcon")
        self._check_icon.setFixedSize(68, 68)
        self._check_icon.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._check_icon, 0, Qt.AlignCenter)
        self._render_check_icon()

        d = QLabel("准备就绪！")
        d.setObjectName("welcomeCompleteTitle")
        d.setAlignment(Qt.AlignCenter)
        lay.addWidget(d)

        t = QLabel("你已经了解了 StarDebate 的基本功能。\n现在可以开始你的辩论之旅了！")
        t.setObjectName("welcomeCompleteDesc")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)

        self._chk = GuideCheckBox(
            "不再显示此引导",
            checked=self._manager.is_auto_show_disabled(),
        )
        self._chk.toggled.connect(self._on_dont_show_changed)
        lay.addWidget(self._chk, 0, Qt.AlignCenter)

        btn = StarButton("开始使用 StarDebate", layout_mode="text_only",
                         accent=tc("accent"))
        btn.setObjectName("primaryBtnStar")
        btn_font = QFont("Microsoft YaHei", 12, QFont.Bold)
        btn.setFont(btn_font)
        btn.setFixedHeight(max(44, QFontMetrics(btn_font).height() + 18))
        btn.setMinimumWidth(240)
        btn.clicked.connect(self._on_complete)
        lay.addWidget(btn, 0, Qt.AlignCenter)
        return page

    # ── 辅助 ────────────────────────────────────────────────────

    def _make_scroll(self) -> QScrollArea:
        """创建透明背景的滚动区。"""
        scroll = QScrollArea()
        scroll.setObjectName("welcomeScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        return scroll

    def _render_check_icon(self):
        """渲染完成页对勾图标（主题色 accent_green）。"""
        if self._check_icon is None:
            return
        path = os.path.join(get_resource_root(), "icon", "common", "check.svg")
        if os.path.isfile(path):
            self._check_icon.setPixmap(
                render_svg_themed(path, 68, color_key="accent_green")
            )
        else:
            self._check_icon.setText("✓")

    def _sync_nav_icons(self):
        """按当前主题重渲导航按钮箭头（路径图标由 StarButton 内部矢量渲染）。"""
        self._btn_prev.refresh_icon()
        self._btn_next.refresh_icon()
        self._btn_next.setIconVisible(self._current_step != self._total_steps - 1)

    def _update_step(self):
        self._stack.setCurrentIndex(self._current_step)
        self._indicator.setText(f"步骤 {self._current_step + 1}/{self._total_steps}")
        self._btn_prev.setVisible(self._current_step > 0)
        self._btn_next.setText("完成" if self._current_step == self._total_steps - 1 else "下一步")
        self._btn_next.setIconVisible(self._current_step != self._total_steps - 1)
        titles = ["欢迎使用 StarDebate", "核心功能速览", "快速上手", "更新日志", "完成设置"]
        if self._current_step < len(titles):
            self._title_lbl.setText(titles[self._current_step])
        # 版本卡片只在重做的 4 页显示，更新日志页保持原样
        self._version_badge.setVisible(self._current_step != 3)

    # ── 事件 ────────────────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        self._version_badge.raise_()

    def _on_next(self):
        if self._log:
            self._log.info(f"[WELCOME] 下一步: step {self._current_step + 1} -> "
                           f"{min(self._current_step + 2, self._total_steps)}")
        if self._current_step == self._total_steps - 1:
            self._on_complete()
        else:
            self._current_step += 1
            self._update_step()

    def _on_prev(self):
        if self._log:
            self._log.info(f"[WELCOME] 上一步: step {self._current_step + 1} -> {self._current_step}")
        if self._current_step > 0:
            self._current_step -= 1
            self._update_step()

    def _on_skip(self):
        if self._log:
            self._log.info("[WELCOME] 用户点击跳过")
        self.skipped.emit()
        self.finished.emit()

    def _on_close(self):
        if self._changelog_only_mode:
            # 纯日志模式关闭：不保存版本号，恢复进入前的步骤
            self._changelog_only_mode = False
            self._current_step = self._prev_step_before_changelog
            self._restore_nav_controls()
            self._update_step()
            if self._log:
                self._log.info(f"[WELCOME] 退出纯日志模式，恢复步骤 {self._current_step}")
            cs = getattr(self._mw, 'centre_stack', None)
            if cs and cs.count() > 0:
                cs.setCurrentIndex(0)
            return
        if self._log:
            self._log.info("[WELCOME] 用户关闭引导")
        self.finished.emit()

    def _on_dont_show_changed(self, checked: bool):
        disabled = bool(checked)
        self._manager.set_auto_show_disabled(disabled)
        if self._log:
            self._log.info(f"[WELCOME] 「不再显示此引导」切换: {disabled}")

    def _on_complete(self):
        if self._log:
            self._log.info("[WELCOME] 用户完成引导")
        # 兜底同步一次勾选状态（正常路径已在 stateChanged 中即时保存）
        self._manager.set_auto_show_disabled(self._chk.isChecked())
        self.completed.emit()
        self.finished.emit()

    def _on_card_clicked(self, action: str):
        self._navigate_to(action)

    def _navigate_to(self, action: str):
        self._on_close()
        jump_map = {
            "open_debate":    lambda: self._mw._on_new_debate(),
            "open_analysis":  lambda: self._switch_centre(3),
            "open_framework": lambda: self._switch_centre(8),
            "open_training":  lambda: self._toggle_right("training"),
            "open_cross":     lambda: self._switch_centre(6),
            "open_material":  lambda: self._toggle_right("material"),
            "open_speech":    lambda: self._toggle_right("speech_writer"),
            "open_expand":    lambda: self._toggle_right("ai_expand"),
            "open_notes":     lambda: self._toggle_right("notes"),
            "open_tournament": lambda: self._mw._toggle_match_schedule(),
            "open_project":   lambda: self._toggle_left("project"),
            "open_editor":    lambda: self._switch_centre(2),
        }
        fn = jump_map.get(action)
        if fn:
            QTimer.singleShot(100, fn)

    def _switch_centre(self, idx: int):
        cs = getattr(self._mw, 'centre_stack', None)
        if cs and idx < cs.count():
            cs.setCurrentIndex(idx)

    def _toggle_right(self, name):
        m = {"speech_writer": "_toggle_speech_writer_panel",
             "ai_expand": "_toggle_ai_expand_panel",
             "notes": "_toggle_notes_panel",
             "training": "_toggle_training_panel",
             "material": "_toggle_material_pool"}
        fn_name = m.get(name)
        if fn_name:
            getattr(self._mw, fn_name, lambda: None)()

    def _toggle_left(self, name):
        if name == "project":
            self._mw._toggle_project_tree()
