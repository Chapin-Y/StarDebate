"""结构树管理器 — v6.9.0 起退化为「只读大纲」面板

正文 ``# 标题`` 行是唯一真相：本面板只负责把 ``outline.py`` 解析出的大纲渲染成
树，并支持点击跳转到对应节。**不再持有任何结构树数据**，也不再提供章节 / 关键词
的增删改与 AI 分析——旧的双真相（结构树节点 vs 正文标题）链路已整体下线。

保留能力：
- 正方 / 反方切换；
- 展开全部 / 折叠全部（标题行「更多」菜单）；
- 折叠状态按侧记忆：正文编辑触发大纲刷新后，已折叠的章节保持折叠；
- 点击节点跳转到正文对应节；
- 面板显示 / 隐藏与禁用态。
"""

from PyQt5.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTreeWidget, QTreeWidgetItem,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.resources.icon_loader import load_common_icon
from components.theme.theme_colors import tc


class StructureTreeManager(QFrame):
    """一辩稿只读大纲面板（由正文标题行驱动）。"""

    # 信号：保留声明以兼容仍在 connect 的旧代码；本面板已不再主动发出
    structure_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._main_window = parent  # 主窗口引用（StarDebateApp）

        self._struct_side: str = "pro"  # 当前显示侧
        self._visible: bool = True

        # ---- 只读大纲接入 ----
        self._outline_provider = None      # callable(side) -> Outline | None
        self._outline_jump_handler = None  # callable(section_id) -> None
        self._outline_cache: dict = {}     # side -> Outline
        # side -> 已折叠的 section id；大纲每次刷新都重建节点，必须靠它把折叠态带回去
        self._collapsed_by_side: dict = {}

        # ---- UI 组件（由 build_ui 创建）----
        self.structure_tree: QTreeWidget | None = None
        self.btn_struct_pro: QPushButton | None = None
        self.btn_struct_con: QPushButton | None = None
        self.btn_struct_more: QPushButton | None = None

    # ---- 对外属性 ----
    @property
    def current_side(self) -> str:
        return self._struct_side

    @property
    def is_visible(self) -> bool:
        return self._visible

    def set_visible(self, visible: bool):
        self._visible = visible

    # ---- UI 构建（由主窗口 _setup_ui 调用）----
    def build_ui(self) -> 'StructureTreeManager':
        """构建大纲面板的全部 UI 组件，返回 self 以支持链式调用"""
        self.setObjectName("structurePanel")
        # 与项目浏览器同处一个垂直分栏，宽度必须同步
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        # === 标题行 ===
        title_row = QHBoxLayout()
        title_row.setSpacing(4)
        title = QLabel("一辩稿大纲")
        title.setObjectName("structTitle")
        title_row.addWidget(title)
        title_row.addStretch()

        self.btn_struct_more = QPushButton()
        self.btn_struct_more.setObjectName("structMoreBtn")
        self.btn_struct_more.setCursor(Qt.PointingHandCursor)
        self.btn_struct_more.setFixedSize(24, 24)
        _more_icon = load_common_icon("more.svg")
        if _more_icon is not None:
            self.btn_struct_more.setIcon(_more_icon)
        else:
            self.btn_struct_more.setText("···")
        self.btn_struct_more.setToolTip("更多操作")
        self.btn_struct_more.clicked.connect(self._show_struct_menu)
        title_row.addWidget(self.btn_struct_more)

        # === 正方/反方切换按钮 ===
        side_row = QHBoxLayout()
        side_row.setSpacing(4)

        self.btn_struct_pro = QPushButton("正方")
        self.btn_struct_pro.setObjectName("structSideBtn")
        self.btn_struct_pro.setCheckable(True)
        self.btn_struct_pro.setChecked(True)
        self.btn_struct_pro.setCursor(Qt.PointingHandCursor)
        self.btn_struct_pro.setFixedHeight(26)
        self.btn_struct_pro.clicked.connect(lambda: self._switch_side("pro"))

        self.btn_struct_con = QPushButton("反方")
        self.btn_struct_con.setObjectName("structSideBtn")
        self.btn_struct_con.setCheckable(True)
        self.btn_struct_con.setCursor(Qt.PointingHandCursor)
        self.btn_struct_con.setFixedHeight(26)
        self.btn_struct_con.clicked.connect(lambda: self._switch_side("con"))

        side_row.addWidget(self.btn_struct_pro)
        side_row.addWidget(self.btn_struct_con)
        side_row.addStretch()

        # === 大纲树控件（只读：无右键菜单、无双击编辑）===
        self.structure_tree = QTreeWidget()
        self.structure_tree.setObjectName("structTree")
        self.structure_tree.setHeaderHidden(True)
        self.structure_tree.setColumnCount(2)
        self.structure_tree.setIndentation(16)
        self.structure_tree.setAnimated(True)
        self.structure_tree.setCursor(Qt.PointingHandCursor)
        self.structure_tree.itemClicked.connect(self._on_item_clicked)
        self.structure_tree.itemDoubleClicked.connect(self._on_item_clicked)
        self.structure_tree.itemCollapsed.connect(self._on_item_collapsed)
        self.structure_tree.itemExpanded.connect(self._on_item_expanded)
        self.structure_tree.setColumnWidth(1, 62)

        # === 组装 ===
        layout.addLayout(title_row)
        layout.addLayout(side_row)
        layout.addWidget(self.structure_tree, 1)

        # 初始加载正方大纲
        self._refresh_tree("pro")
        return self

    # ---- 只读大纲接入 ----

    def set_outline_provider(self, provider):
        """注册正文大纲提供者 ``provider(side) -> Outline | None``。"""
        self._outline_provider = provider

    def set_outline_jump_handler(self, handler):
        """注册大纲点击跳转回调 ``handler(section_id)``。"""
        self._outline_jump_handler = handler

    def refresh_from_outline(self, outline):
        """由一辩稿编辑器推送最新大纲。"""
        self._outline_cache[self._struct_side] = outline
        self._refresh_tree(self._struct_side)

    def _outline_for(self, side: str):
        provider = self._outline_provider
        if provider is not None:
            try:
                outline = provider(side)
                if outline is not None:
                    self._outline_cache[side] = outline
                    return outline
            except Exception:
                pass
        return self._outline_cache.get(side)

    def _on_item_clicked(self, item, column=0):
        """点击节点跳转到对应节（根节点无动作）。"""
        if item is None or self._outline_jump_handler is None:
            return
        section_id = item.data(0, Qt.UserRole)
        if section_id and section_id != "__root__":
            self._outline_jump_handler(section_id)

    # ---- 渲染 ----

    def _refresh_tree(self, side: str):
        """刷新大纲树内容。"""
        self._render_outline(side, self._outline_for(side))

    def _render_outline(self, side: str, outline):
        """渲染只读大纲（节名 + 字数）；无标题行时给出空态提示。"""
        self.structure_tree.clear()
        label = self._side_label(side)
        root = QTreeWidgetItem(self.structure_tree, [f"{label}一辩稿大纲", ""])
        root.setData(0, Qt.UserRole, "__root__")
        root.setFont(0, QFont("Microsoft YaHei", 10, QFont.Bold))
        root.setExpanded(True)

        if outline is None or not getattr(outline, "has_headings", False):
            hint = QTreeWidgetItem(root, ["（正文还没有 # 标题行）", ""])
            hint.setFlags(Qt.NoItemFlags)
            return

        items = {}
        for section in outline.sections:
            parent = root
            if section.level == 2:
                for prev in reversed(outline.sections):
                    if prev.char_start >= section.char_start:
                        continue
                    if prev.level == 1:
                        parent = items.get(prev.id, root)
                        break
                    break
            item = QTreeWidgetItem(parent, [section.name, f"{section.char_count} 字"])
            item.setData(0, Qt.UserRole, section.id)
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            if section.level == 1:
                font = item.font(0)
                font.setBold(True)
                item.setFont(0, font)
            items[section.id] = item

        # 重建节点会丢掉展开态：按记住的折叠集合还原（root 始终展开）
        collapsed = self._collapsed_set(side)
        collapsed.difference_update(set(collapsed) - set(items))  # 清掉已不存在的节
        for section_id, item in items.items():
            item.setExpanded(section_id not in collapsed)

    # ---- 折叠状态 ----

    def _collapsed_set(self, side: str) -> set:
        """当前侧的折叠集合（按需创建）。"""
        return self._collapsed_by_side.setdefault(side, set())

    def _on_item_collapsed(self, item, _column=0):
        section_id = item.data(0, Qt.UserRole)
        if section_id and section_id != "__root__":
            self._collapsed_set(self._struct_side).add(section_id)

    def _on_item_expanded(self, item, _column=0):
        section_id = item.data(0, Qt.UserRole)
        if section_id and section_id != "__root__":
            self._collapsed_set(self._struct_side).discard(section_id)

    def _expand_all(self):
        """展开全部：清掉记忆的折叠态。"""
        self._collapsed_set(self._struct_side).clear()
        self.structure_tree.expandAll()

    def _collapse_all(self):
        """折叠全部：只折一级章节，root 必须留着，否则面板只剩一行标题。"""
        collapsed = self._collapsed_set(self._struct_side)
        root = self.structure_tree.topLevelItem(0)
        if root is None:
            return
        for i in range(root.childCount()):
            child = root.child(i)
            section_id = child.data(0, Qt.UserRole)
            if section_id and section_id != "__root__":
                collapsed.add(section_id)
            child.setExpanded(False)
        root.setExpanded(True)

    # ---- 侧切换 / 菜单 ----

    def _show_struct_menu(self):
        """标题行的「更多」菜单：展开/折叠全部（统一菜单底座，不裸用 QMenu）。"""
        from components.widgets.context_menu import MenuItem, show_menu

        items = [
            MenuItem("展开全部", icon="chevron_down.svg", on_click=self._expand_all),
            MenuItem("折叠全部", icon="collapse.svg", on_click=self._collapse_all),
        ]
        show_menu(
            self.btn_struct_more,
            self.btn_struct_more.rect().bottomLeft(),
            items,
        )

    def _switch_side(self, side: str):
        """切换大纲的显示侧（正方/反方）"""
        self._struct_side = side
        self.btn_struct_pro.setChecked(side == "pro")
        self.btn_struct_con.setChecked(side == "con")
        self._refresh_tree(side)

    @staticmethod
    def _side_label(flag: str) -> str:
        return "正方" if flag == "pro" else "反方"

    def _update_status(self, msg: str):
        """快捷状态栏更新"""
        if hasattr(self._main_window, '_update_status'):
            self._main_window._update_status(msg)

    # ---- 面板显示/隐藏 ----

    def toggle_visibility(self) -> bool:
        """切换面板可见性，返回新的可见状态"""
        self._visible = not self._visible
        self.setVisible(self._visible)
        return self._visible

    def set_panel_disabled(self, disabled: bool):
        """设置面板禁用状态（用于立论驳论暂停模式）"""
        self.setEnabled(not disabled)
        if disabled:
            self.setStyleSheet(
                f"#structurePanel {{ background-color: {tc('mantle')}; }}"
                f"QTreeWidget {{ background-color: {tc('base')}; color: {tc('pressed')}; }}"
            )
        else:
            self.setStyleSheet("")
            self.style().unpolish(self)
            self.style().polish(self)
