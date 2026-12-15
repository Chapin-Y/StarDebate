"""命令参考页 — CommandReferenceWidget（改版）

对齐 UI 改版设计稿（状态 06 命令参考）：
    左侧分类栏 224px：命令分类 + 分类按钮（图标 + 名称 + 数量）
    右侧主区：搜索框(320) + 「共 N 条命令」 + 表头（命令 / 说明 / 参数 / 输出）
              列表行 44px：命令名(等宽强调蓝) / 说明 / 参数 / 输出类型徽章
    输出类型映射：help、status、plugin list → 结构化；@* → 工具；其余 → 文本

只展示 command_defs.json 中实际存在的命令。
"""

from __future__ import annotations

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QStyledItemDelegate, QStyle, QPushButton, QFrame,
)
from PyQt5.QtCore import Qt, QSize, pyqtSignal, QRectF
from PyQt5.QtGui import QFont, QColor, QPainter, QFontMetrics, QPainterPath

from components.theme.theme_colors import tc
from ..command_handler import get_flat_help_list, get_command_tree
from ..tool_registry import ToolRegistry
from .debug_ui_kit import icon

CMD_ROLE = Qt.UserRole + 1
DESC_ROLE = Qt.UserRole + 2
CAT_ROLE = Qt.UserRole + 3
ARGS_ROLE = Qt.UserRole + 4
TYPE_ROLE = Qt.UserRole + 5

_STRUCTURED_CMDS = {"help", "status", "plugin list"}
_CAT_ICON = {
    "全部": "book.svg",
    "系统": "debug_config.svg",
    "日志": "log.svg",
    "插件": "debug_plugin.svg",
    "命令": "command.svg",
    "工具": "debug_play.svg",
}


def output_type_of(cmd: str) -> str:
    """命令输出类型（前端映射，不改 command_defs.json）。"""
    cmd = (cmd or "").strip()
    if cmd in _STRUCTURED_CMDS:
        return "结构化"
    if cmd.startswith("@"):
        return "工具"
    return "文本"


class _CmdDelegate(QStyledItemDelegate):
    """表格行绘制：命令(220) | 说明(弹性) | 参数(220) | 输出徽章(96)。"""

    ROW_H = 44
    CMD_W = 220
    ARGS_W = 220
    OUT_W = 96
    PAD_X = 14
    GAP = 12

    def sizeHint(self, option, index):
        return QSize(0, self.ROW_H)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        if selected:
            painter.fillRect(rect, QColor(tc("selected_bg")))
        elif hover:
            painter.fillRect(rect, QColor(tc("hover")))
        # 底部分隔线
        painter.setPen(QColor(tc("divider")))
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())

        cmd = index.data(CMD_ROLE) or ""
        desc = index.data(DESC_ROLE) or ""
        args = index.data(ARGS_ROLE) or ""
        otype = index.data(TYPE_ROLE) or "文本"

        left = rect.left() + self.PAD_X
        right = rect.right() - self.PAD_X

        # 命令名
        f_cmd = QFont("Consolas", 11)
        painter.setFont(f_cmd)
        painter.setPen(QColor(tc("accent_blue")))
        cmd_rect = QRectF(left, rect.top(), self.CMD_W, rect.height())
        fm_cmd = QFontMetrics(f_cmd)
        painter.drawText(cmd_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         fm_cmd.elidedText(cmd, Qt.ElideRight, self.CMD_W))

        # 参数列（右侧）
        args_x = right - self.OUT_W - self.GAP - self.ARGS_W
        f_args = QFont("Consolas", 10)
        painter.setFont(f_args)
        painter.setPen(QColor(tc("subtext")))
        args_rect = QRectF(args_x, rect.top(), self.ARGS_W, rect.height())
        fm_args = QFontMetrics(f_args)
        painter.drawText(args_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         fm_args.elidedText(args, Qt.ElideRight, self.ARGS_W))

        # 输出徽章
        out_x = right - self.OUT_W
        chip_font = QFont("Microsoft YaHei", 10)
        fm_chip = QFontMetrics(chip_font)
        chip_w = fm_chip.horizontalAdvance(otype) + 14
        chip_rect = QRectF(out_x, rect.top() + (self.ROW_H - 23) / 2,
                           chip_w, 23)
        path = QPainterPath()
        path.addRoundedRect(chip_rect, 5.0, 5.0)
        if otype == "结构化":
            painter.fillPath(path, QColor(tc("selected_bg")))
            border = QColor(tc("accent_blue"))
            text_color = border
        else:
            painter.fillPath(path, QColor(tc("mantle")))
            border = QColor(tc("border"))
            text_color = QColor(tc("subtext"))
        pen = painter.pen()
        pen.setColor(border)
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawPath(path)
        painter.setFont(chip_font)
        painter.setPen(text_color)
        painter.drawText(chip_rect, Qt.AlignCenter, otype)

        # 说明（剩余弹性宽度）
        desc_x = left + self.CMD_W + self.GAP
        desc_w = max(0.0, args_x - self.GAP - desc_x)
        if desc_w > 10:
            f_desc = QFont("Microsoft YaHei", 11)
            painter.setFont(f_desc)
            painter.setPen(QColor(tc("text")))
            fm_desc = QFontMetrics(f_desc)
            painter.drawText(
                QRectF(desc_x, rect.top(), desc_w, rect.height()),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_desc.elidedText(desc, Qt.ElideRight, int(desc_w)))

        painter.restore()


