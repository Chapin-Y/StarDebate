"""崩溃弹窗诊断数据与主题配色（纯 Python，无 Qt 依赖）。

崩溃弹窗运行在独立子进程，主进程的日志队列不可用，因此这里直接从落盘文件取数：
  - 日志尾部的「主进程异常退出 / 崩溃自动分析」块（由 star_debate_log.py 写入）
  - docs/log/native.db 的最后一条底层事件（仅在分析块缺失时兜底）
  - 当前主题 theme.json（读取/解析失败则整体使用 notion_light 硬编码兜底）

所有对外函数都不抛异常：诊断路径自身失败时只能降级，不允许再制造一次崩溃。
"""

import json
import os
import re
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional, Tuple


# notion_light/theme.json 中弹窗用到的色键；主题 JSON 任何异常时整体回退到这套值。
FALLBACK_LIGHT_COLORS: Dict[str, str] = {
    "base": "#FFFFFF",
    "surface": "#F7F7F5",
    "overlay": "#EDEDEB",
    "text": "#37352F",
    "subtext": "#9B9A97",
    "muted": "#C0BFBF",
    "accent_blue": "#2E6DDE",
    "accent_blue_hover": "#1A5BC0",
    "accent_green": "#2EA043",
    "accent_red": "#E74C3C",
    "border": "#E0E0E0",
    "divider": "#EDEDEB",
    "hover": "#EFEFEF",
    "white": "#FFFFFF",
}

_PLACEHOLDER_RE = re.compile(r"@(\w+)@")
_LOG_PREFIX_RE = re.compile(r"^\[[^\]]+\]\s*\[[^\]]+\]\s*")
_FILENAME_TIME_RE = re.compile(r"debug_(\d{8})_(\d{6})")
_EXIT_TIME_RE = re.compile(r"退出时间:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})")
_ERROR_DIST_RE = re.compile(r"错误类型分布:\s*(.+)")
_NATIVE_DIST_RE = re.compile(r"底层事件分布:\s*(.+)")
_COUNT_RE = re.compile(r"(ERROR|WARN):\s*(\d+)\s*条")
_UNCAUGHT_RE = re.compile(
    r"\[UNCAUGHT\]\s+([A-Za-z_][\w.]*?(?:Error|Exception))"
)
_ANALYSIS_MARK = "崩溃自动分析"

_GENERIC_SUGGESTIONS = [
    "查看日志尾部的崩溃快照与自动分析，定位最早出现的错误",
    "若 Qt 错误频繁，检查控件生命周期、布局冲突与 setParent 调用",
    "如反复出现，检查最近启用的插件/扩展包与 API 配置",
]


def load_theme_colors(project_root: str) -> Tuple[Dict[str, str], bool]:
    """读取当前主题色；返回 (颜色字典, 是否使用浅色兜底)。

    只要 config.json / theme.json 任一环节读失败、解析失败或缺少必需色键，
    就整体回退到 notion_light 的硬编码值（用户确认的口径）。
    """
    try:
        config_path = os.path.join(project_root, "config", "config.json")
        if not os.path.isfile(config_path):
            from workers.platform.app_config.config_paths import get_config_path
            config_path = get_config_path("config/config.json")

        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        theme_name = config.get("theme", "notion_light")

        theme_path = os.path.join(
            project_root, "style", "themes", str(theme_name), "theme.json"
        )
        with open(theme_path, "r", encoding="utf-8") as f:
            theme = json.load(f)

        colors = theme.get("colors")
        if not isinstance(colors, dict):
            raise ValueError("theme.json 缺少 colors")
        missing = set(FALLBACK_LIGHT_COLORS) - set(colors)
        if missing:
            raise ValueError(f"theme.json 缺少色键: {sorted(missing)}")
        if any(not isinstance(colors[k], str) or not colors[k] for k in FALLBACK_LIGHT_COLORS):
            raise ValueError("theme.json 色值格式无效")

        # 返回完整色表：弹窗模板还用到 selected_bg / badge_* 等扩展键，
        # 只返回兜底键会让 @key@ 残留，整份 QSS 被 Qt 丢弃。
        return dict(colors), False
    except Exception:
        return dict(FALLBACK_LIGHT_COLORS), True


