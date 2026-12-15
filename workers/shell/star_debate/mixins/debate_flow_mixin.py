# -*- coding: utf-8 -*-
"""赛事流程 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

import os
import json
from workers.debate.tournament import COMPETITION_PRESETS
from workers.ai.framework import FRAMEWORK_NODE_TYPES


def _win_alive(win) -> bool:
    """窗口对象是否仍存活（底层 C++ 对象未销毁）。"""
    if win is None:
        return False
    try:
        from PyQt5 import sip
        return not sip.isdeleted(win)
    except Exception:
        return True


class DebateFlowMixin:
    """赛事流程编排：新建辩论、赛制指定、框架生成、详情展示、
一辩稿生成/扩写入口、.stardebate 导入导出。"""

    def _on_new_debate(self):
        """打开新建辩论窗口（单例；项目上下文变化时关闭旧窗口重建）"""
        project_path = self._project_explorer.get_current_project_path()
        if not project_path:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(self, "提示", "请先打开或创建一个项目")
            return
        existing = getattr(self, "new_debate_win", None)
        if _win_alive(existing):
            same_ctx = getattr(existing, "project_path", None) == project_path
            if same_ctx and (existing.isVisible() or existing.isMinimized()):
                if existing.isMinimized():
                    existing.showNormal()
                existing.show()
                existing.raise_()
                existing.activateWindow()
                self._update_status("新建辩论窗口已前置")
                return
            try:
                existing.close()
            except Exception:
                pass
            if getattr(self, "new_debate_win", None) is existing:
                self.new_debate_win = None
        from workers.debate.new_debate import NewDebateWindow
        win = NewDebateWindow(self, project_path,
                              self._tournament_mgr.competition_formats,
                              COMPETITION_PRESETS)
        self.new_debate_win = win
        win.closed.connect(lambda w=win: self._on_new_debate_closed(w))
        win.show()
        self._update_status("新建辩论窗口已打开")

    def _on_new_debate_closed(self, win):
        """新建辩论窗口关闭：清除引用，下次打开重建全新窗口。"""
        if getattr(self, "new_debate_win", None) is win:
            self.new_debate_win = None

    def _on_assign_format_from_detail(self):
        """从详情页打开赛制面板并切换到指定赛制页"""
        if not self.current_debate_path:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(self, "提示", "请先在左侧项目树中打开一个辩论文件。")
            return
        self._tournament_mgr.set_visible(True)
        self._tournament_mgr.switch_to_assign_page()

    def _on_framework(self):
        """打开框架页面 → 委托至 FrameworkManager"""
        self._framework_mgr.open_framework()

    def _display_debate(self, file_path: str, data: dict):
        """在主界面展示辩论详情"""
        self.lbl_debate_file.setText(f"📄 {file_path}")
        self.lbl_pro.setText(data.get("pro", "—"))
        self.lbl_pro_args.setText(data.get("pro_args", "—"))
        self.lbl_con.setText(data.get("con", "—"))
        self.lbl_con_args.setText(data.get("con_args", "—"))

        format_data = data.get("format")
        if format_data and isinstance(format_data, dict):
            fmt_name = format_data.get("name", "未知赛制")
            team_size = format_data.get("team_size", 0)
            pos_count = len(format_data.get("positions", []))
            self.lbl_format_info.setText(f"🏆 赛制: {fmt_name}（{pos_count}辩位，{team_size}人/方）")
            self.lbl_format_info.setVisible(True)
        else:
            self.lbl_format_info.setVisible(False)

        self.centre_stack.setCurrentIndex(1)

        if hasattr(self, '_tournament_mgr') and self._tournament_mgr:
            self._tournament_mgr.refresh_assign_section()

    def _derive_debate_path(self, speech_file: str, suffix: str | None = None):
        """从任意附属文件反推真实辩论主文件并缓存。

        统一走 ``project_files.resolve_debate_root``：即使传入的是附属文件，
        也不会再把附属文件自身当作主文件（历史双重后缀问题的根因）。
        """
        from workers.platform.common.project_files import derive_debate_root

        root, _changed = derive_debate_root(speech_file)
        if not root:
            return
        self.current_debate_path = root
        try:
            lc = getattr(self, "_log_client", None)
            if lc is not None:
                lc.set_runtime_context(debate=os.path.basename(root))
        except Exception:
            pass
        if os.path.isfile(root):
            try:
                with open(root, "r", encoding="utf-8") as f:
                    self.current_debate_data = json.load(f)
            except (json.JSONDecodeError, OSError):
                self.current_debate_data = None
        else:
            self.current_debate_data = None

    def _format_framework_for_ai(self) -> str:
        """将框架节点数据格式化为 AI 可读的文本"""
        if not self._framework_mgr.data:
            return "（无框架内容）"
        groups = {}
        for nd in self._framework_mgr.data:
            ntype = nd.get("node_type", "unknown")
            text = nd.get("text", "").strip()
            if not text:
                continue
            type_label = FRAMEWORK_NODE_TYPES.get(ntype, ("节点", "#888"))[0]
            if type_label not in groups:
                groups[type_label] = []
            groups[type_label].append(text)
        lines = []
        order = ["立场", "定义", "判准", "论点", "论据", "价值"]
        for label in order:
            if label in groups:
                lines.append("## {}".format(label))
                for i, text in enumerate(groups[label], 1):
                    lines.append("{}. {}".format(i, text))
                lines.append("")
        return "\n".join(lines) if lines else "（无框架内容）"

    def _on_speech_writer_generate(self, side: str):
        """触发 AI 写稿 → 委托"""
        self._speech_writer_mgr.generate(side)

    def _on_ai_expand_request(self, edit, side: str, selected_text: str):
        """AI扩写请求入口 → 委托"""
        self._ai_expand_mgr.request_expand(edit, side, selected_text)

    def _on_accept_examination(self):
        """已模块化 → 委托"""
        self._accept_mgr.open_page()

    def _on_ai_framework(self):
        """触发 AI 框架生成 → 委托"""
        self._framework_mgr.start_ai_framework()

    def _on_export_stardebate(self):
        """导出 .stardebate 文件（单例；辩论上下文变化时关闭旧窗口重建）"""
        if not self.current_debate_data:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(self, "提示", "请先在项目树中打开一个辩论文件。")
            return
        current_debate = getattr(self, "current_debate_path", None)
        existing = getattr(self, "_stardebate_export_win", None)
        if _win_alive(existing):
            same_ctx = getattr(existing, "_opened_debate_path", None) == current_debate
            if same_ctx and (existing.isVisible() or existing.isMinimized()):
                if existing.isMinimized():
                    existing.showNormal()
                existing.show()
                existing.raise_()
                existing.activateWindow()
                self._update_status(".stardebate 导出窗口已前置")
                return
            try:
                existing.close()
            except Exception:
                pass
            if getattr(self, "_stardebate_export_win", None) is existing:
                self._stardebate_export_win = None
        from workers.authoring.stardebate_format import StardebateExportDialog
        win = StardebateExportDialog(self)
        self._stardebate_export_win = win
        win.closed.connect(lambda w=win: self._on_stardebate_export_closed(w))
        win.show()
        self._update_status(".stardebate 导出窗口已打开")

    def _on_stardebate_export_closed(self, win):
        """导出窗口关闭：清除引用，下次打开重建全新窗口。"""
        if getattr(self, "_stardebate_export_win", None) is win:
            self._stardebate_export_win = None

    def _on_import_stardebate(self):
        """导入 .stardebate 文件 → 使用编辑器管理器打开"""
        from PyQt5.QtWidgets import QFileDialog, QInputDialog, QLineEdit
        from components.dialogs.popup_dialog import CustomDialog

        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择 .stardebate 文件", "",
            "StarDebate 文件 (*.stardebate);;所有文件 (*.*)"
        )
        if not file_path:
            return

        if not hasattr(self, '_stdb_editor_mgr') or not self._stdb_editor_mgr:
            CustomDialog.error(self, "错误", "编辑器管理器未初始化。")
            return

        # 尝试无密码打开
        result = self._stdb_editor_mgr.open_file(file_path)

        if not result["success"] and result["error"] == "PASSWORD_REQUIRED":
            # 需要密码
            for attempt in range(5):
                password, ok = QInputDialog.getText(
                    self, "文件已加密",
                    f"此 .stardebate 文件受密码保护。\n请输入密码 (剩余 {5 - attempt} 次):",
                    QLineEdit.Password
                )
                if not ok:
                    self._update_status("已取消 .stardebate 导入")
                    return

                result = self._stdb_editor_mgr.open_file(file_path, password=password)
                if result["success"]:
                    break
                else:
                    CustomDialog.warning(self, "密码错误",
                        f"密码不正确。\n剩余尝试次数: {4 - attempt}")
            else:
                CustomDialog.error(self, "导入失败", "密码尝试次数已用完。")
                return

        if result["success"]:
            # 打开模块浏览面板
            if not self._stdb_browser_visible:
                self._toggle_stdb_browser()
            if hasattr(self, '_stdb_module_panel') and self._stdb_module_panel:
                self._stdb_module_panel.show_file(file_path)
            self._update_status(f"已导入 .stardebate: {os.path.basename(file_path)}")
        else:
            CustomDialog.error(self, "导入失败", result.get("error", "未知错误"))

    def _on_edit_stardebate(self):
        """编辑 .stardebate 文件 — 直接打开文件进行编辑（文件菜单入口）"""
        from PyQt5.QtWidgets import QFileDialog, QInputDialog, QLineEdit
        from components.dialogs.popup_dialog import CustomDialog

        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择 .stardebate 文件", "",
            "StarDebate 文件 (*.stardebate);;所有文件 (*.*)"
        )
        if not file_path:
            return

        if not hasattr(self, '_stdb_editor_mgr') or not self._stdb_editor_mgr:
            CustomDialog.error(self, "错误", "编辑器管理器未初始化。")
            return

        # 如果文件已在内存中，直接显示
        if file_path in self._stdb_editor_mgr.open_files:
            self._stdb_editor_mgr._active_file = file_path
            if not self._stdb_browser_visible:
                self._toggle_stdb_browser()
            if hasattr(self, '_stdb_module_panel') and self._stdb_module_panel:
                self._stdb_module_panel.show_file(file_path)
            self._update_status(f"已选择: {os.path.basename(file_path)}")
            return

        # 尝试无密码打开
        result = self._stdb_editor_mgr.open_file(file_path)

        if not result["success"] and result["error"] == "PASSWORD_REQUIRED":
            for attempt in range(5):
                password, ok = QInputDialog.getText(
                    self, "文件已加密",
                    f"此 .stardebate 文件受密码保护。\n请输入密码 (剩余 {5 - attempt} 次):",
                    QLineEdit.Password
                )
                if not ok:
                    return
                result = self._stdb_editor_mgr.open_file(file_path, password=password)
                if result["success"]:
                    break
            else:
                CustomDialog.error(self, "打开失败", "密码尝试次数已用完。")
                return

        if result["success"]:
            if not self._stdb_browser_visible:
                self._toggle_stdb_browser()
            if hasattr(self, '_stdb_module_panel') and self._stdb_module_panel:
                self._stdb_module_panel.show_file(file_path)
            self._update_status(f"已打开 .stardebate: {os.path.basename(file_path)}")
        else:
            CustomDialog.error(self, "打开失败", result.get("error", "未知错误"))
