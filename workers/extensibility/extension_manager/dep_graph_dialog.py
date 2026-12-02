"""StarDebate ★ 依赖导图弹窗
============================================================================
禁用扩展引发级联关闭时展示依赖关系（QGraphicsView 思维导图）：
  - 根节点（被禁用者）在最左，依赖者向右逐层展开
  - 支持滚轮缩放（Ctrl 无需）、拖拽平移
  - 颜色全部取自当前主题，禁止硬编码
============================================================================
"""
import math

from PyQt5.QtWidgets import (
    QDialog, QFrame, QVBoxLayout, QHBoxLayout, QGraphicsView, QGraphicsScene,
    QGraphicsItem, QPushButton, QLabel, QWidget,
)
from PyQt5.QtCore import Qt, QRectF, QPointF
from PyQt5.QtGui import (
    QPainter, QPainterPath, QPen, QBrush, QColor, QFont, QFontMetrics,
    QPolygonF,
)

from components.theme.theme_colors import tc
from components.widgets.title_bar import TitleBar

NODE_W, NODE_H = 156, 48
COL_GAP, ROW_GAP = 216, 76


class _NodeItem(QGraphicsItem):
    """依赖图节点：圆角矩形 + 居中文本。"""

    def __init__(self, text: str, is_root: bool = False):
        super().__init__()
        self._text = text
        self._is_root = is_root
        self.setZValue(2)
        self.setToolTip(text)

    def boundingRect(self):
        return QRectF(-NODE_W / 2, -NODE_H / 2, NODE_W, NODE_H)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.boundingRect().adjusted(1.5, 1.5, -1.5, -1.5)

        border = QColor(tc("accent_red") if self._is_root else tc("border"))
        painter.setPen(QPen(border, 1.6 if self._is_root else 1.2))
        painter.setBrush(QBrush(QColor(tc("surface"))))
        painter.drawRoundedRect(rect, 9, 9)

        font = QFont()
        font.setPointSize(9)
        font.setBold(self._is_root)
        painter.setFont(font)
        painter.setPen(QPen(QColor(tc("text"))))
        fm = painter.fontMetrics()
        text = fm.elidedText(self._text, Qt.ElideRight, int(NODE_W - 22))
        painter.drawText(rect, Qt.AlignCenter, text)


class _EdgeItem(QGraphicsItem):
    """依赖边：三次贝塞尔曲线 + 末端箭头。"""

    def __init__(self, start: QPointF, end: QPointF):
        super().__init__()
        self._start = start
        self._end = end
        self.setZValue(1)

    def boundingRect(self):
        return QRectF(self._start, self._end).normalized().adjusted(-12, -12, 12, 12)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        dx = max(36.0, abs(self._end.x() - self._start.x()) * 0.45)
        path = QPainterPath(self._start)
        path.cubicTo(
            self._start + QPointF(dx, 0),
            self._end - QPointF(dx, 0),
            self._end,
        )
        color = QColor(tc("divider"))
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # 箭头（指向右下方/右上方均可，按末端切线近似）
        angle = math.atan2(self._end.y() - self._start.y(), 0.001)
        size = 7.0
        p1 = self._end
        p2 = p1 + QPointF(-size * math.cos(angle - 0.45), -size * math.sin(angle - 0.45))
        p3 = p1 + QPointF(-size * math.cos(angle + 0.45), -size * math.sin(angle + 0.45))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawPolygon(QPolygonF([p1, p2, p3]))


class _GraphView(QGraphicsView):
    """支持滚轮缩放与拖拽平移的只读视图。"""

    MIN_SCALE, MAX_SCALE = 0.45, 2.2

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setObjectName("depGraphView")
        self.setStyleSheet(
            f"#depGraphView {{ background: {tc('base')};"
            f" border: 1px solid {tc('border')}; border-radius: 8px; }}"
        )
        self._scale = 1.0

    def wheelEvent(self, event):
        factor = 1.12 if event.angleDelta().y() > 0 else 1 / 1.12
        new_scale = self._scale * factor
        if new_scale < self.MIN_SCALE or new_scale > self.MAX_SCALE:
            return
        self._scale = new_scale
        self.scale(factor, factor)


