"""tools 脚本运行入口 —— 供源码版与 EXE 版共用。

调试台通过 ``StarDebate.py --run-tool <脚本> <参数...>`` 启动本入口，
在创建 QApplication / LogService 之前接管进程：

1. 把 sys.stdout / sys.stderr 重定向到调试台指定的临时文件
   （EXE 版 console=False，标准输出句柄不可靠，文件是唯一稳定通道）；
2. 修正 sys.argv 与 sys.path，让 ``tools/*.py`` 像直接运行时一样工作；
3. 用 runpy 执行脚本，把 SystemExit 的退出码原样返回。

本模块只依赖标准库，必须在任何 Qt / 项目业务模块导入之前使用。
"""

import os
import runpy
import sys


def _open_stream(env_key: str, fallback):
    """按环境变量打开输出文件；失败时保留原流。"""
    path = os.environ.get(env_key, "")
    if not path:
        return fallback
    try:
        return open(path, "w", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return fallback


def run_tool_cli(argv) -> int:
    """执行 ``tools`` 目录下的脚本并返回退出码。

    Args:
        argv: 完整命令行参数列表（含 ``--run-tool``）。

    Returns:
        进程退出码；参数缺失时返回 2。
    """
    try:
        idx = argv.index("--run-tool")
    except ValueError:
        return 0

    if idx + 1 >= len(argv):
        sys.stderr.write("[tool] 缺少脚本路径\n")
        return 2

    script = os.path.abspath(argv[idx + 1])
    script_args = list(argv[idx + 2:])

    # ── 输出重定向（必须在脚本执行前完成）──
    sys.stdout = _open_stream("STARDEBATE_TOOL_OUT", sys.stdout)
    sys.stderr = _open_stream("STARDEBATE_TOOL_ERR", sys.stderr)
    # EXE 版 console=False 时原流可能是 None，兜底到空设备避免 write 崩溃
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    if not os.path.isfile(script):
        sys.stderr.write(f"[tool] 脚本不存在: {script}\n")
        return 2

    # tools/<分类>/xxx.py → 项目根 / 安装目录。
    # 不写死上溯层数（tools 已按用途分 build/migration/preview/verify/theme 子目录），
    # 向上找到含 components/ 的目录作为根；找不到时退回脚本上两级。
    root = os.path.dirname(os.path.dirname(script))
    probe = os.path.dirname(script)
    while probe != os.path.dirname(probe):
        if os.path.isdir(os.path.join(probe, "components")):
            root = probe
            break
        probe = os.path.dirname(probe)
    for path in (root, os.path.join(root, "components")):
        if os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)

    sys.argv = [script] + script_args

    try:
        runpy.run_path(script, run_name="__main__")
        code = 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass

    return code
