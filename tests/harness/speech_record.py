# -*- coding: utf-8 -*-
"""重构安全网 harness：锁定 speech_editor 现有的落盘/读取语义

段落切分与重建一律调用**真实代码** `workers/authoring/speech_editor/paragraph_manager.py`，
本模块只复刻 manager 里那几行字段装配逻辑，行号锚点如下（基线来自重构前）：

- SpeechEditorManager._load_speech_data   L905-975   字段提取 + 段落兜底 + 异常落空
- SpeechEditorManager._on_save_speech     L983-1015  speech_data 五字段装配
- SpeechEditorManager.get_speech_filename  L487-494   一辩稿文件名推导
- SpeechEditorManager._save_keywords_to_file L2046-2070  仅更新 keywords 字段

刻意保留的两个既有行为（重构后必须仍然成立，否则即为行为变更）：
1. 保存时 paragraphs **总是**由 content 重新切分生成，读取时拿到的段落数组会被覆盖。
2. 一辩稿文件存在但不是合法 JSON 时，读取分支落空后仍会执行 editor.clear()，
   表现为"文件有内容但编辑器显示为空"。
"""

import json
import os

from PyQt5.QtWidgets import QWidget

from workers.authoring.speech_editor.paragraph_manager import (
    split_content_to_paragraphs,
    rebuild_content_from_paragraphs,
)

# 落盘字段顺序与 _on_save_speech L1009-1015 完全一致
SPEECH_RECORD_KEYS = ("content", "paragraphs", "custom_glossary", "structure_tree", "keywords")


