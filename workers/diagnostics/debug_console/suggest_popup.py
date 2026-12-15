"""命令自动补全悬浮框 — SuggestPopup

顶层工具窗口，独立 QSS 样式文件（suggest_popup.qss），跟随当前主题。
基于命令树结构，支持逐级补全：命令集 → 子命令集 → 后缀。
使用 HintDelegate 实现命令名+灰色提示同排双色显示。
"""

import os
import json
import re

from PyQt5.QtWidgets import (
    QFrame, QListWidget, QListWidgetItem, QVBoxLayout, QHBoxLayout, QLabel,
    QStyledItemDelegate, QStyle, QAbstractItemView, QApplication, QWidget,
)
from PyQt5.QtCore import Qt, QEvent, QPoint, QSize, QRectF
from PyQt5.QtGui import QFont, QFontMetrics, QColor, QPainter, QPen

from components.theme.theme_colors import tc, refresh as refresh_theme_cache

from .command_handler import (
    get_command_tree, walk_tree, get_node_completions, get_node_meta
)


# 自定义数据角色
DESC_ROLE = Qt.UserRole + 1
ITEM_TYPE_ROLE = Qt.UserRole + 2


class HintDelegate(QStyledItemDelegate):
    """带双色提示文字的列表项绘制器。

    命令名用主题主色，说明文字用次要色，选中时命令名变为强调蓝。
    颜色全部取自 theme.json，随主题切换实时生效。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.max_label_width = 0  # 由 SuggestPopup 更新

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        rect = option.rect
        text = index.data(Qt.DisplayRole) or ""
        desc = index.data(DESC_ROLE) or ""
        itype = index.data(ITEM_TYPE_ROLE) or ""

        # 背景与选中描边
        is_selected = bool(option.state & QStyle.State_Selected)
        is_hover = bool(option.state & QStyle.State_MouseOver)
        if is_selected:
            painter.fillRect(rect, QColor(tc("selected_bg")))
            painter.setPen(QPen(QColor(tc("accent_blue")), 1))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
        elif is_hover:
            painter.fillRect(rect, QColor(tc("hover")))

        main_color = tc("accent_blue") if is_selected else tc("text")
        row_h = rect.height()
        cy = rect.top() + row_h // 2

        if itype == "placeholder":
            painter.setPen(QColor(tc("muted")))
            font = painter.font()
            font.setItalic(True)
            painter.setFont(font)
            painter.drawText(rect.adjusted(12, 0, -10, 0), Qt.AlignVCenter, text)
            painter.restore()
            return

        left = rect.left() + 10
        try:
            from .widgets.debug_ui_kit import icon as dbg_icon
            ic = dbg_icon("command.svg" if text.strip() not in ("@",) else "debug_play.svg",
                          16, "accent_blue" if is_selected else "subtext")
            pm = ic.pixmap(16, 16)
            if not pm.isNull():
                painter.drawPixmap(left, cy - 8, pm)
        except Exception:
            pass

        x = left + 24
        f_cmd = QFont("Consolas", 11)
        painter.setFont(f_cmd)
        painter.setPen(QColor(main_color))
        fm_cmd = QFontMetrics(f_cmd)
        painter.drawText(QRectF(x, rect.top(), 150, row_h),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         fm_cmd.elidedText(text, Qt.ElideRight, 146))

        dx = x + 150 + 8
        kind_w = 82
        desc_w = max(0, rect.right() - 10 - kind_w - 8 - dx)
        if desc and desc_w > 8:
            f_desc = QFont("Microsoft YaHei", 10)
            painter.setFont(f_desc)
            painter.setPen(QColor(tc("subtext")))
            fm_desc = QFontMetrics(f_desc)
            painter.drawText(
                QRectF(dx, rect.top(), desc_w, row_h),
                Qt.AlignLeft | Qt.AlignVCenter,
                fm_desc.elidedText(str(desc), Qt.ElideRight, int(desc_w)))

        if itype:
            f_kind = QFont("Microsoft YaHei", 10)
            painter.setFont(f_kind)
            painter.setPen(QColor(tc("muted")))
            painter.drawText(
                QRectF(rect.right() - 10 - kind_w, rect.top(), kind_w, row_h),
                Qt.AlignRight | Qt.AlignVCenter, str(itype))

        painter.restore()

    def sizeHint(self, option, index):
        return QSize(616, 38)


class SuggestPopup(QFrame):
    """命令自动补全悬浮提示框 — 基于命令树的逐级补全"""

    MAX_VISIBLE = 10  # 基础值，_resize_to_content 中会根据匹配数动态提升

    QSS_TEMPLATE = "style/qss_templates/suggest_popup.qss"

    def __init__(self, dialog_parent, cmd_input):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint |
                         Qt.WindowStaysOnTopHint)
        self.setObjectName("suggestPopup")
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._cmd_input = cmd_input
        self._dialog_parent = dialog_parent
        from components.resources.res_path import get_resource_root
        self._project_root = get_resource_root()
        self._main_window = None  # 由 DebugConsoleWindow 注入

        # 命令树
        self._tree = get_command_tree()

        # ── 当前补全上下文 ──
        self._current_path: list[str] = []       # 已确认的路径 token
        self._is_root_mode: bool = True          # True=根级匹配; False=节点子级
        self._current_completions: list[dict] = []  # 当前显示的补全项

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        head = QWidget()
        head.setObjectName("suggestHead")
        head.setFixedHeight(42)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 0, 12, 0)
        self._head_title = QLabel("命令补全")
        self._head_title.setObjectName("suggestHeadTitle")
        self._head_title.setFont(QFont("Microsoft YaHei", 11, QFont.Bold))
        hl.addWidget(self._head_title)
        hl.addStretch()
        self._head_hint = QLabel("命令")
        self._head_hint.setObjectName("suggestHeadHint")
        self._head_hint.setFont(QFont("Microsoft YaHei", 10))
        hl.addWidget(self._head_hint)
        layout.addWidget(head)

        self._list = QListWidget()
        self._list.setObjectName("suggestList")
        self._list.setFont(QFont("Consolas", 10))
        self._list.setUniformItemSizes(True)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._list.setFocusPolicy(Qt.NoFocus)
        self._list.setItemDelegate(HintDelegate(self._list))
        self._list.installEventFilter(self)
        layout.addWidget(self._list, 1)

        foot = QWidget()
        foot.setObjectName("suggestFoot")
        foot.setFixedHeight(46)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(12, 0, 12, 0)
        foot_lbl = QLabel("Tab 补全 · Enter 执行 · Esc 关闭")
        foot_lbl.setObjectName("suggestFootHint")
        foot_lbl.setFont(QFont("Microsoft YaHei", 10))
        fl.addWidget(foot_lbl)
        fl.addStretch()
        layout.addWidget(foot)

        self._load_qss()
        self.hide()

    def _get_theme_name(self) -> str:
        config_path = os.path.join(self._project_root, "config", "config.json")
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return json.load(f).get("theme", "notion_dark")
        except Exception:
            return "notion_dark"

    def _load_qss(self):
        """渲染模板 QSS：模板占位符用当前 theme.json 颜色替换。"""
        template = os.path.join(self._project_root, self.QSS_TEMPLATE)
        if not os.path.exists(template):
            return
        try:
            with open(template, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            return

        colors = {}
        theme_dir = os.path.join(
            self._project_root, "style", "themes", self._get_theme_name())
        try:
            with open(os.path.join(theme_dir, "theme.json"),
                      "r", encoding="utf-8") as f:
                colors = json.load(f).get("colors", {})
        except Exception:
            colors = {}

        for key, val in colors.items():
            text = text.replace(f"@{key}@", val)
        # theme.json 缺键时用 tc() 兜底，避免残留 @key@
        text = re.sub(r"@(\w+)@", lambda m: tc(m.group(1)), text)
        self.setStyleSheet(text)
        self._list.viewport().update()

    def refresh_theme(self):
        """主题切换后重新渲染 QSS 与列表颜色。"""
        refresh_theme_cache()
        self._load_qss()
        self.update()

    def refresh_tree(self):
        """重新加载命令树（插件变动时调用）。"""
        self._tree = get_command_tree()

    # ── 动态补全解析 ────────────────────────────────────────

    def _resolve_dynamic(self, key: str) -> list[str]:
        """解析动态列表。"""
        mw = self._main_window
        if key == "plugin_list":
            if mw and hasattr(mw, "_plugin_manager"):
                try:
                    return [p.plugin_id
                            for p in mw._plugin_manager.get_all_plugins()]
                except Exception:
                    pass
        elif key == "theme_list":
            if mw and hasattr(mw, "_app_cfg"):
                try:
                    themes_dir = mw._app_cfg.get_themes_dir()
                    return [
                        d for d in os.listdir(themes_dir)
                        if os.path.isdir(os.path.join(themes_dir, d))
                        and os.path.exists(
                            os.path.join(themes_dir, d, "theme.json")
                        )
                    ]
                except Exception:
                    pass
        elif key == "command_completions":
            try:
                from .command_handler import get_flat_help_list
                flat = get_flat_help_list(self._tree)
                return [entry["cmd"] for entry in flat]
            except Exception:
                pass
        elif key == "alias_list":
            try:
                dlg = self._dialog_parent
                if dlg and hasattr(dlg, "_cmd_handler"):
                    return list(dlg._cmd_handler.get_aliases().keys())
            except Exception:
                pass
        return []

    # ── 补全构建 ────────────────────────────────────────────

    def _build_completions_from_node(self, node: dict) -> list[dict]:
        """从树节点构建补全列表。
        
        Returns:
            每项 dict: {"label": str, "path": str, "type": str, "desc": str}
            type = "child" | "dynamic" | "placeholder"
        """
        results = []
        completions = get_node_completions(node)
        children_dict = node.get("children", node) if isinstance(node, dict) else {}

        for comp in completions:
            name = comp["name"]
            is_placeholder = comp.get("is_placeholder", False)
            dynamic_key = comp.get("dynamic")

            # 从子节点提取描述
            child_node = children_dict.get(name, {}) if isinstance(children_dict, dict) else {}
            child_meta = get_node_meta(child_node) if isinstance(child_node, dict) else {}
            desc = child_meta.get("desc", "")

            if dynamic_key is not None:
                dynamic_items = self._resolve_dynamic(dynamic_key)
                if dynamic_items:
                    for item in dynamic_items:
                        full_path = " ".join(self._current_path + [item])
                        results.append({
                            "label": item, "path": full_path,
                            "type": "dynamic", "desc": desc,
                        })
                elif is_placeholder:
                    full_path = " ".join(self._current_path + [name])
                    results.append({
                        "label": name, "path": full_path,
                        "type": "placeholder", "desc": "",
                    })
            elif is_placeholder:
                full_path = " ".join(self._current_path + [name])
                results.append({
                    "label": name, "path": full_path,
                    "type": "placeholder", "desc": "",
                })
            else:
                full_path = " ".join(self._current_path + [name])
                results.append({
                    "label": name, "path": full_path,
                    "type": "child", "desc": desc,
                })

        return results

    def _build_root_completions(self, partial: str) -> list[dict]:
        """从根节点构建根级补全列表（含别名）。"""
        results = []
        partial_lower = partial.lower()

        for key, val in self._tree.items():
            if key.startswith("_"):
                continue
            if key.lower().startswith(partial_lower):
                meta = get_node_meta(val) if isinstance(val, dict) else {}
                has_children = False
                if isinstance(val, dict):
                    children = val.get("children", {})
                    real_children = {k: v for k, v in children.items()
                                     if not k.startswith("_")}
                    has_children = bool(real_children)

                results.append({
                    "label": key,
                    "path": key,
                    "type": "root",
                    "meta": meta,
                    "has_children": has_children,
                    "desc": meta.get("desc", ""),
                })

        # 追加别名（匹配前缀时显示）
        try:
            dlg = self._dialog_parent
            if dlg and hasattr(dlg, "_cmd_handler"):
                aliases = dlg._cmd_handler.get_aliases()
                for alias_name, alias_cmd in aliases.items():
                    if alias_name.lower().startswith(partial_lower):
                        results.append({
                            "label": alias_name,
                            "path": alias_name,
                            "type": "alias",
                            "meta": {},
                            "has_children": False,
                            "desc": f"→ {alias_cmd}",
                        })
        except Exception:
            pass

        return results

    # ── 别名展开 ──────────────────────────────────────────

    def _resolve_alias(self, name: str):
        """查别名：返回展开后的 token 列表，非别名返回 None。"""
        dlg = self._dialog_parent
        if not dlg:
            return None
        if not hasattr(dlg, "_cmd_handler"):
            return None
        aliases = dlg._cmd_handler.get_aliases()
        if name in aliases:
            return aliases[name].split()
        return None

    def _walk_with_alias(self, tokens):
        """先用原路径走树，失败后检查首个 token 是否为别名并展开重试。
        
        Returns:
            (最终用于 _current_path 的路径, 树节点 or None)
        """
        node = walk_tree(self._tree, tokens)
        if node is not None:
            return tokens, node

        # 原路径失败 → 尝试别名展开
        if tokens:
            expanded = self._resolve_alias(tokens[0])
            if expanded is not None:
                expanded_tokens = expanded + tokens[1:]
                node = walk_tree(self._tree, expanded_tokens)
                if node is not None:
                    return tokens, node  # _current_path 仍用原路径

        return tokens, None

    # ── 显示 ────────────────────────────────────────────────

    def show_suggestions(self, partial: str):
        """根据输入显示补全（原路径优先，失败后别名展开兜底）。"""
        text = partial.strip()
        if not text:
            self.hide()
            return

        # ── tools 指令：@短名 / @短名 参数 ──
        if text.startswith("@"):
            self._show_tool_suggestions(partial)
            return

        has_trailing_space = partial.endswith(" ") and len(partial.strip()) > 0

        if has_trailing_space:
            tokens = text.split()
            path, node = self._walk_with_alias(tokens)
            if node is None:
                self.hide()
                return
            self._current_path = path
            self._is_root_mode = False
            self._current_completions = self._build_completions_from_node(node)
            self._display_completions(self._current_completions, "")

        elif " " in text:
            tokens = text.split()
            path_tokens = tokens[:-1]
            partial_last = tokens[-1]

            path, node = self._walk_with_alias(path_tokens)
            if node is None:
                self.hide()
                return

            self._current_path = path
            self._is_root_mode = False
            all_comps = self._build_completions_from_node(node)
            self._current_completions = all_comps

            filtered = [
                c for c in all_comps
                if c["label"].lower().startswith(partial_last.lower())
            ]
            self._display_completions(filtered, partial_last)

        else:
            self._is_root_mode = True
            self._current_path = []
            comps = self._build_root_completions(text)
            self._current_completions = comps
            self._display_completions(comps, text)

    # ── tools 指令补全 ──────────────────────────────────────

    def _get_registry(self):
        return getattr(self._dialog_parent, "_tool_registry", None)

    def _show_tool_suggestions(self, partial: str):
        """`@` 短名补全 + 空格后的 argparse 参数补全。"""
        registry = self._get_registry()
        if registry is None:
            self.hide()
            return

        body = partial.lstrip()
        if " " in body:
            head, _, rest = body.partition(" ")
            name = head[1:].strip().lower()
            tool = registry.get(name)
            if tool is None or not tool.args:
                self.hide()
                return

            rest_tokens = rest.split()
            partial_last = "" if body.endswith(" ") else (
                rest_tokens[-1] if rest_tokens else "")
            base_tokens = rest_tokens
            if partial_last and rest_tokens and rest_tokens[-1] == partial_last:
                base_tokens = rest_tokens[:-1]
            already = set()
            if not partial_last:
                already = {tok for tok in base_tokens if tok.startswith("-")}

            comps = []
            for arg in tool.args:
                flags = arg.all_flags()
                if any(f in already for f in flags):
                    continue
                if partial_last and not any(
                        f.lower().startswith(partial_last.lower()) for f in flags):
                    continue
                label = arg.label()
                desc = arg.desc or ("需要参数" if arg.takes_value else "")
                pieces = [f"@{tool.name}"] + base_tokens + [arg.flag]
                path = " ".join(pieces) + (" " if arg.takes_value else "")
                comps.append({
                    "label": label, "path": path, "type": "child", "desc": desc,
                })

            if not comps:
                self.hide()
                return
            self._current_path = []
            self._is_root_mode = False
            self._current_completions = comps
            self._display_completions(comps, partial_last)
            return

        prefix = body[1:].strip().lower()
        comps = []
        if not prefix or "scan".startswith(prefix):
            comps.append({
                "label": "@scan",
                "path": "@scan",
                "type": "child",
                "desc": "重新扫描 tools 目录" if registry.scanned else "先扫描 tools 目录",
            })
        for tool in registry.tools:
            if prefix and not tool.name.lower().startswith(prefix):
                continue
            desc = ("[危险] " if tool.danger else "") + tool.desc
            comps.append({
                "label": f"@{tool.name}",
                "path": f"@{tool.name}",
                "type": "child",
                "desc": desc,
            })

        self._current_path = []
        self._is_root_mode = True
        self._current_completions = comps
        self._display_completions(comps, prefix)

    def _display_completions(self, completions: list[dict], partial: str):
        """在列表中显示补全项（使用 HintDelegate 双色绘制）。"""
        self._list.clear()

        if not completions:
            self.hide()
            return

        # 预计算最大标签宽度（含前导空格），用于对齐提示词
        fm = QFontMetrics(self._list.font())
        max_lw = 0
        for comp in completions:
            lw = fm.boundingRect(f"  {comp['label']}").width()
            if lw > max_lw:
                max_lw = lw
        # 更新 delegate 对齐位置
        delegate = self._list.itemDelegate()
        if isinstance(delegate, HintDelegate):
            delegate.max_label_width = max_lw

        for comp in completions:
            label = comp["label"]
            ctype = comp.get("type", "")
            desc = comp.get("desc", "")

            item = QListWidgetItem(f"  {label}")
            item.setData(Qt.UserRole, comp["path"])
            item.setData(DESC_ROLE, desc)
            item.setData(ITEM_TYPE_ROLE, ctype)

            if ctype == "placeholder":
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
            elif ctype == "dynamic":
                item.setForeground(QColor(tc("accent_blue")))

            self._list.addItem(item)

        self._list.setCurrentRow(0)
        self._show_popup()

    def _is_dynamic_empty(self, comp: dict) -> bool:
        """判断动态补全是否为空（降级为占位符显示）。"""
        return False  # 动态项已在 _build... 中过滤

    def _show_popup(self):
        """按屏幕可用空间调整尺寸、定位并显示。"""
        max_items, above = self._fit_plan()
        self._resize_to_content(max_items)
        self._position_popup(above)
        if self.isVisible():
            self.hide()
        self.show()
        self.raise_()
        if self._dialog_parent:
            self._dialog_parent.installEventFilter(self)

    # 浮层总高度中除列表行以外的开销：头 42 + 底 46
    _FRAME_OVERHEAD = 88

    def _fit_plan(self) -> tuple[int, bool]:
        """计算可见行数与弹出方向（下方优先，放不下则翻到上方）。"""
        item_h = 38
        count = self._list.count()
        desired = max(1, min(count, 14))

        input_global = self._cmd_input.mapToGlobal(QPoint(0, 0))
        cursor_rect = self._cmd_input.cursorRect()
        anchor_y = input_global.y() + cursor_rect.bottom() + 2

        screen = QApplication.screenAt(input_global) or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        if avail is None:
            return desired, False

        needed = desired * item_h + self._FRAME_OVERHEAD
        below_space = avail.bottom() - anchor_y + 1
        above_space = input_global.y() - avail.top()

        if below_space >= needed:
            return desired, False
        if above_space >= needed:
            return desired, True

        # 两侧都放不下：选空间更大的一侧并压缩行数
        above = above_space > below_space
        space = max(below_space, above_space)
        max_items = max(1, (space - self._FRAME_OVERHEAD) // item_h)
        return min(desired, max_items), above

    def _resize_to_content(self, max_items: int = 14):
        item_h = 38
        count = self._list.count()
        n_visible = max(1, min(count, 14, max(1, max_items)))
        list_h = n_visible * item_h
        self.setFixedWidth(620)
        total_h = list_h + self._FRAME_OVERHEAD
        self.setFixedHeight(total_h)
        self._list.setFixedHeight(list_h)
        self.updateGeometry()

    def _position_popup(self, above: bool):
        """在输入框上方或下方定位，并钳制到屏幕可用区域。"""
        input_global = self._cmd_input.mapToGlobal(QPoint(0, 0))
        cursor_rect = self._cmd_input.cursorRect()
        cursor_right_x = input_global.x() + cursor_rect.right()
        popup_x = cursor_right_x - self.width()
        if popup_x < input_global.x():
            popup_x = input_global.x()

        if above:
            popup_y = input_global.y() - self.height() - 8
        else:
            popup_y = input_global.y() + cursor_rect.bottom() + 8

        screen = QApplication.screenAt(input_global) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            popup_x = max(avail.left(), min(popup_x, avail.right() - self.width() + 1))
            popup_y = max(avail.top(), min(popup_y, avail.bottom() - self.height() + 1))

        self.move(popup_x, popup_y)

    # ── 选择操作 ────────────────────────────────────────────

    def _select_row(self, row: int):
        """选中行并保证其滚动到可见区域（浮层被压缩时需要）。"""
        if self._list.count() == 0:
            return
        self._list.setCurrentRow(row)
        item = self._list.currentItem()
        if item is not None:
            self._list.scrollToItem(item, QAbstractItemView.EnsureVisible)

    def select_next(self):
        row = self._list.currentRow()
        nxt = row + 1 if row < self._list.count() - 1 else 0
        self._select_row(nxt)

    def select_prev(self):
        row = self._list.currentRow()
        prv = row - 1 if row > 0 else self._list.count() - 1
        self._select_row(prv)

    def get_selected_cmd(self) -> str:
        item = self._list.currentItem()
        return item.data(Qt.UserRole) if item else ""

    def apply_to_input(self, execute: bool = False):
        path = self.get_selected_cmd()
        if not path:
            return
        self._cmd_input.setText(path)
        self._cmd_input.setFocus()
        self.hide()
        if execute:
            self._cmd_input.returnPressed.emit()

    # ── 键盘事件 ────────────────────────────────────────────

    def eventFilter(self, obj, event):
        if (obj is self._dialog_parent
                and event.type() == QEvent.WindowDeactivate):
            if self.isVisible():
                self.hide()
            self._dialog_parent.removeEventFilter(self)
            return False

        if obj is self._list and event.type() == event.KeyPress:
            key = event.key()
            if key == Qt.Key_Up:
                self.select_prev()
                return True
            if key == Qt.Key_Down:
                self.select_next()
                return True
            if key in (Qt.Key_Tab, Qt.Key_Right):
                self.apply_to_input(execute=False)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self.apply_to_input(execute=True)
                return True
            if key == Qt.Key_Escape:
                self.hide()
                self._cmd_input.setFocus()
                return True
            if key == Qt.Key_Backspace:
                self.hide()
                self._cmd_input.setFocus()
                self._cmd_input.event(event)
                return True
        return super().eventFilter(obj, event)
