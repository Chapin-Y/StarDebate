# LoadingBanner 通用加载浮窗 应用规范

**版本**：v1.0.0 | **文件位置**：`components/widgets/loading_banner.py`（样式 `style/qss_templates/loading_banner.qss`）

长耗时、不可打断操作的置顶等待浮窗。形态仿 `StartupBanner`：独立无边框置顶卡片窗（400×220，圆角 16px + 1px 描边），中央为「D-Star」矢量自绘动画（蓝=进行中 / 橙=超时 / 红=失败 / 绿=成功），33ms QTimer + QPainter 逐帧绘制，颜色全部来自 `tc()` 主题色。

---

## 1. 何时使用 / 不使用

| 场景特征 | 选用组件 |
|---|---|
| **长等待（预计 > 约 1 秒）且不可打断**：导出、批量写盘、git 远程操作、项目切换、主题热切换（界面全量重建）等 | **LoadingBanner 浮窗** |
| 可打断的 AI 请求（分析 / 扩写 / 框架 / 撰写 / 质询 / 训练出题），用户可边等边操作 | 状态栏 `AILoadingBar`（不用浮窗） |
| 在线更新检查 / 下载 / 安装 | 状态栏进度条 + `UpdateProgressDialog`（不用浮窗） |
| 启动加载 | `StartupBanner`（不用浮窗） |
| 局部按钮操作（检查更新、单文件导入等） | `LoadingPushButton` 转圈 |

**主动提醒约定**：开发或改造功能时遇到"需要较多等待时间且不可打断"的流程（新增或已有阻塞操作），应主动提醒用户该流程适合接入 LoadingBanner，并给出场景、文案、超时与宿主建议；用户确认后再接入。不要在无告知的情况下直接套模态浮窗。

---

## 2. 对外 API

```python
from components.widgets.loading_banner import (
    show_loading, update_loading, touch_loading, close_loading,
    loading_block, shutdown_loading, refresh_loading_theme, DEFAULT_TIMEOUT,
)

tid = show_loading(
    text="正在保存文档…",          # 主文案（必填）
    sub="debate.stardebate",       # 副文案，可空（为空时不显示该行）
    timeout=20,                    # 秒，<=0 表示不设超时；默认 60
    host=parent_window,            # 居中宿主窗口；缺省 activeWindow() 回退主窗
    fast=False,                    # 快进入场（同步阻塞主线程时传 True）
)
update_loading(tid, text=None, sub=None)        # 改文案（None = 该项不改）
touch_loading(tid)                              # 进度回调重置超时计时
close_loading(tid)                              # 成功结束
close_loading(tid, failed=True, message="…")    # 失败结束（红色失败终态）

with loading_block("正在保存文档…", sub=name, timeout=20):
    ...
```

- **线程安全**：门面函数可在任意线程调用；worker 线程直接调会自动排队到主线程执行。返回的 `tid` 可在 worker 线程生成并传回主线程。
- **上下文管理器** `loading_block(...)`：正常退出 `close_loading()`；异常时 `close_loading(failed=True, message=str(e))` 展示失败终态后原样抛出。
- **引用计数 + 文案栈**：多个任务重叠时栈顶任务文案生效；关闭栈顶回落到上一个未完成任务；全部结束才淡出关闭。终态（超时/失败）会清空整栈，此后对残留 `tid` 的 `close_loading` 静默忽略。
- **生命周期钩子**：`shutdown_loading()`（`StarDebate_app.closeEvent` 开头调用，防止模态挂住退出链）；`refresh_loading_theme()`（`switch_theme` 内调用，重取 `tc()` 重渲染 QSS）。

---

## 3. 行为约定

| 项目 | 约定 |
|---|---|
| 形态 | 独立顶层窗口 `FramelessWindowHint \| WindowStaysOnTopHint` + `WA_TranslucentBackground`；400×220 卡片（`#loadingBannerCard`） |
| 阻断 | 纯 `ApplicationModal`，吞所有按键（含 Esc），加载进行中 `close()` 被忽略；无取消按钮 |
| 定位 | `show` 时居中宿主窗口一次，不跟随移动（程序性移动后可调 `banner.reposition(host)` 兜底）；自动钳制在屏幕可用区内 |
| 内容 | 最小三件套：动画 + 主文案（13pt/600）+ 可选副文案（11pt）；无图标、无确定进度条 |
| 成功 | 不展示成功态（绿色层已实现但 API 默认不经过）：最后一个任务 `close_loading()` 后直接淡出（260ms） |
| 失败/超时 | **立即解除模态** → 动画丝滑切到失败/超时态（内容层缩放旋入 + D 字形挤压 + 底色 lerp + 闪光环）→ 停留 3s（`TERMINAL_HOLD_MS`）→ 淡出隐藏 |
| 超时 | 任务级单次定时器；超时转「操作超时 / 已停止等待，可继续操作」终态；`touch_loading` 重置计时（有进展不算卡死）；终态期间新任务可打断重启 |
| fast 模式 | `fast=True`：跳过淡入与入场动画（图标时钟偏移 1.5s 从入场完成态起播）、窗口直接不透明、`show()` 后 `processEvents()` 刷首帧；**仅用于同步阻塞主线程的调用方** |
| 默认超时 | `DEFAULT_TIMEOUT = 60` 秒 |

