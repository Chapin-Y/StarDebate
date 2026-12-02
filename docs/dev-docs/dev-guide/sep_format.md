# `.sep` 扩展包格式规范

> 版本：v1.0（对应应用 v6.8.0-beta.1）| 更新时间：2026-12-02
>
> 面向工具开发者与安装器实现者。开发指引见 [扩展包开发手册](extension_dev_guide.md)。

---

## 1. 概述

`.sep`（Star Extension Package）是 ZIP 容器，内含一份 `extension.json` 清单和
若干覆盖源文件。与 `.stp` 插件的区别：`.sep` 不携带可执行的生命周期入口，
只描述"哪些本体文件应被替换"。

---

## 2. 文件格式

| 项 | 规定 |
|---|---|
| 容器 | 标准 ZIP（`zipfile` 可读） |
| 扩展名 | `.sep` |
| ZIP 注释 | 必须为 `StarExtension`（UTF-8，无换行） |
| 根条目 | 必须包含 `extension.json` |
| 禁止 | `__pycache__/`、`*.pyc`、`*.pyo`、符号链接 |
| 压缩 | 推荐 `ZIP_DEFLATED`，不限制压缩级别 |

校验流程（安装器）：

1. 读取 `zf.comment.decode("utf-8").strip()`，必须等于 `StarExtension`。
2. `extension.json` 必须位于压缩包根目录。
3. 解析清单，读取 `extension_id`（缺失时回退 `name`）。
4. 目标目录 `extensions/<extension_id>/` 已存在时，按 `conflict_mode` 处理
   （`overwrite` 覆盖 / 其他值拒绝）。

---

## 3. 内部结构

```
<zip root>/
├── extension.json
├── patch/                 # 覆盖源（目录名任意，由 overrides.source 引用）
└── src/                   # entry 模块等新增代码（可选）
```

安装后原样解压到 `extensions/<extension_id>/`，不做结构改写。

---

## 4. extension.json Schema

```json
{
  "extension_id": "string, required, [a-zA-Z0-9_-]+",
  "name": "string, required",
  "version": "string, required, semver-like",
  "author": "string, optional",
  "description": "string, optional",
  "min_app_version": "string, optional",
  "tags": ["string"],
  "dependencies": ["extension_id"],
  "overrides": [
    { "target": "relative/path/from/project/root", "source": "relative/path/in/package" }
  ],
  "entry": "relative/path/in/package.py"
}
```

### 4.1 字段约束

| 字段 | 约束 |
|---|---|
| `extension_id` | 全局唯一；与安装目录同名；不得含路径分隔符 |
| `overrides[].target` | 相对项目根，正斜杠；不得以 `./` 或 `/` 开头；必须是已有本体文件 |
| `overrides[].source` | 相对扩展包根；必须真实存在，否则该条被丢弃并产生警告 |
| `dependencies` | 纯扩展 ID，不含版本；不得包含自身 |
| `entry` | 单个 `.py` 文件；可省略 |

### 4.2 弃用字段

| 字段 | 状态 |
|---|---|
| `main` | 已移除。存在时被忽略，扩展按"无 entry、仅覆盖"处理 |
| `permissions` | 从未实现，忽略 |

---

## 5. 路径规范化

`target` 与 `source` 在读取时统一：

1. `\` → `/`
2. 去除前导 `/`
3. 反复去除前导 `./`

比较使用规范化后的字符串，区分大小写（Windows 文件系统实际不敏感，但清单比对区分）。
安装器应提示作者统一使用小写规范路径。

---

## 6. 加载时序

```
进程启动
  └─ 阶段一（StarDebate.py 顶部，Qt 之前）
       ├─ 扫描 extensions/*/extension.json
       ├─ 读取 config/installed_extensions.json
       ├─ 依赖校验 → 循环检测 → 冲突检测 → 拓扑排序
       ├─ 构建 module_map（.py）与 resource_map（其他）
       └─ sys.meta_path.insert(0, hook)
  └─ 主窗口初始化
       └─ 阶段二：按顺序 import 各扩展 entry 模块
```

阶段一失败不影响启动：捕获异常后回退为"无覆盖"状态，并写入警告。

---

## 7. 启用 / 禁用 / 卸载

| 操作 | 行为 | 生效时机 |
|---|---|---|
| 安装 | 解压 → 校验依赖/冲突 → 合法则自动启用 | 重启 |
| 启用 | 冲突/依赖校验通过 → 写 `installed_extensions.json` | 重启 |
| 禁用 | 计算依赖者 → 用户确认级联 → 批量写配置 | 重启 |
| 卸载 | 删除目录 + 移除清单记录 | 立即（下次启动不再加载） |

状态文件 `config/installed_extensions.json`：

```json
[
  { "id": "my_menu_ext", "enabled": true }
]
```

数组顺序仅作为同层拓扑排序的 tie-breaker，不决定加载优先级。

---

## 8. 依赖与排序

- 算法：Kahn 拓扑排序；同层按状态文件顺序。
- 依赖不在"已启用集合"中（未安装 / 未启用）→ 本扩展被跳过。
- 传递性：A 依赖 B、B 依赖 C，C 缺失时 B 与 A 依次被跳过。
- 循环：Tarjan/DFS 检出整环，环内全部跳过。

---

## 9. 冲突规则

定义：两个已启用扩展的 `overrides.target` 集合交集非空。

处理：按拓扑顺序先到先得，后来者不启用（`skipped` 中记录冲突方与文件）。
依赖关系不豁免冲突。

---

## 10. 安全与限制

- 扩展包等价于全权限代码修改，安装前应审核 `overrides` 与 `entry`。
- 不提供文件删除、目录创建、进程注入能力。
- 不提供热加载；所有状态变更需重启。
- 覆盖资源为只读视图，应用写回仍指向本体路径。
- `.sep` 不签名、不校验 hash；完整性由安装来源保证。

---

## 11. 附录：完整示例

```
demo_ext/
├── extension.json
├── patch/
│   ├── notes.qss
│   └── menu_main_window.json
└── src/
    └── feature.py
```

```json
{
  "extension_id": "demo_ext",
  "name": "演示扩展",
  "version": "1.2.0",
  "author": "demo",
  "description": "覆盖便签样式并新增菜单入口",
  "min_app_version": "6.8.0",
  "tags": ["ui", "notes"],
  "dependencies": [],
  "overrides": [
    { "target": "style/qss_templates/notes.qss", "source": "patch/notes.qss" },
    { "target": "config/menu_main_window.json", "source": "patch/menu_main_window.json" }
  ],
  "entry": "src/feature.py"
}
```

`src/feature.py`：

```python
from workers.extensibility.extension_manager import get_main_window


def open_demo_panel():
    mw = get_main_window()
    if mw is not None and hasattr(mw, "centre_stack"):
        mw.centre_stack.setCurrentIndex(0)
```
