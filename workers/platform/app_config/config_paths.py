"""配置路径解析：分离随包默认配置与用户数据目录。

两套根目录：
  - 打包/资源根（get_packaged_base_dir / get_packaged_path）：
    源码版 = 项目根，EXE 版 = EXE 所在目录。存放 style/ icon/ 等静态资源
    与只读默认配置 config/config.defaults.json。
  - 用户配置根（get_config_base_dir / get_config_path）：
    固定为 %APPDATA%/StarDebate（可用环境变量 STARDEBATE_CONFIG_DIR 覆盖），
    所有可写配置（config.json / api_config.json / 各设置页 JSON / 会话等）
    均写在这里，更新器永不覆盖，也不随包分发。

使用方式：
    from workers.platform.app_config.config_paths import get_config_path, ensure_config_dir

    # 程序启动时调用一次（创建用户目录 + 首启迁移旧配置）
    ensure_config_dir()

    # 任何读写用户配置的地方
    path = get_config_path("config/config.json")

    # 读取随包只读默认值
    from workers.platform.app_config.config_paths import load_defaults
"""

import json
import os
import sys
import shutil

_CONFIG_DIR: str | None = None
_PACKAGED_DIR: str | None = None
_DEFAULTS_CACHE: dict | None = None

#: 旧版（用户配置随包放在安装目录 config/）中属于用户态的文件，
#: 首次启动时从打包目录 config/ 迁移到用户目录。
#: 更新器/发布脚本也复用此清单识别旧版用户状态路径。
LEGACY_USER_CONFIG_FILES = (
    "config.json",
    "api_config.json",
    "aliases.json",
    "keyboard_shortcuts.json",
    "installed_plugins.json",
    "installed_extensions.json",
    "storage_settings.json",
    "stardebate_index.json",
    "stardebate_format_config.json",
    "log_settings.json",
    "debug_console.json",
    "debug_monitor.json",
    "debug_ai_stats.json",
    "chronicle_config.json",
    "native_log_config.json",
    "svg_renderer.json",
    "competition_formats.json",
    "web_ai_config.json",
)
LEGACY_USER_CONFIG_DIRS = ("web_ai_sessions",)
_LEGACY_USER_BASE_DIRS = ("custom_formats",)
LEGACY_API_KEY_STORE = ".api_key_store"
_MIGRATION_MARKER = ".migrated_v2"


def _compute_source_base() -> str:
    """源码版：从 __file__ 向上找到含 StarDebate.py 的项目根（与 icon/ 同级）。

    不写死上溯层数：本模块从 workers/platform/app_config/ 搬到 workers/platform/app_config/
    后层数已变，靠层数推导会静默指错目录。
    """
    d = os.path.dirname(os.path.abspath(__file__))
    while d != os.path.dirname(d):
        if os.path.isfile(os.path.join(d, "StarDebate.py")):
            break
        d = os.path.dirname(d)
    return d


def get_user_config_base_dir() -> str:
    """获取用户数据根目录（可写配置的唯一根）。

    - 默认 %APPDATA%/StarDebate（Windows）/ ~/Library/Application Support/StarDebate（macOS）
      / ~/.config/StarDebate（Linux）
    - 环境变量 STARDEBATE_CONFIG_DIR 覆盖（测试 / 便携场景）
    """
    env = os.environ.get("STARDEBATE_CONFIG_DIR")
    if env:
        return os.path.abspath(env)
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(appdata, "StarDebate")
    if sys.platform == "darwin":
        return os.path.join(
            os.path.expanduser("~/Library/Application Support"), "StarDebate"
        )
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(xdg, "StarDebate")


def get_config_base_dir() -> str:
    """获取用户配置的基础目录（可写）。

    在该目录下应有 'config/' 子目录存放所有用户态 JSON 配置文件。
    """
    global _CONFIG_DIR
    if _CONFIG_DIR is not None:
        return _CONFIG_DIR
    _CONFIG_DIR = get_user_config_base_dir()
    return _CONFIG_DIR


