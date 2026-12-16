"""StarDebate ★ 扩展包管理器（阶段二）
============================================================================
依赖 overlay（阶段一）已完成 hook 安装与冲突/依赖过滤。

本模块负责：
  - 已安装扩展包的清单读写（installed_extensions.json）
  - 安装 / 删除 / 启用状态切换（含冲突与依赖校验）
  - 阶段二：按 overlay 顺序 import 各扩展的 entry 模块
  - 为 UI 提供 ExtensionInfo 视图（覆盖数、依赖、跳过原因）

不再提供 on_enable/on_disable 生命周期与 ExtensionAPI 注册能力。
============================================================================
"""
from workers.diagnostics.ops_trace import trace_feature  # noqa: E402
import os
import sys
import json
import stat
import shutil
import importlib.util
import traceback

from workers.extensibility.extension_manager import overlay as _overlay_mod
from .overlay import get_overlay

EXTENSION_DIR = os.path.join(_overlay_mod._guess_root(), "extensions")
from workers.platform.app_config.config_paths import get_config_path as _get_config_path
INSTALLED_JSON = _get_config_path("config/installed_extensions.json")

_manager = None
_main_window = None


def _rmtree(path: str):
    """删除目录；Windows 只读文件去属性后重试一次。"""

    def _on_error(func, target, exc_info):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except Exception:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_error)
    else:
        shutil.rmtree(path, onerror=_on_error)


def set_main_window(mw):
    """阶段二由主窗口调用，供 entry 模块访问上下文。"""
    global _main_window
    _main_window = mw


def get_main_window():
    """entry 模块可调用的只读上下文入口。"""
    return _main_window


class ExtensionInfo:
    """扩展包在 UI 中的视图对象。"""

    def __init__(self, manifest, enabled: bool, effective: bool, skip_reason: str = ""):
        self.ext_id = manifest.ext_id
        self.name = manifest.name
        self.version = manifest.version
        self.author = manifest.author
        self.description = manifest.description
        self.tags = list(manifest.tags)
        self.dependencies = list(manifest.dependencies)
        self.overrides = list(manifest.overrides)
        self.entry = manifest.entry
        self.warnings = list(manifest.warnings)
        self.enabled = enabled           # 磁盘配置：重启后是否加载
        self.effective = effective       # 本次运行是否真正生效
        self.skip_reason = skip_reason   # 生效失败原因（冲突/依赖/循环）

    @property
    def override_count(self) -> int:
        return len(self.overrides)

    @property
    def folder(self) -> str:
        return os.path.join(EXTENSION_DIR, self.ext_id)


