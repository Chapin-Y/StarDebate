"""起居注自动注入钩子 — 运行时 monkey-patch (v2.0.0)
============================================================================
v2.0.0 新增:
  ★ Qt message handler 注入 — 拦截 Qt C++ 层 qWarning/qCritical/qFatal
  ★ Worker 线程异常钩子 — 捕获 QThread Worker 中未处理的异常
  ★ 全局 sys.excepthook 注册 — 由 LogClient 初始化时自动安装

不修改任何源文件，在 StarDebate 启动时注入钩子：
  1. 插件加载/卸载 (PluginInfo.enable/disable)
  2. API 调用 (monitored_api_post)
  3. AI 调用 (PluginSafeAPI.call_ai)
  4. ★ Qt 内部消息 (qInstallMessageHandler)
  5. ★ Worker 线程保护 (QThread Worker)

所有钩子保存原始引用，uninstall_chronicle() 可完全恢复。
============================================================================
"""

import ast
import importlib
import os
import sys
import traceback


# ── Worker 展示名映射（中文短名 + 内部标识进 metadata）─────────
WORKER_DISPLAY_NAMES = {
    "AnalysisWorker": "AI分析",
    "AIExpandWorker": "AI扩写",
    "AIFrameworkWorker": "AI生成框架",
    "AISpeechWriterWorker": "话术撰写",
    "CrossExaminationWorker": "模拟质询",
    "AcceptExaminationWorker": "模拟接质",
    "TrainingQuestionWorker": "训练出题",
    "TrainingEvalWorker": "训练评估",
    "DebateExerciseTopicWorker": "练习题生成",
    "DebateExerciseOpponentWorker": "练习模拟",
    "DebateExerciseEvalWorker": "练习评估",
    "AIExportWorker": "资料AI总结导出",
    "StorageScanWorker": "存储扫描",
    "StorageCleanWorker": "清理存储",
    "VCSWorker": "版本管理",
    "VCSSyncWorker": "版本同步",
    "APITestWorker": "API测试",
    "DiffDownloadWorker": "更新下载",
    "ManifestScanWorker": "更新清单扫描",
    "IntegrityCheckWorker": "完整性校验",
    "IntegrityRepairWorker": "完整性修复",
}
# 低频/平台类操作：只记录失败或 >1s 的成功
SLOW_ONLY_WORKERS = {
    "TrainingQuestionWorker", "TrainingEvalWorker",
    "DebateExerciseTopicWorker", "DebateExerciseOpponentWorker",
    "DebateExerciseEvalWorker",
    "StorageScanWorker", "StorageCleanWorker",
    "VCSWorker", "VCSSyncWorker", "APITestWorker",
    "DiffDownloadWorker", "ManifestScanWorker",
    "IntegrityCheckWorker", "IntegrityRepairWorker",
}

_WORKER_SCAN_ROOTS = ("workers",)
_WORKER_EXCLUDE_PARTS = {"Packaged", "diagnostics", "__pycache__"}


