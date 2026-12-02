# -*- coding: utf-8 -*-
"""全仓 import 静态解析门禁。

目录体系重排后，最致命的失效不是测试跑不过，而是**引用指向了不存在的模块**却
因为分支/懒加载而没被发现。本测试不执行任何被测代码，纯 AST + 文件系统解析，
证明三件事：

1. 每一条 ``import a.b.c`` / ``from a.b.c import X`` 都能落到真实存在的 .py / 包目录；
2. ``from a.b.c import X`` 里的 ``X`` 确实在 ``a/b/c.py`` 的顶层命名空间里
   （def / class / 赋值 / 顶层 import / __all__），否则是拼写漂移；
3. 不存在指向**已被搬走的旧路径**的残留引用。

覆盖范围含 ``plugins/``（该目录被 .gitignore 忽略，重排后不会随仓库回滚，
所以只能靠本测试兜底）。
"""

import ast
import os

import pytest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)

# 可解析为顶层包的搜索根：仓库根 + components/（复刻 StarDebate.py 的 sys.path 注入）
SEARCH_ROOTS = (_REPO_ROOT, os.path.join(_REPO_ROOT, "components"))

SCAN_DIRS = (
    "workers",
    "components",
    "plugins",
    "extensions",
    "plugin_manager",
    "tools",
    "tests",
)
SCAN_ROOT_FILES = ("StarDebate.py", "StarDebate_app.py", "star_debate_log.py")

SKIP_DIRS = {
    "__pycache__", ".git", ".venv", "build", "dist", "Packaged", "PRE_Packaged",
    "_update_staging", "updata_packages", "backups", "screenshots", ".idea",
    ".vs", ".pytest_cache", "临时文件", "qfluentwidgets", "qframelesswindow",
    "darkdetect",
}

# 只校验这些顶层包，第三方与标准库不参与解析
OWNED_ROOTS = {"workers", "components", "plugins", "extensions", "siui",
               "plugin_manager"}


def _iter_source_files():
    files = [f for f in SCAN_ROOT_FILES if os.path.isfile(os.path.join(_REPO_ROOT, f))]
    for d in SCAN_DIRS:
        base = os.path.join(_REPO_ROOT, d)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            for fn in filenames:
                if fn.endswith(".py"):
                    files.append(os.path.relpath(os.path.join(dirpath, fn), _REPO_ROOT))
    return sorted(files)


def _resolve_module(dotted: str, extra_roots=()):
    """点分模块名 -> (类型, 路径)。类型: 'module' | 'package' | None。"""
    parts = dotted.split(".")
    for root in tuple(SEARCH_ROOTS) + tuple(extra_roots):
        as_module = os.path.join(root, *parts) + ".py"
        as_package = os.path.join(root, *parts, "__init__.py")
        if os.path.isfile(as_module):
            return "module", as_module
        if os.path.isfile(as_package):
            return "package", as_package
    return None, None


def _top_level_names(path: str):
    """收集模块顶层可见名字（含 import 绑定名与 __all__）。"""
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        tree = ast.parse(fh.read(), filename=path)

    names = set()
    wildcard = False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                names.update(n.id for n in ast.walk(t) if isinstance(n, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    wildcard = True
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.For):
            names.update(n.id for n in ast.walk(node.target) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Try,)):
            # try/except 里的 fallback import 也算顶层可见
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    for alias in sub.names:
                        if alias.name == "*":
                            wildcard = True
                        names.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(sub, (ast.FunctionDef, ast.ClassDef)):
                    names.add(sub.name)
                elif isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        names.update(n.id for n in ast.walk(tgt) if isinstance(n, ast.Name))
    has_module_getattr = any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "__getattr__"
        for n in tree.body
    )
    return names, wildcard, has_module_getattr


