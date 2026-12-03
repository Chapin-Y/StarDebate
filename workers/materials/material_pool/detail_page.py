"""detail_page.py — 资料池搜索结果详情页（纯 Qt，三页签）

结构：
  面包屑（返回结果 / 路径 / Esc 提示）
  → 标题块（标题 + AI 摘要徽章 + 元信息 + 复制/导出/源文件/加入 STDB）
  → 三页签（概要 / 匹配段落 / 全文）
  → 左内容 + 右信息栏（文件信息 / 检索评分 / 相关标签 / 同主题资料）
  → 上一条 / 下一条

数据全部由 MaterialPoolManager 通过 populate() 注入，本文件不做搜索。
"""
import os
import datetime

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFrame,
    QLabel, QPushButton, QTextEdit, QScrollArea, QSizePolicy,
    QStackedWidget, QTableWidget, QTableWidgetItem, QHeaderView,
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QFontMetrics, QTextCharFormat, QColor

from components.theme.theme_colors import tc
from workers.platform.common import FlowLayout
from . import search_meta as sm
from .pool_widgets import (
    PoolIconButton, make_badge, make_rail_card, make_rail_row,
    make_score_bar, theme_signature, bold_font,
)

_RAIL_WIDTH = 300
_RAIL_HIDE_BELOW = 880


def _fmt_mtime(value) -> str:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


