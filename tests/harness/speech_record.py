# -*- coding: utf-8 -*-
"""测试替身：驱动真实 SpeechEditorManager 所需的最小环境。

v6.9.0 起一辩稿的落盘契约只剩 ``content`` + ``custom_glossary``：
段落由正文 ``# 标题`` 行实时派生（不再落盘、不再有等分启发式），结构树退化为
只读大纲，关键词 UI 与数据一并下线。因此本模块不再复刻任何"读取/保存语义"，
只保留两块仍在被测试使用的替身：

- ``speech_filename_for`` / ``side_label``：一辩稿文件名推导的独立复刻；
- ``FakeStructureManager`` / ``FakeMainWindow``：不启动真实主窗口即可实例化
  真实 manager（避免 QSS / 日志进程 / 插件加载）。
"""

import os

from PyQt5.QtWidgets import QWidget


# ─────────────────────────────────────────────────────────────
# 文件路径推导（复刻 get_speech_filename / _side_label）
# ─────────────────────────────────────────────────────────────
def side_label(side):
    """等价于 SpeechEditorManager._side_label。"""
    return "正方" if side == "pro" else "反方"


def speech_filename_for(debate_path, side):
    """等价于 get_speech_filename；无辩论路径时返回 None。"""
    if not debate_path:
        return None
    dir_name = os.path.dirname(debate_path)
    base = os.path.splitext(os.path.basename(debate_path))[0]
    return os.path.join(dir_name, f"{base}_{side_label(side)}一辩稿.json")


# ─────────────────────────────────────────────────────────────
# 驱动真实 manager 所需的最小替身
# ─────────────────────────────────────────────────────────────
class FakeStructureManager:
    """替代 StructureTreeManager，只提供 speech_editor 实际用到的接口。

    v6.9.0 起结构树是**只读大纲**：editor 只通过
    ``set_outline_provider`` / ``set_outline_jump_handler`` /
    ``refresh_from_outline`` 与它协作，不再有 load_data / get_leaf_slugs /
    _get_data 这类 legacy 数据链路。
    """

    def __init__(self):
        self.current_side = "pro"
        self.outline_provider = None
        self.outline_jump_handler = None
        self.pushed_outlines = []

    def set_outline_provider(self, provider):
        self.outline_provider = provider

    def set_outline_jump_handler(self, handler):
        self.outline_jump_handler = handler

    def refresh_from_outline(self, outline):
        self.pushed_outlines.append(outline)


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


__all__ = [
    "side_label",
    "speech_filename_for",
    "FakeStructureManager",
    "FakeMainWindow",
]
