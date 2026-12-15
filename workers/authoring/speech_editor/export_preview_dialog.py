"""一辩稿导出预览弹窗 — 五态完整设计稿实现。

状态：
    ready      预览就绪（已安装 PyQtWebEngine）
    wait       01 · 等待安装
    installing 02 · 安装中（真实进度 / 可取消）
    success    03 · 安装成功
    fail       02 · 安装失败（重试 / 手动下载 / 取消）

结构：TitleBar(64) + Ribbon(76) + 预览区 + Footer(80)
配色：全部取 theme.json 的 @key@ / tc()，不硬编码 hex。
"""

from __future__ import annotations
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402

import os
import re

from PyQt5.QtCore import (
    Qt, QUrl, pyqtProperty, QPropertyAnimation, QEasingCurve,
)
from PyQt5.QtGui import QFont, QFontMetrics, QIcon, QDesktopServices
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QLabel,
    QComboBox, QFrame, QSizePolicy, QFileDialog, QMessageBox,
    QStackedWidget, QPushButton, QProgressBar,
)

from components.theme.theme_colors import tc
from components.widgets.title_bar import TitleBar
from components.graphics.svg_renderer import SvgRenderer
from components.resources.res_path import get_resource_path
from components.resources.icon_loader import common_icon_path

from .export_worker import (
    generate_preview_html,
    export_to_docx,
    export_to_pdf,
)
from .webengine_installer import WebEngineInstaller

PYPI_WEBENGINE_URL = "https://pypi.org/project/PyQtWebEngine/"

FONT_SIZES = [str(i) for i in (10, 11, 12, 14, 16, 18, 20, 22, 24)]
FONT_NAMES = ["宋体", "黑体", "楷体", "仿宋", "微软雅黑"]
ALIGN_OPTIONS = ["左对齐", "居中对齐", "右对齐", "两端对齐"]
INDENT_OPTIONS = ["0字符", "1字符", "2字符", "3字符", "4字符"]
LINE_SPACING_OPTIONS = ["1.0", "1.25", "1.5", "1.75", "2.0"]
PAGE_SIZE_OPTIONS = ["A4", "A5", "B5", "Letter"]
ORIENTATION_OPTIONS = ["纵向", "横向"]

HINT_TEXT = {
    "ready": "预览已开启，导出内容与此一致",
    "wait": "预览内容与最终导出保持一致",
    "installing": "安装完成后将自动开启页面预览",
    "success": "预览已开启，导出内容与此一致",
    "fail": "安装未完成，可重试或手动下载",
}
FOOTER_STATUS = {
    "ready": "预览已开启 · 可导出",
    "wait": "设置已保存 · 可安全导出",
    "installing": "正在安装组件 · 设置已保存",
    "success": "预览已开启 · 可导出",
    "fail": "安装未完成 · 可继续导出",
}


def _monitor_call(module: str, func: str, result="", success=True):
    """单个函数执行打点；失败静默。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        mgr.log_function_call(module, func, success, result=result)
    except Exception:
        pass


class AnimatedCard(QFrame):
    """固定尺寸策略的信息卡：高度由 cardHeight 属性驱动，支持平滑动画。

    用 pyqtProperty 暴露高度，QPropertyAnimation 直接补间；避免 QFrame
    默认 Preferred 策略在预览区布局里被拉伸到满高。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("exportInfoCard")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._card_height = 228

    def _get_card_height(self) -> int:
        return self._card_height

    def _set_card_height(self, value: int):
        self._card_height = int(value)
        self.setFixedSize(self.width(), self._card_height)

    cardHeight = pyqtProperty(int, _get_card_height, _set_card_height)


class SpinningIcon(QLabel):
    """旋转的 spinner 图标：安装中态持续转动，离开安装态自动停止。"""

    def __init__(self, svg_name: str, color_key: str, size: int = 16, parent=None):
        super().__init__(parent)
        self.setObjectName("progressSpinner")
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        path = common_icon_path(svg_name)
        self._pixmap = SvgRenderer.render(path, size, mode="mono", color=tc(color_key))
        self._angle = 0
        from PyQt5.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._rotate)

    def _rotate(self):
        self._angle = (self._angle + 24) % 360
        self.update()

    def start(self):
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
        self._angle = 0
        self.update()

    def paintEvent(self, event):
        if not self._timer.isActive():
            super().paintEvent(event)
            return
        from PyQt5.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        half_w, half_h = self.width() // 2, self.height() // 2
        p.translate(half_w, half_h)
        p.rotate(self._angle)
        p.drawPixmap(-half_w, -half_h, self._pixmap)
        p.end()


