"""StarDebate ★ 扩展包覆盖引导（阶段一）
============================================================================
纯 Python（仅 stdlib），必须在任何业务模块 import 之前执行。

职责：
  1. 扫描 extensions/*/extension.json，读取 overrides / dependencies / entry
  2. 读取用户配置目录 config/installed_extensions.json 得到已启用集合
  3. 依赖校验（缺失/未启用）→ 循环依赖 → 覆盖冲突 → 拓扑排序
  4. 安装 sys.meta_path import hook（.py 覆盖）与资源覆盖表
  5. 输出 status_report() 供阶段二与 UI 展示

不负责：entry 模块 import（由阶段二 ExtensionManager.load_enabled 完成）、
        UI 交互、配置保存。
============================================================================
"""
import os
import sys
import json
import importlib.util
import importlib.machinery

from .dependency import topo_order, find_cycles

_overlay = None


def _normalize_rel(path: str) -> str:
    """把路径标准化为正斜杠相对路径，用于 target 比对。"""
    if not path:
        return ""
    norm = str(path).replace("\\", "/").lstrip("/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _module_name_from_target(target: str) -> str:
    """workers/materials/notes/notes_manager.py -> workers.materials.notes.notes_manager"""
    rel = target[:-3] if target.endswith(".py") else target
    name = rel.replace("/", ".")
    if name.endswith(".__init__"):
        name = name[: -len(".__init__")]
    return name


class ExtensionManifest:
    """单个扩展包的清单（覆盖模式，不再有 main.py 生命周期）。"""

    def __init__(self, ext_id: str, folder: str, data: dict):
        self.ext_id = ext_id
        self.folder = folder
        self.name = data.get("name", ext_id)
        self.version = data.get("version", "1.0.0")
        self.author = data.get("author", "未知")
        self.description = data.get("description", "")
        self.min_app_version = data.get("min_app_version", "")
        self.tags = data.get("tags", []) or []
        self.entry = data.get("entry", "") or ""
        self.dependencies = [str(d) for d in (data.get("dependencies") or [])]

        self.overrides = []      # [{"target": rel, "source": rel}]
        self.warnings = []       # 清单级警告（source 缺失等）
        for item in (data.get("overrides") or []):
            if not isinstance(item, dict):
                continue
            target = _normalize_rel(str(item.get("target", "")))
            source = _normalize_rel(str(item.get("source", "")))
            if not target or not source:
                self.warnings.append(f"overrides 条目缺少 target/source: {item}")
                continue
            src_abs = os.path.join(self.folder, source.replace("/", os.sep))
            if not os.path.isfile(src_abs):
                self.warnings.append(f"覆盖源文件不存在: {source}")
                continue
            self.overrides.append({"target": target, "source": source})

    @property
    def manifest_path(self) -> str:
        return os.path.join(self.folder, "extension.json")

    @property
    def targets(self):
        return [o["target"] for o in self.overrides]

    def source_abs(self, source: str) -> str:
        return os.path.join(self.folder, source.replace("/", os.sep))

    def entry_abs(self) -> str:
        if not self.entry:
            return ""
        return os.path.join(self.folder, self.entry.replace("/", os.sep))

    @classmethod
    def parse(cls, ext_id: str, folder: str):
        path = os.path.join(folder, "extension.json")
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        return cls(ext_id, folder, data)


class ExtensionImportHook:
    """MetaPathFinder：命中的模块优先从扩展包的 source 加载。

    只处理 importlib 的首次 import；已加载模块不受影响，
    因此必须在任何业务模块 import 之前安装。
    """

    def __init__(self, module_map: dict, package_roots: dict):
        self._module_map = module_map      # {module_name: abs_source}
        self._package_roots = package_roots  # {module_name: 本体的包目录}

    def find_spec(self, fullname, path=None, target=None):
        src = self._module_map.get(fullname)
        if not src or not os.path.isfile(src):
            return None
        package_root = self._package_roots.get(fullname)
        if package_root:
            spec = importlib.util.spec_from_file_location(
                fullname, src,
                submodule_search_locations=[package_root],
            )
        else:
            spec = importlib.util.spec_from_file_location(fullname, src)
        if spec is not None:
            spec.loader = importlib.machinery.SourceFileLoader(fullname, src)
            # 标记来源，便于诊断
            try:
                spec.origin_ext = "stardebate-extension"
            except Exception:
                pass
        return spec


class ExtensionOverlay:
    """覆盖状态机：扫描 → 校验 → 生效。"""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.extension_dir = os.path.join(self.root, "extensions")
        from workers.platform.app_config.config_paths import get_config_path
        self.installed_json = get_config_path("config/installed_extensions.json")

        self.manifests = {}        # {ext_id: ExtensionManifest}
        self.enabled_ids = []      # 最终生效顺序（拓扑排序后）
        self.skipped = []          # [{"id","name","reason"}]
        self.warnings = []         # 全局警告
        self.module_map = {}
        self.package_roots = {}
        self.resource_map = {}
        self.hook = None
        self.booted = False

        self._enabled_flags = {}   # {ext_id: bool}（来自 installed_extensions.json）
        self._installed_order = [] # 磁盘清单中的顺序，作为同层排序依据

    # ── 扫描 ──────────────────────────────────────────────

    def scan(self):
        self.manifests.clear()
        self._enabled_flags.clear()
        self._installed_order.clear()

        if os.path.isdir(self.extension_dir):
            for entry in sorted(os.listdir(self.extension_dir)):
                folder = os.path.join(self.extension_dir, entry)
                if not os.path.isdir(folder) or entry.startswith("."):
                    continue
                if entry == "__pycache__":
                    continue
                mf = ExtensionManifest.parse(entry, folder)
                if mf is not None:
                    self.manifests[entry] = mf

        if os.path.isfile(self.installed_json):
            try:
                with open(self.installed_json, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for item in data:
                    ext_id = str(item.get("id", ""))
                    if not ext_id:
                        continue
                    self._enabled_flags[ext_id] = bool(item.get("enabled", True))
                    self._installed_order.append(ext_id)
            except Exception as e:
                self.warnings.append(f"读取 installed_extensions.json 失败: {e}")

    # ── 校验 ──────────────────────────────────────────────

    def _enabled_candidates(self):
        ids = []
        for ext_id in self._installed_order:
            if ext_id in self.manifests and self._enabled_flags.get(ext_id, False):
                ids.append(ext_id)
        order_index = {e: n for n, e in enumerate(self._installed_order)}
        ids.sort(key=lambda i: order_index.get(i, 1 << 30))
        return ids

    def validate(self):
        self.skipped.clear()
        active = set(self._enabled_candidates())
        deps = {i: list(self.manifests[i].dependencies) for i in self.manifests}

        # 1) 依赖缺失 / 依赖未启用：反复迭代直到稳定（传递性移除）
        changed = True
        while changed:
            changed = False
            for ext_id in sorted(active):
                missing = [d for d in deps.get(ext_id, []) if d not in active]
                if missing:
                    active.discard(ext_id)
                    self._skip(ext_id, "缺少依赖: " + ", ".join(missing))
                    changed = True

        # 2) 循环依赖：整环移除
        active_deps = {i: [d for d in deps.get(i, []) if d in active] for i in active}
        for cycle in find_cycles(active_deps):
            names = " → ".join(cycle + [cycle[0]])
            for ext_id in cycle:
                if ext_id in active:
                    active.discard(ext_id)
                    self._skip(ext_id, f"循环依赖: {names}")

        # 3) 覆盖冲突：按拓扑序先到先得，后来者不可启用
        ordered = topo_order(list(active), deps, self._priority())
        owner = {}
        for ext_id in ordered:
            if ext_id not in active:
                continue
            targets = self.manifests[ext_id].targets
            conflict = next((t for t in targets if t in owner), "")
            if conflict:
                active.discard(ext_id)
                self._skip(
                    ext_id,
                    f"与 {owner[conflict]} 覆盖同一本体文件: {conflict}",
                )
                continue
            for t in targets:
                owner[t] = ext_id

        # 4) 最终顺序
        self.enabled_ids = [i for i in ordered if i in active]

    def _priority(self):
        order_index = {e: n for n, e in enumerate(self._installed_order)}
        return {i: order_index.get(i, 1 << 30) for i in self.manifests}

    def _skip(self, ext_id: str, reason: str):
        mf = self.manifests.get(ext_id)
        self.skipped.append({
            "id": ext_id,
            "name": mf.name if mf else ext_id,
            "reason": reason,
        })

    # ── 生效 ──────────────────────────────────────────────

    def build_maps(self):
        self.module_map.clear()
        self.package_roots.clear()
        self.resource_map.clear()

        for ext_id in self.enabled_ids:
            mf = self.manifests[ext_id]
            for item in mf.overrides:
                target = item["target"]
                src = mf.source_abs(item["source"])
                if target.endswith(".py"):
                    module_name = _module_name_from_target(target)
                    if not module_name:
                        continue
                    self.module_map[module_name] = src
                    if target.endswith("/__init__.py"):
                        pkg_dir = os.path.join(
                            self.root, os.path.dirname(target).replace("/", os.sep))
                        self.package_roots[module_name] = pkg_dir
                else:
                    self.resource_map[target] = src

    def install_hook(self):
        if self.hook is not None:
            return
        self.hook = ExtensionImportHook(dict(self.module_map), dict(self.package_roots))
        sys.meta_path.insert(0, self.hook)

    def bootstrap(self):
        if self.booted:
            return self
        self.scan()
        self.validate()
        self.build_maps()
        self.install_hook()
        self.booted = True
        return self

    # ── 查询 ──────────────────────────────────────────────

    def is_enabled(self, ext_id: str) -> bool:
        return ext_id in self.enabled_ids

    def resolve_resource(self, rel_path: str) -> str:
        """返回资源实际路径：扩展包覆盖优先，否则回退本体路径。"""
        norm = _normalize_rel(rel_path)
        src = self.resource_map.get(norm)
        if src and os.path.isfile(src):
            return src
        return os.path.join(self.root, rel_path)

    def status_report(self) -> dict:
        return {
            "enabled": list(self.enabled_ids),
            "skipped": list(self.skipped),
            "warnings": list(self.warnings),
            "module_overrides": dict(self.module_map),
            "resource_overrides": dict(self.resource_map),
        }


# ══════════════════════════════════════════════════════════════════
#  模块级入口
# ══════════════════════════════════════════════════════════════════

def bootstrap(root: str = None, force: bool = False) -> ExtensionOverlay:
    """阶段一入口。root 缺省时按源码/EXE 环境自动推导。"""
    global _overlay
    if _overlay is not None and not force:
        return _overlay
    if root is None:
        root = _guess_root()
    _overlay = ExtensionOverlay(root)
    try:
        _overlay.bootstrap()
    except Exception as e:
        # 引导失败不能让应用起不来：记录后回退为无覆盖状态
        _overlay.warnings.append(f"扩展包覆盖引导失败: {e}")
        _overlay.enabled_ids = []
        _overlay.module_map.clear()
        _overlay.resource_map.clear()
    return _overlay


def get_overlay() -> ExtensionOverlay:
    global _overlay
    if _overlay is None:
        _overlay = bootstrap()
    return _overlay


def resolve_resource(rel_path: str) -> str:
    """资源解析入口：优先返回扩展包覆盖文件。"""
    try:
        return get_overlay().resolve_resource(rel_path)
    except Exception:
        return os.path.join(_guess_root(), rel_path)


def _guess_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    # 向上找到含 StarDebate.py 的项目根；不写死层数，
    # 本模块已从 workers/extensibility/extension_manager/ 搬到 workers/extensibility/extension_manager/。
    d = os.path.dirname(os.path.abspath(__file__))
    while d != os.path.dirname(d):
        if os.path.isfile(os.path.join(d, "StarDebate.py")):
            break
        d = os.path.dirname(d)
    return d
