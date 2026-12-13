"""API Key 字段级本机加密存储。

磁盘契约（config/api_config.json）：
    providers.<id>.api_key_enc   DPAPI 密文（base64），仅当前 Windows 账户可解
    providers.<id>.api_key       明文；迁移完成后绝不再写盘
    空密钥 = 字段不存在（不要加密空串）

设计要点：
  - 字段级加密，其余字段（端点/模型/温度）保持明文可读，便于排障
  - 迁移只认三种磁盘状态：明文 api_key / 旧 Fernet 全文件密文 / 已是新格式
  - 写盘走「临时文件 + os.replace」原子替换，失败时原文件字节不变
  - 解密失败绝不返回空串冒充「未配置」，由 provider_state() 暴露 unreadable
  - 非 Windows 平台不做任何伪加密，直接报告 unsupported
"""

import copy
import json
import os
from typing import Callable, Dict, List, Optional, Tuple

from workers.platform.secure_store import dpapi

# ── 存储字段 ──────────────────────────────────────────────────────
KEY_FIELD = "api_key_enc"
PLAIN_FIELD = "api_key"
# 固定用途盐：防止不同用途的 DPAPI blob 被互换使用，也便于将来换版本盐轮换
ENTROPY = b"StarDebate.api_key.v1"
_DESCRIPTION = "StarDebate.api_key"

# ── 凭据状态 ──────────────────────────────────────────────────────
STATE_MISSING = "missing"          # 从未配置
STATE_ENCRYPTED = "encrypted"      # 已加密且本机可解
STATE_PLAINTEXT = "plaintext"      # 明文存储（非 Windows 或未迁移）
STATE_UNREADABLE = "unreadable"    # 有密文但本机解不开（换机/换账户/损坏）
STATE_UNAVAILABLE = "unavailable"  # 本机不支持加密

# ── 迁移结果 ──────────────────────────────────────────────────────
MIGRATE_MIGRATED = "migrated"
MIGRATE_NOOP = "noop"
MIGRATE_UNSUPPORTED = "unsupported"
MIGRATE_FAILED = "failed"

KEY_STATE_TEXT = {
    STATE_ENCRYPTED: "已启用（Windows DPAPI，仅当前账户可解密）",
    STATE_PLAINTEXT: "未加密（当前平台不支持本机加密，密钥以明文存储）",
    STATE_UNREADABLE: "无法解密当前密钥（可能来自其他电脑或其他 Windows 账户），请重新填写",
    STATE_UNAVAILABLE: "本机加密不可用，密钥以明文存储",
    STATE_MISSING: "尚未配置密钥",
}


def encryption_available() -> bool:
    """本机是否真正支持 DPAPI 加密。"""
    return dpapi.is_available()


def providers_of(config: dict) -> Dict[str, dict]:
    """取出 providers 分桶（缺失时返回空字典，不抛异常）。"""
    if not isinstance(config, dict):
        return {}
    buckets = config.get("providers")
    return buckets if isinstance(buckets, dict) else {}


def encrypt_key(plaintext: str) -> Optional[str]:
    """明文 Key → DPAPI 密文；失败返回 None（调用方必须放弃写盘）。"""
    return dpapi.protect(plaintext, entropy=ENTROPY, description=_DESCRIPTION)


def decrypt_key(b64_ciphertext: str) -> Optional[str]:
    """DPAPI 密文 → 明文 Key；失败返回 None（绝不以空串冒充成功）。"""
    return dpapi.unprotect(b64_ciphertext or "", entropy=ENTROPY)


def provider_state(config: dict, provider_id: str) -> str:
    """判断指定服务商桶的凭据状态（只读，不做任何写盘）。

    平台不支持时带密文的桶会落到 unreadable（确实解不开），不带密文的
    桶会落到 plaintext/missing，由 overall_state() 汇总时区别对待。
    """
    bucket = providers_of(config).get(provider_id) or {}
    blob = bucket.get(KEY_FIELD) or ""
    if blob:
        return STATE_ENCRYPTED if decrypt_key(blob) is not None else STATE_UNREADABLE
    if (bucket.get(PLAIN_FIELD) or "").strip():
        return STATE_PLAINTEXT
    return STATE_MISSING


