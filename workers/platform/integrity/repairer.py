"""修复应用：损坏文件留档、逐文件替换、三态结果、不回滚。"""

from __future__ import annotations

import logging
import os
import shutil
from datetime import datetime

from components.resources.res_path import get_resource_root
from workers.platform.updater.update_utils import replace_locked_file
from .scanner import is_safe_app_path, normalize_path

logger = logging.getLogger("StarDebate.integrity.repairer")


def quarantine_file(root: str, rel: str) -> str:
    """仅留档已存在但损坏的文件，轮转保留最近两次。"""
    rel = normalize_path(rel)
    if not is_safe_app_path(rel):
        raise ValueError(f"拒绝留档受保护路径：{rel}")
    source = os.path.join(root, rel.replace("/", os.sep))
    if not os.path.isfile(source):
        return ""
    directory = os.path.join(root, "backups", "integrity", rel)
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = os.path.join(directory, f"{stamp}.bak")
    shutil.copy2(source, target)
    previous = sorted(name for name in os.listdir(directory) if name.endswith(".bak"))
    for name in previous[:-2]:
        try:
            os.remove(os.path.join(directory, name))
        except OSError:
            pass
    return target


def apply_staged(manifest: dict, staging_dir: str, root: str | None = None,
                 progress=None) -> dict:
    """把 new_files 中已校验成员逐个应用；失败不阻断后续文件。"""
    root = root or get_resource_root()
    staged_root = os.path.join(staging_dir, "new_files")
    expected = {normalize_path(item["path"]): item for item in manifest.get("files", [])}
    results = []
    replaced = False
    for rel, item in expected.items():
        if not is_safe_app_path(rel):
            continue
        source = os.path.join(staged_root, rel.replace("/", os.sep))
        if not os.path.isfile(source):
            continue
        result = {"path": rel, "status": "failed"}
        try:
            destination = os.path.join(root, rel.replace("/", os.sep))
            if os.path.isfile(destination):
                result["backup"] = quarantine_file(root, rel)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            ok, mode = replace_locked_file(source, destination)
            if not ok:
                raise OSError("文件被占用或权限不足")
            result.update(status="repaired", message=mode)
            replaced = True
        except Exception as exc:
            result["message"] = str(exc)
            logger.warning("修复文件失败 %s: %s", rel, exc)
        results.append(result)
        if progress:
            progress(len(results), len(expected))
    return {"applied": results, "replaced": replaced}


def clear_active_flag(root: str | None = None) -> None:
    from .scanner import ACTIVE_FLAG_REL
    root = root or get_resource_root()
    try:
        os.remove(os.path.join(root, ACTIVE_FLAG_REL))
    except FileNotFoundError:
        pass


def mark_restart(root: str | None = None) -> None:
    from .scanner import RESTART_FLAG_REL
    root = root or get_resource_root()
    path = os.path.join(root, RESTART_FLAG_REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(datetime.now().isoformat(timespec="seconds"))


def request_restart(root: str | None = None) -> bool:
    root = root or get_resource_root()
    try:
        mark_restart(root)
        return True
    except OSError:
        return False
