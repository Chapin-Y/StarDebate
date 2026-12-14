# -*- coding: utf-8 -*-
"""目录体系迁移工具（无 shim，全量改写引用）

按 **模块/目录粒度** 把代码从旧位置搬到新位置，并把仓库内（含 `plugins/`、
`extensions/`）所有引用改写到位。执行顺序刻意是「先改写引用，后 git mv」：
改写阶段所有文件还在原位，路径推导不会错。

    1. 汇报深度敏感点（``__file__`` 上溯、``'..'`` 拼接）——必须在改写前跑；
    2. 改写绝对 import（含多行括号形式）；
    3. 改写相对 import —— **保持相对性**：按新位置重新推导点数，不把 ``.x`` 变成 ``a.b.x``；
    4. 改写点分模块路径的字符串常量（动态导入 / monkey-patch 注册表）；
    5. ``git mv`` 搬移，保留历史；补建分组层的 ``__init__.py``；``_delete`` 清理拍平后的空包。

映射表 JSON::

    {
      "moves": {
        "workers/ai_analysis": "workers/ai/analysis",
        "components/widgets/star_button.py": "components/widgets/star_button.py"
      },
      "delete": ["components/widgets/star_button"]
    }

目录键整体平移，其下每个 ``.py`` 都会展开成独立映射；同时该目录作为包被
``import`` 的写法也会改写。默认 dry-run。
"""
TOOL_META = {
    "cmd": "mv",
    "desc": "目录/模块迁移并改写引用",
    "danger": True,
    "timeout": 300,
}

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SCAN_DIRS = ("workers", "components", "plugins", "extensions", "plugin_manager",
             "tools", "tests")
SCAN_ROOT_FILES = ("StarDebate.py", "StarDebate_app.py", "star_debate_log.py")

SKIP_DIRS = {"__pycache__", ".git", ".venv", "build", "dist", "Packaged",
             "PRE_Packaged", "_update_staging", "updata_packages", "backups",
             "screenshots", ".idea", ".vs", ".pytest_cache", "临时文件",
             "qfluentwidgets", "qframelesswindow", "darkdetect"}

DEPTH_PATTERN = re.compile(
    r"abspath\(__file__\)"
    r"|os\.path\.dirname\(\s*os\.path"
    r"|[,'\"]\.\.[,'\"]"
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def dotted(rel_path: str) -> str:
    p = rel_path.replace("\\", "/")
    if p.endswith("/__init__.py"):
        p = p[: -len("/__init__.py")]
    elif p.endswith(".py"):
        p = p[: -len(".py")]
    return p.replace("/", ".")


def rel(*parts):
    return "/".join(parts).replace("\\", "/")


def collect_py_files():
    files = [f for f in SCAN_ROOT_FILES if os.path.isfile(os.path.join(ROOT, f))]
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".py"):
                    files.append(rel(os.path.relpath(os.path.join(dirpath, fn), ROOT)))
    return sorted(set(files))


def build_pairs(moves, aliases=None):
    """旧点分名 -> 新点分名。目录展开到每个 .py，并额外登记包自身映射。

    ``aliases`` 用于「拍平单模块包」这类目标不是目录的场景：只登记点分名映射，
    不做文件系统展开（展开由调用方逐文件写明）。
    """
    pairs = []
    for old, new in (aliases or {}).items():
        pairs.append((old.replace("\\", "/").rstrip("."), new.replace("\\", "/").rstrip(".")))
    for old, new in moves.items():
        old = old.replace("\\", "/").rstrip("/")
        new = new.replace("\\", "/").rstrip("/")
        old_abs = os.path.join(ROOT, old.replace("/", os.sep))
        if os.path.isdir(old_abs):
            for dirpath, dirnames, filenames in os.walk(old_abs):
                dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
                for fn in filenames:
                    if not fn.endswith(".py"):
                        continue
                    f_old = rel(os.path.relpath(os.path.join(dirpath, fn), ROOT))
                    suffix = rel(os.path.relpath(os.path.join(dirpath, fn), old_abs))
                    pairs.append((dotted(f_old), dotted(rel(new, suffix))))
            pairs.append((dotted(old), dotted(new)))
        else:
            pairs.append((dotted(old), dotted(new)))
    uniq = {}
    for k, v in pairs:
        uniq[k] = v
    return sorted(uniq.items(), key=lambda kv: -len(kv[0]))


def translate(dotted_name, pairs):
    lookup = dict(pairs)
    if dotted_name in lookup:
        return lookup[dotted_name]
    for old, new in pairs:
        if dotted_name.startswith(old + "."):
            return new + dotted_name[len(old):]
    return None


def new_module_path_of(file_rel, moves):
    """某个源文件在新结构里的相对路径（若在移动清单里）。"""
    f = file_rel.replace("\\", "/")
    best_old, best_new = None, None
    for old, new in moves.items():
        old = old.replace("\\", "/").rstrip("/")
        if f == old or f.startswith(old + "/"):
            if best_old is None or len(old) > len(best_old):
                best_old, best_new = old, new
    if best_old is None:
        return f
    if best_old == f:
        return best_new
    return rel(best_new, f[len(best_old) + 1:])


