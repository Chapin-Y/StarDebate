# 决策：业务面板右键菜单使用 qfluentwidgets.RoundMenu（跨层例外）

## 结论

`components/widgets/context_menu.py` 是**一代唯一允许在业务面板使用
`qfluentwidgets` 的地方**。除它之外，`qfluentwidgets` 仍只服务设置体系
（`workers/shell/settings/fluent/` 适配层），主窗口功能面板继续用
原生 PyQt5 + `StarButton` + `style/qss_templates/`。

## 理由与权衡

选它是因为 Qt 原生 `QMenu` 缺的能力太多，而这批能力恰好是本次需求的核心：

| 需求 | 原生 QMenu | RoundMenu |
|---|---|---|
| 键盘导航 / Esc / ↑↓ | 自带 | 自带 |
| 屏幕边界翻转 | 自带 | `adjustPosition` + 4 种动画管理器 |
| 右侧快捷键列 | 需自绘 | `ShortcutMenuItemDelegate` 自带右对齐 |
| 省略后看全文 | 需自绘 | `ItemViewToolTipDelegate` 自带 |
| 阴影 / 圆角 / 动画 | 需 `WA_TranslucentBackground` 手搓 | `setShadowEffect` + QSS 圆角 |

关键实测结论：**它并不是"不吃 QSS"**。`RoundMenu.__initWidgets()` 调
`FluentStyleSheet.MENU.apply(self)` 注入一份控件级 QSS，而
`styleSheetManager` 采用 `StyleSheetCompose([source, CustomStyleSheet(widget)])`，
我们的 `setStyleSheet` 是**叠加在后、同选择器后置生效**。所以底色
`#1E2025` / `#F7F7F5`、边框 `#343640` / `#E0E0E0`、8px 圆角都能精确对齐
`menu_spec.html`，不存在"只能深浅一致、色值不等"的妥协。

跨层的代价被限制在三点，且都可控：

1. **只影响一个文件**：`context_menu.py` 是唯一 import 点，业务面板按数据描述菜单，
   不直接 new RoundMenu；
2. **不污染物色体系**：所有颜色来自 `tc()`，没有第二套 token；
3. **主题链路零改动**：底座每次右键现建菜单、现取 `tc()`，不依赖
   `theme_bridge.apply_theme()`。这一点由 `tools/preview/preview_context_menu_ui.py`
   证伪式验证过——离屏脚本从未调用 `apply_theme`，深色主题下菜单依旧是深色。

## 约束

- **不做展开动画**：默认 `MenuAnimationType.NONE`。库的 `DROP_DOWN`（250ms）
  每帧调 `menu.setMask(QRegion(...))`，而 `setMask + FramelessWindowHint + 高 DPI`
  在本项目已有窗口被错误裁切的前科（`CrashPopup`）；`NONE` 分支不设 mask，
  窗口尺寸也不会被动画期间的重算干扰。右键菜单是高频交互，瞬显也更符合 Windows 习惯。
- **高度必须自算**：不依赖 `MenuActionListWidget.adjustSize()` 的 `+3` 魔数与
  `min(屏高-100, ...)` 截断，按 `Σitem.sizeHint().height() + viewportMargins
  + 2*frameWidth() + 2` 显式钉高；超出「屏高 − 60」时压到可用高并靠滚动范围到达。

## 被否方案

- **纯自绘 `Qt::Popup` + `QPushButton`**：与现有 Notion 风格最一致，但键盘导航、
  边界翻转、阴影、失焦关闭全部要手写，且 `paintEvent` 抛异常会静默退出进程
  （本项目有前科）。为一个 9 行菜单写几百行弹层，收益不成立。
- **`QMenu` + `QWidgetAction` 伪自绘**：同时背 QMenu 的样式怪癖与自绘复杂度，
  是最差的组合（`QWidgetAction` 的 hover 与 `::item:selected` 不同步是老问题）。
- **引入第三方菜单库**：PyQt5 生态没有专职右键菜单库；`qtawesome` 只补图标字体，
  `QDarkStyleSheet` / `qt-material` 是整站皮肤，会与 `@key@` 主题系统直接冲突。
- **把菜单样式搬进 `main.qss` 全局模板**：能让菜单"命中"，但仍是 Qt 原生菜单的
  外观上限，且会让 `main.qss` 继续膨胀、增加"哪份文件负责菜单"的分裂。
- **顺带把 `theme_bridge.apply_theme()` 接进 `apply_style()`**：原计划如此，
  实测不需要（见上文第 3 点），而它会**全量重刷所有 Fluent 控件**，
  把改动面从"一个菜单"扩大到"整套设置页"，风险与收益不成比例，故撤销。

## 适用与失效条件

- 适用：一代 `E:\StarDebate` 内所有**业务面板**的右键/下拉菜单。
- 新增业务面板菜单时，必须走 `MenuItem` 声明式清单，禁止裸 `QMenu(...)` 再配
  内联样式（那正是 `notes` / `ai_expand` / `material_pool` 三处技术债的来源，
  后续迁移时一并清掉）。
- 失效：若二代 `E:\StarDebate2`（PySide6 + fluentpy-qt）重做 UI 体系，
  或 qfluentwidgets 升级到不再提供 `RoundMenu` 的版本，本决策需重新评估。
  `qfluentwidgets/` 已被 `.gitignore` 排除，**禁止直接改库源码**做定制。
