# -*- coding: utf-8 -*-
"""搬迁文件的符号解析门禁（阶段 1/2 机械搬迁的硬校验）

背景：extract_collaborator.py 的自动 import 只按大写标识符提示未匹配名，
被搬走的代码若以小写名引用宿主的模块级函数/常量，会静默留下 NameError；
同理，绝对导入被误写成相对导入（`from .PyQt5...`）只有真正执行到才暴露。

本门禁不依赖宿主关联，直接对搬迁目录里每个文件做作用域分析：
函数体内引用、且不在任何外层**函数**作用域里绑定的名字，必须能在模块命名空间
或内建命名空间找到。外加一条导入形态检查：绝对导入不允许以点开头的假包名出现。
"""

import builtins
import re
import symtable
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 机械搬迁产出的目录（阶段 1 = services，阶段 2 = mixins）
RELOCATED_DIRS = [
    ROOT / "workers" / "authoring" / "speech_editor" / "services",
    ROOT / "workers" / "shell" / "star_debate" / "mixins",
]

BUILTIN_NAMES = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__spec__",
    "__loader__", "__builtins__", "__class__", "__debuggenerator__",
}

# 绝对导入被误加点：from .PyQt5 / from .components / from .workers ...
BAD_ABSOLUTE_RELATIVE = re.compile(
    r"(?m)^\s*from \.(PyQt5|components|workers|darkdetect|qfluentwidgets"
    r"|qframelesswindow|plugin_manager|style)\b"
)


def _relocated_files():
    out = []
    for d in RELOCATED_DIRS:
        if d.is_dir():
            out.extend(sorted(p for p in d.glob("*.py") if p.name != "__init__.py"))
    return out


FILES = _relocated_files()
IDS = [str(p.relative_to(ROOT)) for p in FILES]


def _collect(top):
    """返回 [(scope, parent_chain, table)]，scope 为函数/模块级作用域。"""
    out = []

    def walk(tbl, chain):
        is_func = tbl.get_type() in ("function", "lambda", "module")
        new_chain = chain + [tbl] if is_func else chain
        if is_func:
            out.append((tbl, new_chain))
        for child in tbl.get_children():
            walk(child, new_chain)

    walk(top, [])
    return out


def _local_names(tbl):
    # 形参在部分 CPython 版本里 is_local() 为 False，必须一并计入，
    # 否则闭包引用外层形参会被误报为悬空全局。
    return {s.get_name() for s in tbl.get_symbols()
            if s.is_local() or s.is_parameter() or s.is_imported()}


def undefined_symbols(path):
    src = path.read_text(encoding="utf-8")
    top = symtable.symtable(src, str(path), "exec")
    module_names = {s.get_name() for s in top.get_symbols()}
    problems = []
    for tbl, chain in _collect(top):
        if tbl is top:
            continue
        provided = module_names | BUILTIN_NAMES
        for outer in chain[:-1]:  # 外层函数作用域（闭包）与模块层
            provided |= _local_names(outer)
        for sym in tbl.get_symbols():
            name = sym.get_name()
            if name in provided or sym.is_local() or sym.is_parameter():
                continue
            if not sym.is_referenced():
                continue
            if sym.is_imported() or sym.is_namespace():
                continue
            line = getattr(sym, "get_lineno", lambda: 0)() or 0
            problems.append((name, line))
    return problems


@pytest.mark.parametrize("path", FILES, ids=IDS)
def test_no_dangling_global_reference(path):
    """搬迁文件里的每个全局引用都必须真实存在（防 NameError）。"""
    problems = undefined_symbols(path)
    assert not problems, (
        f"{path.name} 存在未解析的全局引用："
        + ", ".join(f"{n} (L{ln})" for n, ln in sorted(set(problems)))
    )


@pytest.mark.parametrize("path", FILES, ids=IDS)
def test_absolute_imports_not_prefixed_with_dots(path):
    """绝对导入不得被写成相对导入（`from .PyQt5...` 一类假包）。"""
    text = path.read_text(encoding="utf-8")
    hit = BAD_ABSOLUTE_RELATIVE.search(text)
    assert hit is None, f"{path.name} 第 {text[:hit.start()].count(chr(10)) + 1} 行：{hit.group(0)!r}"
