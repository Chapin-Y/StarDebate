"""统一右键菜单底座（业务面板的 Fluent 唯一例外）。

为什么用 qfluentwidgets.RoundMenu
    Qt 原生 QMenu 拿到主题色、文字省略、快捷键列、屏幕边界翻转、键盘导航
    需要大量自绘；RoundMenu 已内置这些能力，且它注入的是一份**控件级 QSS**
    （StyleSheetCompose 会把它与我们的 setStyleSheet 叠加，同选择器后置生效），
    因此底色、圆角、边框能直接对齐设计稿色值。

跨层授权
    规则 01-ui-layering 规定 qfluentwidgets 只服务设置页。此处为业务面板
    右键菜单的唯一例外，授权与理由见
    docs/dev-docs/dev-guide/context_menu_fluent_exception.md

设计规格（menu_spec.html）
    菜单体宽 320（屏幕可用宽 60% 为上限）· 行高 32 · 图标 16 · 圆角 8
    文字 11pt · 快捷键 10pt 右对齐 · 悬停左右内缩 4px / 圆角 6px
    禁用态整行不透明度 0.45（图标一并淡化，非仅改文字色）
    省略仅出现在末尾（ElideRight），全文进 tooltip

用法::

    from components.widgets.context_menu import MenuItem, sep, show_menu
    items = [
        MenuItem("复制", icon="copy.svg", shortcut="Ctrl+C", on_click=edit.copy),
        sep(),
        MenuItem("收藏", icon="star.svg", enabled=False),
    ]
    show_menu(editor.viewport(), event.pos(), items)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from PyQt5.QtCore import QPoint, QRect, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen
from PyQt5.QtWidgets import QAction, QApplication, QStyle, QWidget

from components.theme.theme_colors import tc

# ── 设计规格常量（改动前先看 menu_spec.html）──────────────────────────────
MENU_WIDTH = 318          # 列表控件宽；+2 由库的 adjustSize 补齐 = 320
SCREEN_WIDTH_RATIO = 0.6  # 320 的硬上限为屏幕可用宽的 60%
ITEM_HEIGHT = 32          # 行高**下限**；真实行高按字体实测，见 _row_height()
ICON_SIZE = 16
PAD_X = 12                # 行左/右内边距
ICON_GAP = 8              # 图标与文字间距
KEY_GAP = 16              # 文字区与快捷键列的间距
TEXT_PT = 11              # ≈15px
SHORTCUT_PT = 10          # ≈13px
HOVER_INSET = 4           # 悬停底色左右内缩
HOVER_RADIUS = 6
DISABLED_OPACITY = 0.45
SHORTCUT_ALPHA = 0.72
BORDER_RADIUS = 8
SHADOW_BLUR = 24
SHADOW_OFFSET = (0, 8)
SHADOW_ALPHA = 46         # rgba(0,0,0,.18) ≈ 46/255
ROW_TEXT_GAP = 12         # 行高 = 字体实际高 + 此余量（下限 ITEM_HEIGHT）
VIEW_SLACK = 2            # 视口底部余量，防止 QListWidget 整除丢尾
SCREEN_HEIGHT_MARGIN = 60  # 内容高于“屏高 - 此值”时改为滚动

_FONT_FAMILY = "HarmonyOS Sans SC"


@dataclass
class MenuItem:
    """一个菜单项。separator=True 时其余字段忽略。"""

    label: str = ""
    icon: Optional[str] = None      # icon/common/ 下的 SVG 文件名
    shortcut: Optional[str] = None  # 仅用于右侧快捷键列的文本与触发
    tooltip: Optional[str] = None   # 缺省取 label（省略时自动补全全文）
    enabled: bool = True
    on_click: Optional[Callable[[], None]] = None
    separator: bool = False


def sep() -> MenuItem:
    """分隔线。"""
    return MenuItem(separator=True)


# ── 字体 ─────────────────────────────────────────────────────────────────
def _font(point_size: float) -> QFont:
    font = QFont(_FONT_FAMILY)
    font.setStyleHint(QFont.SansSerif)
    font.setPointSizeF(point_size)
    return font


def _text_font() -> QFont:
    return _font(TEXT_PT)


def _shortcut_font() -> QFont:
    return _font(SHORTCUT_PT)


def _color(key: str) -> QColor:
    """主题色，非法值回退透明黑，绝不硬编码 hex。"""
    col = QColor(tc(key))
    return col if col.isValid() else QColor(0, 0, 0, 0)


def _row_height() -> int:
    """按字体实测值动态算行高。

    写死 32 在系统字体变大或高 DPI 下会挤掉文字（历史：最后一行被裁一半）。
    取 ``字体实际高 + 余量``，但不低于设计稿的 32。
    """
    metrics = QFontMetrics(_text_font())
    return max(ITEM_HEIGHT, metrics.height() + ROW_TEXT_GAP)


# ── 自绘委托 ─────────────────────────────────────────────────────────────
def _build_delegate_class():
    """延迟导入 qfluentwidgets 并在其菜单委托上派生。

    继承 ShortcutMenuItemDelegate 而非菜单委托基类，是为了保留
    ItemViewToolTipDelegate 的 tooltip 行为（省略后的全文靠它兜）。
    """
    from qfluentwidgets.components.widgets.menu import ShortcutMenuItemDelegate

    class _SdMenuDelegate(ShortcutMenuItemDelegate):
        """按设计稿自绘行内元素：悬停底、图标、文字、快捷键、分隔线。"""

        def paint(self, painter: QPainter, option, index):
            # ⚠ paintEvent 内抛异常会让进程静默退出，全程只做安全绘制
            if index.data(Qt.DecorationRole) == "seperator":
                self._paint_separator(painter, option)
                return

            painter.save()
            try:
                painter.setRenderHint(QPainter.Antialiasing, True)
                enabled = bool(option.state & QStyle.State_Enabled)
                rect = option.rect
                # 悬停底色按 viewport 宽度铺满（item rect 可能窄于 viewport）
                view = option.widget
                full = QRect(rect)
                if view is not None and hasattr(view, "viewport"):
                    full.setLeft(0)
                    full.setRight(view.viewport().width())

                # 悬停高亮：鼠标悬停只给 State_MouseOver，方向键/点击选中才给
                # State_Selected（实测 hover 时 Selected 为 False），两者必须都认，
                # 否则真机上鼠标扫过菜单毫无反馈。
                # 禁用项不画悬停底：整行已降到 0.45 表示不可用，再亮一块会误导成可点。
                hovered = bool(
                    option.state & (QStyle.State_Selected | QStyle.State_MouseOver)
                ) and bool(option.state & QStyle.State_Enabled)
                if hovered:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(_color("overlay"))
                    painter.drawRoundedRect(
                        full.adjusted(HOVER_INSET, 0, -HOVER_INSET, 0),
                        HOVER_RADIUS,
                        HOVER_RADIUS,
                    )

                if not enabled:
                    painter.setOpacity(DISABLED_OPACITY)

                action = index.data(Qt.UserRole)
                shortcut = ""
                if isinstance(action, QAction):
                    shortcut = action.shortcut().toString(QKeySequence.NativeText)

                # 图标
                x = full.left() + PAD_X
                icon = index.data(Qt.DecorationRole)
                if isinstance(icon, QIcon) and not icon.isNull():
                    icon.paint(
                        painter,
                        QRect(
                            x,
                            rect.top() + (rect.height() - ICON_SIZE) // 2,
                            ICON_SIZE,
                            ICON_SIZE,
                        ),
                    )
                    x += ICON_SIZE + ICON_GAP

                # 快捷键（右对齐，先算宽度以确定文字可用宽）
                key_width = 0
                if shortcut:
                    key_font = _shortcut_font()
                    key_width = QFontMetrics(key_font).horizontalAdvance(shortcut)
                    key_rect = QRect(
                        full.right() - PAD_X - key_width,
                        rect.top(),
                        key_width,
                        rect.height(),
                    )
                    painter.setFont(key_font)
                    key_color = _color("text")
                    key_color.setAlphaF(SHORTCUT_ALPHA)
                    painter.setPen(key_color)
                    painter.drawText(
                        key_rect, Qt.AlignVCenter | Qt.AlignRight, shortcut
                    )

                # 文字（末尾省略兜底：字体/DPI 变化时 paint 期再截一次）
                right = full.right() - PAD_X
                if key_width:
                    right -= key_width + KEY_GAP
                text = str(index.data(Qt.DisplayRole) or "")
                if text:
                    text_font = _text_font()
                    painter.setFont(text_font)
                    painter.setPen(_color("text"))
                    avail = max(right - x, 10)
                    shown = QFontMetrics(text_font).elidedText(
                        text, Qt.ElideRight, avail
                    )
                    painter.drawText(
                        QRect(x, rect.top(), avail, rect.height()),
                        Qt.AlignVCenter | Qt.AlignLeft,
                        shown,
                    )
            finally:
                painter.restore()

        @staticmethod
        def _paint_separator(painter: QPainter, option):
            painter.save()
            try:
                pen = QPen(_color("border"), 1)
                pen.setCosmetic(True)
                painter.setPen(pen)
                y = option.rect.center().y()
                painter.drawLine(
                    option.rect.left() + PAD_X, y, option.rect.right() - PAD_X, y
                )
            finally:
                painter.restore()

    return _SdMenuDelegate


_delegate_class = None


def _delegate_cls():
    global _delegate_class
    if _delegate_class is None:
        _delegate_class = _build_delegate_class()
    return _delegate_class


def reset_caches() -> None:
    """主题热切换后清掉委托缓存（委托无状态，此接口供测试与热刷新使用）。"""
    global _delegate_class
    _delegate_class = None


# ── 菜单 QSS ─────────────────────────────────────────────────────────────
def menu_qss() -> str:
    """只覆盖容器外观；行内元素全部由委托自绘。颜色一律走 tc()。"""
    return f"""
