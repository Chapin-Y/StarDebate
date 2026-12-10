# -*- coding: utf-8 -*-
"""project.manifest.json —— 辩论项目文件清单（纯逻辑，无 Qt 依赖）。

设计目标（数据可靠性优先）：
- 只做增量登记，不重命名、不移动、不删除任何既有项目文件；
- 路径一律相对项目根目录，项目整体搬家后仍然有效；
- 记录每个模块的主路径、旧命名别名、SHA256 与"套娃文件"标记；
- 迁移前生成项目内 ZIP 快照，失败可整体回滚。

一个项目文件夹可以包含多个辩论（以多个辩论主文件为根），因此 manifest
的 ``debates`` 是列表，而不是单一模块字典。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
import zipfile
from datetime import datetime

from workers.platform.common.project_files import (
    MANIFEST_NAME,
    NOTES_NAME,
    SPEECH_RECORD_KEYS,
    classify_file,
    empty_speech_record,
    ensure_speech_record,
    iter_debate_roots,
    related_path,
    resolve_debate_root,
    speech_path,
)

SCHEMA_VERSION = 1

# 项目内 ZIP 快照保留份数；超出后按修改时间删除最旧的。
BACKUP_KEEP = 5

# 每个辩论根下的文件模块：module_id -> 规范后缀
_FILE_MODULES: tuple[tuple[str, str], ...] = (
    ("speech_pro", "_正方一辩稿"),
    ("speech_con", "_反方一辩稿"),
    ("ref_doc_pro", "_正方资料稿"),
    ("ref_doc_con", "_反方资料稿"),
    ("analysis_pro", "_正方一辩稿_分析"),
    ("analysis_con", "_反方一辩稿_分析"),
    ("cross_exam", "_质询模拟"),
    ("accept_exam_pro", "_接质模拟_正方"),
    ("accept_exam_con", "_接质模拟_反方"),
)

# 旧命名/不带侧别的文件 → 可归属的模块 ID（作为 aliases）
_LEGACY_ALIASES: dict[str, tuple[str, ...]] = {
    "speech_legacy": ("speech_pro", "speech_con"),
    "analysis_legacy": ("analysis_pro", "analysis_con"),
    "ref_doc_legacy": ("ref_doc_pro", "ref_doc_con"),
    "accept_exam_legacy": ("accept_exam_pro", "accept_exam_con"),
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _rel(project_dir: str, path: str) -> str:
    return os.path.relpath(path, project_dir).replace(os.sep, "/")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _stable_project_id(project_dir: str, roots: list[str]) -> str:
    """不依赖绝对路径的项目身份：项目文件夹名 + 辩论主文件名。

    这样项目整体搬家（盘符/父目录变化）后首次生成 manifest 仍得到同一 ID；
    已有 manifest 刷新时还会显式保留旧 ID。文件夹改名仍会得到新 ID。
    """
    folder = os.path.basename(os.path.normpath(project_dir)).lower()
    names = sorted(os.path.basename(r).lower() for r in roots)
    signature = "|".join([folder, *names])
    return str(uuid.uuid5(uuid.NAMESPACE_URL, signature))


def _empty_debate(root_path: str, project_dir: str) -> dict:
    return {
        "root": _rel(project_dir, root_path),
        "root_sha256": _sha256(root_path),
        "modules": [],
    }


def build_manifest(project_dir: str) -> dict:
    """扫描项目目录，构造 manifest 字典（不写盘）。"""
    project_dir = os.path.abspath(project_dir)
    roots = iter_debate_roots(project_dir)

    # 先按"反推主文件"把附属文件归组，便于收集旧命名/套娃别名。
    grouped: dict[str, list[tuple[str, str, bool]]] = {root: [] for root in roots}
    for name in sorted(os.listdir(project_dir)):
        path = os.path.join(project_dir, name)
        if not os.path.isfile(path) or not name.lower().endswith(".json"):
            continue
        root, module_id, nested = classify_file(path)
        if not module_id or not root:
            continue
        root = os.path.normpath(root)
        if root in grouped:
            grouped[root].append((path, module_id, nested))

    debates = []
    for root in roots:
        entry = _empty_debate(root, project_dir)
        found = grouped.get(os.path.normpath(root), [])
        for module_id, suffix in _FILE_MODULES:
            canonical = related_path(root, suffix)
            candidates = [p for p, mid, _ in found if mid == module_id]
            # 旧版通用文件（如 _资料稿）作为两侧的别名登记
            for legacy_id, targets in _LEGACY_ALIASES.items():
                if module_id in targets:
                    candidates += [p for p, mid, _ in found if mid == legacy_id]
            candidates = sorted(set(candidates), key=lambda p: os.path.basename(p).lower())
            if canonical and os.path.isfile(canonical):
                primary = canonical
            elif candidates:
                primary = candidates[0]
            else:
                primary = canonical
            aliases = [
                _rel(project_dir, p)
                for p in candidates
                if primary and os.path.normcase(os.path.abspath(p)) != os.path.normcase(os.path.abspath(primary))
            ]
            nested = any(
                nested_flag
                for p, mid, nested_flag in found
                if p == primary or _rel(project_dir, p) in aliases
            )
            module_entry = {
                "id": module_id,
                "path": _rel(project_dir, primary) if primary else "",
                "aliases": aliases,
                "exists": bool(primary and os.path.isfile(primary)),
                "sha256": _sha256(primary) if primary and os.path.isfile(primary) else "",
                "suspicious": nested,
            }
            if module_id in ("speech_pro", "speech_con"):
                module_entry["issues"] = _record_issues(primary)
            entry["modules"].append(module_entry)

        # framework / structure 内嵌在正方一辩稿中，单独登记为 embedded 模块
        speech_pro = speech_path(root, "pro")
        for module_id, field in (("framework", "framework"), ("structure", "structure_tree")):
            entry["modules"].append({
                "id": module_id,
                "path": _rel(project_dir, speech_pro) if speech_pro else "",
                "aliases": [],
                "exists": bool(speech_pro and os.path.isfile(speech_pro)
                               and _field_present(speech_pro, field)),
                "sha256": _sha256(speech_pro) if speech_pro and os.path.isfile(speech_pro) else "",
                "embedded_in": "speech_pro",
            })
        debates.append(entry)

    project_modules = []
    notes_path = os.path.join(project_dir, NOTES_NAME)
    project_modules.append({
        "id": "notes",
        "path": NOTES_NAME,
        "exists": os.path.isfile(notes_path),
        "sha256": _sha256(notes_path) if os.path.isfile(notes_path) else "",
    })
    pool_dir = os.path.join(project_dir, "data_pool")
    project_modules.append({
        "id": "material_pool",
        "path": "data_pool",
        "exists": os.path.isdir(pool_dir),
        "kind": "dir",
    })

    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": _stable_project_id(project_dir, roots),
        "created_at": _now(),
        "updated_at": _now(),
        "debates": debates,
        "project_modules": project_modules,
    }


def _field_present(path: str, field: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and field in data
    except (OSError, json.JSONDecodeError):
        return False


def _record_issues(path: str) -> list[str]:
    """返回一辩稿文件的可靠性问题列表；供 manifest 标记空壳/脏数据。"""
    if not path or not os.path.isfile(path):
        return ["missing"]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        return ["invalid_json"]
    except OSError:
        return ["unreadable"]
    if not isinstance(data, dict):
        return ["not_object"]
    missing = [key for key in SPEECH_RECORD_KEYS if key not in data]
    return [f"missing_fields:{','.join(missing)}"] if missing else []


def module_index(project_dir: str) -> dict[str, str]:
    """返回 ``{绝对路径: 模块ID}``，供项目树按 manifest 识别文件类型。

    只登记真实文件模块；``framework``/``structure`` 等 embedded 模块跳过，
    避免它们与宿主一辩稿争抢同一个路径。根文件映射为 ``basic``。
    """
    manifest = read_manifest(project_dir)
    if manifest is None:
        return {}
    project_dir = os.path.abspath(project_dir)
    index: dict[str, str] = {}

    def _add(rel_path: str, module_id: str):
        if not rel_path:
            return
        path = os.path.normcase(os.path.abspath(os.path.join(project_dir, rel_path)))
        index.setdefault(path, module_id)

    for debate in manifest.get("debates", []):
        _add(debate.get("root", ""), "basic")
        for module in debate.get("modules", []):
            if module.get("embedded_in"):
                continue
            module_id = module.get("id", "")
            _add(module.get("path", ""), module_id)
            for alias in module.get("aliases", []):
                _add(alias, module_id)
    for module in manifest.get("project_modules", []):
        if module.get("kind") == "dir":
            continue
        _add(module.get("path", ""), module.get("id", ""))
    return index


def read_manifest(project_dir: str) -> dict | None:
    path = os.path.join(project_dir, MANIFEST_NAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None
    return data


def manifest_status(project_dir: str) -> str:
    """``ok`` / ``missing`` / ``invalid``。"""
    path = os.path.join(project_dir, MANIFEST_NAME)
    if not os.path.isfile(path):
        return "missing"
    return "ok" if read_manifest(project_dir) is not None else "invalid"


def write_manifest(project_dir: str, manifest: dict | None = None) -> str:
    """原子写入 manifest，返回文件路径。"""
    project_dir = os.path.abspath(project_dir)
    payload = manifest if manifest is not None else build_manifest(project_dir)
    payload = dict(payload)
    payload["schema_version"] = SCHEMA_VERSION
    payload["updated_at"] = _now()
    payload.setdefault("created_at", payload["updated_at"])
    os.makedirs(project_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".project.manifest.", suffix=".tmp", dir=project_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        target = os.path.join(project_dir, MANIFEST_NAME)
        os.replace(tmp_path, target)
        return target
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _backup_files(project_dir: str) -> list[str]:
    return [
        os.path.join(project_dir, name)
        for name in os.listdir(project_dir)
        if name.startswith("project.manifest.backup.") and name.endswith(".zip")
        and os.path.isfile(os.path.join(project_dir, name))
    ]


def prune_manifest_backups(project_dir: str, keep: int = BACKUP_KEEP) -> list[str]:
    """只保留最近 ``keep`` 份备份 ZIP，返回被删除的文件路径。"""
    project_dir = os.path.abspath(project_dir)
    files = _backup_files(project_dir)
    files.sort(key=lambda p: (os.path.getmtime(p), os.path.basename(p)), reverse=True)
    removed = []
    for path in files[max(1, keep):]:
        try:
            os.remove(path)
            removed.append(path)
        except OSError:
            pass
    return removed


def backup_json_files(project_dir: str, keep: int = BACKUP_KEEP) -> str:
    """把项目根目录的 JSON 快照打包到项目内 ZIP（不含 data_pool 大文件）。

    生成后自动清理旧备份，只保留最近 ``keep`` 份。
    """
    project_dir = os.path.abspath(project_dir)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"project.manifest.backup.{stamp}.zip"
    target = os.path.join(project_dir, filename)
    seq = 1
    while os.path.exists(target):
        target = os.path.join(project_dir, f"project.manifest.backup.{stamp}_{seq}.zip")
        seq += 1
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(os.listdir(project_dir)):
            if not name.lower().endswith(".json"):
                continue
            if name == MANIFEST_NAME or name.startswith("project.manifest.backup."):
                continue
            path = os.path.join(project_dir, name)
            if os.path.isfile(path):
                zf.write(path, arcname=name)
    prune_manifest_backups(project_dir, keep=keep)
    return target


def migrate_project(project_dir: str, backup: bool = True) -> dict:
    """备份 + 生成 manifest；不修改任何既有项目文件。"""
    project_dir = os.path.abspath(project_dir)
    backup_path = backup_json_files(project_dir) if backup else ""
    manifest = build_manifest(project_dir)
    manifest_path = write_manifest(project_dir, manifest)
    suspicious = [
        f"{d['root']} / {m['id']}"
        for d in manifest["debates"]
        for m in d["modules"]
        if m.get("suspicious")
    ]
    return {
        "manifest_path": manifest_path,
        "backup_path": backup_path,
        "debate_count": len(manifest["debates"]),
        "suspicious": suspicious,
    }


def refresh_manifest(project_dir: str) -> dict | None:
    """manifest 已存在时原地刷新；不存在则返回 None（不隐式创建）。"""
    old = read_manifest(project_dir)
    if old is None:
        return None
    manifest = build_manifest(project_dir)
    # 项目身份与创建时间保持稳定，只有 updated_at 变化。
    manifest["project_id"] = old.get("project_id", manifest["project_id"])
    manifest["created_at"] = old.get("created_at", manifest["created_at"])
    write_manifest(project_dir, manifest)
    return manifest


def load_debate_record(path: str) -> dict:
    """读取一辩稿 JSON；文件不存在/非法时返回完整空记录。"""
    if not path or not os.path.isfile(path):
        return empty_speech_record()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return empty_speech_record()
    return ensure_speech_record(data)


def resolve_project_root(path: str | None) -> str | None:
    """兼容旧调用：把任意项目内文件路径归一化为辩论主文件。"""
    return resolve_debate_root(path)
