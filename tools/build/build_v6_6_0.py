"""StarDebate v6.6.0 安装包构建脚本 — Web AI 网页版 + 链式补丁更新器"""

TOOL_META = {
    "cmd": "build",
    "desc": "PyInstaller 全量构建安装包",
    "danger": True,
    "timeout": 600,
}

import os, shutil, subprocess, sys, json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VER = "6.6.0"
PRE = os.path.join(ROOT, "PRE_Packaged", "v6_6_0")
OUT = os.path.join(ROOT, "Packaged", "v6_6_0")

def _find_python_with_pyinstaller():
    try:
        subprocess.run([sys.executable, "-c", "import PyInstaller"],
                       capture_output=True, check=True)
        return sys.executable
    except Exception:
        pass
    candidates = []
    for p in candidates:
        if os.path.exists(p):
            try:
                subprocess.run([p, "-c", "import PyInstaller"],
                               capture_output=True, check=True)
                return p
            except Exception:
                continue
    raise RuntimeError("找不到带 PyInstaller 的 Python")

BUILD_PYTHON = _find_python_with_pyinstaller()
print(f"[INFO] Build Python: {BUILD_PYTHON}")

EXCLUDE_DIRS = {
    "__pycache__", ".git", ".codebuddy", ".codegraph", ".reasonix",
    "node_modules", "PyQt-SiliconUI-main", "HarmonyApp",
    "plugins", "extensions",
    "backups", "web", "exercise_sessions",
    "temp", "exe_log", "generated-images",
    "updata_packages", "_update_staging",
    "docs", "tools", "临时文件",
    "PRE_Packaged", "Packaged",
}

COPY_DIRS = {
    "components", "workers", "icon", "style",
    "custom_formats", "plugin_manager",
    # EXE 版 sys.path 只含 exe 根目录，Fluent / 版本管理相关 pip 包需外置
    "qfluentwidgets", "qframelesswindow", "darkdetect", "dulwich",
}

# config/ 只允许随包静态资源进入安装包；用户配置/密钥/运行态文件绝不打包
STATIC_CONFIG_FILES = {
    "config.defaults.json",
    "changelog.json",
    "command_defs.json",
    "menu_main_window.json",
    "nav_registry.json",
    "top_nav_registry.json",
}

BOOT_PY = r'''"""StarDebate ★ 辩之星 — 极简 PyInstaller 引导器

此文件是唯一被编译进 EXE 的 Python 代码。
启动后将 sys.path 指向 exe 同级目录（与源码版布局一致），然后导入真正的 StarDebate 主程序。
"""
import os
import sys
import multiprocessing

if sys.platform == "win32":
    try:
        import ctypes
        _hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if _hwnd:
            ctypes.windll.user32.ShowWindow(_hwnd, 0)
    except Exception:
        pass

if __name__ == "__main__":
    multiprocessing.freeze_support()
    exe_dir = os.path.dirname(sys.executable)
    sys.path.insert(0, exe_dir)
    os.chdir(exe_dir)
    mod = __import__("StarDebate")
    mod.main_loop()
'''

