# -*- coding: utf-8 -*-
"""v6.9.0 旧链路下线守卫：B（段落模型）/ D（结构树）/ F（关键词）契约锁。

静态部分直接复用 ``tools/verify/verify_legacy_cleanup.py``（纯 AST，不 import 项目模块），
运行时部分锁住落盘字段集合、只读大纲 API 与插件面的两个废弃方法。
"""

import importlib.util
import os

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TOOL_PATH = os.path.join(_REPO_ROOT, "tools", "verify", "verify_legacy_cleanup.py")


def _load_tool():
    spec = importlib.util.spec_from_file_location("verify_legacy_cleanup", _TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _fmt(violations):
    return "\n".join(
        f"  [{v['rule']}] {v['file']}:{v['line']} {v['detail']}"
        for v in violations[:30]
    )


# ═════════════════════════════════════════════════════════════════
#  静态扫描（本仓当前状态必须干净）
# ═════════════════════════════════════════════════════════════════

def test_removed_modules_are_deleted():
    for rel in tool.REMOVED_FILES:
        assert not os.path.exists(os.path.join(_REPO_ROOT, *rel.split("/"))), \
            f"已下线的模块文件又回来了：{rel}"
    assert tool.check_removed_files() == []


def test_repository_has_no_legacy_references():
    violations = tool.scan_repository()
    assert violations == [], f"全仓仍有已下线符号/模块引用：\n{_fmt(violations)}"


def test_static_contracts_hold():
    violations = tool.check_contracts()
    assert violations == [], f"落盘 / 模块表 / 插件面契约被破坏：\n{_fmt(violations)}"


def test_run_all_is_clean():
    assert tool.run_all() == []


# ═════════════════════════════════════════════════════════════════
#  扫描器自检（证明它不是空转）
# ═════════════════════════════════════════════════════════════════

def test_scanner_flags_reintroduced_legacy_code(tmp_path):
    """在临时仓里重新引入旧链路，扫描器必须逐条报出来。"""
    target = tmp_path / "workers" / "authoring" / "speech_editor"
    target.mkdir(parents=True)
    (target / "legacy_comeback.py").write_text(
        "from .paragraph_manager import split_content_to_paragraphs\n"
        "from ..services.keyword_service import KeywordService\n"
        "\n"
        "class Reborn:\n"
        "    def load(self, mgr):\n"
        "        mgr._structure_mgr.load_data('pro')\n"
        "        return split_content_to_paragraphs('正文', [])\n"
        "\n"
        "def _dyn():\n"
        "    import importlib\n"
        "    return importlib.import_module('workers.ai.structure.structure_worker')\n",
        encoding="utf-8",
    )

    violations = tool.scan_repository(root=str(tmp_path))
    rules = {v["rule"] for v in violations}
    assert "banned-import" in rules
    assert "banned-symbol" in rules
    assert "structure-legacy-call" in rules
    assert "banned-module-string" in rules

    details = " ".join(v["detail"] for v in violations)
    assert "paragraph_manager" in details
    assert "KeywordService" in details
    assert "load_data" in details
    assert "structure_worker" in details


def test_scanner_flags_legacy_field_writers(tmp_path):
    """旁路（插件等）仍在往一辩稿记录里写已停写字段时必须报出来。"""
    pkg = tmp_path / "plugins" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "writer.py").write_text(
        "def save(plain, old):\n"
        "    speech_data = {\n"
        '        "content": plain,\n'
        '        "custom_glossary": {},\n'
        '        "structure_tree": [],\n'
        '        "keywords": [],\n'
        "    }\n"
        '    speech_data["keywords"] = old.get("keywords", [])\n'
        "    return speech_data\n",
        encoding="utf-8",
    )

    hits = [v for v in tool.scan_repository(root=str(tmp_path))
            if v["rule"] == "legacy-field-write"]
    assert len(hits) >= 3, f"未报出旧字段写入：\n{_fmt(hits)}"
    assert {v["group"] for v in hits} == {"D", "F"}


