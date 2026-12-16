"""扩展包覆盖机制回归测试（不触碰真实 extensions/ 与配置）。

运行：python tools/test_extension_overlay.py
"""
import os
import sys
import json
import shutil
import tempfile
import importlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from workers.extensibility.extension_manager.overlay import ExtensionOverlay
from workers.extensibility.extension_manager.dependency import (
    topo_order, find_cycles, compute_dependents, build_tree_layout, find_conflicts,
)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"[PASS] {name}")
    else:
        FAIL.append(name)
        print(f"[FAIL] {name} {detail}")


def write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def make_ext(root, ext_id, overrides=None, deps=None, entry=None, body="# ext\n"):
    folder = os.path.join(root, "extensions", ext_id)
    data = {"extension_id": ext_id, "name": ext_id, "version": "1.0.0"}
    if deps:
        data["dependencies"] = deps
    if overrides:
        data["overrides"] = overrides
    if entry:
        data["entry"] = entry
    write(os.path.join(folder, "extension.json"), json.dumps(data, ensure_ascii=False))
    for ov in (overrides or []):
        write(os.path.join(folder, ov["source"]), body)
    if entry:
        write(os.path.join(folder, entry), body)


def set_installed(root, pairs):
    write(os.path.join(root, "config", "installed_extensions.json"),
          json.dumps([{"id": i, "enabled": e} for i, e in pairs], ensure_ascii=False))


def _use_config_root(root):
    """让用户配置目录指向临时 root（覆盖层从 get_config_path 读取已启用清单）。"""
    from workers.platform.app_config.config_paths import reset_path_cache
    old = os.environ.get("STARDEBATE_CONFIG_DIR")
    os.environ["STARDEBATE_CONFIG_DIR"] = root
    reset_path_cache()
    return old


def _restore_config_root(old):
    from workers.platform.app_config.config_paths import reset_path_cache
    if old is None:
        os.environ.pop("STARDEBATE_CONFIG_DIR", None)
    else:
        os.environ["STARDEBATE_CONFIG_DIR"] = old
    reset_path_cache()


def test_validate_and_conflict():
    root = tempfile.mkdtemp(prefix="ext_overlay_")
    old_cfg = _use_config_root(root)
    try:
        # 本体文件
        write(os.path.join(root, "workers", "materials", "notes", "notes_manager.py"), "VALUE='ORIGINAL'\n")
        write(os.path.join(root, "config", "menu_main_window.json"), "{}")

        make_ext(root, "A", overrides=[{
            "target": "workers/materials/notes/notes_manager.py",
            "source": "patch/notes_manager.py"}])
        make_ext(root, "B", deps=["A"], overrides=[{
            "target": "config/menu_main_window.json",
            "source": "patch/menu.json"}])
        make_ext(root, "C", overrides=[{
            "target": "workers/materials/notes/notes_manager.py",
            "source": "patch/notes_manager.py"}])
        make_ext(root, "D", deps=["MISSING"])
        make_ext(root, "E", deps=["F"])
        make_ext(root, "F", deps=["E"])

        set_installed(root, [
            ("A", True), ("B", True), ("C", True),
            ("D", True), ("E", True), ("F", True),
        ])

        ov = ExtensionOverlay(root)
        ov.scan()
        ov.validate()
        enabled = set(ov.enabled_ids)
        check("A enabled", "A" in enabled)
        check("B enabled (depends A)", "B" in enabled)
        check("C rejected by conflict", "C" not in enabled)
        check("D rejected by missing dep", "D" not in enabled)
        check("cycle E/F rejected", "E" not in enabled and "F" not in enabled)
        check("topo order A before B", ov.enabled_ids.index("A") < ov.enabled_ids.index("B"))

        ov.build_maps()
        check("module map has notes_manager",
              "workers.materials.notes.notes_manager" in ov.module_map)
        check("resource map has menu json",
              "config/menu_main_window.json" in ov.resource_map)
        check("resolve_resource prefers override",
              ov.resolve_resource("config/menu_main_window.json").endswith("menu.json"))
        check("resolve_resource fallback",
              ov.resolve_resource("config/missing.json").endswith("missing.json"))
    finally:
        _restore_config_root(old_cfg)
        shutil.rmtree(root, ignore_errors=True)


def test_import_hook():
    root = tempfile.mkdtemp(prefix="ext_hook_")
    old_cfg = _use_config_root(root)
    try:
        write(os.path.join(root, "pkg", "__init__.py"), "")
        write(os.path.join(root, "pkg", "mod.py"), "VALUE = 'ORIGINAL'\n")
        make_ext(root, "X", overrides=[{
            "target": "pkg/mod.py", "source": "patch/mod.py"}],
            body="VALUE = 'OVERRIDDEN'\n")
        set_installed(root, [("X", True)])

        ov = ExtensionOverlay(root)
        ov.scan()
        ov.validate()
        ov.build_maps()
        ov.install_hook()
        try:
            if root not in sys.path:
                sys.path.insert(0, root)
            module = importlib.import_module("pkg.mod")
            check("import hook overrides module",
                  getattr(module, "VALUE", None) == "OVERRIDDEN",
                  f"got {getattr(module, 'VALUE', None)}")
            check("module __file__ points into extension",
                  "extensions" in os.path.normpath(module.__file__),
                  module.__file__)
        finally:
            try:
                sys.meta_path.remove(ov.hook)
            except ValueError:
                pass
            for name in list(sys.modules):
                if name == "pkg" or name.startswith("pkg."):
                    sys.modules.pop(name, None)
            if root in sys.path:
                sys.path.remove(root)
    finally:
        _restore_config_root(old_cfg)
        shutil.rmtree(root, ignore_errors=True)


