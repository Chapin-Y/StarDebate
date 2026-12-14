"""PyQtWebEngine 安装器 — 回归测试 / 验证工具。

验证 workers/authoring/speech_editor/webengine_installer.py 的关键路径：
  1. 环境检查：PyQt5 版本、目标目录、可写性
  2. 缓存检查：data/runtime/webengine/site-packages 载荷完整性
  3. 选版逻辑：按主次版本选 PyPI 上可用最高版本（如 5.15.11 → 5.15.7）
  4. 镜像映射：官方直链 → 阿里云/清华/腾讯云前缀，失败回退顺序
  5. 差分安装：install_payload 复制载荷进 PyQt5 同目录 + 写 manifest
  6. 可用性：安装后 WebEngineInstaller.is_available() 返回 True
  7. 完整渲染：子进程 QWebEngineView + setHtml（带超时，防死锁）
  8. 卸载回滚：uninstall 按 manifest 删除载荷；被锁定时保留 manifest

重要：
  - 测试会修改主环境 PyQt5 目录（源码版）或 _MEIPASS（EXE 版），
    默认 --full 会在渲染子进程退出后立即卸载，恢复原状。
  - 渲染必须在子进程跑：① 避免 .pyd 被父进程锁定导致卸载失败；
    ② 超时可强杀，防止死锁拖住测试进程。

用法:
    python -X utf8 tools/test_webengine_install.py --check       # 只读检查（不修改环境）
    python -X utf8 tools/test_webengine_install.py --full        # 安装→渲染→卸载（可逆，推荐）
    python -X utf8 tools/test_webengine_install.py --install     # 安装并保留（重启后直接用）
    python -X utf8 tools/test_webengine_install.py --uninstall   # 卸载已安装载荷
    python -X utf8 tools/test_webengine_install.py --render-only # 仅渲染测试（需已安装）
    python -X utf8 tools/test_webengine_install.py --online      # 附带联网 PyPI 元数据验证

退出码: 0 = 全部通过, 1 = 有失败项
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from workers.authoring.speech_editor.webengine_installer import (
    WebEngineInstaller,
    MIRROR_PRESETS,
    PYPI_BINDINGS,
    PYPI_QT,
    _cache_site_packages,
    _configured_mirror,
    _manifest_path,
    _pyqt_target_dir,
    _runtime_dir,
    _to_mirror_url,
    install_payload,
    uninstall,
)

RENDER_TIMEOUT = 30  # 秒；超过即判定死锁


class CheckResult:
    def __init__(self):
        self.passed = []
        self.failed = []

    def ok(self, name: str, detail: str = ""):
        self.passed.append(name)
        print(f"  [OK]   {name}" + (f" — {detail}" if detail else ""), flush=True)

    def fail(self, name: str, detail: str = ""):
        self.failed.append(name)
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""), flush=True)

    def summary(self) -> bool:
        print(f"\n结果: {len(self.passed)} 通过 / {len(self.failed)} 失败", flush=True)
        if self.failed:
            print("失败项: " + ", ".join(self.failed), flush=True)
        return not self.failed


def check_environment(r: CheckResult):
    print("\n[1] 环境检查", flush=True)
    info = WebEngineInstaller.runtime_info()
    r.ok("运行时版本", f"PyQt {info['pyqt']} / Qt {info['qt']} / {info['platform']}")

    target = _pyqt_target_dir()
    if not target:
        r.fail("PyQt5 目标目录", "无法定位")
        return
    r.ok("PyQt5 目标目录", target)
    if os.path.isdir(target):
        if os.access(target, os.W_OK):
            r.ok("目标目录可写")
        else:
            r.fail("目标目录可写", "无写权限，差分安装会失败")
    else:
        r.fail("目标目录存在", target)

    rt = _runtime_dir()
    r.ok("缓存根目录", rt)


def check_cache(r: CheckResult):
    print("\n[2] 缓存检查", flush=True)
    if WebEngineInstaller._cache_ready():
        r.ok("缓存载荷完整", _cache_site_packages())
    else:
        r.fail("缓存载荷完整", f"缺少文件：{_cache_site_packages()}（需先完成一次下载安装）")


def check_version_pick(r: CheckResult, online: bool):
    print("\n[3] 选版逻辑", flush=True)
    if online:
        try:
            with urllib.request.urlopen(PYPI_BINDINGS, timeout=20) as resp:
                meta = json.loads(resp.read().decode("utf-8"))
            with urllib.request.urlopen(PYPI_QT, timeout=20) as resp:
                qt_meta = json.loads(resp.read().decode("utf-8"))
            pyqt_ver = WebEngineInstaller.runtime_info()["pyqt"]
            picked = WebEngineInstaller._pick_compatible_version(meta, pyqt_ver)
            wheel = WebEngineInstaller._pick_platform_wheel(meta, picked)
            r.ok("PyPI 选版", f"PyQt {pyqt_ver} → PyQtWebEngine {picked} → {wheel['filename'] if wheel else 'None'}")
            releases = qt_meta.get("releases", {})
            prefix = ".".join(picked.split(".")[:2]) + "."
            cands = [v for v in releases if v.startswith(prefix) and WebEngineInstaller._pick_platform_wheel(qt_meta, v)]
            qt_ver = max(cands, key=WebEngineInstaller._version_tuple) if cands else None
            qt_wheel = WebEngineInstaller._pick_platform_wheel(qt_meta, qt_ver) if qt_ver else None
            r.ok("Qt 运行库选版", f"{qt_ver} → {qt_wheel['filename'] if qt_wheel else 'None'}")
        except Exception as e:
            r.fail("PyPI 选版（联网）", str(e))
    else:
        r.ok("PyPI 选版", "跳过（加 --online 启用）")


def check_mirror(r: CheckResult):
    print("\n[4] 镜像映射", flush=True)
    mirror = _configured_mirror()
    r.ok("配置镜像源", mirror)
    url = "https://files.pythonhosted.org/packages/aa/bb/example.whl"
    for name, prefix in MIRROR_PRESETS.items():
        mapped = _to_mirror_url(url, prefix)
        expected = prefix + "/packages/aa/bb/example.whl" if name != "official" else url
        if mapped == expected:
            r.ok(f"映射 {name}", mapped.split("/")[2])
        else:
            r.fail(f"映射 {name}", f"期望 {expected}，实际 {mapped}")


def do_install(r: CheckResult) -> bool:
    print("\n[5] 差分安装", flush=True)
    if not WebEngineInstaller._cache_ready():
        r.fail("差分安装", "缓存不完整，跳过")
        return False
    t0 = time.perf_counter()
    ok, err = install_payload()
    elapsed = time.perf_counter() - t0
    if not ok:
        r.fail("差分安装", err)
        return False
    r.ok("差分安装", f"{elapsed:.2f}s")
    target = _pyqt_target_dir()
    pyd = os.path.join(target, "QtWebEngineWidgets.pyd")
    if os.path.isfile(pyd):
        r.ok("目标 pyd 存在", pyd)
    else:
        r.fail("目标 pyd 存在", pyd)
    if os.path.isfile(_manifest_path()):
        r.ok("manifest 已写入", _manifest_path())
    else:
        r.fail("manifest 已写入")
    return True


def check_available(r: CheckResult):
    print("\n[6] 可用性检测", flush=True)
    # 注意：is_available() 会真正 import QtWebEngineWidgets，
    # 若当前进程已加载则后续卸载会被 Windows 锁定。这里用子进程检查。
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from workers.authoring.speech_editor.webengine_installer import WebEngineInstaller; "
        "print('AVAILABLE', WebEngineInstaller.is_available())"
    ) % PROJECT_ROOT
    try:
        out = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code],
            capture_output=True, text=True, timeout=RENDER_TIMEOUT,
            encoding="utf-8", errors="replace",
        )
        if "AVAILABLE True" in out.stdout:
            r.ok("is_available() 返回 True")
        else:
            r.fail("is_available() 返回 True", f"stdout={out.stdout!r} stderr={out.stderr[-300:]!r}")
    except subprocess.TimeoutExpired:
        r.fail("is_available() 返回 True", "超时")
    except Exception as e:
        r.fail("is_available() 返回 True", str(e))


def render_child():
    """子进程：设置 AA_ShareOpenGLContexts → 创建 View → setHtml。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    from PyQt5.QtCore import Qt, QCoreApplication, QTimer
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    from PyQt5.QtWidgets import QApplication

    app = QApplication(sys.argv)
    QTimer.singleShot(RENDER_TIMEOUT * 1000, lambda: (print("TIMEOUT", flush=True), os._exit(2)))

    from workers.authoring.speech_editor.webengine_installer import bootstrap_installed
    bootstrap_installed()

    from PyQt5.QtWebEngineWidgets import QWebEngineView
    view = QWebEngineView()
    print("VIEW_OK", flush=True)
    view.setHtml(
        "<html><body style='background:#11111b;color:#fff'>"
        "<h1>一辩稿预览渲染测试</h1></body></html>"
    )
    print("SETHTML_OK", flush=True)
    print("RENDER_OK", flush=True)
    os._exit(0)


