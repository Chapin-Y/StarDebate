# -*- coding: utf-8 -*-
""".stardebate 导出对话框（v2）交互契约回归。

覆盖 PDF 方案里最容易回退的几条硬约束：
  1. 13 项分两组（核心 6 + 分析 7），且默认只勾「辩论信息 + 正反一辩稿」；
  2. 保护方式默认内置密钥，切密码加密后密码面板展开、切回清空；
  3. 主按钮是唯一实底按钮，未选路径/密码不合格时置灰；
  4. 密码 6-32 位、两次一致才放行，状态行合并「一致性 + 强度」。

offscreen 由 tests/conftest.py 统一设置，这里不再改环境变量。
"""

import pytest

from PyQt5.QtWidgets import QApplication

from workers.authoring.stardebate_format.stardebate_export_dialog import (
    ALL_MODULES,
    GROUP_ANALYSIS,
    GROUP_CORE,
    PASSWORD_MAX,
    StardebateExportDialog,
)

DEFAULT_CHECKED = {"basic", "speech_pro", "speech_con"}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def dialog(qapp, monkeypatch, tmp_path):
    # 读写配置一律重定向到 tmp：对话框的 _save_config 会写真实配置文件
    monkeypatch.setattr(
        "workers.authoring.stardebate_format.stardebate_export_dialog.get_config_path",
        lambda rel: str(tmp_path / "stardebate_format_config.json"),
    )
    dlg = StardebateExportDialog(None)
    yield dlg
    dlg.close()
    dlg.deleteLater()


# ── 结构 ────────────────────────────────────────────────────────────────

def test_modules_split_into_two_groups(dialog):
    # v6.9.0：structure 模块已下线，导出项由 14 项减为 13 项（核心 6 + 分析 7）
    assert len(dialog._rows) == len(ALL_MODULES) == 13

    core = [m[0] for m in ALL_MODULES if m[2] == GROUP_CORE]
    analysis = [m[0] for m in ALL_MODULES if m[2] == GROUP_ANALYSIS]
    assert len(core) == 6
    assert len(analysis) == 7
    assert "structure" not in set(core) | set(analysis)
    assert set(core) | set(analysis) == set(dialog._rows)


def test_default_checked_modules(dialog):
    # 用户配置里可能残留其它默认项，这里只断言三个必需项一定在
    assert DEFAULT_CHECKED <= set(dialog._selected_modules())


def test_size_only_shown_for_checked_rows(dialog):
    for mod_id, row in dialog._rows.items():
        if row.isChecked():
            assert row._lbl_size.isHidden() is False
        else:
            assert row._lbl_size.isHidden() is True


# ── 保护方式 ────────────────────────────────────────────────────────────

def test_default_security_mode_is_builtin(dialog):
    assert dialog._security_mode == dialog.MODE_BUILTIN
    assert dialog._sec_cards[dialog.MODE_BUILTIN].isOn() is True
    assert dialog._sec_cards[dialog.MODE_PASSWORD].isOn() is False
    assert dialog._pwd_panel.isHidden() is True


def test_switch_to_password_expands_panel(dialog):
    dialog._apply_security_mode(dialog.MODE_PASSWORD)
    assert dialog._security_mode == dialog.MODE_PASSWORD
    assert dialog._pwd_panel.isHidden() is False
    assert dialog._sec_cards[dialog.MODE_PASSWORD].isOn() is True
    assert dialog._btn_export.text() == "密码加密导出"


def test_switch_back_to_builtin_clears_password(dialog):
    dialog._apply_security_mode(dialog.MODE_PASSWORD)
    dialog._input_pwd.setText("abc123")
    dialog._input_pwd_confirm.setText("abc123")

    dialog._apply_security_mode(dialog.MODE_BUILTIN)
    assert dialog._input_pwd.text() == ""
    assert dialog._input_pwd_confirm.text() == ""
    assert dialog._pwd_panel.isHidden() is True
    assert dialog._btn_export.text() == "加密导出"


# ── 主按钮可用性 ────────────────────────────────────────────────────────

def test_export_button_requires_save_path(dialog):
    dialog._select_all()
    dialog._input_save_path.clear()
    assert dialog._btn_export.isEnabled() is False
    assert "保存位置" in dialog._lbl_footer_sub.fullText()

    dialog._input_save_path.setText("E:/tmp/测试.stardebate")
    assert dialog._btn_export.isEnabled() is True


def test_export_button_disabled_without_modules(dialog):
    dialog._input_save_path.setText("E:/tmp/测试.stardebate")
    dialog._clear_all()
    assert dialog._selected_modules() == []
    assert dialog._btn_export.isEnabled() is False
    assert "导出内容" in dialog._lbl_footer_sub.fullText()


