"""Windows DPAPI 本机加密原语（CryptProtectData / CryptUnprotectData）。

Windows DPAPI:
  - 使用当前用户账户加密数据，绑定用户 SID 与本机 profile master key
  - 只有当前 Windows 用户可解密；文件复制到其他机器/其他账户后无效
  - 无需第三方依赖（ctypes 直调 crypt32）

非 Windows 平台一律返回 None，**绝不**降级成 base64 之类的伪加密：
调用方必须显式处理「本机加密不可用」，不得把明文当密文用。

监视钩子：function_watch / api_watch，只记录结果枚举，绝不记录明文或密文。
"""

import base64
import sys
from typing import Optional

# ── 监视钩子（与 api_encrypt_engine 同构：受调试监视开关控制）─────
try:
    from workers.diagnostics.debug_console.debug_monitor_manager import (
        DebugMonitorManager, MONITOR_TAGS
    )
    _TAG_FUNC = MONITOR_TAGS.get("function_watch", "FUNC")
    _TAG_API = MONITOR_TAGS.get("api_watch", "API")
except Exception:  # 诊断模块永远不能阻断密钥加解密
    DebugMonitorManager = None
    MONITOR_TAGS = {}
    _TAG_FUNC = "FUNC"
    _TAG_API = "API"


def _monitor(mtype: str, message: str):
    """仅在调试监视对应开关开启时落一条日志。

    绝不在默认路径写 stderr：本轮加解密会在每次读取 API 配置时触发，
    无条件输出会把日志文件刷满，得不偿失。
    """
    if DebugMonitorManager is None:
        return
    try:
        mgr = DebugMonitorManager.instance()
        if mgr is None or not mgr.is_monitor_enabled(mtype):
            return
        log_mgr = getattr(mgr, "_log_mgr", None)
        if log_mgr is None:
            return
        tag = _TAG_FUNC if mtype == "function_watch" else _TAG_API
        log_mgr.info(f"[{tag}] {message}")
    except Exception:
        pass


_IS_WINDOWS = sys.platform == "win32"

if _IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32

    # CRYPTPROTECT_UI_FORBIDDEN = 0x1 → 禁止任何 UI 提示（GUI 主线程不可被阻塞）
    CRYPTPROTECT_UI_FORBIDDEN = 0x1

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),   # pDataIn
        wintypes.LPCWSTR,            # szDataDescr
        ctypes.POINTER(DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,             # pvReserved
        ctypes.c_void_p,             # pPromptStruct
        wintypes.DWORD,              # dwFlags
        ctypes.POINTER(DATA_BLOB),   # pDataOut
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),   # pDataIn
        ctypes.POINTER(ctypes.c_void_p),  # ppszDataDescr
        ctypes.POINTER(DATA_BLOB),   # pOptionalEntropy
        ctypes.c_void_p,             # pvReserved
        ctypes.c_void_p,             # pPromptStruct
        wintypes.DWORD,              # dwFlags
        ctypes.POINTER(DATA_BLOB),   # pDataOut
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL

    def _make_blob(data: bytes):
        """构造 DATA_BLOB，同时返回需保持存活的缓冲区（防 GC 后指针悬空）。"""
        buf = ctypes.create_string_buffer(data, len(data))
        blob = DATA_BLOB()
        blob.cbData = len(data)
        blob.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))
        return blob, buf

    def _protect_bytes(data: bytes, entropy: bytes, description: str) -> Optional[bytes]:
        try:
            data_in, _keep_in = _make_blob(data)
            entropy_in = None
            _keep_entropy = None
            if entropy:
                entropy_in, _keep_entropy = _make_blob(entropy)
            data_out = DATA_BLOB()
            ok = _crypt32.CryptProtectData(
                ctypes.byref(data_in),
                description or None,
                ctypes.byref(entropy_in) if entropy_in is not None else None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(data_out),
            )
            if not ok:
                return None
            try:
                return ctypes.string_at(data_out.pbData, data_out.cbData)
            finally:
                _kernel32.LocalFree(data_out.pbData)
        except Exception:
            return None

    def _unprotect_bytes(data: bytes, entropy: bytes) -> Optional[bytes]:
        try:
            data_in, _keep_in = _make_blob(data)
            entropy_in = None
            _keep_entropy = None
            if entropy:
                entropy_in, _keep_entropy = _make_blob(entropy)
            data_out = DATA_BLOB()
            desc = ctypes.c_void_p()
            ok = _crypt32.CryptUnprotectData(
                ctypes.byref(data_in),
                ctypes.byref(desc),
                ctypes.byref(entropy_in) if entropy_in is not None else None,
                None,
                None,
                CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(data_out),
            )
            if not ok:
                return None
            try:
                return ctypes.string_at(data_out.pbData, data_out.cbData)
            finally:
                _kernel32.LocalFree(data_out.pbData)
        except Exception:
            return None