def test_dependency_helpers():
    deps = {"A": [], "B": ["A"], "C": ["B"], "D": ["A"]}
    order = topo_order(list(deps), deps)
    check("topo: A first", order[0] == "A")
    check("topo: B before C", order.index("B") < order.index("C"))

    check("no cycle in DAG", find_cycles(deps) == [])
    check("cycle detected", len(find_cycles({"X": ["Y"], "Y": ["X"]})) == 1)

    dependents = compute_dependents("A", deps)
    check("dependents recursive", set(dependents) == {"B", "C", "D"}, dependents)

    tree = build_tree_layout("A", deps)
    check("tree level0 is root", tree["levels"][0] == ["A"])
    check("tree has edges", ("A", "B") in tree["edges"] and ("B", "C") in tree["edges"])

    conflicts = find_conflicts({"P": ["x.py", "y.py"], "Q": ["y.py"]})
    check("conflict detected", len(conflicts) == 1 and conflicts[0]["target"] == "y.py")


class _StubManifest:
    """供 manager 卸载测试使用的最小 manifest。"""

    def __init__(self, ext_id, deps=None, overrides=None):
        self.ext_id = ext_id
        self.name = ext_id
        self.version = "1.0.0"
        self.author = "test"
        self.description = ""
        self.tags = []
        self.dependencies = list(deps or [])
        self.overrides = list(overrides or [])
        self.entry = ""
        self.warnings = []


