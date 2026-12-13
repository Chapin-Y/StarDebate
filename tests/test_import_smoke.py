# -*- coding: utf-8 -*-
"""导入与构造冒烟测试

重构期间最容易踩的两类问题：模块移动后 import 断链、构造签名变化导致
_safe_init 阶段就抛异常。本文件在 offscreen 环境下真实导入并构造，
只用 FakeMainWindow 替身，不启动真实主窗口（避开 QSS / 日志进程 / 插件加载）。
"""

import pytest

pytestmark = pytest.mark.qt


def test_speech_editor_manager_imports_offscreen(qapp):
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    assert SpeechEditorManager.CENTRE_STACK_INDEX == 2


def test_manager_constructs_with_fake_mw(qapp):
    """构造必须只依赖 mw / centre_stack 两个参数（重构后签名不得变）。"""
    from PyQt5.QtWidgets import QStackedWidget

    from tests.harness.speech_record import FakeMainWindow
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    mw = FakeMainWindow(debate_path=None)
    mgr = SpeechEditorManager(mw, QStackedWidget())

    assert mgr.current_side == "pro"
    assert mgr.get_current_side() == "pro"
    assert mgr.get_paragraphs("pro") == []
    assert mgr.get_paragraphs("con") == []
    assert mgr.custom_glossary_pro == {} and mgr.custom_glossary_con == {}
    assert mgr._undo_stack is not None and mgr._undo_stack.count() == 0


def test_manager_side_label_matches_harness(qapp):
    """harness 的 side_label 复刻必须与真实实现一致（否则基线口径就错了）。"""
    from tests.harness.speech_record import side_label
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    for side in ("pro", "con"):
        assert SpeechEditorManager._side_label(side) == side_label(side)


def test_legacy_modules_are_gone(qapp):
    """v6.9.0 起旧段落模型与关键词服务已彻底删除，导入必须失败。"""
    import importlib

    for name in (
        "workers.authoring.speech_editor.paragraph_manager",
        "workers.authoring.speech_editor.services.keyword_service",
        "workers.ai.structure.structure_worker",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(name)
