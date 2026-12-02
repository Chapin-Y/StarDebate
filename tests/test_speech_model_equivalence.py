# -*- coding: utf-8 -*-
"""SpeechEditorModel 与重构前语义的等价性证明

这是阶段 1 的核心验收：模型产出的 load 状态与 round-trip 记录，必须与
阶段 0 锁定的 golden 基线（由重构前的 _load_speech_data / _on_save_speech
语义产生）**逐字段一致**。基线文件在本阶段之后不得再改动。
"""

import json
import os

import pytest

from tests.harness.speech_record import (
    leaf_slugs_from_tree,
    legacy_load_state,
    round_trip,
)
from workers.authoring.speech_editor.speech_model import RECORD_KEYS, SpeechEditorModel

CASES = (
    "speech_pro_tree.json",
    "speech_empty.json",
    "speech_legacy_glossary_notree.json",
    "speech_type_mismatch.json",
    "speech_non_json.json",
)


def _fixture_json(fixtures_dir, fname):
    path = os.path.join(fixtures_dir, fname)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _model_load(model, side, fixtures_dir, fname):
    path = os.path.join(fixtures_dir, fname)
    tree = _fixture_json(fixtures_dir, fname).get("structure_tree")
    leaf_slugs = leaf_slugs_from_tree(tree if isinstance(tree, list) else [])
    return model.load_from_record(side, path, leaf_slugs), leaf_slugs


@pytest.mark.parametrize("fname", CASES)
def test_model_load_matches_golden(fixtures_dir, golden_checker, fname):
    """model.load_from_record 的输出必须等于 *_load.json 基线。"""
    model = SpeechEditorModel()
    state, _ = _model_load(model, "pro", fixtures_dir, fname)

    golden_checker(
        f"{os.path.splitext(fname)[0]}_load.json",
        state,
        fmt_error=f"[{fname}] SpeechEditorModel 读取结果偏离重构前基线",
    )


@pytest.mark.parametrize("fname", CASES)
def test_model_save_record_matches_golden(fixtures_dir, golden_checker, fname):
    """model.build_save_record 的输出必须等于 *_roundtrip.json 基线。"""
    model = SpeechEditorModel()
    _, leaf_slugs = _model_load(model, "pro", fixtures_dir, fname)
    state = legacy_load_state(os.path.join(fixtures_dir, fname), leaf_slugs)
    structure_data = _fixture_json(fixtures_dir, fname).get("structure_tree") or []

    record = model.build_save_record(
        "pro", state["content"], leaf_slugs, structure_data
    )

    assert list(record.keys()) == list(RECORD_KEYS), "落盘字段顺序变了"
    golden_checker(
        f"{os.path.splitext(fname)[0]}_roundtrip.json",
        record,
        fmt_error=f"[{fname}] SpeechEditorModel 保存结果偏离重构前基线",
    )


@pytest.mark.parametrize("fname", CASES)
def test_model_matches_legacy_harness_field_by_field(fixtures_dir, fname):
    """双保险：即使 golden 目录被误清空，仍直接与 legacy harness 对拍。"""
    path = os.path.join(fixtures_dir, fname)
    tree = _fixture_json(fixtures_dir, fname).get("structure_tree")
    leaf_slugs = leaf_slugs_from_tree(tree if isinstance(tree, list) else [])
    structure_data = tree if isinstance(tree, list) else []

    legacy_state = legacy_load_state(path, leaf_slugs)
    legacy_record = round_trip(path, leaf_slugs, structure_data)

    model = SpeechEditorModel()
    model_state, _ = _model_load(model, "pro", fixtures_dir, fname)
    model_record = model.build_save_record(
        "pro", legacy_state["content"], leaf_slugs, structure_data
    )

    assert model_state == legacy_state, f"[{fname}] load 状态与 legacy 不一致"
    assert model_record == legacy_record, f"[{fname}] 落盘记录与 legacy 不一致"


def test_containers_are_live_objects_not_copies(fixtures_dir):
    """ui_assembly L584-587 与 keywords.insert(L1965) 依赖活对象语义。"""
    model = SpeechEditorModel()
    _model_load(model, "pro", fixtures_dir, "speech_pro_tree.json")

    glossary = model.glossary("pro")
    glossary["新词条"] = {"explanation": "原地修改", "sources": []}
    assert "新词条" in model.glossary("pro"), "glossary() 返回了拷贝，原地修改会丢失"

    keywords = model.keywords("pro")
    keywords.insert(0, {"word": "新关键词", "note": "", "reference": ""})
    assert model.keywords("pro")[0]["word"] == "新关键词", "keywords() 返回了拷贝"

    assert model.glossary("pro") is model.glossary("pro")
    assert model.keywords("pro") is model.keywords("pro")


def test_clear_side_mutates_in_place(fixtures_dir):
    """clear_side 必须原地清空：调用方持有的旧引用要看到清空结果。"""
    model = SpeechEditorModel()
    _model_load(model, "pro", fixtures_dir, "speech_pro_tree.json")

    captured = model.glossary("pro")
    assert captured, "前置条件：该 fixture 应有术语表"

    model.clear_side("pro")
    assert captured == {}, "clear_side 换了对象，外部捕获的引用会过期"
    assert model.glossary("pro") is captured


def test_load_rebind_keeps_legacy_aliasing_semantics(fixtures_dir):
    """load 命中合法 dict 时是 rebind（与原 self.custom_glossary_pro = ... 一致）。"""
    model = SpeechEditorModel()
    before = model.glossary("pro")

    _model_load(model, "pro", fixtures_dir, "speech_pro_tree.json")

    assert model.glossary("pro") is not before, "该 fixture 有 custom_glossary，应发生 rebind"
    assert isinstance(model.glossary("pro"), dict)


def test_sides_are_isolated(fixtures_dir):
    """正反方数据互不影响（原实现按 *_pro / *_con 分离）。"""
    model = SpeechEditorModel()
    _model_load(model, "pro", fixtures_dir, "speech_pro_tree.json")
    _model_load(model, "con", fixtures_dir, "speech_legacy_glossary_notree.json")

    assert model.glossary("pro") is not model.glossary("con")
    assert "普惠" in model.glossary("pro")
    assert "过程公平" in model.glossary("con")
    assert "普惠" not in model.glossary("con")


def test_switch_side_returns_previous():
    model = SpeechEditorModel()
    assert model.current_side == "pro"
    assert model.switch_side("con") == "pro"
    assert model.current_side == "con"


def test_to_dict_from_dict_roundtrip(fixtures_dir):
    """纯字典往返：取出的快照回填后数据等价。"""
    model = SpeechEditorModel()
    _model_load(model, "pro", fixtures_dir, "speech_pro_tree.json")
    snapshot = model.to_dict("pro")

    other = SpeechEditorModel()
    other.from_dict("pro", snapshot)

    assert other.to_dict("pro") == snapshot


def test_model_has_no_qt_dependency():
    """模型必须可离线导入：这是它能被单元测试的前提。

    用模块自身的 ``__file__`` 定位源码，不把模块路径写进测试，
    目录体系再变也不用改这里。
    """
    import workers.authoring.speech_editor.speech_model as speech_model

    with open(speech_model.__file__, "r", encoding="utf-8") as fh:
        source = fh.read()
    assert "PyQt5" not in source, "speech_model 引入了 Qt，破坏离线可测性"
