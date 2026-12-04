"""监视目标树 — MonitorTreeWidget（V2）

参考设计稿：
    标题「监视目标 N」+ 右侧 + 按钮
    分类行：图标 + 名称 + 计数徽章（可折叠）
    目标行：● 名称 + 右侧最新值/耗时（等宽、颜色区分）
    点击分类 → 中栏切换该类专属视图；点击目标 → 右栏显示详情

数据 = WatchRuleRegistry 规则 + 日志聚合（自动发现的目标与最新值）。
"""

from __future__ import annotations

import re

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem,
    QLabel, QPushButton, QMenu, QHeaderView,
)
from PyQt5.QtCore import Qt, pyqtSignal, QSize
from PyQt5.QtGui import QFont, QColor, QIcon

from components.theme.theme_colors import tc
from ..watch_rule_registry import WatchRuleRegistry, CATEGORY_LABELS
from ..debug_monitor_manager import MONITOR_TYPES
from .debug_ui_kit import group_icon


class MonitorTreeWidget(QWidget):
    """监视目标树。"""

    category_selected = pyqtSignal(str)   # 分类 key
    target_selected = pyqtSignal(str, str)  # (category, name)
    rules_changed = pyqtSignal()
    manage_requested = pyqtSignal()       # 点击 + 请求打开监视目标管理面板

    def __init__(self, registry: WatchRuleRegistry = None, parent=None):
        super().__init__(parent)
        self.setObjectName("debugMonitorTreePane")
        self._registry = registry or WatchRuleRegistry.instance()
        self._registry.add_listener(self._on_rules_changed)
        self._agg = None
        self._setup_ui()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行
        header = QWidget()
        header.setObjectName("debugPanelHeader")
        header.setFixedHeight(34)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 0, 8, 0)
        hl.setSpacing(6)
        self._title = QLabel("监视目标")
        self._title.setObjectName("debugPanelHeaderTitle")
        self._title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(self._title)
        hl.addStretch()
        self._btn_add = QPushButton("+")
        self._btn_add.setObjectName("debugIconBtn")
        self._btn_add.setFixedSize(22, 22)
        self._btn_add.setCursor(Qt.PointingHandCursor)
        self._btn_add.setToolTip("监视目标管理")
        self._btn_add.clicked.connect(self.manage_requested.emit)
        hl.addWidget(self._btn_add)
        lay.addWidget(header)

        # 树
        self._tree = QTreeWidget()
        self._tree.setObjectName("debugMonitorTree")
        self._tree.setHeaderHidden(True)
        self._tree.setColumnCount(2)
        self._tree.setIndentation(12)
        self._tree.setRootIsDecorated(False)
        self._tree.setCursor(Qt.PointingHandCursor)
        self._tree.setUniformRowHeights(True)
        # 隐藏表头时 ResizeToContents 会让第 0 列宽度塌成 0，必须显式设 Stretch/Fixed
        hdr = self._tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Fixed)
        self._tree.setColumnWidth(1, 100)
        self._tree.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self._tree, 1)

        self._cat_items: dict[str, QTreeWidgetItem] = {}
        self._build()

    # ── 构建 ──────────────────────────────────────────────

    def _build(self):
        self._tree.clear()
        self._cat_items.clear()
        for mtype in MONITOR_TYPES:
            cat = mtype.replace("_watch", "")
            top = QTreeWidgetItem()
            top.setData(0, Qt.UserRole, ("category", cat))
            top.setIcon(0, group_icon(cat, 14))
            top.setSizeHint(0, QSize(0, 28))
            self._tree.addTopLevelItem(top)
            self._cat_items[cat] = top

    def set_aggregate(self, agg: dict):
        """由主窗口在刷新时注入聚合结果。"""
        self._agg = agg
        self.refresh()

    def refresh(self):
        rules = self._registry.rules
        agg = self._agg or {"categories": {}, "rules": {}}
        # 重建子项会销毁原选中对象，选中高亮会回落到分类父节点；
        # 先按值记下当前目标，重建完成后再恢复。
        prev_target = self._current_target()
        total_targets = 0
        for mtype in MONITOR_TYPES:
            cat = mtype.replace("_watch", "")
            top = self._cat_items.get(cat)
            if top is None:
                continue
            while top.childCount():
                top.removeChild(top.child(0))

            cat_data = agg.get("categories", {}).get(cat, {})
            targets = dict(cat_data.get("targets", {}))
            # 合并用户规则（规则是过滤/高亮，本身也作为一个条目）
            user_rules = [r for r in rules if r["category"] == cat]
            names = list(targets.keys())
            for r in user_rules:
                if r["name"] not in names:
                    names.append(r["name"])

            label = CATEGORY_LABELS.get(cat, cat)
            top.setText(0, f"{label}  {len(names)}")
            top.setForeground(0, QColor(tc("text")))
            f = QFont("Microsoft YaHei", 9, QFont.Bold)
            top.setFont(0, f)
            total_targets += len(names)

            for name in names:
                child = QTreeWidgetItem()
                child.setData(0, Qt.UserRole, ("target", cat, name))
                child.setText(0, name)
                child.setIcon(0, self._dot_icon(cat))
                child.setText(1, self._value_text(cat, targets.get(name)))
                child.setForeground(1, QColor(self._value_color(cat, targets.get(name))))
                child.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                fv = QFont("Consolas", 8)
                child.setFont(1, fv)
                child.setFont(0, QFont("Microsoft YaHei", 9))
                child.setForeground(0, QColor(tc("text")))
                child.setSizeHint(0, QSize(0, 24))
                top.addChild(child)

        # 保持全展开（参考设计稿：分组与目标同时可见）
        self._tree.expandAll()
        if prev_target:
            self._select_target(*prev_target)
        self._title.setText(f"监视目标  {total_targets}")

    def _current_target(self):
        """当前选中的目标 (category, name)；选中的是分类行时返回 None。"""
        item = self._tree.currentItem()
        if item is None:
            return None
        data = item.data(0, Qt.UserRole)
        if data and len(data) >= 3 and data[0] == "target":
            return (data[1], data[2])
        return None

    def _select_target(self, cat: str, name: str) -> bool:
        """按 (类别, 目标名) 重新选中子项（重建后恢复高亮）。"""
        top = self._cat_items.get(cat)
        if top is None:
            return False
        for i in range(top.childCount()):
            child = top.child(i)
            data = child.data(0, Qt.UserRole)
            if (data and len(data) >= 3 and data[0] == "target"
                    and data[2] == name):
                self._tree.setCurrentItem(child)
                return True
        return False

    def _dot_icon(self, cat: str) -> QIcon:
        # 目标前的小圆点：用 5px 实心点
        from PyQt5.QtGui import QPixmap, QPainter
        pm = QPixmap(10, 10)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tc("muted")))
        p.drawEllipse(2, 2, 6, 6)
        p.end()
        return QIcon(pm)

    @staticmethod
    def _value_text(cat: str, t: dict):
        """右侧值列。优先读结构化字段，缺失时才回退文本解析。"""
        if not t:
            return "—"
        value = (t.get("value") or "").strip()
        dur = t.get("duration_ms", 0) or 0
        if cat == "function":
            return f"{dur:.0f}ms"
        if cat == "plugin":
            return "fail" if not t.get("success", True) else "ok"
        if cat == "api":
            shown = value or (f"{dur:.0f}ms" if dur > 0 else "")
        elif cat == "ai":
            shown = f"{dur:.0f}ms" if dur > 0 else value
        else:  # variable
            shown = value
            if not shown:
                m = re.search(r"=\s*(.+?)(?:\s{2,}\(.+\))?$", t.get("latest", ""))
                shown = m.group(1).strip() if m else ""
        if not shown:
            return "—"
        return shown if len(shown) <= 18 else shown[:18] + "…"

    @staticmethod
    def _value_color(cat: str, t: dict) -> str:
        if cat == "plugin":
            return (tc("accent_green") if (t or {}).get("success", True)
                    else tc("accent_red"))
        if cat in ("function", "api", "ai"):
            if t and not t.get("success", True):
                return tc("accent_red")
            return tc("accent_yellow")
        return tc("muted")

    # ── 交互 ──────────────────────────────────────────────

    def _on_item_clicked(self, item, col):
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        if data[0] == "category":
            self.category_selected.emit(data[1])
        elif data[0] == "target":
            self.target_selected.emit(data[1], data[2])

    def select_category(self, cat: str):
        top = self._cat_items.get(cat)
        if top is None:
            return
        self._tree.setCurrentItem(top)

    def add_button(self) -> QPushButton:
        """返回 + 按钮（供锚定面板使用）。"""
        return self._btn_add

    def _on_rules_changed(self):
        self.refresh()
        self.rules_changed.emit()

    def contextMenuEvent(self, event):
        item = self._tree.itemAt(event.pos())
        if not item:
            return
        data = item.data(0, Qt.UserRole)
        if not data or data[0] != "target":
            return
        cat, name = data[1], data[2]
        # 只有用户规则可删除
        target_rule = next(
            (r for r in self._registry.rules
             if r["category"] == cat and r["name"] == name), None)
        if target_rule is None:
            return
        menu = QMenu(self)
        act = menu.addAction("删除监视目标")
        if menu.exec_(event.globalPos()) == act:
            self._registry.remove_rule(target_rule["id"])