# ═════════════════════════════════════════════════════════════════════
#  公开 API
# ═════════════════════════════════════════════════════════════════════

def protect(plaintext: str, entropy: bytes = b"",
            description: str = "") -> Optional[str]:
    """加密字符串，返回 base64 密文；失败或平台不支持时返回 None。

    Args:
        plaintext: 待加密明文。空串直接返回 None（空密钥应删除字段而非加密空串）。
        entropy: 可选的用途隔离盐（调用方固定常量，防止不同用途的 blob 混用）。
        description: DPAPI 描述串，仅便于人工排查，不参与解密。
    """
    if not plaintext:
        return None
    if not _IS_WINDOWS:
        _monitor("api_watch", "dpapi: protect → UNAVAILABLE(platform)")
        return None
    _monitor("function_watch", "dpapi: protect")
    raw = plaintext.encode("utf-8")
    out = _protect_bytes(raw, entropy, description)
    if out is None:
        _monitor("api_watch", "dpapi: protect → FAILED")
        return None
    _monitor("api_watch", "dpapi: protect → ok")
    return base64.b64encode(out).decode("ascii")


def unprotect(b64_ciphertext: str, entropy: bytes = b"") -> Optional[str]:
    """解密 base64 密文，返回明文字符串；失败或平台不支持时返回 None。"""
    if not b64_ciphertext:
        return None
    if not _IS_WINDOWS:
        _monitor("api_watch", "dpapi: unprotect → UNAVAILABLE(platform)")
        return None
    _monitor("function_watch", "dpapi: unprotect")
    try:
        raw = base64.b64decode(b64_ciphertext.encode("ascii"), validate=False)
    except Exception:
        _monitor("api_watch", "dpapi: unprotect → FAILED(b64)")
        return None
    out = _unprotect_bytes(raw, entropy)
    if out is None:
        _monitor("api_watch", "dpapi: unprotect → FAILED(dpapi)")
        return None
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        _monitor("api_watch", "dpapi: unprotect → FAILED(utf8)")
        return None
    _monitor("api_watch", "dpapi: unprotect → ok")
    return text


def encrypt_secret(text: str) -> Optional[str]:
    """无用途盐的秘密加密（兼容历史 blob：远程仓库令牌 / .stardebate 口令）。"""
    return protect(text, description="StarDebate.secret")


def decrypt_secret(b64_ciphertext: str) -> Optional[str]:
    """无用途盐的秘密解密（可读历史无熵 blob）。"""
    return unprotect(b64_ciphertext)


_probe_result: Optional[bool] = None


def is_available() -> bool:
    """本机 DPAPI 是否真正可用（首次调用做一次加解密往返自检）。"""
    global _probe_result
    if _probe_result is not None:
        return _probe_result
    if not _IS_WINDOWS:
        _probe_result = False
        return False
    blob = protect("stardebate-probe", entropy=b"StarDebate.probe.v1",
                   description="StarDebate.probe")
    _probe_result = bool(blob) and (
        unprotect(blob, entropy=b"StarDebate.probe.v1") == "stardebate-probe"
    )
    _monitor("api_watch",
             f"dpapi: availability probe → {'ok' if _probe_result else 'FAILED'}")
    return _probe_result
