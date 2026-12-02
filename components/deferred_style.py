"""延迟样式应用器 — 隐藏面板首次显示时才应用其专属 QSS。

启动优化：38 个 QSS 模板中约 28 个作用于初始隐藏的面板/弹窗。
主窗口一次性 setStyleSheet 全部模板会触发 1394 个控件的样式重算（~3s）。
本组件让主窗口启动时只应用首屏模板，其余模板在对应控件首次变为可见时
按子树 setStyleSheet（重算范围从全窗口缩小到该面板）。

用法：
    applier = DeferredStyleApplier(main_window)
    applier.register("panelObjectName", rendered_qss)
    applier.install()
"""
from PyQt5.QtCore import QObject, QEvent
from PyQt5.QtWidgets import QApplication, QWidget


class DeferredStyleApplier(QObject):
    """监听 Show 事件，对首次显示的面板应用延迟 QSS。"""

    def __init__(self, main_window):
        super().__init__()
        self._mw = main_window
        self._rules = {}            # objectName -> qss
        self._applied_widgets = []  # [(widget, objectName)] 已应用样式的控件
        self._installed = False

    def register(self, object_name: str, qss: str):
        """注册一个延迟样式规则。object_name 为控件的 objectName（不带 #）。"""
        if object_name and qss:
            self._rules[object_name] = qss

    def install(self):
        if self._installed:
            return
        app = QApplication.instance()
        if app is None:
            return
        app.installEventFilter(self)
        self._installed = True

    def uninstall(self):
        if not self._installed:
            return
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._installed = False

    def _apply_to(self, widget, obj_name: str):
        qss = self._rules.get(obj_name)
        if qss and hasattr(widget, "setStyleSheet"):
            widget.setStyleSheet(qss)
            self._applied_widgets.append((widget, obj_name))

    def refresh_applied(self):
        """主题热切换后，用新 QSS 刷新所有已应用过样式的控件。"""
        for widget, obj_name in list(self._applied_widgets):
            qss = self._rules.get(obj_name)
            if qss:
                try:
                    widget.setStyleSheet(qss)
                except RuntimeError:
                    pass  # 控件已被销毁
        self._applied_widgets = [
            (w, n) for w, n in self._applied_widgets
            if not self._is_deleted(w)
        ]

    @staticmethod
    def _is_deleted(widget) -> bool:
        try:
            widget.objectName()
            return False
        except RuntimeError:
            return True

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show:
            try:
                obj_name = obj.objectName() if hasattr(obj, "objectName") else ""
                if obj_name in self._rules:
                    # 仅对该 objectName 的首个 Show 应用（避免重复）
                    already = any(n == obj_name for _, n in self._applied_widgets)
                    if not already and isinstance(obj, QWidget):
                        self._apply_to(obj, obj_name)
            except Exception:
                pass
        return super().eventFilter(obj, event)
