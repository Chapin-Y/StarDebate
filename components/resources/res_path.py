"""资源路径统一解析：源码版与 EXE 版共享同一套路径逻辑。

v6.0.0+ 架构中，所有资源（style/、icon/）外置于 EXE 同级目录，
不再打包进 _internal/。本模块提供一个函数 get_resource_root()，
在任何文件中调用它都能得到正确的"资源根目录"。

在源码开发环境中，资源根 = 项目根（含 StarDebate.py 的目录）。
在 EXE 打包环境中，资源根 = sys.executable 所在目录。

本模块位于 components/resources/，属于目录体系重排后的位置；根目录靠向上
查找 StarDebate.py 定位，因此后续再调整目录层级也不会失效。
"""
import os
import sys

_get_resource_root_cache: str | None = None


def get_resource_root() -> str:
    """获取资源根目录（style/、icon/ 所在的父目录）。"""
    global _get_resource_root_cache
    if _get_resource_root_cache is not None:
        return _get_resource_root_cache

    if getattr(sys, 'frozen', False):
        # EXE 版：所有资源在 EXE 同级目录
        _get_resource_root_cache = os.path.dirname(sys.executable)
    else:
        # 源码版：从 __file__ 向上找到含 StarDebate.py 的目录作为项目根。
        # 不写死上溯层数，目录体系再调整也不会静默指错根目录。
        _d = os.path.dirname(os.path.abspath(__file__))
        while _d != os.path.dirname(_d):
            if os.path.isfile(os.path.join(_d, "StarDebate.py")):
                break
            _d = os.path.dirname(_d)
        _get_resource_root_cache = _d
    return _get_resource_root_cache


def get_resource_path(relative: str) -> str:
    """获取资源根目录下某文件的完整路径。

    Args:
        relative: 相对于资源根目录的路径，例如 "style/themes/notion_dark/theme.json"
    """
    return os.path.join(get_resource_root(), relative)


def resolve_resource(relative: str) -> str:
    """获取资源实际路径：扩展包覆盖优先，否则回退本体路径。

    与 get_resource_path 的区别：本函数会查询扩展包覆盖表，
    用于 QSS / 图标 / 菜单注册表等允许被扩展包替换的资源。

    扩展包只提供只读视图，应用自身写回配置仍应使用
    get_config_path()（写本体文件）。
    """
    if os.path.isabs(relative):
        return relative
    try:
        from workers.extensibility.extension_manager.overlay import get_overlay
        overlay = get_overlay()
        if getattr(overlay, "booted", False):
            return overlay.resolve_resource(relative)
    except Exception:
        pass
    return os.path.join(get_resource_root(), relative)
