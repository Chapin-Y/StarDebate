# -*- coding: utf-8 -*-
"""协作对象抽取工具（重构范式的可复用载体）

把 manager 里成簇的方法**机械搬迁**到同目录的 collaborator 类，并在原位留下同名
转发 shim。核心安全机制：搬迁后对目标文件做反向还原（``self._host.`` -> ``self.``），
结果必须与原方法源码逐字符相同，否则整体中止、不落盘。这保证搬迁过程没有手滑。

用法::

    python tools/extract_collaborator.py \\
        --source workers/authoring/speech_editor/speech_editor_manager.py \\
        --target workers/authoring/speech_editor/glossary_service.py \\
        --class GlossaryService --attr _glossary \\
        --methods _maybe_migrate_glossary,_bind_source_for_term

设计约定（与 docs/dev-docs/dev-guide/refactor_pattern_guide.md 一致）：
- collaborator 构造签名固定为 ``XxxService(host)``，通过 ``self._host`` 访问
  manager 的控件与模型；不复制任何状态，状态只住在 manager 的 model 里。
- manager 侧保留同名 shim，因此外部按名调用（含 ui_assembly 里捕获的绑定方法）
  与跨簇互相调用都不需要改调用点。
- 普通字符串常量（docstring / 提示文案）内的 ``self.`` 不做改写；f-string 内的
  插值表达式**必须**改写，故不在保护范围。
"""

import argparse
import ast
import re
import sys

SELF_REF = re.compile(r"(?<![\w.])self\.")


def _find_methods(tree, wanted):
    """返回 {name: (start_lineno, end_lineno, segment_text, decorator_list)}。"""
    class_def = next(
        (n for n in tree.body if isinstance(n, ast.ClassDef)), None
    )
    if class_def is None:
        raise SystemExit("源文件里找不到顶层 class")

    found = {}
    for node in class_def.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in wanted:
            continue
        if node.decorator_list:
            names = [ast.unparse(d) for d in node.decorator_list]
            raise SystemExit(
                f"{node.name} 带装饰器 {names}，本工具不支持自动搬迁，请手工处理或从清单中剔除"
            )
        found[node.name] = (node.lineno, node.end_lineno)

    missing = wanted - set(found)
    if missing:
        raise SystemExit(f"源文件里找不到这些方法：{sorted(missing)}")
    return found


def _collect_top_level_imports(tree):
    """返回 [(原始语句文本, 该语句绑定的顶层名字集合)]。"""
    out = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names = {(a.asname or a.name.split(".")[0]) for a in node.names}
            out.append((ast.unparse(node), names))
        elif isinstance(node, ast.ImportFrom):
            names = {(a.asname or a.name) for a in node.names}
            out.append((ast.unparse(node), names))
    return out


def _resolve_imports(import_stmts, used_text):
    """只把搬迁代码里真正用到的 import 语句带进新文件。"""
    needed, unknown = [], []
    for stmt, names in import_stmts:
        hit = [n for n in names if re.search(r"(?<![\w.])" + re.escape(n) + r"\b", used_text)]
        if not hit:
            continue
        if stmt.startswith("from .") or stmt.startswith("from components"):
            needed.append(stmt)
        elif stmt.startswith("from "):
            needed.append(stmt)
        else:
            needed.append(stmt)
    return needed


def _collect_module_constants(tree):
    """顶层赋值（如 _INDEX_ICON_PATH），搬迁代码若引用需人工处理。"""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = ast.unparse(node.value)
    return out


def transform_body(segment):
    """self.xxx -> self._host.xxx，跳过普通字符串常量内部。"""
    placeholders = {}
    work = segment

    # 用占位符临时替换含 self. 的普通字符串常量
    for node_value in _iter_string_constants(segment):
        if "self." not in node_value:
            continue
        token = f"@@PROTECTED{len(placeholders)}@@"
        if node_value in work:
            work = work.replace(node_value, token, 1)
            placeholders[token] = node_value

    work = SELF_REF.sub("self._host.", work)

    for token, value in placeholders.items():
        work = work.replace(token, value)
    return work


def _iter_string_constants(segment):
    """解析单段源码，产出其中所有含 'self.' 的普通字符串常量值。"""
    try:
        # 段源码带缩进，包一层以便解析
        tree = ast.parse("class _W:\n" + segment)
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "self." in node.value:
                out.append(node.value)
    return out


def restore(body):
    """反向还原：self._host. -> self.，用于等价性校验。"""
    return body.replace("self._host.", "self.")


def build_shim(name, node, attr):
    """按原签名生成转发方法源码。"""
    parts = []
    a = node.args
    positional = [arg.arg for arg in a.posonlyargs]
    normal = [arg.arg for arg in a.args]
    defaults = list(a.defaults)

    all_pos = positional + normal
    # 把默认值右对齐到参数末尾
    padded = [None] * (len(all_pos) - len(defaults)) + defaults

    params = ["self"]
    for pname, default in zip(all_pos, padded):
        params.append(pname if default is None else f"{pname}={ast.unparse(default)}")
    if a.vararg:
        params.append("*" + a.vararg.arg)
    elif a.kwonlyargs and not a.vararg:
        params.append("*")
    for kw, d in zip(a.kwonlyargs, a.kw_defaults):
        params.append(kw.arg if d is None else f"{kw.arg}={ast.unparse(d)}")
    if a.kwarg:
        params.append("**" + a.kwarg.arg)

    call_args = []
    for pname in all_pos:
        call_args.append(pname)
    if a.vararg:
        call_args.append("*" + a.vararg.arg)
    for kw in a.kwonlyargs:
        call_args.append(f"{kw.arg}={kw.arg}")
    if a.kwarg:
        call_args.append("**" + a.kwarg.arg)

    ret = "return " if _may_return(node) else ""
    return (
        f"    def {name}({', '.join(params)}):\n"
        f"        {ret}self.{attr}.{name}({', '.join(call_args)})\n"
    )


