# -*- coding: utf-8 -*-
"""阶段 1b 行为验证：五个 collaborator 接线正确且经由 manager 的 shim 可完整驱动

覆盖计划阶段 1 手动回归清单里可自动化的部分（正反方切换、术语表缓存与高亮、
关键词栏、字数统计、文件路径推导、悬浮卡片构建）。真正的 GUI 交互（弹窗、
拖拽、AI 调用）不在本文件范围内。
"""

import pytest

pytestmark = pytest.mark.qt


@pytest.fixture()
def mgr(qapp):
    """构造真实 manager 并完成 build_ui，返回给用例。"""
    from PyQt5.QtWidgets import QStackedWidget

    from tests.harness.speech_record import FakeMainWindow
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    mw = FakeMainWindow(debate_path=r"C:\fake\proj\debate_20260101_010101.json")
    m = SpeechEditorManager(mw, QStackedWidget())
    m.build_ui()
    return m


def test_all_five_services_wired(mgr):
    """五个职责簇都必须实例化，且 host 回指同一个 manager（无状态副本）。"""
    from workers.authoring.speech_editor.services.glossary_service import GlossaryService
    from workers.authoring.speech_editor.services.hover_card_service import HoverCardService
    from workers.authoring.speech_editor.services.keyword_service import KeywordService
    from workers.authoring.speech_editor.services.side_switch_service import SideSwitchService
    from workers.authoring.speech_editor.services.speech_io_service import SpeechIOService

    expected = {
        "_side_switch": SideSwitchService,
        "_keyword": KeywordService,
        "_io": SpeechIOService,
        "_hover": HoverCardService,
        "_glossary": GlossaryService,
    }
    for attr, cls in expected.items():
        svc = getattr(mgr, attr)
        assert isinstance(svc, cls), f"{attr} 未实例化为 {cls.__name__}"
        assert svc._host is mgr, f"{attr}._host 未回指 manager"


def test_shims_forward_to_services(mgr):
    """manager 上的同名 shim 必须把调用转发到对应 service（不是各自另实现一份）。"""
    import inspect

    for attr, methods in (
        ("_side_switch", ("_switch_side", "_save_current_and_switch",
                          "get_current_side", "_on_speech_count_update")),
        ("_keyword", ("init_keyword_flows", "_refresh_keyword_bar", "_add_keyword_dialog",
                      "_edit_keyword_dialog", "_delete_keyword", "_save_keywords_to_file")),
        ("_io", ("_load_speech_data", "load_speech_from_file", "_on_save_speech",
                 "load_stardebate_data", "get_current_data", "get_speech_filename",
                 "derive_debate_path", "import_speech_writer_text")),
        ("_hover", ("_get_or_create_hover_card", "refresh_hover_card_theme",
                    "_on_hover_requested", "_on_hide_hover_requested",
                    "_on_hover_card_open_source")),
        ("_glossary", ("_maybe_migrate_glossary", "_bind_source_for_term",
                       "_apply_glossary_highlights", "_schedule_glossary_refresh",
                       "_add_custom_glossary", "_edit_custom_glossary",
                       "_delete_custom_glossary", "_manage_custom_glossary",
                       "_manage_edit_selected", "_manage_delete_selected",
                       "_manage_clear_all", "_build_bound_terms_cache",
                       "_get_word_under_cursor")),
    ):
        svc = getattr(mgr, attr)
        for name in methods:
            host_fn = getattr(type(mgr), name)
            src = inspect.getsource(host_fn)
            assert f"self.{attr}.{name}(" in src, \
                f"{name} 的 shim 未转发到 {attr}"
            assert callable(getattr(svc, name)), f"{attr}.{name} 缺失"


def test_current_side_property_delegates_through_service(mgr):
    """current_side（property）经 service 代理到 model，读写语义不变。"""
    assert mgr.current_side == "pro"
    mgr._current_side = "con"
    assert mgr.current_side == "con"
    assert mgr.get_current_side() == "con"
    assert mgr.model.current_side == "con"


def test_switch_side_updates_label_and_buttons(mgr):
    """_switch_side 必须刷立场标签、重连按钮、刷字数统计（回归清单：正反方切换）。"""
    mgr._editor.setPlainText("正方一辩稿正文")
    mgr._switch_side("con")

    assert mgr._current_side == "con"
    assert mgr._lbl_side.text() == "🔴 反方一辩稿"
    assert mgr._lbl_word.text() == f"{len('正方一辩稿正文')} 字"

    mgr._switch_side("pro")
    assert mgr._current_side == "pro"
    assert mgr._lbl_side.text() == "🟢 正方一辩稿"


