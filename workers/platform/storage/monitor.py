"""存储模块的监视钩子。

与 ``workers.platform.secure_store.dpapi`` / ``stardebate_editor_manager`` 的既有做法一致：
直接写 stderr，由启动时安装的 ``StderrToLogRedirector`` 落盘，
因此不依赖 LogService / DebugMonitorManager 的内部实现。
"""

from __future__ import annotations

import sys
from datetime import datetime

_TAGS = {
    "variable_watch": "VAR",
    "function_watch": "FUNC",
    "api_watch": "API",
}


def monitor(event: str, detail: str = "") -> None:
    """记录一条存储模块监视日志（不抛出异常）。"""
    tag = _TAGS.get(event, "MON")
    now = datetime.now()
    stamp = now.strftime("%H:%M:%S") + f".{now.microsecond // 1000:03d}"
    try:
        sys.stderr.write(f"[{stamp}] [INFO] [{tag}] {detail}\n")
        sys.stderr.flush()
    except Exception:
        pass
