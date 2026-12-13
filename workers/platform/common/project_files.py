# -*- coding: utf-8 -*-
"""辩论项目文件名推导（纯逻辑，无 Qt 依赖）。

项目文件夹不是单一文件，而是以辩论主文件为基准派生一组附属 JSON::

    debate_20260526_131232.json                 # 主文件（root）
    debate_20260526_131232_正方一辩稿.json
    debate_20260526_131232_反方一辩稿.json
    debate_20260526_131232_正方一辩稿_分析.json
    debate_20260526_131232_正方资料稿.json
    debate_20260526_131232_质询模拟.json
    debate_20260526_131232_接质模拟_正方.json
    sticky_notes.json                           # 项目级

历史实现直接在 ``current_debate_path`` 后面拼接后缀；一旦点击的是附属
文件、又没有成功反推主文件，就会把附属文件当主文件，再拼一次后缀，
产生 ``..._反方一辩稿_正方一辩稿.json`` 这类套娃文件。本模块把
"识别已知后缀 → 反复剥离得到主文件" 收敛为唯一入口。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime

# 已知附属文件后缀 → 模块 ID。**顺序敏感**：长后缀必须排在短后缀之前，
# 否则 ``_正方一辩稿_分析`` 会先被 ``_正方一辩稿`` 命中。
KNOWN_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("_正方一辩稿_分析", "analysis_pro"),
    ("_反方一辩稿_分析", "analysis_con"),
    ("_一辩稿_分析", "analysis_legacy"),
    ("_正方一辩稿", "speech_pro"),
    ("_反方一辩稿", "speech_con"),
    ("_正方资料稿", "ref_doc_pro"),
    ("_反方资料稿", "ref_doc_con"),
    ("_资料稿", "ref_doc_legacy"),
    ("_质询模拟", "cross_exam"),
    ("_接质模拟_正方", "accept_exam_pro"),
    ("_接质模拟_反方", "accept_exam_con"),
    ("_接质模拟", "accept_exam_legacy"),
    ("_一辩稿", "speech_legacy"),
)

MANIFEST_NAME = "project.manifest.json"
NOTES_NAME = "sticky_notes.json"

# 一辩稿 JSON 的完整字段集合；任何写一辩稿的模块（框架 / 编辑器）都必须至少
# 保留这些字段，避免生成"只有 framework"的空壳文件。
#
# v6.9.0 起只剩余两个字段：段落由正文 ``# 标题`` 行实时派生（不落盘），
# 结构树退化为只读大纲（``structure_tree`` 停写），关键词 UI 与数据整体下线
# （``keywords`` 停写）。旧文件里的这三个字段在下次保存时被清掉。
SPEECH_RECORD_KEYS: tuple[str, ...] = (
    "content",
    "custom_glossary",
)

_SIDE_LABELS = {"pro": "正方", "con": "反方"}


def empty_speech_record() -> dict:
    """返回一份空的一辩稿记录（每次新对象，避免共享可变默认值）。"""
    return {
        "content": "",
        "custom_glossary": {},
    }


def ensure_speech_record(data: dict | None) -> dict:
    """补齐一辩稿字段；已有合法字段保持不变。"""
    record = data if isinstance(data, dict) else {}
    for key, value in empty_speech_record().items():
        record.setdefault(key, value)
    return record


def atomic_write_json(path: str, data, *, indent: int = 2,
                      ensure_ascii: bool = False) -> None:
    """原子写 JSON：临时文件 + fsync + os.replace。

    写入失败时原文件保持不变；临时文件在 finally 中清理。
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=ensure_ascii, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


_PROJECT_SAVE_LISTENERS: list = []


def add_project_save_listener(callback) -> None:
    """注册项目 JSON 写入成功回调（callback(file_path)）。"""
    if callback not in _PROJECT_SAVE_LISTENERS:
        _PROJECT_SAVE_LISTENERS.append(callback)


def _notify_project_saved(path: str) -> None:
    for listener in list(_PROJECT_SAVE_LISTENERS):
        try:
            listener(path)
        except Exception as exc:
            _monitor(f"project_save_listener 失败: {exc}")


def write_project_json(path: str, data, *, indent: int = 2,
                       ensure_ascii: bool = False, refresh: bool = True) -> None:
    """写项目文件并刷新 manifest（manifest 不存在时 no-op）。"""
    atomic_write_json(path, data, indent=indent, ensure_ascii=ensure_ascii)
    if refresh:
        try:
            from workers.platform.project_manifest import refresh_manifest
            refresh_manifest(os.path.dirname(os.path.abspath(path)))
        except Exception:
            pass
    _notify_project_saved(path)


def _monitor(message: str):
    """监视钩子：路径归属变化写入 stderr，由启动时的重定向器落盘。"""
    try:
        now = datetime.now()
        ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
        sys.stderr.write(f"[{ts}] [INFO] [VAR] {message}\n")
        sys.stderr.flush()
    except Exception:
        pass