# ─────────────────────────────────────────────────────────────
# 读取语义（复刻 _load_speech_data）
# ─────────────────────────────────────────────────────────────
def legacy_load_state(speech_file, leaf_slugs):
    """按 _load_speech_data 的语义返回该侧的四个状态容器。

    Args:
        speech_file: 一辩稿 JSON 绝对路径（不存在时走空态分支）。
        leaf_slugs: [(slug, name), ...]，等价于 _structure_mgr.get_leaf_slugs(side)。

    Returns:
        dict: {"content": str, "custom_glossary": dict, "keywords": list,
               "paragraphs": list, "load_failed": bool}
    """
    # L910-917：加载前一律清空
    state = {"content": "", "custom_glossary": {}, "keywords": [], "paragraphs": []}

    if not speech_file or not os.path.isfile(speech_file):
        # L975：文件缺失 → editor.clear()，四个容器保持清空后的状态
        state["load_failed"] = False
        return state

    try:
        with open(speech_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        # L972-974 捕获异常后未 return，继续走到 L975 editor.clear()
        state["load_failed"] = True
        return state

    state["load_failed"] = False
    state["content"] = data.get("content", "")

    # L935-940：仅当类型匹配才赋值，否则保持清空后的值
    custom_glossary = data.get("custom_glossary", {})
    if isinstance(custom_glossary, dict):
        state["custom_glossary"] = custom_glossary

    # L943-948
    kws = data.get("keywords", [])
    if isinstance(kws, list):
        state["keywords"] = kws

    # L951-964：段落有值用原值；为空/类型不符则由 content 兜底切分
    loaded_paras = data.get("paragraphs", [])
    if isinstance(loaded_paras, list) and loaded_paras:
        state["paragraphs"] = loaded_paras
    else:
        content = (state["content"] or "").strip()
        state["paragraphs"] = split_content_to_paragraphs(content, leaf_slugs)

    return state


# ─────────────────────────────────────────────────────────────
# 保存语义（复刻 _on_save_speech）
# ─────────────────────────────────────────────────────────────
def legacy_save_record(content, leaf_slugs, custom_glossary, structure_data, keywords):
    """按 _on_save_speech 的语义构造待落盘的 speech_data。

    注意 L1000-1007：保存时无条件用 content 重新切分 paragraphs，
    读取阶段拿到的 paragraphs 不会原样写回。
    """
    paragraphs = split_content_to_paragraphs((content or "").strip(), leaf_slugs)
    return {
        "content": (content or "").strip(),
        "paragraphs": paragraphs,
        "custom_glossary": custom_glossary,
        "structure_tree": structure_data,
        "keywords": keywords,
    }


def legacy_update_keywords(existing_data, keywords, file_exists):
    """复刻 _save_keywords_to_file：只覆盖 keywords 字段，其余原样保留。"""
    data = dict(existing_data) if file_exists else {}
    data["keywords"] = keywords
    return data


# ─────────────────────────────────────────────────────────────
# 文件路径推导（复刻 get_speech_filename / _side_label）
# ─────────────────────────────────────────────────────────────
def side_label(side):
    """等价于 SpeechEditorManager._side_label L130-132。"""
    return "正方" if side == "pro" else "反方"


def speech_filename_for(debate_path, side):
    """等价于 get_speech_filename L487-494；无辩论路径时返回 None。"""
    if not debate_path:
        return None
    dir_name = os.path.dirname(debate_path)
    base = os.path.splitext(os.path.basename(debate_path))[0]
    return os.path.join(dir_name, f"{base}_{side_label(side)}一辩稿.json")


def leaf_slugs_from_tree(structure_tree):
    """由 structure_tree 推导 [(slug, name), ...]。

    等价于真实链路里 _structure_mgr.get_leaf_slugs(side) 的返回形态；
    叶子节点 = children 为空的节点，slug 缺失时退回 name（与
    paragraph_manager 内部对 slug 的使用方式一致）。
    """
    slugs = []
    for node in structure_tree or []:
        children = node.get("children") or []
        if children:
            slugs.extend(leaf_slugs_from_tree(children))
        else:
            slugs.append((node.get("slug") or node.get("name", ""), node.get("name", "")))
    return slugs


# ─────────────────────────────────────────────────────────────
# 驱动真实 manager 所需的最小替身
# ─────────────────────────────────────────────────────────────
class FakeStructureManager:
    """替代 StructureTreeManager，只提供 speech_editor 实际用到的接口。"""

    def __init__(self, leaf_slugs_by_side=None, data_by_side=None):
        self._leaf_slugs = leaf_slugs_by_side or {}
        self._data = data_by_side or {}
        self.current_side = "pro"
        self.loaded_sides = []
        self.refreshed_sides = []

    def load_data(self, side):
        self.loaded_sides.append(side)

    def _refresh_tree(self, side):
        self.refreshed_sides.append(side)

    def get_leaf_slugs(self, side):
        return list(self._leaf_slugs.get(side, []))

    def _get_data(self, side):
        return self._data.get(side, [])


class FakeMainWindow(QWidget):
    """替代 StarDebateApp，只暴露 speech_editor 触达的属性与方法。

    用途：在不启动真实主窗口（避免 QSS / 日志进程 / 插件加载）的前提下，
    实例化真实的 SpeechEditorManager 并对其行为做回归断言。

    必须是 QWidget 子类：manager 会把 _mw 当 Qt 父对象传给 QTimer / HoverCard /
    QDialog，普通 object 会在构造处报 TypeError（真实 StarDebateApp 本身就是窗口）。
    """

    def __init__(self, debate_path=None, structure_manager=None, geometry=(0, 0, 1200, 800)):
        super().__init__()
        self.current_debate_path = debate_path
        self.current_debate_data = None
        self._structure_mgr = structure_manager or FakeStructureManager()
        self.status_messages = []
        self._geometry = geometry

    def _update_status(self, text):
        # 真实实现只刷状态栏，此处记录供断言
        self.status_messages.append(text)

    def geometry(self):
        return self._Geometry(*self._geometry)

    def _get_current_project_path(self):
        return os.path.dirname(self.current_debate_path) if self.current_debate_path else None

    def _build_tree_from_path(self, project_path):
        return None

    class _Geometry:
        def __init__(self, x, y, w, h):
            self._x, self._y, self._w, self._h = x, y, w, h

        def x(self):
            return self._x

        def y(self):
            return self._y

        def width(self):
            return self._w

        def height(self):
            return self._h


def round_trip(speech_file, leaf_slugs, structure_data=None):
    """读取 -> 保存 的一次完整往返，返回最终落盘结构（未写文件）。

    这是 golden 回归的核心口径：重构前后同一输入必须得到逐字段一致的结果。
    """
    state = legacy_load_state(speech_file, leaf_slugs)
    return legacy_save_record(
        content=state["content"],
        leaf_slugs=leaf_slugs,
        custom_glossary=state["custom_glossary"],
        structure_data=structure_data if structure_data is not None else [],
        keywords=state["keywords"],
    )


__all__ = [
    "SPEECH_RECORD_KEYS",
    "legacy_load_state",
    "legacy_save_record",
    "legacy_update_keywords",
    "side_label",
    "speech_filename_for",
    "leaf_slugs_from_tree",
    "FakeStructureManager",
    "FakeMainWindow",
    "round_trip",
    "rebuild_content_from_paragraphs",
]
