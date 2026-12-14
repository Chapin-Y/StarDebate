"""
migrate_changelog.py — 一次性迁移：config/changelog.html → config/changelog.json
================================================================================
背景
----
旧更新日志是手写 HTML，由 QTextBrowser 渲染。Qt 只支持有限的富文本子集，
圆角 / flex / ::before / 动画全部失效，观感与 GitHub Release 相去甚远。
新方案改用原生 QWidget 卡片渲染，数据源统一为 changelog.json。

转换规则
--------
- 每个 <div class="version-node"> → 一个版本对象
- 条目 <li> 开头的类型徽章 → type 字段（new / opt / fix / refactor）
- <code>x</code> → 行内反引号 `x`（渲染层按反引号切分为代码片段）
- 其余标签剥离、HTML 实体还原、空白归一
- prerelease 由版本号规则推导（后缀式 -beta/-rc，或修订号 ≥ 400 的 beta 更新号）
- 「最新」徽章不入库（渲染层推导为第一个非预发布版本）

用法
----
    python tools/migrate_changelog.py
    python tools/migrate_changelog.py --dry-run     # 只统计不写文件
"""

from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(PROJECT_ROOT, "config", "changelog.html")
DST = os.path.join(PROJECT_ROOT, "config", "changelog.json")

# 徽章类名 / 文案 → 条目类型
_TYPE_BY_CLASS = {
    "badge-new": "new",
    "badge-feat": "new",      # v6.6.0 段落的旧类名，CSS 里无定义
    "badge-opt": "opt",
    "badge-fix": "fix",
    "重构": "refactor",        # 曾出现 class="version-badge badge-重构"
    "refactor": "refactor",
}
_TYPE_BY_LABEL = {
    "新增": "new",
    "优化": "opt",
    "修复": "fix",
    "重构": "refactor",
}
_TYPE_ORDER = ("new", "opt", "fix", "refactor")

_RE_VERSION = re.compile(r'class="version-tag">([^<]+)<')
_RE_LI = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
_RE_BADGE = re.compile(r'^\s*<span class="version-badge ([^"]+)">([^<]+)</span>\s*')
_RE_CODE = re.compile(r"<code>(.*?)</code>", re.S)
_RE_TAG = re.compile(r"<[^>]+>")
_RE_BLANK = re.compile(r"\s+")


def detect_prerelease(version: str) -> bool:
    """按项目版本号规则判断是否为预发布（与 update_utils.version_sort_key 一致）。"""
    v = version.strip().lstrip("vV")
    if "-" in v:                       # v6.7.0-beta.1
        return True
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", v)
    if m:
        return int(m.group(3)) >= 400  # v6.4.402 式 beta 更新号
    return False


def _clean_text(fragment: str) -> str:
    """HTML 片段 → 纯文本（保留行内代码反引号）。"""
    text = _RE_CODE.sub(lambda m: "`" + _RE_TAG.sub("", m.group(1)).strip() + "`", fragment)
    text = _RE_TAG.sub("", text)
    text = html_mod.unescape(text)
    text = text.replace("\u00a0", " ")
    return _RE_BLANK.sub(" ", text).strip()


def parse_items(block: str, warnings: list, version: str) -> list:
    """解析一个版本块内的全部 <li>。"""
    items = []
    for raw in _RE_LI.findall(block):
        m = _RE_BADGE.match(raw)
        if m:
            badge, label = m.group(1), m.group(2).strip()
            body = raw[m.end():]
        else:
            badge, label, body = "", "", raw
        # 文案优先：存在 badge-new 却写「重构」的历史脏数据，应以文案为准
        type_key = _TYPE_BY_LABEL.get(label) or _TYPE_BY_CLASS.get(badge)
        if type_key is None:
            warnings.append(f"{version}: 无法识别的分类 badge={badge!r} label={label!r}")
            type_key = "new"
        text = _clean_text(body)
        if not text:
            warnings.append(f"{version}: 空条目，已跳过")
            continue
        items.append({"type": type_key, "text": text})
    return items


def convert(source: str) -> tuple[dict, list]:
    """把 HTML 全文转换为新结构。"""
    warnings: list = []
    blocks = source.split('<div class="version-node">')[1:]
    if not blocks:
        raise SystemExit("未在 changelog.html 中找到任何 version-node，转换中止")

    versions = []
    seen = set()
    for block in blocks:
        m = _RE_VERSION.search(block)
        if not m:
            warnings.append("存在缺少 version-tag 的节点，已跳过")
            continue
        version = m.group(1).strip()
        if version in seen:
            warnings.append(f"{version}: 重复版本节点，已跳过")
            continue
        seen.add(version)
        # 只解析到 </ul> 为止，避免把后续节点的内容吞进来
        body = block.split("</ul>", 1)[0]
        items = parse_items(body, warnings, version)
        versions.append({
            "version": version,
            "prerelease": detect_prerelease(version),
            "items": items,
        })

    # 保持条目原有顺序 —— 撰写顺序本身携带重要性信息，不做排序
    return {"schema": 1, "versions": versions}, warnings


def main() -> None:
    parser = argparse.ArgumentParser(description="changelog.html → changelog.json")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    parser.add_argument("--source", default=SRC, help="源 HTML 路径")
    parser.add_argument("--target", default=DST, help="目标 JSON 路径")
    args = parser.parse_args()

    if not os.path.isfile(args.source):
        raise SystemExit(f"源文件不存在: {args.source}")

    with open(args.source, "r", encoding="utf-8") as f:
        source = f.read()

    data, warnings = convert(source)
    versions = data["versions"]
    total = sum(len(v["items"]) for v in versions)
    stats: dict[str, int] = {k: 0 for k in _TYPE_ORDER}
    for v in versions:
        for it in v["items"]:
            stats[it["type"]] = stats.get(it["type"], 0) + 1

    print(f"版本数: {len(versions)}")
    print(f"条目数: {total}")
    print("分类统计: " + "  ".join(f"{k}={v}" for k, v in stats.items()))
    print("预发布: " + ", ".join(v["version"] for v in versions if v["prerelease"]))
    if warnings:
        print(f"\n警告 ({len(warnings)} 条):")
        for w in warnings:
            print("  - " + w)

    if args.dry_run:
        print("\nDRY RUN — 未写入文件")
        return

    with open(args.target, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    size = os.path.getsize(args.target)
    print(f"\n已写入 {os.path.relpath(args.target, PROJECT_ROOT)} ({size / 1024:.1f} KB)")


if __name__ == "__main__":
    sys.exit(main())
