"""可观测性自检工具 — 列出未命名 Worker、最近失败操作与异常 API 目标。

用法：
    python tools/verify/trace_self_check.py
    python tools/verify/trace_self_check.py --json
    python tools/verify/trace_self_check.py --strict   # 存在问题返回退出码 1
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)


def main():
    from workers.diagnostics.ops_trace import (
        build_self_check_report,
        format_self_check_report,
    )
    report = build_self_check_report()
    strict = "--strict" in sys.argv
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=== 可观测性自检 ===")
        print(format_self_check_report(report))
    if strict and (
        report.get("unnamed_workers")
        or report.get("failed_operations")
        or report.get("failed_api_targets")
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