def test_contract_check_flags_widened_record(tmp_path):
    """SPEECH_RECORD_KEYS 一旦被加回 legacy 字段，契约检查必须失败。"""
    pkg = tmp_path / "workers" / "platform" / "common"
    pkg.mkdir(parents=True)
    (pkg / "project_files.py").write_text(
        'SPEECH_RECORD_KEYS = ("content", "custom_glossary", "paragraphs")\n'
        "\n"
        "def empty_speech_record() -> dict:\n"
        '    return {"content": "", "custom_glossary": {}, "keywords": []}\n',
        encoding="utf-8",
    )

    violations = tool.check_contracts(root=str(tmp_path))
    hits = [v for v in violations if v["file"].endswith("project_files.py")]
    assert len(hits) >= 2, f"未报出字段集合漂移：\n{_fmt(violations)}"
    assert all(v["rule"] == "contract" for v in hits)


def test_contract_check_flags_missing_cleanup(tmp_path):
    """保存路径不再 pop 三个 legacy 字段时必须报错。"""
    pkg = tmp_path / "workers" / "authoring" / "speech_editor" / "services"
    pkg.mkdir(parents=True)
    (pkg / "speech_io_service.py").write_text(
        "class SpeechIOService:\n"
        "    def _on_save_speech(self, side, silent=False):\n"
        '        data = {"content": "正文"}\n'
        "        return data\n",
        encoding="utf-8",
    )

    violations = tool.check_contracts(root=str(tmp_path))
    hits = [v for v in violations if v["file"].endswith("speech_io_service.py")]
    assert hits, f"未报出缺失的 legacy 清理：\n{_fmt(violations)}"
    assert any("paragraphs" in v["detail"] for v in hits)


# ═════════════════════════════════════════════════════════════════
#  运行时契约
# ═════════════════════════════════════════════════════════════════

def test_speech_record_runtime_contract():
    from workers.platform.common.project_files import (
        SPEECH_RECORD_KEYS, empty_speech_record, ensure_speech_record,
    )

    assert tuple(SPEECH_RECORD_KEYS) == ("content", "custom_glossary")

    record = empty_speech_record()
    assert set(record) == {"content", "custom_glossary"}
    # 每次新对象，避免共享可变默认值
    record["custom_glossary"]["术语"] = {}
    assert empty_speech_record()["custom_glossary"] == {}

    # 未知字段（framework 等）必须原样保留，legacy 字段不补默认
    merged = ensure_speech_record({"framework": {"nodes": []}})
    assert merged["framework"] == {"nodes": []}
    assert set(merged) == {"content", "custom_glossary", "framework"}


@pytest.mark.qt
def test_structure_manager_is_readonly_outline(qapp):
    from workers.ai.structure.structure_manager import StructureTreeManager

    manager = StructureTreeManager()
    manager.build_ui()

    for api in ("set_outline_provider", "set_outline_jump_handler",
                "refresh_from_outline"):
        assert callable(getattr(manager, api)), f"只读大纲 API 缺失：{api}"

    for legacy in ("load_data", "load_legacy_data", "save_data", "get_leaf_slugs",
                   "_get_data", "_on_context_menu", "_on_ai_analyze",
                   "btn_add_root_section", "btn_ai_structure"):
        assert not hasattr(manager, legacy), f"结构树仍在暴露已下线的 {legacy}"


@pytest.mark.qt
def test_plugin_api_deprecated_methods_return_empty(qapp):
    """旧插件仍会调用这两个方法：签名保留，返回值恒空。"""
    from workers.extensibility.plugin_manager.plugin_api import PluginSafeAPI

    assert PluginSafeAPI.get_keywords(None) == []
    assert PluginSafeAPI.get_keywords(None, "con") == []
    assert PluginSafeAPI.get_structure_data(None) == {}