def get_packaged_base_dir() -> str:
    """获取静态资源根目录（样式/字体/图标/默认配置）。

    v6.0.0+ 架构：所有资源外置于 EXE 同级目录，不再打包进 _internal/。
    """
    global _PACKAGED_DIR
    if _PACKAGED_DIR is not None:
        return _PACKAGED_DIR

    if getattr(sys, 'frozen', False):
        # v6.0.0+：资源在 EXE 同级目录（外置，非 _MEIPASS）
        _PACKAGED_DIR = os.path.dirname(sys.executable)
    else:
        _PACKAGED_DIR = _compute_source_base()
    return _PACKAGED_DIR


def reset_path_cache() -> None:
    """清空路径与默认值缓存（进程内切换 STARDEBATE_CONFIG_DIR 时使用）。"""
    global _CONFIG_DIR, _PACKAGED_DIR, _DEFAULTS_CACHE
    _CONFIG_DIR = None
    _PACKAGED_DIR = None
    _DEFAULTS_CACHE = None


def get_config_path(relative: str) -> str:
    """获取用户配置文件的完整路径。

    Args:
        relative: 相对于用户配置基础目录的路径，例如 "config/config.json"

    Returns:
        该文件的绝对路径
    """
    return os.path.join(get_config_base_dir(), relative)


def get_packaged_path(relative: str) -> str:
    """获取打包目录下文件的完整路径。

    Args:
        relative: 相对于打包基础目录的路径，例如 "style/themes/..."

    Returns:
        该文件的绝对路径
    """
    return os.path.join(get_packaged_base_dir(), relative)


def get_defaults_path() -> str:
    """随包只读默认配置文件 config/config.defaults.json 的路径。"""
    return os.path.join(get_packaged_base_dir(), "config", "config.defaults.json")


