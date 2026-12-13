# -*- coding: utf-8 -*-
"""项目浏览器语义树模型（纯逻辑，不依赖 Qt）。

把磁盘上的辩论项目翻译成「辩论束 → 模块槽位 → 子组」的可渲染结构：

- 辩论束来自 ``project.manifest.json``；没有 manifest 时回退到文件名规则（内存构建，不写盘）；
- 缺失模块保留为 ``exists=False`` 的占位节点，让用户看见「还没生成什么」；
- 训练记录 / 扩写结果按真实归属挂载（训练读 ``debate_root``、扩写读 ``debate_title``），
  归不上的落「项目级」，不在树里编造关系；
- 原始文件子树不在构建期扫描（``children is None``），展开时才 ``iter_raw_children``。

本模块只做数据整理，节点路径一律用绝对路径，方便上层直接复用既有点击路由。
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime

from workers.platform.common.project_files import (
    MANIFEST_NAME,
    NOTES_NAME,
    iter_debate_roots,
)
from workers.platform.project_manifest import (
    build_manifest,
    read_manifest,
)

# ══════════════════════════════════════════════════════════════
#  节点种类
# ══════════════════════════════════════════════════════════════

ROOT = "root"
SECTION = "section"
BUNDLE = "bundle"
SLOT = "slot"
GROUP = "group"
FILE = "file"
DIR = "dir"


def _monitor(message: str) -> None:
    """监视钩子：树结构变化写入 stderr，由启动时的重定向器落盘。"""
    try:
        now = datetime.now()
        ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
        sys.stderr.write(f"[{ts}] [INFO] [TREE] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


#: 辩论束内的固定槽位（顺序即渲染顺序）；``project_manifest`` 里的模块 ID
BUNDLE_SLOTS: tuple[tuple[str, str, str], ...] = (
    ("speech_pro", "一辩稿 · 正方", "speech.svg"),
    ("speech_con", "一辩稿 · 反方", "speech.svg"),
    ("analysis_pro", "分析 · 正方", "analysis.svg"),
    ("analysis_con", "分析 · 反方", "analysis.svg"),
    ("ref_doc_pro", "资料稿 · 正方", "form.svg"),
    ("ref_doc_con", "资料稿 · 反方", "form.svg"),
    ("cross_exam", "质询模拟", "cross.svg"),
    ("accept_exam_pro", "接质模拟 · 正方", "accept.svg"),
    ("accept_exam_con", "接质模拟 · 反方", "accept.svg"),
)

#: 完成度徽标的分母。注意是 9，不是 8（早期文档写错过）
SLOT_TOTAL: int = len(BUNDLE_SLOTS)

#: 默认隐藏的顶层项：点开头、manifest 自身、备份 zip
_HIDDEN_PREFIXES = (".",)
_HIDDEN_NAMES = frozenset({MANIFEST_NAME.lower(), "project.manifest.json"})
_BACKUP_PREFIX = "project.manifest.backup."

#: 原始文件子树里「保留但默认折叠」的目录
COLLAPSED_DIRS = frozenset({"ai_expand_results", "data_pool", "training_sessions"})

_TRAIN_DIR = "training_sessions"
_EXPAND_DIR = "ai_expand_results"


@dataclass
class Node:
    """一个可渲染节点。``children is None`` 表示惰性加载（展开时才扫盘）。"""

    kind: str
    label: str
    key: str
    path: str | None = None
    icon: str = "file.svg"
    module_id: str = ""
    exists: bool = True
    status_text: str = ""
    badge: str = ""
    tooltip: str = ""
    children: list["Node"] | None = field(default_factory=list)


# ══════════════════════════════════════════════════════════════
#  JSON 读取缓存（按 mtime 失效）
# ══════════════════════════════════════════════════════════════

_JSON_CACHE: dict[str, tuple[float, dict]] = {}


def _read_json_cached(path: str) -> dict:
    """读 JSON，按 mtime 缓存；失败返回空字典。"""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    hit = _JSON_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    _JSON_CACHE[path] = (mtime, data)
    return data


def clear_cache() -> None:
    """测试与「刷新」动作共用：丢掉按 mtime 的 JSON 缓存。"""
    _JSON_CACHE.clear()


# ══════════════════════════════════════════════════════════════
#  辩论标题
# ══════════════════════════════════════════════════════════════

def _rel(project_dir: str, path: str) -> str:
    try:
        return os.path.relpath(path, project_dir).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


def _timestamp_label(name: str) -> str:
    """``debate_20260526_131232.json`` → ``05-26 13:12``。

    时间戳可能是 ``20260526_131232``（下划线分隔）或 ``20260526131232``（连写）。
    """
    stem = os.path.splitext(os.path.basename(name))[0]
    for candidate in re.findall(r"\d{8}[_\-]?\d{6}", stem):
        digits = re.sub(r"\D", "", candidate)
        try:
            return datetime.strptime(digits, "%Y%m%d%H%M%S").strftime("%m-%d %H:%M")
        except ValueError:
            continue
    return stem


def debate_title(root_path: str) -> str:
    """辩论束标题：``debate_name`` → 正方立场截断 → 时间戳。

    只读根文件（按 mtime 缓存），不会全项目扫描。
    """
    data = _read_json_cached(root_path)
    name = str(data.get("debate_name") or "").strip()
    if name:
        return name
    stance = str(data.get("pro_args") or "").strip()
    if stance:
        return stance if len(stance) <= 22 else stance[:21] + "…"
    return _timestamp_label(root_path)


def debate_tooltip(root_path: str) -> str:
    """束的悬浮说明：完整立场 + 时间 + 相对路径。"""
    data = _read_json_cached(root_path)
    parts: list[str] = []
    stance_pro = str(data.get("pro_args") or "").strip()
    stance_con = str(data.get("con_args") or "").strip()
    if stance_pro:
        parts.append(f"正方：{stance_pro}")
    if stance_con:
        parts.append(f"反方：{stance_con}")
    created = str(data.get("created") or "").strip()
    if created:
        parts.append(f"创建：{created}")
    parts.append(os.path.basename(root_path))
    return "\n".join(parts)


# ══════════════════════════════════════════════════════════════
#  训练记录 / 扩写结果
# ══════════════════════════════════════════════════════════════

def _training_files(project_dir: str) -> list[str]:
    """项目内的训练记录：``training_sessions/train_*.json`` + 根目录旧位置。"""
    found: list[str] = []
    for folder in (os.path.join(project_dir, _TRAIN_DIR), project_dir):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if name.startswith("train_") and name.endswith(".json"):
                path = os.path.join(folder, name)
                if os.path.isfile(path) and path not in found:
                    found.append(path)
    return found


def _training_node(path: str) -> Node:
    """训练记录节点：``06-01 12:00 · 7/10``（得分放 tooltip，避免窄栏被截）。"""
    data = _read_json_cached(path)
    label = _timestamp_label(path)
    correct = data.get("correct_count")
    total = data.get("total_questions")
    score = data.get("score")
    tip_parts: list[str] = [os.path.basename(path)]
    if isinstance(total, int) and total:
        label = f"{label} · {correct if isinstance(correct, int) else 0}/{total}"
    if isinstance(score, (int, float)) and score:
        tip_parts.append(f"得分 {score:g}")
    return Node(
        kind=FILE,
        label=label,
        key=f"train:{path}",
        path=path,
        icon="train.svg",
        module_id="training",
        tooltip=" · ".join(tip_parts),
    )


def _expand_files(project_dir: str) -> list[str]:
    folder = os.path.join(project_dir, _EXPAND_DIR)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [
        os.path.join(folder, n)
        for n in names
        if n.endswith(".json") and not n.startswith("debug_")
        and os.path.isfile(os.path.join(folder, n))
    ]


def _expand_node(path: str) -> Node:
    """扩写结果节点：``关键词 · 正方``。"""
    data = _read_json_cached(path)
    keyword = str(data.get("keyword") or "").strip() or _timestamp_label(path)
    side = str(data.get("side_label") or "").strip()
    label = f"{keyword} · {side}" if side else keyword
    return Node(
        kind=FILE,
        label=label,
        key=f"expand:{path}",
        path=path,
        icon="argument.svg",
        tooltip=os.path.basename(path),
    )


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


# ══════════════════════════════════════════════════════════════
#  原始文件子树（惰性）
# ══════════════════════════════════════════════════════════════

def is_hidden_entry(name: str) -> bool:
    """默认隐藏：点开头、manifest 自身、manifest 备份 zip。"""
    lower = name.lower()
    if any(lower.startswith(p) for p in _HIDDEN_PREFIXES):
        return True
    if lower in _HIDDEN_NAMES or lower.startswith(_BACKUP_PREFIX):
        return True
    return False


def _simplify_name(name: str) -> str:
    """去掉第一个 ``_`` 之前的内容 + 去掉扩展名（沿用设置页的「简化文件名」）。"""
    if "_" not in name:
        return os.path.splitext(name)[0]
    return os.path.splitext(name.split("_", 1)[1])[0]


def iter_raw_children(dir_path: str, show_all_files: bool = False,
                     simplify: bool = False) -> list[Node]:
    """列出一个目录的直接子项（目录优先）。展开时才调用。"""
    try:
        names = os.listdir(dir_path)
    except PermissionError:
        return [Node(kind=FILE, label="[权限不足]", key=f"deny:{dir_path}",
                     exists=False, status_text="权限不足")]
    items: list[tuple[bool, str]] = []
    for name in names:
        if not show_all_files and is_hidden_entry(name):
            continue
        items.append((os.path.isdir(os.path.join(dir_path, name)), name.lower()))
    # 目录优先，再按名称
    items.sort(key=lambda it: (not it[0], it[1]))

    nodes: list[Node] = []
    for _is_dir, lower in items:
        name = _real_name(dir_path, lower)
        path = os.path.join(dir_path, name)
        if os.path.isdir(path):
            nodes.append(Node(
                kind=DIR,
                label=name,
                key=f"raw:{path}",
                path=path,
                icon="folder.svg",
                children=None,          # 惰性
            ))
        else:
            nodes.append(Node(
                kind=FILE,
                label=_simplify_name(name) if simplify else name,
                key=f"raw:{path}",
                path=path,
                icon="file.svg",
                tooltip=name,
            ))
    return nodes


def _real_name(dir_path: str, lower: str) -> str:
    """``listdir`` 已被小写化排序时回查真实大小写（Windows 不区分，但标签要好看）。"""
    try:
        for name in os.listdir(dir_path):
            if name.lower() == lower:
                return name
    except OSError:
        pass
    return lower


# ══════════════════════════════════════════════════════════════
#  主入口
# ══════════════════════════════════════════════════════════════

def _manifest_view(project_dir: str) -> dict:
    manifest = read_manifest(project_dir)
    if manifest is not None:
        return manifest
    # 无 manifest（旧项目/未迁移）：内存构建，绝不写盘
    try:
        return build_manifest(project_dir)
    except OSError as exc:
        _monitor(f"manifest 回退构建失败: {exc}")
        return {"debates": [], "project_modules": []}


def _slot_node(debate: dict, module_id: str, label: str, icon: str,
               project_dir: str) -> Node:
    module = next(
        (m for m in debate.get("modules", []) if m.get("id") == module_id), None
    )
    exists = bool(module and module.get("exists"))
    rel_path = (module or {}).get("path", "")
    abs_path = os.path.join(project_dir, rel_path) if rel_path else None
    return Node(
        kind=SLOT,
        label=label,
        key=f"slot:{project_dir}|{debate.get('root', '')}|{module_id}",
        path=abs_path,
        module_id=module_id,
        icon=icon,
        exists=exists,
        status_text="" if exists else "未生成",
        tooltip=rel_path or f"{label}（尚未生成）",
    )


def build_project_view(project_dir: str, show_all_files: bool = False) -> Node:
    """构建整棵树的根节点（不含原始文件子树的递归内容）。"""
    project_dir = os.path.abspath(project_dir)
    manifest = _manifest_view(project_dir)
    debates = list(manifest.get("debates", []))

    training_by_root: dict[str, list[Node]] = {}
    loose_training: list[Node] = []
    for path in _training_files(project_dir):
        data = _read_json_cached(path)
        owner = str(data.get("debate_root") or "").strip().replace(os.sep, "/")
        node = _training_node(path)
        if owner:
            training_by_root.setdefault(owner, []).append(node)
        else:
            loose_training.append(node)

    expand_by_title: dict[str, list[Node]] = {}
    loose_expand: list[Node] = []
    for path in _expand_files(project_dir):
        data = _read_json_cached(path)
        title_key = _norm(data.get("debate_title", ""))
        node = _expand_node(path)
        if title_key:
            expand_by_title.setdefault(title_key, []).append(node)
        else:
            loose_expand.append(node)

    bundle_nodes: list[Node] = []
    claimed: set[str] = set()
    for debate in debates:
        root_rel = str(debate.get("root") or "")
        root_abs = os.path.join(project_dir, root_rel) if root_rel else ""
        if root_abs:
            claimed.add(os.path.normcase(os.path.abspath(root_abs)))
        title = debate_title(root_abs) if root_abs else root_rel
        slots = [
            _slot_node(debate, mid, label, icon, project_dir)
            for mid, label, icon in BUNDLE_SLOTS
        ]
        done = sum(1 for s in slots if s.exists)
        children: list[Node] = list(slots)

        for module in debate.get("modules", []):
            rel_path = module.get("path", "")
            if rel_path:
                claimed.add(os.path.normcase(os.path.abspath(
                    os.path.join(project_dir, rel_path)
                )))
            for alias in module.get("aliases", []) or []:
                claimed.add(os.path.normcase(os.path.abspath(
                    os.path.join(project_dir, alias)
                )))

        train_nodes = training_by_root.get(root_rel, [])
        if train_nodes:
            train_nodes.sort(key=lambda n: os.path.basename(n.path or ""), reverse=True)
            children.append(Node(
                kind=GROUP,
                label=f"训练记录 ({len(train_nodes)})",
                key=f"grp:train:{root_rel}",
                icon="train.svg",
                children=train_nodes,
            ))

        expand_nodes = expand_by_title.get(_norm(title), [])
        if expand_nodes:
            expand_nodes.sort(key=lambda n: os.path.basename(n.path or ""), reverse=True)
            children.append(Node(
                kind=GROUP,
                label=f"扩写结果 ({len(expand_nodes)})",
                key=f"grp:expand:{root_rel}",
                icon="argument.svg",
                children=expand_nodes,
            ))

        bundle_nodes.append(Node(
            kind=BUNDLE,
            label=title,
            key=f"bundle:{root_rel}",
            path=root_abs or None,
            module_id="basic",
            icon="debate.svg",
            badge=f"{done}/{SLOT_TOTAL}",
            tooltip=debate_tooltip(root_abs) if root_abs else root_rel,
            children=children,
        ))

    bundles_section = Node(
        kind=SECTION,
        label=f"辩论 ({len(bundle_nodes)})" if bundle_nodes else "辩论",
        key="sec:debates",
        icon="debate.svg",
        children=bundle_nodes,
    )

    project_children: list[Node] = []
    notes_path = os.path.join(project_dir, NOTES_NAME)
    if os.path.isfile(notes_path):
        project_children.append(Node(
            kind=FILE, label="便签", key=f"proj:notes:{notes_path}",
            path=notes_path, icon="note.svg", module_id="notes",
            tooltip=NOTES_NAME,
        ))
    pool_dir = os.path.join(project_dir, "data_pool")
    if os.path.isdir(pool_dir):
        project_children.append(Node(
            kind=DIR, label="资料池", key=f"proj:pool:{pool_dir}",
            path=pool_dir, icon="folder.svg", module_id="material_pool",
            children=None,
        ))
    if loose_training:
        loose_training.sort(key=lambda n: os.path.basename(n.path or ""), reverse=True)
        project_children.append(Node(
            kind=GROUP, label=f"训练记录 ({len(loose_training)})",
            key="grp:train:loose", icon="train.svg", children=loose_training,
        ))
    if loose_expand:
        loose_expand.sort(key=lambda n: os.path.basename(n.path or ""), reverse=True)
        project_children.append(Node(
            kind=GROUP, label=f"扩写结果 ({len(loose_expand)})",
            key="grp:expand:loose", icon="argument.svg", children=loose_expand,
        ))
    project_children.extend(_other_files(project_dir, claimed))

    project_section = Node(
        kind=SECTION,
        label="项目级",
        key="sec:project",
        icon="folder.svg",
        children=project_children,
    )

    raw_section = Node(
        kind=SECTION,
        label="原始文件",
        key="sec:raw",
        path=project_dir,      # 惰性扫盘的根目录（展开时交给 iter_raw_children）
        icon="folder.svg",
        children=None,          # 惰性：展开时才 iter_raw_children
    )

    folder_name = os.path.basename(os.path.normpath(project_dir)) or project_dir
    total_files = _count_files(project_dir, show_all_files)
    return Node(
        kind=ROOT,
        label=folder_name,
        key=f"root:{project_dir}",
        path=project_dir,
        icon="folder.svg",
        status_text=f"{len(bundle_nodes)} 辩论 · {total_files} 项",
        children=[bundles_section, project_section, raw_section],
    )


def _other_files(project_dir: str, claimed: set[str]) -> list[Node]:
    """项目根目录里既不是辩论束成员、也不是 manifest 登记项的杂项文件。"""
    try:
        names = sorted(os.listdir(project_dir), key=str.lower)
    except OSError:
        return []
    nodes: list[Node] = []
    for name in names:
        path = os.path.join(project_dir, name)
        if not os.path.isfile(path):
            continue
        if is_hidden_entry(name):
            continue
        if os.path.normcase(os.path.abspath(path)) in claimed:
            continue
        lower = name.lower()
        if lower.startswith("train_"):
            continue
        if lower.endswith(".stardebate"):
            icon = "STDB.svg"
        elif lower.endswith(".json"):
            icon = "file.svg"
        else:
            continue
        nodes.append(Node(
            kind=FILE, label=name, key=f"other:{path}", path=path, icon=icon,
        ))
    if len(nodes) > 40:
        hidden = len(nodes) - 40
        nodes = nodes[:40]
        nodes.append(Node(
            kind=FILE, label=f"… 另有 {hidden} 个文件（用「显示全部文件」查看）",
            key="other:more", exists=False,
        ))
    return nodes


def _count_files(project_dir: str, show_all_files: bool) -> int:
    """根目录项目计数（只数一层，避免每次刷新扫全盘）。"""
    try:
        names = os.listdir(project_dir)
    except OSError:
        return 0
    return sum(
        0 if (not show_all_files and is_hidden_entry(n))
        else (0 if os.path.isdir(os.path.join(project_dir, n)) else 1)
        for n in names
    )
