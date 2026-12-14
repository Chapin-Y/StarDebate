"""tools 目录注册表 —— 静态解析（不执行）tools/*.py。

调试台 `@scan` 只加载扫描时刻真实存在的 ``tools/*.py``：

- 模块级 ``TOOL_META`` 提供短名 / 说明 / 危险标记 / 超时；
- 没有 ``TOOL_META`` 的脚本按文件名去前缀 + docstring 首句兜底；
- 参数补全从 ``argparse.add_argument`` 调用里静态提取，不写元数据；
- 全程使用 ast，不 import 脚本，避免模块级 QApplication / 顶层执行等副作用。
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from PyQt5.QtCore import QObject, pyqtSignal

from components.resources.res_path import get_resource_root


# 文件名兜底时去掉的通用前缀（按长度优先匹配）
_NAME_PREFIXES = (
    "test_", "preview_", "verify_", "check_", "build_", "gen_", "self_test_",
)

# 未显式标注 danger 时的默认危险脚本
_DANGER_STEMS = (
    "build_", "gen_release", "gen_patch", "gen_version_patch", "relocate",
    "test_webengine_install", "extract_collaborator", "pack_stp",
)

# 这些 argparse action 不接收值
_NO_VALUE_ACTIONS = {
    "store_true", "store_false", "store_const", "count", "help", "version",
}

_TYPE_HINTS = {
    "int": "<int>",
    "float": "<float>",
    "str": "<str>",
}


@dataclass
class ToolArg:
    """一个命令行参数（来自 argparse.add_argument）。"""

    flag: str
    desc: str = ""
    takes_value: bool = False
    value_hint: str = "<值>"
    aliases: list[str] = field(default_factory=list)

    def all_flags(self) -> list[str]:
        return [self.flag] + list(self.aliases)

    def label(self) -> str:
        if not self.takes_value:
            return self.flag
        return f"{self.flag} {self.value_hint}"


@dataclass
class ToolInfo:
    """一个可执行的 tools 脚本。"""

    name: str
    path: str
    desc: str = ""
    args: list[ToolArg] = field(default_factory=list)
    args_text: str = ""
    danger: bool = False
    timeout: int = 120
    has_meta: bool = False

    def args_display(self, limit: int = 6) -> str:
        """参考页 / 补全用的一行参数摘要。"""
        if self.args:
            labels = [a.label() for a in self.args[:limit]]
            if len(self.args) > limit:
                labels.append("...")
            return " ".join(labels)
        return self.args_text


def _literal(node, default=None):
    """安全求值；失败返回 default。"""
    try:
        return ast.literal_eval(node)
    except Exception:
        return default


def _sanitize_name(raw: str) -> str:
    """命令行短名只保留小写字母、数字、下划线和连字符。"""
    name = (raw or "").strip().lower()
    name = re.sub(r"[^a-z0-9_\-]", "", name)
    name = name.strip("_-")
    return name


def _fallback_name(stem: str) -> str:
    low = stem.lower()
    for prefix in _NAME_PREFIXES:
        if low.startswith(prefix):
            low = low[len(prefix):]
            break
    # 过长的兜底名取首段（如 export_preview_faker → export），保持指令简短
    if len(low) > 14 and "_" in low:
        head = low.split("_", 1)[0]
        if len(head) >= 3 and head != "scan":
            low = head
    return _sanitize_name(low) or _sanitize_name(stem) or "tool"


def _first_doc_line(tree: ast.AST) -> str:
    doc = ast.get_docstring(tree) or ""
    for line in doc.splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def _const_str(node) -> str:
    """从 ast 节点取字符串常量（支持 ``"a" + "b"`` 简单拼接）。"""
    if node is None:
        return ""
    value = _literal(node)
    if isinstance(value, str):
        return value
    return ""


class _ArgVisitor(ast.NodeVisitor):
    """提取 ``xxx.add_argument(...)`` 调用。"""

    def __init__(self):
        self.args: list[ToolArg] = []
        self._seen: set[str] = set()

    def visit_Call(self, node: ast.Call):
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_argument"):
            self.generic_visit(node)
            return

        flags = [
            a.value for a in node.args
            if isinstance(a, ast.Constant) and isinstance(a.value, str)
            and a.value.startswith("-")
        ]
        if not flags:
            self.generic_visit(node)
            return

        kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        action = _const_str(kwargs.get("action"))
        help_text = _const_str(kwargs.get("help"))
        metavar = _const_str(kwargs.get("metavar"))

        nargs = _literal(kwargs.get("nargs"), None)
        takes_value = action not in _NO_VALUE_ACTIONS and nargs != 0

        hint = "<值>"
        if metavar:
            hint = f"<{metavar}>"
        else:
            type_node = kwargs.get("type")
            if isinstance(type_node, ast.Name):
                hint = _TYPE_HINTS.get(type_node.id, "<值>")

        # 优先长选项作为展示名，短选项仍可手敲
        flag = max(flags, key=len)
        if flag in self._seen:
            self.generic_visit(node)
            return
        self._seen.add(flag)
        self.args.append(ToolArg(
            flag=flag,
            desc=help_text,
            takes_value=takes_value,
            value_hint=hint,
            aliases=[f for f in flags if f != flag],
        ))
        self.generic_visit(node)


def _extract_args(tree: ast.AST) -> list[ToolArg]:
    visitor = _ArgVisitor()
    visitor.visit(tree)
    visitor.args.sort(key=lambda a: (not a.flag.startswith("--"), a.flag))
    return visitor.args


# ── 手写 sys.argv 参数提取 ────────────────────────────────────
#
# 一部分 tools 脚本不用 argparse，而是：
#     for arg in sys.argv[1:]:
#         a = arg.lstrip("-").lower()
#         if a in ("beta", "chain"): ...
#         elif a == "smoke": ...
# 或：
#     if "--smoke" in sys.argv: ...
# 这里做一层轻量污点分析，把这些字符串常量还原成 --flag 候选。

_FLAG_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]*$")


def _target_names(node) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        names = []
        for elt in node.elts:
            names.extend(_target_names(elt))
        return names
    return []


def _refs_argv(node) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == "argv":
            return True
        if isinstance(n, ast.Name) and n.id == "argv":
            return True
    return False


def _taint_state(node, taint: dict[str, bool]):
    """返回 None=未污染；False=原始 argv token；True=lstrip('-') 后的裸名。"""
    found = False
    dashless = False
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in taint:
            found = True
            dashless = dashless or taint[n.id]
        if isinstance(n, ast.Attribute) and n.attr == "argv":
            found = True
    return dashless if found else None


def _expr_dashless(node, taint: dict[str, bool]) -> bool:
    """表达式是否做过 lstrip('-') / strip('-')（得到裸参数名）。"""
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        func = n.func
        if not (isinstance(func, ast.Attribute) and func.attr in ("lstrip", "strip")):
            continue
        if _taint_state(func.value, taint) is None:
            continue
        for arg in n.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                if "-" in arg.value:
                    return True
    return False


def _legacy_taint(tree: ast.AST) -> dict[str, bool]:
    taint: dict[str, bool] = {}
    for _ in range(6):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.For) and _refs_argv(node.iter):
                for name in _target_names(node.target):
                    if name not in taint:
                        taint[name] = False
                        changed = True
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = getattr(node, "value", None)
                if value is None:
                    continue
                if _taint_state(value, taint) is None:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                dashless = _expr_dashless(value, taint)
                for target in targets:
                    for name in _target_names(target):
                        old = taint.get(name)
                        if old is None or (dashless and not old):
                            taint[name] = dashless
                            changed = True
        if not changed:
            break
    return taint


def _collect_flag_strings(node, dashless: bool) -> set[str]:
    values: list[str] = []
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        values = [node.value]
    elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                values.append(elt.value)

    flags = set()
    for raw in values:
        value = raw.strip()
        if not value or len(value) > 30 or " " in value:
            continue
        if value.startswith("-"):
            flags.add(value)
        elif dashless and _FLAG_RE.match(value):
            # 单字符裸参数按短选项展示（脚本里的 "t" 实际对应 -t）
            flags.add(("-" if len(value) == 1 else "--") + value)
    return flags


def _extract_legacy_args(tree: ast.AST) -> list[ToolArg]:
    taint = _legacy_taint(tree)
    if not taint:
        return []

    flags: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            left = node.left
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)):
                    state = _taint_state(left, taint)
                    if state is not None:
                        flags |= _collect_flag_strings(comp, state)
                    state = _taint_state(comp, taint)
                    if state is not None:
                        flags |= _collect_flag_strings(left, state)
                elif isinstance(op, (ast.In, ast.NotIn)):
                    state = _taint_state(comp, taint)
                    if state is not None:
                        flags |= _collect_flag_strings(left, state)
                    state = _taint_state(left, taint)
                    if state is not None:
                        flags |= _collect_flag_strings(comp, state)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr not in ("startswith", "endswith"):
                continue
            if _taint_state(node.func.value, taint) is None:
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    value = arg.value.strip()
                    if value.startswith("-"):
                        flags.add(value)

    return [ToolArg(flag=f, desc="脚本自定义参数") for f in sorted(flags)]


def _merge_legacy_args(args: list[ToolArg], tree: ast.AST,
                        docstring: str) -> list[ToolArg]:
    """把手写 argv 参数追加到 argparse 结果，并尽量从 docstring 补说明。"""
    known = {a.flag for a in args}
    for legacy in _extract_legacy_args(tree):
        if legacy.flag in known:
            continue
        for line in docstring.splitlines():
            if legacy.flag not in line:
                continue
            text = line.strip()
            if "#" in text:
                text = text.split("#", 1)[1].strip()
            legacy.desc = text
            break
        args.append(legacy)
        known.add(legacy.flag)
    return args


def _read_source(path: str) -> str:
    last_error = None
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError as exc:
            last_error = exc
    raise ValueError(f"无法解码源码: {last_error}")


def _parse_tool(path: str) -> ToolInfo:
    """解析单个脚本；语法错误会抛出 ValueError。"""
    source = _read_source(path)
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        raise ValueError(f"语法错误: {exc.msg} (line {exc.lineno})")

    meta = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id == "TOOL_META":
                value = _literal(node.value)
                if isinstance(value, dict):
                    meta = value

    stem = os.path.splitext(os.path.basename(path))[0]
    name = _sanitize_name(str(meta.get("cmd") or meta.get("name") or ""))
    if not name:
        name = _fallback_name(stem)

    docstring = ast.get_docstring(tree) or ""
    desc = str(meta.get("desc") or "").strip() or _first_doc_line(tree) or stem
    args = _merge_legacy_args(_extract_args(tree), tree, docstring)
    stem_lower = stem.lower()
    danger = bool(meta.get("danger")) or any(
        stem_lower.startswith(prefix) for prefix in _DANGER_STEMS
    )

    try:
        timeout = int(meta.get("timeout", 120))
    except (TypeError, ValueError):
        timeout = 120
    timeout = max(5, min(timeout, 3600))

    return ToolInfo(
        name=name,
        path=os.path.abspath(path),
        desc=desc,
        args=args,
        args_text=str(meta.get("args") or "").strip(),
        danger=danger,
        timeout=timeout,
        has_meta=bool(meta),
    )


class ToolRegistry(QObject):
    """tools 脚本注册表（单例，内存态）。"""

    changed = pyqtSignal()

    _instance: Optional["ToolRegistry"] = None

    def __init__(self):
        super().__init__()
        self._tools: list[ToolInfo] = []
        self._errors: list[tuple[str, str]] = []
        self._root: str = ""
        self._scanned = False

    @classmethod
    def instance(cls) -> "ToolRegistry":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── 属性 ──────────────────────────────────────────────────

    @property
    def root(self) -> str:
        """扫描根目录（源码版=项目根/tools，EXE 版=EXE 同级/tools）。"""
        return self._root or os.path.join(get_resource_root(), "tools")

    @property
    def tools(self) -> list[ToolInfo]:
        return list(self._tools)

    @property
    def errors(self) -> list[tuple[str, str]]:
        return list(self._errors)

    @property
    def scanned(self) -> bool:
        return self._scanned

    def get(self, name: str) -> Optional[ToolInfo]:
        key = (name or "").strip().lower()
        for tool in self._tools:
            if tool.name == key:
                return tool
        return None

    def prefix_matches(self, prefix: str) -> list[str]:
        key = (prefix or "").strip().lower()
        if not key:
            return []
        return [t.name for t in self._tools if t.name.startswith(key)]

    # ── 扫描 ──────────────────────────────────────────────────

    def reset(self):
        """清空注册表（每次打开调试台都要求重新 @scan）。"""
        self._tools = []
        self._errors = []
        self._root = ""
        self._scanned = False
        self.changed.emit()

    def scan(self) -> dict:
        """全量重建注册表（只读静态解析，不执行脚本）。"""
        root = os.path.join(get_resource_root(), "tools")
        tools: list[ToolInfo] = []
        errors: list[tuple[str, str]] = []
        used: set[str] = set()

        if os.path.isdir(root):
            # tools/ 已按用途分 build / migration / preview / verify / theme 子目录：
            # 递归遍历，跳过下划线开头的文件与目录（__pycache__ 等）。
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("_"))
                for filename in sorted(filenames):
                    if not filename.lower().endswith(".py"):
                        continue
                    if filename.startswith("_"):
                        continue
                    path = os.path.join(dirpath, filename)
                    if not os.path.isfile(path):
                        continue
                    try:
                        tool = _parse_tool(path)
                    except Exception as exc:
                        errors.append((filename, str(exc)))
                        continue

                    base = tool.name
                    name = base
                    index = 2
                    while name in used:
                        name = f"{base}_{index}"
                        index += 1
                    tool.name = name
                    used.add(name)
                    tools.append(tool)
        else:
            errors.append(("tools", f"目录不存在: {root}"))

        tools.sort(key=lambda t: t.name)
        self._tools = tools
        self._errors = errors
        self._root = root
        self._scanned = True
        self.changed.emit()

        return {
            "root": root,
            "count": len(tools),
            "errors": list(errors),
            "scanned": True,
        }

    # ── 展示 ──────────────────────────────────────────────────

    def help_entries(self) -> list[dict]:
        """help 与命令参考页共用的「工具指令」条目。"""
        entries = [{
            "cmd": "@scan",
            "args": "",
            "desc": "重新扫描 tools 目录" if self._scanned else "先扫描 tools 目录",
            "cat": "工具指令",
        }]
        for tool in self._tools:
            desc = ("[危险] " if tool.danger else "") + tool.desc
            entries.append({
                "cmd": f"@{tool.name}",
                "args": tool.args_display(),
                "desc": desc,
                "cat": "工具指令",
            })
        return entries
