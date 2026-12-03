# -*- coding: utf-8 -*-
"""SiUI 侧边栏桥 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

from siui.core import SiGlobal
from siui.templates.application.components.layer.layer_right_message_sidebar.layer_right_message_sidebar import LayerRightMessageSidebar


class SidebarBridgeMixin:
    """SiUI 右侧消息侧边栏的创建与几何更新。

本文件是本仓 siui 存量引用的隔离点：未来移除 siui 只改这一个文件，
不新增 siui 使用、不清理存量（决策见计划阶段 2）。"""

    def _ensure_right_message_sidebar(self):
        """按需创建 SiUI 右侧消息侧边栏，首次调用时初始化一次。"""
        if hasattr(self, '_layer_right_message_sidebar') and self._layer_right_message_sidebar is not None:
            return
        # 注册主窗口到 SiGlobal
        SiGlobal.siui.windows["MAIN_WINDOW"] = self
        # 以 ShadowContainer 的内容区为父（跳过阴影 margin），浮动于内容之上
        parent = self._shadow_container.get_content()
        sidebar = LayerRightMessageSidebar(parent)
        sidebar.setObjectName("rightMessageSidebar")
        # 透明背景（用 QSS 而非 WA_TranslucentBackground，避免阴影渲染不稳）
        sidebar.setStyleSheet("#rightMessageSidebar { background: transparent; }")
        # 隐藏 debug_label（默认填充白色矩形遮挡内容）
        sidebar.debug_label.hide()
        sidebar.lower()  # 初始置于底层，发送消息时 raise_
        self._layer_right_message_sidebar = sidebar
        # 初始定位（稍后在 resizeEvent 中持续更新）
        self._update_sidebar_geometry()

    def _update_sidebar_geometry(self):
        """更新右侧消息侧边栏的位置和尺寸。"""
        if not hasattr(self, '_layer_right_message_sidebar') or self._layer_right_message_sidebar is None:
            return
        parent = self._layer_right_message_sidebar.parent()
        if parent is None:
            return
        pw = parent.width()
        ph = parent.height()
        # 贴右边缘，距顶部 80px
        self._layer_right_message_sidebar.setMaximumHeight(ph)
        self._layer_right_message_sidebar.setGeometry(pw - 400, 80, 400, ph - 80)
