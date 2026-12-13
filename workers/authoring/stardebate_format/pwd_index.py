"""`.stardebate` 文件索引与口令管理（口令经 Windows DPAPI 保护）。

索引文件: config/stardebate_index.json
  files[].pwd_blob 存 DPAPI 密文，明文口令绝不落盘。

DPAPI 原语在 workers/platform/secure_store/dpapi.py（platform 底座），
本模块只承载 .stardebate 业务侧的索引语义。
"""

import json
import os
import time
from typing import Optional

from workers.platform.app_config.config_paths import get_config_path
from workers.platform.secure_store.dpapi import (
    decrypt_secret,
    encrypt_secret,
)

# ── 监视钩子 ──────────────────────────────────────────────────────
_MONITOR_TAGS = {
    'variable_watch': 'VAR',
    'function_watch': 'FUNC',
    'api_watch': 'API',
}


def _monitor(mtype: str, message: str):
    import sys as _sys
    from datetime import datetime
    tag = _MONITOR_TAGS.get(mtype, 'MON')
    now = datetime.now()
    ts = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
    try:
        _sys.stderr.write(f"[{ts}] [INFO] [{tag}] {message}\n")
        _sys.stderr.flush()
    except Exception:
        pass


# ═════════════════════════════════════════════════════════════════════
#  口令加解密（委托 platform DPAPI）
# ═════════════════════════════════════════════════════════════════════

def encrypt_password(password: str) -> Optional[str]:
    """加密口令，返回 base64 密文字符串；DPAPI 不可用时返回 None。"""
    _monitor('function_watch', 'pwd_index: encrypt_password')
    result = encrypt_secret(password)
    _monitor('api_watch', f'pwd_index: encrypt_password → {"ok" if result else "FAILED"}')
    return result


def decrypt_password(b64_ciphertext: str) -> Optional[str]:
    """解密口令，返回明文；失败返回 None。"""
    _monitor('function_watch', 'pwd_index: decrypt_password')
    result = decrypt_secret(b64_ciphertext)
    _monitor('api_watch', f'pwd_index: decrypt_password → {"ok" if result else "FAILED"}')
    return result


# ═════════════════════════════════════════════════════════════════════
#  索引文件管理（config/stardebate_index.json）
# ═════════════════════════════════════════════════════════════════════

def _get_index_path(project_root: str = None) -> str:
    """获取 stardebate_index.json 的路径。"""
    if project_root is None:
        return get_config_path("config/stardebate_index.json")
    return os.path.join(project_root, "config", "stardebate_index.json")


def load_index() -> dict:
    """加载 stardebate 文件索引。"""
    _monitor('function_watch', 'pwd_index: load_index')
    path = _get_index_path()
    if not os.path.exists(path):
        _monitor('variable_watch', 'pwd_index: load_index → index file not found')
        return {"files": []}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        count = len(data.get("files", []))
        _monitor('variable_watch', f'pwd_index: load_index → {count} files loaded')
        return data
    except Exception:
        _monitor('api_watch', 'pwd_index: load_index → parse error, returning empty')
        return {"files": []}


def save_index(index_data: dict):
    """保存 stardebate 文件索引。"""
    count = len(index_data.get("files", []))
    _monitor('variable_watch', f'pwd_index: save_index → {count} files')
    path = _get_index_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(index_data, f, ensure_ascii=False, indent=2)


def add_file_to_index(file_path: str, file_uuid: str, password: Optional[str] = None) -> bool:
    """将 .stardebate 文件信息添加到索引。"""
    _monitor('function_watch', f'pwd_index: add_file_to_index → {os.path.basename(file_path)}')
    index = load_index()

    existing = next((f for f in index.get("files", []) if f.get("path") == file_path), None)
    if existing:
        if password is not None:
            enc = encrypt_password(password)
            if enc is None:
                _monitor('api_watch', 'pwd_index: add_file_to_index → encrypt failed')
                return False
            existing["pwd_blob"] = enc
            existing["has_password"] = True
        else:
            existing["pwd_blob"] = ""
            existing["has_password"] = False
        existing["updated_at"] = int(time.time())
    else:
        entry = {
            "path": file_path,
            "uuid": file_uuid,
            "has_password": password is not None,
            "pwd_blob": "",
            "added_at": int(time.time()),
            "updated_at": int(time.time()),
        }
        if password is not None:
            enc = encrypt_password(password)
            if enc is None:
                _monitor('api_watch', 'pwd_index: add_file_to_index → encrypt failed')
                return False
            entry["pwd_blob"] = enc
        index.setdefault("files", []).append(entry)
        _monitor('variable_watch', f'pwd_index: add_file_to_index → new entry, total={len(index["files"])}')

    save_index(index)
    return True


def remove_file_from_index(file_path: str):
    """从索引中移除文件。"""
    _monitor('function_watch', f'pwd_index: remove_file_from_index → {os.path.basename(file_path)}')
    index = load_index()
    old_count = len(index.get("files", []))
    index["files"] = [f for f in index.get("files", []) if f.get("path") != file_path]
    _monitor('variable_watch', f'pwd_index: remove_file_from_index → {old_count}→{len(index["files"])} files')
    save_index(index)


def get_password_for_file(file_path: str) -> Optional[str]:
    """获取文件的解密密码。"""
    _monitor('function_watch', f'pwd_index: get_password_for_file → {os.path.basename(file_path)}')
    index = load_index()
    entry = next((f for f in index.get("files", []) if f.get("path") == file_path), None)
    if entry is None:
        return None
    if not entry.get("has_password", False):
        _monitor('variable_watch', 'pwd_index: get_password_for_file → no password set')
        return None
    pwd_blob = entry.get("pwd_blob", "")
    if not pwd_blob:
        return None
    result = decrypt_password(pwd_blob)
    _monitor('api_watch', f'pwd_index: get_password_for_file → {"ok" if result else "decrypt FAILED"}')
    return result


def update_password_for_file(file_path: str, new_password: Optional[str]) -> bool:
    """更新文件的密码（或移除密码）。"""
    _monitor('function_watch', f'pwd_index: update_password_for_file → {os.path.basename(file_path)}')
    index = load_index()
    entry = next((f for f in index.get("files", []) if f.get("path") == file_path), None)
    if entry is None:
        _monitor('api_watch', 'pwd_index: update_password_for_file → entry not found')
        return False

    if new_password is not None:
        enc = encrypt_password(new_password)
        if enc is None:
            _monitor('api_watch', 'pwd_index: update_password_for_file → encrypt failed')
            return False
        entry["pwd_blob"] = enc
        entry["has_password"] = True
        _monitor('variable_watch', 'pwd_index: update_password_for_file → password updated')
    else:
        entry["pwd_blob"] = ""
        entry["has_password"] = False
        _monitor('variable_watch', 'pwd_index: update_password_for_file → password removed')
    entry["updated_at"] = int(time.time())
    save_index(index)
    return True