def test_get_current_data_follows_active_side(mgr):
    """get_current_data 取的是当前活跃侧（回归清单：保存前的数据装配）。"""
    mgr._editor.setPlainText("内容abc")
    mgr.custom_glossary_pro = {"术语": {"explanation": "解释", "sources": []}}
    mgr.keywords_pro = ["关键词1"]

    data = mgr.get_current_data()
    assert data["content"] == "内容abc"
    assert data["keywords"] == ["关键词1"]
    assert "术语" in data["custom_glossary"]

    mgr._current_side = "con"
    assert mgr.get_current_data()["custom_glossary"] == {}


def test_speech_filename_and_derived_paths(mgr):
    """路径推导（回归清单：导出/导入 .stardebate 依赖同一套推导）。"""
    from tests.harness.speech_record import speech_filename_for

    fname = mgr.get_speech_filename("pro")
    assert fname == speech_filename_for(mgr._mw.current_debate_path, "pro")
    assert fname.endswith("正方一辩稿.json")

    # derive_debate_path 只副作用缓存，候选文件不存在时不得改 _mw 状态
    before = mgr._mw.current_debate_path
    assert mgr.derive_debate_path(fname, "分析") is None
    assert mgr._mw.current_debate_path == before


def test_glossary_cache_and_word_under_cursor(mgr):
    """索引缓存与取词（回归清单：术语表增删改与悬停卡的数据侧）。"""
    mgr._editor.setPlainText("论点，论据支撑论点。")
    mgr.custom_glossary_pro = {"论点": {"explanation": "E", "sources": [{"type": "note"}]}}

    cache = mgr._build_bound_terms_cache("pro")
    assert cache, "已绑定的索引词必须出现在缓存里"
    assert all(term == "论点" for term, _s, _e, _h in cache)
    assert any(has_sources for _t, _s, _e, has_sources in cache)
    # 两个“论点”都被收录，且区间与原文对齐
    assert {(s, e) for _t, s, e, _h in cache} == {(0, 2), (7, 9)}

    word, start, end = mgr._get_word_under_cursor(mgr._editor, 0)
    assert word == "论点"
    assert mgr._editor.toPlainText()[start:end] == word

    # 越界返回空三元组，不抛
    assert mgr._get_word_under_cursor(mgr._editor, -1) == ("", -1, -1)


def test_apply_and_schedule_glossary_highlights(mgr):
    """高亮刷新与 800ms 延时重排（历史上此处出过 blockSignals 递归，必须能跑通）。"""
    mgr._editor.setPlainText("论点需要论据")
    mgr.custom_glossary_pro = {"论点": {"explanation": "E", "sources": []}}

    mgr._apply_glossary_highlights(mgr._editor)
    assert mgr._glossary_enabled is True

    mgr._schedule_glossary_refresh(mgr._editor)
    assert mgr._glossary_scan_timer is not None
    assert mgr._glossary_scan_timer.interval() == 800
    assert mgr._glossary_scan_timer.isSingleShot()


def test_keyword_bar_refresh_and_delete(mgr, monkeypatch, tmp_path):
    """关键词栏刷新（UI 已移除 → 空操作不得报错）+ 数据层删除。"""
    # 删除走 CustomDialog.question 二次确认；offscreen 下真弹窗会永久阻塞，
    # 必须打桩成「确认」，同时把落盘路径切到 tmp_path 避免写 C:\fake。
    from components.dialogs.popup_dialog import CustomDialog

    asked = []
    monkeypatch.setattr(
        CustomDialog, "question",
        staticmethod(lambda *a, **k: asked.append(a) or "yes"),
        raising=False,
    )
    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")

    mgr.keywords_pro = [{"word": "关键词甲", "note": "A"},
                        {"word": "关键词乙", "note": "B"}]
    # _keyword_flow_pro 始终为 None（卡片栏已从编辑器移除），此处必须安全早退
    assert mgr._keyword_flow_pro is None
    mgr._refresh_keyword_bar("pro")

    mgr._delete_keyword("pro", 0)
    assert asked, "删除必须先弹确认"
    assert [k["word"] for k in mgr.keywords_pro] == ["关键词乙"]
    # 删除后必须把 keywords 字段落盘（只更新该字段，不动 content）
    import json
    saved_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert [k["word"] for k in saved["keywords"]] == ["关键词乙"]


