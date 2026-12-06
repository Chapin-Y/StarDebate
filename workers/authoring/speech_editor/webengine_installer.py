"""PyQtWebEngine 安装器 — 下载并差分安装到 PyQt5 同目录。

为什么不能注入 PyQt5.__path__：
    PyQtWebEngine bindings（QtWebEngine*.pyd）与主环境 PyQt5（QtWebChannel.pyd 等）
    属于不同版本、不同目录。跨目录混用 sip 模块时，QWebEngineView 构造能过，
    但 page() / setHtml() 触发实际渲染会死锁（主线程静默挂起）。
    只有把 WebEngine 的 pyd / DLL / 资源复制进主环境 PyQt5 同一目录，
    让所有 sip 模块同源，才能正常渲染。

安装模型（差分更新式）：
    1. 下载两个 wheel：PyQtWebEngine（bindings）+ PyQtWebEngine-Qt5（运行库）
    2. 解压到 data/runtime/webengine/site-packages/ 作为缓存
    3. 把 WebEngine 载荷复制进当前 PyQt5 目录（源码版 = site-packages/PyQt5；
       EXE 版 = sys._MEIPASS/PyQt5）
    4. 写 manifest（data/runtime/webengine/installed.json）支持卸载/回滚
    5. 重启后直接 import，无需路径注入

监视钩子（debug_monitor.json）：
    log_function_call / log_api_result / log_variable_change
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import time
import zipfile

from PyQt5.QtCore import QObject, pyqtSignal, QUrl
from PyQt5.QtNetwork import (
    QNetworkAccessManager, QNetworkRequest, QNetworkReply,
)

from components.resources.res_path import get_resource_root

PYPI_BINDINGS = "https://pypi.org/pypi/PyQtWebEngine/json"
PYPI_QT = "https://pypi.org/pypi/PyQtWebEngine-Qt5/json"

# 国内镜像源（wheel 直链前缀，官方 /packages/... → 镜像前缀 + /packages/...）
MIRROR_PRESETS: dict[str, str] = {
    "aliyun":  "https://mirrors.aliyun.com/pypi",
    "tsinghua": "https://pypi.tuna.tsinghua.edu.cn",
    "tencent": "https://mirrors.cloud.tencent.com/pypi",
    "official": "https://files.pythonhosted.org",
}
DEFAULT_MIRROR = "aliyun"
PYPI_FILES_PREFIX = "https://files.pythonhosted.org"

# 需要复制进 PyQt5 目录的载荷（相对 PyQt5 根）
_PAYLOAD_FILES = (
    "QtWebEngine.pyd",
    "QtWebEngineCore.pyd",
    "QtWebEngineWidgets.pyd",
    "Qt5/bin/Qt5WebEngine.dll",
    "Qt5/bin/Qt5WebEngineCore.dll",
    "Qt5/bin/Qt5WebEngineWidgets.dll",
    "Qt5/bin/QtWebEngineProcess.exe",
)
_PAYLOAD_DIRS = (
    "Qt5/resources",
    "Qt5/translations/qtwebengine_locales",
)

# WebEngine 强依赖（相对 PyQt5 根）：载荷之外，必须由 PyQt5 本体提供。
#   - QtWebEngineWidgets.pyd 加载时 import PyQt5.QtPrintSupport / PyQt5.QtWebChannel
#   - Qt5WebEngineCore.dll 依赖 Qt5Positioning.dll
#   - Qt5WebEngineWidgets.dll 依赖 Qt5QuickWidgets.dll
# EXE 版由引导器内置（见 tools/build_v6_6_0.py 的 BUILD_SPEC）；旧引导器缺这些文件时，
# 载荷复制成功也无法 import，必须报错而不是假装安装成功。
_BASE_DEP_FILES = (
    "QtPrintSupport.pyd",
    "QtWebChannel.pyd",
    "Qt5/bin/Qt5PrintSupport.dll",
    "Qt5/bin/Qt5WebChannel.dll",
    "Qt5/bin/Qt5Positioning.dll",
    "Qt5/bin/Qt5QuickWidgets.dll",
)


def _configured_mirror() -> str:
    """从 config/config.json 读取 pypi_mirror，失败回退默认。"""
    try:
        from workers.platform.app_config.config_paths import get_config_path
        with open(get_config_path("config/config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        value = (cfg.get("pypi_mirror") or "").strip().rstrip("/")
        if not value:
            return DEFAULT_MIRROR
        if value in MIRROR_PRESETS:
            return value
        if value.startswith("http://") or value.startswith("https://"):
            return value
        return DEFAULT_MIRROR
    except Exception:
        return DEFAULT_MIRROR


def _mirror_prefix(name: str) -> str:
    if name.startswith("http://") or name.startswith("https://"):
        return name.rstrip("/")
    return MIRROR_PRESETS.get(name, MIRROR_PRESETS[DEFAULT_MIRROR])


def _to_mirror_url(official_url: str, prefix: str) -> str:
    """把官方 files.pythonhosted.org 直链映射到镜像前缀。"""
    if official_url.startswith(PYPI_FILES_PREFIX + "/packages/"):
        return prefix + official_url[len(PYPI_FILES_PREFIX):]
    return official_url


def _monitor():
    """惰性获取调试台监视管理器；失败返回 None。"""
    try:
        from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager
        return DebugMonitorManager.instance()
    except Exception:
        return None


def _runtime_dir() -> str:
    return os.path.join(get_resource_root(), "data", "runtime", "webengine")


def _cache_site_packages() -> str:
    return os.path.join(_runtime_dir(), "site-packages")


def _manifest_path() -> str:
    return os.path.join(_runtime_dir(), "installed.json")


def _pyqt_target_dir() -> str | None:
    """返回 WebEngine 载荷要安装进的 PyQt5 目录。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        return os.path.join(base, "PyQt5") if base else None
    try:
        import PyQt5
        return os.path.dirname(PyQt5.__file__)
    except Exception:
        return None


