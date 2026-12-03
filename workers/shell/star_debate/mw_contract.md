# StarDebateApp 主窗口契约（`self._mw.` 实测清单）

> 用途：阶段 2 把 `glue.py` 拆成 9 个 domain mixin 后，本文件固化「哪些主窗口成员
> 允许被其它模块按名访问」。插件开发文档的 §12 是面向插件作者的摘要，本文件是
> 仓库内的完整清单与判据。
>
> **测量方法**（2026-12-03）：对 `git ls-files '*.py'`（排除 `PRE_Packaged/`、
> `Packaged/`、`dist/`）执行正则 `self\._mw\.([A-Za-z_]\w*)` 统计。
> 实测 **49 个不同成员、196 处引用**（计划立项时 182 处，拆分期间随功能增长）。
> 新增任何 `self._mw.<name>` 访问都必须先在本表登记；删改「稳定」项需走插件 API
> 变更流程（`plugin_dev_guide.md` §12 同步）。

## mixin 归属速查

| Mixin 文件 | 职责 | 本表涉及成员 |
|---|---|---|
| `mixins/panel_toggle_mixin.py` | 面板显示/隐藏切换、centre_stack 翻页时的撤销栈协调 | `_toggle_project_tree`、`_toggle_match_schedule`、`_toggle_plugins_panel`、`_on_center_page_changed` |
| `mixins/plugin_panel_mixin.py` | 插件注册面板左/右/中切换与卸载 | `_toggle_plugin_registered_panel`、`_remove_plugin_panels` |
| `mixins/ai_bridge_mixin.py` | AI 全局状态桥 | `_ai_state`、`set_ai_status_button_visible` |
| `mixins/panel_visibility_mixin.py` | 兼容 property、导航/面板禁用 | `_set_nav_disabled_state`、`_set_left_panel_disabled` |
| `mixins/project_menu_mixin.py` | 项目/设置/帮助菜单动作 | `_on_open_settings`、`_on_open_welcome_guide` |
| `mixins/debate_flow_mixin.py` | 赛事流程编排、.stardebate 导入导出 | `_on_new_debate`、`_on_ai_expand_request`、`_display_debate`、`_derive_debate_path` |
| `mixins/config_io_mixin.py` | 配置读写桥 | `_save_config`、`_load_api_config`、`_load_full_config` |
| `mixins/qt_events_mixin.py` | Qt 事件、状态栏、项目路径/树桥 | `_update_status`、`_get_current_project_path`、`_build_tree_from_path` |
| `mixins/sidebar_bridge_mixin.py` | SiUI 右侧消息侧边栏（siui 存量引用隔离点） | `_ensure_right_message_sidebar` |

## 稳定契约（插件 / 外部模块可用）

| 成员 | 类型 | 来源 | 引用数 | 主要依赖方 |
|---|---|---|---|---|
| `_update_status(msg)` | 方法 | QtEventsMixin | 64 | 16 个管理器（AI 分析/框架/写稿/一辩稿/赛程/训练/便签/资料池…） |
| `centre_stack` | QStackedWidget | UIAssembly | 17 | framework / cross_exam / extension panel / material_pool / ref_doc |
| `_ai_loading_bar` | AILoadingBar | UIAssembly | 8 | framework / exercise / quick_quiz |
| `current_debate_data` | dict | StarDebateApp | 3 | framework |
| `current_debate_path` | str | StarDebateApp | 2 | framework / speech_editor |
| `project_tree` | QTreeWidget | UIAssembly | 3 | stardebate_editor / explorer |
| `edit_pro_speech` / `edit_con_speech` | SpeechEditor | UIAssembly | 各 1 | framework |
| `version_label` | QLabel | UIAssembly | 1 | config_manager |
| `_get_current_project_path()` | 方法 | QtEventsMixin | 3 | bind_source_dialog / material_pool / notes |
| `_build_tree_from_path(root)` | 方法 | QtEventsMixin | 3 | config_manager / explorer |
| `_load_api_config()` | 方法 | ConfigIOMixin | 5 | framework / material_pool |
| `_save_config(project_path, **kw)` | 方法 | ConfigIOMixin | 2 | explorer |
| `_toggle_project_tree()` | 方法 | PanelToggleMixin | 1 | welcome_guide_step_panel |
| `_toggle_match_schedule()` | 方法 | PanelToggleMixin | 1 | welcome_guide_step_panel |
| `_toggle_plugins_panel()` | 方法 | PanelToggleMixin | 1 | plugin_panel_manager |
| `_toggle_plugin_registered_panel(id, side)` | 方法 | PluginPanelMixin | 1 | nav_bar_manager |
| `_remove_plugin_panels(id)` | 方法 | PluginPanelMixin | 3 | plugin_panel_manager |
| `_on_new_debate()` | 方法 | DebateFlowMixin | 1 | welcome_guide_step_panel |
| `_on_ai_expand_request(edit, side, text)` | 方法 | DebateFlowMixin | 1 | speech_editor |
| `_import_speech_writer_text(text, side)` | 绑定方法 | UIAssembly（转发到 speech_editor） | 1 | speech_writer |
| `set_ai_status_button_visible(visible)` | 方法 | AIBridgeMixin | 0（设置页 getattr 调用） | settings/api_config |

