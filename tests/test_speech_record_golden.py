# -*- coding: utf-8 -*-
"""speech_editor 落盘语义的 golden 回归（重构安全网的主体）

覆盖 5 种真实存在的稿件形态，每种产出两份基线：
- ``*_load.json``       读取后的四容器状态（_load_speech_data 的产物）
- ``*_roundtrip.json``  读取 -> 保存 后最终落盘结构（_on_save_speech 的产物）

阶段 1 把状态搬进 SpeechEditorModel 后，本测试改用真实 model 产出同名 payload，
基线文件**不得改动**；一旦 diff 不为空即说明重构改变了行为。
"""

import json
import os

import pytest

from tests.harness.speech_record import (
    SPEECH_RECORD_KEYS,
    leaf_slugs_from_tree,
    legacy_load_state,
    round_trip,
    speech_filename_for,
)

# (fixture 文件名, 形态说明)
CASES = [
    ("speech_pro_tree.json", "有结构树 + 新格式术语表已绑定三类来源 + 关键词卡片"),
    ("speech_empty.json", "空稿冷路径"),
    ("speech_legacy_glossary_notree.json", "无结构树 + 旧格式 str 术语表 + 缺 paragraphs 字段"),
    ("speech_type_mismatch.json", "paragraphs/custom_glossary/keywords 类型全错的历史脏数据"),
    ("speech_non_json.json", "扩展名 .json 但内容是纯文本（本机真实项目 6 个里有 1 个）"),
]


def _fixture_leaf_slugs(fixtures_dir, fname):
    path = os.path.join(fixtures_dir, fname)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    tree = data.get("structure_tree")
    return leaf_slugs_from_tree(tree if isinstance(tree, list) else [])


@pytest.mark.parametrize("fname,desc", CASES)
def test_load_state_matches_golden(fixtures_dir, golden_checker, fname, desc):
    """读取语义基线：字段提取、类型过滤、段落兜底三项不得漂移。"""
    speech_file = os.path.join(fixtures_dir, fname)
    leaf_slugs = _fixture_leaf_slugs(fixtures_dir, fname)

    state = legacy_load_state(speech_file, leaf_slugs)

    golden_checker(
        f"{os.path.splitext(fname)[0]}_load.json",
        state,
        fmt_error=f"[{fname}] {desc} —— 读取状态与 golden 基线不一致",
    )


@pytest.mark.parametrize("fname,desc", CASES)
def test_roundtrip_matches_golden(fixtures_dir, golden_checker, fname, desc):
    """读取 -> 保存 往返基线，同时锁定字段顺序与两个既有行为。"""
    speech_file = os.path.join(fixtures_dir, fname)
    leaf_slugs = _fixture_leaf_slugs(fixtures_dir, fname)
    structure_data = _fixture_structure(fixtures_dir, fname)

    record = round_trip(speech_file, leaf_slugs, structure_data)

    # 落盘字段集合与顺序必须与 _on_save_speech L1009-1015 一致
    assert list(record.keys()) == list(SPEECH_RECORD_KEYS), (
        f"[{fname}] speech_data 字段顺序/集合变了：{list(record.keys())}"
    )

    golden_checker(
        f"{os.path.splitext(fname)[0]}_roundtrip.json",
        record,
        fmt_error=f"[{fname}] {desc} —— 往返结果与 golden 基线不一致",
    )


def _fixture_structure(fixtures_dir, fname):
    path = os.path.join(fixtures_dir, fname)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return []
    tree = data.get("structure_tree")
    return tree if isinstance(tree, list) else []


# ── 既有行为的显式断言（即使 golden 文件被误更新也能拦住语义漂移）──

def test_save_regenerates_paragraphs_from_content(fixtures_dir):
    """行为 1：保存时 paragraphs 由 content 重新切分，文件里的原数组不保留。

    speech_pro_tree.json 里存的段落 texts 每条只有一句，而 content 是全文；
    若重构后 paragraphs 变成"读取值优先保留"，本断言会失败——那是行为变更。
    """
    speech_file = os.path.join(fixtures_dir, "speech_pro_tree.json")
    leaf_slugs = _fixture_leaf_slugs(fixtures_dir, "speech_pro_tree.json")

    loaded = legacy_load_state(speech_file, leaf_slugs)
    record = round_trip(speech_file, leaf_slugs)

    assert loaded["paragraphs"] != record["paragraphs"], (
        "读取到的段落数组被原样写回，与 _on_save_speech L1000-1007 的重新切分语义不符"
    )
    assert len(record["paragraphs"]) == len(leaf_slugs), (
        "有结构树时应按叶子节点数切分"
    )


def test_non_json_file_loads_as_empty_state(fixtures_dir):
    """行为 2：非法 JSON 稿件读取落空，四容器保持清空（编辑器被 clear）。"""
    state = legacy_load_state(os.path.join(fixtures_dir, "speech_non_json.json"), [])

    assert state["load_failed"] is True
    assert state["content"] == ""
    assert state["paragraphs"] == []
    assert state["custom_glossary"] == {}
    assert state["keywords"] == []


def test_missing_file_is_not_failure(fixtures_dir):
    """文件不存在不属于加载失败，只是空态冷路径（_load_speech_data L924 分支）。"""
    state = legacy_load_state(os.path.join(fixtures_dir, "does_not_exist.json"), [])

    assert state["load_failed"] is False
    assert state["content"] == ""


def test_type_mismatch_fields_fall_back_to_empty(fixtures_dir):
    """isinstance 不匹配的字段必须退回清空值，段落走 content 兜底切分。"""
    speech_file = os.path.join(fixtures_dir, "speech_type_mismatch.json")
    leaf_slugs = _fixture_leaf_slugs(fixtures_dir, "speech_type_mismatch.json")

    state = legacy_load_state(speech_file, leaf_slugs)

    assert state["custom_glossary"] == {}, "custom_glossary 是 list，应被丢弃"
    assert state["keywords"] == [], "keywords 是 dict，应被丢弃"
    assert state["paragraphs"], "paragraphs 类型不符时应由 content 兜底切分"
    assert all(p["id"].startswith(("para_", "claim")) for p in state["paragraphs"])


def test_speech_filename_derivation(tmp_path):
    """文件名推导与 get_speech_filename L487-494 一致（正反方中文标签）。"""
    debate = tmp_path / "debate_20260101_101010.json"
    debate.write_text("{}", encoding="utf-8")
    path = str(debate)

    assert os.path.basename(speech_filename_for(path, "pro")).endswith("正方一辩稿.json")
    assert os.path.basename(speech_filename_for(path, "con")).endswith("反方一辩稿.json")
    assert speech_filename_for(None, "pro") is None