def resolve_relative(new_file_rel, level, module):
    """在新布局下，把 (所在文件, 点数, 模块名) 解析成绝对点分名。"""
    parts = [p for p in os.path.dirname(new_file_rel).split("/") if p]
    base = parts[: len(parts) - (level - 1)] if level > 1 else parts
    return ".".join(base + ((module or "").split(".") if module else []))


def make_relative(new_file_rel, target_dotted):
    """给定新所在文件与目标绝对名，推导等价的相对 import 文本。"""
    own = [p for p in os.path.dirname(new_file_rel).split("/") if p]
    tgt = target_dotted.split(".")
    # 目标可能是模块或包内子模块：逐层找最长公共前缀
    common = 0
    for a, b in zip(own, tgt):
        if a != b:
            break
        common += 1
    up = len(own) - common
    tail = ".".join(tgt[common:])
    if not tail:
        return None
    return "." * (up + 1) + tail


IMPORT_HDR = re.compile(r"^([ \t]*)(from|import)([ \t]+)")


def rewrite_file(file_rel, text, pairs, moves, report):
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        report["parse_error"].append(f"{file_rel}: {exc}")
        return text

    lines = text.splitlines(keepends=True)
    new_self = new_module_path_of(file_rel, moves)
    edits = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                old_abs = resolve_relative(file_rel, node.level, node.module)
                new_abs = translate(old_abs, pairs)
                if new_abs is None:
                    continue
                # 保持相对性：在新位置重新推导
                candidate = make_relative(new_self, new_abs)
                edits.append((node.lineno, node.end_lineno,
                              ("rel_from", candidate) if candidate else ("abs_from", new_abs)))
            else:
                new_abs = translate(node.module or "", pairs)
                if new_abs is None:
                    continue
                edits.append((node.lineno, node.end_lineno, ("abs_from", new_abs)))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                new_abs = translate(alias.name, pairs)
                if new_abs is None:
                    continue
                edits.append((node.lineno, node.end_lineno, ("abs_import", (alias.name, new_abs))))

    # 去重（同一条 import 走 walk 只出现一次；Import 的多 alias 需合并行号）
    seen = set()
    unique_edits = []
    for e in edits:
        key = (e[0], e[1], e[2])
        if key in seen:
            continue
        seen.add(key)
        unique_edits.append(e)

    for lineno, end_lineno, op in sorted(unique_edits, key=lambda e: -e[0]):
        seg = "".join(lines[lineno - 1:end_lineno])
        kind = op[0]
        if kind == "abs_import":
            old_name, new_name = op[1]
            new_seg = seg.replace(old_name, new_name, 1)
        elif kind == "abs_from":
            m = IMPORT_HDR.match(seg)
            old_mod = re.match(r"[ \t]*from[ \t]+([\w.]+)", seg).group(1)
            new_seg = seg.replace(f"from {old_mod}", f"from {op[1]}", 1)
        else:  # rel_from
            old_text = re.match(r"[ \t]*from[ \t]+(\.+[\w.]*)", seg).group(1)
            new_seg = seg.replace(f"from {old_text}", f"from {op[1]}", 1)
            report["rel_rewritten"].append(f"{file_rel}:{lineno}  {old_text} -> {op[1]}")
        lines[lineno - 1:end_lineno] = [new_seg]

    return rewrite_strings(file_rel, "".join(lines), pairs, report)


STR_MODULE = re.compile(
    r"""(['"])((?:workers|components|plugins|extensions)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\1"""
)
# f"workers.debate.training.{entry}" 形式：前缀段完整匹配，尾部的 .{ 原样保留
STR_MODULE_F = re.compile(
    r"""(['"])((?:workers|components|plugins|extensions)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\.(?=\{)"""
)


def rewrite_strings(file_rel, text, pairs, report):
    def repl(m):
        quote, name = m.group(1), m.group(2)
        new = translate(name, pairs)
        if new is None or new == name:
            return m.group(0)
        report["string_rewritten"].append(f"{file_rel}: {name} -> {new}")
        return f"{quote}{new}{quote}"

    out = STR_MODULE.sub(repl, text)

    def repl_f(m):
        quote, name = m.group(1), m.group(2)
        new = translate(name, pairs)
        if new is None or new == name:
            return m.group(0)
        report["string_rewritten"].append(f"{file_rel}: [f-string] {name} -> {new}")
        return f"{quote}{new}."

    return STR_MODULE_F.sub(repl_f, out)