class IndeterminateBar(QProgressBar):
    """进度条：0% 时显示流光动画（不确定态），有真实进度时显示实际百分比。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("installProgressBar")
        self.setFixedHeight(3)
        self.setTextVisible(False)
        self.setRange(0, 100)
        self.setValue(0)
        self._phase = 0
        from PyQt5.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self._phase = (self._phase + 6) % 100
        self.update()

    def start(self):
        if not self._timer.isActive():
            self._timer.start()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
        self.update()

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainter, QColor, QLinearGradient
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(tc("toggle_off")))

        if self.value() > 0:
            filled = int(w * self.value() / 100)
            p.fillRect(0, 0, filled, h, QColor(tc("accent_blue_alt")))
        elif self._timer.isActive():
            # 不确定态：一段亮色光带在暗槽中往返滑动
            span = max(24, w // 4)
            x = int((w - span) * self._phase / 100)
            grad = QLinearGradient(x, 0, x + span, 0)
            base = QColor(tc("accent_blue_alt"))
            dim = QColor(base)
            dim.setAlpha(40)
            grad.setColorAt(0.0, dim)
            grad.setColorAt(0.5, base)
            grad.setColorAt(1.0, dim)
            p.fillRect(x, 0, span, h, grad)
        p.end()


def _icon(svg_name: str, color_key: str, size: int = 18) -> QIcon:
    """按主题色渲染 icon/common/ 下的 SVG，返回 QIcon。"""
    path = common_icon_path(svg_name)
    if not path or not os.path.isfile(path):
        return QIcon()
    pix = SvgRenderer.render(path, size, mode="mono", color=tc(color_key))
    return QIcon(pix)


def _ribbon_group(label: str, widget: QComboBox) -> QWidget:
    """Ribbon 分组：上标签 + 下控件（设置项宽 140）。"""
    container = QWidget()
    container.setFixedWidth(140)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    lbl = QLabel(label)
    lbl.setObjectName("ribbonLabel")
    lbl.setAlignment(Qt.AlignCenter)
    layout.addWidget(lbl)
    layout.addWidget(widget)
    return container


def _combo(items: list[str], default: str) -> QComboBox:
    cb = QComboBox()
    cb.setObjectName("ribbonCombo")
    cb.addItems(items)
    idx = cb.findText(default)
    if idx >= 0:
        cb.setCurrentIndex(idx)
    cb.setFixedHeight(34)
    return cb


class ExportPreviewDialog(QDialog):
    """一辩稿导出预览弹窗（五态完整设计稿）。"""

    def __init__(self, content: str, side_label: str = "", parent=None):
        super().__init__(parent)
        self._content = content
        self._side_label = side_label

        self.setWindowTitle("导出文档")
        self.resize(1100, 720)
        self.setMinimumSize(700, 500)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)

        if parent:
            pg = parent.geometry()
            self.move(
                pg.x() + (pg.width() - self.width()) // 2,
                pg.y() + (pg.height() - self.height()) // 2,
            )

        self._font_name = "宋体"
        self._font_size = 12
        self._align = "两端对齐"
        self._indent = 2
        self._line_spacing = 1.5
        self._page_size = "A4"
        self._orientation = "纵向"

        self._web_view = None
        self._installer = None
        self._state = "wait"
        self._fail_reason = ""
        self._needs_restart = False  # 安装后当前进程不初始化 WebEngine，提示重启

        self._build_ui()
        self._apply_style()
        self._refresh_preview()
        state = "ready" if WebEngineInstaller.is_available() else "wait"
        self._set_state(state)
        _monitor_call("export_preview_dialog", "__init__", state)

    # ══════════════════════════════════════════════════════════
    #  UI 构建
    # ══════════════════════════════════════════════════════════

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(self._build_title_bar())
        main_layout.addWidget(self._build_ribbon())
        main_layout.addWidget(self._make_sep())
        main_layout.addWidget(self._build_preview_area(), stretch=1)
        main_layout.addWidget(self._make_sep())
        main_layout.addWidget(self._build_footer())

    @staticmethod
    def _make_sep() -> QFrame:
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setObjectName("exportPreviewSep")
        sep.setFixedHeight(1)
        return sep

    def _build_title_bar(self) -> TitleBar:
        bar = TitleBar(
            self, "", icon="",
            icon_path=common_icon_path("file.svg"),
            compact=True,
        )
        bar.setObjectName("exportTitleBar")
        bar.setFixedHeight(64)

        # 主标题 + 副标题（注入 TitleBar 菜单区，紧随图标）
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_main = QLabel("导出文档")
        title_main.setObjectName("exportTitleMain")
        title_main.setFont(QFont("Microsoft YaHei", 13, QFont.Medium))
        subtitle = self._side_label or "一辩稿"
        title_sub = QLabel(f"{subtitle} · 一辩稿")
        title_sub.setObjectName("exportTitleSub")
        title_sub.setFont(QFont("Microsoft YaHei", 10))
        title_box.addWidget(title_main)
        title_box.addWidget(title_sub)
        bar.get_menu_section().addLayout(title_box)
        return bar

    def _build_ribbon(self) -> QWidget:
        ribbon = QWidget()
        ribbon.setObjectName("exportPreviewRibbon")
        ribbon.setFixedHeight(76)
        layout = QHBoxLayout(ribbon)
        layout.setContentsMargins(24, 8, 24, 8)
        layout.setSpacing(8)

        self._cb_font_size = _combo(FONT_SIZES, "12")
        self._cb_font_size.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("字号", self._cb_font_size))

        self._cb_font_name = _combo(FONT_NAMES, "宋体")
        self._cb_font_name.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("字体", self._cb_font_name))

        self._cb_align = _combo(ALIGN_OPTIONS, "两端对齐")
        self._cb_align.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("对齐", self._cb_align))

        self._cb_indent = _combo(INDENT_OPTIONS, "2字符")
        self._cb_indent.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("缩进", self._cb_indent))

        self._cb_line_spacing = _combo(LINE_SPACING_OPTIONS, "1.5")
        self._cb_line_spacing.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("行距", self._cb_line_spacing))

        self._cb_page_size = _combo(PAGE_SIZE_OPTIONS, "A4")
        self._cb_page_size.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("纸张", self._cb_page_size))

        self._cb_orientation = _combo(ORIENTATION_OPTIONS, "纵向")
        self._cb_orientation.currentTextChanged.connect(self._on_format_changed)
        layout.addWidget(_ribbon_group("方向", self._cb_orientation))

        layout.addStretch()
        return ribbon

    def _build_preview_area(self) -> QWidget:
        area = QWidget()
        area.setObjectName("exportPreviewArea")
        layout = QVBoxLayout(area)
        layout.setContentsMargins(24, 12, 24, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._chip_label = QLabel("A4 · 纵向 · 100%")
        self._chip_label.setObjectName("previewChip")
        top.addWidget(self._chip_label, 0, Qt.AlignLeft)
        top.addStretch()
        self._success_pill = QLabel("✓ PyQtWebEngine 安装成功")
        self._success_pill.setObjectName("successPill")
        top.addWidget(self._success_pill, 0, Qt.AlignRight)

        self._restart_pill = QLabel("请重启应用后生效")
        self._restart_pill.setObjectName("restartPill")
        self._restart_pill.setVisible(False)
        top.addWidget(self._restart_pill, 0, Qt.AlignRight)
        layout.addLayout(top)

        self._content_stack = QStackedWidget()
        self._content_stack.setObjectName("previewContentStack")
        self._content_stack.addWidget(self._build_paper_page())
        self._content_stack.addWidget(self._build_info_card())
        layout.addWidget(self._content_stack, stretch=1)

        self._hint_label = QLabel(HINT_TEXT["wait"])
        self._hint_label.setObjectName("previewHint")
        layout.addWidget(self._hint_label, 0, Qt.AlignLeft)
        return area

    def _build_paper_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("paperPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        if WebEngineInstaller.is_available():
            self._create_web_view()
        if self._web_view is not None:
            layout.addWidget(self._web_view, stretch=1)
        else:
            self._paper_placeholder = QLabel("预览组件未安装")
            self._paper_placeholder.setObjectName("exportPreviewFallback")
            self._paper_placeholder.setAlignment(Qt.AlignCenter)
            layout.addWidget(self._paper_placeholder, stretch=1)
        return page

    def _create_web_view(self):
        try:
            from PyQt5.QtWebEngineWidgets import QWebEngineView
            view = QWebEngineView()
            view.setObjectName("exportPreviewWeb")
            view.setAttribute(Qt.WA_StyledBackground, True)
            # 不调用 page().setBackgroundColor(transparent)：透明背景走 GPU 合成，
            # 部分环境会挂起。深色外围改由 HTML 的 body_bg 提供。
            self._web_view = view
        except Exception:
            self._web_view = None

    def _build_info_card(self) -> QWidget:
        host = QWidget()
        host.setObjectName("infoCardHost")
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)

        card = AnimatedCard()
        card.setFixedWidth(660)
        self._card = card
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 20, 24, 20)
        card_layout.setSpacing(12)
        card_layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        self._card_icon = QLabel()
        self._card_icon.setObjectName("cardIcon")
        self._card_icon.setAlignment(Qt.AlignCenter)
        self._card_icon.setFixedHeight(32)
        card_layout.addWidget(self._card_icon)

        self._card_title = QLabel("需要安装 PyQtWebEngine 才能预览")
        self._card_title.setObjectName("cardTitle")
        self._card_title.setFont(QFont("Microsoft YaHei", 13, QFont.Medium))
        self._card_title.setAlignment(Qt.AlignCenter)
        card_layout.addWidget(self._card_title)

        self._card_desc = QLabel(
            "点击下方按钮安装预览组件，安装完成后即可查看与导出效果一致的页面预览。"
        )
        self._card_desc.setObjectName("cardDesc")
        self._card_desc.setWordWrap(True)
        self._card_desc.setAlignment(Qt.AlignCenter)
        card_layout.addWidget(self._card_desc)

        self._card_pages = QStackedWidget()
        self._card_pages.setObjectName("cardActionStack")
        self._card_pages.addWidget(self._build_wait_page())
        self._card_pages.addWidget(self._build_installing_page())
        self._card_pages.addWidget(self._build_fail_page())
        card_layout.addWidget(self._card_pages)

        host_layout.addWidget(card)
        return host

    def _build_wait_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        btn = QPushButton("点击安装 PyQtWebEngine")
        btn.setObjectName("installPrimary")
        btn.setFixedHeight(36)
        btn.setMinimumWidth(260)
        btn.setIcon(_icon("download.svg", "white", 16))
        btn.clicked.connect(self._on_install)
        self._btn_install = btn
        layout.addWidget(btn, 0, Qt.AlignHCenter)

        link = QPushButton("查看安装说明")
        link.setObjectName("textLink")
        link.setFlat(True)
        link.setCursor(Qt.PointingHandCursor)
        link.setIcon(_icon("link.svg", "accent_blue_alt", 14))
        link.clicked.connect(self._on_open_install_doc)
        layout.addWidget(link, 0, Qt.AlignHCenter)
        return page

    def _build_installing_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        slot = QWidget()
        slot.setObjectName("progressSlot")
        slot.setFixedHeight(34)
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(10, 0, 10, 0)
        slot_layout.setSpacing(8)
        spinner = SpinningIcon("spinner.svg", "accent_blue_alt", 16)
        self._spinner = spinner
        slot_layout.addWidget(spinner)
        self._progress_text = QLabel("正在安装 PyQtWebEngine…")
        self._progress_text.setObjectName("progressSlotText")
        slot_layout.addWidget(self._progress_text, stretch=1)
        self._percent_label = QLabel("0%")
        self._percent_label.setObjectName("progressPercent")
        slot_layout.addWidget(self._percent_label)
        layout.addWidget(slot)

        bar = IndeterminateBar()
        self._progress_bar = bar
        layout.addWidget(bar)

        cancel = QPushButton("取消安装")
        cancel.setObjectName("textLink")
        cancel.setFlat(True)
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self._on_cancel_install)
        layout.addWidget(cancel, 0, Qt.AlignHCenter)
        return page

    def _build_fail_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignHCenter | Qt.AlignTop)

        self._fail_label = QLabel("")
        self._fail_label.setObjectName("failReason")
        self._fail_label.setWordWrap(True)
        self._fail_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._fail_label)

        row = QHBoxLayout()
        row.setSpacing(12)
        row.setAlignment(Qt.AlignHCenter)
        retry = QPushButton("重试")
        retry.setObjectName("secondaryButton")
        retry.setFixedHeight(32)
        retry.setMinimumWidth(88)
        retry.clicked.connect(self._on_retry)
        row.addWidget(retry)

        manual = QPushButton("手动下载")
        manual.setObjectName("textLink")
        manual.setFlat(True)
        manual.setCursor(Qt.PointingHandCursor)
        manual.setIcon(_icon("link.svg", "accent_blue_alt", 14))
        manual.clicked.connect(self._on_open_install_doc)
        row.addWidget(manual)

        cancel = QPushButton("取消")
        cancel.setObjectName("textLink")
        cancel.setFlat(True)
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self._on_cancel_install)
        row.addWidget(cancel)
        layout.addLayout(row)
        return page

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("exportPreviewFooter")
        footer.setFixedHeight(80)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(2)
        left.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        name_row = QHBoxLayout()
        name_row.setAlignment(Qt.AlignLeft)
        name_row.setSpacing(6)
        check = QLabel()
        check.setPixmap(
            SvgRenderer.render(
                common_icon_path("check_mark.svg"), 14,
                mode="mono", color=tc("accent_green_hover"),
            )
        )
        name_row.addWidget(check)
        name = self._side_label or "一辩稿"
        full_name = f"{name}_一辩稿.docx"
        self._footer_name = QLabel(full_name)
        self._footer_name.setObjectName("footerFileName")
        self._footer_name.setToolTip(full_name)
        # 超长立场会超出页脚左区宽度：用省略号显示，完整名保留在 tooltip
        fm = QFontMetrics(self._footer_name.font())
        self._footer_name.setText(fm.elidedText(full_name, Qt.ElideRight, 640))
        name_row.addWidget(self._footer_name)
        left.addLayout(name_row)
        self._footer_status = QLabel(FOOTER_STATUS["wait"])
        self._footer_status.setObjectName("footerStatus")
        left.addWidget(self._footer_status)
        layout.addLayout(left, stretch=1)

        cancel = QPushButton("取消")
        cancel.setObjectName("footerBtnCancel")
        cancel.setFixedHeight(32)
        cancel.setMinimumWidth(88)
        cancel.clicked.connect(self.reject)

        pdf = QPushButton("导出 .pdf")
        pdf.setObjectName("footerBtnPdf")
        pdf.setFixedHeight(32)
        pdf.setMinimumWidth(108)
        pdf.clicked.connect(self._on_export_pdf)

        docx = QPushButton("导出 .docx")
        docx.setObjectName("footerBtnDocx")
        docx.setFixedHeight(32)
        docx.setMinimumWidth(120)
        docx.setIcon(_icon("download.svg", "white", 15))
        docx.clicked.connect(self._on_export_docx)

        layout.addWidget(cancel)
        layout.addWidget(pdf)
        layout.addWidget(docx)
        return footer

    # ══════════════════════════════════════════════════════════
    #  状态切换
    # ══════════════════════════════════════════════════════════

    def _set_state(self, state: str, reason: str = ""):
        self._state = state
        self._fail_reason = reason
        show_paper = state in ("ready", "success")
        self._content_stack.setCurrentIndex(0 if show_paper else 1)
        self._success_pill.setVisible(state == "success")
        self._restart_pill.setVisible(state == "success" and self._needs_restart)
        self._hint_label.setText(HINT_TEXT[state])
        self._footer_status.setText(FOOTER_STATUS[state])

        if not show_paper:
            if state == "wait":
                self._card_icon.setPixmap(
                    SvgRenderer.render(
                        common_icon_path("info.svg"), 28,
                        mode="mono", color=tc("accent_yellow_light"),
                    )
                )
                self._card_title.setText("需要安装 PyQtWebEngine 才能预览")
                load_err = WebEngineInstaller.last_error().split("\n")[0]
                if load_err:
                    # 组件文件在但加载失败（典型：引导器内置 PyQt5 缺少强依赖）
                    self._card_desc.setText(
                        f"预览组件加载失败：{load_err}\n"
                        "请更新到最新版本后重试安装。"
                    )
                else:
                    self._card_desc.setText(
                        "点击下方按钮安装预览组件，安装完成后即可查看与导出效果一致的页面预览。"
                    )
                self._card_pages.setCurrentIndex(0)
            elif state == "installing":
                self._card_icon.setPixmap(
                    SvgRenderer.render(
                        common_icon_path("info.svg"), 28,
                        mode="mono", color=tc("accent_yellow_light"),
                    )
                )
                self._card_title.setText("正在安装 PyQtWebEngine")
                self._card_desc.setText(
                    "正在配置预览组件，请稍候。完成后将自动开启页面预览。"
                )
                self._card_pages.setCurrentIndex(1)
            else:
                self._card_icon.setPixmap(
                    SvgRenderer.render(
                        common_icon_path("alert.svg"), 28,
                        mode="mono", color=tc("accent_red"),
                    )
                )
                self._card_title.setText("安装失败")
                self._card_desc.setText("下载失败：网络超时 / 版本不匹配 / 解压失败")
                self._fail_label.setText(reason or "未知原因")
                self._card_pages.setCurrentIndex(2)

        if show_paper:
            # 安装刚完成时不在此进程创建 WebEngineView（首次初始化会卡死主线程），
            # 只显示重启提示；重启后由启动流程加载 WebEngine。
            if self._needs_restart:
                if getattr(self, "_paper_placeholder", None) is not None:
                    self._paper_placeholder.setText(
                        "PyQtWebEngine 已安装\n请重启应用后即可预览"
                    )
            else:
                if self._web_view is None:
                    self._create_web_view()
                self._refresh_preview()
        else:
            self._animate_card_height(self._measure_card_height())

        # 旋转 spinner 与进度条流光只在安装中态运行，其余状态停止省资源
        if state == "installing":
            self._spinner.start()
            self._progress_bar.start()
        else:
            self._spinner.stop()
            self._progress_bar.stop()

        _monitor_call("export_preview_dialog", "_set_state", state)

    def _measure_card_height(self) -> int:
        """按当前卡片内容与布局间距动态计算所需高度（带上下限钳制）。"""
        layout = self._card.layout()
        if layout is None:
            return self._card.cardHeight
        hint = layout.sizeHint().height()
        # 预览区可用高度上限：留出 chip 与底部提示行的空间
        preview_h = self._content_stack.height()
        max_h = max(200, preview_h - 32) if preview_h > 0 else 360
        return max(200, min(max_h, hint))

    def _animate_card_height(self, target: int):
        """平滑过渡卡片高度；首帧或目标未变时直接设置。"""
        current = self._card.cardHeight
        if abs(current - target) < 2:
            return
        anim = QPropertyAnimation(self._card, b"cardHeight", self)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.start()
        self._card_anim = anim  # 保持引用，防止被 GC 提前回收
        _monitor_call("export_preview_dialog", "_animate_card_height", target)

    # ══════════════════════════════════════════════════════════
    #  格式响应
    # ══════════════════════════════════════════════════════════

    def _on_format_changed(self):
        self._font_size = int(self._cb_font_size.currentText())
        self._font_name = self._cb_font_name.currentText()
        self._align = self._cb_align.currentText()
        indent_text = self._cb_indent.currentText()
        self._indent = int(indent_text.replace("字符", "")) if "字符" in indent_text else 0
        self._line_spacing = float(self._cb_line_spacing.currentText())
        self._page_size = self._cb_page_size.currentText()
        self._orientation = self._cb_orientation.currentText()
        self._chip_label.setText(
            f"{self._page_size} · {self._orientation} · 100%"
        )
        self._refresh_preview()
        _monitor_call("export_preview_dialog", "_on_format_changed")

    def _preview_kwargs(self) -> dict:
        return dict(
            content=self._content, side_label=self._side_label,
            font_name=self._font_name, font_size=self._font_size,
            align=self._align, indent_chars=self._indent,
            line_spacing=self._line_spacing, page_size=self._page_size,
            orientation=self._orientation,
        )

    def _refresh_preview(self):
        if self._web_view is None:
            return
        kwargs = self._preview_kwargs()
        kwargs["body_bg"] = tc("crust")
        html = generate_preview_html(**kwargs)
        self._web_view.setHtml(html, QUrl("about:blank"))
        _monitor_call("export_preview_dialog", "_refresh_preview")

    # ══════════════════════════════════════════════════════════
    #  安装流程
    # ══════════════════════════════════════════════════════════

    def _on_install(self):
        self._set_state("installing")
        self._progress_bar.setValue(0)
        self._percent_label.setText("0%")
        self._installer = WebEngineInstaller(self)
        self._installer.stageChanged.connect(self._progress_text.setText)
        self._installer.progressChanged.connect(self._on_install_progress)
        self._installer.succeeded.connect(self._on_install_succeeded)
        self._installer.failed.connect(self._on_install_failed)
        self._installer.start()
        _monitor_call("export_preview_dialog", "_on_install")

    def _on_install_progress(self, percent: int, message: str):
        self._progress_bar.setValue(percent)
        self._percent_label.setText(f"{percent}%")
        self._progress_text.setText(message.split("  ")[0])
        _monitor_call("export_preview_dialog", "_on_install_progress", str(percent))

    def _on_install_succeeded(self, message: str):
        # 关键：不在此进程创建 QWebEngineView。首次初始化会加载大量 DLL/资源，
        # 与全局 audit hook 叠加导致主线程卡死（约 90s 后被崩溃监控误判退出）。
        self._needs_restart = True
        self._set_state("success")
        _monitor_call("export_preview_dialog", "_on_install_succeeded", message)

    def _on_install_failed(self, reason: str):
        self._set_state("fail", reason)
        _monitor_call("export_preview_dialog", "_on_install_failed", reason, False)

    def _on_cancel_install(self):
        if self._installer is not None:
            self._installer.cancel()
            self._installer = None
        self._set_state("wait")
        _monitor_call("export_preview_dialog", "_on_cancel_install")

    def _on_retry(self):
        self._on_install()
        _monitor_call("export_preview_dialog", "_on_retry")

    def _on_open_install_doc(self):
        QDesktopServices.openUrl(QUrl(PYPI_WEBENGINE_URL))
        _monitor_call("export_preview_dialog", "_on_open_install_doc", PYPI_WEBENGINE_URL)

    # ══════════════════════════════════════════════════════════
    #  导出
    # ══════════════════════════════════════════════════════════

    @trace_feature("导出DOCX")
    def _on_export_docx(self):
        default_name = f"{self._side_label}_一辩稿.docx" if self._side_label else "一辩稿.docx"
        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出为 .docx", default_name, "Word 文档 (*.docx)",
        )
        if not filepath:
            return
        try:
            export_to_docx(filepath=filepath, **self._preview_kwargs())
            QMessageBox.information(self, "导出成功", f"已导出至:\n{filepath}")
            _monitor_call("export_preview_dialog", "_on_export_docx", filepath)
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"导出 .docx 时出错:\n{e}")
            _monitor_call("export_preview_dialog", "_on_export_docx", str(e), False)

    @trace_feature("导出PDF")
    def _on_export_pdf(self):
        default_name = f"{self._side_label}_一辩稿.pdf" if self._side_label else "一辩稿.pdf"
        filepath, _ = QFileDialog.getSaveFileName(
            self, "导出为 .pdf", default_name, "PDF 文档 (*.pdf)",
        )
        if not filepath:
            return
        try:
            export_to_pdf(filepath=filepath, **self._preview_kwargs())
            QMessageBox.information(self, "导出成功", f"已导出至:\n{filepath}")
            _monitor_call("export_preview_dialog", "_on_export_pdf", filepath)
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"导出 .pdf 时出错:\n{e}")
            _monitor_call("export_preview_dialog", "_on_export_pdf", str(e), False)

    # ══════════════════════════════════════════════════════════
    #  主题
    # ══════════════════════════════════════════════════════════

    def _apply_style(self):
        """加载 QSS 模板并替换 @key@ 占位符。"""
        qss_path = get_resource_path("style/qss_templates/export_preview.qss")
        if not os.path.isfile(qss_path):
            return
        with open(qss_path, "r", encoding="utf-8") as f:
            qss = f.read()

        def _replace(m):
            key = m.group(1)
            return tc(key) or "#FFFFFF"

        self.setStyleSheet(re.sub(r'@(\w+)@', _replace, qss))
        _monitor_call("export_preview_dialog", "_apply_style")
