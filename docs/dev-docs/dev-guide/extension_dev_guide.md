# StarDebate 扩展包开发手册

> 版本：v6.8.0-beta.1 | 更新时间：2026-12-02
>
> 扩展包（`.sep`）是 **文件覆盖单元**：通过清单声明要替换的本体文件，运行时以
> 内存态方式生效，磁盘原件不被改动。不再提供 `main.py` 生命周期钩子与
> `ExtensionAPI` 注册能力。需要插件式 API 权限请使用插件系统（见
> [插件开发手册](plugin_dev_guide.md)）。

---

## 1. 扩展包能做什么

扩展包只有三种能力：

| 能力 | 实现方式 | 适用场景 |
|---|---|---|
| 覆盖 Python 模块 | `overrides` + import hook | 修改现有功能逻辑、修补 bug |
| 覆盖资源文件 | `overrides` + 资源路径映射 | 改菜单/导航配置、QSS 主题、图标 |
| 加载新代码 | `entry` 模块 | 提供被覆盖配置中 callback 引用的新模块 |

一切"新增功能"都应通过"覆盖配置 + entry 模块"组合完成，不再有运行时注册接口。

---

## 2. 与插件的区别

| 维度 | 插件（`.stp`） | 扩展包（`.sep`） |
|---|---|---|
| 形态 | 独立功能包，走插件 API | 覆盖本体文件的补丁包 |
| 生效方式 | 生命周期钩子 `on_enable` | import hook / 资源映射 |
| 热加载 | 支持启用/禁用 | **不支持**，必须重启 |
| 权限 | 按 `permissions` 声明 | 全权限（可改任意本体文件） |
| 依赖 | `dependencies` 带版本约束 | `dependencies` 纯 ID |
| 隔离性 | 高（只能调 API） | 低（直接替换实现） |

---

## 3. 快速开始

### 3.1 最小扩展包

目录结构：

```
my_extension/
├── extension.json
└── patch/
    └── menu_main_window.json
```

`extension.json`：

```json
{
  "extension_id": "my_menu_ext",
  "name": "我的菜单扩展",
  "version": "1.0.0",
  "author": "你的名字",
  "description": "在主菜单增加一个入口",
  "min_app_version": "6.8.0",
  "overrides": [
    {
      "target": "config/menu_main_window.json",
      "source": "patch/menu_main_window.json"
    }
  ]
}
```

### 3.2 打包

标准 ZIP，扩展名改为 `.sep`，**ZIP 注释必须为 `StarExtension`**，`extension.json`
位于压缩包根目录：

```python
import zipfile

with zipfile.ZipFile("my_menu_ext.sep", "w", zipfile.ZIP_DEFLATED) as zf:
    zf.write("my_extension/extension.json", "extension.json")
    zf.write("my_extension/patch/menu_main_window.json",
             "patch/menu_main_window.json")
    zf.comment = b"StarExtension"
```

### 3.3 安装

「扩展」菜单 →「扩展包管理」→「导入扩展包」，选择 `.sep` 文件。
安装后若不存在冲突/依赖问题会自动启用，**重启应用后生效**。

管理页支持按名称/作者搜索，并按「全部状态 / 已启用 / 已禁用 / 启动被跳过」
四档筛选；每张卡片的「更多」菜单提供「查看详情」与「卸载…」。

---

## 4. 目录结构

```
<extension_id>/
├── extension.json        # 必需：清单
├── patch/                # 推荐：覆盖源文件（目录名任意）
│   ├── xxx.py
│   └── xxx.json
└── src/                  # 可选：entry 模块等新增代码
    └── feature.py
```

约束：

- 目录名必须与 `extension_id` 一致（安装时以清单字段为准）。
- 不打包 `__pycache__`、`*.pyc`、`*.pyo`。
- `source` 路径相对扩展包根目录，必须真实存在，否则该条覆盖会被忽略并记录警告。

---

