"""旧版 API 配置加密（Fernet）— 仅保留**读取**能力。

v6.8.0-beta.6 起 API Key 改为字段级 DPAPI 存储（workers/platform/secure_store/）。
本模块只负责一件事：把历史遗留的 Fernet 全文件密文读成明文，供一次性迁移。

  - load_legacy_fernet() 读取并解密旧密文（明文 JSON 也原样返回）
  - delete_key_file()    迁移校验通过后删除 .api_key_store
  - 写入能力已移除：任何新配置必须走 api_key_vault，避免明文复活
"""

import os
import json

from cryptography.fernet import Fernet, InvalidToken

# ── 监视钩子 ──────────────────────────────────────────────────────────
try:
    from workers.diagnostics.debug_console.debug_monitor_manager import (
        DebugMonitorManager, MONITOR_TAGS
    )
    _TAG_FUNC = MONITOR_TAGS.get("function_watch", "FUNC")
    _TAG_API = MONITOR_TAGS.get("api_watch", "API")
    _TAG_VAR = MONITOR_TAGS.get("variable_watch", "VAR")
except Exception:
    DebugMonitorManager = None
    MONITOR_TAGS = {}
    _TAG_FUNC = "FUNC"
    _TAG_API = "API"
    _TAG_VAR = "VAR"


def _get_monitor():
    """惰性获取 DebugMonitorManager 单例。"""
    if DebugMonitorManager is None:
        return None
    try:
        mgr = DebugMonitorManager.instance()
        return mgr
    except Exception:
        return None


def _emit_func(func_name: str, detail: str = ""):
    """发射 function_watch 监视日志。"""
    mgr = _get_monitor()
    if mgr and mgr.is_monitor_enabled("function_watch"):
        try:
            log_mgr = getattr(mgr, "_log_mgr", None)
            if log_mgr:
                msg = f"{func_name}()" + (f" → {detail}" if detail else "")
                log_mgr.info(f"[{_TAG_FUNC}] {msg}")
        except Exception:
            pass


def _emit_api(detail: str):
    """发射 api_watch 监视日志。"""
    mgr = _get_monitor()
    if mgr and mgr.is_monitor_enabled("api_watch"):
        try:
            log_mgr = getattr(mgr, "_log_mgr", None)
            if log_mgr:
                log_mgr.info(f"[{_TAG_API}] APIEncrypt: {detail}")
        except Exception:
            pass


def _emit_var(var_name: str, value_desc: str):
    """发射 variable_watch 监视日志。"""
    mgr = _get_monitor()
    if mgr and mgr.is_monitor_enabled("variable_watch"):
        try:
            log_mgr = getattr(mgr, "_log_mgr", None)
            if log_mgr:
                log_mgr.info(f"[{_TAG_VAR}] APIEncrypt.{var_name} = {value_desc}")
        except Exception:
            pass


