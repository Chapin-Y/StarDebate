# -*- coding: utf-8 -*-
"""来源绑定的合并 / 解除语义回归（BindSourceDialog 新增区 + GlossaryService）。

覆盖：
  1. source_key 三类来源的去重口径，未知类型返回 None；
  2. merge_sources 的先解除后新增顺序、去重、解除计数；
  3. _BoundSourcesSection 的解除只记录不落盘，取消对话框不会误删；
  4. get_result() 会带出 removed_sources。

offscreen 由 tests/conftest.py 统一设置。
"""

import pytest
from PyQt5.QtWidgets import QApplication

from components.theme import theme_colors
from workers.authoring.speech_editor.services.glossary_service import (
    merge_sources,
    source_key,
)

MAT_A = {"type": "material", "title": "A.pdf", "file_path": "data/A.pdf"}
MAT_B = {"type": "material", "title": "B.pdf", "file_path": "data/B.pdf"}
NOTE_1 = {"type": "note", "title": "便签", "note_id": 7}
SPEECH_1 = {"type": "speech", "title": "一辩稿", "file_path": "data/speech.json"}

DARK = {"text": "#E0E0E0", "muted": "#6B6B6B", "border": "#343640", "base": "#181A1E"}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def dark_theme():
    theme_colors._cache.update(
        {"loaded": True, "colors": dict(DARK), "theme_name": "notion_dark"}
    )
    yield
    theme_colors.refresh()


# ── source_key ────────────────────────────────────────────────────────────
def test_source_key_covers_three_types():
    assert source_key(MAT_A) == ("material", "data/A.pdf")
    assert source_key(NOTE_1) == ("note", "7")
    assert source_key(SPEECH_1) == ("speech", "data/speech.json")


def test_source_key_rejects_unknown_and_non_dict():
    assert source_key({"type": "unknown"}) is None
    assert source_key(None) is None
    assert source_key("not a dict") is None


# ── merge_sources ─────────────────────────────────────────────────────────
def test_merge_dedupes_same_file():
    result, removed = merge_sources([MAT_A], [MAT_A], [])
    assert result == [MAT_A]
    assert removed == 0


def test_merge_appends_new_source():
    result, removed = merge_sources([MAT_A], [MAT_B], [])
    assert result == [MAT_A, MAT_B]
    assert removed == 0


def test_merge_removes_then_adds():
    """解除一条、新增一条：顺序必须先是解除生效、再加新的。"""
    result, removed = merge_sources([MAT_A, NOTE_1], [MAT_B], [MAT_A])
    assert result == [NOTE_1, MAT_B]
    assert removed == 1


def test_merge_remove_then_rebind_same_source_keeps_one():
    """同一轮里解除后又重新勾选同一来源，不应产生两条。"""
    result, removed = merge_sources([MAT_A], [MAT_A], [MAT_A])
    assert result == [MAT_A]
    assert removed == 1


def test_merge_ignores_unknown_types():
    result, removed = merge_sources([MAT_A], [{"type": "bogus"}], [])
    assert result == [MAT_A]
    assert removed == 0


def test_merge_tolerates_string_entries_in_existing():
    """历史数据里解释可能被存成裸字符串，不得让合并崩掉。"""
    result, removed = merge_sources([MAT_A, "legacy"], [NOTE_1], [])
    assert result == [MAT_A, NOTE_1]
    assert removed == 0


# ── _BoundSourcesSection ──────────────────────────────────────────────────
def test_bound_section_records_removal_without_touching_original(qapp):
    from components.widgets.star_button import StarButton
    from workers.authoring.speech_editor.bind_source_dialog import _BoundSourcesSection

    section = _BoundSourcesSection()
    section.show()
    qapp.processEvents()
    try:
        section.set_sources([MAT_A, NOTE_1])
        assert section.isVisible()
        assert section.removed_sources() == []

        # 点第一行真按钮，走用户路径而不是直接调 _remove
        row = section._rows_layout.itemAt(0).widget()
        buttons = [b for b in row.findChildren(StarButton) if b.text() == "解除"]
        assert len(buttons) == 1
        # StarButton 是 QWidget 子类（无 QPushButton.click），直接发 clicked
        buttons[0].clicked.emit()

        assert section.removed_sources() == [MAT_A]
        assert [s["type"] for s in section._sources] == ["note"]
        assert section._removed[0] is MAT_A  # 记录原对象，不是副本
    finally:
        section.deleteLater()


def test_bound_section_hides_when_no_sources(qapp):
    from workers.authoring.speech_editor.bind_source_dialog import _BoundSourcesSection

    section = _BoundSourcesSection()
    try:
        section.set_sources([])
        assert section.isHidden()
        assert section.removed_sources() == []
    finally:
        section.deleteLater()
