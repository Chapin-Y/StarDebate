# -*- coding: utf-8 -*-
"""面板切换 Mixin —— 从 glue.py 拆出的第一簇（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

from PyQt5.QtWidgets import QSplitter


class PanelToggleMixin:
    """面板显示/隐藏切换（项目树、结构树、赛程、资料稿库、扩展、插件、右侧五个功能面板）
与 centre_stack 翻页时的撤销栈协调。"""

    def _toggle_project_tree(self):
        """切换项目树面板"""
        self._project_tree_visible = not self._project_tree_visible
        hsplitter = self.findChildren(QSplitter)[0]
        left_vsplit = hsplitter.widget(0)
        if left_vsplit:
            tree_panel = left_vsplit.widget(0)
            if tree_panel:
                tree_panel.setVisible(self._project_tree_visible)
        self.btn_toggle_project_tree.setChecked(self._project_tree_visible)
        self._update_status(f"项目浏览器: {'显示' if self._project_tree_visible else '隐藏'}")

    def _toggle_structure_tree(self):
        """切换结构树面板"""
        visible = self._structure_mgr.toggle_visibility()
        self.btn_toggle_structure_tree.setChecked(visible)
        self._update_status(f"一辩稿结构树: {'显示' if visible else '隐藏'}")

    def _toggle_match_schedule(self):
        """切换赛程面板"""
        visible = self._tournament_mgr.toggle_visibility()
        if self._tournament_mgr.panel:
            self._tournament_mgr.panel.setVisible(visible)
        self.btn_toggle_match_schedule.setChecked(visible)
        self._update_status(f"赛程管理: {'显示' if visible else '隐藏'}")

    def _toggle_stdb_browser(self):
        """切换 .stardebate 模块浏览面板"""
        visible = not self._stdb_browser_visible
        self._stdb_browser_visible = visible
        if hasattr(self, '_stdb_module_panel') and self._stdb_module_panel:
            self._stdb_module_panel.setVisible(visible)
            if visible:
                self._stdb_module_panel.refresh_file_list()
        self.btn_toggle_stdb_browser.setChecked(visible)
        self._update_status(f".stardebate 模块浏览: {'显示' if visible else '隐藏'}")

    def _toggle_material_pool(self):
        """切换资料池面板"""
        self._material_pool_mgr.toggle_visibility()
        try:
            visible = bool(self._material_pool_mgr.visible)
        except Exception:
            visible = False
        if visible:
            self._set_runtime_page("资料池")
        else:
            self._set_runtime_page(
                self._CENTER_PAGE_NAMES.get(self.centre_stack.currentIndex(), "主界面")
            )

    def _toggle_extension_panel(self):
        """切换扩展包管理面板（centre_stack 页面）"""
        try:
            ext_mgr = getattr(self, '_ext_mgr', None)
            if ext_mgr is None:
                self._update_status("扩展包管理器未初始化")
                return
            # 确保面板已构建
            from workers.extensibility.extension_manager.panel_manager import ExtensionPanelManager
            if not hasattr(self, '_ext_panel_mgr') or self._ext_panel_mgr is None:
                self._ext_panel_mgr = ExtensionPanelManager(self)
                ext_page = self._ext_panel_mgr.build_page()
                self._ext_page_idx = self.centre_stack.addWidget(ext_page)

            # 切换显示
            current_idx = self.centre_stack.currentIndex()
            if current_idx == self._ext_page_idx:
                self.centre_stack.setCurrentIndex(0)
            else:
                self._ext_panel_mgr.refresh_list()
                self.centre_stack.setCurrentIndex(self._ext_page_idx)

            self._update_status("扩展包管理面板已打开")
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._update_status(f"打开扩展包管理失败: {e}")

    def _toggle_plugins_panel(self):
        """切换插件管理面板（与其他功能面板互斥）"""
        self._speech_writer_mgr.close_if_open()
        self._plugins_visible = not self._plugins_visible
        self._plugin_panel.setVisible(self._plugins_visible)
        self._nav_mgr.get_button("plugin_manager").setChecked(self._plugins_visible)

        if self._plugins_visible:
            self._ai_expand_mgr.close_if_open()
            self._notes_mgr.close_if_open()
            if self._train_mgr._visible:
                self._train_mgr._visible = False
                self._train_mgr._panel.setVisible(False)
                self._train_mgr._btn_toggle.setChecked(False)
            self._plugin_panel_mgr.refresh_list()
            self._close_all_plugin_registered_panels()
            self._set_runtime_page("插件管理")
            self._update_status("插件管理面板已打开")
        else:
            self._set_runtime_page(
                self._CENTER_PAGE_NAMES.get(self.centre_stack.currentIndex(), "主界面")
            )
            self._update_status("插件管理面板已关闭")

    def _toggle_speech_writer_panel(self):
        """切换 AI 写稿面板 → 委托至 SpeechWriterManager"""
        self._speech_writer_mgr.toggle_visibility()
        if self._speech_writer_mgr.is_visible():
            self._on_speech_writer_shown()

    def _toggle_ai_expand_panel(self):
        """切换 AI 扩写面板 → 委托至 AIExpandManager"""
        self._ai_expand_mgr.toggle_visibility()
        if self._ai_expand_mgr.is_visible():
            self._on_ai_expand_shown()

    def _toggle_notes_panel(self):
        """切换便签面板 → 委托至 NotesManager"""
        self._notes_mgr.toggle_visibility()
        if self._notes_mgr.is_visible():
            self._on_notes_shown()

    def _toggle_training_panel(self):
        """切换模拟训练面板 → 委托至 TrainingManager"""
        self._train_mgr.toggle_visibility()
        if self._train_mgr.is_visible():
            self._on_training_shown()

    # centre_stack 各索引对应的页面名（供运行时状态快照 page 字段使用）
    _CENTER_PAGE_NAMES = {
        0: "欢迎页", 1: "辩论详情", 2: "一辩稿编辑", 3: "AI分析",
        4: "资料稿库", 5: "资料稿预览", 6: "模拟质询",
        7: "模拟接质", 8: "辩论框架", 9: "立论驳论",
    }

    def _set_runtime_page(self, page: str):
        """更新运行时快照中的当前页面类别（失败静默）。"""
        try:
            lc = getattr(self, "_log_client", None)
            if lc is not None:
                lc.set_runtime_context(page=page)
        except Exception:
            pass

    def _on_center_page_changed(self, index: int):
        """centre_stack 页面切换时，通知 UndoCoordinator 切换活跃面板，
        并更新运行时状态快照的页面类别。

        Page 映射：
          0: 欢迎页      → None
          1: 辩论详情    → None
          2: 一辩稿编辑  → "speech_editor"
          3: AI 分析      → None（只读展示）
          4,5: 资料稿    → None（暂不支持）
          6: 模拟质询    → None（暂不支持）
          7: 模拟接质    → None（暂不支持）
          8: 辩论框架    → "framework"
          9: 立论驳论    → "exercise_editor"
        """
        mapping = {
            0: None, 1: None, 2: "speech_editor",
            3: None, 4: None, 5: None,
            6: None, 7: None, 8: "framework",
            9: "exercise_editor",
        }
        # 扩展包管理页面（动态索引，用 getattr 安全获取）
        ext_idx = getattr(self, '_ext_page_idx', -1)
        if ext_idx >= 0:
            mapping[ext_idx] = None
        panel_id = mapping.get(index, None)
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel(panel_id)

        # 同步运行时快照页面类别
        if ext_idx >= 0 and index == ext_idx:
            page_name = "扩展包管理"
        elif index in self._CENTER_PAGE_NAMES:
            page_name = self._CENTER_PAGE_NAMES[index]
        elif index > 9:
            page_name = "插件面板"
        else:
            page_name = "其他页面"
        self._set_runtime_page(page_name)

    def _on_speech_writer_shown(self):
        """AI 写稿面板显示时调用。"""
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel("speech_writer")
        self._set_runtime_page("AI写稿")

    def _on_ai_expand_shown(self):
        """AI 扩写面板显示时调用。"""
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel("ai_expand")
        self._set_runtime_page("AI扩写")

    def _on_notes_shown(self):
        """便签面板显示时调用。"""
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel("notes")
        self._set_runtime_page("便签")

    def _on_training_shown(self):
        """模拟训练面板显示时调用。"""
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel("training")
        self._set_runtime_page("模拟训练")

    def _on_material_pool_shown(self):
        """资料池面板显示时调用。"""
        from components.undo.undo_coordinator import UndoCoordinator
        UndoCoordinator.instance().set_active_panel("material_pool")
        self._set_runtime_page("资料池")

    def _close_existing_function_panels(self):
        """关闭所有右侧功能面板"""
        self._speech_writer_mgr.close_if_open()
        self._ai_expand_mgr.close_if_open()
        self._notes_mgr.close_if_open()
        if self._train_mgr._visible:
            self._train_mgr._visible = False
            self._train_mgr._panel.setVisible(False)
            self._train_mgr._btn_toggle.setChecked(False)
        if self._plugins_visible:
            self._plugins_visible = False
            self._plugin_panel.setVisible(False)
            self._nav_mgr.get_button("plugin_manager").setChecked(False)
