"""命令参考页 — CommandReferenceWidget（V2）

参考设计稿 03：
    标题「命令参考」+ 副标题
    搜索框
    分组命令列表（命令名蓝色 + 参数 + 描述灰色）
    点击命令 → 右栏显示命令详情

只展示 command_defs.json 中实际存在的命令。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QStyledItemDelegate, QStyle,
)
from PyQt5.QtCore import Qt, QSize, pyqtSignal, QRectF
from PyQt5.QtGui import QFont, QColor, QPainter, QFontMetrics

from components.theme.theme_colors import tc
from ..command_handler import get_flat_help_list, get_command_tree
from ..tool_registry import ToolRegistry
from .debug_ui_kit import section_label, muted_label

CMD_ROLE = Qt.UserRole + 1
DESC_ROLE = Qt.UserRole + 2
CAT_ROLE = Qt.UserRole + 3
ARGS_ROLE = Qt.UserRole + 4


class _CmdDelegate(QStyledItemDelegate):
    """命令行：命令名（蓝）+ 参数（灰）+ 描述（灰）。"""

    def sizeHint(self, option, index):
        return QSize(0, 26)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect
        if option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor(tc("overlay")))
        elif option.state & QStyle.State_Selected:
            painter.fillRect(rect, QColor(tc("selected_bg")))

        cmd = index.data(CMD_ROLE) or ""
        args = index.data(ARGS_ROLE) or ""
        desc = index.data(DESC_ROLE) or ""
        cat = index.data(CAT_ROLE) or ""

        if cat:  # 分组标题行
            painter.setPen(QColor(tc("muted")))
            f = QFont("Microsoft YaHei", 8, QFont.Bold)
            painter.setFont(f)
            painter.drawText(rect.adjusted(10, 0, -8, 0), Qt.AlignVCenter, f"── {cat} ──")
            painter.restore()
            return

        x = rect.left() + 12
        f_cmd = QFont("Consolas", 9, QFont.Bold)
        painter.setFont(f_cmd)
        painter.setPen(QColor(tc("accent_blue")))
        fm = QFontMetrics(f_cmd)
        painter.drawText(rect.adjusted(12, 0, -8, 0), Qt.AlignVCenter, cmd)
        x += fm.horizontalAdvance(cmd) + 8

        if args:
            painter.setPen(QColor(tc("accent_yellow")))
            f_args = QFont("Consolas", 8)
            painter.setFont(f_args)
            painter.drawText(QRectF_from(rect, x), Qt.AlignVCenter, args)
            x += QFontMetrics(f_args).horizontalAdvance(args) + 12

        if desc:
            painter.setPen(QColor(tc("subtext")))
            f_desc = QFont("Microsoft YaHei", 9)
            painter.setFont(f_desc)
            painter.drawText(QRectF_from(rect, x), Qt.AlignVCenter, desc)

        painter.restore()


def QRectF_from(rect, x):
    return QRectF(x, rect.top(), max(rect.right() - x - 8, 10), rect.height())


class CommandReferenceWidget(QWidget):
    """命令参考视图。"""

    command_selected = pyqtSignal(str, str)  # (cmd, desc)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugCommandReference")
        self._all: list[dict] = []
        self._setup_ui()
        try:
            ToolRegistry.instance().changed.connect(self.refresh)
        except Exception:
            pass
        self.refresh()

    def _setup_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 标题行
        header = QWidget()
        header.setObjectName("debugPanelHeader")
        header.setFixedHeight(34)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.setSpacing(8)
        self._title = QLabel("命令参考")
        self._title.setObjectName("debugPanelHeaderTitle")
        self._title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(self._title)
        self._sub = QLabel("")
        self._sub.setObjectName("debugPanelHeaderSub")
        self._sub.setFont(QFont("Consolas", 8))
        hl.addWidget(self._sub)
        hl.addStretch()
        lay.addWidget(header)

        # 搜索
        search_wrap = QWidget()
        sw = QHBoxLayout(search_wrap)
        sw.setContentsMargins(12, 8, 12, 8)
        self._search = QLineEdit()
        self._search.setObjectName("debugSearchInput")
        self._search.setPlaceholderText("搜索命令...")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._on_filter)
        sw.addWidget(self._search)
        lay.addWidget(search_wrap)

        # 列表
        self._list = QListWidget()
        self._list.setObjectName("debugCmdRefList")
        self._list.setItemDelegate(_CmdDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.currentItemChanged.connect(self._on_current_changed)
        lay.addWidget(self._list, 1)

    def refresh(self):
        tree = get_command_tree()
        self._all = get_flat_help_list(tree)
        try:
            self._all.extend(ToolRegistry.instance().help_entries())
        except Exception:
            pass
        kw = self._search.text().strip() if hasattr(self, "_search") else ""
        if kw:
            self._on_filter(kw)
        else:
            self._render(self._all)

    @staticmethod
    def _infer_cat(entry: dict) -> str:
        """为缺少 cat 字段的命令按前缀推断分类。"""
        cat = entry.get("cat", "")
        if cat and cat != "未分类":
            return cat
        head = entry["cmd"].split()[0].lower()
        mapping = {
            "log": "日志", "clear": "日志", "monitor": "监视",
            "theme": "主题", "plugin": "插件", "api": "API",
            "alias": "别名", "project": "项目", "panel": "面板",
            "check": "诊断", "timer": "计时器", "config": "配置",
            "help": "基本操作", "status": "基本操作", "version": "基本操作",
        }
        return mapping.get(head, "系统")

    def _render(self, commands: list[dict]):
        self._list.clear()
        for entry in commands:
            entry["cat"] = self._infer_cat(entry)
        current_cat = ""
        for entry in sorted(commands, key=lambda x: (x.get("cat", ""), x["cmd"])):
            cat = entry.get("cat", "未分类")
            if cat != current_cat:
                current_cat = cat
                sep = QListWidgetItem()
                sep.setData(CAT_ROLE, cat)
                sep.setSizeHint(QSize(0, 24))
                sep.setFlags(Qt.NoItemFlags)
                self._list.addItem(sep)
            item = QListWidgetItem()
            item.setData(CMD_ROLE, entry["cmd"])
            item.setData(ARGS_ROLE, entry.get("args", ""))
            item.setData(DESC_ROLE, entry.get("desc", ""))
            item.setToolTip(f"{entry['cmd']} {entry.get('args', '')}\n{entry.get('desc', '')}")
            item.setSizeHint(QSize(0, 26))
            self._list.addItem(item)
        self._sub.setText(f"{len(commands)} 条命令")

    def _on_filter(self, text):
        kw = text.strip().lower()
        if not kw:
            self._render(self._all)
            return
        filtered = [e for e in self._all
                    if kw in e["cmd"].lower() or kw in e.get("desc", "").lower()]
        self._render(filtered)

    def _on_current_changed(self, cur, prev):
        if cur is None:
            return
        cmd = cur.data(CMD_ROLE)
        if cmd:
            self.command_selected.emit(cmd, cur.data(DESC_ROLE) or "")
