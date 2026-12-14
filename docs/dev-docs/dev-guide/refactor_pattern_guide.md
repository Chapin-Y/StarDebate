# 重构范式指南（试点沉淀）

> 来源：`feature/architecture-refactor` 阶段 1（speech_editor）与阶段 2（star_debate 枢纽层）
> 的实测经验。后续模块按本范式推进前，先读「判据」与「陷阱清单」两节。

## 1. 判据：什么该 model 化，什么留宿主

以 `workers/authoring/speech_editor/speech_editor_manager.py`（重构前 2256 行 / 77 个
`self.` 属性 / 502 处引用）为范例，按「换掉 UI 库后是否还需要」切分：

| 归 model（6 组持久数据态） | 留宿主（约 20 个控件/Qt 资源） |
|---|---|
| `paragraphs_pro` / `paragraphs_con` | `speech_tabs` / `edit_pro_speech` / `edit_con_speech` / `_editor` |
| `keywords_pro` / `keywords_con` | `_keyword_bar_pro/con`、`_keyword_flow_pro/con` |
| `custom_glossary_pro` / `custom_glossary_con` | `_hover_card`、`_glossary_scan_timer`、`_glossary_enabled` |
| `_current_side` | `_merger`、`_undo_stack`（`UndoCoordinator` 契约） |
| （落盘字段的序列化形态） | `_lbl_word_pro/con`、`_btn_*`、`_centre_stack`、`_mw` |

判据三条：

1. **换 UI 库还想留下的 → model/；只为 Qt 存在的 → 留宿主**。撤销栈是反例：它本身是 Qt 对象，但属于既有契约（`UndoCoordinator` + 每面板独立 `QUndoStack`），因此明确留宿主。
2. **写进 JSON 的字段名一字不改**。`to_dict()` / `from_dict()` 与旧落盘格式逐字段对齐，golden 快照是唯一裁判。
3. **懒赋值属性先盘点再搬**。`__init__` 未声明的 70 个属性是 `AttributeError` 的主要来源；model 内所有字段必须显式初始化，并补「未加载稿件的冷路径」单测。

## 2. model 层抽取标准步骤

1. 统计 `self.<attr>` 的赋值点与读取点（`git grep -n "self\.<attr>"`），确认它是否真的是持久数据态。
2. 新建 `speech_model.py`（同目录），**不 import 任何 Qt 控件类**，保证可离线单测。
3. manager 上保留同名 `@property` 读 / 写代理（getter 返回 model 内的活对象，setter 为 rebind）。示例：

   ```python
   @property
   def _current_side(self) -> str:
       return self.model.current_side

   @_current_side.setter
   def _current_side(self, side: str):
       self.model.current_side = side
   ```

4. 跑全量 pytest + golden；任何字段漂移先停下来查，不要"顺手修"。
5. 删除 manager 里已无人读的旧属性副本（用 AST 未使用扫描确认）。

## 3. collaborator（职责簇）抽取标准步骤

工具：`tools/migration/extract_collaborator.py`（dry-run 缺省，`--apply` 才写盘）。

```powershell
.\.venv\Scripts\python.exe tools\migration\extract_collaborator.py `
  --source workers/authoring/speech_editor/speech_editor_manager.py `
  --target workers/authoring/speech_editor/services/side_switch_service.py `
  --class SideSwitchService --attr _side_switch `
  --methods _switch_side,_save_current_and_switch,get_current_side,_on_speech_count_update
```

工具做的事与硬校验：

- 只搬指定方法，方法体 `self.xxx` → `self._host.xxx` 后**反向还原必须与原文逐字符相等**，否则中止。
- `getattr(self, "_x")` / `hasattr(self, "_x")` 里的属性名是字符串，AST 改写管不到 → `_detect_bare_self()` 报警并在 `--apply` 时硬中止。搬之前先手工改成 `self._host._x` 或 `host.model.x`。
- 带装饰器的方法（`@property`、`@staticmethod`）工具会主动中止：`current_side` property 与 5 个 staticmethod 是手工搬的。
- 自动 import 只按名字裁剪并按目标目录深度修正相对 import 层数；模块级常量泄漏会中止。
- 搬迁后跑 `tests/test_relocation_symbols.py`：它用 `symtable` 做作用域分析，专门抓「小写函数名/常量没跟着搬」这类 AST 名字提示覆盖不到的空引用。

落地后必须：

1. `services/__init__.py` 写明「无状态协作对象，构造签名 `XxxService(host)`」。
2. manager `__init__` 实例化：`self._side_switch = SideSwitchService(self)`。
3. manager 保留**同名一行转发 shim**（36 个），外部调用点（如 `ui_assembly.py` 捕获的绑定方法）不变。

## 4. shim 写法与兼容性约定

```python
def _switch_side(self, new_side: str):
    self._side_switch._switch_side(new_side)
```

- shim 必须与原方法**同签名**（含默认值与类型注解），返回值的 shim 要 `return`。
- 被外部（插件 / `self._mw` 链）按名调用的公开方法，shim 保留一个版本周期，并在 `plugin_dev_guide.md` 标 deprecated。
- 被插件直接 import 的模块：**路径、模块名、函数签名一律不动**。
  ⚠️ 历史案例已作废：`paragraph_manager.py` 曾被 `plugins/debate_claw/main.py` 直接 import，
  v6.9.0 已整体删除（段落改由 `outline.py` 从正文 `# 标题` 行派生），插件改为调用
  `speech_mgr.get_paragraphs(side)`。