BUILD_SPEC = '''# -*- mode: python ; coding: utf-8 -*-
"""StarDebate v6.6.0 PyInstaller 打包配置"""
import os

block_cipher = None
datas_items = []
binaries_items = []
hidden_imports_extra = []

try:
    from PyInstaller.utils.hooks import collect_all
    _qfw_datas, _qfw_binaries, _qfw_hidden = collect_all('qfluentwidgets')
    datas_items += _qfw_datas
    binaries_items += _qfw_binaries
    hidden_imports_extra += _qfw_hidden
except Exception as _qfw_err:
    print('[WARN] collect_all(qfluentwidgets) failed:', _qfw_err)

# v6.8.0 版本管理：Dulwich 为纯 Python git，业务模块被 EXCLUDES 排除，
# 必须 collect_all 才能把其全部子模块打进引导器。
try:
    from PyInstaller.utils.hooks import collect_all as _collect_all
    _dulwich_datas, _dulwich_binaries, _dulwich_hidden = _collect_all('dulwich')
    datas_items += _dulwich_datas
    binaries_items += _dulwich_binaries
    hidden_imports_extra += _dulwich_hidden
except Exception as _dulwich_err:
    print('[WARN] collect_all(dulwich) failed:', _dulwich_err)

# WebEngine 强依赖（载荷式安装所需）：PyQtWebEngine 的 pyd 加载时会
#   import PyQt5.QtPrintSupport / PyQt5.QtWebChannel，
#   Qt5WebEngineCore.dll 直接依赖 Qt5Positioning.dll，
#   Qt5WebEngineWidgets.dll 直接依赖 Qt5QuickWidgets.dll。
# 少了任何一个，用户装完 PyQtWebEngine 后重启仍会 import 失败（表现为“要求重新安装”）。
# 注意：PyQtWebEngine 本体不内置，由 workers/authoring/speech_editor/webengine_installer.py 按需安装。
try:
    import PyQt5 as _pyqt5_pkg
    _qt_bin_dir = os.path.join(os.path.dirname(_pyqt5_pkg.__file__), 'Qt5', 'bin')
    for _qt_dll in ('Qt5PrintSupport.dll', 'Qt5WebChannel.dll',
                    'Qt5Positioning.dll', 'Qt5QuickWidgets.dll'):
        _qt_src = os.path.join(_qt_bin_dir, _qt_dll)
        if os.path.isfile(_qt_src):
            binaries_items.append((_qt_src, 'PyQt5/Qt5/bin'))
        else:
            print('[WARN] missing Qt runtime dll:', _qt_src)
except Exception as _qt_err:
    print('[WARN] collect WebEngine qt deps failed:', _qt_err)

HIDDEN_IMPORTS = [
    'PyQt5.QtSvg',
    # qfluentwidgets.common.icon 需要 QDomDocument
    'PyQt5.QtXml',
    'PyQt5.QtNetwork',
    # WebEngine 载荷的强依赖（QtWebEngineWidgets.pyd 会 import 这两个模块）
    'PyQt5.QtPrintSupport',
    'PyQt5.QtWebChannel',
    'json', 'sqlite3',
    'requests', 'urllib3', 'charset_normalizer', 'certifi', 'idna',
    'time', 're', 'hashlib', 'shutil', 'zipfile', 'logging', 'traceback',
    'copy', 'importlib', 'importlib.util', 'importlib.machinery',
    'ctypes', 'typing', 'base64', 'io', 'enum', 'math',
    'html', 'html.parser', 'urllib', 'urllib.request', 'urllib.parse',
    'ssl', 'threading', 'concurrent', 'concurrent.futures',
    'functools', 'itertools', 'collections', 'uuid', 'socket', 'struct',
    'textwrap', 'sip', 'platform',
    # 调试台 @工具 指令：tools/*.py 在 EXE 内由 runpy 执行，标准库需显式收集
    'runpy', 'argparse', 'unittest', 'unittest.mock',
    'http.server', 'socketserver', 'configparser', 'csv', 'shlex',
    'ast', 'difflib', 'filecmp', 'statistics', 'tempfile',
    'glob', 'fnmatch', 'webbrowser', 'pdb',
    'multiprocessing', 'multiprocessing.queues',
    'multiprocessing.synchronize', 'multiprocessing.managers',
    'xml', 'xml.parsers.expat',
    'cryptography', 'cryptography.fernet',
    'cryptography.hazmat', 'cryptography.hazmat.primitives',
    'cryptography.hazmat.primitives.kdf.pbkdf2',
    # .stardebate AES-256-GCM；EXCLUDES 排掉了 workers/*，不显式声明就会被漏收，
    # 导致 EXE 版 ".stardebate 编辑器管理器未初始化"
    'cryptography.hazmat.primitives.ciphers',
    'cryptography.hazmat.primitives.ciphers.aead',
    'cryptography.hazmat.primitives.ciphers.algorithms',
    'cryptography.hazmat.primitives.ciphers.modes',
    'cryptography.hazmat.backends',
    'cryptography.hazmat.backends.default_backend',
    'imghdr',
    # siui / PyQt-SiliconUI
    'numpy', 'typing_extensions', 'dateutil',
    # v6.6.0: Web AI 网页版 (Playwright 延迟导入，需显式声明)
    'playwright',
    'playwright.sync_api',
    'playwright._impl',
    'playwright._impl._api_structures',
    'playwright._impl._connection',
    'playwright._impl._errors',
    'playwright._impl._helper',
    'playwright._impl._greenlets',
    'playwright._impl._locator',
    'playwright._impl._network',
    'playwright._impl._api_types',
    'playwright.async_api',
    # v6.6.0: Fluent Design 组件库
    'qfluentwidgets',
    # v6.8.0: 版本管理（Dulwich 纯 Python git）
    'dulwich', 'dulwich.repo', 'dulwich.porcelain', 'dulwich.objects',
    'dulwich.ignore', 'dulwich.index', 'dulwich.errors',
]

EXCLUDES = [
    'StarDebate', 'StarDebate_app', 'star_debate_log',
    'workers', 'workers.*', 'components', 'components.*',
    'debug_console', 'debug_console.*',
    'PyQt5.QtBluetooth', 'PyQt5.QtDBus', 'PyQt5.QtHelp',
    'PyQt5.QtLocation', 'PyQt5.QtMultimedia', 'PyQt5.QtMultimediaWidgets',
    'PyQt5.QtNfc', 'PyQt5.QtOpenGL', 'PyQt5.QtPositioning',
    # QtPrintSupport / QtWebChannel 不能排除：WebEngine 载荷加载时要用
    'PyQt5.QtQuick', 'PyQt5.QtQuickWidgets',
    'PyQt5.QtRemoteObjects', 'PyQt5.QtSensors', 'PyQt5.QtSerialPort',
    'PyQt5.QtSql', 'PyQt5.QtTest',
    'PyQt5.QtWebSockets', 'PyQt5.QtXmlPatterns',
]

a = Analysis(
    ['boot.py'], pathex=[], binaries=binaries_items, datas=datas_items,
    hiddenimports=HIDDEN_IMPORTS + hidden_imports_extra, hookspath=[], hooksconfig={},
    runtime_hooks=[], excludes=EXCLUDES, noarchive=False,
)
pyz = PYZ(a.pure)

# ── onedir（--onedir）形态 ────────────────────────────────────────────
# 关键：EXE 只带脚本与 PYZ，全部 binaries/datas 交给 COLLECT 落到
# _internal/。此前把 a.binaries/a.zipfiles/a.datas 直接塞进 EXE 会让
# 生成物变成 onefile 自解压单体：每次启动都要把约 342 MB / 791 个文件
# 解到 %TEMP%\\_MEIxxxxxx，实测占 19.5 秒以上，且早于任何业务代码执行。
# exclude_binaries=True 后 EXE 仅数 MB，启动不再解压。
exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
          name='StarDebate', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=True, upx_exclude=[], runtime_tmpdir=None,
          console=False, disable_windowed_traceback=False,
          argv_emulation=False, target_arch=None,
          codesign_identity=None, entitlements_file=None,
          icon='StarDebate.ico')
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas,
               strip=False, upx=True, upx_exclude=[], name='StarDebate')
'''


