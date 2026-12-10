# -*- coding: utf-8 -*-
"""`.stardebate` 收集/恢复的文件命名必须与项目树一致。"""

import json
import os

from workers.authoring.stardebate_format.stardebate_compiler import (
    collect_debate_data,
    plan_restore_paths,
    restore_debate_data,
)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


class _FakeFramework:
    def __init__(self, nodes=None):
        self._data = nodes or []
        self._next_id = 2

    @property
    def data(self):
        return self._data


class _FakeStructure:
    def __init__(self):
        self._structure_data = {"pro": [], "con": []}

    def _get_data(self, side):
        return self._structure_data.get(side, [])


class _FakeMW:
    def __init__(self, root, nodes=None):
        self.current_debate_path = str(root)
        self.current_debate_data = {"pro": "正方", "con": "反方"}
        self._framework_mgr = _FakeFramework(nodes)
        self._structure_mgr = _FakeStructure()
        self.displayed = []

    def _display_debate(self, path, data):
        self.displayed.append((path, data))

    def _build_tree_from_path(self, path):
        pass


def test_collect_reads_canonical_names_and_accept_side_ids(tmp_path):
    root = tmp_path / "debate_20260526_131232.json"
    _write_json(root, {"pro": "正方", "con": "反方"})
    _write_json(tmp_path / "debate_20260526_131232_正方一辩稿.json", {"content": "正文"})
    _write_json(
        tmp_path / "debate_20260526_131232_接质模拟_正方.json",
        {"user_side": "正方", "rounds": []},
    )

    mw = _FakeMW(root, nodes=[{"id": 1, "text": "论点"}])
    data = collect_debate_data(
        mw, {"basic", "speech_pro", "framework", "accept_exam_pro"}
    )

    assert data["basic"]["pro"] == "正方"
    assert data["speech_pro"]["content"] == "正文"
    assert data["framework"][0]["text"] == "论点"
    assert "accept_exam_pro" in data, "导出 UI 的 side 级模块 ID 必须被收集"
    assert "speech_con" not in data


def test_plan_restore_paths_lists_canonical_targets(tmp_path):
    mw = _FakeMW(tmp_path / "debate_20260526_131232.json")
    modules = {
        "basic": {"created": "20260526_131232"},
        "speech_pro": {"content": "正文"},
        "framework": [{"id": 1, "text": "论点"}],
        "notes": {"version": 1, "notes": []},
    }
    plan = plan_restore_paths(mw, modules, set(modules), str(tmp_path))

    assert plan["debate_file"] == str(tmp_path / "debate_20260526_131232.json")
    names = {os.path.basename(p) for p in plan["paths"]}
    assert "debate_20260526_131232.json" in names
    assert "debate_20260526_131232_正方一辩稿.json" in names
    assert "sticky_notes.json" in names
    # framework 与 speech_pro 共用正方一辩稿，不能重复计数
    assert len(plan["paths"]) == len(set(plan["paths"]))


def test_collect_includes_training_sessions_dir(tmp_path):
    root = tmp_path / "debate_20260526_131232.json"
    _write_json(root, {"pro": "正方", "con": "反方"})
    train_dir = tmp_path / "training_sessions"
    train_dir.mkdir()
    _write_json(train_dir / "train_20260101_010101.json", {"session_id": "x"})

    mw = _FakeMW(root)
    data = collect_debate_data(mw, {"training"})

    assert data["training"][0]["session_id"] == "x"
    assert data["training"][0]["_filename"] == "train_20260101_010101.json"


def test_collect_reads_legacy_import_names_as_fallback(tmp_path):
    root = tmp_path / "debate_20260526_131232.json"
    _write_json(root, {"pro": "正方", "con": "反方"})
    # 旧版 .stardebate 导入留下的散落命名
    _write_json(tmp_path / "speech_pro.json", {"content": "旧正文"})
    _write_json(tmp_path / "accept_exam_正方.json", {"user_side": "正方"})

    mw = _FakeMW(root)
    data = collect_debate_data(mw, {"speech_pro", "accept_exam_pro"})

    assert data["speech_pro"]["content"] == "旧正文"
    assert data["accept_exam_pro"]["user_side"] == "正方"


def test_restore_writes_canonical_names_and_merges_embedded_fields(tmp_path):
    mw = _FakeMW(tmp_path / "debate_20260526_131232.json")

    modules = {
        "basic": {"pro": "正方", "con": "反方", "created": "20260526_131232"},
        "speech_pro": {"content": "正方正文"},
        "framework": [{"id": 1, "text": "论点"}],
        "structure": {"pro": [{"name": "一"}], "con": [{"name": "二"}]},
        "ref_doc_pro": {"rows": [["资料"]]},
        "accept_exam_con": {"user_side": "反方", "rounds": []},
    }
    selected = set(modules)

    assert restore_debate_data(mw, modules, selected, str(tmp_path)) is True

    pro_path = tmp_path / "debate_20260526_131232_正方一辩稿.json"
    con_path = tmp_path / "debate_20260526_131232_反方一辩稿.json"
    assert pro_path.is_file()
    assert con_path.is_file()
    assert (tmp_path / "debate_20260526_131232_正方资料稿.json").is_file()
    assert (tmp_path / "debate_20260526_131232_接质模拟_反方.json").is_file()

    # 旧的散落命名不应再产生
    assert not (tmp_path / "speech_pro.json").exists()
    assert not (tmp_path / "ref_doc_pro.json").exists()
    assert not (tmp_path / "accept_exam_反方.json").exists()

    pro = json.loads(pro_path.read_text(encoding="utf-8"))
    assert pro["content"] == "正方正文"
    assert pro["framework"]["nodes"][0]["text"] == "论点"
    assert pro["structure_tree"] == [{"name": "一"}]

    con = json.loads(con_path.read_text(encoding="utf-8"))
    assert con["structure_tree"] == [{"name": "二"}]
    assert con["content"] == ""
