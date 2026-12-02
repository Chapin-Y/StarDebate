"""StarDebate ★ 扩展包系统
============================================================================
扩展包（.sep）= 文件覆盖单元：
  - 通过 extension.json 的 overrides 声明要替换的本体文件
  - .py 走 import hook（内存态），资源文件走 resolve_resource 路径映射
  - 依赖关系用 dependencies 声明，启动时拓扑排序
  - 不支持热加载，启用/禁用后重启生效

模块分工：
  overlay.py    阶段一引导（启动器最早期，纯 stdlib）
  dependency.py 拓扑排序 / 循环检测 / 冲突 / 依赖树布局
  manager.py    阶段二管理（安装、状态切换、entry import）
  panel_manager.py  管理面板 UI
  dep_graph_dialog.py 依赖导图弹窗

重要：本文件必须保持轻量（仅 stdlib），因为 overlay 会在任何业务模块
      之前被导入，若此处引入项目模块会破坏覆盖顺序。
============================================================================
"""
from .overlay import (
    bootstrap,
    get_overlay,
    resolve_resource,
)

__all__ = [
    "bootstrap",
    "get_overlay",
    "resolve_resource",
    "get_manager",
    "reset_manager",
    "set_main_window",
    "get_main_window",
    "ExtensionManager",
    "ExtensionInfo",
]


def __getattr__(name):
    """延迟导入 manager 内的符号，避免 overlay 加载期循环依赖。"""
    if name in ("get_manager", "reset_manager", "set_main_window",
                "get_main_window", "ExtensionManager", "ExtensionInfo"):
        from workers.extensibility.extension_manager import manager as _manager_mod
        return getattr(_manager_mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
