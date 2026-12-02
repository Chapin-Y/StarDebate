"""按当前版本 tag 获取云端 manifest，供后台线程调用。"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from workers.platform.updater.update_utils import validate_full_manifest
from .scanner import IntegrityError

_RELEASE_API = "https://api.github.com/repos/Chapin-Y/StarDebate/releases/tags/"
_USER_AGENT = "StarDebate-Integrity/1.0"


def fetch_release_manifest(version: str) -> dict:
    """返回带 manifest_url / zip_url / html_url 的发布信息。"""
    tag = version if version.startswith("v") else "v" + version
    url = _RELEASE_API + urllib.parse.quote(tag, safe="")
    request = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": "application/vnd.github+json",
    })
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            release = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise IntegrityError(f"云端没有 v{version} 的发布清单") from exc
        raise IntegrityError(f"云端清单请求失败（HTTP {exc.code}）") from exc
    except (OSError, ValueError) as exc:
        raise IntegrityError(f"云端清单请求失败：{exc}") from exc

    assets = release.get("assets") or []
    manifest_asset = next(
        (a for a in assets if a.get("name") == "manifest.json"), None)
    if not manifest_asset:
        raise IntegrityError("该版本 Release 缺少 manifest.json 附件")
    manifest_url = manifest_asset.get("browser_download_url", "")
    try:
        req = urllib.request.Request(
            manifest_url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as response:
            manifest = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise IntegrityError(f"下载云端 manifest 失败：{exc}") from exc
    ok, error = validate_full_manifest(manifest)
    if not ok:
        raise IntegrityError(f"云端 manifest 无效：{error}")
    if manifest.get("version") != version:
        raise IntegrityError("云端 manifest 版本与当前版本不一致")

    zip_name = manifest.get("zip_file", "")
    zip_asset = next((a for a in assets if a.get("name") == zip_name), None)
    if not zip_asset:
        raise IntegrityError("该版本 Release 缺少差分修复所需全量 ZIP")
    return {
        "manifest": manifest,
        "manifest_url": manifest_url,
        "zip_url": zip_asset.get("browser_download_url", ""),
        "html_url": release.get("html_url", ""),
        "tag": tag,
    }