def _build_manager(manifests, flags, order):
    """构造不读真实 extensions/ 的 ExtensionManager 实例。"""
    import workers.extensibility.extension_manager.manager as mgr_mod

    class _Overlay:
        pass

    fake_overlay = _Overlay()
    fake_overlay.manifests = manifests
    fake_overlay._enabled_flags = flags
    fake_overlay._installed_order = order
    fake_overlay.skipped = []
    fake_overlay.enabled_ids = []
    fake_overlay.is_enabled = lambda ext_id: bool(flags.get(ext_id))

    def _scan():
        """模拟真实 scan 的清单重读部分（目录状态由测试自行断言）。"""
        try:
            with open(mgr_mod.INSTALLED_JSON, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        flags.clear()
        order[:] = []
        for item in data:
            flags[item["id"]] = bool(item.get("enabled", True))
            order.append(item["id"])

    fake_overlay.scan = _scan
    fake_overlay.validate = lambda: None
    fake_overlay.build_maps = lambda: None

    mgr = mgr_mod.ExtensionManager.__new__(mgr_mod.ExtensionManager)
    mgr._overlay = fake_overlay
    mgr._infos = {}
    mgr._entry_modules = {}
    mgr._reload_infos()
    return mgr, mgr_mod


def _patch_paths(mgr_mod, root):
    """把 manager 的扩展目录与清单指向临时目录。"""
    old = (mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON)
    mgr_mod.EXTENSION_DIR = os.path.join(root, "extensions")
    mgr_mod.INSTALLED_JSON = os.path.join(
        root, "config", "installed_extensions.json")
    return old


def test_delete_cascade():
    root = tempfile.mkdtemp(prefix="ext_delete_")
    manifests = {
        "A": _StubManifest("A"),
        "B": _StubManifest("B", deps=["A"]),
    }
    flags = {"A": True, "B": True}
    mgr, mgr_mod = _build_manager(manifests, flags, ["A", "B"])
    old = _patch_paths(mgr_mod, root)
    try:
        make_ext(root, "A")
        make_ext(root, "B", deps=["A"])
        res = mgr.delete_extension("A", cascade=True, return_details=True)
        check("delete cascade: success", res["success"] is True, str(res))
        check("delete cascade: B disabled", res["disabled"] == ["B"], str(res))
        check("delete cascade: A folder removed",
              not os.path.isdir(os.path.join(root, "extensions", "A")))
        check("delete cascade: B folder kept",
              os.path.isdir(os.path.join(root, "extensions", "B")))
        check("delete cascade: B flag off", flags["B"] is False)
        with open(mgr_mod.INSTALLED_JSON, encoding="utf-8") as f:
            saved = json.load(f)
        check("delete cascade: installed saved once",
              saved == [{"id": "B", "enabled": False}], str(saved))

        bool_result = mgr.delete_extension("B")
        check("delete leaf: bool compat", bool_result is True, str(bool_result))
        check("delete missing: details error",
              mgr.delete_extension("nope", return_details=True)["success"] is False)
    finally:
        mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON = old
        shutil.rmtree(root, ignore_errors=True)


def test_delete_failure_rollback():
    root = tempfile.mkdtemp(prefix="ext_delete_fail_")
    manifests = {
        "A": _StubManifest("A"),
        "B": _StubManifest("B", deps=["A"]),
    }
    flags = {"A": True, "B": True}
    mgr, mgr_mod = _build_manager(manifests, flags, ["A", "B"])
    old = _patch_paths(mgr_mod, root)
    original_rmtree = mgr_mod._rmtree

    def _boom(path):
        raise OSError("busy")

    try:
        make_ext(root, "A")
        make_ext(root, "B", deps=["A"])
        mgr_mod._rmtree = _boom
        res = mgr.delete_extension("A", cascade=True, return_details=True)
        check("delete failure: success False", res["success"] is False, str(res))
        check("delete failure: error kept", "busy" in res["error"], str(res))
        check("delete failure: B flag rolled back", flags["B"] is True)
        check("delete failure: A folder kept",
              os.path.isdir(os.path.join(root, "extensions", "A")))
    finally:
        mgr_mod._rmtree = original_rmtree
        mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON = old
        shutil.rmtree(root, ignore_errors=True)


def test_delete_cascade_chain():
    root = tempfile.mkdtemp(prefix="ext_delete_chain_")
    manifests = {
        "A": _StubManifest("A"),
        "B": _StubManifest("B", deps=["A"]),
        "C": _StubManifest("C", deps=["B"]),
    }
    flags = {"A": True, "B": True, "C": True}
    mgr, mgr_mod = _build_manager(manifests, flags, ["A", "B", "C"])
    old = _patch_paths(mgr_mod, root)
    try:
        make_ext(root, "A")
        make_ext(root, "B", deps=["A"])
        make_ext(root, "C", deps=["B"])
        res = mgr.delete_extension("A", cascade=True, return_details=True)
        check("chain: success", res["success"] is True, str(res))
        check("chain: B and C disabled",
              set(res["disabled"]) == {"B", "C"}, str(res))
        check("chain: flags off", flags["B"] is False and flags["C"] is False)
        check("chain: only A folder removed",
              not os.path.isdir(os.path.join(root, "extensions", "A"))
              and os.path.isdir(os.path.join(root, "extensions", "B"))
              and os.path.isdir(os.path.join(root, "extensions", "C")))
    finally:
        mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON = old
        shutil.rmtree(root, ignore_errors=True)


def test_delete_requires_cascade():
    root = tempfile.mkdtemp(prefix="ext_delete_guard_")
    manifests = {
        "A": _StubManifest("A"),
        "B": _StubManifest("B", deps=["A"]),
    }
    flags = {"A": True, "B": True}
    mgr, mgr_mod = _build_manager(manifests, flags, ["A", "B"])
    old = _patch_paths(mgr_mod, root)
    try:
        make_ext(root, "A")
        make_ext(root, "B", deps=["A"])
        res = mgr.delete_extension("A", return_details=True)
        check("guard: no cascade rejected", res["success"] is False, str(res))
        check("guard: A folder kept",
              os.path.isdir(os.path.join(root, "extensions", "A")))
        check("guard: flags untouched", flags["A"] is True and flags["B"] is True)
    finally:
        mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON = old
        shutil.rmtree(root, ignore_errors=True)


def test_delete_save_failure_rollback():
    root = tempfile.mkdtemp(prefix="ext_delete_save_")
    manifests = {
        "A": _StubManifest("A"),
        "B": _StubManifest("B", deps=["A"]),
    }
    flags = {"A": True, "B": True}
    mgr, mgr_mod = _build_manager(manifests, flags, ["A", "B"])
    old = _patch_paths(mgr_mod, root)
    original_save = mgr_mod.ExtensionManager._save_installed
    try:
        make_ext(root, "A")
        make_ext(root, "B", deps=["A"])
        mgr_mod.ExtensionManager._save_installed = lambda self: False
        res = mgr.delete_extension("A", cascade=True, return_details=True)
        check("save fail: success False", res["success"] is False, str(res))
        check("save fail: flags rolled back",
              flags["A"] is True and flags["B"] is True)
        check("save fail: A folder kept",
              os.path.isdir(os.path.join(root, "extensions", "A")))
    finally:
        mgr_mod.ExtensionManager._save_installed = original_save
        mgr_mod.EXTENSION_DIR, mgr_mod.INSTALLED_JSON = old
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_validate_and_conflict()
    test_import_hook()
    test_dependency_helpers()
    test_delete_cascade()
    test_delete_failure_rollback()
    test_delete_cascade_chain()
    test_delete_requires_cascade()
    test_delete_save_failure_rollback()
    total = len(PASS) + len(FAIL)
    print(f"\n=== {len(PASS)}/{total} passed, {len(FAIL)} failed ===")
    if FAIL:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