### 超时档位建议

| 场景类型 | timeout |
|---|---|
| 本地磁盘 / 项目切换 / 界面重建（保存、切项目、主题切换） | 20s |
| 导出 / 批量处理 | 60s |
| 网络操作（git push、恢复存档） | 90s |
| 有逐项进度回调（资料池 AI 总结等） | 初始 60s，每次进度回调调 `touch_loading(tid)` |

---

## 4. 规范要点（实现/接入必读）

1. **颜色**：动画本体每帧从 `tc()` 取色（`accent_blue/accent_orange/accent_red/accent_green`，深色 `darker(115)`、浅色 `lighter(140)`，D 底形 `tc('base')`，星爆/粒子 `accent_yellow`）；QSS 模板只用 theme.json 已有键（`@surface@ @border@ @text@ @subtext@`），禁止硬编码 hex。
2. **字体**：模板显式声明 `font-family: "HarmonyOS Sans SC"`；主文案 13pt / `font-weight: 600`，副文案 11pt；字号用 pt 并对齐项目 10/11/13/15pt 档位。独立顶层窗口不继承主窗口 `main.qss`，裸 `QApplication` 下也需保证字体正确。
3. **主题热切换**：浮窗显示期间切主题，`refresh_loading_theme()` 会重取色并重渲染 QSS；新接入的独立窗口同理需在 `switch_theme` 中刷新或依赖本组件。
4. **监视钩子**：门面函数、任务栈变化、超时/失败均有 `_hook()`（调试台监视 + stderr 兜底），新场景无需另加。
5. **宿主 `host` 规则**：浮窗居中宿主窗口；按调用入口显式传——设置页/主界面触发传主窗口（如 `lambda t, h=self: self._app_cfg.switch_theme(t, host=h)`），独立工具窗（调试台等）触发传该窗口本身；不传时取 `QApplication.activeWindow()` 回退主窗。
6. **同步阻塞的主线程流程**：必须 `fast=True`，且调用方在阻塞前让 `show()` 返回并刷出首帧（组件在 fast 模式内已 `processEvents()`）；阻塞期间动画静止属正常，结束后立刻 `close_loading()`。
7. **样式登记**：模板已登记进 `notion_dark` / `notion_light` 的 `qss_files`；新增主题须包含 `surface/border/text/subtext/accent_blue/accent_orange/accent_red/accent_green/accent_yellow/base` 键。

---

## 5. 已接入场景

| 场景 | 位置 | 调用 |
|---|---|---|
| 文档保存（`.stardebate` 打包+写盘） | `workers/authoring/stardebate_format/stardebate_editor_manager.py` `save_file` | `with loading_block("正在保存文档…", sub=basename, timeout=20)` |
| 主题热切换（设置页保存 / 调试台命令 / 调试台主题面板） | `workers/platform/app_config/config_manager.py` `switch_theme(theme_name, host=None)` | `show_loading("正在切换主题…", sub=主题显示名, timeout=20, host=host, fast=True)`；异常转失败终态后继续抛出 |
| 退出清理 | `StarDebate_app.py` `closeEvent` | `shutdown_loading()` |
| 主题切换配色刷新 | `config_manager.switch_theme` | `refresh_loading_theme()` |

**待接入（已规划，按需逐批接入）**：一辩稿导出（60s）；版本管理 git push / 恢复存档（90s）；资料池 AI 总结导出（worker 直接调门面 + `update_loading` + `touch_loading`）；项目切换（20s，可与保存嵌套）。

---

## 6. 测试与预览工具

```bash
# 回归自检（离屏，9 组断言；TOOL_META cmd=lb）
python tools/verify/test_loading_banner.py

# 可视化预览：实时演示四态（加载→超时→失败→成功）；--smoke 6s 退出
python tools/preview/preview_loading_banner.py

# 离屏截图帧表：四态×6 帧图标 + 2×2 四张 400×220 卡片（TOOL_META cmd=lbshot）
python tools/preview/preview_loading_banner.py --shots [--out path]
```

**回归要求**：新增接入点须在 `tools/verify/test_loading_banner.py` 中补断言并确保全部通过（参考 `test_theme_switch_overlay` 用 stub 宿主 + 临时配置验证"切换瞬间浮窗可见 / 文案 / 宿主透传 / 成功淡出 / 异常失败终态"）。

---

## 7. 已知限制

- `switch_theme` 等同步阻塞主线程的流程中，动画会冻结到切换完成（`fast=True` 已保证冻结时画面完整可读）；如需阻塞期间动画持续，须把重算拆分为分步 `processEvents()`，当前未做（有重入风险）。
- 终态（超时/失败）会清空全部任务栈；多任务并行的极端场景中，超时只由栈顶任务判定，非栈顶任务超时静默出栈。
- `QT_QPA_PLATFORM=offscreen` 下中文文字不渲染（平台字体限制，非组件问题）；截图验证请用真实平台 + `WA_DontShowOnScreen`。
