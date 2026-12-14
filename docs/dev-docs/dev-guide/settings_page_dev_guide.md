# 设置页开发指南（PyQt-Fluent-Widgets）

> 版本：v1.0 | 更新时间：2026-12-01 | 适用：StarDebate v6.6.0+
>
> 本文档描述 v6.6.0 起设置页的 Fluent 架构、页面契约、控件工厂与主题桥接。
> 插件作者请同时阅读 [插件开发文档 2.3 / 2.4](plugin_dev_guide.md#23-settingspy-设置页规范)。

---

## 目录

1. [架构总览](#1-架构总览)
2. [目录与文件](#2-目录与文件)
3. [页面契约](#3-页面契约)
4. [构建 Fluent 页面](#4-构建-fluent-页面)
5. [主题桥接](#5-主题桥接)
6. [图标规范](#6-图标规范)
7. [样式作用域与 legacy 兜底](#7-样式作用域与-legacy-兜底)
8. [api_config 兼容锚点](#8-api_config-兼容锚点)
9. [从 SiUI 迁移对照表](#9-从-siui-迁移对照表)
10. [常见坑](#10-常见坑)
11. [打包](#11-打包)
12. [自测清单](#12-自测清单)

---

## 1. 架构总览

设置窗口采用「外壳不动、两层替换」：

- **外壳保留**：`SettingsDialog` 仍是 `QDialog` + 自定义 `TitleBar` + footer（测试连接 / 取消 / 保存），页面发现、延迟构建、`SizeAwareStackedWidget`、`ContentSizedScrollArea`、窗口/最大化双套高度钳制、`nativeEvent` 边框缩放全部沿用原实现。
- **左侧导航**：Fluent `NavigationInterface`，脱离 `FluentWindow` 独立挂在原 `_nav_container` 内，固定宽度 200px。
- **页面内容**：7 个内置页全部使用 `SettingCardGroup` / `SettingCard` 行式布局。
- **公共基建**：`workers/shell/settings/fluent/` 统一提供主题桥接、图标、控件工厂与导航封装。

```
SettingsDialog
├── TitleBar（自绘，title_bar.qss）
├── FluentSettingsNav（NavigationInterface，200px）
├── ContentSizedScrollArea
│   └── SizeAwareStackedWidget
│       ├── SettingsPageBase（fluent）
│       └── 插件页容器（legacy 时叠加 settings.qss）
└── footer（测试连接 / 取消 / 保存）
```

---

## 2. 目录与文件

```
workers/shell/settings/
├── settings_dialog.py          # 外壳：导航、页面切换、保存、高度钳制
├── settings_page_base.py       # 页面注册表 + SettingsPageInfo（含 ui_kit）
├── fluent/
│   ├── theme_bridge.py         # tc() → qconfig 单向桥接
│   ├── icons.py                # icon/common SVG → QIcon（带缓存）
│   ├── kit.py                  # SettingsPageBase + SettingCard 工厂
│   └── nav.py                  # NavigationInterface 封装 + 行高/图标放大
└── pages/
    ├── _page_utils.py          # 仅 legacy 页使用的 SiUI 辅助函数
    ├── api_config.py
    ├── appearance_page.py
    ├── about_page.py
    ├── editor_page.py
    ├── keyboard_shortcuts_page.py
    ├── log_settings_page.py
    └── svg_settings_page.py
```

`PageRegistry` 扫描 `pages/*.py` 的路径未变，新增页面仍只需放置文件并定义 `PAGE_INFO`。

---

## 3. 页面契约

每个页面模块必须定义：

```python
PAGE_INFO = {
    "id": "my_page",
    "name": "我的页面",
    "icon": "my_page.svg",     # icon/common/ 下的 SVG 文件名
    "order": 100,
    "author": "StarDebate",
    "version": "1.0.0",
    "ui_kit": "fluent",        # fluent（推荐）/ legacy（兜底）
}

PAGE_CONFIG = {
    "save_path": "config/my_page.json",
    "auto_save": True,
}

def get_default_config() -> dict: ...
def build_page(parent_dialog, current_config: dict) -> QWidget: ...
def collect_config(page_widget: QWidget) -> dict: ...
```

规则：

- `ui_kit` 缺省值：内置页为 `fluent`；插件页（`plugin_id` 非空）为 `legacy`。非法值回退 `legacy` 并记录警告。
- `build_page` 内部必须包 `try/except BaseException`，失败返回占位页；Python 3.12 下 `BytesIO` 缓冲协议冲突会抛 `SystemError`（`BaseException` 子类）。
- `collect_config` 对占位页返回 `get_default_config()`，避免保存时抛异常。
- 页面 ID 由**文件名**派生（`page_id = 文件名去 .py`），`PAGE_INFO["id"]` 仅作元信息，不要依赖它做路由。

---

## 4. 构建 Fluent 页面

### 4.1 SettingsPageBase

```python
from workers.shell.settings.fluent import SettingsPageBase, switch_row

class MyPage(SettingsPageBase):
    def __init__(self, parent_dialog, current_config):
        super().__init__(parent_dialog, "我的页面", "页面描述")
        group = self.add_group("基本设置")
        self._switch = switch_row("check.svg", "启用功能", "说明文字", True)
        group.addSettingCard(self._switch)
```

- `add_group(title)` 返回 `FluentSettingCardGroup`，自动加入页面内容布局。
- `add_widget(widget)` 用于卡片组之外的自定义内容（搜索框、主题预览等）。
- `content_height_hint()` 供 `SettingsDialog` 计算高度，无需手动实现。
- `on_page_activated()` 可选，页面切入时调用（用于刷新状态，不要启动子进程）。

### 4.2 尺寸规范（v6.6.0 基线）

| 元素 | 规格 |
|---|---|
| SettingCard 最小高度 | 96px |
| 卡片标题 | 18px / 600 字重 / `tc('text')` |
| 卡片说明 | 14px / `tc('subtext')`，最小宽度 360px |
| 卡片图标 | 24×24 |
| ComboBox | 54×220 |
| SpinBox / DoubleSpinBox | 54×170 |
| LineEdit / PasswordLineEdit | 54 高，宽 340~520 |
| PushButton | 54 高，最小宽 150 |
| 导航项 | 48 高，图标 24，文字 15px |

字体下限 10px（工作区规则）。标题必须大于说明，禁止主次颠倒。

### 4.3 表单行工厂

全部工厂**不接受 configItem**，避免 Fluent 把值写进自己的配置文件：

```python
switch_row(icon, title, description, checked, on_changed)
combo_row(icon, title, description, options, current)      # 返回 ComboBoxRow，读 .value()
spin_row(icon, title, description, value, min, max, step, suffix)
double_spin_row(...)
line_edit_row(icon, title, description, text, placeholder, password, read_only)
button_row(icon, title, description, text, primary)        # 读 .button / 连 .clicked
```

取值统一用 `collect_config()`：`row.isChecked()` / `row.value()` / `row.text()`。

### 4.4 只读信息行

```python
from workers.shell.settings.fluent import info_row
group.addSettingCard(info_row("about.svg", "应用版本", "6.6.0"))
```

不要再在页面内自行实现 `_info_row`，否则尺寸/字号会与统一规范不一致。

### 4.5 动态列表卡片

普通 `CardWidget` 加入 `SettingCardGroup` 后会被 `ExpandLayout` 按当前 `height()` 排版，容易被拉满整组导致内容垂直居中。动态刷新后必须收紧高度：

```python
layout.activate()
card.setFixedHeight(max(layout.sizeHint().height() + 32, 64))
```

参考 `about_page._refresh_backup_list()`。

---

## 5. 主题桥接

`fluent/theme_bridge.apply_theme()` 在 `SettingsDialog.__init__` 调用一次：

```python
base = tc("base")
dark = QColor(base).lightness() < 128        # 亮度阈值，不按主题名硬编码
qconfig.setTheme(Theme.DARK if dark else Theme.LIGHT)
qconfig.setThemeColor(QColor(tc("accent_blue")))
```

约束：

- 必须显式 `Theme.DARK/LIGHT`，不要用 `Theme.AUTO`（会跟随系统而非项目主题）。
- 不调用 `qconfig.save()`，不 monkeypatch Fluent 内部颜色。
- 设置页不加载 `settings.qss`；Fluent 页的颜色由 `qconfig` 统一驱动。
- 设置窗口保存后即关闭，不需要运行时热切换主题。

---

## 6. 图标规范

- 功能图标使用 `icon/common/*.svg`，通过 `fluent.icons.page_icon(name)` 渲染为 `QIcon`。
- 禁止 emoji 作为功能入口图标；非 `.svg` 值会回退 `unknown.svg`。
- Fluent 控件内部的装饰性图标（下拉箭头、清除按钮、折叠箭头）保留库自带。
- 缺失图标应新增 SVG 到 `icon/common/`，不要在页面里内联绘制。

当前设置页图标：`api.svg`、`appearance.svg`、`keyboard.svg`、`log.svg`、`svg.svg`、`editor.svg`、`about.svg`、`check.svg`、`key.svg`、`trash.svg`、`refresh.svg`、`download.svg`、`warning.svg`。

---

## 7. 样式作用域与 legacy 兜底

- `settings_dialog._load_style()` 只把 `title_bar.qss` 应用到 `TitleBar`；`settings.qss` / `star_spinbox.qss` / `svg_renderer.qss` 合并缓存为 `_legacy_qss`。
- `_select_page()` 时：
  - `fluent` 页：`widget.setStyleSheet("")`
  - `legacy` 页：`widget.setStyleSheet(self._legacy_qss)`
- 容器使用 `setStyleSheet` 时必须带 objectName 选择器（如 `#settingsRightArea {...}`），否则 `background-color` 会被所有子 `QLabel` 继承，出现文字黑底。
- 旧插件未声明 `ui_kit` 时由 `PluginManager.register_settings_page()` 注入 `legacy`，不会白屏，但不受官方支持。

---

## 8. api_config 兼容锚点

以下三点不可改：

1. `page._btn_test`：`SettingsDialog._on_test_connection()` 会调用 `widget._btn_test.click()`。
2. `_LoginSignal.done`：跨线程登录完成信号，签名 `(page, btn, success)`。
3. `APITestWorker` 调用链：`_build_test_config()` → `APITestWorker(config)` → `test_finished` → 具名 `on_result`。网络回调禁止改 lambda。

切换 AI 来源导致卡片显隐后，仍需调用 `_notify_content_height_changed(page)` 触发高度重算。

---

## 9. 从 SiUI 迁移对照表

| SiUI | Fluent 替代 |
|---|---|
| `SiPanelCard` | `SettingCardGroup` / `CardWidget` |
| `SiLabel` | `BodyLabel` / `CaptionLabel` / `StrongBodyLabel` |
| `SiPushButtonRefactor` | `PushButton` / `PrimaryPushButton` |
| `SiToggleButtonRefactor` | `TogglePushButton` |
| `SiProgressPushButton` | `PushButton` + 文字进度（无原生进度按钮） |
| `SiRadioButtonR` | `RadioButton` |
| `SiComboBox` | `ComboBox` |
| `SiCapsuleLineEdit` | `LineEdit` / `PasswordLineEdit` |
| `SiSpinBox` / `SiIntSpinBox` | `SpinBox` |
| `SiDoubleSpinBox` | `DoubleSpinBox` |
| `StarCheckBox` | `SwitchSettingCard` |
| `FlowLayout`（旧） | Fluent `FlowLayout` 或 `SettingCardGroup` |

`_page_utils.py` 中的 `safe_set_style_data` / `safe_create_card` 等仅保留给 legacy 页，新页面不要使用。

---

## 10. 常见坑

1. **`configItem` 陷阱**：`SwitchSettingCard` / `ComboBoxSettingCard` 传了 `ConfigItem` 会写 qfluentwidgets 自己的配置文件，绕开 `collect_config()`。一律 `configItem=None`。
2. **NavigationPanel 无 `currentChanged`**：只能通过 `addItem(onClick=...)` 获取点击；`setCurrentItem()` 不触发 onClick。
3. **导航宽度**：库 QSS 有 322px 最小宽度，`setExpandWidth(200)` 不够，需 `panel.setFixedWidth(200)`。
4. **导航图标不会随行高放大**：`NavigationPushButton.paintEvent` 写死 `QRectF(11.5+pl, 10, 16, 16)`；`nav._paint_large_item` 重写绘制，并在 `displayModeChanged` 后重新绑定。
5. **`QPainter.setWidth()` 不存在**：paintEvent 中抛异常会让进程静默退出（exit code 0、无 traceback）。用 `setPen(QPen(color, width))`。
6. **`FluentStyleSheet.SCROLL_AREA` 不存在**（1.11.3 只有 SETTING_CARD / SETTING_CARD_GROUP / EXPAND_SETTING_CARD）。
7. **`FlowLayout.heightForWidth()` 返回值不可靠**，页面高度以 `sizeHint()` 为准。
8. **`PasswordLineEdit` 自带明文切换按钮**，不要再手写显示/隐藏按钮。
9. **SettingCard 描述宽度**：库把 `vBoxLayout` 放在末尾 stretch 之前且不给 stretch，必须 `setStretchFactor(vBoxLayout, 1)` + `contentLabel.setMinimumWidth(360)`。
10. **只加高度不加宽度**会让控件显得窄高，高度与宽度必须成比例调整。
11. **动态卡片高度**：`CardWidget` 加入 `SettingCardGroup` 后按 `height()` 排版，刷新后要 `setFixedHeight(sizeHint + padding)`。
12. **线程回调访问已销毁控件**：关闭窗口后再回调 `setText()` 会抛 `RuntimeError`，回调内需 `try/except RuntimeError`。

---

## 11. 打包

`tools/build/build_v6_6_0.py` 的 `BUILD_SPEC` 已包含：

```python
from PyInstaller.utils.hooks import collect_all
_qfw_datas, _qfw_binaries, _qfw_hidden = collect_all('qfluentwidgets')
datas_items += _qfw_datas
binaries_items += _qfw_binaries
hidden_imports_extra += _qfw_hidden
```

只加 `hiddenimports` 不够：`qfluentwidgets` 带运行时读取的 QSS 与翻译资源。详见 [EXE 打包指南](../release-ops/exe_build_guide.md)。

**EXE 引导器版本必须外置三个包**：boot 只把 `exe_dir` 加入 `sys.path`，不会搜索 `_internal`。发布包需在安装根目录携带：

```
qfluentwidgets/        # 10.1 MB
qframelesswindow/
darkdetect/
```

`tools/build/gen_release.py` 已自动把这三个目录注入 full.zip / manifest，并在 ISS 中追加对应 `Source` 行。若手动打包，漏掉它们会表现为「点击设置页无反应 / 设置页打不开，主日志无 traceback」。

---

## 12. 自测清单

- [ ] 深色 / 浅色两套主题下页面文字、卡片、图标均正常，无文字黑底
- [ ] 页面在窗口模式与最大化下都能滚动，footer 不被顶出屏幕
- [ ] 所有表单控件高度/宽度符合第 4.2 节规格
- [ ] `collect_config()` 返回结构与 `get_default_config()` 一致
- [ ] 页面构建失败时返回占位页而不是拖垮整个设置窗口
- [ ] 插件页（`ui_kit=legacy`）仍能正常显示，未被 Fluent 页样式污染
- [ ] api_config 页脚「测试连接」按钮能触发页内 `_btn_test`

---

## 13. 文件完整性（关于页）

入口位于「设置 → 关于 → 文件完整性」，仅 `sys.frozen` 环境可用。实现拆分为 `workers/platform/integrity/`：`scanner.py` 负责纯本地清单扫描，`cloud.py` 按当前版本 tag 获取 manifest，`repairer.py` 负责留档与逐文件替换，`workers.py` 运行后台线程，`manager.py` 管互斥与生命周期。

- 手动检查先扫本地基准；本地全绿后再复核云端，清单变化时以云端结果重扫。自动检查不联网。
- 用户态路径由 `update_utils.USER_STATE_PATHS` / `USER_STATE_PREFIXES` 保护，`plugins/` 与 `extensions/` 不参与覆盖或删除；发布排除集合必须与自检脚本保持一致。
- 管理器由 `StarDebateApp._safe_init()` 按非核心功能初始化，关于页只消费现有实例，不再懒加载。
- 损坏文件备份到 `backups/integrity/<原相对路径>/`，仅轮转保留最近两次。
- 修复与更新双向互斥；运行库 `_internal` 只检查存在性，缺失时提示重新安装，不用 full.zip 修复。
- 「更新进行中」一律按 `_update_staging/update_state.json` 的 `status` 判定（`files_replaced` / `restarting` 才算进行中），
  不得按文件存在性判定：更新完成时 `clear_restart_flag()` 只把内容重置为 `{}`、文件仍留在暂存目录，
  按存在性判定会让完整性检查与存储页清理项在更新后永久报“更新正在进行”。判定函数：`storage/paths.update_in_progress()`。
- 存储页「发布附件残留」属于谨慎清理项，不默认勾选；崩溃弹窗只做本地离线检查并导出报告。
- 回归自检：`python -X utf8 tools/verify/self_test_integrity.py`，所有注入均在临时目录完成。
