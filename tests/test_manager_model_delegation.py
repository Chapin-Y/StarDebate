# -*- coding: utf-8 -*-
"""manager 的 property 代理必须与重构前的实例属性行为完全一致

风险来源（实测）：
- ``workers/shell/star_debate/ui_assembly.py`` L584-587 **捕获**容器对象引用
- ``workers/authoring/stardebate_format/stardebate_editor_manager.py`` L365-385 读取并拷贝

任何一条被破坏都会表现为插件报错或 UI 读到过期数据，故单独成测试。

⚠️ v6.9.0 起 ``plugins/debate_claw`` **不再写入** ``paragraphs_pro/con``：
段落改由正文 ``# 标题`` 行派生，``get_paragraphs()`` 也不再回读模型缓存。
``keywords_pro/con`` 已整体删除（关键词 UI 与数据链路下线）。
"""

import pytest

from tests.harness.speech_record import FakeMainWindow
from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

pytestmark = pytest.mark.qt


@pytest.fixture
def mgr(qapp):
    from PyQt5.QtWidgets import QStackedWidget

    return SpeechEditorManager(FakeMainWindow(debate_path=None), QStackedWidget())


def test_getter_returns_model_live_container(mgr):
    """property 取到的就是模型内的对象，不是拷贝。"""
    assert mgr.custom_glossary_pro is mgr.model.glossary("pro")
    assert mgr.custom_glossary_con is mgr.model.glossary("con")
    assert mgr.paragraphs_pro is mgr.model.paragraphs("pro")
    assert mgr.paragraphs_con is mgr.model.paragraphs("con")
    # 关键词容器已整体下线
    assert not hasattr(mgr, "keywords_pro")
    assert not hasattr(mgr, "keywords_con")
    assert not hasattr(mgr.model, "keywords")


def test_debate_claw_style_assignment_reaches_model(mgr):
    """property setter 仍是 rebind 到模型；但 ``get_paragraphs`` 已改由大纲派生。

    v6.9.0 起插件不再写 ``paragraphs_pro/con``，段落一律从正文标题行解析，
    因此 ``get_paragraphs()`` **不再**返回模型里的活对象——这里只锁 setter 语义。
    """
    pro_paras = [{"id": "opening", "slug": "opening", "node_name": "开场", "texts": ["甲"]}]
    con_paras = [{"id": "para_1", "slug": "para_1", "node_name": "段落1", "texts": ["乙"]}]

    mgr.paragraphs_pro = pro_paras
    mgr.paragraphs_con = con_paras

    assert mgr.model.paragraphs("pro") is pro_paras
    assert mgr.model.paragraphs("con") is con_paras
    assert mgr.paragraphs_pro is pro_paras
    assert mgr.paragraphs_con is con_paras
    # 正文为空 → 大纲派生为空，不再回读上面写入的缓存
    assert mgr.get_paragraphs("pro") == []


def test_ui_assembly_style_capture_stays_aliased(mgr):
    """复现 ui_assembly 的捕获：先拿引用，之后原地修改必须可见。"""
    captured_glossary = mgr.custom_glossary_pro

    mgr.custom_glossary_pro["术语"] = {"explanation": "说明", "sources": []}

    assert captured_glossary == mgr.model.glossary("pro")


def test_inplace_mutators_work_through_property(mgr):
    """manager 内部既有代码大量用 .clear() / .insert() 原地改，必须仍然生效。"""
    mgr.custom_glossary_pro = {"旧词": "旧说明"}

    mgr.custom_glossary_pro["新词"] = {"explanation": "x", "sources": []}
    mgr.custom_glossary_pro.clear()

    assert mgr.model.glossary("pro") == {}


def test_current_side_property_roundtrip(mgr):
    """_current_side 与 current_side 都走模型，且 hasattr/getattr 老写法仍成立。"""
    assert hasattr(mgr, "_current_side") is True
    assert mgr.get_current_side() == "pro"

    mgr._current_side = "con"
    assert mgr.current_side == "con"
    assert mgr.model.current_side == "con"
    assert mgr.get_current_side() == "con"


def test_has_content_is_backed_by_model(mgr):
    mgr._has_content = True
    assert mgr.model.has_content is True
    mgr.model.has_content = False
    assert mgr._has_content is False