def overall_state(config: dict) -> str:
    """所有桶的聚合状态，用于设置页显示一行总览。"""
    providers = providers_of(config)
    if not providers:
        return STATE_MISSING
    states = [provider_state(config, pid) for pid in providers]
    for priority in (STATE_UNREADABLE, STATE_PLAINTEXT, STATE_ENCRYPTED):
        if priority in states:
            return priority
    if not encryption_available():
        return STATE_UNAVAILABLE
    return STATE_MISSING


def state_text(config: dict) -> str:
    """设置页可直接显示的中文文案。"""
    return KEY_STATE_TEXT.get(overall_state(config), KEY_STATE_TEXT[STATE_MISSING])


def decrypt_config(config: dict) -> dict:
    """把各桶 api_key_enc 解密回 api_key（原地修改）。

    解密失败时 api_key 置空但**保留 api_key_enc**：密文属于不可再生资产，
    换回原账户仍可恢复。
    """
    for bucket in providers_of(config).values():
        blob = bucket.get(KEY_FIELD) or ""
        if not blob:
            continue
        plain = decrypt_key(blob)
        bucket[PLAIN_FIELD] = plain if plain is not None else ""
    return config


def seal_config(config: dict) -> Tuple[dict, List[str]]:
    """写盘前把明文 Key 转成密文，返回 (新配置, 错误列表)。

    逐桶规则：
      明文非空                  → 加密覆盖 api_key_enc
      明文为空串 + 现存密文可解 → 删除 api_key_enc（用户主动清空）
      明文为空串 + 现存密文不可解 → 保留原密文（避免用户点一次保存就丢资产）
      字段缺失（None）          → 不动现有密文（「没改」不等于「清空」）
    错误列表非空时调用方**必须放弃写盘**，严禁退化为写明文。
    """
    sealed = copy.deepcopy(config)
    errors: List[str] = []
    providers = providers_of(sealed)
    for provider_id, bucket in providers.items():
        plain = bucket.pop(PLAIN_FIELD, None)
        if plain:
            enc = encrypt_key(str(plain).strip())
            if not enc:
                errors.append(f"{provider_id}: 密钥加密失败")
                continue
            bucket[KEY_FIELD] = enc
        elif plain == "":
            existing = bucket.get(KEY_FIELD)
            if not existing:
                continue
            if decrypt_key(existing) is None:
                continue  # 不可解密的密文原样保留
            bucket.pop(KEY_FIELD, None)
    # 顶层扁平明文键一律抹除（v3.0 遗留）
    sealed.pop(PLAIN_FIELD, None)
    return sealed, errors


def write_atomic(config_path: str, config: dict) -> bool:
    """原子写入：先写 .tmp 再 os.replace，失败时原文件保持不变。"""
    tmp_path = config_path + ".tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(config_path)), exist_ok=True)
        payload = json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8")
        with open(tmp_path, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, config_path)
        return True
    except (OSError, IOError, TypeError, ValueError):
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False


def _read_config(config_path: str,
                 legacy_loader: Optional[Callable[[], dict]] = None
                 ) -> Tuple[Optional[dict], bool, str]:
    """读取磁盘配置。返回 (config, 是否来自旧 Fernet 密文, 失败原因)。"""
    if not os.path.isfile(config_path):
        return None, False, "no_file"
    try:
        with open(config_path, "rb") as f:
            raw = f.read()
    except (OSError, IOError):
        return None, False, "io_error"
    if not raw:
        return None, False, "empty_file"
    try:
        config = json.loads(raw.decode("utf-8"))
        if not isinstance(config, dict):
            return None, False, "not_dict"
        return config, False, ""
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass
    if legacy_loader is None:
        return None, False, "legacy_without_loader"
    try:
        config = legacy_loader()
    except Exception:
        config = None
    if not isinstance(config, dict) or not config:
        return None, False, "legacy_decrypt_failed"
    return config, True, ""