## 5. extension.json 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `extension_id` | string | ✅ | 唯一 ID，决定安装目录名 |
| `name` | string | ✅ | 显示名称 |
| `version` | string | ✅ | 扩展版本，仅用于展示 |
| `author` | string | | 作者 |
| `description` | string | | 描述 |
| `min_app_version` | string | | 最低应用版本（当前仅展示，不做强制拦截） |
| `tags` | string[] | | 标签，首个字符用作卡片图标兜底 |
| `overrides` | object[] | | 覆盖指令列表，见第 6 节 |
| `dependencies` | string[] | | 依赖的扩展 ID 列表，见第 7 节 |
| `entry` | string | | 可选入口模块路径，见第 8 节 |

> 旧字段 `main` 已废弃。含 `main` 的旧扩展包不会被加载，需要改写为覆盖或 entry 形式。

---

## 6. 覆盖指令 `overrides`

```json
"overrides": [
  { "target": "workers/materials/notes/notes_manager.py", "source": "patch/notes_manager.py" },
  { "target": "style/qss_templates/notes.qss", "source": "patch/notes.qss" },
  { "target": "icon/common/note.svg", "source": "patch/note.svg" }
]
```

- `target`：相对项目根的路径，统一使用正斜杠，必须与本体文件路径完全一致。
- `source`：相对扩展包根目录的路径。
- 同一个 `target` 只能出现在一个已启用的扩展中（见第 9 节冲突规则）。

### 6.1 Python 模块覆盖

- 由 `sys.meta_path` 上的 import hook 拦截，模块首次 import 时从扩展包加载。
- 因此 hook 必须在任何业务模块 import 之前安装——应用启动器已保证这一点。
- 覆盖 `__init__.py` 时，包内其他子模块仍从本体加载（只替换该文件）。
- 模块内 `__file__` 指向扩展包路径；若代码用 `os.path.dirname(__file__)` 定位资源，
  请改用 `components.resources.res_path.resolve_resource()`。
- 已被 import 的模块无法在本进程内被替换，改动后必须重启。

### 6.2 资源文件覆盖

首版覆盖以下三类资源：

| 资源类型 | 典型 target | 读取入口 |
|---|---|---|
| 配置 JSON | `config/menu_main_window.json`、`config/nav_registry.json` | 各 Registry 的 `load()` |
| QSS | `style/qss_templates/*.qss`、`style/themes/<theme>/*.qss` | `AppConfigManager.apply_style()` |
| 图标 | `icon/common/*.svg`、`icon/**/*.svg` | `components.resources.icon_loader` |

- 资源覆盖是**只读视图**：应用写回配置时仍写本体文件，不会修改扩展包。
- 未走 `resolve_resource()` 的读取点不受覆盖影响，需要时请改造该读取点。

---

## 7. 依赖 `dependencies`

```json
"dependencies": ["core_patch"]
```

- 纯 ID 数组，不做版本约束。
- 依赖必须**已安装且已启用**，否则本扩展在启动时被跳过，面板显示原因。
- 加载顺序由拓扑排序自动决定，被依赖者先加载；无需手填优先级。
- 循环依赖（A→B→A）会整环跳过，并在面板标注具体链路。

---

## 8. 入口模块 `entry`

```json
"entry": "src/feature.py"
```

- 可选。清单声明后，管理器在阶段二（主窗口初始化时）import 该模块。
- 模块内可定义任意函数/类，供覆盖后的 JSON 配置 callback 引用。
- 如需访问主窗口：

```python
from workers.extensibility.extension_manager import get_main_window

def open_my_panel():
    mw = get_main_window()
    if mw is not None:
        mw.centre_stack.setCurrentIndex(0)
```

- 不是生命周期钩子：没有 `on_enable` / `on_disable`，模块只被加载一次。
- import 失败会记录错误日志，不影响应用启动。

---

## 9. 冲突检测

**规则**：任意两个已启用扩展的 `overrides.target` 有交集即为冲突，冲突者不可启用。

两个检测时机：

1. **启用时**：点击面板开关即扫描其他已启用扩展，冲突则弹窗列出冲突文件并中止。
2. **启动时**：兜底重扫（防止手改 `installed_extensions.json`），冲突的后来者被跳过并记日志。