def test_hover_card_created_once_and_hidden(mgr):
    """悬浮卡片惰性创建 + 隐藏调用不抛（回归清单：悬停卡）。"""
    assert mgr._hover_card is None
    card = mgr._get_or_create_hover_card()
    assert card is not None
    assert mgr._get_or_create_hover_card() is card, "悬浮卡片必须复用同一实例"

    mgr._on_hide_hover_requested()
    mgr.refresh_hover_card_theme()


def test_hover_card_show_path(mgr):
    """回归清单：悬停命中词条 → 卡片载入该词并显示；未命中 → 走隐藏不报错。"""
    mgr.custom_glossary_pro = {"论点": {"explanation": "解释", "sources": []}}
    mgr._editor.setPlainText("论点，论据")

    mgr._on_hover_requested("论点", 0, 2)
    card = mgr._hover_card
    assert card is not None
    assert card._title_label.text() == "论点"
    assert not card.isHidden(), "命中词条后卡片应已显示"

    # 未命中词条 → 隐藏当前卡片，不得抛异常，也不得换实例
    mgr._on_hover_requested("不存在", 0, 1)
    assert mgr._hover_card is card


def test_calc_word_screen_rect_returns_global_rect(mgr):
    """屏幕矩形换算（staticmethod 手工搬迁，无调用方，必须仍可正常工作）。"""
    from PyQt5.QtCore import QRect

    mgr._editor.setPlainText("一二三四五")
    rect = mgr._hover._calc_word_screen_rect(mgr._editor, 0, 2)
    assert isinstance(rect, QRect)
    assert rect.width() > 0 and rect.height() > 0


def test_maybe_migrate_glossary_marks_deprecated_flag(mgr, monkeypatch):
    """旧格式索引迁移检测：命中旧格式时不得抛异常（搬迁后仍读同一 model）。"""
    from tests.harness.speech_record import FakeMainWindow  # noqa: F401  确保 harness 可用

    mgr.custom_glossary_pro = {"老词": "纯字符串解释"}
    asked = []
    from components.dialogs.popup_dialog import CustomDialog
    monkeypatch.setattr(CustomDialog, "question",
                        staticmethod(lambda *a, **k: asked.append(a) or "no"),
                        raising=False)
    mgr._maybe_migrate_glossary("pro")
    # 无论用户选择如何，索引词必须仍在（迁移不丢数据）
    assert "老词" in mgr.custom_glossary_pro


def test_save_and_reload_roundtrip(mgr, monkeypatch, tmp_path):
    """回归清单：写稿 → 保存 → 重载，content / paragraphs / 索引 / 关键词 全保留。"""
    import json

    from components.dialogs.popup_dialog import CustomDialog

    for name in ("information", "warning", "error"):
        monkeypatch.setattr(CustomDialog, name, staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "question", staticmethod(lambda *a, **k: "yes"))

    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")
    body = "第一段内容\n\n第二段内容"
    mgr._editor.setPlainText(body)
    mgr.custom_glossary_pro = {"论点": {"explanation": "解释", "sources": []}}
    mgr.keywords_pro = [{"word": "关键词甲", "note": ""}]

    mgr._on_save_speech("pro")

    saved_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert saved["content"] == body
    assert saved["paragraphs"], "保存时必须自动段落化"
    assert saved["custom_glossary"]["论点"]["explanation"] == "解释"
    assert saved["keywords"][0]["word"] == "关键词甲"

    # 清空后重载，数据必须从文件回到编辑器与 model
    mgr._editor.clear()
    mgr.custom_glossary_pro = {}
    mgr.keywords_pro = []
    mgr.paragraphs_pro = []
    mgr._load_speech_data("pro")

    assert mgr._editor.toPlainText() == body
    assert mgr.custom_glossary_pro["论点"]["explanation"] == "解释"
    assert mgr.keywords_pro[0]["word"] == "关键词甲"
    assert mgr.paragraphs_pro