- 抽取后清理 manager 里已经无用的 import（AST 未使用扫描），否则会拖慢 `test_module_graph` 并掩盖真实依赖。

## 5. mixin 拆分范式（阶段 2）

适用于「一个巨型 Mixin 由多个互不相关的职责簇组成」：

1. 按**职责簇**建 `mixins/` 子包，一簇一文件；文件内只放该簇方法，方法体逐字符不动。
2. 每个文件只 import 自己真正用到的模块级名字；`_logger` 等模块状态各文件重建（日志通道名保持不变）。
3. 宿主类改为多重继承，**继承顺序 = 依赖顺序**；`super()` 调用（`closeEvent` / `eventFilter` / `resizeEvent`）依赖 MRO，最后一个基类必须是 Qt 基类。
4. 原文件保留为**聚合兼容类**（只有一个 pass 类体，继承全部 mixin），给仍按旧名 import 的外部代码一个版本周期。
5. 等价性校验：用 AST 逐个方法比对「旧文件 vs 全部 mixin」的方法名集合与源码片段（本次 77 个方法名、0 差异；property getter/setter 同名节点要按节点逐个比对）。
6. 特殊情况：`siui` 触点集中到单独文件（`sidebar_bridge_mixin.py`），未来移除 siui 只改一处。

本次实测：`glue.py` 1158 行 → `mixins/` 9 个文件（77 个方法名），`StarDebateApp` 继承列表变长，`mw_contract.md` 固化 `self._mw.` 契约（49 个成员 / 196 处引用）。

## 6. 验证门禁（每阶段收尾）

| 门禁 | 命令 | 通过标准 |
|---|---|---|
| 全量测试 + golden | `.\.venv\Scripts\python.exe -m pytest tests -q` | 全绿（当前基线 2546 passed / 40 skipped），golden 逐字段 diff 为空 |
| 搬迁符号门禁 | `pytest tests/test_relocation_symbols.py` | services/ 与 mixins/ 无悬空引用、无假相对 import |
| 静态 import 图谱 | `pytest tests/test_module_graph.py` | 目标模块与名字真实存在 |
| 导入冒烟 | `python -c "import StarDebate_app"`（需注入 `components/` 到 sys.path） | 无异常 |
| 启动构造 | `tools/verify/verify_startup_optimization.py`（offscreen） 或哑队列构造脚本 | 构造 / show / close 走通，stderr 无 traceback |
| 手动回归 | 见计划「测试计划」第 4 条 | 需实际操作：写稿 → 术语表 → 悬停卡 → 正反方切换 → 保存/重载 → 导入导出 → 撤销重做 |
| 插件回归 | 启用 `debate_claw` | 段落相关功能不因重构报错 |
| 监视钩子 | `git diff` 逐条核对 | 6 类钩子随代码同行，不丢失 |

## 7. 陷阱清单（按踩坑频率排序）

1. **`__file__` 层数硬编码**：移目录后静默指错资源。一律改「向上查找 `StarDebate.py` 标记文件」或走 `get_resource_root()` / `get_config_path()`。
2. **`getattr(self, "_x")` / `hasattr`**：属性名是字符串，机械搬迁后 `self` 指向 collaborator，永远回退默认值且不报错。
3. **`@staticmethod` / `@property`**：抽取工具遇装饰器中止；property 的 getter 与 setter 是两个 AST 节点，拆分/比对都要按节点处理。
4. **相对 import 补点**：目标子包比源目录深一层时 `from .foo` 指向新包自身，必须补一个点（工具已处理并校验）。
5. **绝对导入被误加前导点**：生成 `from .PyQt5...` 这类根目录不存在的假包，只有执行到才暴露；`test_relocation_symbols.py` 会拦。
6. **模块级常量/小写辅助函数没跟着搬**：大写名字有提示，小写名静默 `NameError`；用符号门禁兜底。
7. **manager 顶部一行 import 搬整行**：会把大片死 import 带进 service；按名字裁剪。
8. **簇内互调绕 host**：同批搬迁的方法互相调用改为 `self.<method>(`，否则 shim 链断在 collaborator 上（工具只匹配带括号的调用，绑定方法引用仍走 host）。
9. **MRO 与 `super()`**：拆 mixin 后 `super().closeEvent` 等沿 MRO 解析，Qt 基类必须排最后；有同名方法时先确认没有两个 mixin 各定义一份。
10. **offscreen 下真弹窗会永久阻塞测试**：`CustomDialog.question` 等模态框在 pytest 里必须打桩；本次 `test_keyword_bar_refresh_and_delete` 就因未打桩挂死。

## 8. 后续模块分级清单

- **model 级（数据语义重）**：`workers/authoring/stardebate_format`（约 3377 行）、`workers/materials/material_pool`（约 2885 行）、`workers/debate/cross_examination`（约 1516 行）。
- **切片级（纯 UI 编排，无持久态）**：`workers/debate/tournament`（约 1573 行）、`workers/extensibility/plugin_manager/plugin_api`（约 1834 行）、`workers/platform/updater`（约 4172 行）、`workers/diagnostics/debug_console`（约 5935 行）、`workers/materials/ref_doc`（约 1199 行）、`workers/debate/training/quick_quiz`（约 1108 行）、`workers/materials/notes`（约 1061 行）。
- **排除项（本期及后续均不做）**：`components/` 根目录平铺文件归位、`siui/` 清理。

> 分级判据：先看是否有「写进 JSON 的持久数据态」——有则按阶段 1 的 model + collaborator 路线；没有则按阶段 2 的 mixin/切片路线，只做代码搬家。
