# -*- coding: utf-8 -*-
"""第二轮扫描：裸目录名字符串、sys.path 注入、__init__ 再导出、相对 import 深度。

这些是移目录时最容易被漏掉的隐性依赖：
- os.path.join("workers", ...) 形式的路径拼接
- sys.path.insert/append 的目录假设
- 包 __init__.py 的再导出（移动子模块会让 from .x import Y 断掉）
- 相对 import 的层级（跨层移动需要改点数）
"""
import os
import re
import collections

SKIP = (
    ".venv", "__pycache__", ".git", "build", "dist", "Packaged", "PRE_Packaged",
    "qfluentwidgets", "qframelesswindow", "darkdetect", "临时文件", ".codebuddy",
    ".codegraph", ".reasonix", ".idea", ".vs", ".pytest_cache", "backups",
    "screenshots", "docs", "extensions",
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BARE = re.compile(r"""['"](workers|components|plugins|extensions)['"]""")
SYSPATH = re.compile(r"sys\.path\.(insert|append)")
REL = re.compile(r"^from (\.+)[A-Za-z_]")

section = collections.defaultdict(list)
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d not in SKIP]
    for fname in filenames:
        if not fname.endswith(".py"):
            continue
        path = os.path.normpath(os.path.join(dirpath, fname))
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                s = line.strip()
                if BARE.search(s) and not s.startswith(("from ", "import ")):
                    section["bare_dir_string"].append(f"{rel}:{lineno}: {s[:130]}")
                if SYSPATH.search(s):
                    section["syspath"].append(f"{rel}:{lineno}: {s[:130]}")
                m = REL.match(s)
                if m and len(m.group(1)) >= 2:
                    section["deep_relative_import"].append(f"{rel}:{lineno}: {s[:130]}")
                if "package_dir" in s or "find_packages" in s:
                    section["packaging"].append(f"{rel}:{lineno}: {s[:130]}")

for key in section:
    print(f"\n===== {key} ({len(section[key])}) =====")
    for h in section[key][:40]:
        print(h)
    if len(section[key]) > 40:
        print(f"  ... 另 {len(section[key]) - 40} 处")
