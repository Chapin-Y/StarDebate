"""完整性结果缓存与日志导出，全部通过配置路径 API 落盘。"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime

from components.resources.res_path import get_resource_root
from workers.platform.app_config.config_paths import get_config_path
from .scanner import MANIFEST_CACHE_REL, read_json

logger = logging.getLogger("StarDebate.integrity.cache")


def _write_json(path: str, data: dict) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".integrity_", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def load_cache() -> dict:
    return read_json(get_config_path("config/config.json")).get("integrity_cache") or {}


def save_result(result: dict, manifest: dict, source: str) -> None:
    """只写独立缓存键，不改版本号或其他用户配置。"""
    path = get_config_path("config/config.json")
    config = read_json(path)
    config["integrity_cache"] = {
        "version": result.get("app_version", ""),
        "manifest_version": manifest.get("version", ""),
        "source": source,
        "checked_at": result.get("checked_at", ""),
        "checked": result.get("checked", 0),
        "issue_count": len(result.get("issues", [])),
        "runtime_ok": result.get("runtime_ok", True),
        "status": "healthy" if not result.get("issues") and result.get("runtime_ok", True) else "damaged",
    }
    _write_json(path, config)


def cache_cloud_manifest(manifest: dict, root: str | None = None) -> None:
    root = root or get_resource_root()
    _write_json(os.path.join(root, MANIFEST_CACHE_REL), manifest)


def export_report(result: dict, root: str | None = None) -> str:
    root = root or get_resource_root()
    directory = os.path.join(root, "docs", "log")
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(directory, f"integrity_{stamp}.txt")
    lines = [
        "StarDebate 文件完整性报告",
        f"检查时间：{result.get('checked_at', '')}",
        f"应用版本：{result.get('app_version', '')}",
        f"清单版本：{result.get('manifest_version', '')}",
        f"检查文件：{result.get('checked', 0)}",
        f"异常文件：{len(result.get('issues', []))}",
        "说明：只检查并修复应用文件，不处理用户项目、插件、扩展与个人配置。",
        "",
    ]
    status_names = {
        "missing": "缺失", "corrupted": "损坏", "size_mismatch": "大小异常",
        "unreadable": "无法读取",
    }
    for item in result.get("issues", []):
        lines.append(f"[{status_names.get(item.get('status'), item.get('status'))}] {item.get('path')}")
    for item in result.get("runtime", []):
        if not item.get("exists"):
            lines.append(f"[运行库缺失] {item.get('path')}（无法通过 full.zip 修复）")
    for item in result.get("applied", []):
        lines.append(f"[{item.get('status')}] {item.get('path')} {item.get('message', '')}")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    return path
