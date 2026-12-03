# -*- coding: utf-8 -*-
"""回归清单：新建赛事（NewDebateWindow 确认创建 → 落盘 → 通知主窗口刷新树）

主窗口菜单「新建辩论」经 DebateFlowMixin._on_new_debate 实例化本窗口；
本文件不启动真实主窗口，只验证确认按钮的落盘与回调链路。
"""

import json

import pytest

pytestmark = pytest.mark.qt


def test_create_debate_writes_json_and_refreshes_tree(qapp, tmp_path, monkeypatch):
    from components.dialogs.popup_dialog import CustomDialog
    from tests.harness.speech_record import FakeMainWindow
    from workers.debate.new_debate import NewDebateWindow

    monkeypatch.setattr(CustomDialog, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "warning", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "error", staticmethod(lambda *a, **k: None))

    refreshed = []
    mw = FakeMainWindow(debate_path=None)
    monkeypatch.setattr(mw, "_build_tree_from_path", lambda p: refreshed.append(p))

    window = NewDebateWindow(mw, str(tmp_path), [], {})
    window.edit_pro.setText("正方：支持AI决策")
    window.edit_con.setText("反方：反对AI决策")
    window.edit_pro_args.setText("效率与一致性")
    window.edit_con_args.setText("责任与公平")
    window.edit_debate_name.setText("测试赛")

    window._on_confirm()

    saved = tmp_path / "测试赛.json"
    assert saved.is_file(), "确认创建后必须落盘"
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["pro"] == "正方：支持AI决策"
    assert data["con"] == "反方：反对AI决策"
    assert data["pro_args"] == "效率与一致性"
    assert data["con_args"] == "责任与公平"
    assert data["debate_name"] == "测试赛"
    assert refreshed == [str(tmp_path)], "创建成功后必须刷新主窗口项目树"


def test_create_debate_requires_both_sides(qapp, tmp_path, monkeypatch):
    """缺正方/反方名称时必须拦住且不产生文件。"""
    from components.dialogs.popup_dialog import CustomDialog
    from tests.harness.speech_record import FakeMainWindow
    from workers.debate.new_debate import NewDebateWindow

    warnings = []
    monkeypatch.setattr(CustomDialog, "warning",
                        staticmethod(lambda *a, **k: warnings.append(a)))
    monkeypatch.setattr(CustomDialog, "information", staticmethod(lambda *a, **k: None))

    window = NewDebateWindow(FakeMainWindow(debate_path=None), str(tmp_path), [], {})
    window.edit_pro.setText("")
    window.edit_con.setText("反方")
    window._on_confirm()

    assert warnings, "缺正方时必须弹提示"
    assert not list(tmp_path.glob("*.json"))
