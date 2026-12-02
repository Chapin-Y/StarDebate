# -*- coding: utf-8 -*-
"""第四轮扫描：os.path.join 里分段书写的 workers/<子目录> 与 components/<子目录> 路径。

这类写法不会被 import 改写工具命中，移目录后会让资源定位静默失效
（实测已有 workers/shell/settings/settings_page_base.py 的 BUILTIN_PAGES_DIR）。
"""
import os
import re
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKIP_DIRS = {
    "__pycache__", ".git", ".venv", "build", "dist", "Packaged", "PRE_Packaged",
    "_update_staging", "updata_packages", "backups", "screenshots", ".idea",
    ".vs", ".pytest_cache", "临时文件", "qfluentwidgets", "qframelesswindow",
    "darkdetect",
}

# "workers", "settings"  /  'workers', 'settings', 'pages'
JOIN_SEG = re.compile(r"""(['"])(workers|components|plugins|extensions)\1\s*,\s*(['"])([A-Za-z_][A-Za-z0-9_]*)\3""")

counts = collections.Counter()
rows = []
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
    for fname in filenames:
        if not fname.endswith(".py"):
            continue
        path = os.path.join(dirpath, fname)
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                for m in JOIN_SEG.finditer(line):
                    seg = f"{m.group(2)}/{m.group(4)}"
                    counts[seg] += 1
                    rows.append((rel, lineno, seg, line.strip()[:120]))

print(f"分段书写的目录路径引用：{len(rows)} 处，涉及 {len(counts)} 个不同子目录\n")
for (rel, lineno, seg, text) in rows:
    print(f"{rel}:{lineno}  [{seg}]  {text}")
print("\n按目录聚合：")
for k, v in counts.most_common():
    print(f"  {v:3d}  {k}")
