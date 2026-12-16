# -*- coding: utf-8 -*-
"""ProjectExplorerManager：语义树构建 / 刷新 / 过滤 / 点击 / 右键菜单。

设计要点（2026-12-13 重做，设计稿见 项目浏览器_视觉设计稿.html）：

- **信息架构**：树分三段 —— 「辩论（N）」（manifest 驱动，每束 9 个槽位，缺失项置灰）
  →「项目级」（便签/资料池/训练/扩写/其他）→「原始文件」（惰性扫盘，受「显示全部文件」控制）。
- **重建模型**：每次重建前快照展开/选中/滚动，重建后按 key 还原，解决「一保存树全塌」。
- **状态列**：第 1 列由 ``StatusDelegate`` 自绘（胶囊徽标、✓、未生成），见 delegate.py。
- **耗时动作惰性**：原始文件子树展开时才扫盘；记录路径不在构建期遍历。

仍然保留的既有能力：单击即开、置顶、删除、插件右键菜单项、manifest 迁移、.stardebate 节点。
"""

from __future__ import annotations
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPalette
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QHeaderView,
    QInputDialog,
    QMenu,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
)

from components.dialogs.popup_dialog import CustomDialog
from components.resources.icon_loader import load_common_icon
from components.theme.theme_colors import tc
from workers.extensibility.plugin_manager import get_manager
from workers.platform.project_manifest import (
    build_manifest,
    manifest_status,
    migrate_project,
    module_index,
    refresh_manifest,
    write_manifest,
)
from workers.shell.project_explorer import model as tree_model
from workers.shell.project_explorer.delegate import (
    ROLE_STATUS_KIND,
    ROLE_STATUS_TEXT,
    STATUS_BADGE,
    STATUS_CHECK,
    STATUS_NONE,
    STATUS_TEXT,
    STATUS_TODO,
    StatusDelegate,
)
from workers.shell.project_explorer.panel import ExplorerHeader, ExplorerStatusPage

#: 第 0 列携带的节点种类（与 .stardebate 节点的 Qt.UserRole+1 共用同一槽位）
ROLE_KIND = Qt.UserRole + 1
#: 稳定的状态键（展开/选中记忆用）；UserRole+2 已被 .stardebate 路径占用
ROLE_KEY = Qt.UserRole + 5
#: 惰性子节点标记：值为待扫描的目录
ROLE_LAZY = Qt.UserRole + 6
#: 节点携带的模块 ID（供点击路由直接用，不再反查 manifest）
ROLE_MODULE = Qt.UserRole + 7

STATUS_COL_WIDTH = 96
#: 状态列宽上下限（宽度按实测文字反推，禁止写死）
STATUS_COL_MIN = 56
STATUS_COL_MAX = 200
ROW_H_BUNDLE = 28
ROW_H_SLOT = 26