冲突判定**不区分依赖关系**：即使 B 依赖 A，A 与 B 也不能覆盖同一文件。
若需要"在 A 的基础上增强"，请把 A 的实现合并进 B 的 source，或直接维护一个扩展。

---

## 10. 禁用与级联关闭

禁用扩展 A 时：

- 若存在依赖 A 的扩展（直接或间接），弹出**依赖导图**（根节点在左，依赖者向右逐层展开）。
- 用户确认后，按依赖链**递归关闭**全部受影响扩展；取消则 A 保持启用。
- 无依赖者时直接禁用，不弹窗。
- 所有开关操作均**只写配置**，重启后生效。

### 10.1 卸载与级联

卸载入口在卡片「更多」菜单中的「卸载…」，常驻红色删除按钮不再出现。
卸载 A 时：

1. 先用 `check_disable(A)` 扫描依赖者，确认框强制列出将被一并停用的扩展及层级。
2. 用户确认后调用 `delete_extension(A, cascade=True, return_details=True)`：
   在同一次操作内关闭依赖者、删除 `extensions/<id>/` 目录、刷新清单，
   **只落盘一次**，不会留下"依赖者已停用但目标未删除"的中间态。
3. 目录删除失败（文件被占用）时回滚依赖者状态并返回错误，
   面板用 InfoBar 提示失败原因。
4. 覆盖文件只删除扩展包目录内的 `source`，本体文件不受影响。

API 签名：

```python
def delete_extension(ext_id: str, cascade: bool = False,
                     return_details: bool = False) -> bool | dict: ...
```

`return_details=True` 时返回：

```json
{"success": true, "deleted": "ext_id", "disabled": ["dep_id"], "error": ""}
```

`disabled` 为被级联关闭的扩展 id；`success=False` 时 `deleted` 为空、
`error` 为失败原因。不传 `return_details` 时保持旧的 `bool` 返回，兼容既有调用。

---

## 11. 调试与排查

| 现象 | 排查方向 |
|---|---|
| 覆盖不生效 | target 是否与本体路径完全一致；模块是否在 hook 安装前已被 import |
| 面板显示"启动时被跳过" | 看卡片上的原因：缺依赖 / 循环依赖 / 覆盖冲突 |
| 覆盖后程序异常 | 检查 `__file__` 资源定位、相对 import、模块级副作用 |
| entry 未执行 | 检查 `entry` 路径、模块顶层是否抛异常（查日志 `[EXT]`） |
| 冲突反复出现 | 用「打开文件夹」核对各扩展的 overrides 声明 |
| 卸载提示"文件可能被占用" | 关闭占用扩展目录的编辑器/资源管理器后重试；依赖者状态会自动回滚 |

回归测试脚本：`tools/verify/test_extension_overlay.py`（不会触碰真实扩展目录）。

---

## 12. 从旧版本迁移

旧扩展包（`main.py` + `on_enable`）需按下表改写：

| 旧写法 | 新写法 |
|---|---|
| `main.py` 里注册菜单 | 覆盖 `config/menu_main_window.json`，callback 指向 entry 模块函数 |
| `on_enable` 里改主题色 | 覆盖 `style/themes/<theme>/theme.json` |
| `on_enable` 里创建面板 | entry 模块中创建，并在覆盖后的配置中注册入口 |
| `ExtensionAPI.get_core_object()` | `from workers.extensibility.extension_manager import get_main_window` |
| `on_disable` 清理逻辑 | 无对应物；扩展只在进程重启时卸载 |

---

## 13. 常见问题

**Q：为什么不能热加载？**
A：覆盖发生在解释器 import 层与资源解析层，已加载的模块和已应用的主题无法可靠回滚。
任何启用/禁用都要求重启，避免半生效状态。

**Q：能否覆盖其他扩展的 source？**
A：不能。`source` 只能指向本扩展包内部文件；`target` 指向本体文件。

**Q：覆盖 QSS 后主题切换还有效吗？**
A：有效。覆盖优先于主题缓存，模板变量替换仍按当前主题进行。

**Q：扩展包能删除本体文件吗？**
A：不能。扩展包只做"替换读取结果"，不提供删除能力。
