# -*- coding: utf-8 -*-
"""一辩稿数据模型 — 纯数据层，不依赖任何 Qt 控件

设计约束（重构前后必须成立，由 tests/ 的 golden 回归锁定）：

1. **容器返回活对象，不拷贝**：``workers/shell/star_debate/ui_assembly.py`` L584-587
   直接把 ``custom_glossary_pro`` / ``keywords_pro`` 等引用捕获到自己的属性上，
    manager 内的 ``keywords.insert(0, ...)``（L1965）与 ``custom_glossary[word] = ...``
   （L218）都是原地修改，拷贝会让这些调用方看到过期数据。
2. **set_* 是 rebind 而非原地替换**：等价于原先的 ``self.paragraphs_pro = value``。
   ``clear_side()`` 才是原地清空（对应 _load_speech_data L910-917 的 ``.clear()``）。
3. **content 不由本模型持有权威**：运行期正文的真相源仍是编辑器控件
   （_on_save_speech L1001 读 ``self._editor.toPlainText()``）。本模型只在
   ``load_from_record`` 中返回该字段供 manager 写回编辑器，不缓存。
4. **落盘字段顺序**：``("content", "paragraphs", "custom_glossary",
   "structure_tree", "keywords")``，与 _on_save_speech L1009-1015 逐字对齐。
"""

import json
import os

from .paragraph_manager import split_content_to_paragraphs

SIDES = ("pro", "con")

# 与 _on_save_speech 中 speech_data 的键顺序一致
RECORD_KEYS = ("content", "paragraphs", "custom_glossary", "structure_tree", "keywords")


def other_side(side: str) -> str:
    """pro <-> con。"""
    return "con" if side == "pro" else "pro"


def read_speech_record(path) -> tuple[dict, str]:
    """读取一辩稿文件，JSON 非法时按纯文本正文降级。

    Returns:
        ``(data, status)``，status 取值：
        - ``"json"``：合法 JSON 对象；
        - ``"text_fallback"``：扩展名是 .json，但内容是纯文本，data 只含
          ``{"content": 原文}``；
        - ``"invalid"``：合法 JSON 但不是对象（无法当一辩稿用）；
        - ``"missing"``：文件不存在；
        - ``"error"``：读取失败。

    该函数是纯数据逻辑，不依赖 Qt，便于用真实脏数据做回归。
    """
    if not path or not os.path.isfile(path):
        return {}, "missing"
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except OSError:
            return {}, "error"
        return {"content": raw}, "text_fallback"
    except OSError:
        return {}, "error"
    if not isinstance(data, dict):
        return {}, "invalid"
    return data, "json"


