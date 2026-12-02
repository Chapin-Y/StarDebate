# -*- coding: utf-8 -*-
"""paragraph_manager 纯函数的 golden 回归

`workers/authoring/speech_editor/paragraph_manager.py` 是对外契约（被 plugins/debate_claw
直接 import），路径与 6 个公开函数签名冻结不动。本测试锁定其输出，防止阶段 1
在 manager 侧改动调用方式时把语义带偏。
"""

import json
import os

import pytest

from tests.harness.speech_record import leaf_slugs_from_tree
from workers.authoring.speech_editor.paragraph_manager import (
    find_paragraph_by_id,
    get_paragraph_context,
    rebuild_content_from_paragraphs,
    split_content_to_paragraphs,
    update_paragraph_text,
)

CASES = (
    "speech_pro_tree.json",
    "speech_empty.json",
    "speech_legacy_glossary_notree.json",
    "speech_type_mismatch.json",
)


def _content_and_slugs(fixtures_dir, fname):
    with open(os.path.join(fixtures_dir, fname), "r", encoding="utf-8") as f:
        data = json.load(f)
    content = data.get("content", "")
    tree = data.get("structure_tree")
    return content, leaf_slugs_from_tree(tree if isinstance(tree, list) else [])


@pytest.mark.parametrize("fname", CASES)
def test_split_with_tree(fixtures_dir, golden_checker, fname):
    """有结构树：按叶子节点比例切分的输出形态。"""
    content, leaf_slugs = _content_and_slugs(fixtures_dir, fname)
    golden_checker(
        f"split_tree_{os.path.splitext(fname)[0]}.json",
        split_content_to_paragraphs(content, leaf_slugs),
        fmt_error=f"[{fname}] 有树切分结果漂移",
    )


@pytest.mark.parametrize("fname", CASES)
def test_split_without_tree(fixtures_dir, golden_checker, fname):
    """无结构树：按空行切分为 para_1 / para_2 ... 的后备方案。"""
    content, _ = _content_and_slugs(fixtures_dir, fname)
    golden_checker(
        f"split_notree_{os.path.splitext(fname)[0]}.json",
        split_content_to_paragraphs(content, None),
        fmt_error=f"[{fname}] 无树切分结果漂移",
    )


@pytest.mark.parametrize("fname", CASES)
def test_rebuild_is_stable_under_second_split(fixtures_dir, golden_checker, fname):
    """split -> rebuild -> split 的收敛性：第二次切分必须与第一次一致。

    这是 .stardebate 导出/导入链路不产生段落抖动的关键不变量。
    """
    content, leaf_slugs = _content_and_slugs(fixtures_dir, fname)
    first = split_content_to_paragraphs(content, leaf_slugs)
    rebuilt = rebuild_content_from_paragraphs(first)
    second = split_content_to_paragraphs(rebuilt, leaf_slugs)

    golden_checker(
        f"rebuild_stable_{os.path.splitext(fname)[0]}.json",
        {"rebuilt": rebuilt, "second_split": second, "converged": second == first},
        fmt_error=f"[{fname}] 切分-重建不收敛",
    )


@pytest.mark.parametrize("fname", CASES)
def test_paragraph_context_text(fixtures_dir, golden_checker, fname):
    """AI 上下文摘要文本（注入 system prompt，逐字符敏感）。"""
    content, leaf_slugs = _content_and_slugs(fixtures_dir, fname)
    golden_checker(
        f"context_{os.path.splitext(fname)[0]}.json",
        get_paragraph_context(split_content_to_paragraphs(content, leaf_slugs)),
        fmt_error=f"[{fname}] 段落摘要文本漂移",
    )


def test_find_and_update_paragraph(fixtures_dir):
    """按 id/slug 命中与未命中时的追加行为（update_paragraph_text L211-222）。"""
    content, leaf_slugs = _content_and_slugs(fixtures_dir, "speech_pro_tree.json")
    paragraphs = split_content_to_paragraphs(content, leaf_slugs)

    target_id = paragraphs[0]["id"]
    assert find_paragraph_by_id(paragraphs, target_id) is paragraphs[0]
    assert find_paragraph_by_id(paragraphs, "不存在的段落id") is None

    updated = update_paragraph_text(paragraphs, target_id, ["替换后的第一句。"])
    assert updated is paragraphs, "update_paragraph_text 是原地修改并返回同一列表"
    assert updated[0]["texts"] == ["替换后的第一句。"]

    appended = update_paragraph_text(paragraphs, "brand_new_id", ["新段落"])
    assert appended[-1]["id"] == "brand_new_id"
    assert appended[-1]["node_name"] == "brand_new_id", "未命中时 node_name 回退为 id"
