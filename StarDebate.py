#!E:\StarDebate\.venv\Scripts\python.exe
"""StarDebate ★ 辩之星 — 启动器
============================================================================
职责：
  1. 启动 LogService 独立进程（日志写入与系统健康监视）
  2. 创建 QApplication + 全局 QSS
  3. 创建 StarDebateApp 主窗口并注入日志队列
  4. 编排两个进程的生命周期（启动 → 运行 → 正常退出 → 清理）

软重启（更新器 v2.0）：
  QApplication 和 LogService 在 main_loop() 中一次性创建。
  更新完成后 `app.quit()` → 关闭旧窗口 → 循环内重新 _start_window()，
  不重新创建 QApp / LogService。

架构：
  StarDebate.py (启动器 - 主进程)
  ├── LogService 子进程 (star_debate_log.py)
  │   ├── LogManager → 文件写入
  │   └── SystemHealthMonitor → 主进程存活检测
  └── StarDebateApp (主窗口 - 主进程同一线程)
      ├── LogClient → 轻量队列投递
      ├── StderrToLogRedirector → 崩溃直写文件
      └── DebugMonitorManager → 监视钩子（队列投递+降级）

主窗口崩溃 ≠ 日志丢失：LogService 独立进程持续写入，并记录崩溃快照。
主窗口正常退出 → 根据「保留正常退出日志」设置决定是否删除日志文件。
============================================================================="""
import sys
import os
import json
import multiprocessing

# ── ★ 调试台 tools 指令入口（必须早于 Qt / 日志服务 / 窗口初始化）─────
#    源码版: python StarDebate.py --run-tool tools/xxx.py [args...]
#    EXE 版: StarDebate.exe --run-tool tools\xxx.py [args...]
#    boot.py 原样透传 sys.argv，因此旧引导器也能直接使用该入口。
if "--run-tool" in sys.argv:
    multiprocessing.freeze_support()
    try:
        from tool_runtime import run_tool_cli
        sys.exit(run_tool_cli(sys.argv))
    except SystemExit:
        raise
    except BaseException as _tool_boot_err:
        sys.stderr.write(f"[tool] 启动失败: {_tool_boot_err}\n")
        sys.exit(1)

# ── ★ 定向屏蔽 libpng iCCP 控制台噪声 ───────────────────────────────
# 现象：启动时约 30 行 "libpng warning: iCCP: known incorrect sRGB profile"。
# 根因（已取证）：全部发生在启动横幅淡入的 processEvents 重绘期，由 Qt/Windows
#   平台层合成透明分层窗口时反复解码一张带 legacy sRGB 配置文件的内嵌 PNG 触发；
#   libpng 在 C 层直写 fd 2，绕过 Qt 消息处理器与 Python sys.stderr。
#   全仓可被应用读取的 PNG（2 张磁盘图 + ICO 6 帧 + qfluentwidgets/qframelesswindow
#   内嵌资源）经 chunk 级核验均无 iCCP 块 —— 该噪声与 StarDebate 素材/代码无关。
# 处置：只丢弃精确匹配这一行的输出，其余（含真实崩溃/告警）原样透传到真实 stderr。
if sys.platform == "win32" and multiprocessing.current_process().name == "MainProcess":
    try:
        import threading as _thr

        _LIBPNG_ICCP_NOISE = "libpng warning: iCCP: known incorrect sRGB profile"
        _noise_r_fd, _noise_w_fd = os.pipe()
        _noise_real_fd = os.dup(2)
        os.dup2(_noise_w_fd, 2)
        os.close(_noise_w_fd)

        def _filter_libpng_iccp():
            _buf = b""
            _real = os.fdopen(_noise_real_fd, "wb", 0)
            while True:
                try:
                    _chunk = os.read(_noise_r_fd, 4096)
                except OSError:
                    break
                if not _chunk:
                    break
                _buf += _chunk
                while b"\n" in _buf:
                    _line, _buf = _buf.split(b"\n", 1)
                    if _LIBPNG_ICCP_NOISE in _line.decode("utf-8", "replace"):
                        continue  # 丢弃这一行噪声
                    try:
                        _real.write(_line + b"\n")
                        _real.flush()
                    except OSError:
                        return
            if _buf:
                try:
                    _real.write(_buf)
                    _real.flush()
                except OSError:
                    pass

        _thr.Thread(target=_filter_libpng_iccp, daemon=True).start()
    except Exception:
        pass

