# -*- coding: utf-8 -*-
"""API Key 本机加密存储（字段级 DPAPI）回归测试。

断言对象一律是**磁盘字节**，不是函数返回值：
历史事故是「日志说已加密、磁盘是明文」，只校验返回值抓不住。
"""

import copy
import json
import os
import shutil

import pytest

from workers.platform.secure_store import api_key_vault as vault
from workers.platform.secure_store import dpapi

requires_dpapi = pytest.mark.skipif(
    not vault.encryption_available(),
    reason="本机 DPAPI 不可用（非 Windows 或受限环境）",
)

DEEPSEEK_KEY = "sk-deepseek-0000000000000000000001"
QWEN_KEY = "qwen-" + "a" * 108


# ── 工具 ──────────────────────────────────────────────────────────

def _plain_config() -> dict:
    """迁移前状态：两把真 Key + 三个空桶（与用户机器实测同构）。"""
    return {
        "active_provider": "deepseek",
        "provider_type": "api",
        "max_tokens": 4096,
        "temperature": 0.7,
        "providers": {
            "deepseek": {"api_key": DEEPSEEK_KEY, "model": "deepseek-v4-flash"},
            "qwen": {"api_key": QWEN_KEY, "model": "qwen-plus"},
            "kimi": {"model": "kimi-k2"},
            "zhipu": {},
            "custom": {},
        },
    }


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _read_bytes(path) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _bucket_has_plain_key(config: dict) -> bool:
    """磁盘上是否还残留明文 Key 字段（按结构判断，避免被 api_key_enc 误命中）。"""
    return any("api_key" in bucket for bucket in vault.providers_of(config).values())


# ── 迁移：明文 → 字段级密文 ──────────────────────────────────────

@requires_dpapi
def test_migrate_plaintext_removes_plain_field(tmp_path):
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())

    result = vault.migrate(str(path))

    assert result["status"] == vault.MIGRATE_MIGRATED
    assert result["from_fernet"] is False

    disk = _read_json(path)
    assert not _bucket_has_plain_key(disk), "磁盘仍存在明文 api_key 字段"
    deepseek = disk["providers"]["deepseek"]
    assert deepseek["api_key_enc"]
    assert vault.decrypt_key(deepseek["api_key_enc"]) == DEEPSEEK_KEY
    qwen = disk["providers"]["qwen"]
    assert vault.decrypt_key(qwen["api_key_enc"]) == QWEN_KEY
    # 空桶不应生成密文字段
    assert "api_key_enc" not in disk["providers"]["kimi"]
    # 非敏感字段必须保持可读
    assert disk["providers"]["deepseek"]["model"] == "deepseek-v4-flash"
    assert disk["max_tokens"] == 4096


@requires_dpapi
def test_migrate_is_idempotent(tmp_path):
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())
    vault.migrate(str(path))
    before = _read_bytes(path)

    second = vault.migrate(str(path))

    assert second["status"] == vault.MIGRATE_NOOP
    assert _read_bytes(path) == before, "二次迁移改动了文件"


@requires_dpapi
def test_migrate_refuses_flat_key_without_bucket(tmp_path):
    """顶层扁平明文键无法归桶时必须拒绝，而不是静默丢弃。"""
    path = tmp_path / "api_config.json"
    _write_json(path, {"api_key": "sk-flat-legacy", "model": "x"})
    before = _read_bytes(path)

    result = vault.migrate(str(path))

    assert result["status"] == vault.MIGRATE_FAILED
    assert result["detail"] == "flat_key_unresolved"
    assert _read_bytes(path) == before


@requires_dpapi
def test_migrate_from_legacy_fernet_payload(tmp_path):
    path = tmp_path / "api_config.json"
    path.write_bytes(b"gAAAAAB-legacy-fernet-ciphertext")

    result = vault.migrate(str(path), legacy_loader=lambda: _plain_config())

    assert result["status"] == vault.MIGRATE_MIGRATED
    assert result["from_fernet"] is True
    disk = _read_json(path)
    assert vault.decrypt_key(disk["providers"]["deepseek"]["api_key_enc"]) == DEEPSEEK_KEY


@requires_dpapi
def test_migrate_fails_when_legacy_cannot_be_decrypted(tmp_path):
    path = tmp_path / "api_config.json"
    path.write_bytes(b"gAAAAAB-legacy-fernet-ciphertext")
    before = _read_bytes(path)

    result = vault.migrate(str(path), legacy_loader=lambda: {})

    assert result["status"] == vault.MIGRATE_FAILED
    assert _read_bytes(path) == before


def test_migrate_unsupported_platform_keeps_plaintext(tmp_path, monkeypatch):
    """非 Windows：必须原样保留明文，绝不写入伪装密文。"""
    monkeypatch.setattr(dpapi, "is_available", lambda: False)
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())
    before = _read_bytes(path)

    result = vault.migrate(str(path))

    assert result["status"] == vault.MIGRATE_UNSUPPORTED
    assert _read_bytes(path) == before


# ── 写盘安全 ──────────────────────────────────────────────────────