def test_password_length_bounds(dialog):
    dialog._select_all()
    dialog._input_save_path.setText("E:/tmp/测试.stardebate")
    dialog._apply_security_mode(dialog.MODE_PASSWORD)

    too_short = "a" * 5
    dialog._input_pwd.setText(too_short)
    dialog._input_pwd_confirm.setText(too_short)
    assert dialog._btn_export.isEnabled() is False
    assert "至少" in dialog._lbl_pwd_status.text()

    at_min = "a" * 6
    dialog._input_pwd.setText(at_min)
    dialog._input_pwd_confirm.setText(at_min)
    assert dialog._btn_export.isEnabled() is True

    too_long = "a" * (PASSWORD_MAX + 1)
    dialog._input_pwd.setText(too_long)
    dialog._input_pwd_confirm.setText(too_long)
    assert dialog._btn_export.isEnabled() is False
    assert "最长" in dialog._lbl_pwd_status.text()


def test_password_mismatch_blocks_export(dialog):
    dialog._select_all()
    dialog._input_save_path.setText("E:/tmp/测试.stardebate")
    dialog._apply_security_mode(dialog.MODE_PASSWORD)

    dialog._input_pwd.setText("abc123")
    dialog._input_pwd_confirm.setText("abc124")
    assert dialog._btn_export.isEnabled() is False
    assert "不一致" in dialog._lbl_pwd_status.text()

    dialog._input_pwd_confirm.setText("abc123")
    assert dialog._btn_export.isEnabled() is True
    assert "两次密码一致" in dialog._lbl_pwd_status.text()
    assert "强度：" in dialog._lbl_pwd_status.text()


def test_footer_summary_reflects_selection(dialog):
    dialog._clear_all()
    assert dialog._lbl_scope_count.text().startswith("已选 0 /")
    assert dialog._lbl_footer_stat.text().startswith("0 项")

    dialog._select_all()
    assert dialog._lbl_scope_count.text() == "已选 13 / 13 项"
    assert dialog._lbl_footer_stat.text().startswith("13 项")


# ── 端到端导出（不弹真实弹窗）────────────────────────────────────

class _FakeMW:
    current_debate_data = {
        "pro": "顺境队",
        "con": "逆境队",
        "pro_args": "顺境更利于成长",
        "con_args": "逆境更利于成长",
        "format": {"name": "校赛", "positions": [1, 2, 3, 4, 5], "team_size": 5},
    }
    current_debate_path = ""


def _prepare_export_dialog(monkeypatch, tmp_path, save_path):
    from components.dialogs.popup_dialog import CustomDialog

    # 关键：不把 last_export_path / default_selected_modules 写进开发者真实配置
    monkeypatch.setattr(
        "workers.authoring.stardebate_format.stardebate_export_dialog.get_config_path",
        lambda rel: str(tmp_path / "stardebate_format_config.json"),
    )
    monkeypatch.setattr(CustomDialog, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "error", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(CustomDialog, "warning", staticmethod(lambda *a, **k: None))

    dlg = StardebateExportDialog(_FakeMW())
    dlg._clear_all()
    dlg._rows["basic"].setChecked(True)
    dlg._on_module_toggled("basic", True)
    dlg._input_save_path.setText(str(save_path))
    dlg._config["last_export_path"] = str(tmp_path)
    return dlg


def test_export_writes_builtin_encrypted_file(qapp, monkeypatch, tmp_path):
    from workers.authoring.stardebate_format.stardebate_compiler import StardebateCompiler

    target = tmp_path / "导出.stardebate"
    dlg = _prepare_export_dialog(monkeypatch, tmp_path, target)
    dlg._on_export()

    assert target.is_file()
    data = target.read_bytes()
    assert StardebateCompiler.has_password(data) is False
    result = StardebateCompiler().unpack(data)
    assert result.get("success") is True, result.get("error")
    assert "basic" in result["modules"]
    dlg.deleteLater()


def test_export_with_password_requires_password(qapp, monkeypatch, tmp_path):
    from workers.authoring.stardebate_format.stardebate_compiler import StardebateCompiler

    target = tmp_path / "密码导出.stardebate"
    dlg = _prepare_export_dialog(monkeypatch, tmp_path, target)
    dlg._apply_security_mode(dlg.MODE_PASSWORD)
    dlg._input_pwd.setText("abc123")
    dlg._input_pwd_confirm.setText("abc123")
    dlg._on_export()

    assert target.is_file()
    data = target.read_bytes()
    assert StardebateCompiler.has_password(data) is True
    assert StardebateCompiler().unpack(data).get("error") == "PASSWORD_REQUIRED"
    ok = StardebateCompiler().unpack(data, password="abc123")
    assert ok.get("success") is True, ok.get("error")
    dlg.deleteLater()