def migrate(config_path: str,
            normalize: Optional[Callable[[dict], dict]] = None,
            legacy_loader: Optional[Callable[[], dict]] = None) -> dict:
    """把明文 / 旧 Fernet 配置迁移为字段级 DPAPI 存储。

    Returns:
        {"status": MIGRATE_*, "detail": str, "from_fernet": bool}
    """
    config, from_fernet, reason = _read_config(config_path, legacy_loader)
    if config is None:
        status = MIGRATE_NOOP if reason in ("no_file", "empty_file") else MIGRATE_FAILED
        return {"status": status, "detail": reason, "from_fernet": False}

    if normalize is not None:
        try:
            config = normalize(config)
        except Exception as exc:  # 归一化失败不允许动磁盘
            return {"status": MIGRATE_FAILED,
                    "detail": f"normalize_failed:{exc}", "from_fernet": from_fernet}

    plains = {
        pid: bucket.get(PLAIN_FIELD)
        for pid, bucket in providers_of(config).items()
        if (bucket.get(PLAIN_FIELD) or "").strip()
    }
    top_plain = (config.get(PLAIN_FIELD) or "").strip()
    if top_plain:
        # 顶层明文键未能落到服务商桶（normalize 缺失或未识别）：拒绝迁移，
        # 绝不静默丢弃一把不可再生的密钥
        return {"status": MIGRATE_FAILED, "detail": "flat_key_unresolved",
                "from_fernet": from_fernet}
    if not plains:
        return {"status": MIGRATE_NOOP, "detail": "already_sealed",
                "from_fernet": from_fernet}

    if not encryption_available():
        return {"status": MIGRATE_UNSUPPORTED, "detail": "dpapi_unavailable",
                "from_fernet": from_fernet}

    sealed, errors = seal_config(config)
    if errors:
        return {"status": MIGRATE_FAILED, "detail": ";".join(errors),
                "from_fernet": from_fernet}

    # 先写临时文件并校验，全部通过才替换正式文件
    tmp_path = config_path + ".tmp"
    try:
        payload = json.dumps(sealed, ensure_ascii=False, indent=2).encode("utf-8")
        with open(tmp_path, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
    except (OSError, IOError, TypeError, ValueError) as exc:
        _safe_remove(tmp_path)
        return {"status": MIGRATE_FAILED, "detail": f"write_failed:{exc}",
                "from_fernet": from_fernet}

    verify_config, verify_reason = _verify_tmp(tmp_path, plains)
    if verify_config is None:
        _safe_remove(tmp_path)
        return {"status": MIGRATE_FAILED, "detail": f"verify_failed:{verify_reason}",
                "from_fernet": from_fernet}

    try:
        os.replace(tmp_path, config_path)
    except (OSError, IOError) as exc:
        _safe_remove(tmp_path)
        return {"status": MIGRATE_FAILED, "detail": f"replace_failed:{exc}",
                "from_fernet": from_fernet}

    return {"status": MIGRATE_MIGRATED, "detail": f"providers={len(plains)}",
            "from_fernet": from_fernet}


def _verify_tmp(tmp_path: str, plains: Dict[str, str]
                ) -> Tuple[Optional[dict], str]:
    """读回临时文件并逐桶解密比对，确保写盘内容真的可解。"""
    try:
        with open(tmp_path, "rb") as f:
            config = json.loads(f.read().decode("utf-8"))
    except (OSError, IOError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"read:{exc}"
    if not isinstance(config, dict):
        return None, "not_dict"
    providers = providers_of(config)
    for provider_id, expected in plains.items():
        blob = (providers.get(provider_id) or {}).get(KEY_FIELD) or ""
        if not blob:
            return None, f"missing_blob:{provider_id}"
        if decrypt_key(blob) != expected:
            return None, f"mismatch:{provider_id}"
        if (providers.get(provider_id) or {}).get(PLAIN_FIELD):
            return None, f"plaintext_left:{provider_id}"
    return config, ""


def _safe_remove(path: str):
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass
