"""验证启动优化效果与延迟样式正确性（真实 GUI，自动退出）。

用法：
    .venv\\Scripts\\python.exe tools\\verify_startup_optimization.py > tools\\verify_startup.txt 2>&1
"""
import os
import sys
import time
import multiprocessing

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)


def run():
    from components.resources.res_path import get_resource_root
    siui_dir = os.path.join(get_resource_root(), "components")
    if os.path.isdir(siui_dir) and siui_dir not in sys.path:
        sys.path.insert(0, siui_dir)

    from PyQt5.QtWidgets import QApplication, QMainWindow
    from PyQt5.QtCore import QTimer
    app = QApplication(sys.argv)

    from star_debate_log import LogService
    log_queue = multiprocessing.Queue()
    result_queue = multiprocessing.Queue()
    log_service = LogService(ROOT, log_queue, result_queue, auto_clean_enabled=True)
    log_service.start()
    try:
        result_queue.get(timeout=15)
    except Exception:
        pass

    from StarDebate_app import StarDebateApp

    orig_show = QMainWindow.show

    def patched_show(self):
        if isinstance(self, StarDebateApp):
            QTimer.singleShot(500, QApplication.quit)
        return orig_show(self)

    QMainWindow.show = patched_show

    T0 = time.perf_counter()
    window = StarDebateApp(log_queue, "", {}, startup_banner=None)
    t_construct = (time.perf_counter() - T0) * 1000
    window.show()
    app.processEvents()
    t_total = (time.perf_counter() - T0) * 1000

    print(f"构造: {t_construct:.1f} ms", flush=True)
    print(f"构造+show: {t_total:.1f} ms", flush=True)

    # 验证延迟样式应用器
    applier = getattr(window, "_deferred_style_applier", None)
    if applier:
        print(f"延迟样式规则数: {len(applier._rules)}", flush=True)
        print(f"已应用控件数: {len(applier._applied_widgets)}", flush=True)
        applied_names = [n for _, n in applier._applied_widgets]
        print(f"已应用规则: {sorted(applied_names)}", flush=True)
    else:
        print("ERROR: 延迟样式应用器未创建", flush=True)

    # 验证核心面板样式
    for attr, name in [("_train_mgr", "trainingPanel"),
                       ("_welcome_guide_mgr", "welcomeGuidePanel")]:
        mgr = getattr(window, attr, None)
        print(f"{attr}: {'OK' if mgr else 'MISSING'}", flush=True)

    # 模拟打开训练面板，验证 Show 事件触发延迟样式应用
    if applier:
        train_mgr = getattr(window, "_train_mgr", None)
        if train_mgr and getattr(train_mgr, "_panel", None):
            train_mgr._panel.setVisible(True)
            app.processEvents()
            applied_names = [n for _, n in applier._applied_widgets]
            has_training = "trainingPanel" in applied_names
            print(f"训练面板 Show 后样式应用: {'OK' if has_training else 'FAIL'}", flush=True)
            print(f"已应用规则: {sorted(applied_names)}", flush=True)
            print(f"训练面板 stylesheet 长度: {len(train_mgr._panel.styleSheet())}", flush=True)

    try:
        log_service.terminate()
        log_service.join(timeout=2)
    except Exception:
        pass


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run()
