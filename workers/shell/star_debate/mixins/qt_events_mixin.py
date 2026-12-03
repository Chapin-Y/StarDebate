# -*- coding: utf-8 -*-
"""Qt 事件 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

import sys
import ctypes
from PyQt5.QtCore import QTimer
from PyQt5.QtCore import QEvent


class QtEventsMixin:
    """Qt 事件处理（resize/change/close/native/eventFilter）与状态栏、
项目路径/树的桥接方法。"""

    def eventFilter(self, obj, event):
        """事件过滤器：监听各面板卡片区域尺寸变化"""
        if event.type() == QEvent.KeyPress:
            if self._tournament_mgr.handle_key_press(obj, event.key()):
                return True
        if event.type() == QEvent.Resize:
            if obj is self._ref_doc_mgr.ref_cards_scroll:
                if self.centre_stack.currentIndex() == 5 and self._ref_doc_mgr.ref_cards:
                    mgr = self._ref_doc_mgr
                    if mgr._refcards_reflow_timer is None:
                        mgr._refcards_reflow_timer = QTimer(mgr._mw)
                        mgr._refcards_reflow_timer.setSingleShot(True)
                        mgr._refcards_reflow_timer.timeout.connect(mgr._arrange_cards_in_grid)
                    mgr._refcards_reflow_timer.start(80)
            elif self._cross_mgr.cards_scroll is not None and obj is self._cross_mgr.cards_scroll:
                self._cross_mgr.handle_event_filter(obj, event)
            elif obj is self._speech_writer_cards_scroll:
                self._speech_writer_mgr.handle_scroll_resize()
            elif obj is self._ai_expand_cards_scroll:
                self._ai_expand_mgr.handle_scroll_resize()
            elif obj is self._notes_mgr.cards_scroll:
                self._notes_mgr.handle_scroll_resize()
        if self._notes_mgr.handle_event_filter(obj, event):
            return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_sidebar_geometry()

    def changeEvent(self, event):
        """窗口状态变化时刷新标题栏最大化按钮 + 切换阴影/圆角"""
        if event.type() == QEvent.WindowStateChange:
            if hasattr(self, '_title_bar') and self._title_bar is not None:
                self._title_bar.update_max_btn()
            if hasattr(self, '_shadow_container'):
                self._shadow_container.set_maximized(self.isMaximized())
        super().changeEvent(event)

    def closeEvent(self, event):
        """窗口关闭时保存 .stardebate 文件 + 插件状态 + 扩展包状态 + 写出关闭日志 + 通知崩溃监控进程退出 + 恢复 stderr"""
        # ── 保存扩展包状态 ──────────────────────────────────────
        try:
            if hasattr(self, '_ext_mgr') and self._ext_mgr:
                from workers.extensibility.extension_manager import get_manager
                ext_mgr = get_manager()
                if ext_mgr:
                    ext_mgr.shutdown()
        except Exception:
            pass

        # ── 自动保存所有打开的 .stardebate 文件（无条件保存，避免编辑丢失）──
        try:
            if hasattr(self, '_stdb_editor_mgr') and self._stdb_editor_mgr:
                open_count = len(self._stdb_editor_mgr.open_files)
                if open_count > 0:
                    self._stdb_editor_mgr.save_all()
        except Exception:
            pass

        try:
            self._plugin_manager.shutdown()
        except Exception:
            pass
        # 后台日志：记录关闭
        try:
            if hasattr(self, '_bg_log_mgr') and self._bg_log_mgr is not None:
                self._bg_log_mgr.info("═══ StarDebate 关闭 ═══")
        except Exception:
            pass
        # 恢复原始 stderr
        try:
            if hasattr(self, '_stderr_redirector') and self._stderr_redirector is not None:
                self._stderr_redirector.uninstall()
        except Exception:
            pass
        # 通知崩溃监控进程正常退出
        try:
            if hasattr(self, '_crash_monitor_event') and self._crash_monitor_event is not None:
                self._crash_monitor_event.set()
            if hasattr(self, '_crash_monitor_process') and self._crash_monitor_process is not None:
                self._crash_monitor_process.join(timeout=3)
                if self._crash_monitor_process.is_alive():
                    self._crash_monitor_process.terminate()
        except Exception:
            pass
        super().closeEvent(event)

    def nativeEvent(self, event_type, message):
        """Windows: 处理无边框窗口的边缘拖拽缩放"""
        if sys.platform != 'win32':
            return False, 0
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0084:  # WM_NCHITTEST
                x = msg.lParam & 0xFFFF
                y = (msg.lParam >> 16) & 0xFFFF
                g = self.geometry()
                border = 6
                left = x < g.left() + border
                right = x > g.right() - border
                top = y < g.top() + border
                bottom = y > g.bottom() - border
                if top and left:
                    return True, 13   # HTTOPLEFT
                if top and right:
                    return True, 14   # HTTOPRIGHT
                if bottom and left:
                    return True, 16   # HTBOTTOMLEFT
                if bottom and right:
                    return True, 17   # HTBOTTOMRIGHT
                if left:
                    return True, 10   # HTLEFT
                if right:
                    return True, 11   # HTRIGHT
                if top:
                    return True, 12   # HTTOP
                if bottom:
                    return True, 15   # HTBOTTOM
            return False, 0
        except Exception:
            return False, 0

    def _update_status(self, msg: str):
        """更新状态栏消息"""
        if hasattr(self, 'status_label') and self.status_label is not None:
            self.status_label.setText(msg)

    def _update_exercise_word_count_from_editor(self):
        """已废弃"""
        pass

    def _get_current_project_path(self):
        """供外部 manager 回调，获取当前项目路径"""
        return self._project_explorer.get_current_project_path()

    def _build_tree_from_path(self, root_path: str):
        """供外部 manager 回调，重建项目树"""
        self._project_explorer.build_tree_from_path(root_path)
