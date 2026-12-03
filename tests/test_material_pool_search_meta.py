"""search_meta 纯函数回归测试（资料库检索页/详情页共用逻辑）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workers.materials.material_pool import search_meta as sm


def _item(**kw):
    base = {
        "title": "普通资料",
        "file": "普通资料.docx",
        "rel_path": "普通资料.docx",
        "score": 5.0,
        "ai_score": None,
        "summary": "",
        "snippet": "",
        "meta": {"mtime": 0, "size": 1024},
    }
    base.update(kw)
    return base


# ── 来源分类 ──────────────────────────────────────────────

def test_classify_ai_wins_even_when_title_matches():
    item = _item(title="熬夜是现代人的药", ai_score=0.95)
    assert sm.classify_source(item, "熬夜") == sm.SOURCE_AI


def test_classify_zero_ai_score_falls_back():
    item = _item(title="熬夜是现代人的药", ai_score=0.0)
    assert sm.classify_source(item, "熬夜") == sm.SOURCE_FULLTEXT


def test_classify_fulltext_by_file_name():
    item = _item(title="开篇稿", file="熬夜是现代人的药.docx")
    assert sm.classify_source(item, "熬夜是现代人的药") == sm.SOURCE_FULLTEXT


def test_classify_fulltext_requires_all_terms():
    item = _item(title="熬夜的心理补偿")
    assert sm.classify_source(item, "熬夜 心理补偿") == sm.SOURCE_FULLTEXT
    assert sm.classify_source(item, "熬夜 毒品类比") == sm.SOURCE_BM25


def test_classify_bm25_default():
    item = _item(title="无关标题", score=3.2)
    assert sm.classify_source(item, "熬夜") == sm.SOURCE_BM25


def test_count_sources_sums_to_total():
    items = [
        _item(title="a", ai_score=0.8),
        _item(title="熬夜是现代人的药"),
        _item(title="b", score=2.0),
    ]
    counts = sm.count_sources(items, "熬夜")
    assert sum(counts.values()) == len(items)
    assert counts[sm.SOURCE_AI] == 1


def test_source_badge_text():
    assert sm.source_badge(_item(ai_score=0.971), "x") == "AI 0.97"
    assert sm.source_badge(_item(title="熬夜"), "熬夜") == "全文命中"
    assert sm.source_badge(_item(score=5.4321), "无关") == "BM25 5.43"
    assert sm.source_badge(_item(score=38.2), "无关") == "BM25 38"


# ── 归一化 / 排序 / 筛选 / 分页 ───────────────────────────

def test_normalize_bm25_uses_group_max():
    items = [_item(rel_path="a", score=10), _item(rel_path="b", score=5)]
    norm = sm.normalize_bm25(items)
    assert norm["a"] == 1.0
    assert norm["b"] == 0.5


def test_sort_relevance_prefers_ai():
    low = _item(rel_path="low", score=9.0, ai_score=None)
    high = _item(rel_path="high", score=1.0, ai_score=0.9)
    ordered = sm.sort_results([low, high], sm.SORT_RELEVANCE)
    assert ordered[0]["rel_path"] == "high"


def test_sort_bm25_and_mtime():
    a = _item(rel_path="a", score=3, meta={"mtime": 100})
    b = _item(rel_path="b", score=8, meta={"mtime": 200})
    assert [i["rel_path"] for i in sm.sort_results([a, b], sm.SORT_BM25)] == ["b", "a"]
    assert [i["rel_path"] for i in sm.sort_results([a, b], sm.SORT_MTIME)] == ["b", "a"]


def test_filter_results_modes():
    ai = _item(rel_path="ai", ai_score=0.7)
    kw = _item(rel_path="kw", title="熬夜")
    items = [ai, kw]
    assert len(sm.filter_results(items, "all", "熬夜")) == 2
    assert [i["rel_path"] for i in sm.filter_results(items, "ai", "熬夜")] == ["ai"]
    assert [i["rel_path"] for i in sm.filter_results(items, "keyword", "熬夜")] == ["kw"]


def test_paginate_clamps_and_counts():
    items = [_item(rel_path=str(i)) for i in range(25)]
    page, pages = sm.paginate(items, 0, 10)
    assert pages == 3 and len(page) == 10
    page2, pages2 = sm.paginate(items, 99, 10)
    assert pages2 == 3 and len(page2) == 5


# ── 建议 / 标签 ───────────────────────────────────────────

def test_build_suggestions_shape():
    items = [
        _item(title="熬夜的心理补偿机制"),
        _item(title="长期熬夜与催发熬夜区别"),
        _item(title="反方 熬夜是毒品类比"),
    ]
    suggestions = sm.build_suggestions(items, "熬夜", limit=4)
    assert suggestions
    assert len(suggestions) <= 4
    assert all(s.startswith("熬夜") for s in suggestions)
    assert len(set(suggestions)) == len(suggestions)


def test_build_suggestions_empty_without_items():
    assert sm.build_suggestions([], "熬夜") == []


def test_extract_tags_limit_and_no_duplicates():
    item = _item(title="熬夜的心理补偿机制", summary="熬夜 心理补偿 健康代价")
    tags = sm.extract_tags(item, "熬夜", limit=4)
    assert tags and len(tags) <= 4
    assert len(set(tags)) == len(tags)
    assert "熬夜" in tags


# ── 统计 / 格式化 ─────────────────────────────────────────

def test_render_sort_label_degrades_without_ai():
    assert sm.render_sort_label(sm.SORT_RELEVANCE, True) == "混合(AI+BM25)"
    assert sm.render_sort_label(sm.SORT_RELEVANCE, False) == "关键词(BM25)"
    assert sm.render_sort_label(sm.SORT_MTIME, True) == "修改时间"


def test_format_duration_and_size():
    assert sm.format_duration(421) == "0.42 s"
    assert sm.format_duration(None) == ""
    assert sm.format_size(485) == "485 B"
    assert sm.format_size(2048) == "2 KB"
    assert sm.format_size(3 * 1048576) == "3.0 MB"
    assert sm.format_size(0) == ""


# ── 高亮 ──────────────────────────────────────────────────

def test_highlight_html_wraps_and_escapes():
    out = sm.highlight_html("<熬夜> 的心���", ["熬夜"], "#2E6DDE")
    assert "&lt;" in out and "&gt;" in out
    assert '<span style="color:#2E6DDE;font-weight:600;">熬夜</span>' in out


def test_highlight_html_no_terms_returns_escaped_plain():
    assert sm.highlight_html("a<b", [], "#000") == "a&lt;b"


def test_highlight_html_overlap_prefers_longest():
    out = sm.highlight_html("熬夜是现代人的药", ["药", "现代人的药"], "#000")
    assert out.count("<span") == 1
    assert "现代人的药</span>" in out


def test_highlight_terms_includes_whole_query():
    terms = sm.highlight_terms("熬夜 心理补偿")
    assert "熬夜心理补偿" in terms


# ── 结构契约 ──────────────────────────────────────────────

def test_module_has_no_qt_dependency():
    """纯函数模块不得 import PyQt，保证可在无 GUI 环境单测。"""
    source = open(sm.__file__, encoding="utf-8").read()
    assert "PyQt" not in source
    assert json.dumps(sm.SOURCE_LABELS, ensure_ascii=False)