class CommandReferenceWidget(QWidget):
    """命令参考视图。"""

    command_selected = pyqtSignal(str, str)  # (cmd, desc)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("debugCommandReference")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._all: list[dict] = []
        self._current_cat = "全部"
        self._setup_ui()
        try:
            ToolRegistry.instance().changed.connect(self.refresh)
        except Exception:
            pass
        self.refresh()

    def _setup_ui(self):
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 左侧分类栏 224px
        self._sidebar = QFrame()
        self._sidebar.setObjectName("debugRefSidebar")
        self._sidebar.setAttribute(Qt.WA_StyledBackground, True)
        self._sidebar.setFixedWidth(224)
        self._side_lay = QVBoxLayout(self._sidebar)
        self._side_lay.setContentsMargins(12, 12, 12, 12)
        self._side_lay.setSpacing(3)
        lay.addWidget(self._sidebar)

        # 右侧主区
        main = QWidget()
        main.setObjectName("debugRefMain")
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)

        tools = QWidget()
        tools.setObjectName("debugRefTools")
        tools.setFixedHeight(54)
        tl = QHBoxLayout(tools)
        tl.setContentsMargins(16, 0, 16, 0)
        tl.setSpacing(10)
        self._search = QLineEdit()
        self._search.setObjectName("debugSearchInput")
        self._search.setPlaceholderText("搜索命令、说明或参数")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(320)
        self._search.setFixedHeight(36)
        self._search.textChanged.connect(self._on_filter)
        ic = icon("search.svg", 16, "muted")
        if ic is not None and not ic.isNull():
            self._search.addAction(ic, QLineEdit.LeadingPosition)
        tl.addWidget(self._search)
        self._count_lbl = QLabel("共 0 条命令")
        self._count_lbl.setObjectName("debugRefCount")
        self._count_lbl.setFont(QFont("Microsoft YaHei", 11))
        tl.addWidget(self._count_lbl)
        tl.addStretch()
        ml.addWidget(tools)

        # 表头
        head = QWidget()
        head.setObjectName("debugRefHead")
        head.setFixedHeight(36)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(14, 0, 14, 0)
        hl.setSpacing(12)
        lbl_cmd = QLabel("命令")
        lbl_cmd.setFixedWidth(_CmdDelegate.CMD_W)
        hl.addWidget(lbl_cmd)
        lbl_desc = QLabel("说明")
        hl.addWidget(lbl_desc, 1)
        lbl_args = QLabel("参数")
        lbl_args.setFixedWidth(_CmdDelegate.ARGS_W)
        hl.addWidget(lbl_args)
        lbl_out = QLabel("输出")
        lbl_out.setFixedWidth(_CmdDelegate.OUT_W)
        hl.addWidget(lbl_out)
        for lbl in head.findChildren(QLabel):
            lbl.setObjectName("debugRefTh")
            lbl.setFont(QFont("Microsoft YaHei", 10))
        ml.addWidget(head)

        # 列表
        self._list = QListWidget()
        self._list.setObjectName("debugCmdRefList")
        self._list.setFrameShape(QListWidget.NoFrame)
        self._list.setUniformItemSizes(True)
        self._list.setMouseTracking(True)
        self._list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self._list.setItemDelegate(_CmdDelegate(self._list))
        self._list.itemClicked.connect(self._on_item_clicked)
        self._list.currentItemChanged.connect(self._on_current_changed)
        ml.addWidget(self._list, 1)
        lay.addWidget(main, 1)

    # ── 数据 ──────────────────────────────────────────────

    def refresh(self):
        tree = get_command_tree()
        self._all = get_flat_help_list(tree)
        try:
            self._all.extend(ToolRegistry.instance().help_entries())
        except Exception:
            pass
        for entry in self._all:
            entry["cat"] = self._infer_cat(entry)
        self._rebuild_sidebar()
        self._apply_filters()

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

    def _rebuild_sidebar(self):
        while self._side_lay.count():
            it = self._side_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        head = QLabel("命令分类")
        head.setObjectName("debugRefSideHead")
        head.setFont(QFont("Microsoft YaHei", 10))
        self._side_lay.addWidget(head)
        self._side_lay.addSpacing(6)

        counts: dict[str, int] = {}
        for e in self._all:
            counts[e.get("cat", "未分类")] = counts.get(e.get("cat", "未分类"), 0) + 1
        cats = ["全部"] + sorted(counts.keys())
        for cat in cats:
            n = len(self._all) if cat == "全部" else counts.get(cat, 0)
            btn = QPushButton()
            btn.setObjectName("debugRefCatBtn")
            btn.setCheckable(True)
            btn.setChecked(cat == self._current_cat)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(38)
            rl = QHBoxLayout(btn)
            rl.setContentsMargins(10, 0, 10, 0)
            rl.setSpacing(9)
            ic = QLabel()
            ic.setObjectName("debugRefCatIcon")
            qicon = icon(_CAT_ICON.get(cat, "book.svg"), 16, "subtext")
            if qicon is not None and not qicon.isNull():
                ic.setPixmap(qicon.pixmap(16, 16))
            rl.addWidget(ic)
            nm = QLabel(cat)
            nm.setObjectName("debugRefCatName")
            nm.setFont(QFont("Microsoft YaHei", 11))
            rl.addWidget(nm)
            rl.addStretch()
            cnt = QLabel(str(n))
            cnt.setObjectName("debugRefCatCount")
            cnt.setFont(QFont("Consolas", 10))
            rl.addWidget(cnt)
            btn.clicked.connect(
                lambda _=False, c=cat: self._on_category(c))
            self._side_lay.addWidget(btn)
        self._side_lay.addStretch()

    def _on_category(self, cat: str):
        self._current_cat = cat
        # 重建分类按钮选中态
        for btn in self._sidebar.findChildren(QPushButton):
            if btn.objectName() == "debugRefCatBtn":
                lbl = btn.findChild(QLabel, "debugRefCatName")
                btn.setChecked(bool(lbl) and lbl.text() == cat)
        self._apply_filters()

    def _on_filter(self, text):
        self._apply_filters()

    def set_compact(self, compact: bool):
        self._sidebar.setFixedWidth(196 if compact else 224)

    def set_search(self, kw: str):
        """外部（工具栏搜索框）同步搜索词。"""
        if self._search.text() != (kw or ""):
            self._search.blockSignals(True)
            self._search.setText(kw or "")
            self._search.blockSignals(False)
        self._apply_filters()

    def _apply_filters(self):
        kw = self._search.text().strip().lower() if hasattr(self, "_search") else ""
        rows = self._all
        if self._current_cat != "全部":
            rows = [e for e in rows if e.get("cat") == self._current_cat]
        if kw:
            rows = [
                e for e in rows
                if kw in e["cmd"].lower()
                or kw in (e.get("desc", "") or "").lower()
                or kw in (e.get("args", "") or "").lower()
            ]
        self._render(rows)

    def _render(self, commands: list[dict]):
        self._list.clear()
        for entry in sorted(commands, key=lambda x: (x.get("cat", ""), x["cmd"])):
            item = QListWidgetItem()
            item.setData(CMD_ROLE, entry["cmd"])
            item.setData(ARGS_ROLE, entry.get("args", ""))
            item.setData(DESC_ROLE, entry.get("desc", ""))
            item.setData(CAT_ROLE, entry.get("cat", ""))
            item.setData(TYPE_ROLE, output_type_of(entry["cmd"]))
            item.setToolTip(f"{entry['cmd']} {entry.get('args', '')}\n{entry.get('desc', '')}")
            item.setSizeHint(QSize(0, _CmdDelegate.ROW_H))
            self._list.addItem(item)
        self._count_lbl.setText(f"共 {len(commands)} 条命令")

    def _on_item_clicked(self, item):
        cmd = item.data(CMD_ROLE)
        if cmd:
            self.command_selected.emit(cmd, item.data(DESC_ROLE) or "")

    def _on_current_changed(self, cur, prev):
        pass