class SpeechEditorModel:
    """按 side 组织的一辩稿持久数据：段落、关键词卡片、自定义词汇索引。"""

    def __init__(self):
        self._paragraphs: dict[str, list] = {s: [] for s in SIDES}
        self._keywords: dict[str, list] = {s: [] for s in SIDES}
        self._glossary: dict[str, dict] = {s: {} for s in SIDES}
        self._current_side: str = "pro"
        self._has_content: bool = False

    # ── 读取：一律返回活对象 ────────────────────────────────
    def paragraphs(self, side: str) -> list:
        return self._paragraphs[side]

    def keywords(self, side: str) -> list:
        return self._keywords[side]

    def glossary(self, side: str) -> dict:
        return self._glossary[side]

    @property
    def current_side(self) -> str:
        return self._current_side

    @current_side.setter
    def current_side(self, side: str):
        self._current_side = side

    @property
    def has_content(self) -> bool:
        return self._has_content

    @has_content.setter
    def has_content(self, value: bool):
        self._has_content = bool(value)

    # ── 写入：rebind 语义（等价于原来的属性赋值）──────────────
    def set_paragraphs(self, side: str, value: list):
        self._paragraphs[side] = value

    def set_keywords(self, side: str, value: list):
        self._keywords[side] = value

    def set_glossary(self, side: str, value: dict):
        self._glossary[side] = value

    def switch_side(self, side: str) -> str:
        """切换当前立场，返回切换前的 side。"""
        previous = self._current_side
        self._current_side = side
        return previous

    def clear_side(self, side: str):
        """原地清空该侧三个容器（对应 _load_speech_data L910-917）。

        必须是 ``.clear()`` 而不是换成新对象——ui_assembly 捕获的是旧对象引用，
        换成新对象会让那侧读到过期数据。
        """
        self._paragraphs[side].clear()
        self._keywords[side].clear()
        self._glossary[side].clear()

    # ── 落盘：读取语义（复刻 _load_speech_data L905-975）──────
    def load_from_record(self, side: str, speech_file, leaf_slugs) -> dict:
        """从一辩稿文件加载该侧数据，返回本次读取的结果。

        Args:
            side: "pro" 或 "con"。
            speech_file: 一辩稿 JSON 路径，可为 None 或不存在。
            leaf_slugs: [(slug, name), ...]，段落兜底切分所需。

        Returns:
            dict: {"content": str, "custom_glossary": dict, "keywords": list,
                   "paragraphs": list, "load_failed": bool}
                  ``load_failed=True`` 表示 JSON 解析抛错（原实现会走
                  editor.clear() 分支并刷状态栏），模型本身仍保持清空后的状态。
        """
        self.clear_side(side)

        result = {
            "content": "",
            "custom_glossary": self._glossary[side],
            "keywords": self._keywords[side],
            "paragraphs": self._paragraphs[side],
            "load_failed": False,
        }

        if not speech_file or not os.path.isfile(speech_file):
            # L975 的空态分支：容器保持 clear 后的活对象
            return result

        try:
            with open(speech_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            result["load_failed"] = True
            return result

        content = data.get("content", "")

        # L935-940：仅当类型匹配才 rebind，否则维持清空后的活对象
        custom_glossary = data.get("custom_glossary", {})
        if isinstance(custom_glossary, dict):
            self.set_glossary(side, custom_glossary)

        # L943-948
        kws = data.get("keywords", [])
        if isinstance(kws, list):
            self.set_keywords(side, kws)

        # L951-964：段落有值则 rebind，为空/类型不符则由 content 兜底切分
        loaded_paras = data.get("paragraphs", [])
        if isinstance(loaded_paras, list) and loaded_paras:
            self.set_paragraphs(side, loaded_paras)
        else:
            self.set_paragraphs(
                side,
                split_content_to_paragraphs((content or "").strip(), leaf_slugs),
            )

        result["content"] = content
        result["custom_glossary"] = self._glossary[side]
        result["keywords"] = self._keywords[side]
        result["paragraphs"] = self._paragraphs[side]
        return result

    # ── 落盘：保存语义（复刻 _on_save_speech L983-1019）───────
    def build_save_record(self, side: str, content, leaf_slugs, structure_data) -> dict:
        """构造待写入的 speech_data，并按原逻辑回写该侧 paragraphs。

        原实现在保存时无条件用 content 重新切分段落并写回状态（L1000-1007），
        即读取阶段拿到的 paragraphs 不会原样保留——此处忠实保留该副作用。
        """
        stripped = (content or "").strip()
        paragraphs = split_content_to_paragraphs(stripped, leaf_slugs)
        self.set_paragraphs(side, paragraphs)

        return {
            "content": stripped,
            "paragraphs": paragraphs,
            "custom_glossary": self._glossary[side],
            "structure_tree": structure_data,
            "keywords": self._keywords[side],
        }

    def apply_keywords_only_update(self, side: str, existing_data, file_exists: bool) -> dict:
        """复刻 _save_keywords_to_file L2055-2064：只覆盖 keywords 字段。"""
        data = dict(existing_data) if file_exists else {}
        data["keywords"] = self._keywords[side]
        return data

    # ── .stardebate 集成（复刻 load_stardebate_data L2074-2110）──
    def load_stardebate_payload(self, side: str, data: dict):
        """从 .stardebate 数据载入关键词与术语表（content 由 manager 写回编辑器）。"""
        kws = data.get("keywords", [])
        self.set_keywords(side, kws if isinstance(kws, list) else [])
        glossary = data.get("custom_glossary", {})
        self.set_glossary(side, glossary if isinstance(glossary, dict) else {})
        self._current_side = side

    # ── 纯字典往返（供单测与后续模块复用）────────────────────
    def to_dict(self, side: str) -> dict:
        """返回该侧三个容器的浅拷贝，用于断言与跨模块传递。"""
        return {
            "paragraphs": list(self._paragraphs[side]),
            "keywords": list(self._keywords[side]),
            "custom_glossary": dict(self._glossary[side]),
        }

    def from_dict(self, side: str, payload: dict):
        """按 to_dict 的形态载入；缺字段按空态处理。"""
        self.set_paragraphs(side, payload.get("paragraphs", []))
        self.set_keywords(side, payload.get("keywords", []))
        self.set_glossary(side, payload.get("custom_glossary", {}))
