"""监视页视图 — MonitoringView（改版）

对齐 UI 改版设计稿（状态 05 监视总览）：
    总览页：标题 + 副标题 + 右侧「监视管理」按钮
            4 张指标卡（监视目标 / 异常目标 / 已启用规则 / AI 成功率）
            5 张分类卡（变量 / 函数 / 插件 / API / AI）
            下方双栏：Top 5 监视目标表格 + AI 仪表盘摘要卡
    分类页：返回总览按钮 + 标题/副标题 + 2 指标卡 + 详情卡 + 提示（AI 分类为完整仪表盘）

用 QStackedWidget 承载：page 0 = 总览，page 1..5 = 变量/函数/插件/API/AI。
"""

from __future__ import annotations

import time

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGridLayout, QScrollArea,
    QFrame, QStackedWidget, QPushButton,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from ..watch_rule_registry import WatchRuleRegistry, CATEGORY_LABELS
from .debug_ui_kit import (
    StatCard, CardFrame, section_label, muted_label,
    group_icon, icon, set_hover_icon,
)
from .ai_summary_card import AISummaryCard

_CATS = ["variable", "function", "plugin", "api", "ai"]

_SUBTITLES = {
    "variable": "VARIABLE WATCH",
    "function": "FUNCTION WATCH",
    "plugin": "PLUGIN WATCH",
    "api": "API MONITOR · REQUEST / RESPONSE",
    "ai": "AI MONITOR · CALL CHAIN",
}

_HINTS = {
    "variable": "点击目标可查看变量历史值与变更来源",
    "function": "耗时超过阈值的函数会在此汇总，点击可查看调用栈",
    "plugin": "插件加载/启停事件在此汇总，点击可查看插件详情",
    "api": "点击类别可查看请求头、响应体与耗时分解",
    "ai": "已联动 AI 仪表盘 · 可展开查看完整输入输出",
}