@requires_dpapi
def test_verify_failure_keeps_original_file(tmp_path, monkeypatch):
    """写临时文件后校验失败：正式文件必须一字不动，且不留 .tmp。"""
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())
    before = _read_bytes(path)
    monkeypatch.setattr(vault, "decrypt_key", lambda blob: "tampered")

    result = vault.migrate(str(path))

    assert result["status"] == vault.MIGRATE_FAILED
    assert result["detail"].startswith("verify_failed")
    assert _read_bytes(path) == before
    assert not (tmp_path / "api_config.json.tmp").exists()


@requires_dpapi
def test_write_atomic_failure_keeps_original_file(tmp_path, monkeypatch):
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())
    before = _read_bytes(path)

    def _boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(vault.os, "replace", _boom)

    assert vault.write_atomic(str(path), {"providers": {}}) is False
    assert _read_bytes(path) == before
    assert not (tmp_path / "api_config.json.tmp").exists()


# ── 保存语义：空 Key 与不可解密文 ─────────────────────────────────

@requires_dpapi
def test_seal_deletes_field_when_user_clears_key(tmp_path):
    sealed, errors = vault.seal_config(_plain_config())
    assert not errors

    cleared = copy.deepcopy(sealed)
    cleared["providers"]["deepseek"]["api_key"] = ""

    result, errors = vault.seal_config(cleared)

    assert not errors
    assert "api_key_enc" not in result["providers"]["deepseek"]
    # 其他桶不受影响
    assert result["providers"]["qwen"]["api_key_enc"] == sealed["providers"]["qwen"]["api_key_enc"]


@requires_dpapi
def test_seal_preserves_unreadable_blob():
    """空输入 + 不可解密文：保留密文，避免用户点一次保存就丢掉旧机器上的 Key。"""
    config = {
        "providers": {
            "deepseek": {"api_key": "", "api_key_enc": "bm90LWEtcmVhbC1kcGFwaS1ibG9i"},
        }
    }

    result, errors = vault.seal_config(config)

    assert not errors
    assert result["providers"]["deepseek"]["api_key_enc"] == "bm90LWEtcmVhbC1kcGFwaS1ibG9i"


@requires_dpapi
def test_seal_never_writes_plain_key():
    result, errors = vault.seal_config(_plain_config())
    assert not errors
    assert not _bucket_has_plain_key(result)
    assert "api_key" not in result


# ── 状态判定（设置页文案的数据来源）───────────────────────────────

@requires_dpapi
def test_provider_state_after_migration(tmp_path):
    path = tmp_path / "api_config.json"
    _write_json(path, _plain_config())
    vault.migrate(str(path))

    disk = _read_json(path)
    decrypted = vault.decrypt_config(copy.deepcopy(disk))

    assert vault.provider_state(decrypted, "deepseek") == vault.STATE_ENCRYPTED
    assert vault.provider_state(decrypted, "kimi") == vault.STATE_MISSING
    assert vault.decrypt_config(decrypted)["providers"]["deepseek"]["api_key"] == DEEPSEEK_KEY


@requires_dpapi
def test_provider_state_unreadable_for_foreign_blob():
    config = {"providers": {"deepseek": {"api_key_enc": "Zm9yZWlnbi1ibG9i"}}}
    assert vault.provider_state(config, "deepseek") == vault.STATE_UNREADABLE
    assert "无法解密" in vault.state_text(config)


def test_state_text_unavailable_on_unsupported_platform(monkeypatch):
    monkeypatch.setattr(dpapi, "is_available", lambda: False)
    config = {"providers": {"deepseek": {}, "qwen": {}}}
    assert vault.overall_state(config) == vault.STATE_UNAVAILABLE
    assert "明文" in vault.state_text(config)


# ── 真实验收：本机现有配置的副本（不改动原文件）──────────────────────

@pytest.mark.local_project
@requires_dpapi
def test_migrate_real_local_config_copy(tmp_path, repo_root):
    """拿本机真实 Key 做一次迁移往返，证明真实数据能迁、能解回。

    只在临时副本上操作：原 config/api_config.json 一字不动。
    """
    from workers.shell.settings.api_providers import migrate_config

    src = os.path.join(repo_root, "config", "api_config.json")
    if not os.path.isfile(src):
        src = os.path.join(
            os.environ.get("APPDATA", "")
            or os.path.expanduser("~/.config"), "StarDebate", "config", "api_config.json")
    if not os.path.isfile(src):
        pytest.skip("本机没有 api_config.json（用户配置目录）")
    with open(src, "r", encoding="utf-8") as f:
        raw = json.load(f)
    plains = {
        pid: bucket.get("api_key")
        for pid, bucket in vault.providers_of(raw).items()
        if (bucket.get("api_key") or "").strip()
    }
    if not plains:
        pytest.skip("本机配置已加密或无明文 Key，无需迁移")

    dst = tmp_path / "api_config.json"
    shutil.copy2(src, dst)

    result = vault.migrate(str(dst), normalize=migrate_config)

    assert result["status"] == vault.MIGRATE_MIGRATED, result
    disk = _read_json(dst)
    assert not _bucket_has_plain_key(disk)
    for provider_id, expected in plains.items():
        blob = disk["providers"][provider_id].get("api_key_enc") or ""
        assert blob, f"{provider_id} 未生成密文"
        assert vault.decrypt_key(blob) == expected, f"{provider_id} 解密不一致"