# ── ★ Windows: 防止 multiprocessing 子进程弹出控制台白窗 ─────────
if sys.platform == "win32":
    _no_console_patched = False
    try:
        import _winapi as _wa
        _orig_wa_CP = _wa.CreateProcess
        _CREATE_NO_WINDOW = 0x08000000

        def _patched_CreateProcess(*args, **kwargs):
            if "creationflags" in kwargs:
                kwargs["creationflags"] = (kwargs["creationflags"] or 0) | _CREATE_NO_WINDOW
            elif len(args) >= 6:
                args = list(args)
                args[5] = (args[5] or 0) | _CREATE_NO_WINDOW
            return _orig_wa_CP(*args, **kwargs)

        _wa.CreateProcess = _patched_CreateProcess
        _no_console_patched = True
    except Exception:
        pass

    if not _no_console_patched:
        try:
            import subprocess as _sp
            _orig_exec = _sp.Popen._execute_child

            def _patched_execute_child(self, args, executable, preexec_fn,
                                        close_fds, pass_fds, cwd, env,
                                        startupinfo, creationflags, shell,
                                        p2cread, p2cwrite, c2pread, c2pwrite,
                                        errread, errwrite, restore_sigmask,
                                        gid, gids, uid, umask, start_new_session):
                creationflags = (creationflags or 0) | 0x08000000
                return _orig_exec(self, args, executable, preexec_fn,
                                   close_fds, pass_fds, cwd, env,
                                   startupinfo, creationflags, shell,
                                   p2cread, p2cwrite, c2pread, c2pwrite,
                                   errread, errwrite, restore_sigmask,
                                   gid, gids, uid, umask, start_new_session)

            _sp.Popen._execute_child = _patched_execute_child
        except Exception:
            pass

    # ★ 隐藏当前进程的控制台窗口
    try:
        import ctypes
        _hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if _hwnd:
            ctypes.windll.user32.ShowWindow(_hwnd, 0)
    except Exception:
        pass

# ── ★ 阶段一：扩展包覆盖引导（必须早于任何业务模块 import）─────────
#   只读清单 + 装 import hook，不依赖 Qt / 项目其他模块
try:
    from workers.extensibility.extension_manager.overlay import bootstrap as _bootstrap_ext_overlay
    _ext_overlay = _bootstrap_ext_overlay()
    if _ext_overlay.enabled_ids or _ext_overlay.skipped:
        print(f"[Extension] 覆盖生效 {len(_ext_overlay.enabled_ids)} 个扩展包，"
              f"跳过 {len(_ext_overlay.skipped)} 个")
except Exception as _ext_boot_err:
    print(f"[Extension] ⚠ 覆盖引导异常（已忽略）: {_ext_boot_err}")

# ── PyQt-SiliconUI 组件（迁入 components/siui/）───────────────────
from components.resources.res_path import get_resource_root
_SIUI_COMPONENTS_DIR = os.path.join(get_resource_root(), "components")
if os.path.isdir(_SIUI_COMPONENTS_DIR) and _SIUI_COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _SIUI_COMPONENTS_DIR)

# ── 日志服务 ─────────────────────────────────────────────────────────
# ── 配置路径统一解析 ──────────────────────────────────────────────
from workers.platform.app_config import ensure_config_dir, get_config_path
from components.resources.res_path import get_resource_root, get_resource_path

