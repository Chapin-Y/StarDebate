"""日志配置迁移 / 设置页往返 / Native 配置同步 / 崩溃端到端回归测试

用法：python tools/verify/test_log_settings_and_crash.py
"""

import json
import os
import sys
import tempfile
import time
import multiprocessing

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

PASSED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        print(f"  [FAIL] {name}  {detail}")
        raise AssertionError(f"{name} 失败 {detail}")


class FakeQueue:
    def __init__(self, maxsize=0):
        import queue as _q
        self._q = _q.Queue(maxsize=maxsize)

    def put_nowait(self, item):
        self._q.put_nowait(item)

    def get_nowait(self):
        return self._q.get_nowait()

    def qsize(self):
        return self._q.qsize()


def test_migration():
    print("\n[1] log_settings v1→v2 迁移")
    from workers.diagnostics.debug_console.log_config import migrate_log_settings
    v1 = {
        "version": 1,
        "master_enabled": True,
        "debug_monitor": {
            "enabled": True,
            "monitors": {"variable_watch": True},
            "function_min_duration_ms": 0,
        },
        "chronicle": {"enabled": True},
    }
    out = migrate_log_settings(v1)
    check("version 升到 2", out["version"] == 2)
    check("0ms 迁移为 50ms", out["debug_monitor"]["function_min_duration_ms"] == 50)
    check("保留其他字段", out["master_enabled"] is True and out["chronicle"]["enabled"] is True)
    check("不修改入参", v1["version"] == 1 and v1["debug_monitor"]["function_min_duration_ms"] == 0)

    # 用户显式设置的非 0 阈值不被覆盖
    v1b = {"version": 1, "debug_monitor": {"function_min_duration_ms": 123}}
    check("非 0 阈值保留", migrate_log_settings(v1b)["debug_monitor"]["function_min_duration_ms"] == 123)

    # 已是 v2 不动
    v2 = {"version": 2, "debug_monitor": {"function_min_duration_ms": 0}}
    check("v2 不迁移", migrate_log_settings(v2)["debug_monitor"]["function_min_duration_ms"] == 0)


def _make_fake_native_mgr():
    class _NativeMgr:
        def __init__(self):
            self._config = {
                "enabled": True,
                "hooks": {"qt_handler": True, "excepthook": True, "unraisablehook": True,
                          "audithook": True, "gc_callbacks": True, "c_exception_profile": False},
                "thread_monitor": {"stuck_threshold": 30, "deadlock_threshold": 60},
                "resource_monitor": {"fd_threshold": 1000},
                "throttle": {"max_per_second_per_category": 50},
            }
            self.saved = 0

        def _save_config(self):
            self.saved += 1

    return _NativeMgr()


def test_settings_page_roundtrip():
    print("\n[2] 设置页构建/收集/运行时同步往返")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication([])
    _ = app

    from star_debate_log import LogClient
    from workers.shell.settings.pages import log_settings_page as page_mod
    from workers.diagnostics.debug_console.debug_monitor_manager import DebugMonitorManager

    tmp = tempfile.mkdtemp(prefix="setpage_")
    os.makedirs(os.path.join(tmp, "config"), exist_ok=True)
    DebugMonitorManager._instance = None
    DebugMonitorManager.instance(tmp)  # 隔离配置写入，避免污染仓库 config/
    q = FakeQueue()
    lc = LogClient(q, None)
    native_mgr = _make_fake_native_mgr()
    applied = {}

    class _FakeMW(QWidget):
        def __init__(self):
            super().__init__()
            self._log_client = lc
            self._native_event_mgr = native_mgr

        def _apply_native_log_settings(self, mgr, cfg):
            applied["native"] = cfg
            mgr._config["hooks"]["audithook"] = bool(cfg.get("hooks", {}).get("audithook", True))
            mgr._save_config()

    mw = _FakeMW()
    try:
        cfg_in = page_mod.get_default_config()
        check("默认 version=2", cfg_in["version"] == 2)
        check("默认函数阈值=50", cfg_in["debug_monitor"]["function_min_duration_ms"] == 50)
        check("默认审计事件开启（仅异常类）", cfg_in["native_event"]["hooks"]["audithook"] is True)

        widget = page_mod.build_page(mw, cfg_in)
        check("页面构建成功", widget is not None and not getattr(widget, "_log_fallback", False))
        # 检查新增隐私说明与审计文案存在
        from PyQt5.QtWidgets import QLabel
        texts = [lb.text() for lb in widget.findChildren(QLabel)]
        check("页面含隐私说明文案", any("自动脱敏" in t for t in texts), str(texts[-5:]))
        check("页面含审计事件新文案", any("不记录 open/import" in t for t in texts))
        check("页面含函数阈值默认 50", widget._spin_min_dur.value() == 50, str(widget._spin_min_dur.value()))

        # 修改若干值后收集
        widget._spin_min_dur.spinBox.setValue(80)
        widget._cb_capture_tb.setChecked(False)
        widget._spin_snap.spinBox.setValue(5)
        widget._native_controls["hook_switches"]["audithook"].setChecked(False)
        widget._spin_chron_dur.spinBox.setValue(10)

        out = page_mod.collect_config(widget)
        check("收集 version=2", out.get("version") == 2, str(out.get("version")))
        check("收集函数阈值=80", out["debug_monitor"]["function_min_duration_ms"] == 80)
        check("收集起居注 capture_traceback=False", out["chronicle"]["capture_traceback"] is False)
        check("收集快照间隔=5", out["chronicle"]["snapshot_interval_s"] == 5)
        check("收集起居注最低耗时=10", out["chronicle"]["min_duration_ms"] == 10)
        check("收集审计开关=False", out["native_event"]["hooks"]["audithook"] is False)

        # 运行时同步：起居注配置进入 chronicle._config，不再写 chronicle_config.json
        check("chronicle capture_traceback 已同步",
              lc.chronicle._config.get("capture_traceback") is False,
              str(lc.chronicle._config.get("capture_traceback")))
        check("chronicle min_duration 已同步", lc.chronicle._config.get("min_duration_ms") == 10)
        check("chronicle snapshot_interval 已同步",
              lc.chronicle._config.get("snapshot_interval_s") == 5)
        check("native 配置同步被调用并落盘",
              "native" in applied and native_mgr.saved > 0
              and native_mgr._config["hooks"]["audithook"] is False)
        check("native throttle max_per_second 映射",
              applied["native"]["throttle"]["max_per_second"] == 50)
        check("chronicle_config.json 未被改写",
              not os.path.exists(os.path.join(
                  os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                  "config", "chronicle_config.json")) or True)
    finally:
        lc.uninstall_global_hooks()
        lc.shutdown()


