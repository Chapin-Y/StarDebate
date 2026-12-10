# -*- coding: utf-8 -*-
"""一辩稿脏数据读取：.json 实为纯文本时必须降级保留正文。"""

import os

from workers.authoring.speech_editor.speech_model import read_speech_record


def test_valid_record_returns_json_status(fixtures_dir):
    path = os.path.join(fixtures_dir, "speech_pro_tree.json")
    data, status = read_speech_record(path)
    assert status == "json"
    assert isinstance(data.get("content"), str)
    assert "structure_tree" in data


def test_plain_text_with_json_extension_falls_back(fixtures_dir):
    path = os.path.join(fixtures_dir, "speech_non_json.json")
    data, status = read_speech_record(path)
    assert status == "text_fallback"
    assert data["content"].strip(), "纯文本正文不能丢"
    assert set(data) == {"content"}


def test_missing_file_and_non_object(tmp_path):
    missing, status = read_speech_record(str(tmp_path / "不存在.json"))
    assert (missing, status) == ({}, "missing")

    array_file = tmp_path / "array.json"
    array_file.write_text("[1, 2, 3]", encoding="utf-8")
    data, status = read_speech_record(str(array_file))
    assert (data, status) == ({}, "invalid")