from star_debate_log import LogService

# ── PyQt5 ────────────────────────────────────────────────────────────
from PyQt5.QtWidgets import QApplication, QShortcut
from PyQt5.QtCore import Qt, QCoreApplication
from PyQt5.QtGui import QKeySequence, QFontDatabase, QIcon

# ── 更新器软重启检测 ────────────────────────────────────────────────
from workers.platform.updater.update_utils import needs_restart, write_update_state, read_update_state
from workers.platform.updater.update_utils import _MAX_RESTART_LOOP


def _load_harmonyos_font():
    """加载 HarmonyOS Sans SC 字体（注册到 QFontDatabase）。

    与 QSS 中 font-family: "HarmonyOS Sans SC" 保持一致。
    """
    font_dir = os.path.join(get_resource_root(),
                            "style", "font", "HarmonyOS_SansSC")
    font_files = [
        "HarmonyOS_SansSC_Regular.ttf",
    ]
    loaded = 0
    for fn in font_files:
        path = os.path.join(font_dir, fn)
        if os.path.exists(path):
            fid = QFontDatabase.addApplicationFont(path)
            if fid >= 0:
                loaded += 1
    if loaded > 0:
        print(f"[StarDebate] HarmonyOS Sans SC 字体已加载 ({loaded}/{len(font_files)})")


def _apply_global_qss(app: QApplication):
    """应用应用级 QSS（顶层窗口兜底底色 + ToolTip），颜色跟随当前主题。"""
    from components.theme.app_qss import apply_app_qss

    apply_app_qss(app)


def _emergency_force_quit(app: QApplication):
    """紧急强制退出：先尝试正常退出，3 秒后仍不退出则 os._exit()。"""
    print("[StarDebate] ⚠ 紧急退出触发 (Alt+F4)...")
    try:
        app.quit()
    except Exception:
        pass
    from PyQt5.QtCore import QTimer
    def _force_kill():
        os._exit(1)
    QTimer.singleShot(3000, _force_kill)


def _load_log_settings() -> dict:
    config_path = get_config_path("config/log_settings.json")
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        from workers.diagnostics.debug_console.log_config import migrate_log_settings
        return migrate_log_settings(cfg)
    except Exception:
        return {}


def _save_log_settings(cfg: dict) -> bool:
    config_path = get_config_path("config/log_settings.json")
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


# ════════════════════════════════════════════════════════════════════════
#  启动横幅（A′：尽早显示）
# ════════════════════════════════════════════════════════════════════════

def _read_banner_version() -> str:
    """读取 config.json 的版本号（供启动横幅右下角显示）。"""
    try:
        with open(get_config_path("config/config.json"), "r",
                  encoding="utf-8") as f:
            return json.load(f).get("version", "1.0.0")
    except Exception:
        return "1.0.0"


def _create_startup_banner(version: str = None):
    """创建并淡入启动横幅；失败返回 None（绝不允许横幅问题阻断启动）。

    显示时机：调用方在 QApplication 创建后立即调用，早于 LogService
    子进程启动与就绪等待，避免这段等待期间桌面毫无反馈。
    """
    try:
        from workers.platform.startup_banner import StartupBanner
        banner = StartupBanner(version=version or _read_banner_version())
        banner.show_with_fade()
        return banner
    except Exception as e:
        print(f"[StarDebate] ⚠ 启动横幅创建失败（已忽略）: {e}")
        return None


# ════════════════════════════════════════════════════════════════════════
#  _start_window — 创建主窗口并进入事件循环（每轮软重启调用一次）
# ════════════════════════════════════════════════════════════════════════

