# -*- coding: utf-8 -*-
"""项目浏览器第 1 列（状态列）的自绘委托。

为什么需要它：``QTreeWidget`` 只有单列文本 + 整列对齐，做不出「胶囊徽标 / ✓ / 未生成」
三者共存且右对齐的效果（见设计稿第 1 节）。这里只接管第 1 列的 ``paint``，
第 0 列完全交回 ``QStyledItemDelegate``，避免影响图标与省略号行为。

注意（踩过的坑）：``paintEvent`` 里抛异常会让进程静默退出、无 traceback。
本文件所有绘制都包在 try/except 里，异常时退回 ``super().paint()`` 并打一条监视日志。
"""

from __future__ import annotations

import sys
from datetime import datetime

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QStyle, QStyledItemDelegate

from components.resources.icon_loader import load_common_icon
from components.theme.theme_colors import tc

#: 第 1 列承载的状态种类
STATUS_NONE = ""
STATUS_BADGE = "badge"      # 完成度胶囊：6/9
STATUS_CHECK = "check"      # 已生成
STATUS_TODO = "todo"        # 未生成
STATUS_TEXT = "text"        # 根节点统计等纯文字

#: 自定义数据角色（第 0 列专用，避免与 Qt.UserRole 的路径冲突）
ROLE_KIND = Qt.UserRole + 1
ROLE_STATUS_KIND = Qt.UserRole + 3
ROLE_STATUS_TEXT = Qt.UserRole + 4

BADGE_W = 30
BADGE_H = 16


def _monitor(message: str) -> None:
    try:
        now = datetime.now()
        ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
        sys.stderr.write(f"[{ts}] [WARN] [TREE] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


def status_font() -> QFont:
    """状态列字体：9pt（设计稿 12px）。"""
    font = QFont()
    font.setPointSize(9)
    return font


class StatusDelegate(QStyledItemDelegate):
    """只画第 1 列的状态；第 0 列原样交回基类。"""

    def paint(self, painter: QPainter, option, index):
        if index.column() != 1:
            super().paint(painter, option, index)
            return
        try:
            self._paint_status(painter, option, index)
        except Exception as exc:  # 绝不让绘制异常杀掉进程
            _monitor(f"状态列绘制失败: {exc!r}")
            try:
                super().paint(painter, option, index)
            except Exception:
                pass

    # ---- 具体绘制 ----

    def _paint_status(self, painter: QPainter, option, index):
        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        if selected:
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.fillRect(rect, QColor(tc("selected_bg")))
            painter.restore()

        kind = index.data(ROLE_STATUS_KIND) or STATUS_NONE
        if kind not in (STATUS_BADGE, STATUS_CHECK, STATUS_TODO, STATUS_TEXT):
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        if kind == STATUS_BADGE:
            self._draw_badge(painter, rect, str(index.data(ROLE_STATUS_TEXT) or ""))
        elif kind == STATUS_CHECK:
            self._draw_check(painter, rect)
        elif kind == STATUS_TODO:
            self._draw_text(painter, rect, str(index.data(ROLE_STATUS_TEXT) or "未生成"),
                            QColor(tc("subtext")))
        else:
            self._draw_text(painter, rect, str(index.data(ROLE_STATUS_TEXT) or ""),
                            QColor(tc("subtext")))

        painter.restore()

    @staticmethod
    def _draw_badge(painter: QPainter, rect, text: str):
        """完成度胶囊：30×16，圆角 6，accent_blue 描边 + 同色文字。"""
        if not text:
            return
        box = QRectF(
            rect.right() - 8 - BADGE_W,
            rect.center().y() - BADGE_H / 2 + 0.5,
            BADGE_W,
            BADGE_H,
        )
        colour = QColor(tc("accent_blue"))
        painter.setPen(QPen(colour, 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(colour)
        painter.setFont(status_font())
        painter.drawText(box, Qt.AlignCenter, text)

    @staticmethod
    def _draw_check(painter: QPainter, rect):
        """已生成：14×14 对勾图标，右对齐。"""
        icon = load_common_icon("check.svg")
        if icon is None:
            return
        size = 14
        x = rect.right() - 8 - size
        y = rect.center().y() - size // 2
        icon.paint(painter, x, y, size, size)

    @staticmethod
    def _draw_text(painter: QPainter, rect, text: str, colour: QColor):
        if not text:
            return
        painter.setPen(colour)
        painter.setFont(status_font())
        area = rect.adjusted(4, 0, -8, 0)
        painter.drawText(area, Qt.AlignRight | Qt.AlignVCenter, text)

    def sizeHint(self, option, index):
        # 列宽由 ProjectExplorerManager._fit_status_column() 按实测字体设定，
        # 这里不再写死尺寸（Fixed 模式下本方法不参与布局，保留仅为兼容）。
        return super().sizeHint(option, index)