def load_defaults() -> dict:
    """读取随包默认配置（进程内缓存；文件缺失/损坏返回空 dict）。"""
    global _DEFAULTS_CACHE
    if _DEFAULTS_CACHE is not None:
        return _DEFAULTS_CACHE
    try:
        with open(get_defaults_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        _DEFAULTS_CACHE = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _DEFAULTS_CACHE = {}
    return _DEFAULTS_CACHE


def get_default_section(name: str) -> dict:
    """读取默认配置的某个顶层分区（如 "api" / "pages"）。"""
    section = load_defaults().get(name)
    return section if isinstance(section, dict) else {}


def get_page_defaults(page_name: str) -> dict:
    """读取默认配置 pages 分区下某个页面/子系统的默认字典（返回副本）。"""
    import copy
    pages = get_default_section("pages")
    section = pages.get(page_name)
    return copy.deepcopy(section) if isinstance(section, dict) else {}


#: 默认配置中的保留分区键，不属于应用级配置键
_RESERVED_DEFAULT_KEYS = ("api", "pages")


def app_config_defaults() -> dict:
    """默认配置中的应用级默认键（不含 api/pages 分区）。"""
    return {
        k: v for k, v in load_defaults().items()
        if k not in _RESERVED_DEFAULT_KEYS
    }


def load_app_config() -> dict:
    """读取合并后的应用配置：随包默认值打底 + 用户 config.json 覆盖。"""
    merged = dict(app_config_defaults())
    try:
        with open(get_config_path("config/config.json"), "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            merged.update(user)
    except (OSError, ValueError):
        pass
    return _with_default_version(merged)


def _with_default_version(merged: dict) -> dict:
    try:
        merged["version"] = load_defaults().get(
            "version", merged.get("version", "1.0.0")
        )
    except Exception:
        pass
    return merged


def get_theme_name(default: str = "notion_dark") -> str:
    """读取当前主题名（默认值打底 + 用户覆盖）。"""
    return str(load_app_config().get("theme") or default)


def save_app_config_updates(updates: dict) -> bool:
    """把指定键写入用户 config.json（差量写入：等于默认值的键不落盘，version 不写入）。

    读路径是"默认打底 + 用户覆盖"，所以用户文件只保存与默认不同的键与
    纯本机态键，防止默认值被固化导致升级后新默认不生效。

    Returns:
        写入成功返回 True，失败返回 False
    """
    path = get_config_path("config/config.json")
    defaults = app_config_defaults()
    user: dict = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            user = loaded
    except (OSError, ValueError):
        pass
    for key, value in updates.items():
        if key == "version" or key in _RESERVED_DEFAULT_KEYS:
            continue
        if key in defaults and defaults[key] == value:
            user.pop(key, None)
        else:
            user[key] = value
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(user, f, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def _legacy_migration_config_dirs(packaged_root: str) -> list[str]:
    """旧版用户配置的候选来源目录（按优先级）。

    1. 打包目录 config/（源码版 / 旧版覆盖安装时仍在此）
    2. backups/*_config（旧版更新器在删除被移除的配置前做的全量备份；
       升级到新版时旧更新器可能已按清单删除 config/config.json 等文件）
    """
    candidates = [os.path.join(packaged_root, "config")]
    backups_dir = os.path.join(packaged_root, "backups")
    try:
        names = [
            os.path.join(backups_dir, n)
            for n in os.listdir(backups_dir)
            if n.endswith("_config") and os.path.isdir(os.path.join(backups_dir, n))
        ]
        names.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        candidates.extend(names)
    except OSError:
        pass
    return candidates


def _migrate_legacy_user_config() -> None:
    """首启迁移：把旧版散落在打包/安装目录 config/ 里的用户态文件搬到用户目录。

    - 只执行一次（写迁移标记 .migrated_v2）
    - 用户目录已存在的文件不覆盖
    - 新装用户打包目录没有这些文件（打包已排除），自然无事发生
    - 若旧版更新器已把 config/config.json 等从安装目录删除，则回退到
      backups/*_config 同步备份目录中恢复
    """
    user_root = get_config_base_dir()
    user_config_dir = os.path.join(user_root, "config")
    marker = os.path.join(user_config_dir, _MIGRATION_MARKER)
    if os.path.exists(marker):
        return
    packaged_root = get_packaged_base_dir()
    source_dirs = [
        d for d in _legacy_migration_config_dirs(packaged_root) if os.path.isdir(d)
    ]

    for src_dir in source_dirs:
        for fname in LEGACY_USER_CONFIG_FILES:
            src = os.path.join(src_dir, fname)
            dst = os.path.join(user_config_dir, fname)
            if os.path.isfile(src) and not os.path.exists(dst):
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
        for dname in LEGACY_USER_CONFIG_DIRS:
            src = os.path.join(src_dir, dname)
            dst = os.path.join(user_config_dir, dname)
            if os.path.isdir(src) and not os.path.exists(dst):
                try:
                    shutil.copytree(src, dst)
                except OSError:
                    pass
        key_store = os.path.join(src_dir, LEGACY_API_KEY_STORE)
        dst_key = os.path.join(user_config_dir, LEGACY_API_KEY_STORE)
        if os.path.isfile(key_store) and not os.path.exists(dst_key):
            try:
                shutil.copy2(key_store, dst_key)
            except OSError:
                pass

    for dname in _LEGACY_USER_BASE_DIRS:
        src = os.path.join(packaged_root, dname)
        dst = os.path.join(user_root, dname)
        if os.path.isdir(src) and not os.path.exists(dst):
            try:
                shutil.copytree(src, dst)
            except OSError:
                pass

    user_config_file = os.path.join(user_config_dir, "config.json")
    if os.path.isfile(user_config_file):
        _normalize_user_config_file(user_config_file)

    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write("1")
    except OSError:
        pass


def _normalize_user_config_file(path: str) -> None:
    """把旧版全量 config.json 收敛为纯用户覆盖：剔除 version 与等于默认值的键。"""
    try:
        defaults = app_config_defaults()
        with open(path, "r", encoding="utf-8") as f:
            user = json.load(f)
        if not isinstance(user, dict):
            return
        pruned = {
            k: v for k, v in user.items()
            if k != "version" and (k not in defaults or defaults[k] != v)
        }
        if pruned != user:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(pruned, f, ensure_ascii=False, indent=2)
    except (OSError, ValueError):
        pass


def ensure_config_dir() -> None:
    """确保持久化用户配置目录存在，并在首次启动时迁移旧版安装目录配置。"""
    os.makedirs(os.path.join(get_config_base_dir(), "config"), exist_ok=True)
    _migrate_legacy_user_config()