def _discover_worker_classes() -> list:
    """自动扫描 workers/ 下的 Worker/Thread 类（AST，不导入模块）。

    Returns:
        [(module_path, class_name), ...]
    """
    targets = []
    try:
        from components.resources.res_path import get_resource_root
        app_root = get_resource_root()
    except Exception:
        app_root = os.getcwd()

    for root_name in _WORKER_SCAN_ROOTS:
        base = os.path.join(app_root, root_name)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames
                if d not in _WORKER_EXCLUDE_PARTS
            ]
            for fname in filenames:
                if not fname.endswith(".py") or fname == "__init__.py":
                    continue
                fpath = os.path.join(dirpath, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        tree = ast.parse(f.read(), filename=fpath)
                except Exception:
                    continue
                rel = os.path.relpath(fpath, app_root)
                mod_path = rel[:-3].replace(os.sep, ".")
                for node in ast.walk(tree):
                    if not isinstance(node, ast.ClassDef):
                        continue
                    if node.name.startswith("_"):
                        continue
                    # 只追踪功能 Worker 类（跳过内部辅助线程）
                    if not node.name.endswith("Worker"):
                        continue
                    base_names = []
                    for b in node.bases:
                        if isinstance(b, ast.Name):
                            base_names.append(b.id)
                        elif isinstance(b, ast.Attribute):
                            base_names.append(b.attr)
                    if any(
                        bn.endswith("Thread") or bn.endswith("Runnable") or bn == "QThread"
                        for bn in base_names
                    ):
                        targets.append((mod_path, node.name))
    # 去重保序
    seen = set()
    out = []
    for item in targets:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def install_chronicle(log_client):
    """启动时调用一次，注入所有自动起居注钩子。

    Args:
        log_client: LogClient 实例 (含 ActivityChronicle)

    Returns:
        dict: 保存的原始引用，供 uninstall_chronicle() 恢复用
    """
    saved = {}

    # ── ① Patch 插件加载/卸载 ──────────────────────────────
    try:
        from workers.extensibility.plugin_manager import PluginInfo

        saved["PluginInfo.enable"] = PluginInfo.enable
        saved["PluginInfo.disable"] = PluginInfo.disable

        def _patched_enable(self):
            @log_client.track("plugin", getattr(self, "name", "plugin"),
                              metadata={"plugin_id": getattr(self, 'plugin_id', 'unknown')})
            def _run():
                return saved["PluginInfo.enable"](self)
            return _run()

        def _patched_disable(self):
            @log_client.track("plugin", getattr(self, "name", "plugin"),
                              metadata={"plugin_id": getattr(self, 'plugin_id', 'unknown')})
            def _run():
                return saved["PluginInfo.disable"](self)
            return _run()

        PluginInfo.enable = _patched_enable
        PluginInfo.disable = _patched_disable

    except ImportError:
        pass

    # ── ② API 打点：已内置在 monitored_api_post 函数体内 ────
    #     （不再替换模块属性，避免 from ... import 绑定旧函数导致失效）

    # ── ③ Patch 插件 AI 调用 ───────────────────────────────
    try:
        from workers.extensibility.plugin_manager.plugin_api import PluginSafeAPI

        saved["PluginSafeAPI.call_ai"] = PluginSafeAPI.call_ai

        def _patched_call_ai(self, messages, **kwargs):
            msg_count = len(messages) if isinstance(messages, list) else 1
            model = kwargs.get("model", "unknown")[:40]
            @log_client.track("ai", "call_ai",
                              metadata={"msg_count": str(msg_count), "model": model})
            def _call():
                return saved["PluginSafeAPI.call_ai"](self, messages, **kwargs)
            return _call()

        PluginSafeAPI.call_ai = _patched_call_ai

    except ImportError:
        pass

    # ★ v2.0.0: ④ 安装 Qt message handler ─────────────────
    _install_qt_handler(log_client, saved)

    # ★ v2.0.0: ⑤ 安装 Worker 线程保护钩子 ────────────────
    _install_worker_hooks(log_client, saved)

    return saved


def uninstall_chronicle(saved: dict):
    """卸载所有起居注钩子，恢复原始方法引用。

    Args:
        saved: install_chronicle() 返回的原始引用字典
    """
    if not saved:
        return

    # ── 恢复插件方法 ──────────────────────────────────────
    if "PluginInfo.enable" in saved:
        try:
            from workers.extensibility.plugin_manager import PluginInfo
            PluginInfo.enable = saved["PluginInfo.enable"]
            PluginInfo.disable = saved["PluginInfo.disable"]
        except Exception:
            pass

    # ── 恢复 API ──────────────────────────────────────────
    if "monitored_api_post" in saved:
        try:
            import workers.platform.common.api_helper as _api_mod
            _api_mod.monitored_api_post = saved["monitored_api_post"]
        except Exception:
            pass

    # ── 恢复 AI ───────────────────────────────────────────
    if "PluginSafeAPI.call_ai" in saved:
        try:
            from workers.extensibility.plugin_manager.plugin_api import PluginSafeAPI
            PluginSafeAPI.call_ai = saved["PluginSafeAPI.call_ai"]
        except Exception:
            pass

    # ★ v2.0.0: 恢复 Qt message handler
    _uninstall_qt_handler(saved)

    # ★ v2.0.0: 恢复 Worker 线程钩子
    _uninstall_worker_hooks(saved)


# ════════════════════════════════════════════════════════════
#  ★ v2.0.0: Qt message handler 注入/卸载
# ════════════════════════════════════════════════════════════

def _install_qt_handler(log_client, saved: dict):
    """安装 Qt message handler 钩子。

    拦截 Qt C++ 层的 qWarning/qCritical/qFatal 消息，
    自动标记起居注上下文为错误状态。

    qDebug 消息仅在调试模式下记录（避免噪音过多）。
    """
    try:
        from PyQt5.QtCore import qInstallMessageHandler, QtMsgType
    except ImportError:
        return

    try:
        orig_handler = qInstallMessageHandler(None)  # 获取当前 handler
        saved["qt_message_handler"] = orig_handler
    except Exception:
        orig_handler = None
        saved["qt_message_handler"] = None

    # QtMsgType 错误代码 → 文本映射
    _QT_MSG_NAMES = {
        QtMsgType.QtDebugMsg: ("DEBUG", 0),
        QtMsgType.QtWarningMsg: ("WARN", 1),
        QtMsgType.QtCriticalMsg: ("CRITICAL", 2),
        QtMsgType.QtFatalMsg: ("FATAL", 3),
        QtMsgType.QtInfoMsg: ("INFO", 4),
    }

    def _qt_handler(msg_type, context, msg):
        """Qt 消息拦截处理器 — 含完整上下文信息。

        context 字段: file, line, function, category
        msg_type: QtDebugMsg(0)/QtWarningMsg(1)/QtCriticalMsg(2)/QtFatalMsg(3)/QtInfoMsg(4)
        """
        try:
            # 提取 QMessageLogContext 信息
            ctx_file = getattr(context, 'file', '') or ''
            ctx_line = getattr(context, 'line', 0) or 0
            ctx_func = getattr(context, 'function', '') or ''
            ctx_cat = getattr(context, 'category', '') or ''

            # 构建上下文定位串
            loc_parts = []
            if ctx_file:
                fname = ctx_file.split('/')[-1].split('\\')[-1]
                loc_parts.append(fname)
            if ctx_line:
                loc_parts.append(f"L{ctx_line}")
            if ctx_func:
                fn = ctx_func.split('(')[0].split('::')[-1]
                if fn and len(fn) < 60:
                    loc_parts.append(fn)
            location = ":".join(loc_parts) if loc_parts else ""
            loc_suffix = f" [{location}]" if location else ""

            type_name, type_code = _QT_MSG_NAMES.get(msg_type, ("?", -1))

            # ★ qFatal/qCritical → 标记为错误
            if msg_type == QtMsgType.QtFatalMsg:
                full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                log_client._chronicle._on_error("ERROR", full_msg)
                log_client.error(full_msg)
            elif msg_type == QtMsgType.QtCriticalMsg:
                full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                log_client._chronicle._on_error("ERROR", full_msg)
                log_client.error(full_msg)
            elif msg_type == QtMsgType.QtWarningMsg:
                full_msg = f"[Qt {type_name}#{type_code}]{loc_suffix} {msg[:200]}"
                log_client.warn(full_msg)
            # QtDebugMsg / QtInfoMsg → 忽略（噪音过多）

        except Exception:
            pass

        # 调用原始 handler（如果存在）
        if orig_handler:
            try:
                orig_handler(msg_type, context, msg)
            except Exception:
                pass

    # 安装新 handler
    qInstallMessageHandler(_qt_handler)
    saved["qt_handler_func"] = _qt_handler


def _uninstall_qt_handler(saved: dict):
    """恢复 Qt message handler。"""
    orig = saved.get("qt_message_handler")
    if orig is not None:
        try:
            from PyQt5.QtCore import qInstallMessageHandler
            qInstallMessageHandler(orig)
        except Exception:
            pass


# ════════════════════════════════════════════════════════════
#  ★ v2.0.0: Worker 线程保护钩子
# ════════════════════════════════════════════════════════════

def _install_worker_hooks(log_client, saved: dict):
    """自动发现并包装 workers/ 下所有 Worker/Thread 类的 run()。

    通过 AST 扫描而非硬编码名单，覆盖新增的 Worker；低频/平台类
    Worker 标记 slow_only（仅失败或 >1s 成功记录）。
    """
    saved["worker_orig_runs"] = {}
    saved["worker_patched_classes"] = []

    for module_path, class_name in _discover_worker_classes():
        try:
            mod = sys.modules.get(module_path)
            if mod is None:
                mod = importlib.import_module(module_path)
            worker_cls = getattr(mod, class_name, None)
            if worker_cls is None:
                continue
            if not hasattr(worker_cls, "run"):
                continue
            _patch_worker_run(log_client, saved, worker_cls, class_name)
        except Exception:
            continue


def _patch_worker_run(log_client, saved: dict, worker_cls, class_name: str):
    """为单个 Worker 类的 run() 方法注入起居注追踪 + 异常保护。"""
    orig_run = getattr(worker_cls, "run", None)
    if orig_run is None:
        return

    key = f"worker_{class_name}_run"
    saved["worker_orig_runs"][key] = (worker_cls, orig_run)
    saved["worker_patched_classes"].append(class_name)

    display_name = WORKER_DISPLAY_NAMES.get(class_name, class_name)
    slow_only = class_name in SLOW_ONLY_WORKERS
    meta = {"worker": class_name}

    import time as _time

    def _inner(self):
        ctx = log_client._chronicle.begin(
            "feature", display_name, metadata=dict(meta), slow_only=slow_only
        )
        start = _time.time()
        try:
            result = orig_run(self)
        except Exception as e:
            import sys as _sys
            _, _, tb = _sys.exc_info()
            log_client._chronicle._on_exception(type(e), e, tb)
            elapsed = (_time.time() - start) * 1000
            log_client._chronicle.end(ctx, elapsed)
            raise
        elapsed = (_time.time() - start) * 1000
        log_client._chronicle.end(ctx, elapsed)
        return result

    worker_cls.run = _inner


def _uninstall_worker_hooks(saved: dict):
    """恢复所有被 patch 的 Worker 类。"""
    orig_runs = saved.get("worker_orig_runs", {})
    for key, (worker_cls, orig_run) in orig_runs.items():
        try:
            worker_cls.run = orig_run
        except Exception:
            pass
