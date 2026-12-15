# -*- coding: utf-8 -*-
"""全局默认字体（components/theme/app_font.py）回归契约。

验证「一劳永逸」的字体兜底链路：
  1. apply_global_font() 后 QApplication 默认字体为 HarmonyOS Sans SC 11pt；
  2. 新建顶层窗口的裸 QLabel 自动继承全局字体（无需窗口自己写 font-family）；
  3. StarButton 内部文字标签跟随全局字体族，不再写死微软雅黑；
  4. 显式 setFont(Consolas) 的等宽控件不被全局字体覆盖。
"""

import pytest
from PyQt5.QtGui import QFont, QFontInfo
from PyQt5.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout, QWidget

from components.theme.app_font import (
    UI_FONT_FAMILIES,
    UI_FONT_POINT_SIZE,
    apply_global_font,
)
from components.widgets.star_button import StarButton


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def global_font(qapp):
    """重新应用全局字体，测试结束后恢复原字体，避免污染其他测试。"""
    saved = QFont(qapp.font())
    apply_global_font(qapp)
    yield qapp
    qapp.setFont(saved)


def test_application_default_font(global_font):
    app = global_font
    assert QFontInfo(app.font()).family() == "HarmonyOS Sans SC"
    assert app.font().pointSize() == UI_FONT_POINT_SIZE == 11
    assert UI_FONT_FAMILIES == ["HarmonyOS Sans SC", "Microsoft YaHei"]
    assert app.font().families() == UI_FONT_FAMILIES


def test_new_window_inherits_global_font(global_font):
    dlg = QDialog()
    label = QLabel("尚未打开辩论项目", dlg)
    lay = QVBoxLayout(dlg)
    lay.addWidget(label)
    assert QFontInfo(label.font()).family() == "HarmonyOS Sans SC"
    assert label.font().pointSize() == UI_FONT_POINT_SIZE
    dlg.deleteLater()


def test_star_button_follows_global_font(global_font):
    btn = StarButton("打开项目")
    assert QFontInfo(btn._text_label.font()).family() == "HarmonyOS Sans SC"
    assert btn._text_label.font().pointSize() == 12
    btn.deleteLater()


def test_explicit_consolas_not_overridden(global_font):
    widget = QWidget()
    mono = QLabel("diff", widget)
    mono.setFont(QFont("Consolas", 10))
    # offscreen 平台的字体库可能不含 Consolas，这里校验"请求的字体族未被覆盖"
    assert mono.font().family() == "Consolas"
    assert mono.font().pointSize() == 10
    widget.deleteLater()
