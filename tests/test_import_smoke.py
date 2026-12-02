# -*- coding: utf-8 -*-
"""导入与构造冒烟测试

重构期间最容易踩的两类问题：模块移动后 import 断链、构造签名变化导致
_safe_init 阶段就抛异常。本文件在 offscreen 环境下真实导入并构造，
只用 FakeMainWindow 替身，不启动真实主窗口（避开 QSS / 日志进程 / 插件加载）。
"""

import pytest

pytestmark = pytest.mark.qt


def test_paragraph_manager_imports_without_qt():
    """paragraph_manager 必须是纯 Python（无 Qt 依赖），否则无法离线单测。"""
    import workers.authoring.speech_editor.paragraph_manager as pm

    source = open(pm.__file__, "r", encoding="utf-8").read()
    assert "PyQt5" not in source, "paragraph_manager 引入了 Qt，破坏可离线测试的前提"
    assert callable(pm.split_content_to_paragraphs)
    assert callable(pm.rebuild_content_from_paragraphs)
    assert callable(pm.get_paragraph_context)
    assert callable(pm.find_paragraph_by_id)
    assert callable(pm.update_paragraph_text)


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
    assert mgr.keywords_pro == [] and mgr.keywords_con == []
    assert mgr.custom_glossary_pro == {} and mgr.custom_glossary_con == {}
    assert mgr._undo_stack is not None and mgr._undo_stack.count() == 0


def test_manager_side_label_matches_harness(qapp):
    """harness 的 side_label 复刻必须与真实实现一致（否则基线口径就错了）。"""
    from tests.harness.speech_record import side_label
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    for side in ("pro", "con"):
        assert SpeechEditorManager._side_label(side) == side_label(side)


def test_debate_claw_import_path_still_resolves(qapp):
    """plugins/debate_claw 依赖的模块路径必须保持可导入（对外契约）。"""
    import importlib

    mod = importlib.import_module("workers.authoring.speech_editor.paragraph_manager")
    # debate_claw L1535 用的是整模块引用，L1436 用的是 from-import 单个函数
    assert hasattr(mod, "find_paragraph_by_id")
    assert hasattr(mod, "split_content_to_paragraphs")
    assert hasattr(mod, "rebuild_content_from_paragraphs")
    assert hasattr(mod, "get_paragraph_context")
