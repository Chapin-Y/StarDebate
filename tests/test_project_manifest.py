# -*- coding: utf-8 -*-
"""project.manifest.json：扫描、迁移备份、刷新与增量语义。"""

import json
import os
import zipfile

from workers.platform.project_manifest import (
    BACKUP_KEEP,
    MANIFEST_NAME,
    backup_json_files,
    build_manifest,
    migrate_project,
    module_index,
    read_manifest,
    refresh_manifest,
    write_manifest,
)


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _project(tmp_path):
    root = tmp_path / "debate_20260526_131232.json"
    _write_json(root, {"pro": "正方", "con": "反方", "created": "20260526_131232"})
    _write_json(
        tmp_path / "debate_20260526_131232_正方一辩稿.json",
        {
            "content": "正文",
            "paragraphs": [],
            "custom_glossary": {},
            "structure_tree": [{"name": "一"}],
            "keywords": [],
            "framework": {"nodes": [{"id": 1, "text": "论点"}], "next_id": 2},
        },
    )
    # 历史套娃文件：应归入 speech_pro 的 aliases 并标记 suspicious
    _write_json(
        tmp_path / "debate_20260526_131232_反方一辩稿_正方一辩稿.json",
        {"framework": {"nodes": [], "next_id": 1}},
    )
    _write_json(tmp_path / "sticky_notes.json", {"version": 1, "notes": [], "next_id": 1})
    (tmp_path / "data_pool").mkdir()
    (tmp_path / "train_20260101_010101.json").write_text("{}", encoding="utf-8")
    return tmp_path


def test_build_manifest_groups_and_marks_suspicious(tmp_path):
    project = _project(tmp_path)
    manifest = build_manifest(str(project))

    assert manifest["schema_version"] == 1
    assert len(manifest["debates"]) == 1
    modules = {m["id"]: m for m in manifest["debates"][0]["modules"]}

    assert modules["speech_pro"]["exists"] is True
    assert modules["speech_pro"]["issues"] == []
    assert "debate_20260526_131232_反方一辩稿_正方一辩稿.json" in modules["speech_pro"]["aliases"]
    assert modules["speech_pro"]["suspicious"] is True
    assert modules["framework"]["embedded_in"] == "speech_pro"
    assert modules["framework"]["exists"] is True
    # v6.9.0：结构树已下线为只读大纲，manifest 不再登记 structure 内嵌模块
    assert "structure" not in modules

    project_modules = {m["id"]: m for m in manifest["project_modules"]}
    assert project_modules["notes"]["exists"] is True
    assert project_modules["material_pool"]["kind"] == "dir"


def test_migrate_backs_up_jsons_without_touching_content(tmp_path):
    project = _project(tmp_path)
    before = {
        p.name: p.read_bytes()
        for p in project.iterdir()
        if p.is_file() and p.suffix == ".json"
    }

    result = migrate_project(str(project), backup=True)

    assert os.path.isfile(result["manifest_path"])
    assert os.path.isfile(result["backup_path"])
    assert result["debate_count"] == 1
    assert result["suspicious"]

    with zipfile.ZipFile(result["backup_path"]) as zf:
        names = set(zf.namelist())
    assert "debate_20260526_131232.json" in names
    assert "sticky_notes.json" in names
    assert not any(name.startswith("data_pool/") for name in names)
    assert MANIFEST_NAME not in names

    for name, payload in before.items():
        assert (project / name).read_bytes() == payload, f"{name} 内容被迁移改动"


def test_manifest_is_idempotent_and_keeps_identity(tmp_path):
    project = _project(tmp_path)
    result = migrate_project(str(project), backup=False)
    manifest = read_manifest(str(project))
    assert manifest is not None

    manifest["created_at"] = "2020-01-01T00:00:00"
    manifest["project_id"] = "fixed-id"
    write_manifest(str(project), manifest)

    refreshed = refresh_manifest(str(project))
    assert refreshed["created_at"] == "2020-01-01T00:00:00"
    assert refreshed["project_id"] == "fixed-id"
    assert result["manifest_path"] == os.path.join(str(project), MANIFEST_NAME)


def test_empty_project_gets_empty_debates_list(tmp_path):
    manifest = build_manifest(str(tmp_path))
    assert manifest["debates"] == []


def test_module_index_maps_root_modules_and_notes(tmp_path):
    project = _project(tmp_path)
    migrate_project(str(project), backup=False)
    index = module_index(str(project))

    def _key(name):
        return os.path.normcase(os.path.abspath(os.path.join(str(project), name)))

    assert index[_key("debate_20260526_131232.json")] == "basic"
    assert index[_key("debate_20260526_131232_正方一辩稿.json")] == "speech_pro"
    assert index[_key("sticky_notes.json")] == "notes"
    # 套娃文件作为 alias 也映射到 speech_pro
    assert index[_key("debate_20260526_131232_反方一辩稿_正方一辩稿.json")] == "speech_pro"


def test_project_id_stable_across_parent_move(tmp_path):
    root_name = "debate_20260101_010101.json"
    first = tmp_path / "A" / "MyProject"
    second = tmp_path / "B" / "MyProject"
    for project in (first, second):
        project.mkdir(parents=True)
        _write_json(project / root_name, {"pro": "正方", "con": "反方"})

    assert build_manifest(str(first))["project_id"] == build_manifest(str(second))["project_id"]


def test_backup_retention_keeps_latest(tmp_path):
    project = _project(tmp_path)
    for i in range(BACKUP_KEEP + 2):
        path = project / f"project.manifest.backup.2026010{i}_000000.zip"
        path.write_bytes(b"old")
        os.utime(path, (1000 + i, 1000 + i))

    latest = backup_json_files(str(project))
    backups = sorted(p.name for p in project.glob("project.manifest.backup.*.zip"))

    assert latest in [str(project / name) for name in backups]
    assert len(backups) == BACKUP_KEEP


def test_framework_only_speech_file_is_flagged(tmp_path):
    root = tmp_path / "debate_20260101_010101.json"
    _write_json(root, {"pro": "正方", "con": "反方"})
    _write_json(
        tmp_path / "debate_20260101_010101_正方一辩稿.json",
        {"framework": {"nodes": [], "next_id": 1}},
    )

    manifest = build_manifest(str(tmp_path))
    modules = {m["id"]: m for m in manifest["debates"][0]["modules"]}
    assert modules["speech_pro"]["issues"]
    assert modules["speech_pro"]["issues"][0].startswith("missing_fields:")
