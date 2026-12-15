"""统一日志脱敏层 — 所有日志出口的隐私过滤。

规则（本地日志同样脱敏，无原始明文模式）：
  1. 密钥/令牌（sk-... / Bearer ... / api_key=... / 长 Base64 / JWT）→ ***
  2. 应用根目录 → <APP>/相对路径
  3. 其他绝对路径（用户目录、项目目录、文档、.py 源码等）→ <project:目录名或文件名>
  4. 用户主目录单独出现（C:\\Users\\name / /home/name）→ %USERPROFILE%
  5. 相对路径、API 端点（/v1/chat/completions）保持原样，避免破坏接口标识

设计原则：
  - 纯函数、无 Qt 依赖、幂等（已脱敏文本再处理结果不变）
  - 快速预检，避免对普通中文日志做多余正则扫描
"""

from __future__ import annotations

import os
import re
from typing import Any, Optional

# ── 预编译正则 ────────────────────────────────────────────

# 密钥/令牌类
_RE_SECRET_PREFIX = re.compile(r"\b(?:sk|rk|pk|ghp|gho|github_pat)-[A-Za-z0-9_\-]{6,}")
_RE_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{6,}")
_RE_KEYVAL = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password|passwd|authorization)"
    r"\s*([:=：])\s*[\"']?(?!Bearer\b)([^\s\"',;)}\]]{4,})"
)
_RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}")
_RE_LONG_B64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{64,}={0,2}(?![A-Za-z0-9+/])")

# 预检关键字（只有命中才跑密钥正则）
_SECRET_HINT = re.compile(
    r"(?i)(sk-|rk-|pk-|ghp-|github_pat-|bearer\s|api[_-]?key|token|secret|password|passwd|authorization|eyJ)"
)

