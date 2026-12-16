"""纯标准库完整性扫描：不写文件、不联网、不依赖 Qt。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime

from components.resources.res_path import get_resource_root
from workers.platform.updater.update_utils import (
    get_config_version,
    is_excluded_path,
    is_user_state_path,
    validate_full_manifest,
)

logger = logging.getLogger("StarDebate.integrity.scanner")

MANIFEST_CACHE_REL = "backups/_integrity_manifest.json"
RESTART_FLAG_REL = "backups/_integrity_restart.flag"
ACTIVE_FLAG_REL = "_update_staging/integrity.active"
_BACKUP_MANIFEST_REL = "backups/_full_manifest.json"
_RELEASE_FILE_RE = re.compile(
    r"^(?:StarDebate_)?v?.+_(?:full|Setup)\.(?:zip|exe)$|^manifest\.json$",
    re.IGNORECASE,
)
_RUNTIME_PROBES = (
    "_internal/python312.dll",
    "_internal/PyQt5/QtCore.pyd",
    "_internal/PyQt5/QtGui.pyd",
    "_internal/PyQt5/QtWidgets.pyd",
    "_internal/PyQt5/Qt5Core.dll",
    "_internal/PyQt5/Qt5Gui.dll",
    "_internal/PyQt5/Qt5Widgets.dll",
)


class IntegrityError(RuntimeError):
    """可向用户展示的完整性检查错误。"""


def normalize_path(path: str) -> str:
    return str(path).replace("\\", "/").lstrip("/")


def is_safe_app_path(path: str) -> bool:
    rel = normalize_path(path)
    if is_user_state_path(rel) or rel == "manifest.json":
        return False
    if rel.startswith("../") or "/../" in rel or ":" in rel.split("/")[0]:
        return False
    return not is_excluded_path(rel)


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _sanitize_local_manifest(manifest: dict) -> dict:
    """剔除旧版清单中残留的用户态路径，保持对历史备份清单的兼容。"""
    files = manifest.get("files")
    if not isinstance(files, list):
        return manifest
    kept = [
        item for item in files
        if isinstance(item, dict) and is_safe_app_path(str(item.get("path", "")))
    ]
    if len(kept) == len(files):
        return manifest
    cleaned = dict(manifest)
    cleaned["files"] = kept
    return cleaned


def load_local_manifest(root: str | None = None) -> tuple[dict | None, str]:
    """按已安装清单 → 发布留档 → 完整性缓存读取本地基准。"""
    root = root or get_resource_root()
    for rel, source in (
        ("backups/_installed_manifest.json", "installed"),
        (_BACKUP_MANIFEST_REL, "release_archive"),
        (MANIFEST_CACHE_REL, "cloud_cache"),
    ):
        manifest = _sanitize_local_manifest(read_json(os.path.join(root, rel)))
        ok, _ = validate_full_manifest(manifest)
        if ok:
            return manifest, source
    return None, ""


def manifest_fingerprint(manifest: dict) -> str:
    """只比较会影响修复结果的字段，忽略生成时间等元数据。"""
    files = sorted(
        (item["path"], item["sha256"].lower(), int(item["size"]))
        for item in manifest.get("files", [])
        if is_safe_app_path(item.get("path", ""))
    )
    payload = json.dumps(
        [manifest.get("version", ""), manifest.get("zip_file", ""), files],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _entry_result(item: dict, root: str) -> dict:
    rel = normalize_path(item["path"])
    full = os.path.join(root, rel.replace("/", os.sep))
    # 完整保留 manifest 成员字段，DiffDownloadWorker 直接消费同一结构。
    result = dict(item)
    result["path"] = rel
    if not os.path.isfile(full):
        result.update(status="missing", actual_sha256="")
        return result
    try:
        actual = file_sha256(full)
        actual_size = os.path.getsize(full)
    except OSError as exc:
        result.update(status="unreadable", actual_sha256="", error=str(exc))
        return result
    result.update(actual_sha256=actual, actual_size=actual_size)
    if actual.lower() != item["sha256"].lower():
        result["status"] = "corrupted"
    elif actual_size != int(item["size"]):
        result["status"] = "size_mismatch"
    else:
        result["status"] = "ok"
    return result


def scan_files(manifest: dict, root: str | None = None,
               cancelled=None) -> dict:
    """扫描 manifest 范围；用户态路径即使混入清单也强制跳过。"""
    root = root or get_resource_root()
    checked = skipped = 0
    issues = []
    for item in manifest.get("files", []):
        if cancelled and cancelled():
            raise IntegrityError("检查已取消")
        rel = normalize_path(item.get("path", ""))
        if not is_safe_app_path(rel):
            skipped += 1
            continue
        checked += 1
        try:
            result = _entry_result(item, root)
        except Exception as exc:
            result = {"path": rel, "status": "unreadable", "error": str(exc)}
        if result["status"] != "ok":
            issues.append(result)
    runtime = scan_runtime(root)
    return {
        "checked": checked,
        "skipped_user_state": skipped,
        "issues": issues,
        "runtime": runtime,
        "runtime_ok": all(item["exists"] for item in runtime),
        "manifest_version": manifest.get("version", ""),
        "app_version": get_config_version(),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


def scan_runtime(root: str | None = None) -> list[dict]:
    """运行库不在 manifest 中，只能检查关键文件存在性。"""
    root = root or (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                    else get_resource_root())
    # 源码环境没有 _internal，运行库体检不参与结果。
    if not os.path.isdir(os.path.join(root, "_internal")):
        return []
    return [
        {"path": rel, "exists": os.path.isfile(os.path.join(root, rel.replace("/", os.sep)))}
        for rel in _RUNTIME_PROBES
    ]


def scan_orphans(manifest: dict | None, root: str | None = None) -> dict:
    """只识别根目录发布附件，不推断业务文件或用户数据为残留。"""
    root = root or get_resource_root()
    if not manifest:
        return {"available": False, "reason": "缺少发布清单，暂不可判定", "files": []}
    known = {normalize_path(item.get("path", "")) for item in manifest.get("files", [])}
    files = []
    try:
        names = os.listdir(root)
    except OSError as exc:
        return {"available": False, "reason": str(exc), "files": []}
    for name in names:
        if not _RELEASE_FILE_RE.match(name) or name in known:
            continue
        full = os.path.join(root, name)
        if not os.path.isfile(full) or not is_safe_app_path(name):
            continue
        try:
            files.append({"path": name, "size": os.path.getsize(full)})
        except OSError:
            continue
    return {"available": True, "reason": "", "files": sorted(files, key=lambda x: x["path"])}
