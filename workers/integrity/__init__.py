"""EXE 文件完整性检查与差分修复。

公开入口为 IntegrityManager；scanner / cloud / repairer 仅依赖标准库，
可供主进程、后台线程和崩溃弹窗独立进程复用。
"""

from .scanner import (
    IntegrityError,
    load_local_manifest,
    manifest_fingerprint,
    scan_files,
    scan_orphans,
    scan_runtime,
)

__all__ = [
    "IntegrityError",
    "load_local_manifest",
    "manifest_fingerprint",
    "scan_files",
    "scan_orphans",
    "scan_runtime",
]