## 内部契约（仓库内管理器协作，插件不得依赖）

| 成员 | 引用数 | 说明 / 依赖方 |
|---|---|---|
| `_nav_registry` | 6 | 导航注册表（expand/speech_editor/写稿/训练/资料池/便签） |
| `_pinned_items` | 6 | 项目树置顶项（explorer） |
| `_structure_mgr` | 5 | 结构树管理器（framework/speech_editor） |
| `_analysis_mgr` | 4 | AI 分析管理器（speech_editor） |
| `_nav_mgr` / `_top_nav_mgr` | 4 / 1 | 导航栏管理器（plugin_panel / config_manager） |
| `_train_mgr` | 4 | 训练管理器（plugin_panel） |
| `_clean_layout_recursive()` | 3 | 布局清理（expand/写稿） |
| `_plugin_panel_btns` | 3 | 插件面板按钮表（nav_bar） |
| `_refresh_train_format_combo()` | 3 | 训练赛制下拉刷新（tournament） |
| `_material_pool_mgr` / `_notes_mgr` | 2 / 2 | 资料池 / 便签管理器（bind_source_dialog） |
| `_stdb_editor_mgr` | 2 | .stardebate 编辑器（explorer） |
| `_tournament_mgr` | 2 | 赛程管理器（quick_quiz） |
| `_app_cfg` | 1 | 配置管理器（explorer） |
| `_deferred_style_applier` | 1 | 延迟样式应用器（config_manager） |
| `_ex_ai_speech_editor` | 1 | 训练用一辩稿编辑器（exercise） |
| `_ext_panel_mgr` / `_welcome_guide_mgr` / `_speech_editor_mgr` / `_project_explorer` | 各 1 | config_manager 的联动引用 |
| `_left_nav_btns` / `_right_nav_btns` | 各 1 | plugin_panel |
| `_title_bar` / `_title_bar_applied` | 各 1 | config_manager 的标题栏主题刷新 |

## Qt 基类成员（不属于本类契约）

| 成员 | 引用数 | 说明 |
|---|---|---|
| `style()` | 8 | QWidget 样式对象（nav_bar / top_nav 的 unpolish/polish） |
| `geometry()` | 5 | QWidget 几何（各弹窗居中定位） |
| `setStyleSheet()` | 2 | QWidget 样式（config_manager） |

## 判据与约定

1. **新增登记**：任何 `self._mw.<新成员>` 首次出现时，在对应表格补一行（成员、类型、来源、依赖方）。
2. **稳定项变更**：改名 / 改签名 / 删除前，先改 `plugin_dev_guide.md` §12，并按插件 API 变更流程给出版本说明。
3. **内部项**：允许仓库内管理器使用，但插件代码不得出现；插件只能走 `plugin_api` 暴露的封装。
4. **不迁移**：阶段 2 明确不批量改写这 196 处调用（只做代码搬家），因此本表是「现状契约」，不是「理想分层」。
5. **siui 收敛**：侧边栏相关入口只在 `SidebarBridgeMixin`，未来移除 siui 时本表对应的 `_ensure_right_message_sidebar` / `_update_sidebar_geometry` 一并删除即可。