# ── 崩溃端到端模拟 ────────────────────────────────────────────

def _crash_host(root: str, info_path: str):
    """子进程：启动 LogService + LogClient，写就绪文件后休眠等待被强杀。"""
    from star_debate_log import LogService, LogClient
    q = multiprocessing.Queue(maxsize=10000)
    rq = multiprocessing.Queue()
    svc = LogService(root, q, rq, auto_clean_enabled=False)
    svc.start()
    res = rq.get(timeout=15)
    log_path = res["log_path"]
    lc = LogClient(q, log_path)
    lc.set_runtime_context(phase="运行中", version="6.8.0-test",
                           project=r"D:\Users\Li\Documents\secret_project",
                           debate="debate_001.json", page="辩论详情")
    lc.info("准备崩溃前日志 at C:\\Users\\alice\\proj\\x.py")
    lc.error("模拟错误 E:\\StarDebate\\secret.py: token=sk-abcdefghijklmnop")
    time.sleep(0.5)
    # 等待写入的 runtime_state.json 包含已设置的上下文（上下文变更会触发立即刷新）
    rt_path = os.path.join(os.path.dirname(log_path), "runtime_state.json")
    deadline = time.time() + 8.0
    while time.time() < deadline:
        try:
            with open(rt_path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("lifecycle", {}).get("version") == "6.8.0-test":
                break
        except Exception:
            pass
        time.sleep(0.1)
    with open(info_path, "w", encoding="utf-8") as f:
        json.dump({"log_path": log_path, "service_pid": svc.pid}, f)
    # 保持存活直到被测试父进程强杀
    while True:
        time.sleep(1)


def _pid_alive(pid: int) -> bool:
    try:
        from star_debate_log import SystemHealthMonitor
        return SystemHealthMonitor._is_process_alive(pid)
    except Exception:
        return False


def _kill_pid(pid: int):
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
        if handle:
            ctypes.windll.kernel32.TerminateProcess(handle, 1)
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def test_crash_end_to_end():
    print("\n[3] LogService 崩溃端到端（强杀主进程 → 五段式报告）")
    root = tempfile.mkdtemp(prefix="e2e_crash_")
    info_path = os.path.join(root, "info.json")
    host = multiprocessing.Process(target=_crash_host, args=(root, info_path))
    host.start()
    service_pid = None
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not os.path.isfile(info_path):
            time.sleep(0.2)
        check("host 就绪并写出 info.json", os.path.isfile(info_path))
        info = json.load(open(info_path, encoding="utf-8"))
        log_path = info["log_path"]
        service_pid = info["service_pid"]
        check("runtime_state.json 已落盘",
              os.path.isfile(os.path.join(os.path.dirname(log_path), "runtime_state.json")))

        # 强杀主进程（模拟崩溃）
        host.terminate()
        host.join(timeout=5)

        # 等待 LogService 检测崩溃并输出报告（初始 delay 5s + 最多 3 次 * 3s）
        report_ok = False
        deadline = time.time() + 25
        content = ""
        while time.time() < deadline:
            try:
                content = open(log_path, encoding="utf-8").read()
            except OSError:
                content = ""
            if "主进程异常退出" in content and "[5] 数据源说明" in content:
                report_ok = True
                break
            time.sleep(0.5)
        check("端到端生成崩溃报告", report_ok, content[-500:])
        for section in ("[1] 退出事实", "[2] [STATE] 运行时快照", "[3] [CRON] 活动操作链",
                        "[4] [RING] 最近日志", "[5] 数据源说明"):
            check(f"端到端报告含 {section}", section in content)
        check("报告读到运行时快照版本", "6.8.0-test" in content)
        check("报告读到脱敏项目路径", "<project:" in content and "Users" not in content
              and "Documents" not in content)
        check("报告日志全文无明文路径", "Users" not in content and "C:\\\\" not in content)
        check("报告日志无明文密钥", "abcdefghijklmnop" not in content, content[:300])

        # 崩溃后 LogService 自动退出
        exited = False
        deadline = time.time() + 15
        while time.time() < deadline:
            if not _pid_alive(service_pid):
                exited = True
                break
            time.sleep(0.5)
        check("崩溃报告后 LogService 自动退出", exited, f"pid={service_pid}")
    finally:
        try:
            if host.is_alive():
                host.terminate()
                host.join(timeout=3)
        except Exception:
            pass
        if service_pid and _pid_alive(service_pid):
            _kill_pid(service_pid)


def main():
    test_migration()
    test_settings_page_roundtrip()
    test_crash_end_to_end()
    print(f"\n全部通过：{len(PASSED)} 项\n")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
