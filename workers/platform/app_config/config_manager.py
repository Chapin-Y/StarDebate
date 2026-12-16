"""AppConfigManager：应用配置持久化（config.json + api_config.json）和样式加载"""
import os
import json
import logging

from PyQt5.QtGui import QFont

# ── 配置路径分离：持久化配置 vs 打包资源 ──────────────────────────
from workers.platform.app_config.config_paths import (
    get_packaged_base_dir,
    get_defaults_path,
    load_defaults,
    app_config_defaults,
)


class AppConfigManager:
    """管理应用级配置文件和主题样式加载

    API 配置文件 (api_config.json) 使用字段级本机加密（Windows DPAPI）：
      - 每个服务商桶的 Key 存为 api_key_enc，明文 api_key 不再落盘
      - 其余字段（端点/模型/温度）保持明文可读，便于排障
      - 迁移在启动时由 ensure_secure_storage() 显式执行一次，读路径只读不写
      - 所有消费者（Worker / 插件 / 管理器）仍只需读 api_key，无需改动

    路径分离说明：
      - config.json / api_config.json → 用户配置目录（%APPDATA%/StarDebate/config/，
        可用 STARDEBATE_CONFIG_DIR 覆盖；仅保存用户覆盖值与本机态）
      - config.defaults.json → 随包只读默认值（源码版项目根 / EXE 版可执行文件同级 config/）
      - style/themes/ → 打包资源目录（源码版项目根 / EXE 版可执行文件同级）
    """

    DEFAULT_THEME = "notion_dark"

    #: 默认文件缺失/损坏时的最小内置兜底（正常情况一律以 config.defaults.json 为准）
    _FALLBACK_DEFAULTS = {
        "version": "1.0.0",
        "theme": DEFAULT_THEME,
        "simplify_tree_names": True,
        "show_ai_status_button": False,
        "vcs_auto_commit": True,
        "vcs_auto_push": False,
    }

    #: 默认文件中不属于应用级配置的保留分区键
    _RESERVED_DEFAULT_KEYS = ("api", "pages")

    # 启动优化：以下模板作用于初始隐藏的面板，交由 DeferredStyleApplier
    # 在对应容器首次 Show 时按子树应用，避免启动时重算全部 1394 个控件样式。
    # 其余模板（含容器映射不明确的弹窗）仍在启动时应用到主窗口。
    # 可安全按子树延迟的模板 → 容器 objectName（容器明确且为面板根）
    DEFERRED_QSS_CONTAINERS = {
        "ai_analysis.qss": "analysisPage",
        "ai_expand.qss": "aiExpandPanel",
        "changelog.qss": "changelogView",
        "crash_monitor_popup.qss": "crashPopup",
        # cross_examination.qss 不纳入延迟：同一份模板同时服务模拟质询
        # （crossExamPage）与模拟接质（acceptExamPage）两个页面，只绑定
        # 前者会让接质页一条规则都拿不到（聊天区退回 Qt 默认浅色 palette，
        # 深色主题下出现整块白底）。规则全为 #id 精确选择器，随主窗口
        # 样式表生效不会污染其他页面。
        # debug_console.qss 不纳入延迟：调试台是独立顶层窗口（DebugConsoleWindow），
        # 主窗口样式表不会传播到它，改由窗口 _load_style() 自己读取模板上色。
        "extension.qss": "extensionManagerPage",
        # material_pool.qss 不纳入延迟：它的样式跨越左侧文件面板与
        # centre_stack 里的 4 个页面，没有公共容器可绑定（原先写的
        # "materialPoolPanel" 在代码中不存在，导致整份样式从未应用）。
        # 规则均为 #id 精确选择器，直接随主窗口样式表生效。
        "notes.qss": "notesPanel",
        "plugins.qss": "pluginPanel",
        # ref_doc.qss 不纳入延迟：refDocPage 与 refCardsPage 都注入 centre_stack，
        # 原容器名 refDocPanel 在代码中不存在（实际是 refDocPage）。
        "speech_editor.qss": "speechPage",
        "speech_writer.qss": "speechWriterPanel",
        # stardebate_editor.qss 不纳入延迟：.stardebate 模块编辑走各功能模块自带页面
        # （见 StardebateEditorManager.open_module_editor），原容器 stardebateEditorPanel
        # 在代码中不存在；文件保留供未来独立编辑器复用。
        "stardebate_module_panel.qss": "stdbModulePanel",
        "tournament.qss": "tournamentPanel",
        "training.qss": "trainingPanel",
        "welcome_guide.qss": "welcomeGuidePanel",
    }

    def __init__(self, mw, config_file: str, api_config_file: str,
                 defaults_file: str = None):
        """
        Args:
            mw: StarDebateWindow 实例引用，需提供 _update_status(msg), version_label, setStyleSheet 等方法
            config_file: config.json 完整路径（用户可写目录，仅存覆盖值与本机态）
            api_config_file: api_config.json 完整路径（用户可写目录）
            defaults_file: config.defaults.json 完整路径（随包只读默认值）
        """
        self._mw = mw
        self.CONFIG_FILE = config_file
        self.API_CONFIG_FILE = api_config_file
        self.DEFAULTS_FILE = defaults_file or get_defaults_path()
        # ── 主题样式路径始终从打包资源目录读取 ───────────────────
        self._project_root = get_packaged_base_dir()

        # ── API 配置旧密文读取器（仅用于一次性迁移）──
        from workers.platform.api_config_encrypt import APIEncryptEngine
        config_dir = os.path.dirname(os.path.abspath(api_config_file))
        self._api_encrypt = APIEncryptEngine(config_dir)

    # ========== 应用配置 (config.json) ==========

    def _load_app_defaults(self) -> dict:
        """读取随包默认配置中的应用级默认键（带最小内置兜底）。"""
        data = None
        defaults_path = getattr(self, "DEFAULTS_FILE", None)
        if defaults_path:
            try:
                if os.path.abspath(defaults_path) == os.path.abspath(get_defaults_path()):
                    data = load_defaults()
                elif os.path.isfile(defaults_path):
                    with open(defaults_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    data = loaded if isinstance(loaded, dict) else {}
                else:
                    data = app_config_defaults()
            except (OSError, ValueError):
                data = None
        else:
            data = app_config_defaults()
        app_defaults = {
            k: v for k, v in (data or {}).items()
            if k not in self._RESERVED_DEFAULT_KEYS
        }
        merged = dict(self._FALLBACK_DEFAULTS)
        merged.update(app_defaults)
        return merged

    def load_full_config(self) -> dict:
        """加载完整配置：默认值打底 + 用户覆盖（version 始终取默认文件）。"""
        defaults = self._load_app_defaults()
        if not os.path.isfile(self.CONFIG_FILE):
            return defaults
        try:
            with open(self.CONFIG_FILE, "r", encoding="utf-8") as f:
                config = json.load(f)
            if not isinstance(config, dict):
                return defaults
            merged = dict(defaults)
            merged.update(config)
            # version 属于发布元数据，只认默认文件，防止旧用户文件覆盖新版本号
            merged["version"] = defaults.get("version", "1.0.0")
            return merged
        except (json.JSONDecodeError, OSError):
            return defaults

    def save_config(self, project_path: str = None, **kwargs):
        """保存配置到用户文件：只写与默认不同的键与本机态键（差量写入）。"""
        config = self.load_full_config()
        if project_path is not None:
            config["last_project"] = project_path
        config.update(kwargs)
        config.pop("version", None)
        defaults = self._load_app_defaults()
        to_write = {
            k: v for k, v in config.items()
            if k not in defaults or defaults[k] != v
        }
        try:
            os.makedirs(os.path.dirname(self.CONFIG_FILE), exist_ok=True)
            with open(self.CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(to_write, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def load_config(self):
        """从 JSON 配置文件读取最后打开的项目路径"""
        return self.load_full_config().get("last_project") or None

    # ---------- 最近打开的项目（recent_projects，v6.8.x 新增）----------

    #: recent_projects 列表上限（LRU，超出丢弃最旧）
    _RECENT_MAX = 8

    def get_recent_projects(self) -> list:
        """返回最近打开的项目路径列表（最新在前）。始终返回去空后的副本。"""
        raw = self.load_full_config().get("recent_projects") or []
        if not isinstance(raw, list):
            return []
        return [str(p) for p in raw if isinstance(p, str) and p.strip()]

    def add_recent_project(self, project_path: str):
        """记录一次主动打开/新建的项目：去重置顶，LRU，上限 _RECENT_MAX。

        仅在用户主动「打开项目 / 新建项目 / 切换历史项目」时调用；
        启动自动恢复与资料池自动切换不写入。
        """
        if not project_path:
            return
        norm = os.path.normcase(os.path.abspath(project_path))
        items = self.get_recent_projects()
        # 去重：移除所有指向同一路径的旧条目（大小写/分隔符差异）
        kept = [p for p in items if os.path.normcase(os.path.abspath(p)) != norm]
        # 用规范化后的绝对路径入队，保证去重与展示一致
        kept.insert(0, os.path.abspath(project_path))
        self.save_config(recent_projects=kept[: self._RECENT_MAX])

    def clear_recent_projects(self):
        """清空最近项目记录。"""
        self.save_config(recent_projects=[])

    def auto_load_last_project(self):
        """启动时自动加载上次打开的项目"""
        last_path = self.load_config()
        if last_path and os.path.isdir(last_path):
            self._mw._build_tree_from_path(last_path)
            self._mw._update_status(f"已恢复项目: {os.path.basename(last_path)}")
        else:
            self._mw._project_explorer.populate_tree()
            if last_path and not os.path.isdir(last_path):
                # 上次项目已被移动/删除：状态栏提示，用户可从「文件 ▸ 打开最近项目」重选
                self._mw._update_status(f"上次项目不存在: {last_path}")
            else:
                self._mw._update_status("就绪")

    # ========== API 配置 (api_config.json, 透明加密) ==========

    def _load_bucketed_api_config(self) -> dict:
        """读取分桶结构配置（不展开），各桶 api_key 已解密回明文。

        读路径纯只读：不做迁移、不写盘。解密失败的桶 api_key 为空串，
        但 api_key_enc 密文原样保留，由 api_key_state() 暴露 unreadable。
        """
        from workers.shell.settings.api_providers import migrate_config
        from workers.platform.secure_store import api_key_vault

        config = self._api_encrypt.load_legacy_fernet()
        config = migrate_config(config)
        api_key_vault.decrypt_config(config)
        return config

    def load_bucketed_api_config(self) -> dict:
        """供设置页使用的分桶配置（含已解密的明文 Key）。"""
        return self._load_bucketed_api_config()

    def load_api_config(self) -> dict:
        """读取 api_config.json 并展开为扁平视图。

        透明解密：调用方无需关心磁盘上是 api_key_enc 还是明文，
        始终拿到可用的 api_key（解密失败时为空串，状态见 api_key_state()）。

        v3.1: 支持多服务商分桶存储。旧扁平结构自动迁移，
        返回值仍为扁平视图（api_url / api_key / model 为活动服务商的值），
        所有 Worker / 插件消费端零改动。
        """
        from workers.shell.settings.api_providers import expand_config

        config = expand_config(self._load_bucketed_api_config())
        if not config.get("api_url"):
            config["api_url"] = ""
        if not config.get("api_key"):
            config["api_key"] = ""
        return config

    def api_key_state(self, provider_id: str) -> str:
        """读取指定服务商的凭据状态（供设置页展示）。"""
        from workers.platform.secure_store import api_key_vault

        return api_key_vault.provider_state(
            self._load_bucketed_api_config(), provider_id
        )

    def api_key_storage_text(self) -> str:
        """凭据存储状态的总览文案（设置页直接显示）。"""
        from workers.platform.secure_store import api_key_vault

        return api_key_vault.state_text(self._load_bucketed_api_config())

    def ensure_secure_storage(self) -> str:
        """启动时一次性把明文/旧 Fernet 配置迁移为字段级 DPAPI 存储。

        读路径不写盘，迁移只在此显式调用：
          - 原子写 + 读回校验，任一环节失败就保留原文件与旧密钥文件
          - 仅当旧 Fernet 密文迁移成功后才删除 .api_key_store
          - 非 Windows 直接 no-op，不做任何伪加密
        Returns:
            str: "<status>:<detail>"，供启动日志记录
        """
        from workers.shell.settings.api_providers import migrate_config
        from workers.platform.secure_store import api_key_vault

        result = api_key_vault.migrate(
            self.API_CONFIG_FILE,
            normalize=migrate_config,
            legacy_loader=self._api_encrypt.load_legacy_fernet,
        )
        if (result["status"] == api_key_vault.MIGRATE_MIGRATED
                and result.get("from_fernet")
                and self._api_encrypt.has_key_file):
            self._api_encrypt.delete_key_file()
        return f"{result['status']}:{result['detail']}"

    def save_api_config(self, config: dict):
        """保存 API 配置：Key 走字段级 DPAPI，其余字段明文，原子替换。

        非 Windows 平台（本机加密不可用）按明文保存并在状态栏提示，
        绝不写入伪装成密文的 base64。

        v3.1: 若传入为扁平结构（无 providers 桶），自动合并进
        现有分桶配置的活动服务商桶，避免其他写入方意外清空其他桶。
        """
        from components.dialogs.popup_dialog import CustomDialog
        from workers.platform.secure_store import api_key_vault

        try:
            config = self._normalize_api_config(config)
            if api_key_vault.encryption_available():
                sealed, errors = api_key_vault.seal_config(config)
                if errors:
                    CustomDialog.warning(
                        self._mw, "保存失败",
                        "无法加密保存 API 配置：\n" + "\n".join(errors)
                    )
                    return
                note = "（密钥加密存储）"
            else:
                sealed = config  # 本机不支持加密：按明文保存，不伪装
                note = "（本机加密不可用，密钥以明文保存）"

            if api_key_vault.write_atomic(self.API_CONFIG_FILE, sealed):
                self._mw._update_status(f"API 配置已保存{note}")
            else:
                CustomDialog.warning(
                    self._mw, "保存失败",
                    "无法写入 API 配置文件，请检查磁盘空间和权限。"
                )
        except Exception as e:
            CustomDialog.warning(self._mw, "保存失败", f"无法保存 API 配置:\n{str(e)}")

    def _normalize_api_config(self, config: dict) -> dict:
        """将传入配置归一化为分桶结构。

        - 已含 providers 桶 → 原样返回（补齐缺失桶）
        - 扁平结构 → 读出磁盘现有分桶配置，将扁平值合并进活动桶后返回
        """
        from workers.shell.settings.api_providers import (
            API_PROVIDERS, migrate_config, expand_config,
        )
        if isinstance(config.get("providers"), dict):
            return migrate_config(config)

        # 扁平写入：合并进现有分桶，避免丢失其他服务商的 Key
        merged = self._load_bucketed_api_config()
        active = config.get("active_provider") or merged.get("active_provider")
        if active not in API_PROVIDERS:
            active = expand_config(merged).get("active_provider")

        bucket = merged["providers"].get(active) or {}
        if config.get("api_key"):
            bucket["api_key"] = config["api_key"]
        if config.get("model"):
            bucket["model"] = config["model"]
        if "api_url" in config:
            bucket["api_url"] = config.get("api_url") or ""
        merged["providers"][active] = bucket
        merged["active_provider"] = active

        # 公共键透传
        for key in ("provider_type", "max_tokens", "temperature",
                    "webai_timeout", "webai_max_retries"):
            if key in config:
                merged[key] = config[key]
        return merged

    # ========== 主题管理 ==========

    def get_theme_name(self) -> str:
        """获取当前保存的主题名称，若未设置则返回默认值"""
        config = self.load_full_config()
        theme = config.get("theme", self.DEFAULT_THEME)
        # 验证主题目录是否存在，不存在则回退
        theme_dir = os.path.join(self._project_root, "style", "themes", theme)
        if not os.path.isdir(theme_dir):
            theme = self.DEFAULT_THEME
        return theme

    def get_themes_dir(self) -> str:
        """返回主题根目录路径"""
        return os.path.join(self._project_root, "style", "themes")

    def apply_style(self, theme_name: str = None):
        """加载 QSS 样式，支持模板模式。

        加载策略：
          1. 优先读取主题目录下缓存的 .qss 文件（向后兼容）
          2. 不存在缓存时，从 qss_templates/ 读取 @key@ 模板，
             用当前主题 theme.json 的 colors 实时替换为 hex 值

        Args:
            theme_name: 主题目录名，为 None 时从 config.json 读取
        """
        if theme_name is None:
            theme_name = self.get_theme_name()

        theme_dir = os.path.join(self.get_themes_dir(), theme_name)

        # 若主题不存在，回退到默认
        if not os.path.isdir(theme_dir):
            theme_name = self.DEFAULT_THEME
            theme_dir = os.path.join(self.get_themes_dir(), theme_name)

        # 1) 读取当前主题的颜色映射
        colors = self._load_theme_colors(theme_name)

        # 2) 获取模板文件列表（从 qss_templates/ 扫描）
        template_dir = os.path.join(self._project_root, "style", "qss_templates")
        if not os.path.isdir(template_dir):
            # 无模板目录时回退到旧模式（直接读主题目录下的 QSS）
            self._apply_style_legacy(theme_name)
            return

        template_files = sorted(
            f for f in os.listdir(template_dir) if f.endswith(".qss")
        )

        from components.resources.res_path import resolve_resource

        # 3) 加载 QSS 内容（缓存优先，模板替补，扩展包覆盖最优先）
        #    拆分：核心模板立即应用；面板模板延迟到容器首次 Show 时按子树应用
        combined_qss = ""
        deferred_rules = []  # [(object_name, rendered_qss)]
        for fname in template_files:
            # 主题目录下的缓存文件优先
            cached = resolve_resource(f"style/themes/{theme_name}/{fname}")
            if os.path.isfile(cached):
                with open(cached, "r", encoding="utf-8") as f:
                    content = f.read()
            else:
                # 从模板实时替换 @key@ -> hex
                template_path = resolve_resource(f"style/qss_templates/{fname}")
                if os.path.isfile(template_path):
                    with open(template_path, "r", encoding="utf-8") as f:
                        content = f.read()
                    content = self._replace_qss_colors(content, colors)
                else:
                    continue

            container = self.DEFERRED_QSS_CONTAINERS.get(fname)
            if container:
                deferred_rules.append((container, content))
            else:
                combined_qss += content + "\n"

        # 4) 应用核心样式（仅首屏，避免启动期重算全部控件）
        if combined_qss:
            self._mw.setStyleSheet(combined_qss)

        # 4b) 注册延迟样式：面板/弹窗首次显示时按子树应用
        self._setup_deferred_style(deferred_rules)

        # 5) 同步 SiGlobal 颜色（PyQt-SiliconUI 主题桥接）
        self._sync_siglobal_colors(colors)

        # 6) 刷新应用级 QSS（顶层窗口兜底底色 + ToolTip 跟随新主题）
        try:
            from components.theme.app_qss import apply_app_qss
            apply_app_qss()
        except Exception:
            pass

        # 7) 刷新输入框 placeholder 颜色（QSS 无法控制，必须走控件 palette）
        try:
            from components.theme.placeholder_color import refresh_placeholder_colors
            refresh_placeholder_colors()
        except Exception:
            pass

        # 8) 项目浏览器的选中底色（branch 区域由 palette.Highlight 画，QSS 管不到）
        try:
            explorer = getattr(self._mw, "_project_explorer", None)
            if explorer is not None:
                explorer.sync_theme()
        except Exception:
            pass

        self._mw._title_bar_applied = False

    def _setup_deferred_style(self, deferred_rules: list):
        """配置延迟样式应用器：面板/弹窗首次 Show 时应用其专属 QSS。

        主题切换时 apply_style 会再次调用本方法，此时用新颜色的 QSS 覆盖注册，
        并对已显示过的面板立即刷新（DeferredStyleApplier.refresh_applied）。
        """
        applier = getattr(self._mw, "_deferred_style_applier", None)
        if applier is None:
            from components.theme.deferred_style import DeferredStyleApplier
            applier = DeferredStyleApplier(self._mw)
            self._mw._deferred_style_applier = applier
            applier.install()

        is_refresh = bool(getattr(applier, "_applied_widgets", None))
        for obj_name, qss in deferred_rules:
            applier.register(obj_name, qss)
        if is_refresh:
            # 主题热切换：已应用过样式的控件立即用新 QSS 刷新
            applier.refresh_applied()

    def _apply_style_legacy(self, theme_name: str):
        """旧模式：直接从主题目录读取 QSS 文件（无模板目录时的回退）"""
        from components.resources.res_path import resolve_resource

        theme_config = resolve_resource(f"style/themes/{theme_name}/theme.json")
        qss_files = ["main.qss", "structure.qss"]
        if os.path.isfile(theme_config):
            try:
                with open(theme_config, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                qss_files = cfg.get("qss_files", qss_files)
            except (json.JSONDecodeError, OSError):
                pass
        combined_qss = ""
        for fname in qss_files:
            fpath = resolve_resource(f"style/themes/{theme_name}/{fname}")
            if os.path.isfile(fpath):
                with open(fpath, "r", encoding="utf-8") as f:
                    combined_qss += f.read() + "\n"
        if combined_qss:
            self._mw.setStyleSheet(combined_qss)

        # 同步 SiGlobal 颜色（旧模式：从 theme.json 重新加载颜色）
        if os.path.isfile(theme_config):
            try:
                with open(theme_config, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                legacy_colors = cfg.get("colors", {})
                legacy_colors_wrapped = {f"@{k}@": v for k, v in legacy_colors.items()}
                self._sync_siglobal_colors(legacy_colors_wrapped)
            except Exception:
                pass

        # 刷新应用级 QSS（旧模式下同样要保持顶层窗口底色跟随主题）
        try:
            from components.theme.app_qss import apply_app_qss
            apply_app_qss()
        except Exception:
            pass

        # 刷新输入框 placeholder 颜色
        try:
            from components.theme.placeholder_color import refresh_placeholder_colors
            refresh_placeholder_colors()
        except Exception:
            pass

        # 项目浏览器选中底色跟随主题
        try:
            explorer = getattr(self._mw, "_project_explorer", None)
            if explorer is not None:
                explorer.sync_theme()
        except Exception:
            pass

    @staticmethod
    def _load_theme_colors(theme_name: str) -> dict[str, str]:
        """从 theme.json 加载颜色映射，键名已包含 @ 包裹

        Returns:
            {"@text@": "#E0E0E0", "@base@": "#181A1E", ...}
        """
        from components.resources.res_path import resolve_resource
        path = resolve_resource(f"style/themes/{theme_name}/theme.json")
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            colors = cfg.get("colors", {})
            return {f"@{k}@": v for k, v in colors.items()}
        except (json.JSONDecodeError, OSError):
            return {}

    @staticmethod
    def _sync_siglobal_colors(colors: dict[str, str]):
        """同步 StarDebate 主题色到 PyQt-SiliconUI 的 SiGlobal 颜色系统

        将 theme.json 的 @key@ 色值映射到 SiColor 的枚举 token，
        使 Si* 组件在调用 reloadStyleSheet() 时能获取正确的颜色。
        """
        try:
            from siui.core import SiColor, SiGlobal
        except ImportError:
            # siui 未安装时静默跳过
            return

        # 从 @key@ 格式还原为裸 key，方便按名称查找
        raw = {}
        for k, v in colors.items():
            raw[k.strip("@")] = v

        def c(key: str, fallback: str = "#000000") -> str:
            return raw.get(key, fallback)

        # ── 映射 SiColor token → theme.json 颜色键 ──
        mapping = {
            SiColor.TEXT_A:            c("text"),
            SiColor.TEXT_B:            c("text"),
            SiColor.TEXT_C:            c("subtext"),
            SiColor.TEXT_D:            c("muted"),
            SiColor.TEXT_E:            c("muted", "#666666"),
            SiColor.TEXT_THEME:        c("accent_blue"),
            SiColor.INTERFACE_BG_A:    c("mantle"),
            SiColor.INTERFACE_BG_B:    c("base"),
            SiColor.INTERFACE_BG_C:    c("surface"),
            SiColor.INTERFACE_BG_D:    c("overlay"),
            SiColor.INTERFACE_BG_E:    c("hover"),
            SiColor.BUTTON_PANEL:      c("overlay"),
            SiColor.BUTTON_SHADOW:     c("mantle"),
            SiColor.BUTTON_THEMED_BG_A:  c("accent_blue"),
            SiColor.BUTTON_THEMED_BG_B:  c("accent_blue_hover", c("accent_blue")),
            SiColor.BUTTON_THEMED_SHADOW_A: c("accent_blue_deep", c("accent_blue")),
            SiColor.BUTTON_THEMED_SHADOW_B: c("accent_blue_pressed", c("accent_blue")),
            SiColor.BUTTON_FLASH:      c("accent_blue"),
            SiColor.BUTTON_HOVER:      c("hover"),
            SiColor.SVG_NORMAL:        c("text"),
            SiColor.SVG_THEME:         c("accent_blue"),
            SiColor.THEME:             c("accent_blue"),
            SiColor.THEME_TRANSITION_A: c("accent_blue"),
            SiColor.THEME_TRANSITION_B: c("accent_blue_hover", c("accent_blue")),
            SiColor.SIDE_MSG_THEME_NORMAL: c("surface", "#332E38"),
            SiColor.SIDE_MSG_THEME_SUCCESS: c("accent_green"),
            SiColor.SIDE_MSG_THEME_WARNING: c("accent_yellow", "#986351"),
            SiColor.SIDE_MSG_THEME_ERROR: c("accent_red"),
            SiColor.LAYER_DIM:         "#60000000",
            SiColor.BUTTON_ON:         c("accent_blue"),
            SiColor.BUTTON_OFF:        c("overlay"),

            # ── 以下为新增映射（补全 DarkColorGroup/BrightColorGroup 中所有令牌）──

            # 工具提示 / 菜单背景
            SiColor.TOOLTIP_BG:           c("overlay", "#332E38"),
            SiColor.MENU_BG:              c("surface", "#332E38"),

            # 按钮空闲状态（完全透明）
            SiColor.BUTTON_IDLE:          "#00FFFFFF",

            # 单选按钮
            SiColor.RADIO_BUTTON_UNCHECKED: c("mantle", "#211F25"),
            SiColor.RADIO_BUTTON_CHECKED:   c("accent_blue", "#9c65ae"),

            # 复选框
            SiColor.CHECKBOX_SVG:          c("base", "#1C191F"),
            SiColor.CHECKBOX_UNCHECKED:    c("muted", "#979797"),
            SiColor.CHECKBOX_CHECKED:      c("accent_blue", "#9c65ae"),

            # 纯文字按钮
            SiColor.BUTTON_TEXT_BUTTON_IDLE:  c("accent_blue", "#c58bc2"),
            SiColor.BUTTON_TEXT_BUTTON_FLASH: c("accent_blue", "#c58bc2"),
            SiColor.BUTTON_TEXT_BUTTON_HOVER: c("accent_blue_hover", "#fabef8"),

            # 长按按钮
            SiColor.BUTTON_LONG_PRESS_PANEL:    c("accent_red", "#932a48"),
            SiColor.BUTTON_LONG_PRESS_SHADOW:   c("mantle", "#642d41"),
            SiColor.BUTTON_LONG_PRESS_PROGRESS: c("accent_red", "#DA3462"),

            # 开关
            SiColor.SWITCH_DEACTIVATE:     c("toggle_off", "#D2D2D2"),
            SiColor.SWITCH_ACTIVATE:       c("accent_blue_deep", "#100912"),

            # 滚动条
            SiColor.SCROLL_BAR:            "#50FFFFFF",

            # 进度条
            SiColor.PROGRESS_BAR_TRACK:       c("mantle", "#252229"),
            SiColor.PROGRESS_BAR_PROCESSING:  c("accent_blue", "#66CBFF"),
            SiColor.PROGRESS_BAR_COMPLETING:  c("accent_yellow", "#FED966"),
            SiColor.PROGRESS_BAR_PAUSED:      c("muted", "#7F7F7F"),
            SiColor.PROGRESS_BAR_FLASHES:     c("white", "#FFFFFF"),

            # 标题指示器 / 高亮
            SiColor.TITLE_INDICATOR:      c("accent_blue", "#c58bc2"),
            SiColor.TITLE_HIGHLIGHT:      c("selected_bg", "#52324E"),

            # 侧栏消息闪烁 / 信息色
            SiColor.SIDE_MSG_FLASH:       "#90FFFFFF",
            SiColor.SIDE_MSG_THEME_INFO:  c("accent_purple", "#855198"),
        }

        # 写入 SiGlobal 颜色字典
        colors_ref = SiGlobal.siui.colors
        try:
            for token, hex_val in mapping.items():
                if hex_val:
                    colors_ref.assign(token, hex_val)
            # 同步 iconpack 默认色
            SiGlobal.siui.iconpack.setDefaultColor(c("text"))
        except Exception as exc:
            logger = logging.getLogger(__name__)
            logger.warning("SiGlobal 颜色同步失败: %s", exc)

    @staticmethod
    def _replace_qss_colors(content: str,
                            color_map: dict[str, str]) -> str:
        """将模板中的 @key@ 占位符替换为 theme.json 中的 hex 值

        不存在的 @unknown@ 占位符会记录 warning 并保持原样。
        """
        import logging
        for placeholder, hex_val in color_map.items():
            content = content.replace(placeholder, hex_val)

        # 检测剩余的未替换占位符（先剔除 CSS 注释，否则注释里举例写的
        # 占位符会被当成真实缺失的 key，产生每启动一条的假告警）
        import re
        remaining = re.findall(r'@\w+@', re.sub(r'/\*.*?\*/', '', content, flags=re.S))
        if remaining:
            logger = logging.getLogger(__name__)
            logger.warning(
                "QSS 模板中存在未定义的 @key@ 占位符: %s",
                ", ".join(sorted(set(remaining)))
            )
        return content

    def _theme_display_name(self, theme_name: str) -> str:
        """读取主题显示名（theme.json 的 name 字段），失败返回空串。"""
        path = os.path.join(self.get_themes_dir(), theme_name, "theme.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                return str(json.load(f).get("name") or "")
        except Exception:
            return ""

    def switch_theme(self, theme_name: str, host=None):
        """切换主题：保存到 config.json 并立即应用样式。

        切换期间显示 LoadingBanner 快进遮罩（同步阻塞主线程，切换前先刷出首帧）：
        主文案「正在切换主题…」，副文案=主题显示名，超时 20s；切换抛异常时
        转失败终态（解除模态、停留后淡出）后继续抛出。

        Args:
            theme_name: 目标主题目录名
            host: 遮罩居中宿主窗口（设置页传主窗、调试台传调试台窗口）；
                  缺省由 LoadingBanner 取 activeWindow 回退主窗
        """
        if not theme_name:
            return
        theme_dir = os.path.join(self.get_themes_dir(), theme_name)
        if not os.path.isdir(theme_dir):
            self._mw._update_status(f"主题 '{theme_name}' 不存在")
            return
        banner_tid = None
        close_loading = None
        try:
            from components.widgets.loading_banner import show_loading, close_loading
            banner_tid = show_loading(
                "正在切换主题…", sub=self._theme_display_name(theme_name),
                timeout=20, host=host, fast=True,
            )
        except Exception:
            banner_tid = None
            close_loading = None
        try:
            self._apply_theme_switch(theme_name)
        except BaseException as e:
            if banner_tid is not None and close_loading is not None:
                try:
                    close_loading(banner_tid, failed=True,
                                  message=str(e) or "主题切换失败")
                except Exception:
                    pass
            raise
        else:
            if banner_tid is not None and close_loading is not None:
                try:
                    close_loading(banner_tid)
                except Exception:
                    pass

    def _apply_theme_switch(self, theme_name: str):
        """主题切换本体（由 switch_theme 包浮窗后调用）。"""
        # 保存到配置
        self.save_config(theme=theme_name)
        # 刷新全局色板缓存（确保 tc() 返回新主题颜色）
        from components.theme.theme_colors import refresh as refresh_tc
        refresh_tc()
        # 通知 SVG 渲染器切换主题色
        from components.graphics.svg_renderer import SvgRenderer
        SvgRenderer.set_theme(theme_name)
        # 立即应用样式
        self.apply_style(theme_name)
        # 刷新导航栏 SVG 图标颜色（跟随新主题）
        if hasattr(self._mw, '_nav_mgr'):
            try:
                self._mw._nav_mgr.refresh_nav_icons()
            except Exception:
                pass
        # 刷新标题栏三个窗口按钮颜色（跟随新主题）
        if hasattr(self._mw, '_title_bar'):
            try:
                self._mw._title_bar.refresh_theme_colors()
            except Exception:
                pass
        # 刷新一辩稿悬浮卡片 + 稿纸高亮颜色（跟随新主题）
        # 注：主窗口上的属性名是 _speech_mgr，历史上这里写的是 _speech_editor_mgr，
        # 导致 try/except 静默跳过了主题刷新。两个名字都兼容。
        speech_mgr = getattr(self._mw, '_speech_mgr', None) or \
            getattr(self._mw, '_speech_editor_mgr', None)
        if speech_mgr is not None:
            try:
                speech_mgr.refresh_hover_card_theme()
                if hasattr(speech_mgr, 'refresh_editor_theme'):
                    speech_mgr.refresh_editor_theme()
            except Exception:
                pass
        # 刷新更新日志卡片配色（跟随新主题）
        if getattr(self._mw, '_welcome_guide_mgr', None) is not None:
            try:
                self._mw._welcome_guide_mgr.refresh_theme()
            except Exception:
                pass
        # 刷新扩展包管理页配色（跟随新主题）
        if getattr(self._mw, '_ext_panel_mgr', None) is not None:
            try:
                self._mw._ext_panel_mgr.refresh_theme()
            except Exception:
                pass
        # 刷新版本管理窗口配色（窗口可能正开着）
        if getattr(self._mw, '_vcs_mgr', None) is not None:
            try:
                self._mw._vcs_mgr.refresh_theme()
            except Exception:
                pass
        # 刷新通用加载浮窗配色（若当前正在显示）
        try:
            from components.widgets.loading_banner import refresh_loading_theme
            refresh_loading_theme()
        except Exception:
            pass
        self._mw._update_status(f"主题已切换: {theme_name}")

    # ========== 版本显示 ==========

    def get_app_version(self) -> str:
        """获取当前应用版本号（唯一来源：随包 config.defaults.json）"""
        return str(self._load_app_defaults().get("version", "1.0.0"))

    def refresh_version_display(self):
        """从配置文件重新读取版本号并更新显示"""
        app_version = self.get_app_version()
        self._mw.version_label.setText(f"v{app_version}")
