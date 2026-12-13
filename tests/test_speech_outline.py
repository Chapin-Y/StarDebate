# -*- coding: utf-8 -*-
"""稿纸流大纲解析器单测（纯逻辑，不需要 Qt）。"""

import pytest

from workers.authoring.speech_editor.outline import (
    build_outline_context,
    format_duration,
    insert_titles_by_blank_lines,
    insert_titles_by_names,
    move_section,
    outline_paragraphs,
    parse_outline,
    strip_heading_marks,
)

SAMPLE = (
    "# 开篇立论\n\n主席、评委。\n\n第二段。\n\n"
    "# 定义阐释\n\n所谓举证责任。\n\n"
    "## 核心争议\n\n第一个分水岭。\n\n"
    "# 结语\n\n谢谢。"
)


def test_parse_numbers_and_levels():
    outline = parse_outline(SAMPLE)
    assert [s.number for s in outline.sections] == ["01", "02", "02.1", "03"]
    assert [s.level for s in outline.sections] == [1, 1, 2, 1]
    assert outline.has_headings is True


def test_ids_are_chinese_titles_and_deduped():
    outline = parse_outline("# 论点\n\n甲\n\n# 论点\n\n乙")
    assert [s.id for s in outline.sections] == ["论点", "论点-2"]


def test_body_excludes_heading_line_and_counts_chars():
    outline = parse_outline(SAMPLE)
    first = outline.sections[0]
    assert first.body.strip() == "主席、评委。\n\n第二段。"
    # 字数只数正文，不含标题文字
    assert first.char_count == len("主席、评委。第二段。")
    assert outline.sections[3].char_count == len("谢谢。")


def test_section_at_and_find():
    outline = parse_outline(SAMPLE)
    assert outline.find("核心争议") is outline.sections[2]
    assert outline.section_at(0).id == "开篇立论"
    assert outline.section_at(SAMPLE.index("谢谢")) is not None


def test_no_headings_flags_untitled():
    outline = parse_outline("第一段\n\n第二段")
    assert outline.has_headings is False
    assert outline.untitled_blocks == 2
    assert outline.preamble.startswith("第一段")


def test_strip_heading_marks_removes_hashes_only():
    cleaned = strip_heading_marks(SAMPLE)
    assert "#" not in cleaned
    assert "开篇立论" in cleaned and "核心争议" in cleaned
    # 正文内容一字不少
    assert "主席、评委。" in cleaned


def test_outline_context_is_compact_and_excludes_body():
    # 用真实体量（≈2000 字正文）验证压缩比：常驻上下文只给大纲
    long_body = "我方认为，这一命题成立的理由如次。" * 40
    long_text = (
        "# 开篇立论\n\n" + long_body + "\n\n"
        "# 定义阐释\n\n" + long_body + "\n\n"
        "## 核心争议\n\n" + long_body + "\n\n"
        "# 结语\n\n" + long_body
    )
    ctx = build_outline_context(parse_outline(long_text), current_id="定义阐释")
    assert "[开篇立论]" in ctx
    assert "←当前" in ctx
    # 关键：常驻上下文不得包含正文
    assert "我方认为" not in ctx
    # 压缩到全文的 10% 以下
    assert len(ctx) * 10 < len(long_text)


def test_context_without_headings_says_unstructured():
    ctx = build_outline_context(parse_outline("只有正文"))
    assert "尚未结构化" in ctx


def test_outline_paragraphs_shape_matches_legacy_contract():
    paragraphs = outline_paragraphs(parse_outline(SAMPLE))
    assert [p["id"] for p in paragraphs] == ["开篇立论", "定义阐释", "核心争议", "结语"]
    for item in paragraphs:
        assert set(("id", "slug", "node_name", "texts")) <= set(item)
        assert isinstance(item["texts"], list)


def test_outline_paragraphs_falls_back_to_para_n():
    paragraphs = outline_paragraphs(parse_outline("第一段\n\n第二段"))
    assert [p["id"] for p in paragraphs] == ["para_1", "para_2"]


def test_move_section_swaps_neighbours():
    text = "# A\n\n甲。\n\n# B\n\n乙。\n\n# C\n\n丙。"
    moved, pos = move_section(text, "B", 1)
    assert moved.index("# A") < moved.index("# C") < moved.index("# B")
    assert moved[pos:pos + 3] == "# B"


def test_move_section_at_boundary_is_noop():
    text = "# A\n\n甲。\n\n# B\n\n乙。"
    moved, pos = move_section(text, "A", -1)
    assert moved == text
    assert pos == 0


def test_move_section_refuses_cross_parent_swap():
    text = "# A\n\n甲。\n\n## A1\n\n一。\n\n# B\n\n乙。\n\n## B1\n\n二。"
    # 二级节不能跨父级与另一个一级节交换
    moved, _pos = move_section(text, "A1", 1)
    assert moved == text


def test_insert_titles_by_names_inserts_headings():
    result = insert_titles_by_names("甲段\n\n乙段", ["开场", "结语"])
    assert result.startswith("# 开场")
    assert "# 结语" in result
    assert "甲段" in result and "乙段" in result


def test_insert_titles_by_blank_lines_numbers_blocks():
    result = insert_titles_by_blank_lines("一\n\n二\n\n三")
    assert "# 段落1" in result and "# 段落3" in result
    assert parse_outline(result).has_headings is True


def test_format_duration():
    assert format_duration(250, 250) == "1:00"
    assert format_duration(0, 250) == "0:00"
    assert format_duration(100, 0) == "0:24"  # 非法语速回退 250


@pytest.mark.parametrize("text", ["", "# 只有标题", "## 二级开头"])
def test_parse_degenerate_inputs(text):
    outline = parse_outline(text)
    assert outline.total_chars >= 0
    if text.strip() == "# 只有标题":
        assert outline.sections[0].number == "01"