class APIEncryptEngine:
    """旧版 API 配置密文读取器。

    使用方式（仅限一次性迁移）:
        engine = APIEncryptEngine(config_dir="e:/StarDebate/config")

        # 读取并解密旧密文（明文 JSON 也原样返回）
        config = engine.load_legacy_fernet()  # -> {"api_key": "sk-xxx", ...}

        # 迁移校验通过后清理密钥文件
        engine.delete_key_file()

    新配置一律走 workers/platform/secure_store/api_key_vault.py。
    """

    # ── 文件名常量 ───────────────────────────────────────────────────
    KEY_FILENAME = ".api_key_store"      # 密钥文件（无扩展名）
    CONFIG_FILENAME = "api_config.json"  # 配置文件

    def __init__(self, config_dir: str):
        """初始化引擎。

        Args:
            config_dir: config 目录的绝对路径
        """
        self._config_dir = config_dir
        self._key_path = os.path.join(config_dir, self.KEY_FILENAME)
        self._config_path = os.path.join(config_dir, self.CONFIG_FILENAME)
        self._cipher: Fernet | None = None  # 延迟加载
        _emit_func("__init__", f"config_dir={config_dir}")
        _emit_var("_config_dir", config_dir)

    # ═════════════════════════════════════════════════════════════
    #  密钥管理
    # ═════════════════════════════════════════════════════════════

    def _ensure_key(self) -> Fernet | None:
        """确保密钥存在并返回 Fernet 实例。

        首次调用时:
          如果 .api_key_store 已存在 → 读取并初始化 Fernet
          如果 .api_key_store 不存在 → 自动生成新密钥并存入
        """
        _emit_func("_ensure_key", "entry")
        if self._cipher is not None:
            _emit_func("_ensure_key", "cipher cached")
            return self._cipher

        # ── 已有密钥文件 → 直接读取 ──
        if os.path.isfile(self._key_path):
            try:
                with open(self._key_path, "rb") as f:
                    key = f.read()
                self._cipher = Fernet(key)
                _emit_func("_ensure_key", "loaded existing key")
                _emit_var("_cipher", "Fernet(loaded)")
                return self._cipher
            except Exception:
                _emit_api("key_load_failed")
                return None

        # ── 密钥不存在 → 自动生成 ──
        try:
            key = Fernet.generate_key()
            with open(self._key_path, "wb") as f:
                f.write(key)

            # Windows: 隐藏密钥文件（FILE_ATTRIBUTE_HIDDEN = 2）
            if os.name == "nt":
                try:
                    import ctypes
                    ctypes.windll.kernel32.SetFileAttributesW(
                        self._key_path, 2
                    )
                except Exception:
                    pass

            self._cipher = Fernet(key)
            _emit_func("_ensure_key", "generated new key")
            _emit_api("key_generated")
            _emit_var("_cipher", "Fernet(new)")
            return self._cipher
        except (OSError, IOError, Exception):
            _emit_api("key_generate_failed")
            return None

    # ═════════════════════════════════════════════════════════════
    #  解密读取
    # ═════════════════════════════════════════════════════════════

    def load_legacy_fernet(self) -> dict:
        """读取 api_config.json，兼容旧 Fernet 密文与明文 JSON。

        逻辑:
          1. 文件不存在 → 返回默认值
          2. 尝试 JSON 解析 → 成功则直接返回（明文旧文件，向后兼容）
          3. JSON 解析失败 → 尝试 Fernet 解密 → 返回解密结果
          4. 解密失败 → 返回默认值

        Returns:
            dict: API 配置字典，失败时返回默认值
        """
        _emit_func("load_legacy_fernet", "entry")
        defaults = {
            "api_url": "",
            "api_key": "",
            "model": "deepseek-v4-flash",
        }

        if not os.path.isfile(self._config_path):
            _emit_func("load_legacy_fernet", "file not found → defaults")
            return defaults

        try:
            with open(self._config_path, "rb") as f:
                raw = f.read()

            if not raw:
                _emit_func("load_legacy_fernet", "empty file → defaults")
                return defaults

            # ── 尝试 JSON 解析（未加密的旧文件）──
            try:
                config = json.loads(raw.decode("utf-8"))
                if isinstance(config, dict):
                    _emit_func("load_legacy_fernet", "plaintext JSON (legacy)")
                    _emit_var("api_config_format", "plaintext")
                    return config
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass

            # ── 非 JSON 文件 → Fernet 解密 ──
            cipher = self._ensure_key()
            if cipher is None:
                _emit_func("load_legacy_fernet", "no cipher available → defaults")
                return defaults

            try:
                decrypted = cipher.decrypt(raw)
                config = json.loads(decrypted.decode("utf-8"))
                _emit_func("load_legacy_fernet", "decrypted Fernet")
                _emit_api("config_decrypted")
                _emit_var("api_config_format", "encrypted_fernet")
                return config if isinstance(config, dict) else defaults
            except InvalidToken:
                _emit_func("load_legacy_fernet", "InvalidToken → defaults")
                _emit_api("decrypt_failed_invalid_token")
                return defaults

        except (OSError, IOError):
            _emit_func("load_legacy_fernet", "IO error → defaults")
            return defaults

    # ═════════════════════════════════════════════════════════════
    #  状态查询
    # ═════════════════════════════════════════════════════════════

    @property
    def is_encrypted_file(self) -> bool:
        """检查当前磁盘上的配置文件是否为加密状态。"""
        _emit_func("is_encrypted_file", "entry")
        if not os.path.isfile(self._config_path):
            return False
        try:
            with open(self._config_path, "rb") as f:
                raw = f.read()
            if not raw:
                return False
            try:
                json.loads(raw.decode("utf-8"))
                return False  # 合法 JSON → 未加密
            except (json.JSONDecodeError, UnicodeDecodeError):
                return True   # 非 JSON → 已加密
        except (OSError, IOError):
            return False

    @property
    def has_key_file(self) -> bool:
        """检查密钥文件 .api_key_store 是否存在。"""
        return os.path.isfile(self._key_path)

    def delete_key_file(self) -> bool:
        """删除旧密钥文件 .api_key_store。

        只允许在「旧密文已成功迁移为字段级 DPAPI」之后调用；
        迁移失败时必须保留，供后续人工恢复。
        """
        _emit_func("delete_key_file", "entry")
        if not os.path.isfile(self._key_path):
            return False
        try:
            os.remove(self._key_path)
            _emit_api("legacy_key_file_deleted")
            return True
        except OSError:
            _emit_api("legacy_key_file_delete_failed")
            return False