def copy_snapshot():
    if os.path.exists(PRE):
        shutil.rmtree(PRE)
    os.makedirs(PRE, exist_ok=True)
    count = 0
    for item in sorted(os.listdir(ROOT)):
        s = os.path.join(ROOT, item)
        d = os.path.join(PRE, item)
        if item.startswith(".") or item in EXCLUDE_DIRS:
            continue
        if item.endswith((".zip", ".sep")):
            continue
        if os.path.isdir(s):
            if item not in COPY_DIRS:
                continue
            shutil.copytree(s, d, dirs_exist_ok=True,
                          ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            count += 1
            print(f"  [DIR]  {item}/")
        elif item.endswith(".py"):
            shutil.copy2(s, d)
            count += 1
            print(f"  [FILE] {item}")

    # config/ 白名单复制：避免把开发机 api_config.json / .api_key_store /
    # web_ai_sessions / config.json 等用户态文件带进安装包
    src_cfg = os.path.join(ROOT, "config")
    dst_cfg = os.path.join(PRE, "config")
    os.makedirs(dst_cfg, exist_ok=True)
    for fname in sorted(STATIC_CONFIG_FILES):
        src_file = os.path.join(src_cfg, fname)
        if os.path.isfile(src_file):
            shutil.copy2(src_file, os.path.join(dst_cfg, fname))
            count += 1
            print(f"  [CFG]  config/{fname}")

    ico_src = os.path.join(ROOT, "StarDebate.ico")
    shutil.copy2(ico_src, os.path.join(PRE, "StarDebate.ico"))
    if not os.path.isfile(os.path.join(dst_cfg, "config.defaults.json")):
        raise RuntimeError("缺少 config/config.defaults.json，无法构建安装包")
    print(f"  [CFG]  config/ 仅保留随包静态资源（{len(STATIC_CONFIG_FILES)} 项白名单）")
    with open(os.path.join(PRE, "boot.py"), "w", encoding="utf-8") as f:
        f.write(BOOT_PY)
    with open(os.path.join(PRE, "build.spec"), "w", encoding="utf-8") as f:
        f.write(BUILD_SPEC)
    print(f"  [GEN]  boot.py + build.spec")
    print(f"\nSnapshot: {count} items -> {PRE}")


def run_pyinstaller():
    for d in [os.path.join(OUT, "StarDebate"), os.path.join(OUT, "build")]:
        if os.path.exists(d):
            shutil.rmtree(d)
            print(f"  [CLEAN] {d}")
    print("PyInstaller building (3-8 min)...")
    spec = os.path.join(PRE, "build.spec")
    workpath = os.path.join(OUT, "build")
    result = subprocess.run(
        [BUILD_PYTHON, "-m", "PyInstaller", spec,
         "--distpath=" + OUT, "--workpath=" + workpath,
         "--noconfirm"],
        cwd=PRE, capture_output=True, text=True, timeout=600
    )
    if result.returncode != 0:
        print("ERROR: PyInstaller failed")
        tail = result.stderr[-3000:] if len(result.stderr) > 3000 else result.stderr
        print(tail)
        return False
    print("OK")
    return True


def deploy():
    """把 PyInstaller 产物与外置源码目录合并到 OUT。

    onedir 形态下 exe 必须与 _internal/ 同级共存（PyInstaller 从
    _internal 加载全部依赖），二者缺一即无法启动。
    """
    os.makedirs(OUT, exist_ok=True)
    coll_dir = os.path.join(OUT, "StarDebate")
    exe_src = os.path.join(coll_dir, "StarDebate.exe")
    if os.access(exe_src, os.F_OK):
        shutil.copy2(exe_src, os.path.join(OUT, "StarDebate.exe"))
    internal_src = os.path.join(coll_dir, "_internal")
    if os.path.isdir(internal_src):
        internal_dst = os.path.join(OUT, "_internal")
        if os.path.isdir(internal_dst):
            shutil.rmtree(internal_dst)
        shutil.copytree(internal_src, internal_dst, dirs_exist_ok=True)
        print("Deploy: _internal OK")
    else:
        print("[FAIL] 缺少 _internal/ —— 该产物为 onefile 或构建被中断")
    for f in ["StarDebate.py", "StarDebate_app.py", "star_debate_log.py",
              "StarDebate.ico"]:
        src = os.path.join(PRE, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(OUT, f))
    for d in COPY_DIRS:
        src = os.path.join(PRE, d)
        dst = os.path.join(OUT, d)
        if os.path.exists(src):
            if os.path.exists(dst):
                shutil.rmtree(dst)
            shutil.copytree(src, dst, dirs_exist_ok=True)
    print("Deploy OK")


def write_iss():
    template = os.path.join(ROOT, "tools", "build", "StarDebate_Setup.iss.template")
    if not os.path.exists(template):
        print("WARN: tools/build/StarDebate_Setup.iss.template 不存在，跳过 ISS 生成")
        return None
    with open(template, "r", encoding="utf-8") as f:
        content = f.read()
    import re
    m = re.search(r'#define MyAppVersion "([^"]+)"', content)
    if m:
        content = content.replace(m.group(1), VER)
    dst = os.path.join(OUT, "StarDebate_Setup.iss")
    with open(dst, "w", encoding="utf-8") as f:
        f.write(content)
    return dst


WEBENGINE_BASE_DEPS = (
    ("PyQt5/QtPrintSupport.pyd", "QtPrintSupport.pyd"),
    ("PyQt5/QtWebChannel.pyd", "QtWebChannel.pyd"),
    ("PyQt5/Qt5/bin/Qt5PrintSupport.dll", "Qt5PrintSupport.dll"),
    ("PyQt5/Qt5/bin/Qt5WebChannel.dll", "Qt5WebChannel.dll"),
    ("PyQt5/Qt5/bin/Qt5Positioning.dll", "Qt5Positioning.dll"),
    ("PyQt5/Qt5/bin/Qt5QuickWidgets.dll", "Qt5QuickWidgets.dll"),
)


def verify_webengine_deps():
    """构建后校验引导器是否带上 WebEngine 强依赖（否则按需安装后仍无法运行）。"""
    internal = os.path.join(OUT, "StarDebate", "_internal")
    missing = [disp for rel, disp in WEBENGINE_BASE_DEPS
               if not os.path.isfile(os.path.join(internal, rel.replace("/", os.sep)))]
    if missing:
        print("\n[FAIL] 引导器缺少 WebEngine 强依赖：" + "、".join(missing))
        print("       用户安装 PyQtWebEngine 后仍会提示“需要安装”，请检查上面的 [WARN] 行。")
    else:
        print("\n[OK] WebEngine 强依赖已打入引导器：" +
              "、".join(disp for _, disp in WEBENGINE_BASE_DEPS))
    return not missing


def main():
    print(f"=== StarDebate v{VER} Build ===\n")
    print("[1/4] Snapshot...")
    copy_snapshot()
    print(f"\n[2/4] Output dir: {OUT}\n")
    print("[3/4] PyInstaller...")
    if not run_pyinstaller():
        return
    if not verify_webengine_deps():
        print("\n继续打包部署，但该引导器不支持按需安装 PyQtWebEngine。")
    print("\n[4/4] Deploy + ISS...")
    deploy()
    iss_path = write_iss()
    build_dir = os.path.join(OUT, "build")
    if os.path.exists(build_dir):
        shutil.rmtree(build_dir)
    size_mb = 0
    try:
        size_mb = sum(os.path.getsize(os.path.join(dp, f))
                      for dp, _, fs in os.walk(OUT) for f in fs) // (1024 * 1024)
    except Exception:
        pass
    print(f"\n=== Build Complete ===")
    print(f"  Output: {OUT}")
    print(f"  Size: ~{size_mb} MB")
    if iss_path:
        print(f"\nNext: Compile with Inno Setup 6:")
        print(f'  iscc "{iss_path}"')


if __name__ == "__main__":
    main()
