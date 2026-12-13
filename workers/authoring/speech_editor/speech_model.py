# -*- coding: utf-8 -*-
"""一辩稿数据模型 — 纯数据层，不依赖任何 Qt 控件

v6.9.0 起的落盘契约（由 tests/ 锁定）：

1. **正文是唯一真相**：段落由正文 ``# 标题`` 行实时派生（见 ``outline.py``），
   既不落盘也不在本模型里缓存。``paragraphs(side)`` 只是一个**恒空的兼容槽位**，
   property setter 仍保留 rebind 语义，供仍在写 ``paragraphs_pro`` 的第三方插件
   不至于 AttributeError——但主链路不再读它。
2. **keywords 已整体下线**：关键词 UI 与数据链路在 v6.9.0 一并删除，模型不再持有
   该容器，落盘记录也不再写 ``keywords`` 字段。
3. **容器返回活对象，不拷贝**：``workers/shell/star_debate/ui_assembly.py`` 直接把
   ``custom_glossary_pro`` 等引用捕获到自己的属性上，manager 内的
   ``custom_glossary[word] = ...`` 是原地修改，拷贝会让这些调用方看到过期数据。
4. **set_* 是 rebind 而非原地替换**：等价于原先的 ``self.custom_glossary_pro = value``。
   ``clear_side()`` 才是原地清空。
5. **content 不由本模型持有权威**：运行期正文的真相源仍是编辑器控件与
   ``SpeechEditorManager._content_by_side`` 缓存，本模型不持有正文。
"""

import json
import os

SIDES = ("pro", "con")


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
    """按 side 组织的一辩稿运行期状态：兼容段落槽位 + 自定义词汇索引。"""

    def __init__(self):
        # 恒空的兼容槽位：主链路一律走 outline 派生，第三方插件写入也不会被读回
        self._paragraphs: dict[str, list] = {s: [] for s in SIDES}
        self._glossary: dict[str, dict] = {s: {} for s in SIDES}
        self._current_side: str = "pro"
        self._has_content: bool = False

    # ── 读取：一律返回活对象 ────────────────────────────────
    def paragraphs(self, side: str) -> list:
        return self._paragraphs[side]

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

    def set_glossary(self, side: str, value: dict):
        self._glossary[side] = value

    def switch_side(self, side: str) -> str:
        """切换当前立场，返回切换前的 side。"""
        previous = self._current_side
        self._current_side = side
        return previous

    def clear_side(self, side: str):
        """原地清空该侧容器。

        必须是 ``.clear()`` 而不是换成新对象——ui_assembly 捕获的是旧对象引用，
        换成新对象会让那侧读到过期数据。
        """
        self._paragraphs[side].clear()
        self._glossary[side].clear()

    # ── 纯字典往返（供单测与后续模块复用）────────────────────
    def to_dict(self, side: str) -> dict:
        """返回该侧容器的浅拷贝，用于断言与跨模块传递。"""
        return {
            "paragraphs": list(self._paragraphs[side]),
            "custom_glossary": dict(self._glossary[side]),
        }

    def from_dict(self, side: str, payload: dict):
        """按 to_dict 的形态载入；缺字段按空态处理。"""
        self.set_paragraphs(side, payload.get("paragraphs", []))
        self.set_glossary(side, payload.get("custom_glossary", {}))