def _monitor(message: str) -> None:
    """监视钩子：树的操作写入 stderr，由启动时的重定向器落盘。"""
    try:
        now = datetime.now()
        ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
        sys.stderr.write(f"[{ts}] [INFO] [TREE] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


def _get_file_icon(filename: str) -> "object":
    """原始文件子树的图标：按扩展名给一个兜底图标。"""
    lower = filename.lower()
    if lower.endswith(".stardebate"):
        return load_common_icon("STDB.svg")
    if lower.endswith(".json"):
        return load_common_icon("file.svg")
    return load_common_icon("unknown.svg")


def _simplify_name(name: str) -> str:
    """简化文件名：去掉第一个 _ 之前的内容 + 去掉扩展名。

    - 辩论_一辩稿.json      → 一辩稿
    - 赛题1_质询模拟.json    → 质询模拟
    - 无下划线的文件.json    → 无下划线的文件
    """
    if "_" not in name:
        return os.path.splitext(name)[0]
    core = name.split("_", 1)[1]
    return os.path.splitext(core)[0]


class ProjectExplorerManager:
    """管理项目树控件的全部操作"""

    def __init__(self, mw):
        """
        Args:
            mw: StarDebateWindow 实例引用，需提供以下属性/方法：
                - centre_stack、current_debate_path / current_debate_data
                - _pinned_items、_ref_doc_mgr、_speech_mgr、_cross_mgr
                - _accept_mgr、_train_mgr、_tournament_mgr
                - _update_status(msg)、_display_debate(file_path, data)
                - _build_tree_from_path(path)、_derive_debate_path(file_path, suffix)
        """
        self._mw = mw
        # 同一会话内用户选择「暂不迁移」后不再重复弹窗
        self._manifest_declined: set[str] = set()

        self._tree: QTreeWidget | None = None
        self._header: ExplorerHeader | None = None
        self._status_page: ExplorerStatusPage | None = None
        self._stack: QStackedWidget | None = None

        self._root_path: str | None = None
        self._manifest_modules: dict[str, str] = {}
        self._show_all_files: bool = False
        self._simplify_files: bool = True
        self._filter_text: str = ""
        self._expanded_keys: set[str] = set()
        self._current_bundle_key: str | None = None

        # 不把 mw 当 parent：它不一定是 QObject（测试替身），自己持有引用即可
        self._persist_timer = QTimer()
        self._persist_timer.setSingleShot(True)
        self._persist_timer.setInterval(1200)
        self._persist_timer.timeout.connect(self._persist_state)

    # ══════════════════════════════════════════════════════════
    #  面板装配
    # ══════════════════════════════════════════════════════════

    @property
    def tree(self) -> QTreeWidget:
        return self._tree

    @property
    def header(self) -> ExplorerHeader:
        return self._header

    def build_panel(self, container_layout):
        """在左侧面板布局里装配「标题行 + 搜索行 + (树 / 状态页)」。

        由 ui_assembly 在构建左侧面板时调用一次；树控件在内部创建并回填
        ``mw.project_tree``，保持既有模块（.stardebate 编辑器等）的引用可用。
        """
        if self._tree is not None:
            return

        self._tree = QTreeWidget()
        tree = self._tree
        tree.setObjectName("projectTree")
        tree.setHeaderHidden(True)
        tree.setColumnCount(2)
        tree.setIndentation(16)
        tree.setIconSize(QSize(14, 14))
        tree.setAnimated(False)
        tree.setUniformRowHeights(True)
        tree.setCursor(Qt.PointingHandCursor)
        tree.setContextMenuPolicy(Qt.CustomContextMenu)
        tree.setItemDelegateForColumn(1, StatusDelegate(tree))
        tree.setSelectionMode(QTreeWidget.SingleSelection)

        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        tree.setColumnWidth(1, STATUS_COL_MIN)

        tree.customContextMenuRequested.connect(self.on_context_menu)
        tree.itemClicked.connect(self.on_item_clicked)
        tree.itemExpanded.connect(self._on_item_expanded)
        tree.itemCollapsed.connect(self._on_item_collapsed)

        self._header = ExplorerHeader()
        self._header.search_changed.connect(self.apply_filter)
        self._header.refresh_clicked.connect(self.refresh)
        self._header.show_all_toggled.connect(self.set_show_all_files)
        self._header.collapse_all_clicked.connect(self.collapse_all)
        self._header.reveal_project_clicked.connect(self._reveal_project)

        self._status_page = ExplorerStatusPage()
        self._status_page.open_project_requested.connect(self.open_project_dialog)
        self._status_page.new_project_requested.connect(self.create_project)
        self._status_page.clear_filter_requested.connect(self._on_status_reset)

        self._stack = QStackedWidget()
        self._stack.setObjectName("peStack")
        self._stack.addWidget(tree)              # 0: 树
        self._stack.addWidget(self._status_page)  # 1: 状态页

        container_layout.addWidget(self._header)
        container_layout.addWidget(self._stack, 1)

        # 兼容既有代码：mw.project_tree 仍指向树控件
        self._mw.project_tree = tree

        self._restore_prefs()
        self.populate_tree()
        self.sync_theme()

    def sync_theme(self):
        """主题切换后刷新树的选中底色。

        QSS 的 ``::item:selected`` 管不到左侧的 branch 区域，Qt 用
        ``QPalette.Highlight`` 画它，不设就会出现“本色行 + 默认亮蓝缩进块”。
        由 ``AppConfigManager.apply_style()`` 在每次换肤后调用。
        """
        if self._tree is None:
            return
        palette = self._tree.palette()
        palette.setColor(QPalette.Highlight, QColor(tc("selected_bg")))
        palette.setColor(QPalette.HighlightedText, QColor(tc("text")))
        palette.setColor(QPalette.Base, QColor(tc("surface")))
        self._tree.setPalette(palette)
        self._tree.viewport().update()

    def _fit_status_column(self):
        """按实测字体反推状态列宽（根节点「3 辩论 · 23 项」曾被 96px 裁成「…论 · 23 项」）。"""
        if self._tree is None:
            return
        metrics = QFontMetrics(self._tree.font())
        widest = 0
        it = QTreeWidgetItemIterator(self._tree)
        while it.value() is not None:
            item = it.value()
            kind = item.data(1, ROLE_STATUS_KIND)
            text = str(item.data(1, ROLE_STATUS_TEXT) or "")
            if kind == STATUS_BADGE:
                widest = max(widest, 38)        # 30px 胶囊 + 8px 右边距
            elif text:
                widest = max(widest, metrics.horizontalAdvance(text))
            it += 1
        width = max(STATUS_COL_MIN, min(widest + 14, STATUS_COL_MAX))
        if width != self._tree.columnWidth(1):
            self._tree.setColumnWidth(1, width)

    def _restore_prefs(self):
        """从 config 读回「显示全部文件」等会话偏好。"""
        try:
            cfg = self._mw._app_cfg.load_full_config()
        except Exception:
            cfg = {}
        self._show_all_files = bool(cfg.get("pe_show_all_files", False))
        self._simplify_files = bool(cfg.get("simplify_tree_names", True))
        keys = cfg.get("pe_expanded_keys") or []
        if isinstance(keys, list):
            self._expanded_keys = {str(k) for k in keys}
        if self._header is not None:
            self._header.set_show_all(self._show_all_files)

    def _persist_state(self):
        """把展开状态与「显示全部文件」写回 config（1.2s 防抖）。"""
        try:
            self._mw._app_cfg.save_config(
                pe_show_all_files=self._show_all_files,
                pe_expanded_keys=sorted(self._expanded_keys)[:200],
            )
        except Exception as exc:
            _monitor(f"保存浏览偏好失败: {exc!r}")

    # ══════════════════════════════════════════════════════════
    #  空状态
    # ══════════════════════════════════════════════════════════

    def populate_tree(self):
        """未打开项目时的空状态（不再往树里塞一行灰字）。"""
        if self._tree is not None:
            self._tree.clear()
        self._root_path = None
        if self._stack is not None and self._status_page is not None:
            self._status_page.show_no_project()
            self._stack.setCurrentWidget(self._status_page)

    def _show_tree(self):
        if self._stack is not None and self._tree is not None:
            self._stack.setCurrentWidget(self._tree)

    def _on_status_reset(self):
        """状态页的主按钮：清空筛选并重新渲染。"""
        if self._header is not None:
            self._header.clear_search()

    # ══════════════════════════════════════════════════════════
    #  项目操作
    # ══════════════════════════════════════════════════════════

    @trace_feature("新建项目")
    def create_project(self):
        """创建项目：选择父目录并输入项目名"""
        parent_dir = QFileDialog.getExistingDirectory(self._mw, "选择项目父目录")
        if not parent_dir:
            return
        project_name, ok = QInputDialog.getText(
            self._mw, "创建项目", "请输入项目名称:", text="MyProject"
        )
        if not ok or not project_name.strip():
            return
        project_name = project_name.strip()
        project_path = os.path.join(parent_dir, project_name)
        if os.path.exists(project_path):
            CustomDialog.warning(self._mw, "创建失败", f"文件夹已存在:\n{project_path}")
            return
        try:
            os.makedirs(project_path)
            # 新项目直接建立空 manifest（无需迁移/备份）。
            write_manifest(project_path)
            self._mw._update_status(f"项目已创建: {project_path}")
            self._mw._build_tree_from_path(project_path)
            self._mw._save_config(project_path)
            self._record_recent(project_path)
            _monitor(f"创建项目: {project_path}")
        except OSError as e:
            CustomDialog.error(self._mw, "创建失败", f"无法创建项目:\n{str(e)}")

    @trace_feature("打开项目")
    def open_project_dialog(self):
        """打开项目：选择文件夹"""
        folder = QFileDialog.getExistingDirectory(self._mw, "选择项目文件夹")
        if not folder:
            return
        # 旧项目：先询问是否备份并生成清单；拒绝也继续按旧格式打开。
        self._maybe_migrate_manifest(folder)
        self._mw._update_status(f"已打开项目: {folder}")
        self._expanded_keys.clear()
        self._mw._build_tree_from_path(folder)
        self._mw._save_config(folder)
        self._record_recent(folder)

    # ══════════════════════════════════════════════════════════
    #  最近项目（v6.8.x：文件 ▸ 打开最近项目）
    # ══════════════════════════════════════════════════════════

    def _record_recent(self, project_path: str):
        """把主动打开/新建的项目写入 recent_projects（LRU 去重置顶）。"""
        try:
            self._mw._app_cfg.add_recent_project(project_path)
            _monitor(f"记录最近项目: {project_path}")
        except Exception as exc:
            _monitor(f"记录最近项目失败: {exc!r}")

    def populate_recent_menu(self, menu: "QMenu"):
        """填充「打开最近项目」二级菜单（每次展开前重建，保证状态最新）。

        条目：文件夹名 + 当前项目打点 + 完整路径 tooltip；
        失效路径置灰不可点；底部提供「清除最近项目记录」。
        列表为空时仅显示置灰提示行。
        """
        menu.clear()
        try:
            recents = self._mw._app_cfg.get_recent_projects()
        except Exception:
            recents = []
        current = os.path.normcase(os.path.abspath(self._root_path)) \
            if self._root_path else ""
        if not recents:
            empty = menu.addAction("暂无最近项目")
            empty.setEnabled(False)
            return
        for path in recents:
            name = os.path.basename(os.path.normpath(path)) or path
            exists = os.path.isdir(path)
            is_current = exists and os.path.normcase(os.path.abspath(path)) == current
            text = f"● {name}" if is_current else f"    {name}"
            action = menu.addAction(text)
            if not exists:
                action.setEnabled(False)
                action.setToolTip(f"{path}\n（路径已失效，项目被移动或删除）")
            elif is_current:
                action.setToolTip(f"{path}\n（当前项目）")
            else:
                action.setToolTip(path)
                action.triggered.connect(
                    lambda checked=False, p=path: self.open_recent_project(p))
        # 底部：清除记录
        menu.addSeparator()
        clear = menu.addAction("清除最近项目记录")
        clear.setToolTip("清空本列表（不影响磁盘上的项目文件）")
        clear.triggered.connect(self._on_clear_recent_projects)

    def _on_clear_recent_projects(self):
        """清除最近项目记录（带确认）。"""
        if CustomDialog.confirm(
                self._mw, "清除记录", "确定要清除全部最近项目记录吗？",
                ok_text="清除", cancel_text="取消"):
            try:
                self._mw._app_cfg.clear_recent_projects()
                self._mw._update_status("已清除最近项目记录")
                _monitor("清除最近项目记录")
            except Exception as exc:
                _monitor(f"清除最近项目记录失败: {exc!r}")

    @trace_feature("切换最近项目")
    def open_recent_project(self, path: str):
        """点击历史项目：未保存检查 → 复用完整打开流程切换。"""
        if not os.path.isdir(path):
            CustomDialog.warning(self._mw, "项目不存在", f"该路径已失效：\n{path}")
            return
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                os.path.abspath(self._root_path or "")):
            return  # 已是当前项目
        if not self._confirm_unsaved_switch(path):
            return
        # 与打开对话框一致：迁移检测 → 重建树 → 持久化 + 历史置顶
        self._maybe_migrate_manifest(path)
        self._mw._update_status(f"已切换项目: {path}")
        self._expanded_keys.clear()
        self._mw._build_tree_from_path(path)
        self._mw._save_config(path)
        self._record_recent(path)

    def _confirm_unsaved_switch(self, target_path: str) -> bool:
        """当前有未保存的 .stardebate 编辑内容时弹三选项；返回是否继续切换。"""
        try:
            editor = getattr(self._mw, "_stdb_editor_mgr", None)
            if editor is None or not editor.open_files:
                return True
            dirty_files = [fp for fp in editor.open_files if editor.is_dirty(fp)]
            if not dirty_files:
                return True
            names = "\n".join(os.path.basename(fp) for fp in dirty_files[:5])
            if len(dirty_files) > 5:
                names += f"\n… 等 {len(dirty_files)} 个文件"
            choice = CustomDialog.question(
                self._mw, "切换项目",
                f"当前项目有未保存的编辑内容：\n{names}\n\n"
                f"切换到「{os.path.basename(os.path.normpath(target_path))}」前是否保存？",
                buttons=[("取消", "cancel"), ("丢弃并切换", "discard"), ("保存并切换", "save")],
            )
            if choice == "save":
                results = editor.save_all()
                failed = [r for r in results if not r.get("success")]
                if failed:
                    CustomDialog.error(
                        self._mw, "保存失败",
                        f"{len(failed)} 个文件保存失败，已取消切换:\n"
                        f"{failed[0].get('error') or '未知错误'}")
                    return False
                return True
            if choice == "discard":
                try:
                    editor.close_all(save=False)
                except Exception as exc:
                    _monitor(f"丢弃未保存内容失败: {exc!r}")
                _monitor(f"丢弃未保存内容切换项目: {len(dirty_files)} 个文件")
                return True
            return False
        except Exception as exc:
            _monitor(f"未保存检查失败: {exc!r}")
            return True

    def _maybe_migrate_manifest(self, folder: str):
        """打开项目时检测 manifest；仅确认后备份并迁移，失败不阻断打开。"""
        key = os.path.normcase(os.path.abspath(folder))
        if key in self._manifest_declined:
            return
        status = manifest_status(folder)
        if status == "ok":
            return
        try:
            preview = build_manifest(folder)
        except OSError as e:
            self._mw._update_status(f"项目清单检查失败: {e}")
            return
        if not preview.get("debates"):
            # 空项目/纯资料目录：静默建空清单，避免每次打开都打扰。
            try:
                write_manifest(folder, preview)
            except OSError as e:
                self._mw._update_status(f"项目清单创建失败: {e}")
            return
        answer = CustomDialog.question(
            self._mw,
            "项目清单",
            f"检测到项目内有 {len(preview['debates'])} 个辩论尚未生成文件清单。\n"
            "生成清单不会改名或移动任何文件，迁移前会在项目内留一份 ZIP 快照。\n\n"
            "是否现在生成？",
            buttons=[("暂不迁移", "cancel"), ("备份并生成清单", "ok")],
        )
        if answer != "ok":
            self._manifest_declined.add(key)
            return
        try:
            result = migrate_project(folder, backup=True)
        except (OSError, ValueError) as e:
            CustomDialog.error(self._mw, "生成清单失败", str(e))
            return
        msg = f"项目清单已生成（{result['debate_count']} 个辩论）"
        if result.get("suspicious"):
            msg += f"\n检测到 {len(result['suspicious'])} 个疑似历史套娃文件，已标记为 suspicious"
        self._mw._update_status(msg)
        _monitor(f"生成项目清单: {folder}")

    # ══════════════════════════════════════════════════════════
    #  树构建
    # ══════════════════════════════════════════════════════════

    def build_tree_from_path(self, root_path: str):
        """按 manifest 重建语义树；重建前后做展开/选中/滚动快照。"""
        if root_path is None:
            try:
                lc = getattr(self._mw, "_log_client", None)
                if lc is not None:
                    lc.set_runtime_context(project="", debate="", page="欢迎页")
            except Exception:
                pass
            self.populate_tree()
            return
        if self._tree is None:
            return

        snapshot = self._capture_state()
        root_path = os.path.abspath(root_path)
        self._root_path = root_path
        try:
            lc = getattr(self._mw, "_log_client", None)
            if lc is not None:
                lc.set_runtime_context(project=root_path)
        except Exception:
            pass
        self._show_tree()

        self._tree.setUpdatesEnabled(False)
        try:
            self._tree.clear()
            self._manifest_modules = module_index(root_path)
            view = tree_model.build_project_view(root_path, self._show_all_files)
            self._render_node(view, None)
        finally:
            self._tree.setUpdatesEnabled(True)

        # 清单已存在时随保存动作刷新路径/校验和；不存在则不隐式创建。
        try:
            refresh_manifest(root_path)
        except OSError:
            pass

        self._restore_state(snapshot)
        if self._filter_text:
            self._apply_filter_now(self._filter_text)
        self.sync_theme()
        self._fit_status_column()
        # QSS 字号在 polish 后才生效，再算一次（禁止按点数估算宽度）
        QTimer.singleShot(0, self._fit_status_column)
        self._mw._update_status(f"项目加载完成: {os.path.basename(root_path)}")
        _monitor(f"重建语义树: {root_path}（{self._tree.topLevelItemCount()} 个根节点）")

    def refresh(self):
        """手动刷新：清掉 JSON 缓存后重建。"""
        if not self._root_path:
            return
        tree_model.clear_cache()
        self.build_tree_from_path(self._root_path)
        _monitor(f"手动刷新: {self._root_path}")

    def _render_node(self, node: tree_model.Node, parent: QTreeWidgetItem | None):
        item = QTreeWidgetItem([node.label, ""])
        item.setData(0, ROLE_KIND, node.kind)
        item.setData(0, ROLE_KEY, node.key)
        item.setData(0, ROLE_MODULE, node.module_id or "")
        if node.path:
            item.setData(0, Qt.UserRole, node.path)
        self._apply_node_style(item, node)

        if parent is None:
            self._tree.addTopLevelItem(item)
        else:
            parent.addChild(item)

        if node.children is None:
            # 惰性：给一个占位子项让展开箭头出现
            placeholder = QTreeWidgetItem(["载入中…", ""])
            placeholder.setFlags(Qt.NoItemFlags)
            placeholder.setData(0, ROLE_LAZY, node.path or "")
            item.addChild(placeholder)
        else:
            for child in node.children:
                self._render_node(child, item)
        return item

    def _apply_node_style(self, item: QTreeWidgetItem, node: tree_model.Node):
        """图标 / 粗体 / 状态列数据。

        注意：状态数据必须写到**第 1 列**，委托只能从自己所在列取 data()。
        """
        kind = node.kind
        if kind == tree_model.ROOT:
            item.setIcon(0, load_common_icon("folder.svg"))
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            item.setData(1, ROLE_STATUS_KIND, STATUS_TEXT)
            item.setData(1, ROLE_STATUS_TEXT, node.status_text)
            item.setToolTip(0, node.path or node.label)
        elif kind == tree_model.SECTION:
            icon = load_common_icon(node.icon or "folder.svg")
            if icon is not None:
                item.setIcon(0, icon)
            item.setForeground(0, QColor(tc("subtext")))
            item.setData(1, ROLE_STATUS_KIND, STATUS_NONE)
        elif kind == tree_model.BUNDLE:
            icon = load_common_icon(node.icon or "debate.svg")
            if icon is not None:
                item.setIcon(0, icon)
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            item.setData(1, ROLE_STATUS_KIND, STATUS_BADGE)
            item.setData(1, ROLE_STATUS_TEXT, node.badge)
            item.setToolTip(0, node.tooltip or node.label)
        elif kind == tree_model.SLOT:
            icon = load_common_icon(node.icon or "file.svg")
            if icon is not None:
                item.setIcon(0, icon)
            if node.exists:
                item.setData(1, ROLE_STATUS_KIND, STATUS_CHECK)
            else:
                item.setData(1, ROLE_STATUS_KIND, STATUS_TODO)
                item.setData(1, ROLE_STATUS_TEXT, node.status_text or "未生成")
                item.setForeground(0, QColor(tc("subtext")))
            item.setToolTip(0, node.tooltip or node.label)
        elif kind == tree_model.GROUP:
            icon = load_common_icon(node.icon or "folder.svg")
            if icon is not None:
                item.setIcon(0, icon)
            item.setForeground(0, QColor(tc("subtext")))
            item.setData(1, ROLE_STATUS_KIND, STATUS_NONE)
        elif kind == tree_model.DIR:
            item.setIcon(0, load_common_icon("folder.svg"))
            item.setData(1, ROLE_STATUS_KIND, STATUS_NONE)
            item.setToolTip(0, node.path or node.label)
        else:
            icon = _get_file_icon(node.label)
            if icon is not None:
                item.setIcon(0, icon)
            item.setData(1, ROLE_STATUS_KIND, STATUS_NONE)
            if node.status_text and not node.exists:
                item.setForeground(0, QColor(tc("subtext")))
            item.setToolTip(0, node.tooltip or node.path or node.label)

    # ---- 状态快照 ----

    def _capture_state(self) -> dict:
        if self._tree is None:
            return {"expanded": set(), "selected": None, "scroll": 0}
        expanded: set[str] = set()
        it = QTreeWidgetItemIterator(self._tree)
        while it.value() is not None:
            item = it.value()
            if item.isExpanded():
                key = item.data(0, ROLE_KEY)
                if key:
                    expanded.add(str(key))
            it += 1
        current = self._tree.currentItem()
        selected = current.data(0, ROLE_KEY) if current is not None else None
        scroll = self._tree.verticalScrollBar().value()
        return {
            "expanded": expanded | self._expanded_keys,
            "selected": str(selected) if selected else None,
            "scroll": scroll,
        }

    def _restore_state(self, snapshot: dict):
        """按 key 还原展开/选中/滚动；首次加载只展开当前辩论束。"""
        if self._tree is None:
            return
        expanded: set[str] = set(snapshot.get("expanded") or ())
        selected = snapshot.get("selected")
        first_load = not expanded

        self._tree.blockSignals(True)
        try:
            it = QTreeWidgetItemIterator(self._tree)
            while it.value() is not None:
                item = it.value()
                key = str(item.data(0, ROLE_KEY) or "")
                kind = item.data(0, ROLE_KIND)
                if key and key in expanded:
                    item.setExpanded(True)
                elif first_load and kind == tree_model.SECTION and key == "sec:debates":
                    item.setExpanded(True)
                elif first_load and kind == tree_model.BUNDLE and self._is_current_bundle(item):
                    item.setExpanded(True)
                it += 1

            if selected:
                it2 = QTreeWidgetItemIterator(self._tree)
                while it2.value() is not None:
                    item = it2.value()
                    if str(item.data(0, ROLE_KEY) or "") == selected:
                        self._tree.setCurrentItem(item)
                        break
                    it2 += 1
        finally:
            self._tree.blockSignals(False)

        if not first_load:
            self._tree.verticalScrollBar().setValue(int(snapshot.get("scroll") or 0))

    def _is_current_bundle(self, item: QTreeWidgetItem) -> bool:
        """首屏只展开「当前辩论」那一束；无法判定时展开第一束。"""
        path = item.data(0, Qt.UserRole)
        current = getattr(self._mw, "current_debate_path", None)
        if path and current:
            return os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                os.path.abspath(current)
            )
        if path and not current:
            # 没有当前辩论：展开第一束（只要还没展开过任何别的束）
            parent = item.parent()
            return parent is not None and parent.indexOfChild(item) == 0
        return False

    # ---- 惰性展开 ----

    def _on_item_expanded(self, item: QTreeWidgetItem):
        key = item.data(0, ROLE_KEY)
        if key:
            self._expanded_keys.add(str(key))
            self._persist_timer.start()
        if item.childCount() != 1:
            return
        first = item.child(0)
        dir_path = first.data(0, ROLE_LAZY) if first is not None else None
        if not dir_path:
            return
        # 注意：QTreeWidgetItem 不是 QObject，没有 blockSignals（这里曾在运行时炸过）
        item.takeChild(0)
        # 「简化文件名」开关可能在设置页里刚改过，展开时重新取一次（用户驱动，不刷屏）
        try:
            self._simplify_files = bool(
                self._mw._app_cfg.load_full_config().get("simplify_tree_names", True)
            )
        except Exception:
            pass
        for node in tree_model.iter_raw_children(
                dir_path, self._show_all_files, self._simplify_files):
            self._render_node(node, item)

    def _on_item_collapsed(self, item: QTreeWidgetItem):
        key = item.data(0, ROLE_KEY)
        if key:
            self._expanded_keys.discard(str(key))
            self._persist_timer.start()

    def collapse_all(self):
        if self._tree is None:
            return
        self._tree.collapseAll()
        self._expanded_keys.clear()
        self._persist_timer.start()
        self._mw._update_status("项目浏览器: 已折叠全部")
        _monitor("折叠全部")

    # ══════════════════════════════════════════════════════════
    #  过滤
    # ══════════════════════════════════════════════════════════

    def apply_filter(self, text: str):
        self._filter_text = (text or "").strip()
        if self._tree is None or not self._root_path:
            return
        self._apply_filter_now(self._filter_text)

    def _apply_filter_now(self, text: str):
        needle = text.casefold()
        if not needle:
            self._reset_visibility()
            self._show_tree()
            return

        hits = 0
        for i in range(self._tree.topLevelItemCount()):
            top = self._tree.topLevelItem(i)
            _kept, count = self._filter_item(top, needle)
            hits += count

        if hits == 0:
            if self._stack is not None and self._status_page is not None:
                self._status_page.show_no_result(text)
                self._stack.setCurrentWidget(self._status_page)
            return

        self._show_tree()
        self._expand_matches(needle)

    def _filter_item(self, item: QTreeWidgetItem, needle: str) -> tuple[bool, int]:
        """递归保留「命中项自身 + 祖先 + 子孙」，返回（是否保留, 命中数）。"""
        label = (item.text(0) or "").casefold()
        path = str(item.data(0, Qt.UserRole) or "").casefold()
        self_hit = 1 if (needle in label or needle in path) else 0
        child_hits = 0
        for i in range(item.childCount()):
            _kept, count = self._filter_item(item.child(i), needle)
            child_hits += count
        keep = bool(self_hit or child_hits)
        item.setHidden(not keep)
        return keep, self_hit + child_hits

    def _expand_matches(self, needle: str):
        self._tree.blockSignals(True)
        try:
            it = QTreeWidgetItemIterator(self._tree)
            while it.value() is not None:
                item = it.value()
                if not item.isHidden() and item.childCount():
                    label = (item.text(0) or "").casefold()
                    path = str(item.data(0, Qt.UserRole) or "").casefold()
                    if needle in label or needle in path:
                        item.setExpanded(True)
                    elif self._subtree_has_hit(item, needle):
                        item.setExpanded(True)
                it += 1
        finally:
            self._tree.blockSignals(False)

    def _subtree_has_hit(self, item: QTreeWidgetItem, needle: str) -> bool:
        for i in range(item.childCount()):
            child = item.child(i)
            label = (child.text(0) or "").casefold()
            path = str(child.data(0, Qt.UserRole) or "").casefold()
            if needle in label or needle in path:
                return True
            if self._subtree_has_hit(child, needle):
                return True
        return False

    def _reset_visibility(self):
        if self._tree is None:
            return
        it = QTreeWidgetItemIterator(self._tree)
        while it.value() is not None:
            it.value().setHidden(False)
            it += 1

    def focus_search(self):
        """供 Ctrl+Shift+F 调用（历史上这个方法不存在，快捷键是死的）。"""
        if self._header is not None:
            self._header.focus_search()

    def set_show_all_files(self, checked: bool):
        self._show_all_files = bool(checked)
        self._persist_timer.start()
        if self._root_path:
            self.build_tree_from_path(self._root_path)
        self._mw._update_status(
            "项目浏览器: 显示全部文件" if checked else "项目浏览器: 已隐藏点开头项"
        )
        _monitor(f"显示全部文件 = {checked}")

    # ══════════════════════════════════════════════════════════
    #  路径与点击
    # ══════════════════════════════════════════════════════════

    def get_current_project_path(self):
        """获取当前在 tree 中打开的项目根路径"""
        if self._root_path and os.path.isdir(self._root_path):
            return self._root_path
        if self._tree is None:
            return None
        root = self._tree.invisibleRootItem()
        if root.childCount() == 0:
            return None
        first = root.child(0)
        if not first or first.flags() == Qt.NoItemFlags:
            return None

        proot = first.data(0, Qt.UserRole)
        if proot and os.path.isdir(proot):
            return proot

        stdb_path = first.data(0, Qt.UserRole + 2)
        if stdb_path and os.path.isfile(stdb_path):
            return os.path.dirname(stdb_path)

        for i in range(root.childCount()):
            child = root.child(i)
            p = child.data(0, Qt.UserRole)
            if p and os.path.isdir(p):
                return p
            sp = child.data(0, Qt.UserRole + 2)
            if sp and os.path.isfile(sp):
                return os.path.dirname(sp)

        return None

    def on_item_clicked(self, item: QTreeWidgetItem, column: int):
        """点击树控件节点：分区/目录切展开，叶子按其模块路由。"""
        # ── .stardebate 节点（既有能力，优先判定）──
        node_type = item.data(0, ROLE_KIND)
        if node_type in ("STARDEBATE", "STARDEBATE_MODULE"):
            if hasattr(self._mw, '_stdb_editor_mgr') and self._mw._stdb_editor_mgr:
                self._mw._stdb_editor_mgr.on_stardebate_node_clicked(item)
            return

        kind = node_type
        if kind in (tree_model.SECTION, tree_model.DIR):
            item.setExpanded(not item.isExpanded())
            return
        if kind == tree_model.GROUP:
            item.setExpanded(not item.isExpanded())
            return

        file_path = item.data(0, Qt.UserRole)
        if kind == tree_model.BUNDLE:
            item.setExpanded(not item.isExpanded())
            if file_path and os.path.isfile(file_path):
                self._current_bundle_key = item.data(0, ROLE_KEY)
                self._open_file(file_path, os.path.basename(file_path), "basic")
            return

        if kind == tree_model.SLOT and not file_path:
            self._mw._update_status(f"{item.text(0)} 尚未生成")
            return
        if not file_path or not os.path.isfile(file_path):
            return
        mw = self._mw
        fname = os.path.basename(file_path)
        module_id = item.data(0, ROLE_MODULE) or self._manifest_modules.get(
            os.path.normcase(os.path.abspath(file_path)), ""
        )
        if not module_id:
            module_id = self._fallback_module_id(fname)
        self._open_file(file_path, fname, module_id)

    def _fallback_module_id(self, fname: str) -> str:
        """无 manifest 时按文件名回退，保持旧项目可用。"""
        if "_资料稿" in fname:
            return "ref_doc_legacy"
        if "_分析" in fname:
            return "analysis_legacy"
        if any(s in fname for s in ("_正方一辩稿", "_反方一辩稿", "_一辩稿")):
            return "speech_legacy"
        if "_质询模拟" in fname:
            return "cross_exam"
        if "_接质模拟_" in fname:
            return "accept_exam_legacy"
        if fname.startswith("train_") and fname.endswith(".json"):
            return "training"
        if fname == "sticky_notes.json":
            return "notes"
        if fname.startswith("expand_"):
            return "ai_expand"
        return "basic"

    def _open_file(self, file_path: str, fname: str, module_id: str):
        """按模块 ID 把文件路由到对应管理器（沿用既有路由逻辑）。"""
        mw = self._mw

        def _read_json():
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                mw._update_status(f"加载失败: {str(e)}")
                return None

        _monitor(f"打开模块文件: {module_id} → {fname}")

        if module_id == "notes":
            try:
                if not mw._notes_mgr.visible:
                    mw._notes_mgr.toggle_visibility()
                mw._update_status("已打开便签面板")
            except Exception:
                pass
            return

        # 一辩稿/分析：交给 SpeechEditorManager，它自带纯文本降级读取
        if module_id in {
            "speech_pro", "speech_con", "speech_legacy",
            "analysis_pro", "analysis_con", "analysis_legacy",
        }:
            mw._speech_mgr.handle_tree_click(file_path, fname)
            return

        if module_id in {"ref_doc_pro", "ref_doc_con", "ref_doc_legacy"}:
            data = _read_json()
            if data is None:
                return
            mw._derive_debate_path(file_path)
            rows = data.get("rows", [])
            mw._ref_doc_mgr.ref_doc_rows = rows if isinstance(rows, list) else []
            mw._ref_doc_mgr._refresh_ref_doc_table()
            mw.centre_stack.setCurrentIndex(4)
            mw._update_status(f"已加载资料稿: {fname}")
            return

        if module_id == "cross_exam":
            data = _read_json()
            if data is None:
                return
            mw._derive_debate_path(file_path)
            mw._cross_mgr.handle_tree_click(file_path, data)
            return

        if module_id in {"accept_exam_pro", "accept_exam_con", "accept_exam_legacy"}:
            mw._derive_debate_path(file_path)
            if not mw._accept_mgr.handle_tree_click(file_path):
                CustomDialog.warning(mw, "加载失败", f"无法加载接质模拟文件:\n{file_path}")
            return

        if module_id == "training":
            data = _read_json()
            if data is None:
                return
            data["_filepath"] = file_path
            if not mw._train_mgr._visible:
                mw._train_mgr.toggle_visibility()
            mw._train_mgr._current_history_session = data
            mw._train_mgr._on_view_session(data)
            mw._update_status(f"已加载训练记录: {fname}")
            return

        if module_id == "ai_expand":
            data = _read_json()
            if data is None:
                return
            expand_mgr = getattr(mw, "_ai_expand_mgr", None)
            if expand_mgr is None:
                mw._update_status("AI 扩写面板不可用")
                return
            if not expand_mgr.is_visible():
                expand_mgr.toggle_visibility()
            expand_mgr._load_saved_file_schemes(file_path)
            mw._update_status(f"已加载扩写结果: {fname}")
            return

        # basic 或未知 JSON：按辩论主文件打开
        data = _read_json()
        if data is None:
            return
        mw.current_debate_path = file_path
        mw.current_debate_data = data
        mw._display_debate(file_path, data)
        mw._update_status(f"已加载辩论: {fname}")

    # ══════════════════════════════════════════════════════════
    #  右键菜单
    # ══════════════════════════════════════════════════════════

    def on_context_menu(self, pos):
        """树控件右键菜单"""
        if self._tree is None:
            return
        item = self._tree.itemAt(pos)
        menu = QMenu(self._mw)
        menu.setObjectName("treeContextMenu")

        if item is None:
            action_refresh = menu.addAction("刷新")
            action_refresh.triggered.connect(self.refresh)
            action_collapse = menu.addAction("折叠全部")
            action_collapse.triggered.connect(self.collapse_all)
            menu.exec_(self._tree.viewport().mapToGlobal(pos))
            return

        file_path = item.data(0, Qt.UserRole)
        kind = item.data(0, ROLE_KIND)
        is_root = (item.parent() is None)

        if file_path:
            is_pinned = (file_path in self._mw._pinned_items)
            if is_pinned:
                action_unpin = menu.addAction("取消置顶")
                action_unpin.triggered.connect(
                    lambda: self._on_pin_item(item, file_path, False)
                )
            else:
                action_pin = menu.addAction("置顶")
                action_pin.triggered.connect(
                    lambda: self._on_pin_item(item, file_path, True)
                )
            menu.addSeparator()

        # 从注册表读取外部菜单项（插件）
        mgr = get_manager()
        for item_info in mgr.get_context_menu_items():
            if not file_path:
                continue
            a = menu.addAction(item_info["label"])
            cb = item_info["callback"]
            a.triggered.connect(lambda checked=False, c=cb, fp=file_path: c(fp))
        if mgr.get_context_menu_items() and file_path:
            menu.addSeparator()

        if file_path:
            action_copy = menu.addAction("复制路径")
            action_copy.triggered.connect(lambda: self._copy_path(file_path))

            action_reveal = menu.addAction("在资源管理器中显示")
            action_reveal.triggered.connect(lambda: self._reveal(file_path))

        if kind in (tree_model.FILE, tree_model.DIR) and file_path and not is_root:
            action_rename = menu.addAction("重命名")
            action_rename.triggered.connect(lambda: self._on_rename_item(item, file_path))
            menu.addSeparator()
            action_delete = menu.addAction("删除")
            action_delete.triggered.connect(
                lambda: self._on_delete_item(item, file_path, is_root)
            )
        elif is_root and file_path:
            menu.addSeparator()
            action_delete = menu.addAction("删除")
            action_delete.triggered.connect(
                lambda: self._on_delete_item(item, file_path, is_root)
            )

        menu.addSeparator()
        action_refresh = menu.addAction("刷新")
        action_refresh.triggered.connect(self.refresh)

        menu.exec_(self._tree.viewport().mapToGlobal(pos))

    # ══════════════════════════════════════════════════════════
    #  文件操作
    # ══════════════════════════════════════════════════════════

    @staticmethod
    def _copy_path(path: str):
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(path)

    def _reveal(self, path: str):
        """在系统资源管理器中定位文件/目录。"""
        try:
            if os.name != "nt":
                subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
                return
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606 - Windows 资源管理器
            else:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError as exc:
            self._mw._update_status(f"无法打开资源管理器: {exc}")

    def _reveal_project(self):
        if self._root_path:
            self._reveal(self._root_path)

    def _on_rename_item(self, item: QTreeWidgetItem, file_path: str):
        old_name = os.path.basename(file_path)
        new_name, ok = QInputDialog.getText(
            self._mw, "重命名", f"将「{old_name}」重命名为:", text=old_name
        )
        new_name = (new_name or "").strip()
        if not ok or not new_name or new_name == old_name:
            return
        target = os.path.join(os.path.dirname(file_path), new_name)
        if os.path.exists(target):
            CustomDialog.warning(self._mw, "重命名失败", f"已存在同名项:\n{target}")
            return
        try:
            os.rename(file_path, target)
        except OSError as exc:
            CustomDialog.error(self._mw, "重命名失败", str(exc))
            return
        if file_path in self._mw._pinned_items:
            self._mw._pinned_items.discard(file_path)
            self._mw._pinned_items.add(target)
        tree_model.clear_cache()
        self.refresh()
        self._mw._update_status(f"已重命名: {old_name} → {new_name}")
        _monitor(f"重命名: {old_name} → {new_name}")

    def _on_delete_item(self, item: QTreeWidgetItem, file_path: str, is_root: bool):
        """删除树节点对应的文件或文件夹"""
        name = os.path.basename(file_path)
        type_name = "项目文件夹" if is_root else ("文件夹" if os.path.isdir(file_path) else "文件")

        result = CustomDialog.question(
            self._mw, "确认删除",
            f"确定要删除{type_name}\n「{name}」吗？\n\n此操作不可撤销！",
            buttons=[("否", "no"), ("是", "yes")])
        if result != "yes":
            return
        try:
            if os.path.isdir(file_path):
                shutil.rmtree(file_path)
            else:
                os.remove(file_path)
            self._mw._pinned_items.discard(file_path)
            tree_model.clear_cache()
            if is_root:
                self.populate_tree()
            else:
                self.refresh()
            self._mw._update_status(f"已删除: {name}")
            _monitor(f"删除: {file_path}")
        except OSError as e:
            CustomDialog.error(self._mw, "删除失败", f"无法删除:\n{str(e)}")

    # ══════════════════════════════════════════════════════════
    #  置顶
    # ══════════════════════════════════════════════════════════

    def _on_pin_item(self, item: QTreeWidgetItem, file_path: str, pin: bool):
        """置顶/取消置顶树节点（只影响显示顺序，不改磁盘）。"""
        name = os.path.basename(file_path)
        if pin:
            parent = item.parent() or self._tree.invisibleRootItem()
            index = parent.indexOfChild(item)
            if index > 0:
                taken = parent.takeChild(index)
                parent.insertChild(0, taken)
                self._tree.setCurrentItem(taken)
            self._mw._pinned_items.add(file_path)
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            self._mw._update_status(f"已置顶: {name}")
        else:
            self._mw._pinned_items.discard(file_path)
            font = item.font(0)
            font.setBold(False)
            item.setFont(0, font)
            self._mw._update_status(f"已取消置顶: {name}")
        _monitor(f"置顶变更: {name} → {pin}")