class DetailPage(QWidget):
    """结果详情页：三页签 + 右信息栏 + 上下文定位。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mgr = None
        self._r: dict = {}
        self._full_text = ""
        self._query = ""
        self._index = -1
        self._total = 0
        self._related: list = []
        self._theme_sig = theme_signature()
        self._nav_items: list = []
        self._build_static_ui()

    # ══════════════ 静态骨架 ══════════════

    def _build_static_ui(self):
        self.setObjectName("detailPageContainer")
        # QWidget 子类必须显式开启才能绘制 QSS 背景
        self.setAttribute(Qt.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # ── 面包屑 ──
        crumb = QFrame()
        crumb.setObjectName("poolDetailCrumb")
        h = QHBoxLayout(crumb)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(8)
        self._back_btn = PoolIconButton("返回结果", "back.svg", icon_size=13)
        self._back_btn.setObjectName("poolBackBtn")
        self._back_btn.clicked.connect(self._go_back)
        h.addWidget(self._back_btn)
        self._crumb_path = QLabel("")
        self._crumb_path.setObjectName("poolDetailCrumbPath")
        self._crumb_path.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        h.addWidget(self._crumb_path, 1)
        esc = QLabel("Esc 返回列表")
        esc.setObjectName("poolDetailEscHint")
        h.addWidget(esc)
        root.addWidget(crumb)

        # ── 标题块 ──
        header = QFrame()
        header.setObjectName("poolDetailHeader")
        hv = QVBoxLayout(header)
        hv.setContentsMargins(16, 14, 16, 14)
        hv.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        left_block = QHBoxLayout()
        left_block.setSpacing(8)
        self._title = QLabel("")
        self._title.setObjectName("poolDetailTitle")
        self._title.setWordWrap(True)
        self._title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        left_block.addWidget(self._title, 0, Qt.AlignTop)
        self._badge_row = QHBoxLayout()
        self._badge_row.setSpacing(6)
        left_block.addLayout(self._badge_row)
        left_block.addStretch(1)
        title_row.addLayout(left_block, 1)
        title_row.addSpacing(8)

        self._btn_copy = PoolIconButton("复制", "copy.svg")
        self._btn_copy.setObjectName("poolActionBtn")
        self._btn_copy.clicked.connect(lambda: self._action("copy"))
        title_row.addWidget(self._btn_copy)
        self._btn_export = PoolIconButton("导出", "export.svg")
        self._btn_export.setObjectName("poolActionBtn")
        self._btn_export.clicked.connect(lambda: self._action("export"))
        title_row.addWidget(self._btn_export)
        self._btn_open = PoolIconButton("源文件", "link.svg")
        self._btn_open.setObjectName("poolActionBtn")
        self._btn_open.clicked.connect(lambda: self._action("open_file"))
        title_row.addWidget(self._btn_open)
        self._btn_stdb = PoolIconButton("加入 STDB", "plus.svg")
        self._btn_stdb.setObjectName("poolPrimaryBtn")
        self._btn_stdb.clicked.connect(lambda: self._action("stdb"))
        title_row.addWidget(self._btn_stdb)
        hv.addLayout(title_row)

        self._meta = QLabel("")
        self._meta.setObjectName("poolDetailMeta")
        self._meta.setWordWrap(True)
        hv.addWidget(self._meta)
        root.addWidget(header)

        # ── 三页签 ──
        tabs = QFrame()
        tabs.setObjectName("poolDetailTabs")
        th = QHBoxLayout(tabs)
        th.setContentsMargins(10, 4, 10, 0)
        th.setSpacing(4)
        self._tab_buttons = {}
        tab_titles = {"summary": "概要", "match": "匹配段落", "full": "全文"}
        for idx, key in enumerate(("summary", "match", "full")):
            btn = QPushButton(tab_titles[key])
            btn.setObjectName("poolTabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._switch_tab(k))
            th.addWidget(btn)
            self._tab_buttons[key] = btn
        th.addStretch(1)
        root.addWidget(tabs)
        self._tab_buttons["summary"].setChecked(True)

        # ── 主体 ──
        body = QHBoxLayout()
        body.setSpacing(10)
        root.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(6)
        self._stack = QStackedWidget()
        self._stack.setObjectName("poolDetailStack")
        self._summary_scroll, self._summary_layout = self._make_scroll_page("poolSummaryScroll", "poolSummaryHost")
        self._match_scroll, self._match_layout = self._make_scroll_page("poolMatchScroll", "poolMatchHost")
        self._full_scroll, self._full_layout = self._make_scroll_page("poolFullScroll", "poolFullHost")
        for page in (self._summary_scroll, self._match_scroll, self._full_scroll):
            self._stack.addWidget(page)
        left.addWidget(self._stack, 1)

        nav = QFrame()
        nav.setObjectName("poolDetailNav")
        nh = QHBoxLayout(nav)
        nh.setContentsMargins(0, 6, 0, 0)
        nh.setSpacing(8)
        self._nav_prev = QPushButton("上一条")
        self._nav_prev.setObjectName("poolNavBtn")
        self._nav_prev.setCursor(Qt.PointingHandCursor)
        self._nav_prev.clicked.connect(lambda: self._navigate(-1))
        nh.addWidget(self._nav_prev)
        self._nav_label = QLabel("")
        self._nav_label.setObjectName("poolNavLabel")
        self._nav_label.setAlignment(Qt.AlignCenter)
        nh.addStretch(1)
        nh.addWidget(self._nav_label)
        nh.addStretch(1)
        self._nav_next = QPushButton("下一条")
        self._nav_next.setObjectName("poolNavBtn")
        self._nav_next.setCursor(Qt.PointingHandCursor)
        self._nav_next.clicked.connect(lambda: self._navigate(1))
        nh.addWidget(self._nav_next)
        left.addWidget(nav)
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

        # Esc 返回（页面级，仅本页可见时生效）
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence
        self._esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc.activated.connect(self._go_back)

    def _make_scroll_page(self, scroll_name: str, host_name: str):
        scroll = QScrollArea()
        scroll.setObjectName(scroll_name)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        host.setObjectName(host_name)
        ly = QVBoxLayout(host)
        ly.setContentsMargins(14, 12, 14, 12)
        ly.setSpacing(10)
        ly.addStretch(1)
        scroll.setWidget(host)
        return scroll, ly

    # ══════════════ 数据入口 ══════════════

    def populate(self, r: dict, full_text: str = "", manager=None,
                 query: str = "", index: int = -1, total: int = 0,
                 related=None, nav_items=None):
        """填充整页。manager 为空时按钮不可用（预览/测试场景）。"""
        self._r = r or {}
        self._full_text = full_text or ""
        self._mgr = manager or self._mgr
        self._query = query or ""
        self._index = index
        self._total = total
        self._related = list(related or [])
        self._nav_items = list(nav_items or [])

        self._rebuild_header()
        self._rebuild_summary()
        self._rebuild_match()
        self._rebuild_full()
        self._rebuild_rail()
        self._rebuild_nav()
        self._switch_tab("summary")

    def refresh_theme(self):
        if not self._r:
            return
        self._theme_sig = theme_signature()
        self._btn_back_or_none()
        self.populate(self._r, self._full_text, self._mgr, self._query,
                      self._index, self._total, self._related, self._nav_items)

    def _btn_back_or_none(self):
        for btn in (self._back_btn, self._btn_copy, self._btn_export,
                    self._btn_open, self._btn_stdb):
            btn.refresh_icon()

    def showEvent(self, event):
        if self._theme_sig != theme_signature():
            self.refresh_theme()
        super().showEvent(event)

    # ══════════════ 标题块 ══════════════

    def _clear_badges(self):
        while self._badge_row.count():
            item = self._badge_row.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()

    def _rebuild_header(self):
        r = self._r
        self._title.setText(r.get("title") or r.get("file", "未知"))
        self._clear_badges()
        if r.get("ai_summary"):
            self._badge_row.addWidget(make_badge("ai", "AI 摘要"))

        rel = r.get("rel_path") or r.get("file", "")
        self._crumb_path.setText(f"资料库 / {rel}")
        self._crumb_path.setToolTip(rel)

        meta = r.get("meta") or {}
        parts = []
        ext = (r.get("file_type") or "").lstrip(".").upper()
        if ext:
            parts.append(ext)
        size = sm.format_size(meta.get("size"))
        if size:
            parts.append(size)
        if rel:
            parts.append(rel)
        mc = r.get("match_count", 0)
        if mc:
            parts.append(f"{mc} 处匹配")
        self._meta.setText("  ·  ".join(parts))

        self._btn_stdb.setEnabled(self._mgr is not None)
        self._btn_open.setEnabled(bool(r.get("file_path")))

    # ══════════════ 页签切换 ══════════════

    def _switch_tab(self, key: str):
        order = ("summary", "match", "full")
        self._stack.setCurrentIndex(order.index(key))
        for k, btn in self._tab_buttons.items():
            btn.setChecked(k == key)

    # ══════════════ 概要页 ══════════════

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()
            child = item.layout() if item else None
            if child is not None:
                DetailPage._clear_layout(child)

    def _section_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("poolSectionTitle")
        return lbl

    def _card(self, name: str = "poolDetailCard"):
        card = QFrame()
        card.setObjectName(name)
        ly = QVBoxLayout(card)
        ly.setContentsMargins(14, 12, 14, 12)
        ly.setSpacing(8)
        return card, ly

    def _rebuild_summary(self):
        self._clear_layout(self._summary_layout)
        r = self._r

        summary = r.get("ai_summary") or ""
        key_points = r.get("ai_key_points") or []
        if summary or key_points:
            head = QHBoxLayout()
            head.addWidget(self._section_title("AI 分析摘要"))
            head.addStretch(1)
            note = QLabel("基于本次检索生成")
            note.setObjectName("poolMutedText")
            head.addWidget(note)
            self._summary_layout.addLayout(head)
            card, ly = self._card()
            if summary:
                lbl = QLabel(summary)
                lbl.setObjectName("poolBodyText")
                lbl.setWordWrap(True)
                ly.addWidget(lbl)
            self._summary_layout.addWidget(card)

            if key_points:
                self._summary_layout.addWidget(self._section_title("关键论点"))
                for i, point in enumerate(key_points[:6], 1):
                    row, rl = self._card("poolPointCard")
                    rl.setContentsMargins(12, 10, 12, 10)
                    h = QHBoxLayout()
                    h.setSpacing(10)
                    idx = QLabel(f"{i:02d}")
                    idx.setObjectName("poolPointIndex")
                    idx.setAlignment(Qt.AlignCenter)
                    idx.setFixedSize(28, 22)
                    h.addWidget(idx, 0, Qt.AlignTop)
                    txt = QLabel(str(point))
                    txt.setObjectName("poolBodyText")
                    txt.setWordWrap(True)
                    h.addWidget(txt, 1)
                    rl.addLayout(h)
                    self._summary_layout.addWidget(row)
        else:
            snippet = r.get("summary") or r.get("snippet") or ""
            self._summary_layout.addWidget(self._section_title("资料摘要"))
            card, ly = self._card()
            lbl = QLabel(snippet or "未启用 AI 语义分析，本次展示检索片段。")
            lbl.setObjectName("poolBodyText")
            lbl.setWordWrap(True)
            ly.addWidget(lbl)
            self._summary_layout.addWidget(card)

        self._summary_layout.addStretch(1)

    # ══════════════ 匹配段落页 ══════════════

    @staticmethod
    def _paragraph_terms(text: str, query: str) -> list[str]:
        """段落里实际命中的查询词（用于「命中「药」」标签）。"""
        hit = [t for t in sm.split_terms(query) if t and t in (text or "").lower()]
        return hit[:2]

    def _rebuild_match(self):
        self._clear_layout(self._match_layout)
        paragraphs = self._r.get("matched_paragraphs") or []
        n = len(paragraphs)
        self._tab_buttons["match"].setText(f"匹配段落 {n}" if n else "匹配段落")

        if not n:
            card, ly = self._card()
            lbl = QLabel("本次检索没有提取到匹配段落。可切到「全文」页浏览资料内容。")
            lbl.setObjectName("poolMutedText")
            lbl.setWordWrap(True)
            ly.addWidget(lbl)
            self._match_layout.addWidget(card)
            self._match_layout.addStretch(1)
            return

        head = QHBoxLayout()
        head.addWidget(self._section_title(f"匹配段落（共 {n} 处）"))
        head.addStretch(1)
        hint = QLabel("按段落相关度排序")
        hint.setObjectName("poolMutedText")
        head.addWidget(hint)
        self._match_layout.addLayout(head)

        is_table = (self._r.get("file_type") or "").lower() in (".xlsx", ".csv")
        for i, mp in enumerate(paragraphs[:8], 1):
            text = mp.get("text", "") if isinstance(mp, dict) else str(mp)
            card, ly = self._card()
            top = QHBoxLayout()
            top.setSpacing(6)
            idx = QLabel(f"段落 {i:02d}")
            idx.setObjectName("poolParagraphIndex")
            top.addWidget(idx)
            hits = self._paragraph_terms(text, self._query)
            for term in hits:
                tag = QLabel(f"命中「{term}」")
                tag.setObjectName("poolHitTag")
                top.addWidget(tag)
            top.addStretch(1)
            if not is_table and text:
                jump = QPushButton("查看上下文")
                jump.setObjectName("poolLinkBtn")
                jump.setCursor(Qt.PointingHandCursor)
                jump.clicked.connect(lambda _c=False, t=text: self._locate_in_full(t))
                top.addWidget(jump)
            ly.addLayout(top)

            body = QLabel(text)
            body.setObjectName("poolBodyText")
            body.setWordWrap(True)
            body.setTextFormat(Qt.RichText)
            body.setText(sm.highlight_html(text, sm.split_terms(self._query), tc("accent_blue")))
            ly.addWidget(body)
            self._match_layout.addWidget(card)

        self._match_layout.addStretch(1)

    # ══════════════ 全文页 ══════════════

    def _rebuild_full(self):
        self._clear_layout(self._full_layout)
        r = self._r
        is_table = (r.get("file_type") or "").lower() in (".xlsx", ".csv")
        fp = r.get("file_path", "")

        if is_table and fp and os.path.isfile(fp):
            table = self._build_table(fp)
            if table is not None:
                self._full_layout.addWidget(table)
                self._full_layout.addStretch(1)
                self._full_edit = None
                return

        self._full_edit = QTextEdit()
        self._full_edit.setObjectName("poolFullText")
        self._full_edit.setReadOnly(True)
        self._full_edit.setFont(QFont("Microsoft YaHei", 12))
        self._full_edit.setPlainText(self._full_text or r.get("summary") or "")
        self._full_layout.addWidget(self._full_edit, 1)

    def _locate_in_full(self, snippet: str):
        """切到全文页并定位首个命中片段（ExtraSelections，不改文档）。"""
        if not self._full_text:
            return
        self._switch_tab("full")
        needle = (snippet or "").strip()
        if not needle:
            return
        needle = needle[:60]
        doc = self._full_edit.document()
        cursor = doc.find(needle)
        if cursor.isNull():
            # 退一步：用查询词定位
            for term in sm.split_terms(self._query):
                cursor = doc.find(term)
                if not cursor.isNull():
                    break
        if cursor.isNull():
            return
        self._full_edit.setTextCursor(cursor)
        self._full_edit.ensureCursorVisible()

        sel = QTextEdit.ExtraSelection()
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(tc("selected_bg")))
        fmt.setForeground(QColor(tc("accent_blue")))
        sel.format = fmt
        sel.cursor = cursor
        selections = [sel]
        # 其余查询词也标出来（最多 20 处）
        for term in sm.split_terms(self._query):
            if len(selections) > 20 or not term:
                break
            c = doc.find(term)
            while not c.isNull() and len(selections) <= 20:
                s = QTextEdit.ExtraSelection()
                s.format = fmt
                s.cursor = c
                selections.append(s)
                c = doc.find(term, c)
        self._full_edit.setExtraSelections(selections)

    # ══════════════ 右侧栏 ══════════════

    def _clear_rail(self):
        self._clear_layout(self._rail_layout)

    def _rebuild_rail(self):
        self._clear_rail()
        r = self._r
        self._rail_layout.addWidget(self._file_info_card(r))
        self._rail_layout.addWidget(self._score_card(r))
        tags_card = self._tags_card(r)
        if tags_card is not None:
            self._rail_layout.addWidget(tags_card)
        related_card = self._related_card()
        if related_card is not None:
            self._rail_layout.addWidget(related_card)
        self._rail_layout.addStretch(1)

    def _file_info_card(self, r: dict):
        card, ly = make_rail_card("文件信息")
        meta = r.get("meta") or {}
        ext = (r.get("file_type") or "").lstrip(".").upper() or "—"
        size = sm.format_size(meta.get("size")) or "—"
        rel = r.get("rel_path") or r.get("file", "—")
        ly.addWidget(make_rail_row("格式", ext))
        ly.addWidget(make_rail_row("大小", size))
        rel_dir = os.path.dirname(rel).replace("\\", "/")
        position = f"data_pool/{rel_dir}/" if rel_dir else "data_pool/"
        ly.addWidget(make_rail_row("位置", position))
        mtime = _fmt_mtime(meta.get("mtime"))
        if mtime:
            ly.addWidget(make_rail_row("修改时间", mtime))
        return card

    def _score_card(self, r: dict):
        card, ly = make_rail_card("检索评分")
        ai = r.get("ai_score")
        if ai is not None:
            row = make_rail_row("AI 语义", f"{float(ai):.2f}")
            ly.addWidget(row)
            ly.addWidget(make_score_bar(float(ai), "ai"))
        bm25_raw = float(r.get("score", 0) or 0)
        norms = sm.normalize_bm25(self._nav_items or [r])
        bm25 = norms.get(sm.item_key(r), 1.0 if bm25_raw > 0 else 0.0)
        ly.addWidget(make_rail_row("BM25 关键词", f"{bm25_raw:.2f}"))
        ly.addWidget(make_score_bar(bm25, "bm25"))
        note = QLabel("评分仅用于排序，不代表内容质量")
        note.setObjectName("poolMutedText")
        note.setWordWrap(True)
        ly.addWidget(note)
        return card

    def _tags_card(self, r: dict):
        tags = sm.extract_tags(r, self._query)
        if not tags:
            return None
        card, ly = make_rail_card("相关标签")
        flow_host = QWidget()
        flow = FlowLayout(flow_host)
        flow.setSpacing(6)
        for tag in tags:
            chip = QLabel(tag)
            chip.setObjectName("poolTag")
            flow.addWidget(chip)
        ly.addWidget(flow_host)
        return card

    def _related_card(self):
        if not self._related:
            return None
        card, ly = make_rail_card(f"同主题资料  {len(self._related)} 份")
        for item in self._related[:3]:
            title = item.get("title") or item.get("file", "")
            btn = QPushButton()
            btn.setObjectName("poolRelatedBtn")
            btn.setCursor(Qt.PointingHandCursor)
            fm = QFontMetrics(btn.font())
            btn.setText("· " + fm.elidedText(title, Qt.ElideRight, _RAIL_WIDTH - 70))
            btn.setToolTip(title)
            btn.clicked.connect(lambda _c=False, it=item: self._open_related(it))
            ly.addWidget(btn)
        return card

    def _open_related(self, item: dict):
        if self._mgr is not None:
            self._mgr.show_detail(item)

    # ══════════════ 上/下一条 ══════════════

    def _rebuild_nav(self):
        total = len(self._nav_items) or self._total
        if self._index >= 0 and total:
            self._nav_label.setText(f"{self._index + 1} / {total}")
        else:
            self._nav_label.setText("")
        has_prev = self._index > 0
        has_next = 0 <= self._index < total - 1
        self._nav_prev.setEnabled(has_prev)
        self._nav_next.setEnabled(has_next)
        self._nav_prev.setToolTip("" if has_prev else "不适用（当前为首条结果）")
        self._nav_next.setToolTip("" if has_next else "不适用（当前为末条结果）")

    def _navigate(self, delta: int):
        if self._mgr is None or not self._nav_items:
            return
        new = self._index + delta
        if 0 <= new < len(self._nav_items):
            self._mgr.show_detail(self._nav_items[new])

    # ══════════════ 底部动作 ══════════════

    def _go_back(self):
        if self._mgr is not None:
            self._mgr.back_to_results()

    def _action(self, name: str):
        if self._mgr is None:
            return
        if name == "copy":
            self._mgr._detail_copy()
        elif name == "export":
            self._mgr._detail_export()
        elif name == "stdb":
            self._mgr._detail_to_stdb()
        elif name == "open_file":
            self._mgr._detail_open_file()

    # ══════════════ 响应式 ══════════════

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rail_scroll.setVisible(self.width() >= _RAIL_HIDE_BELOW)

    # ══════════════ 表格预览（自旧版移植） ══════════════

    def _build_table(self, file_path: str, max_rows: int = 100):
        from .file_parser import FileParser
        data = FileParser.parse_table(file_path, max_rows)
        if not data.get("success") or not data.get("rows"):
            return None

        rows = data["rows"]
        headers = data.get("headers", [])
        offset = 1 if headers and headers == rows[0] else 0
        ncols = max(len(r) for r in rows) if rows else 1
        nrows = len(rows) - offset

        table = QTableWidget(nrows, ncols)
        table.setObjectName("poolTableView")
        table.setFont(QFont("Microsoft YaHei", 11))
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(48)
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)

        if offset == 1 and headers:
            table.setHorizontalHeaderLabels(headers[:ncols])

        for i, row in enumerate(rows[offset:]):
            for j, cell in enumerate(row[:ncols]):
                item = QTableWidgetItem(str(cell) if cell else "")
                if not cell:
                    item.setForeground(Qt.gray)
                table.setItem(i, j, item)

        self._trim_empty_tail(table)
        self._auto_adjust_table(table, table.rowCount(), table.columnCount())
        table.horizontalHeader().sectionResized.connect(
            lambda idx, old, new: self._readjust_rows(table))

        h = (table.horizontalHeader().height()
             + sum(table.rowHeight(i) for i in range(table.rowCount())) + 4)
        table.setMinimumHeight(min(h, 600))
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return table

    @staticmethod
    def _trim_empty_tail(table):
        last_row = -1
        for i in range(table.rowCount() - 1, -1, -1):
            for j in range(table.columnCount()):
                item = table.item(i, j)
                if item and item.text().strip():
                    last_row = i
                    break
            if last_row >= 0:
                break
        if last_row < 0:
            table.setRowCount(0)
            table.setColumnCount(0)
            return
        if last_row < table.rowCount() - 1:
            table.setRowCount(last_row + 1)
        last_col = -1
        for j in range(table.columnCount() - 1, -1, -1):
            for i in range(table.rowCount()):
                item = table.item(i, j)
                if item and item.text().strip():
                    last_col = j
                    break
            if last_col >= 0:
                break
        if last_col < table.columnCount() - 1:
            table.setColumnCount(last_col + 1)

    @staticmethod
    def _auto_adjust_table(table, nrows, ncols):
        if ncols == 0 or nrows == 0:
            return
        from PyQt5.QtGui import QTextDocument
        ABS_MIN_W = 80
        COMFORT_FACTOR = 3
        min_row_h = table.verticalHeader().defaultSectionSize()
        comfort_target = min_row_h * COMFORT_FACTOR
        available_w = table.viewport().width() - table.verticalHeader().width() - 4
        if available_w < 200:
            available_w = 800

        def _text_height(text, width):
            if not text:
                return min_row_h
            doc = QTextDocument()
            doc.setPlainText(str(text))
            doc.setTextWidth(width - 10)
            return max(min_row_h, int(doc.size().height()) + 16)

        col_longest = [""] * ncols
        for j in range(ncols):
            for i in range(min(nrows, 150)):
                item = table.item(i, j)
                if item and item.text() and len(item.text()) > len(col_longest[j]):
                    col_longest[j] = item.text()

        def _comfort_width(text, max_w):
            if not text:
                return ABS_MIN_W
            if _text_height(text, max_w) <= comfort_target:
                lo, hi = ABS_MIN_W, max_w
                while lo < hi:
                    mid = (lo + hi) // 2
                    if _text_height(text, mid) <= comfort_target:
                        hi = mid
                    else:
                        lo = mid + 1
                return lo
            return max_w

        comfort_w = [_comfort_width(col_longest[j], available_w) for j in range(ncols)]
        total_comfort = sum(comfort_w)
        if total_comfort <= available_w:
            extra = available_w - total_comfort
            text_lens = [max(1, len(t)) for t in col_longest]
            tl_total = sum(text_lens)
            for j in range(ncols):
                w = (comfort_w[j] + int(extra * text_lens[j] / tl_total)
                     if tl_total else comfort_w[j])
                table.setColumnWidth(j, w)
        else:
            for j in range(ncols):
                table.setColumnWidth(
                    j, max(ABS_MIN_W, int(available_w * comfort_w[j] / total_comfort)))

        for i in range(nrows):
            best_h = min_row_h
            for j in range(ncols):
                item = table.item(i, j)
                if item and item.text():
                    h = _text_height(item.text(), table.columnWidth(j))
                    if h > best_h:
                        best_h = h
            table.setRowHeight(i, best_h)

    @staticmethod
    def _readjust_rows(table):
        min_row_h = table.verticalHeader().defaultSectionSize()
        from PyQt5.QtGui import QTextDocument

        def _h(text, w):
            if not text:
                return min_row_h
            doc = QTextDocument()
            doc.setPlainText(str(text))
            doc.setTextWidth(w - 10)
            return max(min_row_h, int(doc.size().height()) + 16)

        for i in range(table.rowCount()):
            best = min_row_h
            for j in range(table.columnCount()):
                item = table.item(i, j)
                if item and item.text():
                    h = _h(item.text(), table.columnWidth(j))
                    if h > best:
                        best = h
            table.setRowHeight(i, best)
