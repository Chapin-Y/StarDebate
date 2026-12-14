#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_legacy_cleanup.py — 校验 v6.9.0 旧链路（段落模型 / 结构树 / 关键词）已彻底下线

二期 B + D + F 的收口守卫。**纯 AST 静态扫描，不 import 任何项目模块**，
因此可以在没有 Qt / 没有 QApplication 的环境里跑（调试台 @scan 也会静态读取本文件）。

检查项：
  1. 已删除的三个模块文件必须不存在；
  2. 全仓 .py 不得再 import / 定义 / 引用已下线的模块与符号；
  3. 结构树管理器上不得再出现 legacy 数据方法调用（load_data / save_data …）；
  4. 落盘契约：``SPEECH_RECORD_KEYS`` 只剩 content + custom_glossary，
     保存路径必须 pop 掉 paragraphs / structure_tree / keywords；
  5. ``.stardebate`` 模块表里不得再有 structure；插件面两个废弃 API 必须返回空。

用法:
    python tools/verify/verify_legacy_cleanup.py            # 全部检查
    python tools/verify/verify_legacy_cleanup.py --verbose  # 附上命中行的源码
    python tools/verify/verify_legacy_cleanup.py --json     # 机器可读输出

退出码: 0 = 全部通过, 1 = 有违规项
"""

from __future__ import annotations

TOOL_META = {
    "cmd": "legacy",
    "desc": "校验旧段落/结构树/关键词链路已彻底下线",
    "timeout": 120,
}

import argparse
import ast
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── 扫描范围 ────────────────────────────────────────────────────
# 只扫本仓自有代码；vendored 第三方库与打包产物不参与。
SCAN_DIRS = ("workers", "components", "tests", "tools", "plugins", "extensions")

SKIP_DIRS = {
    "__pycache__", ".git", ".venv", ".idea", ".vs", ".vscode", ".pytest_cache",
    ".codegraph", ".codebuddy", ".qoder", ".qoder-credits", ".reasonix",
    ".debug_webai", "PRE_Packaged", "Packaged", "backups", "dist", "data",
    "docs", "config", "临时文件", "dulwich", "qfluentwidgets",
    "qframelesswindow", "darkdetect", "plugin_manager",
}

# 这些文件天然要提到已下线符号（校验器自身 / 断言"它没了"的用例），整体豁免。
EXEMPT_FILES = {
    "tools/verify/verify_legacy_cleanup.py",
    "tests/test_legacy_cleanup.py",
    "tests/test_import_smoke.py",
}

# ── B：旧段落模型 ───────────────────────────────────────────────
REMOVED_FILES = (
    "workers/authoring/speech_editor/paragraph_manager.py",
    "workers/authoring/speech_editor/services/keyword_service.py",
    "workers/ai/structure/structure_worker.py",
)

BANNED_MODULE_SEGMENTS = {
    "paragraph_manager": "B",
    "keyword_service": "F",
    "structure_worker": "D",
}

BANNED_SYMBOLS = {
    # B：等分 / 结构树启发式切分
    "split_content_to_paragraphs": "B",
    "rebuild_content_from_paragraphs": "B",
    "get_paragraph_context": "B",
    "find_paragraph_by_id": "B",
    "update_paragraph_text": "B",
    "_split_by_blank_lines": "B",
    "_split_single_paragraph": "B",
    "_split_by_tree_nodes": "B",
    # F：关键词 UI 与数据链路
    "KeywordService": "F",
    "KeywordCard": "F",
    "AddKeywordButton": "F",
    "keywords_pro": "F",
    "keywords_con": "F",
    "init_keyword_flows": "F",
    "_refresh_keyword_bar": "F",
    "_save_keywords_to_file": "F",
    "_add_keyword_dialog": "F",
    "_delete_keyword": "F",
    "_edit_keyword_dialog": "F",
    # D：结构树编辑能力与 legacy 数据链路
    "StructureAnalysisWorker": "D",
    "load_legacy_data": "D",
    "get_leaf_slugs": "D",
    "_apply_structure_titles": "D",
    "_structure_node_names": "D",
    "_btn_apply_titles": "D",
}

# 这些方法名本身在别处很常见（load_data / save_data …），只有挂在
# 「结构树管理器」这种接收者上才算违规。
STRUCTURE_RECEIVER_ATTRS = {
    "load_data", "save_data", "_get_data", "_on_context_menu", "_on_ai_analyze",
    "load_legacy_data", "get_leaf_slugs",
}

# ── 落盘契约 ────────────────────────────────────────────────────
SPEECH_RECORD_KEYS = ("content", "custom_glossary")
LEGACY_SPEECH_KEYS = ("paragraphs", "structure_tree", "keywords")

# 一辩稿记录里已停写的字段 → 归属分组。
# ``structure_tree`` 已无任何合法生产者，出现即违规；
# ``keywords`` / ``paragraphs`` 在别处（资料池 AI 摘要等）仍是普通字段，
# 只有与 ``content`` 同时出现（即「一辩稿记录」形状）才算违规。
LEGACY_FIELD_GROUPS = {"paragraphs": "B", "structure_tree": "D", "keywords": "F"}
SPEECH_RECORD_MARKER = "content"

# tests/ 需要构造旧格式 fixture 来断言「保存时会被清掉」，故该规则跳过 tests/。
LEGACY_FIELD_SKIP_PREFIXES = ("tests/",)

PROJECT_FILES_REL = "workers/platform/common/project_files.py"
SPEECH_IO_REL = "workers/authoring/speech_editor/services/speech_io_service.py"
EDITOR_MANAGER_REL = "workers/authoring/stardebate_format/stardebate_editor_manager.py"
PLUGIN_API_REL = "workers/extensibility/plugin_manager/plugin_api.py"


# ═════════════════════════════════════════════════════════════════
#  工具函数
# ═════════════════════════════════════════════════════════════════

def _rel(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def _iter_py_files(root: str):
    """产出 (绝对路径, 相对路径) —— 根目录顶层 .py + SCAN_DIRS 下的全部 .py。"""
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if name.endswith(".py") and os.path.isfile(full):
            yield full, name

    for scan_dir in SCAN_DIRS:
        base = os.path.join(root, scan_dir)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fname in sorted(filenames):
                if fname.endswith(".py"):
                    full = os.path.join(dirpath, fname)
                    yield full, _rel(full, root)


def _dotted(node: ast.AST) -> str:
    """把 Name/Attribute 链还原成点分名；其它表达式返回空串。"""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    else:
        return ""
    return ".".join(reversed(parts))


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """收集所有 docstring 常量节点 id —— 文档里提到旧名字不算违规。"""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            ids.add(id(first.value))
    return ids


def _violation(rule: str, group: str, rel: str, line: int, detail: str) -> dict:
    return {"rule": rule, "group": group, "file": rel, "line": line, "detail": detail}


# ═════════════════════════════════════════════════════════════════
#  1. 已删文件
# ═════════════════════════════════════════════════════════════════

def check_removed_files(root: str = PROJECT_ROOT) -> list[dict]:
    violations = []
    for rel in REMOVED_FILES:
        if os.path.exists(os.path.join(root, *rel.split("/"))):
            violations.append(_violation(
                "removed-file", rel.split("/")[-1], rel, 0,
                "已下线的模块文件仍然存在，必须删除",
            ))
    return violations


# ═════════════════════════════════════════════════════════════════
#  2 + 3. 全仓符号 / 模块扫描
# ═════════════════════════════════════════════════════════════════

class _LegacyVisitor(ast.NodeVisitor):
    def __init__(self, rel: str, docstring_ids: set[int], violations: list[dict],
                 check_legacy_fields: bool = True):
        self._rel = rel
        self._doc_ids = docstring_ids
        self._out = violations
        self._check_fields = check_legacy_fields

    # ── import ──
    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            self._check_module(alias.name, node.lineno)
            self._check_symbol(alias.asname or alias.name.rsplit(".", 1)[-1],
                               node.lineno, "import")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.module:
            self._check_module(node.module, node.lineno)
        for alias in node.names:
            self._check_symbol(alias.name, node.lineno, "from-import")
            if alias.asname:
                self._check_symbol(alias.asname, node.lineno, "from-import")
        self.generic_visit(node)

    # ── 定义 / 引用 ──
    def visit_Name(self, node: ast.Name):
        self._check_symbol(node.id, node.lineno, "name")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        self._check_symbol(node.attr, node.lineno, "attribute")
        if node.attr in STRUCTURE_RECEIVER_ATTRS:
            base = _dotted(node.value).lower()
            if "structure" in base:
                self._out.append(_violation(
                    "structure-legacy-call", "D", self._rel, node.lineno,
                    f"结构树管理器上仍在调用 legacy 方法 {base}.{node.attr}",
                ))
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef):
        self._check_symbol(node.name, node.lineno, "def")
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        self._check_symbol(node.name, node.lineno, "def")
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef):
        self._check_symbol(node.name, node.lineno, "class")
        self.generic_visit(node)

    # ── 旧字段写入（一辩稿记录不得再写 paragraphs / structure_tree / keywords）──
    def visit_Dict(self, node: ast.Dict):
        if self._check_fields:
            keys = {
                k.value for k in node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            for key, group in LEGACY_FIELD_GROUPS.items():
                if key not in keys:
                    continue
                if key == "structure_tree" or SPEECH_RECORD_MARKER in keys:
                    self._out.append(_violation(
                        "legacy-field-write", group, self._rel, node.lineno,
                        f"字典仍在构造带已停写字段的一辩稿记录：{key}",
                    ))
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign):
        if self._check_fields:
            for target in node.targets:
                if not isinstance(target, ast.Subscript):
                    continue
                sl = target.slice
                if not (isinstance(sl, ast.Constant) and isinstance(sl.value, str)):
                    continue
                key = sl.value
                group = LEGACY_FIELD_GROUPS.get(key)
                if group is None:
                    continue
                base = _dotted(target.value).lower()
                if key == "structure_tree" or "speech" in base or "record" in base:
                    self._out.append(_violation(
                        "legacy-field-write", group, self._rel, node.lineno,
                        f"仍在给一辩稿记录写已停写字段：{base}[{key!r}]",
                    ))
        self.generic_visit(node)

    # ── 动态 import 兜底（importlib / spec_from_file_location）──
    def visit_Constant(self, node: ast.Constant):
        if not isinstance(node.value, str) or id(node) in self._doc_ids:
            return
        segments = node.value.split(".")
        for seg in segments:
            group = BANNED_MODULE_SEGMENTS.get(seg)
            if group:
                self._out.append(_violation(
                    "banned-module-string", group, self._rel, node.lineno,
                    f"字符串常量仍指向已下线模块：{node.value!r}",
                ))
                break

    # ── 内部 ──
    def _check_module(self, module: str, lineno: int):
        for seg in module.split("."):
            group = BANNED_MODULE_SEGMENTS.get(seg)
            if group:
                self._out.append(_violation(
                    "banned-import", group, self._rel, lineno,
                    f"仍在 import 已下线模块：{module}",
                ))
                return

    def _check_symbol(self, name: str, lineno: int, kind: str):
        group = BANNED_SYMBOLS.get(name)
        if group:
            self._out.append(_violation(
                "banned-symbol", group, self._rel, lineno,
                f"仍在{kind}已下线符号：{name}",
            ))


def scan_repository(root: str = PROJECT_ROOT) -> list[dict]:
    """AST 扫描全仓自有 .py，返回违规列表。"""
    violations: list[dict] = []
    for full, rel in _iter_py_files(root):
        if rel in EXEMPT_FILES:
            continue
        try:
            # utf-8-sig：容忍带 BOM 的源码（ast.parse 不接受 U+FEFF）
            with open(full, "r", encoding="utf-8-sig") as f:
                source = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            violations.append(_violation("read-error", "?", rel, 0, f"读取失败：{exc}"))
            continue
        try:
            tree = ast.parse(source, filename=full)
        except SyntaxError as exc:
            violations.append(_violation(
                "parse-error", "?", rel, exc.lineno or 0, f"无法解析：{exc.msg}"))
            continue
        _LegacyVisitor(
            rel, _docstring_nodes(tree), violations,
            check_legacy_fields=not rel.startswith(LEGACY_FIELD_SKIP_PREFIXES),
        ).visit(tree)
    return violations


# ═════════════════════════════════════════════════════════════════
#  4 + 5. 契约检查
# ═════════════════════════════════════════════════════════════════

def _parse_rel(root: str, rel: str) -> tuple[ast.Module | None, str]:
    path = os.path.join(root, *rel.split("/"))
    if not os.path.isfile(path):
        return None, f"文件不存在：{rel}"
    with open(path, "r", encoding="utf-8-sig") as f:
        return ast.parse(f.read(), filename=path), ""


def _module_assign(tree: ast.Module, name: str):
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and target.id == name:
                return node.value
    return None


def _find_function(tree: ast.Module, name: str, class_name: str | None = None):
    if class_name:
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                            and sub.name == name:
                        return sub
        return None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _returned_dict_keys(fn) -> set[str]:
    keys: set[str] = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.Return) or not isinstance(node.value, ast.Dict):
            continue
        for key in node.value.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                keys.add(key.value)
    return keys


def _string_constants(fn) -> set[str]:
    return {
        node.value for node in ast.walk(fn)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def _returns_empty(fn, kind: str) -> bool:
    """函数里是否存在「直接返回空 list / 空 dict」的 return。"""
    for node in ast.walk(fn):
        if not isinstance(node, ast.Return):
            continue
        value = node.value
        if kind == "list" and isinstance(value, ast.List) and not value.elts:
            return True
        if kind == "dict" and isinstance(value, ast.Dict) and not value.keys:
            return True
    return False


def check_contracts(root: str = PROJECT_ROOT) -> list[dict]:
    violations: list[dict] = []

    # ── project_files：落盘字段集合 ──
    tree, err = _parse_rel(root, PROJECT_FILES_REL)
    if tree is None:
        violations.append(_violation("contract", "B", PROJECT_FILES_REL, 0, err))
    else:
        value = _module_assign(tree, "SPEECH_RECORD_KEYS")
        if value is None:
            violations.append(_violation(
                "contract", "B", PROJECT_FILES_REL, 0, "找不到 SPEECH_RECORD_KEYS"))
        else:
            try:
                literal = tuple(ast.literal_eval(value))
            except (ValueError, SyntaxError):
                literal = None
            if literal != SPEECH_RECORD_KEYS:
                violations.append(_violation(
                    "contract", "B", PROJECT_FILES_REL, getattr(value, "lineno", 0),
                    f"SPEECH_RECORD_KEYS 应为 {SPEECH_RECORD_KEYS}，实际 {literal!r}"))

        fn = _find_function(tree, "empty_speech_record")
        if fn is None:
            violations.append(_violation(
                "contract", "B", PROJECT_FILES_REL, 0, "找不到 empty_speech_record"))
        else:
            keys = _returned_dict_keys(fn)
            if keys != set(SPEECH_RECORD_KEYS):
                violations.append(_violation(
                    "contract", "B", PROJECT_FILES_REL, fn.lineno,
                    f"empty_speech_record 应只返回 {set(SPEECH_RECORD_KEYS)}，实际 {keys}"))

    # ── speech_io_service：保存必须清掉三个 legacy 字段 ──
    tree, err = _parse_rel(root, SPEECH_IO_REL)
    if tree is None:
        violations.append(_violation("contract", "D", SPEECH_IO_REL, 0, err))
    else:
        fn = _find_function(tree, "_on_save_speech", class_name="SpeechIOService")
        if fn is None:
            violations.append(_violation(
                "contract", "D", SPEECH_IO_REL, 0, "找不到 SpeechIOService._on_save_speech"))
        else:
            missing = set(LEGACY_SPEECH_KEYS) - _string_constants(fn)
            if missing:
                violations.append(_violation(
                    "contract", "D", SPEECH_IO_REL, fn.lineno,
                    f"保存路径未清理 legacy 字段：{sorted(missing)}"))
            if not any(isinstance(n, ast.Attribute) and n.attr == "pop"
                       for n in ast.walk(fn)):
                violations.append(_violation(
                    "contract", "D", SPEECH_IO_REL, fn.lineno,
                    "保存路径缺少 pop(...) 清理动作"))

    # ── .stardebate 模块表：structure 已下线 ──
    tree, err = _parse_rel(root, EDITOR_MANAGER_REL)
    if tree is None:
        violations.append(_violation("contract", "D", EDITOR_MANAGER_REL, 0, err))
    else:
        value = _module_assign(tree, "MODULE_REGISTRY")
        keys: set[str] = set()
        if isinstance(value, ast.Dict):
            keys = {
                k.value for k in value.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
        if "structure" in keys:
            violations.append(_violation(
                "contract", "D", EDITOR_MANAGER_REL, getattr(value, "lineno", 0),
                "MODULE_REGISTRY 仍登记已下线的 structure 模块"))

    # ── 插件面：两个废弃 API 必须返回空 ──
    tree, err = _parse_rel(root, PLUGIN_API_REL)
    if tree is None:
        violations.append(_violation("contract", "F", PLUGIN_API_REL, 0, err))
    else:
        for name, kind in (("get_keywords", "list"), ("get_structure_data", "dict")):
            fn = _find_function(tree, name, class_name="PluginSafeAPI")
            if fn is None:
                violations.append(_violation(
                    "contract", "F", PLUGIN_API_REL, 0,
                    f"PluginSafeAPI.{name} 不存在（旧插件会 AttributeError）"))
                continue
            if not _returns_empty(fn, kind):
                violations.append(_violation(
                    "contract", "F", PLUGIN_API_REL, fn.lineno,
                    f"PluginSafeAPI.{name} 必须返回空 {kind}"))

    return violations


# ═════════════════════════════════════════════════════════════════
#  入口
# ═════════════════════════════════════════════════════════════════

def run_all(root: str = PROJECT_ROOT) -> list[dict]:
    """跑完全部检查，返回违规列表（空 = 通过）。"""
    return check_removed_files(root) + scan_repository(root) + check_contracts(root)


def _source_line(root: str, rel: str, line: int) -> str:
    if line <= 0:
        return ""
    path = os.path.join(root, *rel.split("/"))
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return ""
    return lines[line - 1].strip() if line <= len(lines) else ""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验旧段落 / 结构树 / 关键词链路已彻底下线")
    parser.add_argument("--verbose", "-v", action="store_true", help="附上命中行源码")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    violations = run_all()

    if args.json:
        print(json.dumps({"violations": violations}, ensure_ascii=False, indent=2))
        return 1 if violations else 0

    print("[verify] v6.9.0 旧链路下线校验")
    print(f"   扫描目录: {', '.join(SCAN_DIRS)}")
    print(f"   豁免文件: {', '.join(sorted(EXEMPT_FILES))}")
    print()

    if not violations:
        print("  [OK] 已删文件 / 残留引用 / 落盘契约 全部通过")
        print()
        print("[结果] 通过")
        return 0

    by_group: dict[str, list[dict]] = {}
    for v in violations:
        by_group.setdefault(v["group"], []).append(v)

    for group in sorted(by_group):
        items = by_group[group]
        print(f"  [FAIL] 分组 {group}：{len(items)} 处")
        for v in items[:40]:
            loc = f"{v['file']}:{v['line']}" if v["line"] else v["file"]
            print(f"    {loc}  [{v['rule']}] {v['detail']}")
            if args.verbose:
                src = _source_line(PROJECT_ROOT, v["file"], v["line"])
                if src:
                    print(f"        | {src}")
        if len(items) > 40:
            print(f"    ... 还有 {len(items) - 40} 处")

    print()
    print(f"[结果] 失败：共 {len(violations)} 处违规")
    return 1


if __name__ == "__main__":
    sys.exit(main())