def missing_base_deps(target: str | None = None) -> list[str]:
    """返回目标 PyQt5 目录缺失的 WebEngine 强依赖（相对路径，正斜杠）。"""
    target = target or _pyqt_target_dir()
    if not target or not os.path.isdir(target):
        return list(_BASE_DEP_FILES)
    return [
        rel for rel in _BASE_DEP_FILES
        if not os.path.isfile(os.path.join(target, rel.replace("/", os.sep)))
    ]


def _rollback(target: str, files: list[str], dirs: list[str]):
    for rel in files:
        p = os.path.join(target, rel)
        try:
            if os.path.isfile(p):
                os.remove(p)
        except Exception:
            pass
    for rel in dirs:
        p = os.path.join(target, rel)
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
        except Exception:
            pass


def install_payload(cache_site_packages: str | None = None) -> tuple[bool, str]:
    """把缓存中的 WebEngine 载荷复制进 PyQt5 目录，并写 manifest。

    复制任一步失败会回滚本次已复制内容，避免留下半安装状态。
    """
    cache = cache_site_packages or _cache_site_packages()
    target = _pyqt_target_dir()
    if not target or not os.path.isdir(target):
        return False, "找不到 PyQt5 安装目录"
    if sys.platform == "win32" and not os.access(target, os.W_OK):
        return False, f"PyQt5 目录不可写：{target}"

    src = os.path.join(cache, "PyQt5")
    if not os.path.isdir(src):
        return False, "缓存中缺少 PyQt5 目录"

    copied_files: list[str] = []
    copied_dirs: list[str] = []
    copied_base: list[str] = []
    try:
        for rel in _PAYLOAD_FILES:
            s = os.path.join(src, rel)
            if not os.path.isfile(s):
                _rollback(target, copied_files, copied_dirs)
                return False, f"缓存缺少 {rel}"
            d = os.path.join(target, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            copied_files.append(rel)

        # qt.conf 只在目标不存在时补齐，避免覆盖用户已有配置
        rel_qtconf = "Qt5/bin/qt.conf"
        s_conf = os.path.join(src, rel_qtconf)
        d_conf = os.path.join(target, rel_qtconf)
        if os.path.isfile(s_conf) and not os.path.isfile(d_conf):
            os.makedirs(os.path.dirname(d_conf), exist_ok=True)
            shutil.copy2(s_conf, d_conf)
            copied_files.append(rel_qtconf)

        for rel in _PAYLOAD_DIRS:
            s_dir = os.path.join(src, rel)
            if not os.path.isdir(s_dir):
                continue
            d_dir = os.path.join(target, rel)
            shutil.copytree(s_dir, d_dir, dirs_exist_ok=True)
            copied_dirs.append(rel)

        # 基础依赖：正常由 PyQt5 本体提供；缓存里有时顺手补齐（源码版自带，EXE 旧引导器可能缺）
        for rel in _BASE_DEP_FILES:
            d = os.path.join(target, rel.replace("/", os.sep))
            if os.path.isfile(d):
                continue
            s = os.path.join(src, rel.replace("/", os.sep))
            if not os.path.isfile(s):
                continue
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            copied_base.append(rel)
    except Exception as e:
        _rollback(target, copied_files, copied_dirs)
        _rollback(target, copied_base, [])
        return False, f"安装失败：{e}"

    missing = missing_base_deps(target)
    if missing:
        _rollback(target, copied_files, copied_dirs)
        _rollback(target, copied_base, [])
        return False, (
            "载荷已复制，但当前版本内置的 PyQt5 缺少 WebEngine 依赖：\n"
            + "、".join(missing)
            + "\n\n这是 StarDebate.exe（引导器）版本过旧导致的，"
            "更新到修复后的版本即可正常安装。"
        )

    # 只有完整安装（含强依赖校验通过）才写 manifest，避免回滚后留下无效卸载记录
    _write_manifest(target, copied_files, copied_dirs)
    return True, ""


def _write_manifest(target: str, files: list[str], dirs: list[str]):
    try:
        os.makedirs(_runtime_dir(), exist_ok=True)
        with open(_manifest_path(), "w", encoding="utf-8") as f:
            json.dump({
                "target": target,
                "files": files,
                "dirs": dirs,
                "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def uninstall() -> tuple[bool, str]:
    """按 manifest 删除已安装到 PyQt5 目录的 WebEngine 载荷。

    当前进程已加载的 .pyd/DLL 会被 Windows 锁定，无法删除；此时保留 manifest，
    提示重启后再卸载。未锁定的文件会照常删除。
    """
    path = _manifest_path()
    if not os.path.isfile(path):
        return False, "没有安装记录"
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        target = data.get("target") or _pyqt_target_dir()
        if not target:
            return False, "找不到 PyQt5 目录"

        failed: list[str] = []
        for rel in data.get("files", []):
            p = os.path.join(target, rel)
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except Exception:
                failed.append(rel)
        for rel in data.get("dirs", []):
            p = os.path.join(target, rel)
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p)
            except Exception:
                failed.append(rel)

        if failed:
            return False, f"部分文件被占用，请重启应用后重试卸载（{failed[0]} 等 {len(failed)} 项）"
        os.remove(path)
        return True, ""
    except Exception as e:
        return False, str(e)


_BOOTSTRAPPED = False
_LAST_ERROR = ""


def last_error() -> str:
    """最近一次安装/导入失败原因（空串表示无失败记录），供诊断提示使用。"""
    return _LAST_ERROR


def bootstrap_installed():
    """应用启动时确保 WebEngine 已装进当前 PyQt5 目录。

    - 源码版：已安装则什么都不做（不注入任何路径）。
    - EXE 版：_MEIPASS/PyQt5 每次启动都是新临时目录，缺失时从缓存复制。
    """
    global _BOOTSTRAPPED, _LAST_ERROR
    if _BOOTSTRAPPED:
        return
    _BOOTSTRAPPED = True

    target = _pyqt_target_dir()
    if not target:
        return
    if os.path.isfile(os.path.join(target, "QtWebEngineWidgets.pyd")):
        return
    if getattr(sys, "frozen", False):
        cache = _cache_site_packages()
        if os.path.isdir(cache):
            ok, detail = install_payload(cache)
            if not ok:
                _LAST_ERROR = detail


class WebEngineInstaller(QObject):
    """异步下载 PyQtWebEngine 两个 wheel，并差分安装到 PyQt5 目录。"""

    progressChanged = pyqtSignal(int, str)   # 百分比, 状态文案
    stageChanged = pyqtSignal(str)           # 阶段文案
    succeeded = pyqtSignal(str)              # 成功消息
    failed = pyqtSignal(str)                 # 失败原因

    def __init__(self, parent=None):
        super().__init__(parent)
        self._nam = None
        self._reply = None
        self._cancelled = False
        self._stage = ""
        self._downloads: list[tuple[str, bytes]] = []
        self._pending_urls: list[str] = []
        self._current_candidates: list[str] = []
        self._current_candidate_names: list[str] = []
        self._current_candidate_idx = 0
        self._current_filename = ""
        self._bindings_version = ""
        self._bindings_url_cache = ""
        self._qt_version = ""

    # ── 静态工具 ──────────────────────────────────────────────────────

    @staticmethod
    def is_available() -> bool:
        """当前进程是否已能导入 QWebEngineView。"""
        global _LAST_ERROR
        bootstrap_installed()
        try:
            import PyQt5.QtWebEngineWidgets  # noqa: F401
            return True
        except Exception as e:
            # 记录真实原因：EXE 版缺 WebEngine 强依赖时这里是 ModuleNotFoundError / DLL load failed
            if not _LAST_ERROR:
                _LAST_ERROR = f"{type(e).__name__}: {e}"
            return False

    @staticmethod
    def runtime_info() -> dict:
        try:
            from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
            pyqt_ver, qt_ver = PYQT_VERSION_STR, QT_VERSION_STR
        except Exception:
            pyqt_ver, qt_ver = "unknown", "unknown"
        return {"pyqt": pyqt_ver, "qt": qt_ver, "platform": platform.system()}

    @staticmethod
    def runtime_dir() -> str:
        return _runtime_dir()

    @staticmethod
    def _platform_tag() -> str:
        if sys.platform == "win32":
            return "win_amd64" if platform.machine().lower() in ("amd64", "x86_64") else "win32"
        if sys.platform == "darwin":
            return "macosx"
        return "manylinux"

    @staticmethod
    def _version_tuple(v: str) -> tuple:
        try:
            return tuple(int(p) for p in v.split(".")[:3])
        except Exception:
            return (0,)

    @staticmethod
    def _pick_compatible_version(meta: dict, pyqt_ver: str) -> str | None:
        """选与 PyQt 主次版本一致的最高可用版本（如 5.15.x）。"""
        releases = meta.get("releases", {})
        if not isinstance(releases, dict) or not releases:
            return meta.get("info", {}).get("version")
        parts = pyqt_ver.split(".")
        if len(parts) < 2:
            return meta.get("info", {}).get("version")
        prefix = f"{parts[0]}.{parts[1]}."
        candidates = [
            v for v in releases
            if v.startswith(prefix)
            and any(str(u.get("filename", "")).endswith(".whl") for u in releases[v])
        ]
        if candidates:
            return max(candidates, key=WebEngineInstaller._version_tuple)
        return meta.get("info", {}).get("version")

    @staticmethod
    def _pick_platform_wheel(meta: dict, version: str) -> dict | None:
        releases = meta.get("releases", {})
        urls = releases.get(version, meta.get("urls", []))
        tag = WebEngineInstaller._platform_tag()
        candidates = [
            u for u in urls
            if str(u.get("filename", "")).endswith(".whl")
            and tag in str(u.get("filename", ""))
            and not u.get("yanked", False)
        ]
        if not candidates:
            return None
        for u in candidates:
            fn = u["filename"]
            if "abi3" in fn or "py3-none" in fn:
                return u
        return candidates[0]

    # ── 钩子 ──────────────────────────────────────────────────────────

    def _hook(self, func_name: str, result=""):
        mgr = _monitor()
        if not mgr:
            return
        try:
            mgr.log_function_call("webengine_installer", func_name, True, result=result)
        except Exception:
            pass

    def _hook_api(self, endpoint: str, ok: bool, detail: str):
        mgr = _monitor()
        if not mgr:
            return
        try:
            mgr.log_api_result(
                endpoint=endpoint, method="GET",
                status_code=200 if ok else 0, request_summary=detail[:300],
            )
        except Exception:
            pass

    def _hook_var(self, name: str, old, new):
        mgr = _monitor()
        if not mgr:
            return
        try:
            mgr.log_variable_change(__file__, 0, name, f"{old} → {new}")
        except Exception:
            pass

    def _set_stage(self, text: str):
        self._stage = text
        self.stageChanged.emit(text)

    def _get_json(self, url: str, callback):
        req = QNetworkRequest(QUrl(url))
        req.setHeader(QNetworkRequest.UserAgentHeader, "StarDebate-WebEngineInstaller/1.0")
        reply = self._nam.get(req)
        self._reply = reply
        reply.finished.connect(callback)

    # ── 主流程 ────────────────────────────────────────────────────────

    @staticmethod
    def _cache_ready() -> bool:
        """缓存里是否已有完整的 WebEngine 载荷（可跳过 60MB 重复下载）。"""
        src = os.path.join(_cache_site_packages(), "PyQt5")
        if not all(os.path.isfile(os.path.join(src, rel)) for rel in _PAYLOAD_FILES):
            return False
        # 资源目录（icudtl.dat / *.pak）缺失时能 import，但一渲染就崩，同样视为不完整
        for rel in _PAYLOAD_DIRS:
            d = os.path.join(src, rel.replace("/", os.sep))
            if not os.path.isdir(d) or not os.listdir(d):
                return False
        return True

    def start(self):
        self._cancelled = False
        self._downloads = []

        # 缓存命中：直接安装到 PyQt5 目录，避免重复下载约 60MB
        if self._cache_ready():
            self._set_stage("正在安装到 PyQt5 目录…")
            self.progressChanged.emit(100, "正在安装到 PyQt5 目录…  100%")
            ok, detail = install_payload()
            if ok:
                self._hook_var("_HAVE_WEBENGINE", False, True)
                self.succeeded.emit("PyQtWebEngine 安装成功")
                self._hook("start", "cache_hit")
            else:
                self._fail(detail)
                self._hook("start", f"cache_error: {detail}")
            return

        self._nam = QNetworkAccessManager(self)
        redirect = getattr(QNetworkRequest, "NoLessSafeRedirectPolicy", None)
        if redirect is not None:
            self._nam.setRedirectPolicy(redirect)
        self._set_stage("正在查询 PyPI …")
        self.progressChanged.emit(0, "正在查询 PyPI …")
        self._get_json(PYPI_BINDINGS, self._on_bindings_meta)
        self._hook("start", PYPI_BINDINGS)

    def cancel(self):
        self._cancelled = True
        if self._reply is not None:
            self._reply.abort()
            self._reply = None
        self._hook_var("_cancelled", False, True)
        self._hook("cancel")

    def _read_reply(self, reply, endpoint: str, label: str):
        data = bytes(reply.readAll()) if reply is not None else b""
        err = reply.error() if reply is not None else 0
        err_str = reply.errorString() if reply is not None else "无响应"
        if reply is not None:
            reply.deleteLater()
        self._reply = None
        if self._cancelled:
            return None
        if err != QNetworkReply.NoError:
            self._fail(f"{label}失败：{err_str}")
            self._hook_api(endpoint, False, err_str)
            return None
        return data

    def _on_bindings_meta(self):
        data = self._read_reply(
            self.sender(), "pypi.org/bindings", "查询 PyQtWebEngine 元数据",
        )
        if data is None:
            return
        try:
            meta = json.loads(data.decode("utf-8"))
        except Exception as e:
            self._fail(f"解析 PyPI 响应失败：{e}")
            return
        pyqt_ver = self.runtime_info()["pyqt"]
        selected = self._pick_compatible_version(meta, pyqt_ver)
        wheel = self._pick_platform_wheel(meta, selected) if selected else None
        if not wheel:
            self._fail(f"PyPI 上找不到 PyQtWebEngine {selected} / {self._platform_tag()} 的 wheel")
            return
        self._bindings_version = selected
        self._bindings_url_cache = wheel.get("url")
        self._hook_api("pypi.org/bindings", True, f"PyQt {pyqt_ver} → bindings {selected}")
        self._set_stage("正在查询 Qt 运行库 …")
        self._get_json(PYPI_QT, self._on_qt_meta)

    def _on_qt_meta(self):
        data = self._read_reply(
            self.sender(), "pypi.org/qt", "查询 PyQtWebEngine-Qt5 元数据",
        )
        if data is None:
            return
        try:
            meta = json.loads(data.decode("utf-8"))
        except Exception as e:
            self._fail(f"解析 Qt 运行库元数据失败：{e}")
            return

        releases = meta.get("releases", {})
        prefix = ".".join(self._bindings_version.split(".")[:2]) + "."
        candidates = [
            v for v in releases
            if v.startswith(prefix) and self._pick_platform_wheel(meta, v) is not None
        ]
        qt_ver = max(candidates, key=self._version_tuple) if candidates else None
        wheel = self._pick_platform_wheel(meta, qt_ver) if qt_ver else None
        if not wheel:
            self._fail(
                f"PyPI 上找不到 PyQtWebEngine-Qt5 / {self._platform_tag()} 的 wheel，"
                "无法提供 WebEngine 运行库"
            )
            return
        self._qt_version = qt_ver
        self._hook_api("pypi.org/qt", True, f"Qt 运行库 {qt_ver} → {wheel['filename']}")

        self._pending_urls = [self._bindings_url_cache, wheel.get("url")]
        self._download_next()

    def _mirror_candidates(self, official_url: str) -> tuple[list[str], list[str]]:
        configured = _configured_mirror()
        order = [configured, DEFAULT_MIRROR, "tsinghua", "tencent", "official"]
        seen, urls, names = set(), [], []
        for name in order:
            url = _to_mirror_url(official_url, _mirror_prefix(name))
            if url not in seen:
                seen.add(url)
                urls.append(url)
                names.append(name)
        return urls, names

    def _download_next(self):
        if not self._pending_urls:
            self._install_all()
            return
        official_url = self._pending_urls.pop(0)
        self._current_filename = official_url.rsplit("/", 1)[-1].split("?")[0]
        self._current_candidates, self._current_candidate_names = self._mirror_candidates(official_url)
        self._current_candidate_idx = 0
        self._download_current()

    def _download_current(self):
        url = self._current_candidates[self._current_candidate_idx]
        mirror_name = self._current_candidate_names[self._current_candidate_idx]
        is_qt = "Qt5" in self._current_filename
        label = "Qt 运行库" if is_qt else "预览组件"
        self._set_stage(f"正在下载 {label}（{mirror_name}）…")
        self.progressChanged.emit(0, f"正在下载 {label}（{mirror_name}）…  0%")
        req = QNetworkRequest(QUrl(url))
        req.setHeader(QNetworkRequest.UserAgentHeader, "StarDebate-WebEngineInstaller/1.0")
        reply = self._nam.get(req)
        self._reply = reply
        reply.downloadProgress.connect(self._on_download_progress)
        reply.finished.connect(self._on_download_finished)
        self._hook("download", f"{self._current_filename} @ {mirror_name}")

    def _on_download_progress(self, received: int, total: int):
        pct = min(100, int(received * 100 / total)) if total > 0 else 0
        is_qt = "Qt5" in self._current_filename
        label = "Qt 运行库" if is_qt else "预览组件"
        self.progressChanged.emit(pct, f"正在下载 {label}…  {pct}%")

    def _on_download_finished(self):
        reply = self.sender()
        data = bytes(reply.readAll()) if reply is not None else b""
        err = reply.error() if reply is not None else 0
        err_str = reply.errorString() if reply is not None else "无响应"
        if reply is not None:
            reply.deleteLater()
        self._reply = None
        if self._cancelled:
            return

        if err != QNetworkReply.NoError:
            attempted = self._current_candidates[self._current_candidate_idx]
            self._hook_api(attempted, False, err_str)
            if self._current_candidate_idx + 1 < len(self._current_candidates):
                self._current_candidate_idx += 1
                self._hook("mirror_fallback", f"{self._current_filename} → idx {self._current_candidate_idx}")
                self._download_current()
                return
            self._fail(f"下载 {self._current_filename} 失败（全部镜像源均不可用）：{err_str}")
            return

        self._hook_api(
            self._current_candidates[self._current_candidate_idx], True,
            f"{self._current_filename} ({len(data)} bytes)",
        )
        self._downloads.append((self._current_filename, data))
        self._download_next()

    # ── 解压缓存 + 差分安装 ───────────────────────────────────────────

    def _install_all(self):
        try:
            cache = _cache_site_packages()
            wheels_dir = os.path.join(_runtime_dir(), "wheels")
            os.makedirs(wheels_dir, exist_ok=True)
            os.makedirs(cache, exist_ok=True)

            for filename, data in self._downloads:
                whl_path = os.path.join(wheels_dir, filename)
                with open(whl_path, "wb") as f:
                    f.write(data)
                with zipfile.ZipFile(whl_path) as zf:
                    zf.extractall(cache)

            self._set_stage("正在安装到 PyQt5 目录…")
            ok, detail = install_payload(cache)
            if ok:
                self._hook_var("_HAVE_WEBENGINE", False, True)
                self.succeeded.emit("PyQtWebEngine 安装成功")
                self._hook("install_all", "success")
            else:
                self._fail(detail)
                self._hook("install_all", f"error: {detail}")
        except Exception as e:
            self._fail(f"解压 / 安装失败：{e}")
            self._hook("install_all", f"error: {e}")

    def _fail(self, reason: str):
        self.failed.emit(reason)
        self._hook("fail", reason)