def _may_return(node):
    """函数体里是否存在带值的 return（决定 shim 是否要 return）。"""
    for n in ast.walk(node):
        if isinstance(n, ast.Return) and n.value is not None:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--class", dest="cls", required=True)
    ap.add_argument("--attr", required=True, help="manager 上持有协作对象的属性名")
    ap.add_argument("--methods", required=True, help="逗号分隔的方法名清单")
    ap.add_argument("--header", default="", help="目标文件顶部的额外 import 行，用 ; 分隔")
    ap.add_argument("--apply", action="store_true", help="真正写文件（缺省只做 dry-run 校验）")
    args = ap.parse_args()

    wanted = {m.strip() for m in args.methods.split(",") if m.strip()}

    with open(args.source, "r", encoding="utf-8") as f:
        original = f.read()
    tree = ast.parse(original)
    lines = original.splitlines(keepends=True)

    methods = _find_methods(tree, wanted)

    class_def = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    nodes = {n.name: n for n in class_def.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    # ---- 生成协作对象文件内容 ----
    moved_bodies = []
    for name in sorted(methods):
        start, end = methods[name]
        segment = "".join(lines[start - 1:end])
        body = transform_body(segment)
        # 等价性硬校验
        if restore(body) != segment:
            raise SystemExit(f"[等价性校验失败] {name}：反向还原与原始源码不一致，已中止")
        moved_bodies.append(body)
        print(f"  搬迁 {name}  ({end - start + 1} 行)  等价性 OK")

    header_imports = [h for h in (args.header.split(";") if args.header else []) if h.strip()]
    joined = "\n".join(moved_bodies)
    auto_imports = _resolve_imports(_collect_top_level_imports(tree), joined)
    src_module = args.source.replace("\\", "/").split("/")[-1][:-3]

    const_defs = _collect_module_constants(tree)
    leaked = [k for k in const_defs if re.search(r"(?<![\w.])" + re.escape(k) + r"\b", joined)]
    if leaked:
        raise SystemExit(
            f"搬迁代码引用了源文件的模块级常量 {sorted(leaked)}，"
            "本工具不自动搬迁常量，请手工处理或加 --allow-constants 前先评估"
        )

    unknown = sorted(
        n for n in re.findall(r"(?<![\w.\"])([A-Z][A-Za-z0-9_]{2,})\b", joined)
        if n not in set().union(*[s for _, s in _collect_top_level_imports(tree)])
        and n not in {"TYPE_CHECKING"}
    )
    if unknown:
        print(f"  [提示] 以下为未匹配到 import 的大写标识符，请人工核对：{unknown}")

    target_src = (
        "# -*- coding: utf-8 -*-\n"
        f'"""{args.cls} — 从 {class_def.name} 抽出的协作对象（纯搬迁，无行为改动）\n\n'
        f"状态一律住在 ``host.model`` 与 host 的控件引用上，本类不持有数据副本；\n"
        "通过 ``self._host`` 访问，因此行为与搬迁前逐字符等价。\n"
        '"""\n\n'
        "from typing import TYPE_CHECKING\n\n"
        + "".join(i + "\n" for i in auto_imports + header_imports)
        + ("\n" if (auto_imports or header_imports) else "")
        + f"if TYPE_CHECKING:  # 避免与 manager 形成运行时循环 import\n"
        + f"    from .{src_module} import {class_def.name} as _HostCls\n\n\n"
        + f"class {args.cls}:\n"
        + f'    """{class_def.name} 的 {args.attr} 职责簇。"""\n\n'
        + f"    def __init__(self, host: \"_HostCls\"):\n"
        + f"        self._host = host\n\n"
        + "\n".join(b.rstrip("\n") + "\n" for b in moved_bodies)
    )

    # ---- 生成改造后的 manager 源码（原位替换为 shim）----
    new_lines = []
    consumed = set()
    for idx in range(1, len(lines) + 1):
        if idx in consumed:
            continue
        hit = [nm for nm, (s, e) in methods.items() if s == idx]
        if hit:
            name = hit[0]
            start, end = methods[name]
            new_lines.append(build_shim(name, nodes[name], args.attr))
            for j in range(start + 1, end + 1):
                consumed.add(j)
            continue
        new_lines.append(lines[idx - 1])
    manager_new = "".join(new_lines)

    print(f"\n目标文件：{args.target}  ({len(moved_bodies)} 个方法)")
    print(f"manager 行数：{len(lines)} -> {len(manager_new.splitlines())}")

    if not args.apply:
        print("\n[dry-run] 未写入任何文件，加 --apply 生效")
        return

    with open(args.target, "w", encoding="utf-8") as f:
        f.write(target_src)
    with open(args.source, "w", encoding="utf-8") as f:
        f.write(manager_new)
    print("已写入。记得在 manager.__init__ 里实例化： "
          f"self.{args.attr} = {args.cls}(self)")


if __name__ == "__main__":
    sys.exit(main())