def check_render(r: CheckResult):
    print("\n[7] 完整渲染（子进程，超时 %ds）" % RENDER_TIMEOUT, flush=True)
    try:
        out = subprocess.run(
            [sys.executable, "-X", "utf8", os.path.abspath(__file__), "--render-child"],
            capture_output=True, text=True, timeout=RENDER_TIMEOUT,
            encoding="utf-8", errors="replace",
        )
        stdout = out.stdout.strip()
        if "RENDER_OK" in stdout:
            r.ok("WebEngineView 完整渲染", "VIEW + SETHTML 均通过")
        else:
            detail = stdout[-200:] + (" | " + out.stderr.strip()[-200:] if out.stderr.strip() else "")
            r.fail("WebEngineView 完整渲染", f"exit={out.returncode} {detail}")
    except subprocess.TimeoutExpired:
        r.fail("WebEngineView 完整渲染", f"超过 {RENDER_TIMEOUT}s，疑似死锁")


def do_uninstall(r: CheckResult) -> bool:
    print("\n[8] 卸载回滚", flush=True)
    if not os.path.isfile(_manifest_path()):
        r.ok("卸载回滚", "无 manifest，环境未被改动")
        return True
    ok, err = uninstall()
    if ok:
        r.ok("卸载回滚", "载荷已删除")
    else:
        r.fail("卸载回滚", err)
    target = _pyqt_target_dir()
    pyd = os.path.join(target, "QtWebEngineWidgets.pyd")
    if not os.path.isfile(pyd):
        r.ok("目标 pyd 已清除")
    else:
        r.fail("目标 pyd 已清除", "仍存在（可能被进程锁定，重启后重试卸载）")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="PyQtWebEngine 安装器回归测试")
    parser.add_argument("--check", action="store_true", help="只读检查，不修改环境")
    parser.add_argument("--full", action="store_true", help="安装→渲染→卸载（可逆，推荐）")
    parser.add_argument("--install", action="store_true", help="安装并保留")
    parser.add_argument("--uninstall", action="store_true", help="卸载已安装载荷")
    parser.add_argument("--render-only", action="store_true", help="仅渲染测试（需已安装）")
    parser.add_argument("--online", action="store_true", help="附带联网 PyPI 元数据验证")
    parser.add_argument("--render-child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.render_child:
        render_child()
        return 0

    r = CheckResult()
    if args.uninstall:
        do_uninstall(r)
        return 0 if r.summary() else 1

    if args.render_only:
        check_environment(r)
        check_render(r)
        return 0 if r.summary() else 1

    check_environment(r)
    check_cache(r)
    check_version_pick(r, args.online)
    check_mirror(r)

    if args.full:
        if do_install(r):
            check_available(r)
            check_render(r)
            do_uninstall(r)
    elif args.install:
        if do_install(r):
            check_available(r)
            print("\n安装已保留。重启应用后即可直接使用预览。", flush=True)
    else:
        print("\n只读检查完成。加 --full 做完整可逆验证。", flush=True)

    return 0 if r.summary() else 1


if __name__ == "__main__":
    raise SystemExit(main())