def report_depth(files, moves):
    """只对**被搬移**的文件报深度敏感点——它们的 ``__file__`` 上溯层数会变。"""
    prefixes = tuple(
        k.replace("\\", "/").rstrip("/") + ("/" if not k.endswith(".py") else "")
        for k in moves
    )
    targets = [f for f in files if f.startswith(prefixes)]
    print(f"\n===== 深度敏感点（仅被搬移的 {len(targets)} 个文件）=====")
    n = 0
    for f in targets:
        path = os.path.join(ROOT, f.replace("/", os.sep))
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for i, line in enumerate(fh, 1):
                s = line.strip()
                if DEPTH_PATTERN.search(s) and not s.startswith("#"):
                    print(f"  {f}:{i}: {s[:120]}")
                    n += 1
    print(f"  合计 {n} 处")
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-depth-report", action="store_true")
    ap.add_argument("--rewrite-only", action="store_true",
                    help="只改写引用，不做任何搬移（用于修补或重跑）")
    args = ap.parse_args()

    with open(args.map, encoding="utf-8") as fh:
        spec = json.load(fh)
    moves = spec["moves"]
    aliases = spec.get("alias", {})
    deletes = [d.replace("\\", "/").rstrip("/") for d in spec.get("delete", [])]

    files = collect_py_files()
    print(f"扫描 .py 文件：{len(files)}")
    if not args.no_depth_report:
        report_depth(files, moves)

    pairs = build_pairs(moves, aliases)
    print(f"\n映射：{len(moves)} 条移动 + {len(aliases)} 条别名 -> {len(pairs)} 个点分路径")

    report = {"parse_error": [], "rel_rewritten": [], "string_rewritten": []}
    # 注意：不能跳过 delete 列里的目录——那里面往往有本批要拍平搬走的模块文件，
    # 它们的 import 同样需要改写。真正的空壳 __init__.py 改写后也会被删除，无害。
    changed = 0
    for f in files:
        path = os.path.join(ROOT, f.replace("/", os.sep))
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        new_text = rewrite_file(f, text, pairs, moves, report)
        if new_text != text:
            changed += 1
            if args.apply:
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new_text)

    print(f"改写引用：{changed} 个文件")
    print(f"  相对 import 重推导：{len(report['rel_rewritten'])} 处")
    for r in report["rel_rewritten"][:25]:
        print("   ", r)
    if len(report["rel_rewritten"]) > 25:
        print(f"    ... 另 {len(report['rel_rewritten']) - 25} 处")
    print(f"  字符串模块路径改写：{len(report['string_rewritten'])} 处")
    for r in report["string_rewritten"]:
        print("   ", r)
    if report["parse_error"]:
        print(f"!! 解析失败 {len(report['parse_error'])} 个文件：")
        for r in report["parse_error"]:
            print("   ", r)
        return 1

    print("\n即将搬移：")
    for old, new in moves.items():
        print(f"  {old}  ->  {new}")
    for d in deletes:
        print(f"  删除空包 {d}")

    if not args.apply:
        print("\n[dry-run] 未写入、未搬移。加 --apply 生效。")
        return 0

    if args.rewrite_only:
        print("\n[--rewrite-only] 引用已改写，跳过搬移。")
        return 0
    # ---- 搬移 ----
    for old, new in moves.items():
        old = old.replace("\\", "/").rstrip("/")
        new = new.replace("\\", "/").rstrip("/")
        new_abs_dir = os.path.dirname(os.path.join(ROOT, new.replace("/", os.sep)))
        os.makedirs(new_abs_dir, exist_ok=True)
        # 分组层补 __init__.py（跳过仓库顶层目录本身）
        parts = new.split("/")
        for i in range(2, len(parts)):
            pkg_dir = os.path.join(ROOT, *parts[:i])
            init = os.path.join(pkg_dir, "__init__.py")
            if os.path.isdir(pkg_dir) and not os.path.isfile(init):
                with open(init, "w", encoding="utf-8") as fh:
                    fh.write(f'"""{(".".join(parts[:i]))} —— 目录体系重排引入的分组层。"""\n')
                print(f"  + {'/'.join(parts[:i])}/__init__.py")
        r = subprocess.run(["git", "mv", old, new], cwd=ROOT,
                           capture_output=True, text=True, shell=False)
        if r.returncode != 0:
            # 目录里混有未跟踪文件时 git mv 会拒：改用文件系统搬迁，
            # 由 git 的 rename 检测在提交时归并历史。
            if os.path.isdir(new_abs):
                print(f"  !! git mv 后目标已存在，中止：{new}")
                return 1
            shutil.move(old_abs, new_abs)
            print(f"  moved(fs) {old} -> {new}  (git mv: {r.stderr.strip()[:70]})")
        else:
            print(f"  moved {old} -> {new}")

    for d in deletes:
        p = os.path.join(ROOT, d.replace("/", os.sep))
        leftovers = [x for x in os.listdir(p) if x != "__pycache__"] if os.path.isdir(p) else []
        if leftovers:
            print(f"  !! {d} 仍有残留 {leftovers}，不自动删除")
            return 1
        r = subprocess.run(["git", "rm", "-r", "--cached", "-f", d], cwd=ROOT,
                           capture_output=True, text=True, shell=False)
        subprocess.run(["git", "clean", "-fd", d], cwd=ROOT, capture_output=True, text=True)
        if os.path.isdir(p):
            for sub in os.listdir(p):
                if sub == "__pycache__":
                    continue
                print(f"  !! {d}/{sub} 未清理")
                return 1
        print(f"  removed {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