class MonitoringView(QWidget):
    """监视页（总览 + 五类专属视图）。"""

    target_activated = pyqtSignal(str, str)        # (category, name)
    auto_target_selected = pyqtSignal(str, str)    # 保留接口（改版后不再自动选中）
    category_selected = pyqtSignal(str)            # 分类卡点击 → 窗口切视图并展开分类页
    manage_requested = pyqtSignal()                # 监视管理按钮

    def __init__(self, registry: WatchRuleRegistry = None, log_mgr=None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugMonitoringView")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._registry = registry or WatchRuleRegistry.instance()
        self._log_mgr = log_mgr
        self._agg = None
        self._selected_target = None
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._stack = QStackedWidget()
        self._stack.setObjectName("debugMonitorStack")
        lay.addWidget(self._stack)

        # page 0：总览
        self._overview = self._build_overview()
        self._stack.addWidget(self._overview)

        # page 1..5：各类专属
        self._cat_pages: dict[str, dict] = {}
        for cat in _CATS:
            if cat == "ai":
                from .ai_dashboard_widget import AIDashboardWidget
                page = QWidget()
                pl = QVBoxLayout(page)
                pl.setContentsMargins(0, 0, 0, 0)
                pl.setSpacing(0)
                bar = self._build_back_bar("AI 监视", _SUBTITLES["ai"])
                pl.addWidget(bar)
                self._ai_dashboard = AIDashboardWidget()
                pl.addWidget(self._ai_dashboard, 1)
                self._stack.addWidget(page)
                self._cat_pages[cat] = {"dashboard": self._ai_dashboard}
                continue
            page, refs = self._build_category_page(cat)
            self._stack.addWidget(page)
            self._cat_pages[cat] = refs

    # ── 总览 ──────────────────────────────────────────────

    def _build_overview(self) -> QWidget:
        page = QWidget()
        page.setObjectName("debugMonitorOverviewBody")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(14)

        # 标题行 + 监视管理
        heading = QHBoxLayout()
        heading.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(3)
        title = QLabel("监视总览")
        title.setObjectName("debugMonitorTitle")
        title.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
        left.addWidget(title)
        sub = QLabel("五类目标、关键指标与异常排行；点击分类进入对应详情。")
        sub.setObjectName("debugMonitorSub")
        sub.setFont(QFont("Microsoft YaHei", 10))
        left.addWidget(sub)
        heading.addLayout(left, 1)
        self._btn_manage = QPushButton("监视管理")
        self._btn_manage.setObjectName("debugGhostBtn")
        self._btn_manage.setCursor(Qt.PointingHandCursor)
        self._btn_manage.setFixedHeight(30)
        set_hover_icon(self._btn_manage, "debug_config.svg", 16)
        self._btn_manage.clicked.connect(self.manage_requested.emit)
        heading.addWidget(self._btn_manage, 0, Qt.AlignTop)
        lay.addLayout(heading)

        # 4 张指标卡
        grid = QGridLayout()
        grid.setSpacing(12)
        self._metric_grid = grid
        self._ov_targets = StatCard(
            "监视目标", "text", "0", sub="去重后的目标总数")
        self._ov_anom = StatCard(
            "异常目标", "accent_yellow", "0", sub="失败与报错命中合计")
        self._ov_rules = StatCard(
            "已启用规则", "text", "0", sub="当前启用的监视规则")
        self._ov_ai = StatCard(
            "AI 成功率", "accent_blue", "—", sub="暂无调用记录")
        for i, card in enumerate(
                (self._ov_targets, self._ov_anom, self._ov_rules, self._ov_ai)):
            grid.addWidget(card, 0, i)
            grid.setColumnStretch(i, 1)
        lay.addLayout(grid)

        # 5 张分类卡
        cat_row = QHBoxLayout()
        cat_row.setSpacing(10)
        self._category_row = cat_row
        self._cat_cards: dict[str, dict] = {}
        for cat in _CATS:
            btn = QPushButton()
            btn.setObjectName("debugCategoryCard")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(88)
            btn.setMinimumWidth(100)
            vl = QVBoxLayout(btn)
            vl.setContentsMargins(12, 12, 12, 12)
            vl.setSpacing(4)
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            ic = QLabel()
            ic.setObjectName("debugCategoryIcon")
            ic.setPixmap(group_icon(cat, 20, "accent_blue").pixmap(20, 20))
            top.addWidget(ic)
            top.addStretch()
            cnt = QLabel("0")
            cnt.setObjectName("debugCategoryCount")
            cnt.setFont(QFont("Consolas", 13, QFont.Bold))
            top.addWidget(cnt)
            vl.addLayout(top)
            vl.addStretch()
            nm = QLabel(CATEGORY_LABELS.get(cat, cat))
            nm.setObjectName("debugCategoryName")
            nm.setFont(QFont("Microsoft YaHei", 10))
            vl.addWidget(nm)
            btn.clicked.connect(lambda _=False, c=cat: self._on_category_clicked(c))
            cat_row.addWidget(btn, 1)
            self._cat_cards[cat] = {"count": cnt, "icon": ic}
        lay.addLayout(cat_row)

        # 下方双栏：Top5 + AI 摘要卡
        cols = QHBoxLayout()
        cols.setSpacing(14)
        self._overview_cols = cols

        # Top 5 面板
        top_card = QFrame()
        top_card.setObjectName("debugPanelCard")
        top_card.setAttribute(Qt.WA_StyledBackground, True)
        tl = QVBoxLayout(top_card)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        thead = QWidget()
        thead.setObjectName("debugPanelCardHead")
        thead.setFixedHeight(42)
        thl = QHBoxLayout(thead)
        thl.setContentsMargins(13, 0, 13, 0)
        ttl = QLabel("Top 5 监视目标")
        ttl.setObjectName("debugPanelCardTitle")
        ttl.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        thl.addWidget(ttl)
        thl.addStretch()
        tmeta = QLabel("按命中次数排序")
        tmeta.setObjectName("debugPanelCardMeta")
        tmeta.setFont(QFont("Microsoft YaHei", 10))
        thl.addWidget(tmeta)
        tl.addWidget(thead)

        tbody = QWidget()
        tbl = QVBoxLayout(tbody)
        tbl.setContentsMargins(12, 8, 12, 10)
        tbl.setSpacing(0)
        # 表头
        hrow = QWidget()
        hrl = QHBoxLayout(hrow)
        hrl.setContentsMargins(0, 0, 0, 0)
        hrl.setSpacing(8)
        for text, width in (("目标", 0), ("分类", 56), ("次数", 52), ("最近", 64)):
            lbl = QLabel(text)
            lbl.setObjectName("debugTopTh")
            lbl.setFont(QFont("Microsoft YaHei", 10))
            if width:
                lbl.setFixedWidth(width)
                lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                hrl.addWidget(lbl)
            else:
                hrl.addWidget(lbl, 1)
        hrow.setFixedHeight(34)
        tbl.addWidget(hrow)
        self._top_rows_box = QVBoxLayout()
        self._top_rows_box.setSpacing(0)
        tbl.addLayout(self._top_rows_box)
        self._top_empty = QLabel("暂无活跃目标 · 等待 WatchEventBus 事件上报")
        self._top_empty.setObjectName("debugTopEmpty")
        self._top_empty.setAlignment(Qt.AlignCenter)
        self._top_empty.setFont(QFont("Microsoft YaHei", 10))
        self._top_empty.setMinimumHeight(120)
        tbl.addWidget(self._top_empty)
        tbl.addStretch()
        tl.addWidget(tbody, 1)
        cols.addWidget(top_card, 1)

        # AI 仪表盘摘要卡
        self._ai_card = AISummaryCard()
        self._ai_card.setMinimumWidth(320)
        cols.addWidget(self._ai_card, 0)
        lay.addLayout(cols, 1)

        scroll = QScrollArea()
        scroll.setObjectName("debugMonitorOverviewScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _on_category_clicked(self, cat: str):
        self.category_selected.emit(cat)

    # ── 分类专属页 ────────────────────────────────────────

    def _build_back_bar(self, title_text: str, sub_text: str = "") -> QWidget:
        bar = QWidget()
        bar.setObjectName("debugMonitorBackBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 12, 16, 8)
        bl.setSpacing(12)
        btn = QPushButton("‹ 返回总览")
        btn.setObjectName("debugGhostBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(30)
        btn.clicked.connect(self.show_overview)
        bl.addWidget(btn)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel(title_text)
        t.setObjectName("debugMonitorTitle")
        t.setFont(QFont("Microsoft YaHei", 13, QFont.Bold))
        col.addWidget(t)
        if sub_text:
            s = QLabel(sub_text)
            s.setObjectName("debugMonitorSub")
            s.setFont(QFont("Consolas", 10))
            col.addWidget(s)
        bl.addLayout(col)
        bl.addStretch()
        return bar

    def _build_category_page(self, cat: str) -> tuple:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_back_bar(
            f"{CATEGORY_LABELS.get(cat, cat)}监视", _SUBTITLES.get(cat, "")))

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(16, 6, 16, 14)
        bl.setSpacing(10)

        title = section_label(f"{CATEGORY_LABELS.get(cat, cat)}监视 · 0 条", 12)
        bl.addWidget(title)

        grid = QGridLayout()
        grid.setSpacing(10)
        card1 = StatCard("—", "accent_blue", "0")
        card2 = StatCard("—", "accent_green", "0")
        grid.addWidget(card1, 0, 0)
        grid.addWidget(card2, 0, 1)
        bl.addLayout(grid)

        detail_card = CardFrame()
        dl = QVBoxLayout(detail_card)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(6)
        detail_title = QLabel("—")
        detail_title.setObjectName("debugCardTitle")
        detail_title.setFont(QFont("Consolas", 11, QFont.Bold))
        dl.addWidget(detail_title)
        detail_sub = muted_label("—", mono=True)
        detail_sub.setWordWrap(True)
        dl.addWidget(detail_sub)
        bl.addWidget(detail_card)

        hint = muted_label(_HINTS.get(cat, ""))
        hint.setWordWrap(True)
        bl.addWidget(hint)
        bl.addStretch()
        lay.addWidget(body, 1)

        return page, {
            "title": title,
            "card1": card1, "card2": card2,
            "detail_title": detail_title, "detail_sub": detail_sub,
        }

    # ── 对外 ──────────────────────────────────────────────

    def show_overview(self):
        self._stack.setCurrentIndex(0)
        self.refresh()

    def set_compact(self, compact: bool):
        compact = bool(compact)
        self._metric_grid.setSpacing(8 if compact else 12)
        self._category_row.setSpacing(7 if compact else 10)
        if hasattr(self, "_overview_cols"):
            self._overview_cols.setSpacing(10 if compact else 14)
        self._ai_card.setMinimumWidth(300 if compact else 320)

    def show_category(self, cat: str):
        if cat not in _CATS:
            self.show_overview()
            return
        self._stack.setCurrentIndex(_CATS.index(cat) + 1)
        self.refresh()

    def current_category(self) -> str:
        idx = self._stack.currentIndex()
        return _CATS[idx - 1] if 1 <= idx <= len(_CATS) else ""

    def manage_button(self) -> QPushButton:
        return self._btn_manage

    def refresh_theme(self):
        """主题切换后刷新图标与指标卡动态颜色。"""
        try:
            self._btn_manage.setIcon(icon("debug_config.svg", 16, "subtext"))
            for cat, refs in self._cat_cards.items():
                ic = refs.get("icon")
                if ic is not None:
                    ic.setPixmap(group_icon(cat, 20, "accent_blue").pixmap(20, 20))
            for card in self.findChildren(StatCard):
                card.refresh_theme()
        except Exception:
            pass

    def refresh(self, entries=None, events=None):
        """刷新聚合结果。"""
        if events is None and entries is None:
            try:
                from ..watch_event_bus import WatchEventBus
                events = WatchEventBus.instance().events()
            except Exception:
                events = None
        if events is not None:
            self._agg = self._registry.aggregate(events=events)
        else:
            entries = entries if entries is not None else (
                self._log_mgr.structured_entries if self._log_mgr else [])
            self._agg = self._registry.aggregate(entries=entries)
        agg = self._agg
        totals = agg.get("totals", {})

        # 总览：4 张指标卡
        self._ov_targets.set_value(str(totals.get("targets", 0)))
        self._ov_anom.set_value(str(totals.get("anomalies", 0)))
        try:
            rules = self._registry.rules
            enabled = sum(1 for r in rules if r.get("enabled", True))
            self._ov_rules.set_value(str(enabled))
            self._ov_rules.set_sub(f"共 {len(rules)} 条监视规则")
        except Exception:
            self._ov_rules.set_value("0")

        # AI 成功率
        snap = {}
        try:
            from ..ai_stats_collector import AIStatsCollector
            snap = AIStatsCollector.instance().snapshot()
        except Exception:
            snap = {}
        calls = int(snap.get("calls", 0) or 0)
        success = int(snap.get("success", 0) or 0)
        if calls:
            rate = success / calls * 100.0
            self._ov_ai.set_value(f"{rate:.1f}%")
            self._ov_ai.set_sub(f"最近 {calls} 次调用")
        else:
            self._ov_ai.set_value("—")
            self._ov_ai.set_sub("暂无调用记录")

        # 分类卡计数
        for cat, refs in self._cat_cards.items():
            cat_data = agg.get("categories", {}).get(cat, {})
            refs["count"].setText(str(len(cat_data.get("targets", {}))))

        # Top 5
        self._refresh_top5(events)

        # AI 摘要卡
        try:
            self._ai_card.refresh(snap)
        except Exception:
            pass

        # 各类专属
        for cat, refs in self._cat_pages.items():
            if "dashboard" in refs:
                refs["dashboard"].refresh()
                continue
            data = agg.get("categories", {}).get(cat, {})
            count = data.get("count", 0)
            targets = data.get("targets", {})
            dur = sum(t.get("duration_ms", 0) for t in targets.values())
            refs["title"].setText(
                f"{CATEGORY_LABELS.get(cat, cat)}监视 · {count} 条")

            if cat == "function":
                self._set_card(refs["card1"], "函数目标", str(len(targets)), "accent_blue")
                self._set_card(refs["card2"], "累计耗时", f"{dur:.0f}ms", "accent_yellow")
            elif cat == "variable":
                self._set_card(refs["card1"], "监视变量", str(len(targets)), "accent_blue")
                self._set_card(refs["card2"], "变更事件", str(count), "accent_green")
            elif cat == "plugin":
                self._set_card(refs["card1"], "插件目标", str(len(targets)), "accent_blue")
                self._set_card(refs["card2"], "加载事件", str(count), "accent_green")
            elif cat == "api":
                avg = (dur / max(count, 1)) if count else 0
                self._set_card(refs["card1"], "平均延迟", f"{avg:.0f}ms", "accent_yellow")
                self._set_card(refs["card2"], "今日调用", str(count), "accent_blue")

            if targets:
                first_name, first_data = next(iter(targets.items()))
                refs["detail_title"].setText(first_name)
                refs["detail_sub"].setText(
                    f"命中 {first_data.get('count', 0)} 次 · "
                    f"耗时 {first_data.get('duration_ms', 0):.0f}ms\n"
                    f"{first_data.get('latest', '')}")
            else:
                refs["detail_title"].setText("暂无目标")
                refs["detail_sub"].setText("开启对应监视后，目标会自动聚合到此处")

    def _refresh_top5(self, events):
        """刷新 Top 5 表格行（可点击 → 发出 target_activated）。"""
        while self._top_rows_box.count():
            it = self._top_rows_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        items = []
        try:
            from ..watch_event_bus import WatchEventBus
            items = WatchEventBus.instance().top_targets(5, events=events)
        except Exception:
            items = []
        self._top_empty.setVisible(not items)
        for cat, name, count, ts in items:
            btn = QPushButton()
            btn.setObjectName("debugTopRow")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(36)
            rl = QHBoxLayout(btn)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(8)
            nm = QLabel(str(name))
            nm.setObjectName("debugTopName")
            nm.setFont(QFont("Consolas", 11))
            rl.addWidget(nm, 1)
            cat_lbl = QLabel(CATEGORY_LABELS.get(cat, cat))
            cat_lbl.setObjectName("debugTopCat")
            cat_lbl.setFont(QFont("Microsoft YaHei", 10))
            cat_lbl.setFixedWidth(56)
            cat_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            rl.addWidget(cat_lbl)
            cnt_lbl = QLabel(str(count))
            cnt_lbl.setObjectName("debugTopCount")
            cnt_lbl.setFont(QFont("Consolas", 11))
            cnt_lbl.setFixedWidth(52)
            cnt_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            rl.addWidget(cnt_lbl)
            try:
                ts_txt = time.strftime("%H:%M:%S", time.localtime(float(ts)))
            except Exception:
                ts_txt = "—"
            ts_lbl = QLabel(ts_txt)
            ts_lbl.setObjectName("debugTopTime")
            ts_lbl.setFont(QFont("Consolas", 10))
            ts_lbl.setFixedWidth(64)
            ts_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            rl.addWidget(ts_lbl)
            btn.clicked.connect(
                lambda _=False, c=cat, n=name: self._on_top_row_clicked(c, n))
            self._top_rows_box.addWidget(btn)

    def _on_top_row_clicked(self, cat: str, name: str):
        self._selected_target = (cat, name)
        self.target_activated.emit(cat, name)

    @staticmethod
    def _set_card(card: StatCard, title: str, value: str, accent: str):
        card._title_lbl.setText(title)
        card.set_value(value)
        card.set_accent(accent)

    def selected_target(self):
        """当前选中目标 (category, name)，无则 None。"""
        return self._selected_target

    def select_target(self, cat: str, name: str):
        self._selected_target = (cat, name)

    def aggregate(self) -> dict:
        return self._agg or {"categories": {}, "rules": {}, "totals": {}}
