# -*- coding: utf-8 -*-
"""第三轮扫描：非 .py 载体里引用的 Python 模块路径。

注册表 JSON、QSS、.stp/.sep manifest、文档中的模块点分路径 —— 这些不会被
import 改写工具覆盖，移目录后会导致页面注册表/插件入口静默失效。
"""
import os
import re
import json
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKIP_DIRS = {
    ".venv", "__pycache__", ".git", "build", "dist", "Packaged", "PRE_Packaged",
    "qfluentwidgets", "qframelesswindow", "darkdetect", "临时文件", ".codebuddy",
    ".codegraph", ".reasonix", ".idea", ".vs", ".pytest_cache", "backups",
    "screenshots", "_update_staging", "updata_packages", "node_modules",
}

MOD = re.compile(r"\b((?:workers|components|plugins|extensions)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\b")

hits = collections.defaultdict(list)
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
    top = dirpath.replace("\\", "/").split("/")
    if top and top[0] in ("docs",):
        continue  # 文档单独统计
    for fname in filenames:
        if fname.endswith(".py"):
            continue
        if not fname.endswith((".json", ".md", ".txt", ".iss", ".template", ".qss", ".html", ".toml", ".cfg", ".ini")):
            continue
        path = os.path.normpath(os.path.join(dirpath, fname))
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError:
            continue
        for m in MOD.finditer(text):
            hits[rel].append(m.group(1))

total = 0
for rel in sorted(hits):
    uniq = sorted(set(hits[rel]))
    total += len(hits[rel])
    print(f"{rel}  ({len(hits[rel])} 处)")
    for u in uniq[:12]:
        print(f"    {u}")
    if len(uniq) > 12:
        print(f"    ... 另 {len(uniq) - 12} 个不同模块")
print(f"\n非 py 文件中的模块路径引用总数：{total}")
