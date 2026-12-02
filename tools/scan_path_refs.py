# -*- coding: utf-8 -*-
"""重构前置扫描：找出 import 语句之外硬编码的模块/目录路径引用。

移目录时 import 语句可以机械改写，但字符串里的路径（动态导入、日志 module 字段、
资源定位、打包清单）不会被改写，会静默失效。本脚本把这些点全部列出来。
"""
import os
import re
import sys
import collections

SKIP = (
    ".venv", "__pycache__", ".git", "build", "dist", "Packaged", "PRE_Packaged",
    "qfluentwidgets", "qframelesswindow", "darkdetect", "临时文件", ".codebuddy",
    ".codegraph", ".reasonix", ".idea", ".vs", ".pytest_cache", "backups",
    "screenshots", "docs", "tools", "tests", "extensions", "plugins",
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PAT = re.compile(r"""['"](workers|components)[./][A-Za-z0-9_/.\-]*['"]""")

hits = []
by_target = collections.Counter()
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d not in SKIP]
    for fname in filenames:
        if not fname.endswith(".py"):
            continue
        path = os.path.normpath(os.path.join(dirpath, fname))
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                stripped = line.strip()
                if stripped.startswith(("from ", "import ")):
                    continue
                for m in PAT.finditer(line):
                    hits.append((rel, lineno, stripped[:140]))
                    by_target[m.group(0).strip("'\"")] += 1

print(f"非 import 语句的路径字符串引用：{len(hits)} 处\n")
for rel, lineno, text in hits:
    print(f"{rel}:{lineno}: {text}")
print("\n按目标模块聚合（top 30）：")
for k, v in by_target.most_common(30):
    print(f"  {v:4d}  {k}")
