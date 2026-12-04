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
    QLabel, QPushButton, QComboBox, QDialog, QDialogButtonBox,
    QMessageBox, QLineEdit, QMenu, QHeaderView,
)
from PyQt5.QtCore import Qt, pyqtSignal, QSize
from PyQt5.QtGui import QFont, QColor, QIcon

from components.theme.theme_colors import tc
from ..watch_rule_registry import WatchRuleRegistry, CATEGORY_LABELS
from ..debug_monitor_manager import MONITOR_TYPES, MONITOR_LABELS
from .debug_ui_kit import group_icon, StatusDot


class AddRuleDialog(QDialog):
    """添加监视目标对话框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugConsolePanel")
        self.setWindowTitle("添加监视目标")
        self.setModal(True)
        self.setFixedWidth(340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        t = QLabel("添加监视目标")
        t.setObjectName("debugSectionLabel")
        t.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        lay.addWidget(t)

        sub = QLabel("作为过滤与高亮规则，不改变运行时行为")
        sub.setObjectName("debugMutedLabel")
        sub.setFont(QFont("Microsoft YaHei", 9))
        lay.addWidget(sub)

        self._cmb_cat = QComboBox()
        self._cmb_cat.setObjectName("debugComboBox")
        for cat, label in CATEGORY_LABELS.items():
            self._cmb_cat.addItem(label, cat)
        lay.addWidget(self._cmb_cat)

        self._edit_name = QLineEdit()
        self._edit_name.setObjectName("debugLineEdit")
        self._edit_name.setPlaceholderText("目标名，如 session.user / auth.login")
        lay.addWidget(self._edit_name)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._edit_name.returnPressed.connect(self.accept)

    def category(self) -> str:
        return self._cmb_cat.currentData()

    def name(self) -> str:
        return self._edit_name.text().strip()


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
        self._title.setText(f"监视目标  {total_targets}")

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
        if not t:
            return "—"
        latest = t.get("latest", "")
        if cat == "function":
            return f"{t.get('duration_ms', 0):.0f}ms"
        if cat == "plugin":
            if "失败" in latest or "❌" in latest:
                return "fail"
            return "ok"
        if cat in ("api", "ai"):
            d = t.get("duration_ms", 0)
            return f"{d:.0f}ms" if d > 0 else "—"
        # variable：从 "name = value" 提取 value
        m = re.search(r"=\s*(.+)$", latest)
        if m:
            v = m.group(1).strip()
            return v if len(v) <= 18 else v[:18] + "…"
        return "—"

    @staticmethod
    def _value_color(cat: str, t: dict) -> str:
        latest = (t or {}).get("latest", "")
        if cat == "plugin":
            if "失败" in latest or "❌" in latest:
                return tc("accent_red")
            return tc("accent_green")
        if cat in ("function", "api", "ai"):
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

    def _on_add_rule(self):
        dlg = AddRuleDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return
        cat, name = dlg.category(), dlg.name()
        if not name:
            return
        if self._registry.add_rule(cat, name) is None:
            QMessageBox.warning(self, "添加失败", "目标名重复或非法")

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
