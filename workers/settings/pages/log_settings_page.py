"""日志系统设置页（Fluent）。

整合 DebugMonitorManager、ActivityChronicle、NativeEventLogging 与
LogService 四类配置，持久化到 config/log_settings.json。
"""

from __future__ import annotations

import json
import logging
import os
import traceback

from PyQt5.QtWidgets import QWidget
from qfluentwidgets import SettingCard

from components.res_path import get_resource_root
from workers.settings.fluent import (
    SettingsPageBase,
    double_spin_row,
    hint_label,
    spin_row,
    switch_row,
)
from workers.settings.fluent.icons import page_icon

_logger = logging.getLogger("StarDebate.settings.log_settings")

PAGE_INFO = {
    "id": "log_settings",
    "name": "日志",
    "icon": "log.svg",
    "order": 50,
    "author": "StarDebate",
    "version": "4.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "config/log_settings.json",
    "auto_save": True,
}

MONITOR_LABELS_CN = {
    "variable_watch": "变量监视 [VAR]",
    "function_watch": "函数监视 [FUNC]",
    "plugin_watch": "插件监视 [PLUGIN]",
    "api_watch": "API 监视 [API]",
    "ai_watch": "AI 监视 [AI]",
}

MONITOR_DESCRIPTIONS = {
    "variable_watch": "记录全局变量/属性值的变化",
    "function_watch": "记录函数调用的结果与耗时",
    "plugin_watch": "记录插件加载/启用/禁用状态",
    "api_watch": "记录 HTTP API 请求详情",
    "ai_watch": "记录 AI 功能业务结果",
}

CHRONICLE_CATEGORIES_CN = {
    "feature": "功能运行追踪",
    "plugin": "插件加载追踪",
    "api": "API 调用追踪",
    "ai": "AI 调用追踪",
}

CHRONICLE_CATEGORY_EXAMPLES = {
    "feature": "feature·xxx → ok (ms)",
    "plugin": "plugin·xxx → ok",
    "api": "api·xxx → ok (ms)",
    "ai": "ai·call_ai → ok (ms)",
}

NATIVE_HOOK_LABELS = {
    "qt_handler": ("Qt 内部错误 [L1]", "拦截 qWarning/qCritical/qFatal → SQLite"),
    "excepthook": ("未捕获异常 [L2]", "sys.excepthook 增强，含完整 traceback"),
    "unraisablehook": ("不可抛出异常 [L2]", "__del__/生成器/__exit__ 异常 (excepthook 盲区)"),
    "audithook": ("审计事件 [L2]", "import/open/socket/ctypes 审计事件记录"),
    "gc_callbacks": ("GC 回调 [L3]", "检测不可回收对象 + 可疑循环引用"),
    "c_exception_profile": ("C 异常 Profile [L2]", "C 函数异常跟踪（有性能开销，默认关闭）"),
}

NATIVE_THREAD_LABELS = {
    "stuck_threshold": ("线程卡死阈值", "秒", 5, 300, 5, 30),
    "deadlock_threshold": ("死锁嫌疑阈值", "秒", 10, 600, 10, 60),
}

NATIVE_RESOURCE_LABELS = {
    "fd_threshold": ("文件句柄阈值", "", 100, 10000, 100, 1000),
}

NATIVE_ADV_LABELS = {
    "max_per_second": ("同源节流", "条/秒", 1, 500, 10, 50),
}


def get_default_config() -> dict:
    return {
        "version": 1,
        "master_enabled": True,
        "debug_monitor": {
            "enabled": False,
            "monitors": {
                "variable_watch": False,
                "function_watch": False,
                "plugin_watch": False,
                "api_watch": False,
                "ai_watch": False,
            },
            "function_min_duration_ms": 0,
        },
        "chronicle": {
            "enabled": True,
            "categories_active": {
                "feature": True,
                "plugin": True,
                "api": True,
                "ai": True,
            },
            "min_duration_ms": 0,
            "max_duration_ms": {"feature": 0, "api": 0, "ai": 0, "plugin": 0},
            "capture_traceback": True,
            "snapshot_interval_s": 2.0,
        },
        "log_service": {
            "auto_clean": True,
            "keep_normal_exit_log": False,
        },
        "native_event": {
            "enabled": True,
            "hooks": {
                "qt_handler": True,
                "excepthook": True,
                "unraisablehook": True,
                "audithook": True,
                "gc_callbacks": True,
                "c_exception_profile": False,
            },
            "thread_monitor": {"stuck_threshold": 30, "deadlock_threshold": 60},
            "resource_monitor": {"fd_threshold": 1000},
            "throttle": {"max_per_second": 50},
        },
    }


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return _build_page_impl(parent_dialog, current_config)
    except BaseException:
        traceback.print_exc()
        _logger.exception("日志设置页 build_page 崩溃")
        fallback = SettingsPageBase(
            parent_dialog, "日志设置", "页面加载失败，请查看日志后重试。"
        )
        fallback._log_fallback = True
        return fallback