def side_label(side: str) -> str:
    """``pro``/``con``（或已传中文）→ ``正方``/``反方``。"""
    return _SIDE_LABELS.get(side, side)


def match_suffix(stem: str) -> tuple[str, str] | None:
    """返回文件 stem 末尾命中的 ``(后缀, 模块ID)``；无命中返回 None。"""
    for suffix, module_id in KNOWN_SUFFIXES:
        if stem.endswith(suffix):
            return suffix, module_id
    return None


def strip_known_suffixes(stem: str) -> tuple[str, list[str]]:
    """反复剥离已知后缀，返回 ``(主文件 stem, 已剥离后缀列表)``。

    剥离列表长度 > 1 说明该文件是历史路径污染产生的套娃文件。
    """
    suffixes: list[str] = []
    current = stem
    for _ in range(8):
        matched = match_suffix(current)
        if not matched:
            break
        suffix = matched[0]
        trimmed = current[: -len(suffix)]
        if not trimmed:
            break
        suffixes.append(suffix)
        current = trimmed
    return current, suffixes


def is_training_file(name: str) -> bool:
    return name.startswith("train_") and name.endswith(".json")


def is_project_meta_file(name: str) -> bool:
    return name in (MANIFEST_NAME, NOTES_NAME) or name.startswith("project.manifest.backup.")


def is_derived_file(path: str) -> bool:
    """是否为附属文件（命中任一已知后缀）。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    return match_suffix(stem) is not None


def resolve_debate_root(path: str | None) -> str | None:
    """从主文件或任意附属文件反推真实辩论主文件路径。

    - 主文件原样返回；
    - 附属文件剥离所有已知后缀后返回主文件路径（即使主文件暂时缺失）；
    - 空路径返回 None。

    关键约束：调用方不得把返回值当作"被点击文件"直接回写，除非它确实
    是主文件；附属文件反推后一定与输入不同（除非文件名只有后缀）。
    """
    if not path:
        return None
    directory, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    if ext.lower() != ".json":
        return path
    root_stem, suffixes = strip_known_suffixes(stem)
    if not suffixes:
        return path
    root = os.path.join(directory, root_stem + ext)
    if os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(path)):
        return path
    return root


def derive_debate_root(path: str | None) -> tuple[str | None, bool]:
    """供管理器调用：返回 ``(root, changed)``，changed 表示发生了归一化。"""
    root = resolve_debate_root(path)
    if not root or not path:
        return root, False
    changed = os.path.normcase(os.path.abspath(root)) != os.path.normcase(os.path.abspath(path))
    if changed:
        _monitor(f"derive_debate_root: {os.path.basename(path)} → {os.path.basename(root)}")
    return root, changed


def debate_base(path: str | None) -> str | None:
    """主文件去扩展名的 stem；无法推导时返回 None。"""
    root = resolve_debate_root(path)
    if not root:
        return None
    return os.path.splitext(os.path.basename(root))[0]


def speech_path(debate_path: str | None, side: str) -> str | None:
    """``{base}_正方一辩稿.json`` / ``{base}_反方一辩稿.json``（已归一化）。"""
    root = resolve_debate_root(debate_path)
    if not root:
        return None
    directory, name = os.path.split(root)
    base = os.path.splitext(name)[0]
    return os.path.join(directory, f"{base}_{side_label(side)}一辩稿.json")


def related_path(debate_path: str | None, suffix: str) -> str | None:
    """在主文件旁边派生 ``{base}{suffix}.json``。"""
    root = resolve_debate_root(debate_path)
    if not root:
        return None
    directory, name = os.path.split(root)
    base = os.path.splitext(name)[0]
    return os.path.join(directory, f"{base}{suffix}.json")


def is_debate_root(path: str) -> bool:
    """是否为可识别的辩论主文件（排除附属/训练/项目元数据文件）。"""
    if not path:
        return False
    name = os.path.basename(path)
    if not name.lower().endswith(".json"):
        return False
    if is_training_file(name) or is_project_meta_file(name):
        return False
    return not is_derived_file(name)


def iter_debate_roots(project_dir: str) -> list[str]:
    """列出项目根目录下的辩论主文件（不递归）。"""
    try:
        names = os.listdir(project_dir)
    except OSError:
        return []
    roots = [
        os.path.join(project_dir, name)
        for name in names
        if is_debate_root(os.path.join(project_dir, name))
        and os.path.isfile(os.path.join(project_dir, name))
    ]
    return sorted(roots, key=lambda p: os.path.basename(p).lower())


def classify_file(path: str) -> tuple[str | None, str | None, bool]:
    """返回 ``(root_path, module_id, nested)``。

    - 主文件：module_id 为 None，root 为自身；
    - 附属文件：module_id 为对应模块，root 为反推主文件；
    - nested=True 表示文件带有多个已知后缀（历史套娃文件）。
    """
    root = resolve_debate_root(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    _, suffixes = strip_known_suffixes(stem)
    matched = match_suffix(stem)
    module_id = matched[1] if matched else None
    return root, module_id, len(suffixes) > 1