# Windows 绝对路径（含盘符）：匹配到路径分隔符/空白/引号为止
_RE_WIN_ABS = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]+(?:[^\s\"'<>|:*?\\/\r\n]+[\\/]+)*"
    r"[^\s\"'<>|:*?\\/\r\n]+"
)
# POSIX 用户目录绝对路径（只匹配明确的用户目录，避免误伤 /v1/chat 等端点）
_RE_POSIX_USER = re.compile(
    r"(?<![\w:/])/(?:home|Users|private/var|var/folders)/[^\s\"'<>|,*?\r\n]+"
)

_APP_ROOT_CACHE: Optional[str] = None
_APP_ROOT_READY = False


def _get_app_root() -> str:
    """懒加载应用根目录（避免导入期依赖 Qt 或循环导入）。"""
    global _APP_ROOT_CACHE, _APP_ROOT_READY
    if _APP_ROOT_READY:
        return _APP_ROOT_CACHE or ""
    _APP_ROOT_READY = True
    try:
        from components.resources.res_path import get_resource_root
        root = get_resource_root()
        _APP_ROOT_CACHE = os.path.abspath(root) if root else ""
    except Exception:
        _APP_ROOT_CACHE = ""
    return _APP_ROOT_CACHE or ""


def reset_app_root_cache():
    """测试用：清除缓存的根目录。"""
    global _APP_ROOT_CACHE, _APP_ROOT_READY
    _APP_ROOT_CACHE = None
    _APP_ROOT_READY = False


# ── 路径处理 ──────────────────────────────────────────────

def _basename(path: str) -> str:
    p = path.rstrip("\\/")
    if not p:
        return ""
    return re.split(r"[\\/]", p)[-1] or p


def sanitize_path(path: str, project_root: Optional[str] = None) -> str:
    """将绝对路径替换为隐私安全占位符。

    - 应用根目录下 → <APP>/相对路径
    - 用户主目录本身 → %USERPROFILE%
    - 其他绝对路径 → <project:最后一级目录/文件名>
    """
    if not path:
        return path
    raw = str(path).strip().strip('"').strip("'")
    if not raw:
        return raw

    root = project_root or _get_app_root()
    if root:
        root_norm = root.replace("\\", "/").rstrip("/")
        raw_norm = raw.replace("\\", "/")
        if raw_norm.lower() == root_norm.lower():
            return "<APP>"
        if raw_norm.lower().startswith(root_norm.lower() + "/"):
            rel = raw_norm[len(root_norm) + 1:]
            return f"<APP>/{rel}"

    # 用户主目录（本身）或其余绝对路径
    norm = raw.replace("\\", "/")
    if re.fullmatch(r"[A-Za-z]:/Users/[^/]+/?", norm) or re.fullmatch(
        r"/(?:home|Users)/[^/]+/?", norm
    ):
        return "%USERPROFILE%"
    if (len(norm) > 2 and norm[1] == ":") or norm.startswith("/"):
        base = _basename(norm)
        return f"<project:{base}>" if base else "<project>"
    return raw


# ── 文本脱敏 ──────────────────────────────────────────────

def _sanitize_secrets(text: str) -> str:
    if not _SECRET_HINT.search(text):
        return text
    text = _RE_SECRET_PREFIX.sub("sk-***", text)
    text = _RE_JWT.sub("***", text)
    text = _RE_BEARER.sub("Bearer ***", text)
    text = _RE_KEYVAL.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    if len(text) >= 64:
        text = _RE_LONG_B64.sub("***", text)
    return text


def _replace_abs_path(match: re.Match, root_norm: str) -> str:
    raw = match.group(0)
    norm = raw.replace("\\", "/")
    if root_norm:
        low = norm.lower()
        if low == root_norm.lower():
            return "<APP>"
        if low.startswith(root_norm.lower() + "/"):
            return "<APP>/" + norm[len(root_norm) + 1:]
    if re.fullmatch(r"[A-Za-z]:/Users/[^/]+", norm) or re.fullmatch(
        r"/(?:home|Users)/[^/]+", norm
    ):
        return "%USERPROFILE%"
    base = _basename(norm)
    return f"<project:{base}>" if base else "<project>"


def sanitize_text(text: Any, project_root: Optional[str] = None) -> str:
    """对任意文本执行统一脱敏（幂等）。"""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return s
    s = _sanitize_secrets(s)

    if "\\" in s or ":/" in s or "/" in s:
        root = project_root or _get_app_root()
        root_norm = root.replace("\\", "/").rstrip("/") if root else ""
        if root_norm:
            # 根目录可能以反斜杠或正斜杠出现，先做大小写不敏感替换
            pattern = re.compile(
                re.escape(root_norm).replace("/", r"[\\/]"), re.IGNORECASE
            )
            s = pattern.sub("<APP>", s)
        if "\\" in s or ":/" in s:
            s = _RE_WIN_ABS.sub(lambda m: _replace_abs_path(m, root_norm), s)
        if "/" in s:
            s = _RE_POSIX_USER.sub(lambda m: _replace_abs_path(m, root_norm), s)
    return s


def sanitize_traceback(tb_text: str, project_root: Optional[str] = None) -> str:
    """脱敏 traceback：保留文件名+行号+函数名，去掉目录前缀。"""
    if not tb_text:
        return ""
    lines = []
    file_re = re.compile(r'File\s+"([^"]+)"\s*,\s*line\s+(\d+)')

    def _repl(m: re.Match) -> str:
        return f'File "{_basename(m.group(1))}", line {m.group(2)}'

    for line in str(tb_text).splitlines():
        line = file_re.sub(_repl, line)
        lines.append(sanitize_text(line, project_root))
    return "\n".join(lines)


# ── 结构化数据脱敏 ────────────────────────────────────────

def sanitize_obj(obj: Any, project_root: Optional[str] = None, _depth: int = 0) -> Any:
    """递归脱敏 dict/list/tuple 中的字符串；非字符串原样返回。"""
    if _depth > 6:
        return obj
    if isinstance(obj, str):
        return sanitize_text(obj, project_root)
    if isinstance(obj, dict):
        return {
            sanitize_text(k, project_root) if isinstance(k, str) else k:
            sanitize_obj(v, project_root, _depth + 1)
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        seq = [sanitize_obj(v, project_root, _depth + 1) for v in obj]
        return type(obj)(seq) if isinstance(obj, list) else tuple(seq)
    return obj