def test_save_speech_preserves_framework_field(mgr, monkeypatch, tmp_path):
    """P0：保存一辩稿只更新五个业务字段，不能覆盖思维导图 framework。"""
    import json

    from components.dialogs.popup_dialog import CustomDialog

    for name in ("information", "warning", "error"):
        monkeypatch.setattr(CustomDialog, name, staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "question", staticmethod(lambda *a, **k: "yes"))

    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")
    speech_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    framework = {"nodes": [{"id": 1, "text": "论点"}], "next_id": 2}
    speech_path.write_text(json.dumps({
        "content": "旧正文",
        "paragraphs": [],
        "custom_glossary": {},
        "structure_tree": [],
        "keywords": [],
        "framework": framework,
        "future_field": {"keep": True},
    }, ensure_ascii=False), encoding="utf-8")

    mgr._editor.setPlainText("新正文")
    mgr._on_save_speech("pro")

    saved = json.loads(speech_path.read_text(encoding="utf-8"))
    assert saved["content"] == "新正文"
    assert saved["framework"] == framework, "保存一辩稿把 framework 覆盖掉了"
    assert saved["future_field"] == {"keep": True}, "未知字段应按原样保留"


def test_save_speech_text_fallback_keeps_raw_content(mgr, monkeypatch, tmp_path):
    """P0：.json 实为纯文本且编辑器未载入时，保存不得清空正文。"""
    import json

    from components.dialogs.popup_dialog import CustomDialog

    for name in ("information", "warning", "error"):
        monkeypatch.setattr(CustomDialog, name, staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "question", staticmethod(lambda *a, **k: "yes"))

    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")
    speech_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    raw = "这是一份纯文本一辩稿"
    speech_path.write_text(raw, encoding="utf-8")
    mgr._editor.clear()
    mgr.keywords_pro = []

    mgr._on_save_speech("pro")

    saved = json.loads(speech_path.read_text(encoding="utf-8"))
    assert saved["content"] == raw
    assert set(saved) == {"content", "paragraphs", "custom_glossary", "structure_tree", "keywords"}


def test_keyword_save_on_plain_text_keeps_content(mgr, tmp_path):
    """P0：关键词保存遇到纯文本一辩稿时，保留正文并重建五字段。"""
    import json

    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")
    speech_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    raw = "纯文本正文"
    speech_path.write_text(raw, encoding="utf-8")
    mgr.keywords_pro = [{"word": "关键词", "note": "", "reference": ""}]

    mgr._save_keywords_to_file("pro")

    saved = json.loads(speech_path.read_text(encoding="utf-8"))
    assert saved["content"] == raw, "关键词保存把纯文本正文覆盖掉了"
    assert saved["keywords"][0]["word"] == "关键词"
    assert set(saved) == {"content", "paragraphs", "custom_glossary", "structure_tree", "keywords"}


def test_keyword_save_invalid_json_is_cancelled(mgr, tmp_path):
    """一辩稿是合法 JSON 但不是对象时，关键词保存必须取消，不能覆盖。"""
    mgr._mw.current_debate_path = str(tmp_path / "debate_20260101_010101.json")
    speech_path = tmp_path / "debate_20260101_010101_正方一辩稿.json"
    original = "[1, 2, 3]"
    speech_path.write_text(original, encoding="utf-8")
    mgr.keywords_pro = [{"word": "关键词"}]

    mgr._save_keywords_to_file("pro")

    assert speech_path.read_text(encoding="utf-8") == original


def test_import_speech_writer_text_and_stardebate_payload(mgr, monkeypatch):
    """回归清单：AI 写稿导入 + .stardebate 数据载入（两条外部入口不得因子类拆分失效）。"""
    from components.dialogs.popup_dialog import CustomDialog

    monkeypatch.setattr(CustomDialog, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "question", staticmethod(lambda *a, **k: "yes"))

    # AI 写稿导入：已有内容时选择「是」→ 整体替换
    mgr._editor.setPlainText("旧内容")
    mgr.import_speech_writer_text("新内容", "pro")
    assert mgr._editor.toPlainText() == "新内容"
    assert mgr._current_side == "pro"

    # .stardebate 载入：con 侧数据落到 con 的 model 槽位
    mgr.load_stardebate_data("con", {
        "content": "反方一辩稿",
        "keywords": [{"word": "反驳", "note": ""}],
        "custom_glossary": {"反例": {"explanation": "E", "sources": []}},
    })
    assert mgr._current_side == "con"
    assert mgr.keywords_con[0]["word"] == "反驳"
    assert "反例" in mgr.custom_glossary_con


