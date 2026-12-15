"""自定义按钮 — StarButton 通用组件，替代 Qt QPushButton。

特性: 6 种排布 / 5 种占比模式 / 自动尺寸 / 竖排 / 可勾选 / QSS 样式兼容。
      图标默认按文字字高自动定尺寸，SVG 路径按 DPR 矢量渲染。
"""

import os

from PyQt5.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QApplication,
)
from PyQt5.QtCore import Qt, QSize, QRectF, pyqtSignal
from PyQt5.QtGui import (
    QFont, QFontMetrics, QIcon, QPixmap, QPainter, QColor, QPainterPath,
)
from components.theme.theme_colors import tc


class StarButton(QWidget):
    """自定义按钮组件 — 替代 Qt QPushButton。"""

    clicked = pyqtSignal()
    pressed = pyqtSignal()
    released = pyqtSignal()
    toggled = pyqtSignal(bool)

    def __init__(
        self, text: str = "", parent=None,
        *,
        icon=None, icon_size: int | None = None,
        icon_color: str | None = None,
        layout_mode: str = "h_left",
        text_vertical: bool = False,
        text_align=Qt.AlignCenter,
        accent=None,
        ratio_mode: str = "sync",
        ratio_h: float = 0.8, ratio_v: float = 0.8,
        checkable: bool = False, checked: bool = False,
        cursor=None, auto_size: bool = True,
        text_color: str | None = None,
    ):
        super().__init__(parent)
        if cursor is None:
            cursor = Qt.PointingHandCursor

        self._text = text
        self._icon = None
        self._icon_source = None          # ("path", svg_path) 或 QIcon
        self._icon_pixmap = None
        self._icon_color = icon_color
        self._icon_size_auto = icon_size is None
        self._icon_size = 24 if icon_size is None else int(icon_size)
        self._icon_dpr = None
        self._icon_visible = True
        self._layout_mode = layout_mode
        self._text_vertical = text_vertical
        self._text_align = text_align
        self._accent = accent
        self._text_color = text_color
        self._ratio_mode = ratio_mode
        self._ratio_h = max(0.3, min(0.9, ratio_h))
        self._ratio_v = max(0.3, min(0.9, ratio_v))
        self._checkable = bool(checkable)
        self._checked = bool(checked)
        self._auto_size = bool(auto_size)
        self._hovered = False
        self._pressed = False
        self._enabled = True
        self._external_font = None
        self._user_fixed_size = None
        self._locked_height = None

        self.setCursor(cursor)

        # 构建 UI（必须在 setIcon 前调用，确保 _icon_label 已创建）
        self._build_layout()

        # 处理图标
        if icon is not None:
            self.setIcon(icon)

        # 文字颜色：accent 实色按钮默认白字；显式传 text_color 时也作用于非 accent 按钮
        if self._accent or self._text_color:
            color = self._text_color if self._text_color else "#ffffff"
            self._text_label.setStyleSheet(
                f"QLabel {{ background: transparent; border: none; color: {color}; }}"
            )

        # 初始选中
        if self._checkable and self._checked:
            self.update()

    # ══════════════════════════════════════════════════════════════════
    #  UI 构建
    # ══════════════════════════════════════════════════════════════════

    def _build_layout(self):
        """重建内部布局。"""
        old = self.layout()
        if old:
            QWidget().setLayout(old)

        is_v = self._layout_mode in ("v_top", "v_bottom")

        layout = QVBoxLayout(self) if is_v else QHBoxLayout(self)
        layout.setSpacing(4)
        layout.setContentsMargins(0, 0, 0, 0)

        # 图标标签
        self._icon_label = QLabel()
        self._icon_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._icon_label.setObjectName("starBtnIcon")
        self._icon_label.setAlignment(Qt.AlignCenter)
        self._icon_label.setStyleSheet("QLabel { background: transparent; border: none; }")

        # 文字标签
        self._text_label = QLabel()
        self._text_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text_label.setObjectName("starBtnText")
        self._text_label.setStyleSheet("QLabel { background: transparent; border: none; }")
        self._text_label.setAlignment(self._text_align)
        self._sync_label_font()
        if self._icon_size_auto:
            self._icon_size = self._auto_icon_side()
        self._update_text_display()

        ac = Qt.AlignCenter
        if self._layout_mode == "text_only":
            layout.addWidget(self._text_label, 0, ac)
        elif self._layout_mode == "icon_only":
            layout.addWidget(self._icon_label, 0, ac)
        elif self._layout_mode in ("h_left", "v_top"):
            layout.addWidget(self._icon_label, 0, ac)
            layout.addWidget(self._text_label, 0, ac)
        else:  # h_right / v_bottom
            layout.addWidget(self._text_label, 0, ac)
            layout.addWidget(self._icon_label, 0, ac)

        self._update_icon_display()
        self._refresh_size()

    def _sync_label_font(self):
        if self._external_font is not None:
            font = self._external_font
        else:
            font = QFont(QApplication.font())
            font.setPointSize(12)
        self._text_label.setFont(font)
        self._text_label.setWordWrap(self._text_vertical)

    def _update_text_display(self):
        if self._text_vertical:
            self._text_label.setText("\n".join(self._text))
        else:
            self._text_label.setText(self._text)

    def _auto_icon_side(self) -> int:
        """图标边长基准：一个汉字的行高（fm.height()），下限 12px。"""
        return max(12, self._text_label.fontMetrics().height())

    def _current_dpr(self) -> float:
        """取当前窗口的 devicePixelRatio，未入窗口时退回主屏。"""
        try:
            win = self.window()
            if win is not None:
                return max(1.0, float(win.devicePixelRatioF()))
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None and app.primaryScreen() is not None:
                return max(1.0, float(app.primaryScreen().devicePixelRatio()))
        except Exception:
            pass
        return 1.0

    def _resolve_icon_color(self) -> str:
        """路径图标着色：icon_color > accent 白 > 主题 mono 色键。"""
        if self._icon_color:
            key = str(self._icon_color)
            if key.startswith("#"):
                return key
            return tc(key, tc("text"))
        if self._accent:
            return "#FFFFFF"
        try:
            from components.graphics.svg_renderer import SvgRenderer
            key = SvgRenderer.get_color_map().mono_color_key
            if key:
                return tc(key, tc("text"))
        except Exception:
            pass
        return tc("text")

    def _render_icon_pixmap(self):
        """按最终像素尺寸×DPR 渲染图标；返回带 devicePixelRatio 的 QPixmap。"""
        if self._icon_source is None:
            return None
        size = max(1, int(self._icon_size))
        dpr = self._current_dpr()
        if isinstance(self._icon_source, tuple) and self._icon_source[0] == "path":
            path = self._icon_source[1]
            if not os.path.isfile(path):
                return None
            try:
                from components.graphics.svg_renderer import SvgRenderer
                return SvgRenderer.render(
                    path, size, mode="mono",
                    color=self._resolve_icon_color(),
                    device_pixel_ratio=dpr,
                )
            except Exception:
                return None
        icon = self._icon_source
        real = max(1, int(round(size * dpr)))
        pix = icon.pixmap(real, real)
        if pix.isNull():
            return None
        if pix.width() != real or pix.height() != real:
            pix = pix.scaled(real, real, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pix.setDevicePixelRatio(dpr)
        return pix

    def _update_icon_display(self):
        """渲染并放置图标：物理像素按 DPR 渲染，逻辑尺寸固定为 icon_size。"""
        if (not self._icon_visible or self._icon_source is None
                or self._layout_mode == "text_only"):
            self._icon_label.clear()
            self._icon_label.hide()
            return
        pix = self._render_icon_pixmap()
        if pix is None or pix.isNull():
            self._icon_label.clear()
            self._icon_label.hide()
            return
        self._icon_pixmap = pix
        self._icon_dpr = pix.devicePixelRatio()
        s = max(1, int(self._icon_size))
        self._icon_label.setPixmap(pix)
        self._icon_label.setFixedSize(s, s)
        self._icon_label.show()

    def _sync_icon_metrics(self):
        """字体或 DPR 变化时重算图标边长并重绘（showEvent 调用）。"""
        if self._icon_source is None:
            return
        changed = False
        if self._icon_size_auto:
            side = self._auto_icon_side()
            if side != self._icon_size:
                self._icon_size = side
                changed = True
        if changed or self._icon_dpr != self._current_dpr():
            self._update_icon_display()
            self._refresh_size()

    # ══════════════════════════════════════════════════════════════════
    #  尺寸计算
    # ══════════════════════════════════════════════════════════════════

    def _content_size(self) -> QSize:
        """计算文字+图标内容的最小尺寸（不含 padding）。"""
        fm = QFontMetrics(self._text_label.font())
        if self._text_vertical:
            tw = max((fm.horizontalAdvance(c) for c in self._text), default=0)
            th = fm.height() * max(len(self._text), 1)
        else:
            tw = fm.horizontalAdvance(self._text) if self._text else 0
            th = fm.height() if self._text else 0

        has_icon = self._icon_source is not None and self._icon_visible
        iw = self._icon_size if has_icon else 0
        ih = self._icon_size if has_icon else 0
        sp = 4 if (self._text and has_icon) else 0

        if self._layout_mode == "text_only":
            return QSize(tw, th)
        if self._layout_mode == "icon_only":
            return QSize(iw, ih)
        if self._layout_mode in ("h_left", "h_right"):
            return QSize(tw + sp + iw, max(th, ih))
        return QSize(max(tw, iw), th + sp + ih)

    def _button_size(self) -> QSize:
        """根据内容 + 占比反推按钮的理想尺寸。"""
        c = self._content_size()
        w, h = c.width(), c.height()

        rh = self._ratio_h
        rv = self._ratio_v

        if self._ratio_mode in ("sync", "auto"):
            w = w / rh if rh > 0 else w
            h = h / rh if rh > 0 else h
        elif self._ratio_mode == "hv":
            w = w / rh if rh > 0 else w
            h = h / rv if rv > 0 else h
        elif self._ratio_mode == "h_only":
            w = w / rh if rh > 0 else w
        elif self._ratio_mode == "v_only":
            h = h / rv if rv > 0 else h

        # +4px 余量：int() 向下取整 + QSS 字体晚于 setFont 生效，留出安全边
        return QSize(max(int(w) + 4, 20), max(int(h), 16))

    def _calc_margins(self, w: int, h: int):
        """根据当前实际尺寸计算 layout contentsMargins。

        占比 margin 只是美观值：一旦内容装不下（字体比预估大、高度被锁定），
        margin 必须让位，否则 QLabel 会直接裁字而不是省略。
        """
        rh = self._ratio_h
        rv = self._ratio_v
        mode = self._ratio_mode

        if mode in ("sync", "auto"):
            lr = int(w * (1 - rh) / 2)
            tb = int(h * (1 - rh) / 2)
            margins = (lr, tb, lr, tb)
        elif mode == "hv":
            lr = int(w * (1 - rh) / 2)
            tb = int(h * (1 - rv) / 2)
            margins = (lr, tb, lr, tb)
        elif mode == "h_only":
            lr = int(w * (1 - rh) / 2)
            margins = (lr, 0, lr, 0)
        elif mode == "v_only":
            tb = int(h * (1 - rv) / 2)
            margins = (0, tb, 0, tb)
        else:
            margins = (0, 0, 0, 0)

        content = self._content_size()
        lr = min(margins[0], max(0, (w - content.width()) // 2))
        tb = min(margins[1], max(0, (h - content.height()) // 2))
        return (lr, tb, lr, tb)

    def _refresh_size(self):
        """重新计算尺寸并实际调整按钮高宽。

        策略(B1):
            - setMinimumSize(1,1) 不给布局硬性下限（允许布局压缩）
            - resize(s) 明确设尺寸（不在布局中时直接生效）
            - updateGeometry() 通知父布局重新布局
            - sizeHint() 返回理想尺寸，布局尽量尊重但不强制
        """
        if not self._auto_size or self._user_fixed_size:
            return
        s = self._button_size()
        if self._locked_height:
            s.setHeight(self._locked_height)
            self.resize(s)
            self.updateGeometry()
            return
        self.setMinimumSize(1, 1)
        self.resize(s)
        self.updateGeometry()

    def _hint_size(self) -> QSize:
        s = self._button_size()
        if self._locked_height:
            s.setHeight(self._locked_height)
        return s

    def sizeHint(self) -> QSize:
        if self._auto_size and not self._user_fixed_size:
            return self._hint_size()
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        if self._auto_size and not self._user_fixed_size:
            return self._hint_size()
        return super().minimumSizeHint()

    # ══════════════════════════════════════════════════════════════════
    #  绘制
    # ══════════════════════════════════════════════════════════════════

    @staticmethod
    def _is_dark_theme() -> bool:
        """检测当前主题是深色还是浅色。"""
        return QColor(tc("surface")).lightness() < 160

    def _hover_variant(self, color: QColor) -> QColor:
        """深色主题 → 加亮；浅色主题 → 加深。"""
        if self._is_dark_theme():
            return color.lighter(120)
        return color.darker(100)

    def _resolve_bg_color(self) -> QColor:
        """根据当前四态返回背景色（Normal 透明/ Accent 实色）。"""
        if not self._enabled:
            c = QColor(tc("overlay"))
            c.setAlpha(80)
            return c
        if self._accent:
            if self._hovered:
                return self._hover_variant(QColor(self._accent))
            return QColor(self._accent)
        if self._checkable and self._checked:
            try:
                checked_color = getattr(self, '_checked_accent', None) or tc("accent")
                c = QColor(checked_color)
                return self._hover_variant(c) if self._hovered else c
            except Exception:
                return QColor(tc("surface")).lighter(120)
        if self._hovered:
            return self._hover_variant(QColor(tc("surface")))
        return QColor(0, 0, 0, 0)  # Normal → 透明

    def paintEvent(self, event):
        """绘制深色主题扁平按钮背景（圆角 6px, 纯色, 四态颜色）。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = self._resolve_bg_color()

        path = QPainterPath()
        path.addRoundedRect(rect, 6.0, 6.0)
        painter.fillPath(path, bg)

    def showEvent(self, event):
        """显示时按实际字体（QSS 生效后）与窗口 DPR 校准图标。"""
        super().showEvent(event)
        self._sync_icon_metrics()

    def resizeEvent(self, event):
        """重新计算占比 margins。"""
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        layout = self.layout()
        if layout:
            layout.setContentsMargins(*self._calc_margins(w, h))

    # ══════════════════════════════════════════════════════════════════
    #  鼠标事件
    # ══════════════════════════════════════════════════════════════════

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._enabled:
            self._pressed = True
            self.pressed.emit()
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._enabled:
            wp = self._pressed
            self._pressed = False
            self.released.emit()
            if wp and self.rect().contains(event.pos()):
                if self._checkable:
                    self._checked = not self._checked
                    self.toggled.emit(self._checked)
                self.clicked.emit()
            self.update()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event):
        if self._enabled:
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    # ══════════════════════════════════════════════════════════════════
    #  QPushButton 兼容 API
    # ══════════════════════════════════════════════════════════════════

    # ── 文字 ──

    def setText(self, text: str):
        self._text = text
        self._update_text_display()
        self._refresh_size()

    def text(self) -> str:
        return self._text

    # ── 图标 ──

    def setIcon(self, icon):
        """接受 QIcon、QPixmap、文件路径（.svg 走矢量渲染，按 DPR 保证清晰）。"""
        self._icon_source = None
        if isinstance(icon, str):
            if icon.lower().endswith(".svg"):
                self._icon_source = ("path", icon)
                self._icon = QIcon(icon)
            else:
                pix = QPixmap(icon)
                if not pix.isNull():
                    self._icon_source = QIcon(pix)
                    self._icon = self._icon_source
        elif isinstance(icon, QIcon):
            if not icon.isNull():
                self._icon_source = icon
                self._icon = icon
        elif isinstance(icon, QPixmap):
            if not icon.isNull():
                self._icon_source = QIcon(icon)
                self._icon = self._icon_source
        self._update_icon_display()
        if (self._icon is None or self._icon.isNull()) and self._icon_pixmap is not None:
            self._icon = QIcon(self._icon_pixmap)
        self._refresh_size()

    def icon(self) -> QIcon:
        return self._icon

    def setIconSize(self, size):
        """None → 恢复按字高自动；数字 → 固定边长。"""
        if size is None:
            self._icon_size_auto = True
            self._icon_size = self._auto_icon_side()
        else:
            self._icon_size_auto = False
            if isinstance(size, QSize):
                self._icon_size = min(size.width(), size.height())
            else:
                self._icon_size = int(size)
        self._update_icon_display()
        self._refresh_size()

    def iconSize(self) -> QSize:
        return QSize(self._icon_size, self._icon_size)

    def setIconVisible(self, visible: bool):
        """显示/隐藏图标（文字与图标之间的间距随之重算）。"""
        self._icon_visible = bool(visible)
        self._update_icon_display()
        self._refresh_size()

    def refresh_icon(self):
        """按当前主题色与 DPR 重渲图标（主题切换后调用）。"""
        if self._icon_size_auto:
            self._icon_size = self._auto_icon_side()
        self._update_icon_display()
        self._refresh_size()

    # ── 可勾选 ──

    def setCheckable(self, checkable: bool):
        self._checkable = bool(checkable)

    def isCheckable(self) -> bool:
        return self._checkable

    def setChecked(self, checked: bool):
        checked = bool(checked)
        if self._checkable and self._checked != checked:
            self._checked = checked
            self.update()
            self.toggled.emit(self._checked)

    def isChecked(self) -> bool:
        return self._checked

    def toggle(self):
        if self._checkable:
            self.setChecked(not self._checked)

    # ── 启用/禁用 ──

    def setEnabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.setCursor(Qt.PointingHandCursor if self._enabled else Qt.ForbiddenCursor)
        self.update()
        super().setEnabled(self._enabled)

    def isEnabled(self) -> bool:
        return self._enabled

    # ── 字体 ──

    def setFont(self, font):
        self._external_font = QFont(font) if isinstance(font, QFont) else font
        self._sync_label_font()
        if self._icon_size_auto:
            self._icon_size = self._auto_icon_side()
        self._update_icon_display()
        self._refresh_size()
        super().setFont(font)

    def font(self):
        return self._external_font or super().font()

    # ── 固定尺寸（覆盖以记录用户设置，关闭自动尺寸） ──

    def setFixedSize(self, *args):
        super().setFixedSize(*args)
        if len(args) == 1 and isinstance(args[0], QSize):
            self._user_fixed_size = args[0]
        elif len(args) >= 2:
            self._user_fixed_size = QSize(args[0], args[1])
        else:
            self._user_fixed_size = QSize(args[0].width(), args[0].height())

    def setFixedWidth(self, w):
        super().setFixedWidth(w)
        if self._user_fixed_size:
            self._user_fixed_size.setWidth(w)
        else:
            s = self.size()
            self._user_fixed_size = QSize(w, s.height())

    def setFixedHeight(self, h):
        super().setFixedHeight(h)
        if self._user_fixed_size:
            self._user_fixed_size.setHeight(h)
        else:
            s = self.size()
            self._user_fixed_size = QSize(s.width(), h)

    def setFixedHeightAutoWidth(self, h: int):
        """只锁高度，宽度始终按内容实时计算。

        写死宽度是本项目反复踩的坑：QSS 的 ``* { font-size: 11pt }`` 晚于
        setFont 生效，按点数估算的像素宽度会把文字直接裁掉（不省略）。
        宽度交给 ``_button_size()`` 用实际字体度量反推，文字变长也不会截断。
        """
        self._locked_height = int(h)
        self._user_fixed_size = None
        super().setFixedHeight(int(h))
        self._refresh_size()

    def refit(self):
        """按当前生效字体重新测量（polish / 主题切换 / 改字后调用）。"""
        if self._user_fixed_size:
            return
        if self._icon_size_auto:
            side = self._auto_icon_side()
            if side != self._icon_size:
                self._icon_size = side
                self._update_icon_display()
        self._refresh_size()

    # ── 最小/最大尺寸 ──

    def setMinimumSize(self, *args):
        super().setMinimumSize(*args)

    def setMaximumSize(self, *args):
        super().setMaximumSize(*args)

    # ── QSS ──

    def setObjectName(self, name: str):
        super().setObjectName(name)
        self._icon_label.setObjectName(f"{name}Icon")
        self._text_label.setObjectName(f"{name}Text")

    # ── 属性读写 ──

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @layout_mode.setter
    def layout_mode(self, mode: str):
        if mode != self._layout_mode:
            self._layout_mode = mode
            self._build_layout()

    @property
    def ratio_h(self) -> float:
        return self._ratio_h

    @ratio_h.setter
    def ratio_h(self, val: float):
        self._ratio_h = max(0.3, min(0.9, val))
        if self.layout() and self.isVisible():
            w, h = self.width(), self.height()
            self.layout().setContentsMargins(*self._calc_margins(w, h))
        self._refresh_size()

    @property
    def ratio_v(self) -> float:
        return self._ratio_v

    @ratio_v.setter
    def ratio_v(self, val: float):
        self._ratio_v = max(0.3, min(0.9, val))
        if self.layout() and self.isVisible():
            w, h = self.width(), self.height()
            self.layout().setContentsMargins(*self._calc_margins(w, h))
        self._refresh_size()

    @property
    def ratio_mode(self) -> str:
        return self._ratio_mode

    @ratio_mode.setter
    def ratio_mode(self, mode: str):
        if mode in ("sync", "hv", "h_only", "v_only", "auto"):
            self._ratio_mode = mode
            if self.layout() and self.isVisible():
                w, h = self.width(), self.height()
                self.layout().setContentsMargins(*self._calc_margins(w, h))
            self._refresh_size()

    @property
    def text_vertical(self) -> bool:
        return self._text_vertical

    @text_vertical.setter
    def text_vertical(self, val: bool):
        if val != self._text_vertical:
            self._text_vertical = bool(val)
            self._update_text_display()
            self._sync_label_font()
            self._refresh_size()

    @property
    def auto_size(self) -> bool:
        return self._auto_size

    @auto_size.setter
    def auto_size(self, val: bool):
        self._auto_size = bool(val)
        if self._auto_size:
            self._user_fixed_size = None
            self._refresh_size()