def _start_window(app: QApplication, log_queue, log_path: str,
                  log_settings: dict, restart_count: int = 0,
                  banner=None) -> int:
    """创建 StarDebateApp → 显示 → 事件循环 → 返回退出码。

    每轮软重启调用一次，QApp 和 LogService 由外部创建。

    Args:
        banner: 首轮由 main_loop() 提前创建、已推进到 4/7 的启动横幅；
                软重启时传 None（旧横幅已随上一轮淡出关闭），此处新建。
    """
    # ── ★ 确保持久化配置目录存在（首次自动复制默认配置）─────────
    ensure_config_dir()

    # ── 横幅兜底：首轮创建失败或软重启（旧横幅已淡出）时在此重建 ──
    if banner is None:
        banner = _create_startup_banner()
        if banner is not None:
            if restart_count == 0:
                banner.set_progress(1, 7, "正在初始化应用环境...")
                banner.set_progress(2, 7, "正在加载字体与样式...")
                banner.set_progress(3, 7, "正在初始化渲染器...")
                banner.set_progress(4, 7, "日志服务已启动...")
            else:
                banner.set_progress(1, 7, "正在重新加载...")
                banner.set_progress(2, 7, "正在配置环境...")
                banner.set_progress(3, 7, "正在初始化渲染器...")
                banner.set_progress(4, 7, "日志服务已就绪")

    # ── 阶段 5/7：创建主窗口 ──────────────────────────────────────
    if banner is not None:
        banner.set_progress(5, 7, "正在加载功能模块...")
    from StarDebate_app import StarDebateApp
    window = StarDebateApp(log_queue, log_path, log_settings,
                           startup_banner=banner)

    # ── 全局紧急退出快捷键（Alt+F4）───────────────────────────────
    _emergency_quit = QShortcut(QKeySequence(QKeySequence.Quit), window,
                                context=Qt.ApplicationShortcut)
    _emergency_quit.activated.connect(lambda: _emergency_force_quit(app))

    # ── 关闭横幅 → 显示主窗口 ────────────────────────────────────
    if banner is not None:
        banner.fade_out_and_close()
    window.show()

    # ── 进入事件循环 ──────────────────────────────────────────────
    exit_code = app.exec_()
    return exit_code


# ════════════════════════════════════════════════════════════════════════
#  _cleanup_log — 正常退出时清理日志
# ════════════════════════════════════════════════════════════════════════

def _cleanup_log(log_path: str):
    """正常退出时根据设置决定是否删除日志文件。"""
    keep_normal_exit_log = False
    try:
        exit_cfg = _load_log_settings()
        keep_normal_exit_log = exit_cfg.get("log_service", {}).get(
            "keep_normal_exit_log", False)
    except Exception:
        pass

    if log_path and os.path.isfile(log_path) and not keep_normal_exit_log:
        try:
            os.remove(log_path)
            print(f"[StarDebate] 正常退出，已删除日志: {os.path.basename(log_path)}")
        except OSError as e:
            print(f"[StarDebate] 删除日志失败: {e}")
    elif log_path and os.path.isfile(log_path) and keep_normal_exit_log:
        print(f"[StarDebate] 已保留日志: {os.path.basename(log_path)}")
        reset_cfg = _load_log_settings()
        reset_cfg.setdefault("log_service", {})["keep_normal_exit_log"] = False
        _save_log_settings(reset_cfg)