def test_custom_glossary_delete_data_path(mgr, monkeypatch):
    """回归清单：术语表删除（弹窗打桩，验证数据层与高亮刷新真实生效）。"""
    from components.dialogs.popup_dialog import CustomDialog

    monkeypatch.setattr(CustomDialog, "question", staticmethod(lambda *a, **k: "yes"))
    mgr.custom_glossary_pro = {
        "保留词": {"explanation": "E", "sources": []},
        "待删词": {"explanation": "E", "sources": []},
    }

    mgr._delete_custom_glossary("待删词", "pro")

    assert "待删词" not in mgr.custom_glossary_pro
    assert "保留词" in mgr.custom_glossary_pro
    assert any("已删除" in m for m in mgr._mw.status_messages)


def test_bind_source_adds_glossary_entry(mgr, monkeypatch):
    """回归清单：术语表新增（绑定弹窗打桩，解释 + 来源合并去重）。"""
    from workers.authoring.speech_editor.services import glossary_service as gs

    class _FakeBindDialog:
        def __init__(self, *a, **k):
            pass

        def exec_(self):
            return gs.QDialog.Accepted

        def get_result(self):
            return {
                "explanation": "新解释",
                "sources": [{"type": "note", "note_id": 1, "title": "便签"}],
            }

    monkeypatch.setattr(gs, "BindSourceDialog", _FakeBindDialog)

    mgr._bind_source_for_term("新词", "pro")
    entry = mgr.custom_glossary_pro["新词"]
    assert entry["explanation"] == "新解释"
    assert entry["sources"][0]["type"] == "note"

    # 重复绑定同一来源必须去重，不得重复累加
    mgr._bind_source_for_term("新词", "pro")
    assert len(mgr.custom_glossary_pro["新词"]["sources"]) == 1


def test_edit_custom_glossary_updates_explanation(mgr, monkeypatch):
    """回归清单：术语表修改（编辑弹窗打桩，只改解释不动来源）。"""
    from PyQt5.QtWidgets import QDialog, QTextEdit

    orig_to_plain = QTextEdit.toPlainText

    def _fake_to_plain(self):
        if self is mgr._editor:
            return orig_to_plain(self)
        return "更新后的解释"

    monkeypatch.setattr(QTextEdit, "toPlainText", _fake_to_plain)
    monkeypatch.setattr(QDialog, "exec_", lambda self: QDialog.Accepted)

    mgr.custom_glossary_pro = {
        "词": {"explanation": "旧解释", "sources": [{"type": "note", "note_id": 2}]},
    }
    mgr._edit_custom_glossary("词", "pro")

    entry = mgr.custom_glossary_pro["词"]
    assert entry["explanation"] == "更新后的解释"
    assert entry["sources"] == [{"type": "note", "note_id": 2}]


def test_paragraph_api_for_plugin(mgr):
    """插件集成面：get_paragraphs / get_paragraph_context_text / apply_paragraph_diff。

    这三方法是 plugins/debate_claw 接受 AI diff 的唯一入口，阶段 2 明确要求
    搬家后行为不变，因此直接对真实 manager 验证「取段落 → 改一段 → 重建全文」。
    """
    from workers.authoring.speech_editor.paragraph_manager import split_content_to_paragraphs

    paras = split_content_to_paragraphs("第一段\n\n第二段", [])
    mgr.paragraphs_pro = paras

    assert mgr.get_paragraphs("pro") == paras
    ctx = mgr.get_paragraph_context_text("pro")
    assert isinstance(ctx, str) and ctx.strip()

    target_id = paras[0]["id"]
    content = mgr.apply_paragraph_diff("pro", target_id, ["改后的第一段"])

    assert "改后的第一段" in content
    assert "第二段" in content
    assert mgr.paragraphs_pro[0]["texts"] == ["改后的第一段"]
    assert mgr._editor.toPlainText() == content
    assert "段落" in mgr._mw.status_messages[-1]


def test_undo_redo_roundtrip(mgr, qtbot):
    """回归清单：撤销/重做（speech_editor 面板）。

    TextEditCommandMerger 用 500ms 单发定时器合并连续输入，因此每次改文后
    必须等定时器超时把命令推入 QUndoStack，再验证 undo / redo 的文本回滚。
    """
    mgr._editor.setPlainText("第一版")
    qtbot.wait(600)
    mgr._editor.setPlainText("第二版")
    qtbot.wait(600)

    assert mgr._undo_stack.count() >= 1
    mgr._undo_stack.undo()
    assert mgr._editor.toPlainText() == "第一版"
    mgr._undo_stack.redo()
    assert mgr._editor.toPlainText() == "第二版"