def _search_roots_for(file_rel: str):
    """插件有自己的顶层包：plugins/<id>/main.py 里 ``from workers.x import y``
    指的是插件目录下的 workers/，不是仓库根的 workers/。"""
    parts = file_rel.replace("\\", "/").split("/")
    if len(parts) >= 2 and parts[0] == "plugins":
        return (os.path.join(_REPO_ROOT, "plugins", parts[1]),)
    if len(parts) >= 2 and parts[0] == "extensions":
        return (os.path.join(_REPO_ROOT, "extensions", parts[1]),)
    return ()


def _relative_target(file_path: str, level: int, module):
    """相对 import 解析为点分绝对名。"""
    rel_dir = os.path.dirname(file_path)
    parts = [p for p in rel_dir.replace("\\", "/").split("/") if p]
    base = parts[: len(parts) - (level - 1)] if level > 1 else parts
    tail = [p for p in (module or "").split(".") if p]
    return ".".join(base + tail)


def _collect_imports(file_path: str):
    """返回 [(绝对模块名, 被导入的名字列表或 None, 行号)]。"""
    full = os.path.join(_REPO_ROOT, file_path)
    with open(full, "r", encoding="utf-8", errors="ignore") as fh:
        src = fh.read()
    try:
        tree = ast.parse(src, filename=full)
    except SyntaxError:
        return None  # 交由其它测试报告，这里跳过

    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                mod = _relative_target(file_path, node.level, node.module)
            else:
                mod = node.module or ""
            out.append((mod, [a.name for a in node.names], node.lineno))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                out.append((alias.name, None, node.lineno))
    return out


def _build_cases():
    cases = []
    for rel in _iter_source_files():
        imports = _collect_imports(rel.replace("\\", "/"))
        if imports is None:
            continue
        for mod, names, lineno in imports:
            root = mod.split(".")[0]
            if root not in OWNED_ROOTS:
                continue
            cases.append((rel, mod, names, lineno))
    return cases

CASES = _build_cases()


def test_case_list_is_not_empty():
    """守卫：扫描器本身失灵时要报错，而不是让下面两个参数化测试空跑通过。"""
    assert len(CASES) > 300, f"仅解析到 {len(CASES)} 条自有包 import，扫描范围可能失效"
    assert len(_iter_source_files()) > 200, "源文件扫描数量异常偏低"


@pytest.mark.parametrize(
    "rel,mod,names,lineno",
    CASES,
    ids=[f"{c[0]}:{c[3]}" for c in CASES],
)
def test_import_target_exists(rel, mod, names, lineno):
    kind, _ = _resolve_module(mod, _search_roots_for(rel))
    assert kind is not None, (
        f"{rel}:{lineno} 引用了不存在的模块 {mod!r}"
        f"（目录重排后的残留引用 / 拼写漂移）"
    )


@pytest.mark.parametrize(
    "rel,mod,names,lineno",
    [c for c in CASES if c[2] and all(n != "*" for n in c[2])],
    ids=[f"{c[0]}:{c[3]}" for c in CASES if c[2] and all(n != "*" for n in c[2])],
)
def test_imported_names_are_defined_at_target(rel, mod, names, lineno):
    kind, path = _resolve_module(mod, _search_roots_for(rel))
    if path is None:  # 由上一个测试负责报错
        pytest.skip("模块不存在，见 test_import_target_exists")

    defined, wildcard, has_getattr = _top_level_names(path)
    if wildcard:
        pytest.skip(f"{mod} 存在 import *，命名空间不静态可判定")
    if has_getattr:
        pytest.skip(f"{mod} 用模块级 __getattr__ 惰性导出，命名空间不静态可判定")

    for name in names:
        if kind == "package":
            sub, _ = _resolve_module(f"{mod}.{name}", _search_roots_for(rel))
            if sub is not None:
                continue
        assert name in defined, (
            f"{rel}:{lineno} 从 {mod!r} 导入 {name!r}，"
            f"但 {os.path.relpath(path, _REPO_ROOT)} 顶层没有这个名字"
        )