def _safe_close_all_windows(app: QApplication):
    """安全关闭所有顶级窗口（软重启专用）。

    解决的问题：
    1. app.quit() 只终止事件循环（exec_() 返回），不会关闭/隐藏 QWidget
    2. 模态对话框（如 SettingsDialog.exec_()）在 quit 后状态不一致，
       close() 可能被阻塞或无效
    3. 父窗口可能因子窗口存在而拒绝关闭
    4. 单次 processEvents() 无法处理完整的异步关闭链

    策略：
    ① 先 hide() 所有非 QApplication 顶级窗口 → 立即隐藏视觉
    ② 按从子到父的顺序 close() → 避免父等子的问题
    ③ 多轮 processEvents() + deleteLater() → 彻底清理 Qt 对象树
    """
    from PyQt5.QtWidgets import QDialog

    # ── 第 1 步：立即隐藏所有窗口（防止视觉双窗）───────────────────
    all_widgets = [w for w in app.topLevelWidgets()
                   if not isinstance(w, QApplication)]
    for w in all_widgets:
        try:
            if w.isVisible():
                w.hide()
        except Exception:
            pass

    # ── 第 2 步：按正确顺序关闭（子窗口/对话框先于主窗口）───────────
    # QDialog / 弹窗类优先关闭
    dialogs = [w for w in all_widgets if isinstance(w, QDialog)]
    others = [w for w in all_widgets if not isinstance(w, QDialog)]

    for w in dialogs + others:
        try:
            # 对模态对话框：先 reject 再 close（确保内部状态一致）
            if isinstance(w, QDialog) and hasattr(w, 'reject'):
                try:
                    w.reject()
                except Exception:
                    pass
            w.close()
        except Exception:
            pass

    # ── 第 3 步：多轮事件处理 + 强制清理 ────────────────────────────
    # 关闭事件链是异步的，需要多次处理才能完成
    for _ in range(5):
        app.processEvents()

    # 对仍存活的 widget 发送 deleteLater（标记为待删除）
    remaining = [w for w in app.topLevelWidgets()
                 if not isinstance(w, QApplication)]
    for w in remaining:
        try:
            w.deleteLater()
        except Exception:
            pass

    # 最终一轮事件处理，确保 deleteLater 被执行
    for _ in range(3):
        app.processEvents()

    closed_count = len(all_widgets)
    print(f"[StarDebate] 已关闭 {closed_count} 个旧窗口 ("
          f"{len(dialogs)} 对话框, {len(others)} 其他)")


def _reset_global_singletons():
    """重置所有全局单例（软重启专用）。

    问题：旧窗口关闭后，以下全局单例仍持有旧窗口引用：
    - UndoCoordinator._instance → 旧的 _mw / _edit_menu / _stacks
    - ShortcutManager._instance → 旧的 _window + 旧 QShortcut 绑定
    - PluginManager._manager → 插件持有旧上下文
    - _safe_api (plugin_manager 模块) → 旧 API 实例

    新窗口创建时这些单例不会重建（instance() 返回旧实例），
    导致功能异常。
    """
    # ── 1. 重置撤销协调器 ────────────────────────────────────────
    try:
        from components.undo.undo_coordinator import UndoCoordinator
        if UndoCoordinator._instance is not None:
            old = UndoCoordinator._instance
            old._mw = None
            old._edit_menu = None
            old._current_undo_action = None
            old._current_redo_action = None
            old._stacks.clear()
            old._active_panel_id = None
            print("[StarDebate] 已重置 UndoCoordinator")
    except Exception as e:
        print(f"[StarDebate] ⚠ 重置 UndoCoordinator 失败: {e}")

    # ── 2. 重置快捷键管理器 ──────────────────────────────────────
    try:
        from workers.shell.shortcuts import ShortcutManager
        if ShortcutManager._instance is not None:
            # 清除所有旧快捷键绑定
            for sid, shortcut in list(ShortcutManager._instance._active_shortcuts.items()):
                try:
                    shortcut.disconnect()
                    shortcut.deleteLater()
                except Exception:
                    pass
            ShortcutManager._instance._active_shortcuts.clear()
            ShortcutManager._instance._window = None
            ShortcutManager._instance._shortcuts.clear()
            # ★ 关键：重置单例标志，让新窗口重新初始化
            ShortcutManager._instance = None
            print("[StarDebate] 已重置 ShortcutManager")
    except Exception as e:
        print(f"[StarDebate] ⚠ 重置 ShortcutManager 失败: {e}")

    # ── 3. 清理插件系统全局状态 ─────────────────────────────────
    try:
        from workers.extensibility.plugin_manager import get_manager, set_api, _safe_api
        mgr = get_manager()
        if mgr is not None:
            # 确保所有插件已禁用（closeEvent 中已处理，此处保险）
            for plugin in list(mgr.get_plugins().values()):
                try:
                    if hasattr(plugin, 'enabled') and plugin.enabled:
                        plugin.disable()
                except Exception:
                    pass
            # 不销毁 PluginManager 本身（它是模块级单例，
            # 新窗口的 __init__ 会重新 enable_all_default）
        # 清除全局 API 引用（新窗口会重新 set_api）
        import workers.extensibility.plugin_manager as _pm
        _pm._safe_api = None
        print("[StarDebate] 已清理插件系统全局状态")
    except Exception as e:
        print(f"[StarDebate] ⚠ 清理插件系统失败: {e}")

    # ── 4. 清理 SVG 渲染器缓存（图标可能因主题变更而失效）──────
    try:
        from components.graphics.svg_renderer import SvgRenderer
        SvgRenderer.clear_cache()
        print("[StarDebate] 已清理 SVG 渲染器缓存")
    except Exception as e:
        print(f"[StarDebate] ⚠ 清理 SVG 缓存失败: {e}")

    # ── 5. 重置扩展包管理器（overlay/hook 保持，manager 单例重建）──
    try:
        from workers.extensibility.extension_manager import reset_manager
        reset_manager()
        print("[StarDebate] 已重置 ExtensionManager")
    except Exception as e:
        print(f"[StarDebate] ⚠ 重置 ExtensionManager 失败: {e}")


