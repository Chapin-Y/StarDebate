# -*- coding: utf-8 -*-
"""项目文件名推导回归：防止双重后缀与附属文件当主文件。"""

import json
import os

import pytest

from workers.platform.common.project_files import (
    atomic_write_json,
    classify_file,
    empty_speech_record,
    is_debate_root,
    resolve_debate_root,
    speech_path,
    write_project_json,
)


def _norm(path):
    return os.path.normcase(os.path.normpath(path))


def test_resolve_root_from_normal_and_double_suffix(tmp_path):
    root = tmp_path / "debate_20260526_131232.json"

    normal = tmp_path / "debate_20260526_131232_正方一辩稿.json"
    assert _norm(resolve_debate_root(str(normal))) == _norm(str(root))

    nested = tmp_path / "debate_20260526_131232_反方一辩稿_正方一辩稿.json"
    assert _norm(resolve_debate_root(str(nested))) == _norm(str(root))

    analysis = tmp_path / "debate_20260526_131232_正方一辩稿_分析.json"
    assert _norm(resolve_debate_root(str(analysis))) == _norm(str(root))


def test_resolve_root_from_custom_name_and_accept_exam(tmp_path):
    root = tmp_path / "我的辩论.json"
    accept = tmp_path / "我的辩论_接质模拟_正方.json"
    assert _norm(resolve_debate_root(str(accept))) == _norm(str(root))

    nested_accept = tmp_path / "我的辩论_接质模拟_正方_质询模拟.json"
    assert _norm(resolve_debate_root(str(nested_accept))) == _norm(str(root))


def test_speech_path_normalizes_polluted_current_path(tmp_path):
    polluted = tmp_path / "debate_20260526_131232_反方一辩稿.json"
    expected = tmp_path / "debate_20260526_131232_正方一辩稿.json"
    assert _norm(speech_path(str(polluted), "pro")) == _norm(str(expected))


def test_classify_file_marks_nested(tmp_path):
    normal = tmp_path / "debate_20260526_131232_正方一辩稿.json"
    nested = tmp_path / "debate_20260526_131232_反方一辩稿_正方一辩稿.json"

    root, module_id, is_nested = classify_file(str(normal))
    assert module_id == "speech_pro"
    assert is_nested is False

    root, module_id, is_nested = classify_file(str(nested))
    assert module_id == "speech_pro"
    assert is_nested is True
    assert _norm(root) == _norm(str(tmp_path / "debate_20260526_131232.json"))


def test_debate_root_excludes_meta_derived_and_training(tmp_path):
    assert is_debate_root(str(tmp_path / "debate_20260101_010101.json")) is True
    assert is_debate_root(str(tmp_path / "我的辩论.json")) is True
    assert is_debate_root(str(tmp_path / "debate_20260101_010101_正方一辩稿.json")) is False
    assert is_debate_root(str(tmp_path / "sticky_notes.json")) is False
    assert is_debate_root(str(tmp_path / "project.manifest.json")) is False
    assert is_debate_root(str(tmp_path / "train_20260101_010101.json")) is False


def test_empty_speech_record_complete_and_fresh():
    first = empty_speech_record()
    second = empty_speech_record()
    # v6.9.0：paragraphs / structure_tree / keywords 已停写，只剩正文与索引
    assert set(first) == {"content", "custom_glossary"}
    assert first is not second
    assert first["custom_glossary"] is not second["custom_glossary"]


def test_atomic_write_leaves_no_temp_file(tmp_path):
    path = tmp_path / "debate.json"
    atomic_write_json(str(path), {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob(".*.tmp")), "原子写后不应残留临时文件"


def test_atomic_write_failure_keeps_original(tmp_path):
    path = tmp_path / "debate.json"
    path.write_text('{"old": true}', encoding="utf-8")

    with pytest.raises(TypeError):
        atomic_write_json(str(path), {"bad": object()})

    assert json.loads(path.read_text(encoding="utf-8")) == {"old": True}
    assert not list(tmp_path.glob(".*.tmp"))


def test_write_project_json_refreshes_existing_manifest(tmp_path):
    from workers.platform.project_manifest import (
        build_manifest, migrate_project, read_manifest,
    )

    root = tmp_path / "debate_20260101_010101.json"
    root.write_text('{"pro": "正方", "con": "反方"}', encoding="utf-8")
    speech = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    speech.write_text('{"content": "旧"}', encoding="utf-8")
    migrate_project(str(tmp_path), backup=False)

    before = read_manifest(str(tmp_path))
    before_sha = next(
        m["sha256"] for m in before["debates"][0]["modules"] if m["id"] == "speech_pro"
    )

    write_project_json(str(speech), {"content": "新"})

    after = read_manifest(str(tmp_path))
    after_sha = next(
        m["sha256"] for m in after["debates"][0]["modules"] if m["id"] == "speech_pro"
    )
    assert after_sha != before_sha
    assert build_manifest(str(tmp_path))["schema_version"] == 1