class ExtensionManager:
    """扩展包管理器（单例）。"""

    def __init__(self):
        self._overlay = get_overlay()
        self._infos = {}
        self._entry_modules = {}
        self._reload_infos()

    # ── 视图 ────────────────────────────────────────────

    def _reload_infos(self):
        self._infos.clear()
        skipped = {s["id"]: s["reason"] for s in self._overlay.skipped}
        for ext_id in self._installed_order():
            mf = self._overlay.manifests.get(ext_id)
            if mf is None:
                continue
            enabled = self._overlay._enabled_flags.get(ext_id, False)
            effective = self._overlay.is_enabled(ext_id)
            self._infos[ext_id] = ExtensionInfo(
                mf, enabled, effective, skipped.get(ext_id, ""))

    def _installed_order(self):
        order = list(self._overlay._installed_order)
        for ext_id in self._overlay.manifests:
            if ext_id not in order:
                order.append(ext_id)
        return order

    def get_all(self):
        return list(self._infos.values())

    def get(self, ext_id: str):
        return self._infos.get(ext_id)

    def get_manifests(self):
        return dict(self._overlay.manifests)

    def status_report(self):
        return self._overlay.status_report()

    # ── 校验 ────────────────────────────────────────────

    def check_enable(self, ext_id: str) -> dict:
        """检查把 ext_id 设为启用是否合法。

        Returns:
            {"ok": bool, "reason": str, "conflict_with": str, "targets": [str]}
        """
        mf = self._overlay.manifests.get(ext_id)
        if mf is None:
            return {"ok": False, "reason": "扩展包清单不存在", "conflict_with": "", "targets": []}

        proposed = {i for i, v in self._overlay._enabled_flags.items() if v}
        proposed.add(ext_id)

        missing = []
        for dep in mf.dependencies:
            if dep not in self._overlay.manifests:
                missing.append(f"{dep}（未安装）")
            elif dep not in proposed:
                missing.append(f"{dep}（未启用）")
        if missing:
            return {
                "ok": False,
                "reason": "缺少依赖: " + ", ".join(missing),
                "conflict_with": "",
                "targets": [],
            }

        for other_id in proposed:
            if other_id == ext_id:
                continue
            other = self._overlay.manifests.get(other_id)
            if other is None:
                continue
            common = sorted(set(mf.targets) & set(other.targets))
            if common:
                return {
                    "ok": False,
                    "reason": f"与 {other.name} 覆盖同一本体文件",
                    "conflict_with": other_id,
                    "targets": common,
                }
        return {"ok": True, "reason": "", "conflict_with": "", "targets": []}

    def check_disable(self, ext_id: str) -> dict:
        """检查禁用 ext_id 会连带影响哪些扩展。

        Returns:
            {"dependents": [{"id","name","direct"}], "edges": [(parent, child)],
             "levels": [[id]], "order": [id]}
        """
        from .dependency import compute_dependents, build_tree_layout

        deps = {}
        for info in self._infos.values():
            if info.enabled:
                deps[info.ext_id] = list(info.dependencies)

        dependents = compute_dependents(ext_id, deps)
        tree = build_tree_layout(ext_id, deps) if dependents else {
            "levels": [[ext_id]], "edges": [], "order": [ext_id]}

        direct = set()
        for parent, child in tree["edges"]:
            if parent == ext_id:
                direct.add(child)

        detail = []
        for idx, dep_id in enumerate(dependents):
            info = self._infos.get(dep_id)
            detail.append({
                "id": dep_id,
                "name": info.name if info else dep_id,
                "direct": dep_id in direct,
                "level": next(
                    (n for n, lv in enumerate(tree["levels"]) if dep_id in lv), idx + 1),
            })
        return {
            "dependents": detail,
            "edges": tree["edges"],
            "levels": tree["levels"],
            "order": tree["order"],
        }

    def describe_dependencies(self, ext_id: str) -> list:
        """返回依赖的展示信息，供卡片渲染。

        Returns:
            [{"id": str, "name": str, "state": "ok"|"disabled"|"missing"}]
            - ok:       已安装且本次运行已生效
            - disabled: 已安装但未启用，或启动时被跳过
            - missing:  未安装
        """
        info = self._infos.get(ext_id)
        if info is None:
            return []
        result = []
        for dep_id in info.dependencies:
            dep = self._infos.get(dep_id)
            if dep is None:
                result.append({"id": dep_id, "name": dep_id, "state": "missing"})
            elif not dep.enabled or not dep.effective:
                result.append({"id": dep_id, "name": dep.name, "state": "disabled"})
            else:
                result.append({"id": dep_id, "name": dep.name, "state": "ok"})
        return result

    # ── 状态切换 ─────────────────────────────────────────

    def set_enabled(self, ext_id: str, enabled: bool, cascade: bool = False) -> list:
        """设置启用状态并落盘（附带起居注功能追踪）。"""
        from workers.diagnostics.ops_trace import feature_span
        with feature_span("启用扩展包" if enabled else "停用扩展包"):
            return self._set_enabled_impl(ext_id, enabled, cascade)

    def _set_enabled_impl(self, ext_id: str, enabled: bool, cascade: bool = False) -> list:
        """设置启用状态并落盘。

        Args:
            cascade: True 时连带关闭所有依赖者（调用方须已获用户确认）

        Returns:
            实际被关闭的扩展 id 列表（含 ext_id 自身）。
        """
        closed = []
        if enabled:
            self._set_flag(ext_id, True)
            closed = []
        else:
            if cascade:
                closed = [d["id"] for d in self.check_disable(ext_id)["dependents"]]
            closed = [ext_id] + [c for c in closed if c != ext_id]
            for cid in closed:
                self._set_flag(cid, False)
        self._save_installed()
        self._overlay.scan()          # 刷新磁盘状态，不动已装 hook
        self._reload_infos()
        return closed

    def _set_flag(self, ext_id: str, value: bool):
        self._overlay._enabled_flags[ext_id] = bool(value)
        if ext_id not in self._overlay._installed_order:
            self._overlay._installed_order.append(ext_id)

    def _save_installed(self) -> bool:
        """写入 installed_extensions.json；返回是否成功。"""
        data = []
        for ext_id in self._installed_order():
            data.append({
                "id": ext_id,
                "enabled": bool(self._overlay._enabled_flags.get(ext_id, False)),
            })
        try:
            os.makedirs(os.path.dirname(INSTALLED_JSON), exist_ok=True)
            with open(INSTALLED_JSON, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"[Extension] 保存清单失败: {e}")
            return False

    # ── 安装 / 删除 ──────────────────────────────────────

    @trace_feature("扩展包安装")
    def install_extension(self, source_path: str, conflict_mode: str = "overwrite") -> dict:
        if not os.path.exists(source_path):
            return {"success": False, "error": "源路径不存在"}

        if os.path.isfile(source_path) and source_path.lower().endswith(".sep"):
            result = self._install_from_sep(source_path, conflict_mode)
        elif os.path.isdir(source_path):
            name = os.path.basename(source_path.rstrip("/\\"))
            result = self._install_from_folder(source_path, name, conflict_mode)
        else:
            return {"success": False, "error": "不支持的源路径"}

        if not result.get("success"):
            return result
        return result

    def _install_from_sep(self, sep_path: str, conflict_mode: str) -> dict:
        import zipfile
        try:
            with zipfile.ZipFile(sep_path, "r") as zf:
                comment = zf.comment.decode("utf-8", errors="replace").strip()
                if comment != "StarExtension":
                    return {"success": False, "error": "不是有效的 .sep 文件"}
                if "extension.json" not in zf.namelist():
                    return {"success": False, "error": ".sep 包中缺少 extension.json"}

                manifest = json.loads(zf.read("extension.json"))
                ext_id = manifest.get("extension_id", "") or manifest.get("name", "")
                if not ext_id:
                    return {"success": False, "error": "extension.json 缺少 extension_id"}

                dest = os.path.join(EXTENSION_DIR, ext_id)
                if os.path.exists(dest):
                    if conflict_mode != "overwrite":
                        return {"success": False, "error": f"扩展包 '{ext_id}' 已存在"}
                    shutil.rmtree(dest, ignore_errors=True)
                zf.extractall(dest)
        except Exception as e:
            return {"success": False, "error": f"解压 .sep 失败: {e}"}

        return self._register_new(ext_id)

    def _install_from_folder(self, src_folder: str, ext_id: str, conflict_mode: str) -> dict:
        dest = os.path.join(EXTENSION_DIR, ext_id)
        if os.path.exists(dest):
            if conflict_mode != "overwrite":
                return {"success": False, "error": f"扩展包 '{ext_id}' 已存在"}
            shutil.rmtree(dest, ignore_errors=True)
        try:
            shutil.copytree(src_folder, dest)
        except Exception as e:
            return {"success": False, "error": f"复制文件夹失败: {e}"}
        return self._register_new(ext_id)

    def _register_new(self, ext_id: str) -> dict:
        self._overlay.scan()
        if ext_id not in self._overlay.manifests:
            return {"success": False, "error": "安装后无法读取 extension.json"}

        check = self.check_enable(ext_id)
        auto_enabled = bool(check.get("ok"))
        self._set_flag(ext_id, auto_enabled)
        self._save_installed()
        self._reload_infos()

        result = {"success": True, "enabled": auto_enabled}
        if not auto_enabled:
            result["blocked_reason"] = check.get("reason", "")
        return result

    @trace_feature("扩展包卸载")
    def delete_extension(self, ext_id: str, cascade: bool = False,
                         return_details: bool = False):
        """删除扩展包目录（可选级联关闭依赖者）。

        Args:
            ext_id: 目标扩展 id。
            cascade: True 时在同一次操作内关闭所有依赖者，调用方须已获用户确认。
            return_details: True 时返回详情字典，否则返回 bool。

        Returns:
            bool 或 {"success", "deleted", "disabled", "error"}。
        """
        import time
        t0 = time.perf_counter()
        folder = os.path.join(EXTENSION_DIR, ext_id)
        if ext_id not in self._overlay.manifests and not os.path.isdir(folder):
            return self._delete_result(
                False, ext_id, [], "扩展包不存在", return_details, t0)

        dependents = self.check_disable(ext_id).get("dependents", [])
        if dependents and not cascade:
            return self._delete_result(
                False, ext_id, [],
                f"仍有 {len(dependents)} 个扩展依赖此包，需级联卸载",
                return_details, t0)
        disabled = [d["id"] for d in dependents]

        snapshot = (
            dict(self._overlay.manifests),
            dict(self._overlay._enabled_flags),
            list(self._overlay._installed_order),
        )

        # 1) 内存关闭依赖者并移除目标，先落盘，失败可完整回滚
        for cid in disabled:
            self._set_flag(cid, False)
        self._overlay.manifests.pop(ext_id, None)
        self._overlay._enabled_flags.pop(ext_id, None)
        if ext_id in self._overlay._installed_order:
            self._overlay._installed_order.remove(ext_id)

        if not self._save_installed():
            self._restore_snapshot(snapshot)
            return self._delete_result(
                False, ext_id, [], "保存扩展清单失败，已回滚",
                return_details, t0)

        # 2) 删除目录；失败时恢复清单并重存
        if os.path.isdir(folder):
            failed = ""
            try:
                _rmtree(folder)
            except Exception as exc:
                failed = f"删除目录失败: {exc}"
            if not failed and os.path.isdir(folder):
                failed = "删除目录失败: 文件可能被占用"
            if failed:
                self._restore_snapshot(snapshot)
                self._save_installed()
                return self._delete_result(
                    False, ext_id, [], f"{failed}，已回滚", return_details, t0)

        # 3) 清理模块缓存并重建 overlay 生效集
        self._entry_modules.pop(ext_id, None)
        sys.modules.pop(f"stardebate_ext_{ext_id}", None)
        self._overlay.scan()
        self._overlay.validate()
        self._overlay.build_maps()
        self._reload_infos()
        return self._delete_result(
            True, ext_id, disabled, "", return_details, t0)

    def _restore_snapshot(self, snapshot):
        """恢复删除前的 manifests / flags / 顺序，并刷新视图。"""
        manifests, flags, order = snapshot
        self._overlay.manifests.clear()
        self._overlay.manifests.update(manifests)
        self._overlay._enabled_flags.clear()
        self._overlay._enabled_flags.update(flags)
        self._overlay._installed_order[:] = order
        self._reload_infos()

    def _delete_result(self, success: bool, ext_id: str, disabled: list,
                       error: str, with_details: bool, t0: float):
        """统一卸载返回结构，并写入功能监视钩子（异常不阻断主流程）。"""
        details = {
            "success": success,
            "deleted": ext_id if success else "",
            "disabled": list(disabled),
            "error": error,
        }
        try:
            import time
            from workers.diagnostics.debug_console.debug_monitor_manager import (
                DebugMonitorManager,
            )
            mgr = DebugMonitorManager.instance()
            if mgr.is_monitor_enabled("function_watch"):
                summary = (f"deleted={ext_id},disabled={len(disabled)}"
                           if success else error[:200])
                mgr.log_function_call(
                    "extension_manager.manager", "delete_extension", success,
                    result=summary,
                    duration_ms=(time.perf_counter() - t0) * 1000,
                )
        except Exception:
            pass
        return details if with_details else bool(success)

    def open_extension_folder(self):
        os.makedirs(EXTENSION_DIR, exist_ok=True)
        os.startfile(EXTENSION_DIR)

    # ── 阶段二：entry 模块加载 ────────────────────────────

    @trace_feature("扩展包加载", slow_only=True)
    def load_enabled(self) -> dict:
        """按 overlay 的生效顺序 import 各扩展的 entry 模块。"""
        loaded, failed = [], []
        for ext_id in self._overlay.enabled_ids:
            mf = self._overlay.manifests.get(ext_id)
            if mf is None or not mf.entry:
                loaded.append(ext_id)
                continue
            entry_path = mf.entry_abs()
            if not os.path.isfile(entry_path):
                failed.append((ext_id, f"entry 文件不存在: {mf.entry}"))
                continue
            module_name = f"stardebate_ext_{ext_id}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, entry_path)
                if spec is None or spec.loader is None:
                    failed.append((ext_id, "无法创建模块 spec"))
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                self._entry_modules[ext_id] = module
                loaded.append(ext_id)
            except Exception:
                failed.append((ext_id, traceback.format_exc(limit=3)))
                sys.modules.pop(module_name, None)
        return {"loaded": loaded, "failed": failed}

    def shutdown(self):
        self._save_installed()


def get_manager() -> ExtensionManager:
    global _manager
    if _manager is None:
        _manager = ExtensionManager()
    return _manager


def reset_manager():
    """软重启/测试用：丢弃单例（overlay 保持）。"""
    global _manager, _main_window
    _manager = None
    _main_window = None