RoundMenu {{
    background-color: transparent;
    border: none;
}}
MenuActionListWidget {{
    background-color: {tc("surface")};
    border: 1px solid {tc("border")};
    border-radius: {BORDER_RADIUS}px;
    outline: none;
}}
MenuActionListWidget::item {{
    background-color: transparent;
    border: none;
}}
"""


def _effective_width(anchor: Optional[QWidget]) -> int:
    """320 为设计目标，屏幕可用宽的 60% 为硬上限。"""
    width = MENU_WIDTH
    try:
        screen = anchor.screen() if anchor is not None else QApplication.primaryScreen()
        if screen is not None:
            width = min(width, int(screen.availableGeometry().width() * SCREEN_WIDTH_RATIO))
    except Exception:
        pass
    return max(width, 200)


def _available_text_width(full_width: int, key_width: int) -> int:
    left = PAD_X + ICON_SIZE + ICON_GAP
    right = PAD_X + (key_width + KEY_GAP if key_width else 0)
    return max(full_width - left - right, 40)


# ── 构建 ─────────────────────────────────────────────────────────────────
def build_menu(parent: Optional[QWidget], items: List[MenuItem]) -> object:
    """按声明式清单构建 RoundMenu（主题取当前 tc()，适合每次右键现建）。"""
    from qfluentwidgets import RoundMenu

    width = _effective_width(parent)
    row_height = _row_height()
    menu = RoundMenu(parent=parent)
    menu.setItemHeight(row_height)
    menu.setShadowEffect(SHADOW_BLUR, SHADOW_OFFSET, QColor(0, 0, 0, SHADOW_ALPHA))
    menu.setStyleSheet(menu_qss())
    menu.view.setFont(_text_font())
    menu.view.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    menu.view.setMinimumWidth(width)
    menu.view.setItemDelegate(_delegate_cls()(menu.view))

    from components.resources.icon_loader import load_common_icon

    for item in items:
        if item.separator:
            menu.addSeparator()
            continue

        action = QAction(item.label, menu)
        if item.icon:
            icon = load_common_icon(item.icon, size=ICON_SIZE)
            if icon is not None:
                action.setIcon(icon)
        if item.shortcut:
            action.setShortcut(QKeySequence(item.shortcut))
        action.setEnabled(item.enabled)
        action.setToolTip(item.tooltip or item.label)
        if item.on_click is not None:
            action.triggered.connect(lambda _checked=False, f=item.on_click: f())
        menu.addAction(action)

    _apply_uniform_metrics(menu, items, width, row_height)
    return menu


def _apply_uniform_metrics(
    menu, items: List[MenuItem], width: int, row_height: int
) -> None:
    """统一行宽/行高并把长文本按可用宽度省略（末尾省略，全文进 tooltip）。

    RoundMenu._adjustItemText 会按未省略文本算宽并前插一个空格，这里在
    addAction 之后直接改写 item，绕过该逻辑，保证列宽一致、无多余缩进。
    """
    key_font = _shortcut_font()
    key_width = 0
    for item in items:
        if item.shortcut:
            key_width = max(
                key_width, QFontMetrics(key_font).horizontalAdvance(item.shortcut)
            )

    avail = _available_text_width(width, key_width)
    text_font = _text_font()
    fm = QFontMetrics(text_font)

    actions = list(menu.menuActions())
    labels = [item for item in items if not item.separator]
    for action, item in zip(actions, labels):
        shown = fm.elidedText(item.label, Qt.ElideRight, avail) if item.label else ""
        entry = action.property("item")
        if entry is None:
            continue
        full_text = item.tooltip or item.label
        entry.setText(shown)
        entry.setToolTip(full_text)
        entry.setSizeHint(QSize(width, row_height))

    # RoundMenu.addSeparator 按“当时”的 view 宽度给分隔线算 sizeHint，长文本
    # 把 view 撑大后分隔线也会定格在超宽值，进而把菜单宽度顶回去（实测 700px）。
    # 分隔线高度保留库的 9px，只统一宽度。
    view = menu.view
    for row in range(view.count()):
        entry = view.item(row)
        if entry is None or entry.data(Qt.UserRole) is not None:
            continue
        entry.setSizeHint(QSize(width, entry.sizeHint().height()))

    _finalize_geometry(menu, width)


def _finalize_geometry(menu, width: int) -> None:
    """按 item 实测 sizeHint 累加算高，超屏改滚动，绝不让末行被裁。

    库的 adjustSize() 高度是 ``min(屏高-100, Σ行高 + 12 + 3)``，而垂直滚动条
    策略被写死 AlwaysOff：内容一旦超出可用高就直接被切掉（不是滚动）。
    实机上曾出现“最后一行只显上半行”，故不依赖它 —— 显式算并钉死；
    超高时压缩到可用高，剩余部分靠滚轮滚动（库的平滑滚动）。

    另：adjustSize 内部会 setFixedSize 把 min/max 一起钉死，再算一次会读到
    上一轮的旧 minimumWidth（实测长文本把 318 撑到 700），所以先解开 min/max。
    """
    try:
        view = menu.view
        view.setMinimumSize(0, 0)
        view.setMaximumSize(16777215, 16777215)
        view.setMinimumWidth(width)
        view.adjustSize()  # 先让库把宽度算对

        margins = view.viewportMargins()
        content = sum(
            view.item(row).sizeHint().height() for row in range(view.count())
        )
        # 除 viewportMargins 外，QAbstractScrollArea 自身的 frame 也会吃掉高度；
        # 少了这部分，视口高度会刚好等于内容高（实测 292/292），字体或 DPI 一
        # 有偏差就把最后一行切一半 —— 必须把 frame 和余量一起补进去。
        chrome = margins.top() + margins.bottom() + 2 * view.frameWidth()
        cap = _available_content_height(menu) - chrome

        if content > cap > 0:
            # 超高时压缩到可用高，剩余部分交给库的平滑滚动（滚轮可用）。
            # 注意：MenuActionListWidget 自绘滚动条，setVerticalScrollBarPolicy
            # 实测会被接管（setter 后仍读回 AlwaysOff），所以不要依赖可见滚动条，
            # 真正生效的是滚动范围本身（scrollBar().maximum() > 0）。
            view.setFixedHeight(cap + chrome)
            view.verticalScrollBar().setVisible(True)
        else:
            view.setFixedHeight(content + chrome + VIEW_SLACK)

        menu.adjustSize()
    except Exception:
        pass


def _available_content_height(anchor: Optional[QWidget]) -> int:
    """菜单可占用的最大高度（屏幕可用高 − 边距）。"""
    try:
        screen = anchor.screen() if anchor is not None else QApplication.primaryScreen()
        if screen is not None:
            return max(screen.availableGeometry().height() - SCREEN_HEIGHT_MARGIN, 120)
    except Exception:
        pass
    return 720



# ── 展示 ─────────────────────────────────────────────────────────────────
def show_menu(anchor: QWidget, pos: QPoint, items: List[MenuItem], *, ani: bool = False):
    """在 anchor 的局部坐标 pos 处弹出菜单（自动完成屏幕边界翻转）。

    默认**不做展开动画**（``MenuAnimationType.NONE``）：
      1. 右键菜单是高频交互，Windows 原生菜单本就瞬显；
      2. 库的 DROPDOWN 动画（250ms）每帧调 ``menu.setMask(QRegion(...))``，
         而 setMask + 无边框 + 高 DPI 会触发窗口错误裁切（本项目 CrashPopup
         有同类前科）。NONE 分支不设 mask，风险归零。
    """
    if not any(not item.separator for item in items):
        return None

    from qfluentwidgets.components.widgets.menu import MenuAnimationType

    menu = build_menu(anchor, items)
    menu.exec_(
        anchor.mapToGlobal(pos),
        ani=ani,
        aniType=MenuAnimationType.DROP_DOWN if ani else MenuAnimationType.NONE,
    )
    return menu