class DepGraphDialog(QDialog):
    """级联禁用确认弹窗。

    Args:
        levels: [[id, ...], ...]，第 0 层为被禁用的根节点
        edges: [(parent_id, child_id), ...]
        labels: {id: 显示名}
        root_id: 被禁用的扩展 id
    """

    def __init__(self, parent, levels, edges, labels, root_id):
        super().__init__(parent)
        self.setWindowTitle("关闭扩展包")
        self.setObjectName("depGraphDialog")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.resize(780, 560)
        self.closed_ids = []

        self._build_ui(levels, edges, labels, root_id)
        self._apply_style()
        self._center_on_parent()

    def _center_on_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        geo = parent.window().geometry()
        self.move(geo.center().x() - self.width() // 2,
                  geo.center().y() - self.height() // 2)

    # ── UI ───────────────────────────────────────────────

    def _build_ui(self, levels, edges, labels, root_id):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._container = QFrame(self)
        self._container.setObjectName("depGraphContainer")
        outer.addWidget(self._container)

        shell = QVBoxLayout(self._container)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # ── 自定义标题栏 ──
        self._title_bar = TitleBar(self._container, compact=True)
        self._title_bar.setStyleSheet(
            "#titleBar {"
            f"  background-color: {tc('surface')};"
            "  border-top-left-radius: 10px;"
            "  border-top-right-radius: 10px;"
            "}"
            f"#titleIcon {{ color: {tc('text')};"
            " background-color: transparent; }"
        )
        title_text = QLabel("关闭扩展包", self._title_bar)
        title_text.setStyleSheet(
            f"color: {tc('text')}; background-color: transparent;"
            " font-size: 10pt; font-weight: 600;")
        self._title_bar.get_menu_section().addWidget(title_text)
        shell.addWidget(self._title_bar)

        body_host = QWidget(self._container)
        body_host.setStyleSheet("background-color: transparent;")
        layout = QVBoxLayout(body_host)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(12)
        shell.addWidget(body_host, 1)

        root_name = labels.get(root_id, root_id)
        title = QLabel(f"禁用「{root_name}」将同时关闭以下扩展")
        title.setObjectName("depGraphTitle")
        font = title.font()
        font.setPointSize(12)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)

        total = sum(len(lv) for lv in levels)
        hint = QLabel(
            f"共 {total} 个扩展包将被关闭 · 重启后生效 · 滚轮缩放、拖拽平移"
        )
        hint.setObjectName("depGraphHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # ── 场景布局 ──
        scene = QGraphicsScene(self)
        positions = {}
        for col, level in enumerate(levels):
            count = len(level)
            for row, node_id in enumerate(level):
                x = col * COL_GAP
                y = (row - (count - 1) / 2.0) * ROW_GAP
                positions[node_id] = QPointF(x, y)

        for parent_id, child_id in edges:
            if parent_id not in positions or child_id not in positions:
                continue
            p1 = positions[parent_id] + QPointF(NODE_W / 2, 0)
            p2 = positions[child_id] - QPointF(NODE_W / 2, 0)
            scene.addItem(_EdgeItem(p1, p2))

        for node_id, pos in positions.items():
            item = _NodeItem(labels.get(node_id, node_id), node_id == root_id)
            item.setPos(pos)
            scene.addItem(item)

        view = _GraphView(scene, self)
        layout.addWidget(view, stretch=1)
        self._view = view

        # ── 底部按钮 ──
        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch()

        font = QFont()
        font.setPointSize(10)
        fm = QFontMetrics(font)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("depGraphCancel")
        btn_cancel.setFixedHeight(max(36, fm.height() + 16))
        btn_cancel.setMinimumWidth(fm.horizontalAdvance("取消") + 40)
        btn_cancel.clicked.connect(self.reject)

        btn_confirm = QPushButton("确认关闭")
        btn_confirm.setObjectName("depGraphConfirm")
        btn_confirm.setFixedHeight(max(36, fm.height() + 16))
        btn_confirm.setMinimumWidth(fm.horizontalAdvance("确认关闭") + 40)
        btn_confirm.clicked.connect(self._on_confirm)

        footer.addWidget(btn_cancel)
        footer.addWidget(btn_confirm)
        layout.addLayout(footer)

        self._levels = levels
        self._root_id = root_id

        # 自适应初始缩放：内容过宽时缩小
        scene_rect = scene.itemsBoundingRect()
        if scene_rect.width() > 700:
            self._view._scale = 0.72
            self._view.scale(0.72, 0.72)

    def _on_confirm(self):
        self.closed_ids = [n for lv in self._levels for n in lv]
        self.accept()

    # ── 样式 ─────────────────────────────────────────────

    def _apply_style(self):
        self.setStyleSheet(
            f"""
            #depGraphDialog {{ background-color: transparent; }}
            #depGraphContainer {{
                background-color: {tc('base')};
                border: 1px solid {tc('border')};
                border-radius: 10px;
            }}
            QLabel {{ background-color: transparent; border: none; }}
            #depGraphTitle {{ color: {tc('text')}; }}
            #depGraphHint {{ color: {tc('muted')}; font-size: 9pt; }}
            #depGraphCancel, #depGraphConfirm {{
                border-radius: 6px; padding: 0 16px; font-size: 10pt;
            }}
            #depGraphCancel {{
                background-color: {tc('surface')}; color: {tc('text')};
                border: 1px solid {tc('border')};
            }}
            #depGraphCancel:hover {{ background-color: {tc('hover')}; }}
            #depGraphConfirm {{
                background-color: {tc('accent_red')}; color: {tc('white')};
                border: 1px solid {tc('accent_red')};
            }}
            #depGraphConfirm:hover {{ background-color: {tc('close_pressed')}; }}
            """
        )
