# -*- coding: utf-8 -*-
"""插件面板 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

from PyQt5.QtWidgets import QSplitter
from PyQt5.QtWidgets import QStackedWidget


class PluginPanelMixin:
    """插件注册面板的左/右/中三侧切换、关闭与卸载清理。"""

    def _toggle_plugin_registered_panel(self, plugin_id: str, side: str):
        """切换插件注册面板的显示/隐藏"""
        if side == "left":
            self._toggle_plugin_panel_in_stack(plugin_id, side, self._plugin_left_stack,
                                               self._plugin_left_panel_map, "left")
        elif side == "right":
            self._toggle_plugin_panel_in_stack(plugin_id, side, self._plugin_right_stack,
                                               self._plugin_right_panel_map, "right")
        elif side == "center":
            self._toggle_plugin_center_panel(plugin_id)

    def _toggle_plugin_panel_in_stack(self, plugin_id: str, side: str,
                                       stack: QStackedWidget, panel_map: dict, side_key: str):
        """在左侧或右侧 QStackedWidget 中切换插件面板"""
        current_active = self._plugin_active_panel.get(side_key)
        target_idx = panel_map.get(plugin_id)

        if target_idx is None:
            panels = self._plugin_manager.get_enabled_panels(side)
            panel_info = next((p for p in panels if p["plugin_id"] == plugin_id), None)
            if not panel_info or not panel_info.get("create_widget"):
                return
            try:
                widget = panel_info["create_widget"]()
            except Exception:
                import traceback
                traceback.print_exc()
                return
            _min_w = panel_info.get("min_width", 280)
            _max_w = panel_info.get("max_width")  # None = 无上限
            widget.setMinimumWidth(_min_w)
            if _max_w is not None:
                widget.setMaximumWidth(_max_w)
            target_idx = stack.addWidget(widget)
            panel_map[plugin_id] = target_idx
            for p in panels:
                if p["plugin_id"] == plugin_id:
                    p["widget"] = widget
                    break

        if current_active == plugin_id:
            self._close_plugin_panel(side_key, stack, panel_map)
            return

        if current_active:
            self._close_plugin_panel(side_key, stack, panel_map)

        if side_key == "right":
            self._close_existing_function_panels()

        self._plugin_active_panel[side_key] = plugin_id
        stack.setCurrentIndex(target_idx)
        if not stack.isVisible():
            stack.setVisible(True)
            hsplitter = self.findChildren(QSplitter)[0]
            if hsplitter:
                sizes = list(hsplitter.sizes())
                total_w = hsplitter.width()
                handle_w = hsplitter.handleWidth()

                # 修复：将 size=0 的隐藏面板恢复为其 minimumWidth，
                # 防止 setSizes 把 0 值写回 splitter 导致宽度被永久冻结
                for i, w in enumerate(sizes):
                    if w == 0:
                        widget = hsplitter.widget(i)
                        if widget:
                            sizes[i] = max(widget.minimumWidth(), 1)

                # 从面板配置读取宽度参数
                _panels = self._plugin_manager.get_enabled_panels(side)
                _pi = next((p for p in _panels if p["plugin_id"] == plugin_id), {})
                _min_w = _pi.get("min_width", 280)
                _max_w = _pi.get("max_width")  # None = 无上限
                _ratio = _pi.get("width_ratio")  # None = 不限比例

                # 按比例计算目标面板宽度（None 比例时跳过比例计算）
                num_handles = len(sizes) - 1
                if side_key == "left":
                    target_size = int(sum(sizes) * _ratio) if _ratio is not None else sum(sizes) - handle_w * num_handles
                    sizes[2] = max(_min_w, min(_max_w, target_size)) if _max_w is not None else max(_min_w, target_size)
                else:
                    target_size = int(sum(sizes) * _ratio) if _ratio is not None else sum(sizes) - handle_w * num_handles
                    sizes[9] = max(_min_w, min(_max_w, target_size)) if _max_w is not None else max(_min_w, target_size)

                hsplitter.setSizes(sizes)

                # 隐藏面板通过 stretchFactor=0 让 QSplitter 自动折叠，
                # 不依赖显式写入 0 宽度
                for i in (4, 5, 6, 7, 8):
                    w = hsplitter.widget(i)
                    if w and not w.isVisible():
                        hsplitter.setStretchFactor(i, 0)
                    elif w:
                        hsplitter.setStretchFactor(i, 1)

    def _toggle_plugin_center_panel(self, plugin_id: str):
        """切换中心区域插件面板"""
        existing = next((p for p in self._plugin_center_pages if p["plugin_id"] == plugin_id), None)
        current_idx = self.centre_stack.currentIndex()
        if existing:
            target_idx = existing["page_index"]
            if current_idx == target_idx:
                self.centre_stack.setCurrentIndex(0)
                return
            self.centre_stack.setCurrentIndex(target_idx)
        else:
            panels = self._plugin_manager.get_enabled_panels("center")
            panel_info = next((p for p in panels if p["plugin_id"] == plugin_id), None)
            if not panel_info or not panel_info.get("create_widget"):
                return
            try:
                widget = panel_info["create_widget"]()
            except Exception:
                import traceback
                traceback.print_exc()
                return
            page_idx = self.centre_stack.addWidget(widget)
            self._plugin_center_pages.append({
                "plugin_id": plugin_id, "page_index": page_idx, "widget": widget,
            })
            self.centre_stack.setCurrentIndex(page_idx)
            self._close_existing_function_panels()
            self._close_all_plugin_registered_panels()

    def _close_plugin_panel(self, side_key: str, stack: QStackedWidget, panel_map: dict):
        """关闭指定侧的插件面板"""
        stack.setCurrentIndex(0)
        stack.setVisible(False)
        active_pid = self._plugin_active_panel.get(side_key)
        if active_pid:
            btn_key = f"{active_pid}_{side_key}"
            if btn_key in self._plugin_panel_btns:
                self._plugin_panel_btns[btn_key].setChecked(False)
        self._plugin_active_panel[side_key] = None
        hsplitter = self.findChildren(QSplitter)[0]
        if side_key == "left":
            hsplitter.setStretchFactor(2, 0)
        else:
            hsplitter.setStretchFactor(9, 0)

    def _close_all_plugin_registered_panels(self):
        """关闭所有插件注册面板"""
        if hasattr(self, '_plugin_left_stack') and self._plugin_left_stack:
            self._close_plugin_panel("left", self._plugin_left_stack, self._plugin_left_panel_map)
        if hasattr(self, '_plugin_right_stack') and self._plugin_right_stack:
            self._close_plugin_panel("right", self._plugin_right_stack, self._plugin_right_panel_map)

    def _remove_plugin_panels(self, plugin_id: str):
        """移除指定插件的所有注册面板"""
        # 左侧
        if hasattr(self, '_plugin_left_panel_map') and plugin_id in self._plugin_left_panel_map:
            idx = self._plugin_left_panel_map.pop(plugin_id)
            if self._plugin_active_panel.get("left") == plugin_id:
                self._close_plugin_panel("left", self._plugin_left_stack, self._plugin_left_panel_map)
            widget = self._plugin_left_stack.widget(idx)
            if widget:
                self._plugin_left_stack.removeWidget(widget)
                widget.deleteLater()
        # 右侧
        if hasattr(self, '_plugin_right_panel_map') and plugin_id in self._plugin_right_panel_map:
            idx = self._plugin_right_panel_map.pop(plugin_id)
            if self._plugin_active_panel.get("right") == plugin_id:
                self._close_plugin_panel("right", self._plugin_right_stack, self._plugin_right_panel_map)
            widget = self._plugin_right_stack.widget(idx)
            if widget:
                self._plugin_right_stack.removeWidget(widget)
                widget.deleteLater()
        # 中心
        for p in self._plugin_center_pages[:]:
            if p["plugin_id"] == plugin_id:
                if self.centre_stack.currentIndex() == p["page_index"]:
                    self.centre_stack.setCurrentIndex(0)
                widget = p["widget"]
                self.centre_stack.removeWidget(widget)
                widget.deleteLater()
                self._plugin_center_pages.remove(p)
        # 面板按钮引用
        keys_to_remove = [k for k in self._plugin_panel_btns if k.startswith(f"{plugin_id}_")]
        for k in keys_to_remove:
            del self._plugin_panel_btns[k]