def render_qss(template_path: str, colors: Dict[str, str]) -> str:
    """渲染 QSS 模板；缺失占位符用浅色兜底色值，绝不留下裸 @key@。"""
    try:
        with open(template_path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return ""

    def _replace(match):
        key = match.group(1)
        return colors.get(key, FALLBACK_LIGHT_COLORS.get(key, match.group(0)))

    return _PLACEHOLDER_RE.sub(_replace, text)


def _read_log_tail(log_path: str, max_bytes: int = 200000) -> str:
    if not log_path or not os.path.isfile(log_path):
        return ""
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _clean_log_line(line: str) -> str:
    return _LOG_PREFIX_RE.sub("", line).strip()


def parse_log_analysis(log_path: str) -> Dict[str, object]:
    """解析日志尾部的崩溃自动分析块。

    返回字典：ready / exit_time / error_dist / native_dist / counts / suggestions。
    ready 只表示「分析块已写入」，个别字段仍可能为空，由调用方降级展示。
    """
    result: Dict[str, object] = {
        "ready": False,
        "exit_time": "",
        "error_dist": "",
        "native_dist": "",
        "errors": 0,
        "warns": 0,
        "suggestions": [],
    }

    tail = _read_log_tail(log_path)
    if not tail:
        return result
    lines = tail.splitlines()

    analysis_idx = -1
    for idx in range(len(lines) - 1, -1, -1):
        if _ANALYSIS_MARK in lines[idx]:
            analysis_idx = idx
            break
    if analysis_idx < 0:
        return result

    result["ready"] = True
    analysis_lines = [ _clean_log_line(line) for line in lines[analysis_idx:] ]

    for line in lines:
        match = _EXIT_TIME_RE.search(line)
        if match:
            result["exit_time"] = match.group(1)
            break

    for line in analysis_lines:
        match = _ERROR_DIST_RE.search(line)
        if match and not result["error_dist"]:
            result["error_dist"] = match.group(1).strip()
        match = _NATIVE_DIST_RE.search(line)
        if match and not result["native_dist"]:
            result["native_dist"] = match.group(1).strip()
        for level, count in _COUNT_RE.findall(line):
            if level == "ERROR" and not result["errors"]:
                result["errors"] = int(count)
            elif level == "WARN" and not result["warns"]:
                result["warns"] = int(count)

    # 「─── 建议 ───」之后的 → 行才是建议；分析块里的其它箭头行不计入。
    suggestion_start = False
    for line in analysis_lines:
        if "建议" in line and "─" in line:
            suggestion_start = True
            continue
        if not suggestion_start:
            continue
        text = line.lstrip()
        if text.startswith("→"):
            text = text.lstrip("→").strip()
            if text:
                result["suggestions"].append(text)

    return result


def _native_event_status(project_root: str) -> str:
    """只读查 native.db 最后一条事件；失败一律返回「未记录」。"""
    db_path = os.path.join(project_root, "docs", "log", "native.db")
    if not os.path.isfile(db_path):
        return "未记录"
    try:
        conn = sqlite3.connect(db_path, timeout=1)
        try:
            row = conn.execute(
                "SELECT ts FROM native_events ORDER BY ts DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        if not row or row[0] is None:
            return "未记录"
        stamp = datetime.fromtimestamp(float(row[0])).strftime("%H:%M:%S")
        return f"已记录 · 最近事件 {stamp}"
    except Exception:
        return "未记录"


def _fallback_exception_type(tail: str) -> Tuple[str, str]:
    match = _UNCAUGHT_RE.search(tail)
    if match:
        return match.group(1), "来自日志 [UNCAUGHT] 记录"
    if "[uncaught]" in tail or "[UNCAUGHT]" in tail:
        return "主进程异常退出", "未捕获 Python 异常（可能为底层崩溃）"
    return "主进程异常退出", "未捕获 Python 异常"


def format_size(num_bytes: int) -> str:
    try:
        size = float(num_bytes)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return "—"


def log_file_info(log_path: str, crash_context: Optional[dict] = None) -> Dict[str, str]:
    """日志卡片数据：文件名、完整路径、大小、生成时间(HH:MM:SS)。"""
    context = crash_context if isinstance(crash_context, dict) else {}
    info = {
        "name": os.path.basename(log_path) if log_path else "（无日志文件）",
        "path": log_path or "日志文件路径不可用",
        "size": "—",
        "created_time": "",
    }

    size_bytes = context.get("log_size_bytes")
    if not isinstance(size_bytes, (int, float)):
        try:
            size_bytes = os.path.getsize(log_path) if log_path else 0
        except OSError:
            size_bytes = 0
    info["size"] = format_size(size_bytes)

    created_at = context.get("log_created_at")
    if isinstance(created_at, str) and created_at:
        info["created_time"] = created_at[-8:]
    else:
        match = _FILENAME_TIME_RE.search(info["name"])
        if match:
            info["created_time"] = f"{match.group(2)[:2]}:{match.group(2)[2:4]}:{match.group(2)[4:]}"
    return info


def build_diagnostics(log_path: str, project_root: str,
                      crash_context: Optional[dict] = None) -> Dict[str, object]:
    """汇总弹窗需要展示的诊断数据，供初次渲染与轮询复用。"""
    analysis = parse_log_analysis(log_path)
    info = log_file_info(log_path, crash_context)
    tail = _read_log_tail(log_path)

    if analysis["ready"]:
        exception_type = "主进程异常退出"
        exception_detail = analysis["error_dist"] or "未捕获 Python 异常"
        native_status = (
            "已记录 · 含崩溃前 10 秒快照"
            if analysis["native_dist"]
            else _native_event_status(project_root)
        )
        suggestions: List[str] = list(analysis["suggestions"] or [])
        exit_time = analysis["exit_time"]
    else:
        exception_type, exception_detail = _fallback_exception_type(tail)
        native_status = _native_event_status(project_root)
        suggestions = []
        exit_time = ""

    if not exit_time:
        try:
            modified = os.path.getmtime(log_path) if log_path else None
            exit_time = (
                datetime.fromtimestamp(modified).strftime("%Y-%m-%d %H:%M:%S")
                if modified else "—"
            )
        except OSError:
            exit_time = "—"

    return {
        "ready": bool(analysis["ready"]),
        "exception_type": exception_type,
        "exception_detail": exception_detail,
        "exit_time": exit_time,
        "native_status": native_status,
        "suggestions": suggestions[:3] or list(_GENERIC_SUGGESTIONS),
        "log": info,
    }
