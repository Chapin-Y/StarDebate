"""监视页视图 — MonitoringView

参考设计稿：
    - 默认「监视总览」：3 张指标卡（监视目标/目标类别/异常目标）+ 分类计数 + 提示
    - 点击左侧分类后切到该类专属视图：标题 + 副标题 + 2 张指标卡 + 1 张详情卡 + 提示

用 QStackedWidget 承载：page 0 = 总览，page 1..5 = 变量/函数/插件/API/AI。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QGridLayout, QScrollArea,
    QFrame, QStackedWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from ..watch_rule_registry import WatchRuleRegistry, CATEGORY_LABELS
from .debug_ui_kit import (
    StatCard, CardFrame, section_label, muted_label, hline,
    StatusDot, CATEGORY_ACCENT,
)
from .watch_top5_widget import WatchTop5Widget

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

    # Top 5 点击：只更新右栏详情，中栏留在总览
    target_activated = pyqtSignal(str, str)        # (category, name)
    # 首次进入总览时自动选中第 1 名，便于「打开即见详情」
    auto_target_selected = pyqtSignal(str, str)    # (category, name)

    def __init__(self, registry: WatchRuleRegistry = None, log_mgr=None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugMonitoringView")
        self._registry = registry or WatchRuleRegistry.instance()
        self._log_mgr = log_mgr
        self._agg = None
        self._selected_target = None  # (category, name)，Top 5 高亮目标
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
                # AI 分类直接用仪表盘
                from .ai_dashboard_widget import AIDashboardWidget
                self._ai_dashboard = AIDashboardWidget()
                self._stack.addWidget(self._ai_dashboard)
                self._cat_pages[cat] = {"dashboard": self._ai_dashboard}
                continue
            page, refs = self._build_category_page(cat)
            self._stack.addWidget(page)
            self._cat_pages[cat] = refs

    # ── 总览 ──────────────────────────────────────────────

    def _build_overview(self) -> QWidget:
        # 内容装入 QScrollArea：窗口缩小时不裁掉 Top 5 末行
        page = QWidget()
        page.setObjectName("debugMonitorOverviewBody")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lay.addWidget(section_label("监视总览", 14))
        lay.addWidget(muted_label("数据来源：WatchEventBus · 实时聚合", mono=True))

        # 三张指标卡：事件 / 目标 / 异常（口径由副标题写明，避免与分类行混淆）
        grid = QGridLayout()
        grid.setSpacing(10)
        self._ov_events = StatCard(
            "命中事件", "accent_blue", "0", sub="全部分类的事件命中合计")
        self._ov_targets = StatCard(
            "活跃目标", "accent_green", "0", sub="去重后的目标总数")
        self._ov_anom = StatCard(
            "异常事件", "accent_red", "0", sub="失败与报错命中合计")
        grid.addWidget(self._ov_events, 0, 0)
        grid.addWidget(self._ov_targets, 0, 1)
        grid.addWidget(self._ov_anom, 0, 2)
        lay.addLayout(grid)

        # 分类分布：左列目标数（去重）/ 右列事件命中次数
        cnt_card = CardFrame()
        cl = QVBoxLayout(cnt_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(6)
        cl.addWidget(section_label("分类分布", 10))
        cl.addWidget(muted_label(
            "左列 = 目标数（去重） · 右列 = 事件命中次数", mono=True))
        self._ov_cat_labels: dict[str, QLabel] = {}
        for cat, label in CATEGORY_LABELS.items():
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(StatusDot(CATEGORY_ACCENT.get(cat, "muted"), 7))
            k = QLabel(label)
            k.setObjectName("debugDetailFieldKey")
            k.setFont(QFont("Microsoft YaHei", 9))
            row.addWidget(k)
            row.addStretch()
            v = QLabel("0 目标 / 0 次")
            v.setObjectName("debugCatCount")
            v.setFont(QFont("Consolas", 9))
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(v)
            cl.addLayout(row)
            self._ov_cat_labels[cat] = v
        lay.addWidget(cnt_card)

        # 活跃目标 Top 5（占满剩余高度，空状态在组件内部）
        self._top5 = WatchTop5Widget()
        self._top5.target_activated.connect(self._on_top5_activated)
        lay.addWidget(self._top5, 1)

        hint = muted_label("点击目标行查看详情 · API/AI 页提供仪表盘")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        scroll = QScrollArea()
        scroll.setObjectName("debugMonitorOverviewScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _on_top5_activated(self, cat: str, name: str):
        self._selected_target = (cat, name)
        self.target_activated.emit(cat, name)

    # ── 分类专属页 ────────────────────────────────────────

    def _build_category_page(self, cat: str) -> tuple:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        title = section_label(f"{CATEGORY_LABELS.get(cat, cat)}监视", 14)
        lay.addWidget(title)
        sub = muted_label(_SUBTITLES.get(cat, ""), mono=True)
        lay.addWidget(sub)

        grid = QGridLayout()
        grid.setSpacing(10)
        card1 = StatCard("—", "accent_blue", "0")
        card2 = StatCard("—", "accent_green", "0")
        grid.addWidget(card1, 0, 0)
        grid.addWidget(card2, 0, 1)
        lay.addLayout(grid)

        detail_card = CardFrame()
        dl = QVBoxLayout(detail_card)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(6)
        detail_title = QLabel("—")
        detail_title.setObjectName("debugCardTitle")
        detail_title.setFont(QFont("Consolas", 9, QFont.Bold))
        dl.addWidget(detail_title)
        detail_sub = muted_label("—", mono=True)
        detail_sub.setWordWrap(True)
        dl.addWidget(detail_sub)
        lay.addWidget(detail_card)

        hint = muted_label(_HINTS.get(cat, ""))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch()

        return page, {
            "title": title, "sub": sub,
            "card1": card1, "card2": card2,
            "detail_title": detail_title, "detail_sub": detail_sub,
        }

    # ── 对外 ──────────────────────────────────────────────

    def show_overview(self):
        self._stack.setCurrentIndex(0)
        self.refresh()

    def show_category(self, cat: str):
        if cat not in _CATS:
            self.show_overview()
            return
        self._stack.setCurrentIndex(_CATS.index(cat) + 1)
        self.refresh()

    def current_category(self) -> str:
        idx = self._stack.currentIndex()
        return _CATS[idx - 1] if 1 <= idx <= len(_CATS) else ""

    def refresh(self, entries=None, events=None):
        """刷新聚合结果。

        未显式传参时（点击分类 / show_overview 路径）自动读主进程事件镜像，
        避免回落到没有写入方的 LogManager 而显示为空。
        """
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
        totals = agg["totals"]

        # 总览：三卡（事件 / 目标 / 异常）
        self._ov_events.set_value(str(totals.get("events", 0)))
        self._ov_targets.set_value(str(totals.get("targets", 0)))
        self._ov_anom.set_value(str(totals.get("anomalies", 0)))

        # 分类分布：目标数（去重） / 事件命中次数
        for cat, lbl in self._ov_cat_labels.items():
            cat_data = agg["categories"].get(cat, {})
            lbl.setText(
                f"{len(cat_data.get('targets', {}))} 目标 / {cat_data.get('count', 0)} 次")

        # 活跃目标 Top 5
        self._refresh_top5(events)

        # 各类专属
        for cat, refs in self._cat_pages.items():
            if "dashboard" in refs:
                refs["dashboard"].refresh()
                continue
            data = agg["categories"].get(cat, {})
            count = data.get("count", 0)
            targets = data.get("targets", {})
            dur = sum(t.get("duration_ms", 0) for t in targets.values())
            refs["title"].setText(
                f"{CATEGORY_LABELS.get(cat, cat)} 监视 · {count} 条")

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
            elif cat == "ai":
                self._set_card(refs["card1"], "今日调用", str(count), "accent_blue")
                self._set_card(refs["card2"], "累计耗时", f"{dur / 1000:.1f}s", "accent_yellow")

            # 详情卡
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
        """刷新活跃目标 Top 5；首次有数据时自动选中第 1 名并通知详情栏。"""
        items = []
        try:
            from ..watch_event_bus import WatchEventBus
            items = WatchEventBus.instance().top_targets(5, events=events)
        except Exception:
            items = []

        first_select = None
        if self._selected_target is None and items:
            self._selected_target = (items[0][0], items[0][1])
            first_select = self._selected_target
        self._top5.set_items(items, selected=self._selected_target)
        if first_select is not None:
            self.auto_target_selected.emit(*first_select)

    @staticmethod
    def _set_card(card: StatCard, title: str, value: str, accent: str):
        # 更新标题（StatCard 内部 title 标签）
        card._title_lbl.setText(title)
        card.set_value(value)
        card.set_accent(accent)

    def selected_target(self):
        """当前 Top 5 高亮目标 (category, name)，无则 None。"""
        return self._selected_target

    def select_target(self, cat: str, name: str):
        """外部（如点击左侧树）同步 Top 5 高亮。"""
        self._selected_target = (cat, name)
        self._top5.set_selected(cat, name)

    def aggregate(self) -> dict:
        return self._agg or {"categories": {}, "rules": {}, "totals": {}}