def _build_page_impl(parent_dialog, current_config: dict) -> QWidget:
    cfg = current_config or get_default_config()
    page = SettingsPageBase(
        parent_dialog,
        "日志设置",
        "统一管理调试监视、起居注、日志服务与底层事件开关",
    )

    master_group = page.add_group("日志系统")
    page._cb_master = switch_row(
        "log.svg", "启用日志系统",
        "关闭后将禁用所有日志监视与起居注（LogService 进程不受影响）",
        cfg.get("master_enabled", True),
    )
    master_group.addSettingCard(page._cb_master)

    monitor_cfg = cfg.get("debug_monitor", {})
    monitors = monitor_cfg.get("monitors", {})
    monitor_group = page.add_group("调试监视")
    page._cb_monitor_enabled = switch_row(
        "log.svg", "启用调试监视", "DebugMonitor · 标签: [VAR] [FUNC] [PLUGIN] [API] [AI]",
        monitor_cfg.get("enabled", False),
    )
    monitor_group.addSettingCard(page._cb_monitor_enabled)
    page._monitor_checkboxes = {}
    for monitor_type in MONITOR_LABELS_CN:
        row = switch_row(
            "log.svg",
            MONITOR_LABELS_CN[monitor_type],
            MONITOR_DESCRIPTIONS[monitor_type],
            monitors.get(monitor_type, False),
        )
        page._monitor_checkboxes[monitor_type] = row
        monitor_group.addSettingCard(row)
    page._spin_min_dur = spin_row(
        "log.svg", "函数最低耗时阈值 (ms)", "低于该耗时的函数调用不记录",
        monitor_cfg.get("function_min_duration_ms", 0), 0, 10000, 100,
    )
    monitor_group.addSettingCard(page._spin_min_dur)

    chronicle_cfg = cfg.get("chronicle", {})
    categories = chronicle_cfg.get("categories_active", {})
    chronicle_group = page.add_group("起居注")
    page._cb_chronicle_enabled = switch_row(
        "log.svg", "启用起居注 [CRON]",
        "ActivityChronicle · 自动记录操作成功/失败，无需修改代码",
        chronicle_cfg.get("enabled", True),
    )
    chronicle_group.addSettingCard(page._cb_chronicle_enabled)
    page._chronicle_checkboxes = {}
    for category in CHRONICLE_CATEGORIES_CN:
        row = switch_row(
            "log.svg",
            CHRONICLE_CATEGORIES_CN[category],
            CHRONICLE_CATEGORY_EXAMPLES[category],
            categories.get(category, True),
        )
        page._chronicle_checkboxes[category] = row
        chronicle_group.addSettingCard(row)
    page._spin_chron_dur = spin_row(
        "log.svg", "最低记录耗时 (ms)", "低于该耗时的操作不写入起居注",
        chronicle_cfg.get("min_duration_ms", 0), 0, 60000, 100,
    )
    page._cb_capture_tb = switch_row(
        "log.svg", "捕获完整异常堆栈", "记录未处理异常的完整 traceback 到起居注日志",
        chronicle_cfg.get("capture_traceback", True),
    )
    page._spin_snap = double_spin_row(
        "log.svg", "操作路径快照间隔 (秒)", "定时记录当前操作路径，便于崩溃复盘",
        chronicle_cfg.get("snapshot_interval_s", 2.0), 0, 30, 1, 1.0,
    )
    chronicle_group.addSettingCard(page._spin_chron_dur)
    chronicle_group.addSettingCard(page._cb_capture_tb)
    chronicle_group.addSettingCard(page._spin_snap)

    service_cfg = cfg.get("log_service", {})
    service_group = page.add_group("日志服务")
    page._cb_auto_clean = switch_row(
        "log.svg", "自动清理过期日志", "启动时自动删除 docs/log/ 下超过 7 天的 debug_*.log 文件",
        service_cfg.get("auto_clean", True),
    )
    page._cb_keep_normal = switch_row(
        "log.svg", "保留正常退出日志", "程序正常退出时保留日志文件（关闭时正常退出将自动删除日志）",
        service_cfg.get("keep_normal_exit_log", False),
    )
    service_group.addSettingCard(page._cb_auto_clean)
    service_group.addSettingCard(page._cb_keep_normal)

    _build_native_event_group(page, cfg)
    return page


