"""
changelog_model.py — 更新日志数据层
====================================
职责：
  1. 读取 config/changelog.json，产出带类型的数据对象
  2. 提供「最新版本」推导（第一个非预发布版本）
  3. 数据缺失或损坏时返回空数据集，绝不抛异常给界面

监视钩子：
  - 功能与插件加载：load_changelog() 读取结果写入日志
  - 全局数据改变：ChangelogData.versions 变化
"""

from __future__ import annotations

import json
import os

from components.resources.res_path import get_resource_path

# 条目类型 → 中文标签（渲染徽章用）
TYPE_LABELS = {
    "new": "新增",
    "opt": "优化",
    "fix": "修复",
    "refactor": "重构",
}

# 每批渲染的版本数
BATCH_SIZE = 10

CHANGELOG_REL_PATH = "config/changelog.json"


class ChangelogItem:
    """单条更新项。text 中可用反引号标记行内代码。"""

    __slots__ = ("type", "text")

    def __init__(self, type_: str, text: str):
        self.type = type_ if type_ in TYPE_LABELS else "new"
        self.text = text

    @property
    def label(self) -> str:
        return TYPE_LABELS.get(self.type, "新增")

    def __repr__(self) -> str:
        return f"<ChangelogItem {self.type} {self.text[:16]!r}>"


class ChangelogVersion:
    """单个版本节点。"""

    __slots__ = ("version", "prerelease", "items")

    def __init__(self, version: str, prerelease: bool, items: list):
        self.version = version
        self.prerelease = prerelease
        self.items = items

    def __repr__(self) -> str:
        return f"<ChangelogVersion {self.version} items={len(self.items)}>"


class ChangelogData:
    """整份更新日志。"""

    __slots__ = ("versions", "error")

    def __init__(self, versions=None, error: str = ""):
        self.versions = versions or []
        self.error = error

    def __len__(self) -> int:
        return len(self.versions)

    def __bool__(self) -> bool:
        return bool(self.versions)

    @property
    def latest_version(self) -> str:
        """最新稳定版：第一个非预发布版本；全是预发布时退回首项。"""
        for v in self.versions:
            if not v.prerelease:
                return v.version
        return self.versions[0].version if self.versions else ""

    def slice(self, start: int, count: int) -> list:
        return self.versions[start:start + count]


def _parse_items(raw_items) -> list:
    items = []
    if not isinstance(raw_items, list):
        return items
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        items.append(ChangelogItem(str(raw.get("type", "new")), text))
    return items


def load_changelog(log_client=None) -> ChangelogData:
    """从磁盘读取更新日志。任何失败都降级为空数据集并写日志。"""
    path = get_resource_path(CHANGELOG_REL_PATH)
    if not os.path.isfile(path):
        _warn(log_client, f"[CHANGELOG] 数据文件缺失: {path}")
        return ChangelogData(error="missing")

    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError) as e:
        _warn(log_client, f"[CHANGELOG] 读取失败 {path}: {type(e).__name__}: {e}")
        return ChangelogData(error="broken")

    raw_versions = payload.get("versions") if isinstance(payload, dict) else None
    if not isinstance(raw_versions, list):
        _warn(log_client, "[CHANGELOG] 数据结构异常：缺少 versions 数组")
        return ChangelogData(error="broken")

    versions = []
    for raw in raw_versions:
        if not isinstance(raw, dict):
            continue
        version = str(raw.get("version", "")).strip()
        if not version:
            continue
        versions.append(ChangelogVersion(
            version=version,
            prerelease=bool(raw.get("prerelease", False)),
            items=_parse_items(raw.get("items")),
        ))

    if not versions:
        _warn(log_client, "[CHANGELOG] versions 为空")
        return ChangelogData(error="empty")

    _info(log_client, f"[CHANGELOG] 载入 {len(versions)} 个版本 / "
                      f"{sum(len(v.items) for v in versions)} 条更新")
    return ChangelogData(versions=versions)


def _warn(log_client, msg: str) -> None:
    if log_client is not None:
        try:
            log_client.warn(msg)
        except Exception:
            pass


def _info(log_client, msg: str) -> None:
    if log_client is not None:
        try:
            log_client.info(msg)
        except Exception:
            pass
