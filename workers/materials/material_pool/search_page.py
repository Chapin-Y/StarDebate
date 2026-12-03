"""search_page.py — 资料池检索结果页（纯 Qt）

布局：顶部控制行（结果计数 / 全部·AI语义·关键词 / 排序 / 返回）
      + 左结果流（卡片 + 分页）+ 右信息栏（相关检索 / 命中来源 / 本次检索 / 检索说明）
右栏在页面可用宽度 < 880px 时自动隐藏。

本页面只负责渲染与交互转发；搜索、分页、筛选、排序、AI 精排都在 manager 中。
"""
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFrame, QLabel, QPushButton,
    QScrollArea, QComboBox, QButtonGroup, QSizePolicy,
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QFontMetrics

from components.theme.theme_colors import tc
from components.resources.icon_loader import load_common_icon
from . import search_meta as sm
from .pool_widgets import (
    PoolIconButton, make_badge, make_rail_card, make_rail_row,
    theme_signature,
)

_RAIL_WIDTH = 300
_RAIL_HIDE_BELOW = 880


class SearchPage(QWidget):
    """检索结果页。manager 通过 render(view) 推送完整视图状态。"""

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self._mgr = manager
        self._theme_sig = theme_signature()
        self._view = {}
        self._visible_results = []
        self._build_ui()

    # ══════════════ UI 构建 ══════════════

    def _build_ui(self):
        self.setObjectName("poolSearchPage")
        # QWidget 子类必须显式开启才能绘制 QSS 背景
        self.setAttribute(Qt.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # ── 顶部控制行 ──
        bar = QFrame()
        bar.setObjectName("poolSearchToolbar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(8)

        self._count_label = QLabel("搜索结果")
        self._count_label.setObjectName("poolResultCount")
        h.addWidget(self._count_label)

        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_buttons = {}
        for mode in ("all", "ai", "keyword"):
            btn = QPushButton("")
            btn.setObjectName("poolFilterBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("filterMode", mode)
            btn.clicked.connect(lambda _c=False, m=mode: self._on_filter(m))
            self._filter_group.addButton(btn)
            self._filter_buttons[mode] = btn
            h.addWidget(btn)
        self._filter_buttons["all"].setChecked(True)

        h.addStretch(1)

        sort_label = QLabel("排序")
        sort_label.setObjectName("poolSortLabel")
        h.addWidget(sort_label)
        self._sort_combo = QComboBox()
        self._sort_combo.setObjectName("poolSortCombo")
        self._sort_combo.setCursor(Qt.PointingHandCursor)
        for mode, label in (
            (sm.SORT_RELEVANCE, "按相关度"),
            (sm.SORT_BM25, "按关键词得分"),
            (sm.SORT_MTIME, "按修改时间"),
        ):
            self._sort_combo.addItem(label, mode)
        self._sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        h.addWidget(self._sort_combo)

        self._back_btn = PoolIconButton("返回", "back.svg")
        self._back_btn.setObjectName("poolBackBtn")
        self._back_btn.clicked.connect(self._mgr.back_to_welcome)
        h.addWidget(self._back_btn)

        root.addWidget(bar)

        # ── 主体：左结果流 + 右信息栏 ──
        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(6)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("poolSearchScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._container = QWidget()
        self._container.setObjectName("poolSearchContainer")
        self._list_layout = QVBoxLayout(self._container)
        self._list_layout.setContentsMargins(2, 2, 2, 2)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._container)
        left.addWidget(self._scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._footer_label = QLabel("")
        self._footer_label.setObjectName("poolResultFooter")
        footer.addWidget(self._footer_label)
        footer.addStretch(1)
        self._prev_btn = QPushButton("上一页")
        self._prev_btn.setObjectName("poolPageBtn")
        self._prev_btn.setCursor(Qt.PointingHandCursor)
        self._prev_btn.clicked.connect(self._mgr.prev_page)
        footer.addWidget(self._prev_btn)
        self._page_label = QLabel("1/1")
        self._page_label.setObjectName("poolPageLabel")
        footer.addWidget(self._page_label)
        self._next_btn = QPushButton("下一页")
        self._next_btn.setObjectName("poolPageBtn")
        self._next_btn.setCursor(Qt.PointingHandCursor)
        self._next_btn.clicked.connect(self._mgr.next_page)
        footer.addWidget(self._next_btn)
        self._footer_bar = QFrame()
        self._footer_bar.setObjectName("poolResultFooterBar")
        self._footer_bar.setLayout(footer)

        body.addLayout(left, 1)

        self._rail_scroll = QScrollArea()
        self._rail_scroll.setObjectName("poolRailScroll")
        self._rail_scroll.setWidgetResizable(True)
        self._rail_scroll.setFixedWidth(_RAIL_WIDTH)
        self._rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        rail_host = QWidget()
        rail_host.setObjectName("poolRailHost")
        self._rail_layout = QVBoxLayout(rail_host)
        self._rail_layout.setContentsMargins(0, 0, 2, 0)
        self._rail_layout.setSpacing(10)
        self._rail_layout.addStretch(1)
        self._rail_scroll.setWidget(rail_host)
        body.addWidget(self._rail_scroll)

    # ══════════════ 外部入口 ══════════════

    def render(self, view: dict):
        """按 manager 组装的状态整体重绘。"""
        self._view = view
        items = view.get("page_items", [])
        self._visible_results = view.get("visible_items", [])
        self._sync_toolbar(view)
        self._render_cards(items, view)
        self._render_footer(view)
        self._render_rail(view)

    def refresh_theme(self):
        """主题切换后重绘（图标与高亮色都重新取）。"""
        self._theme_sig = theme_signature()
        self._back_btn.refresh_icon()
        if self._view:
            self.render(self._view)

    def showEvent(self, event):
        if self._theme_sig != theme_signature():
            self.refresh_theme()
        super().showEvent(event)

    # ══════════════ 顶部控制行 ══════════════

    def _sync_toolbar(self, view: dict):
        total = view.get("total", 0)
        sources = view.get("sources", {})
        self._count_label.setText(f"搜索结果  {total}")

        labels = {
            "all": f"全部 {total}",
            "ai": f"AI 语义 {sources.get(sm.SOURCE_AI, 0)}",
            "keyword": f"关键词 {sources.get(sm.SOURCE_FULLTEXT, 0) + sources.get(sm.SOURCE_BM25, 0)}",
        }
        ai_available = bool(view.get("ai_available"))
        for mode, btn in self._filter_buttons.items():
            btn.setText(labels[mode])
            btn.setChecked(mode == view.get("filter_mode", "all"))
            if mode == "ai" and not ai_available:
                btn.setEnabled(False)
                btn.setToolTip("未配置 API Key，AI 语义检索不可用")
            else:
                btn.setEnabled(True)
                btn.setToolTip("")

        idx = self._sort_combo.findData(view.get("sort_mode", sm.SORT_RELEVANCE))
        if idx >= 0 and idx != self._sort_combo.currentIndex():
            self._sort_combo.blockSignals(True)
            self._sort_combo.setCurrentIndex(idx)
            self._sort_combo.blockSignals(False)

    def _on_filter(self, mode: str):
        self._mgr.set_filter_mode(mode)

    def _on_sort_changed(self, _index: int):
        mode = self._sort_combo.currentData()
        if mode:
            self._mgr.set_sort_mode(mode)

    # ══════════════ 结果卡 ══════════════

    def _clear_cards(self):
        self._list_layout.removeWidget(self._footer_bar)
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()

    def _render_cards(self, items: list, view: dict):
        self._clear_cards()
        query = view.get("query", "")
        if not items:
            hint = QLabel(view.get("empty_hint", "没有匹配的资料。"))
            hint.setObjectName("poolEmptyHint")
            hint.setAlignment(Qt.AlignCenter)
            hint.setWordWrap(True)
            self._list_layout.addWidget(hint)
        else:
            for item in items:
                self._list_layout.addWidget(self._build_card(item, query))
        self._list_layout.addWidget(self._footer_bar)
        self._list_layout.addStretch(1)

    def _build_card(self, item: dict, query: str) -> QFrame:
        card = QFrame()
        card.setObjectName("poolResultCard")
        card.setProperty("result_id", sm.item_key(item))
        card.setCursor(Qt.PointingHandCursor)
        card.mousePressEvent = lambda ev, it=item: self._mgr.on_card_activated(it)

        ly = QVBoxLayout(card)
        ly.setContentsMargins(14, 12, 14, 12)
        ly.setSpacing(6)

        # 标题行：文件图标 + 标题 + 来源徽章
        top = QHBoxLayout()
        top.setSpacing(8)
        icon_lbl = QLabel()
        icon_lbl.setObjectName("poolCardIcon")
        icon_lbl.setFixedSize(18, 18)
        icon = load_common_icon("file.svg", size=16)
        if icon is not None:
            icon_lbl.setPixmap(icon.pixmap(16, 16))
        top.addWidget(icon_lbl)

        title = QLabel(item.get("title") or item.get("file", "未知"))
        title.setObjectName("poolCardTitle")
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top.addWidget(title, 1)

        kind = sm.classify_source(item, query)
        top.addWidget(make_badge(kind, sm.source_badge(item, query)))
        ly.addLayout(top)

        # 摘要（命中词高亮）
        summary = item.get("ai_summary") or item.get("summary") or item.get("snippet") or ""
        summary = str(summary).strip()
        if len(summary) > 160:
            summary = summary[:160].rstrip() + "…"
        if summary:
            body = QLabel()
            body.setObjectName("poolCardSummary")
            body.setWordWrap(True)
            body.setTextFormat(Qt.RichText)
            body.setText(sm.highlight_html(summary, sm.highlight_terms(query), tc("accent_blue")))
            ly.addWidget(body)

        # 元信息行
        meta = item.get("meta") or {}
        parts = []
        ext = (item.get("file_type") or "").lstrip(".").upper()
        if ext:
            parts.append(ext)
        size = sm.format_size(meta.get("size"))
        if size:
            parts.append(size)
        mc = item.get("match_count", 0)
        if mc:
            parts.append(f"{mc} 处命中")
        if kind == sm.SOURCE_FULLTEXT:
            parts.append("标题完全匹配")
        elif kind == sm.SOURCE_AI:
            parts.append("语义相关")
        if parts:
            meta_lbl = QLabel(" · ".join(parts))
            meta_lbl.setObjectName("poolCardMeta")
            ly.addWidget(meta_lbl)
        return card

    def _render_footer(self, view: dict):
        total = view.get("total", 0)
        page = view.get("page", 0)
        pages = view.get("pages", 1)
        start = page * sm.PAGE_SIZE + 1 if total else 0
        end = min((page + 1) * sm.PAGE_SIZE, total)
        if total:
            self._footer_label.setText(f"第 {page + 1}/{pages} 页 · 已显示 {start}-{end} / {total} 条")
        else:
            self._footer_label.setText("没有匹配结果")
        self._page_label.setText(f"{page + 1}/{pages}")
        self._prev_btn.setEnabled(page > 0)
        self._next_btn.setEnabled(page + 1 < pages)

    # ══════════════ 右栏 ══════════════

    def _clear_rail(self):
        while self._rail_layout.count():
            item = self._rail_layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()

    def _render_rail(self, view: dict):
        self._clear_rail()
        self._add_suggestion_card(view)
        self._add_source_card(view)
        self._add_stats_card(view)
        self._add_explain_card(view)
        self._rail_layout.addStretch(1)

    def _add_suggestion_card(self, view: dict):
        suggestions = view.get("suggestions") or []
        if not suggestions:
            return
        card, ly = make_rail_card("相关检索")
        for text in suggestions:
            btn = PoolIconButton("", "search.svg", icon_size=13)
            btn.setObjectName("poolSuggestionBtn")
            fm = QFontMetrics(btn.font())
            btn.setText(fm.elidedText(text, Qt.ElideRight, _RAIL_WIDTH - 90))
            btn.setToolTip(text)
            btn.clicked.connect(lambda _c=False, q=text: self._mgr.search_with_query(q))
            ly.addWidget(btn)
        self._rail_layout.addWidget(card)

    def _add_source_card(self, view: dict):
        sources = view.get("sources") or {}
        total = max(1, view.get("total", 0))
        rows = (
            (sm.SOURCE_AI, "AI 语义", "poolSourceBarAI"),
            (sm.SOURCE_FULLTEXT, "全文命中", "poolSourceBarFull"),
            (sm.SOURCE_BM25, "关键词", "poolSourceBarBM25"),
        )
        card, ly = make_rail_card("命中来源")
        for kind, label, bar_name in rows:
            count = sources.get(kind, 0)
            ly.addWidget(make_rail_row(label, f"{count} 份"))
            bar = QFrame()
            bar.setObjectName("poolSourceBarTrack")
            bar.setFixedHeight(4)
            inner = QFrame(bar)
            inner.setObjectName(bar_name)
            ratio = count / total
            inner.setFixedHeight(4)
            inner.setMinimumWidth(0)
            bar._inner = inner  # 布局后按比例设定宽度
            bar._ratio = ratio
            ly.addWidget(bar)

            def _resize(ev, track=bar):
                track._inner.setGeometry(
                    0, 0, int(track.width() * track._ratio), track.height())
            bar.resizeEvent = _resize
        self._rail_layout.addWidget(card)

    def _add_stats_card(self, view: dict):
        card, ly = make_rail_card("本次检索")
        ly.addWidget(make_rail_row("资料总数", f"{view.get('pool_total', 0)} 份"))
        ly.addWidget(make_rail_row("命中", f"{view.get('total', 0)} 份"))
        duration = sm.format_duration(view.get("elapsed_ms"))
        if duration:
            ly.addWidget(make_rail_row("耗时", duration))
        ly.addWidget(make_rail_row(
            "排序",
            sm.render_sort_label(view.get("sort_mode", sm.SORT_RELEVANCE),
                                 bool(view.get("ai_available"))),
        ))
        if view.get("ai_state") == "running":
            ly.addWidget(make_rail_row(
                "AI 精排",
                f"{view.get('ai_completed', 0)} / {view.get('ai_total', 0)}",
            ))
        self._rail_layout.addWidget(card)

    def _add_explain_card(self, view: dict):
        card, ly = make_rail_card("检索说明")
        if view.get("ai_available"):
            text = ("「全部」合并 AI 语义排序与关键词命中的结果；两者评分口径不同，"
                    "仅在各自分组内可比。AI 精排只覆盖前若干条命中。")
        else:
            text = ("未配置 API Key，本次仅使用关键词（BM25）检索；"
                    "命中来源只包含「全文命中」与「关键词」两类。")
        lbl = QLabel(text)
        lbl.setObjectName("poolRailExplain")
        lbl.setWordWrap(True)
        lbl.setMinimumHeight(48)
        lbl.setMaximumWidth(_RAIL_WIDTH - 40)
        ly.addWidget(lbl)
        self._rail_layout.addWidget(card)

    # ══════════════ 响应式 ══════════════

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rail_scroll.setVisible(self.width() >= _RAIL_HIDE_BELOW)

    def focus_search(self):
        """供 manager 在切到检索页时把焦点交给标题栏搜索框。"""
        QTimer.singleShot(0, self._mgr.focus_search_input)