def _info_row(icon_name: str, title: str, content: str) -> SettingCard:
    card = SettingCard(page_icon(icon_name), title, content)
    card.setMinimumHeight(50)
    card.setMaximumHeight(16777215)
    card.contentLabel.setWordWrap(True)
    return card


def _build_native_event_group(page: SettingsPageBase, cfg: dict) -> None:
    native_cfg = cfg.get("native_event", {})
    defaults = get_default_config()["native_event"]
    group = page.add_group("底层事件记录")
    controls = {"hook_switches": {}}

    controls["sw_native_enabled"] = switch_row(
        "log.svg", "启用底层事件记录", "关闭后所有钩子和监视器静默跳过",
        native_cfg.get("enabled", defaults["enabled"]),
    )
    group.addSettingCard(controls["sw_native_enabled"])

    hooks_cfg = native_cfg.get("hooks", {})
    for hook_key, (label, description) in NATIVE_HOOK_LABELS.items():
        row = switch_row(
            "log.svg", label, description,
            hooks_cfg.get(hook_key, defaults["hooks"][hook_key]),
        )
        controls["hook_switches"][hook_key] = row
        group.addSettingCard(row)

    thread_cfg = native_cfg.get("thread_monitor", {})
    for key, (label, suffix, minimum, maximum, step, default) in NATIVE_THREAD_LABELS.items():
        title = f"{label} ({suffix})" if suffix else label
        row = spin_row(
            "log.svg", title, "", thread_cfg.get(key, default),
            minimum, maximum, step,
        )
        controls[f"spin_{key}"] = row
        group.addSettingCard(row)

    resource_cfg = native_cfg.get("resource_monitor", {})
    for key, (label, suffix, minimum, maximum, step, default) in NATIVE_RESOURCE_LABELS.items():
        title = f"{label} ({suffix})" if suffix else label
        row = spin_row(
            "log.svg", title, "", resource_cfg.get(key, default),
            minimum, maximum, step,
        )
        controls[f"spin_{key}"] = row
        group.addSettingCard(row)

    throttle_cfg = native_cfg.get("throttle", {})
    for key, (label, suffix, minimum, maximum, step, default) in NATIVE_ADV_LABELS.items():
        title = f"{label} ({suffix})" if suffix else label
        row = spin_row(
            "log.svg", title, "", throttle_cfg.get(key, default),
            minimum, maximum, step,
        )
        controls[f"spin_{key}"] = row
        group.addSettingCard(row)

    group.addSettingCard(_info_row(
        "warning.svg",
        "性能提示",
        "c_exception Profile 启用 sys.setprofile，有显著开销。建议仅在调试 CPU 不敏感的场景开启。",
    ))
    group.addSettingCard(_info_row(
        "log.svg",
        "数据文件",
        "docs/log/native.db（自动保留最近 7 天 / 50000 条）",
    ))

    page._native_controls = controls
    page._collect_native_config = _collect_native_config


def _collect_native_config(controls: dict) -> dict:
    native = get_default_config()["native_event"]
    native["enabled"] = controls["sw_native_enabled"].isChecked()
    for key, row in controls["hook_switches"].items():
        native["hooks"][key] = row.isChecked()
    for key in NATIVE_THREAD_LABELS:
        native["thread_monitor"][key] = controls[f"spin_{key}"].value()
    for key in NATIVE_RESOURCE_LABELS:
        native["resource_monitor"][key] = controls[f"spin_{key}"].value()
    for key in NATIVE_ADV_LABELS:
        native["throttle"][key] = controls[f"spin_{key}"].value()
    return native


