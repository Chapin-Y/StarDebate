"""单行省略标签：超宽时末尾省略号，完整文本挂 tooltip（不做硬裁切）。

为什么单独抽出来
    历史上 stardebate_export_dialog / export_preview_dialog / log_detail_widget
    各写了一份等价的私有 _ElidedLabel。新代码统一用这一份；存量私有副本
    不强制迁移（改动面大于收益），但不要再复制第五份。

用法::

    label = ElidedLabel()
    label.setFullText("很长的文件名 …")
"""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel


class ElidedLabel(QLabel):
    """单行标签：超宽时 ElideRight，并始终把全文放进 tooltip。"""

    def __init__(self, parent=None, object_name: str = ""):
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self._full = ""
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(False)

    def setFullText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._relayout()

    def fullText(self) -> str:
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self):
        avail = self.width()
        if avail <= 0:
            self.setText(self._full)
            return
        text = self.fontMetrics().elidedText(self._full, Qt.ElideRight, avail)
        if self.text() != text:
            self.setText(text)
