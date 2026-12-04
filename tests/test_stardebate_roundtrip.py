# -*- coding: utf-8 -*-
"""回归清单：.stardebate 导出 / 导入（双层加密引擎的落盘 round-trip）

主窗口的导出/导入 UI 走的就是 ``StardebateCompiler.pack`` / ``unpack``，
本文件用真实字节写入临时文件再读回，覆盖：
  - 无密码 round-trip（内置密钥层）
  - 有密码 round-trip（内置密钥 + 用户密码两层）
  - 需要密码 / 密码错误 / 非本格式文件 三种失败路径
"""

import pytest


def _compiler():
    pytest.importorskip("cryptography")
    from workers.authoring.stardebate_format.stardebate_compiler import StardebateCompiler

    return StardebateCompiler()


def _payload():
    return {
        "basic": {"title": "测试辩论", "pro_side": "正方", "con_side": "反方"},
        "speech_pro": {
            "content": "第一段内容\n\n第二段内容",
            "keywords": [{"word": "关键词甲", "note": ""}],
            "custom_glossary": {"论点": {"explanation": "解释", "sources": []}},
            "paragraphs": [{"id": "para_1", "slug": "para_1", "texts": ["第一段内容"]}],
        },
        "speech_con": {"content": "反方一辩稿", "keywords": [], "custom_glossary": {}},
    }


def test_pack_unpack_roundtrip_via_file(tmp_path):
    """无密码：导出字节写盘 → 直接读回 → 模块数据逐字段一致。"""
    compiler = _compiler()
    modules = _payload()

    data = compiler.pack(modules, app_version="6.8.0-beta.2")
    path = tmp_path / "测试辩论.stardebate"
    path.write_bytes(data)

    raw = path.read_bytes()
    assert compiler.verify_magic(raw)
    info = compiler.get_file_info(raw)
    assert info["valid"] is True
    assert info["has_password"] is False

    result = compiler.unpack(raw)
    assert result["success"] is True, result["error"]
    assert result["modules"] == modules
    assert result["meta"]["module_count"] == len(modules)
    assert result["meta"]["app_version"].startswith("6.8.0-beta.2")


def test_password_protected_roundtrip_and_failure_paths(tmp_path):
    """有密码：正确密码可解；缺密码返回 PASSWORD_REQUIRED；错密码不通过认证。"""
    compiler = _compiler()
    modules = _payload()

    data = compiler.pack(modules, password="debate-2026", app_version="6.8.0-beta.2")
    path = tmp_path / "加密辩论.stardebate"
    path.write_bytes(data)
    raw = path.read_bytes()

    assert compiler.has_password(raw) is True

    missing = compiler.unpack(raw)
    assert missing["success"] is False
    assert missing["error"] == "PASSWORD_REQUIRED"
    assert missing["meta"]["has_password"] is True

    wrong = compiler.unpack(raw, password="wrong-password")
    assert wrong["success"] is False
    assert "密码错误" in wrong["error"]

    ok = compiler.unpack(raw, password="debate-2026")
    assert ok["success"] is True, ok["error"]
    assert ok["modules"] == modules


def test_unpack_rejects_non_stardebate_bytes():
    """非本格式字节：快速失败且不抛异常。"""
    compiler = _compiler()
    result = compiler.unpack(b"not-a-stardebate-file")
    assert result["success"] is False
    assert "不是有效的 .stardebate 文件" in result["error"]


def test_fallback_gcm_matches_aead(monkeypatch):
    """aead 子模块缺失时的 Cipher+GCM 兜底，必须与官方 AESGCM 双向互通。

    复现 v6.8.0-beta.2 EXE 事故：引导器 hiddenimports 漏收
    ``cryptography.hazmat.primitives.ciphers.aead``，EXE 版只能拿到
    Cipher + modes.GCM。兜底实现写出的文件必须能被源码版（官方 AESGCM）读出，
    反之亦然——即文件格式不受加密入口影响。
    """
    pytest.importorskip("cryptography")
    from workers.authoring.stardebate_format import stardebate_compiler as sc

    real_aead = sc.AESGCM
    assert real_aead is not None
    modules = _payload()

    # ① EXE 环境：aead 不可用 → 兜底实现打包
    monkeypatch.setattr(sc, "AESGCM", None)
    fallback_bytes = sc.StardebateCompiler().pack(
        modules, password="debate-2026", app_version="6.8.0-beta.2")

    # ② 源码环境：官方 AESGCM 必须能解开兜底写出的文件
    monkeypatch.setattr(sc, "AESGCM", real_aead)
    official = sc.StardebateCompiler()
    opened = official.unpack(fallback_bytes, password="debate-2026")
    assert opened["success"] is True, opened["error"]
    assert opened["modules"] == modules

    # ③ 反向：官方写出的文件，兜底实现也能读
    official_bytes = official.pack(modules, password="debate-2026",
                                  app_version="6.8.0-beta.2")
    monkeypatch.setattr(sc, "AESGCM", None)
    back = sc.StardebateCompiler().unpack(official_bytes, password="debate-2026")
    assert back["success"] is True, back["error"]
    assert back["modules"] == modules