def collect_config(page_widget: QWidget) -> dict:
    if getattr(page_widget, "_log_fallback", False):
        return get_default_config()

    config = {
        "version": 1,
        "master_enabled": page_widget._cb_master.isChecked(),
        "debug_monitor": {
            "enabled": page_widget._cb_monitor_enabled.isChecked(),
            "monitors": {
                key: row.isChecked()
                for key, row in page_widget._monitor_checkboxes.items()
            },
            "function_min_duration_ms": page_widget._spin_min_dur.value(),
        },
        "chronicle": {
            "enabled": page_widget._cb_chronicle_enabled.isChecked(),
            "categories_active": {
                key: row.isChecked()
                for key, row in page_widget._chronicle_checkboxes.items()
            },
            "min_duration_ms": page_widget._spin_chron_dur.value(),
            "max_duration_ms": {"feature": 0, "api": 0, "ai": 0, "plugin": 0},
            "capture_traceback": page_widget._cb_capture_tb.isChecked(),
            "snapshot_interval_s": page_widget._spin_snap.value(),
        },
        "log_service": {
            "auto_clean": page_widget._cb_auto_clean.isChecked(),
            "keep_normal_exit_log": page_widget._cb_keep_normal.isChecked(),
        },
        "native_event": page_widget._collect_native_config(page_widget._native_controls),
    }
    _apply_to_runtime(page_widget, config)
    return config


def _apply_to_runtime(page_widget: QWidget, config: dict):
    """将配置变更同步到各运行时组件。"""
    try:
        mw = _get_main_window(page_widget)
        if mw is None:
            return

        from workers.debug_console.debug_monitor_manager import DebugMonitorManager
        mgr = DebugMonitorManager.instance()
        master_enabled = config.get("master_enabled", True)
        monitor_cfg = config.get("debug_monitor", {})
        mgr.enabled = master_enabled and monitor_cfg.get("enabled", False)
        for monitor_type, enabled in monitor_cfg.get("monitors", {}).items():
            mgr.set_monitor(monitor_type, enabled)
        mgr._config.setdefault("options", {})
        mgr._config["options"]["function_min_duration_ms"] = monitor_cfg.get("function_min_duration_ms", 0)
        mgr._save_config()

        if hasattr(mw, "_log_client") and mw._log_client:
            chronicle_cfg = config.get("chronicle", {})
            chronicle_enabled = master_enabled and chronicle_cfg.get("enabled", True)
            mw._log_client.chronicle_enabled = chronicle_enabled
            chronicle_config_path = os.path.join(
                get_resource_root(), "config", "chronicle_config.json"
            )
            try:
                chronicle_config = {
                    "enabled": chronicle_enabled,
                    "categories": chronicle_cfg.get("categories_active", {}),
                    "min_duration_ms": chronicle_cfg.get("min_duration_ms", 0),
                    "max_duration_ms": chronicle_cfg.get("max_duration_ms", {
                        "feature": 0, "api": 0, "ai": 0, "plugin": 0
                    }),
                    "log_level": "INFO",
                    "snapshot_interval_s": chronicle_cfg.get("snapshot_interval_s", 2.0),
                    "capture_traceback": chronicle_cfg.get("capture_traceback", True),
                    "keep_ring_log_lines": 200,
                }
                os.makedirs(os.path.dirname(chronicle_config_path), exist_ok=True)
                with open(chronicle_config_path, "w", encoding="utf-8") as f:
                    json.dump(chronicle_config, f, indent=4, ensure_ascii=False)
            except Exception:
                _logger.debug("写入 chronicle_config.json 失败", exc_info=True)
    except Exception:
        _logger.debug("同步日志运行时配置失败", exc_info=True)


def _get_main_window(page_widget: QWidget):
    try:
        parent = page_widget.parent()
        while parent:
            if hasattr(parent, "_log_client"):
                return parent
            parent = parent.parent()
    except Exception:
        pass
    return None
