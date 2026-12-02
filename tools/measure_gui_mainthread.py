"""真实 GUI 环境下主线程逐阶段打点（自动退出）。

用法：
    .venv\\Scripts\\python.exe tools\\measure_gui_mainthread.py > tools\\gui_mainthread.txt 2>&1

不修改业务代码，通过 monkey-patch 包裹关键函数，按主线程墙钟时间记录。
"""
import os
import sys
import time
import threading
import multiprocessing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

T0 = time.perf_counter()
records = []


def rec(label, suffix=""):
    if threading.current_thread().name != "MainThread":
        return
    elapsed = (time.perf_counter() - T0) * 1000
    line = f"{label:52s} @ {elapsed:8.1f} ms  {suffix}"
    records.append((elapsed, line))
    print(line, flush=True)


def wrap(obj, name, label=None):
    orig = getattr(obj, name)
    if not callable(orig):
        return

    def wrapper(*a, **kw):
        t = time.perf_counter()
        r = orig(*a, **kw)
        if threading.current_thread().name == "MainThread":
            dt = (time.perf_counter() - t) * 1000
            line = f"  [stage] {label or name:44s} {dt:8.1f} ms"
            records.append(((time.perf_counter() - T0) * 1000, line))
            print(line, flush=True)
        return r

    setattr(obj, name, wrapper)


def run():
    rec(">>> script start")

    from components.resources.res_path import get_resource_root
    siui_dir = os.path.join(get_resource_root(), "components")
    if os.path.isdir(siui_dir) and siui_dir not in sys.path:
        sys.path.insert(0, siui_dir)

    from PyQt5.QtWidgets import QApplication, QMainWindow
    from PyQt5.QtCore import QTimer

    wrap(QApplication, "__init__", "QApplication.__init__")
    import StarDebate
    wrap(StarDebate, "_load_harmonyos_font")
    wrap(StarDebate, "_apply_global_qss")
    wrap(StarDebate, "_start_window")

    import StarDebate_app
    from StarDebate_app import StarDebateApp
    wrap(StarDebateApp, "__init__", "StarDebateApp.__init__")
    wrap(StarDebateApp, "_safe_init", "_safe_init(each mgr)")
    for m in ("_setup_ui", "_init_native_events", "_init_chronicle",
              "_init_monitor_manager", "_init_crash_monitor", "_init_shortcuts",
              "_apply_log_settings", "_init_logging_startup"):
        if hasattr(StarDebateApp, m):
            wrap(StarDebateApp, m)

    try:
        from workers.extensibility.plugin_manager import PluginManager
        wrap(PluginManager, "enable_all_default")
    except Exception:
        pass
    try:
        from workers.extensibility.extension_manager import ExtensionManager
        wrap(ExtensionManager, "load_enabled")
    except Exception:
        pass
    try:
        from workers.platform.app_config import AppConfigManager
        wrap(AppConfigManager, "apply_style")
        wrap(AppConfigManager, "auto_load_last_project")
    except Exception:
        pass
    try:
        from workers.shell.welcome_guide import WelcomeGuideManager
        wrap(WelcomeGuideManager, "inject_into_centre_stack")
    except Exception:
        pass
    try:
        from components.graphics.svg_renderer import SvgRenderer
        wrap(SvgRenderer, "init")
    except Exception:
        pass

    orig_show = QMainWindow.show

    def patched_show(self):
        if isinstance(self, StarDebateApp):
            rec(">>> window.show() called")
            QTimer.singleShot(300, QApplication.quit)
        return orig_show(self)

    QMainWindow.show = patched_show

    rec(">>> patches installed, entering main_loop()")
    StarDebate.main_loop()
    rec(">>> main_loop() returned")

    print("\n=== 阶段耗时排行 ===", flush=True)
    for _, line in sorted(records, key=lambda x: x[0]):
        print(line, flush=True)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run()