# ════════════════════════════════════════════════════════════════════════
#  main_loop — 外层循环：单次创建 QApp + LogService，内层重建窗口
# ════════════════════════════════════════════════════════════════════════

def main_loop():
    """主循环：管理软重启生命周期。

    QApplication 和 LogService 在此一次性创建，跨软重启保持运行。
    _start_window() 在循环内每次重启时调用，创建新的 StarDebateApp。

    更新流程：
      1. 用户确认更新后，update manager 覆盖文件
      2. QApplication.quit() 退出事件循环
      3. 此处检测到 needs_restart() → 关闭旧窗口 → 重新 _start_window()
      4. 新 StarDebateApp 检测到 "restarting" 状态 → 显示成功通知
    """
    project_root = get_resource_root()
    # 上次修复若异常终止，活动标记只用于互斥；新进程启动时允许重新检查。
    try:
        os.remove(os.path.join(project_root, "_update_staging", "integrity.active"))
    except OSError:
        pass
    log_settings = _load_log_settings()
    service_cfg = log_settings.get("log_service", {})
    auto_clean_enabled = service_cfg.get("auto_clean", True)

    # ── ① 创建进程间通信队列（仅一次）─────────────────────────────
    # 日志队列有界（上限 10000）：满载时 LogClient 丢弃 DEBUG/INFO 并计数，
    # 关键级别降级为应急直写，防止消费者变慢时 feeder 线程无限堆积内存。
    log_queue = multiprocessing.Queue(maxsize=10000)
    result_queue = multiprocessing.Queue()

    # ── ② 创建 QApplication（仅一次）──────────────────────────────
    # QWebEngine 要求：在 Q(Gui)Application 构造前设置共享 OpenGL 上下文
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setApplicationName("StarDebate")
    app.setWindowIcon(QIcon("icon/common/main.png"))
    app.setQuitOnLastWindowClosed(True)

    # ── ★ A′：横幅尽早显示 ────────────────────────────────────────
    #    改造前横幅在 _start_window() 内创建，而该函数要等 LogService
    #    就绪后才被调用，导致解压完成后的全部等待期桌面无任何反馈。
    #    字体须先加载：横幅标签的 font-family 指向 HarmonyOS Sans SC，
    #    字体未注册时 Qt 会回退到系统字体且事后不会自动重绘。
    _apply_global_qss(app)
    _load_harmonyos_font()

    banner = _create_startup_banner()
    if banner is not None:
        banner.set_progress(1, 7, "正在初始化应用环境...")
        banner.set_progress(2, 7, "正在加载字体与样式...")

    # ── ③ 初始化 SVG 渲染器（仅一次）─────────────────────────────
    if banner is not None:
        banner.set_progress(3, 7, "正在初始化渲染器...")
    from components.graphics.svg_renderer import SvgRenderer
    SvgRenderer.init(project_root)

    # ── ④ 启动 LogService 独立进程（仅一次）───────────────────────
    #    EXE 版该子进程 spawn 需重新引导解释器，是此处主要耗时来源；
    #    横幅已在上方显示，等待期用户可见真实阶段文案。
    if banner is not None:
        banner.set_progress(4, 7, "正在启动日志服务...")
    log_service = LogService(project_root, log_queue, result_queue,
                             auto_clean_enabled=auto_clean_enabled)
    log_service.start()

    # ── 等待 LogService 初始化 ─────────────────────────────────────
    log_path = ""
    try:
        result = result_queue.get(timeout=15)
        log_path = result.get("log_path", "")
        status = result.get("status", "error")
        if status == "error":
            print(f"[StarDebate] LogService 初始化失败: {result.get('error', '未知错误')}")
            log_path = ""
        else:
            print(f"[StarDebate] LogService 就绪 → {log_path}")
    except Exception as e:
        print(f"[StarDebate] LogService 初始化超时: {e}")
        log_path = ""

    # ── 软重启循环 ─────────────────────────────────────────────────
    restart_count = 0
    exit_code = 0

    while restart_count < _MAX_RESTART_LOOP:
        # 首次运行 / 软重启后重新创建主窗口
        # 首轮沿用 main_loop 已显示的横幅；软重启时横幅已淡出，传 None 重建
        exit_code = _start_window(app, log_queue, log_path, log_settings,
                                  restart_count=restart_count,
                                  banner=banner if restart_count == 0 else None)

        # 检测是否需要软重启（更新与完整性修复使用独立标记）
        update_restart = needs_restart()
        integrity_flag = os.path.join(project_root, "backups", "_integrity_restart.flag")
        integrity_restart = os.path.isfile(integrity_flag)
        if update_restart or integrity_restart:
            restart_count += 1
            print(f"[StarDebate] 软重启 #{restart_count}/{_MAX_RESTART_LOOP}")

            if update_restart:
                # 更新状态仅供更新完成通知使用，完整性修复不写该状态。
                state = read_update_state()
                state["status"] = "restarting"
                state["restart_count"] = restart_count
                write_update_state(state)
            if integrity_restart:
                try:
                    os.remove(integrity_flag)
                except OSError:
                    pass

            # ★ 关闭旧窗口（避免双窗口问题）
            # app.quit() 只让 exec_() 返回，不会销毁/隐藏 QWidget
            _safe_close_all_windows(app)

            # ★ 重置全局单例（旧窗口引用必须清除）
            _reset_global_singletons()
            continue

        # 正常退出
        break

    if restart_count >= _MAX_RESTART_LOOP:
        print(f"[StarDebate] ⚠ 已达到最大重启次数 ({_MAX_RESTART_LOOP})，停止尝试")

    # ── LogService 退出清理（仅一次）───────────────────────────────
    print("[StarDebate] 正在关闭...")
    log_service.join(timeout=8)
    if log_service.is_alive():
        print("[StarDebate] LogService 未及时退出，强制终止")
        log_service.terminate()
        log_service.join(timeout=3)

    _cleanup_log(log_path)
    print(f"[StarDebate] 退出码: {exit_code}")
    sys.exit(exit_code)


# ============================================================================
# 程序入口
# ============================================================================
if __name__ == "__main__":
    multiprocessing.freeze_support()  # Windows spawn 模式必需
    main_loop()
