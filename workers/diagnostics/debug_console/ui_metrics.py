"""调试台 UI 尺寸常量 — 对齐 UI 改版设计稿（1296×900）

设计稿来源：StarDebate-Debug-Console-Prototype.html（7 个状态 + 规范区）。
所有数值集中在此，避免散落在各 widget 里硬编码。

配色不在此模块：继续跟随当前主题（theme.json 键）。
注意：标题栏沿用共享组件 TitleBar，实际高度固定 42px（设计稿 44px 为示意）。
"""

# ── 窗口 ──────────────────────────────────────────────────
WINDOW_W = 1296
WINDOW_H = 900
WINDOW_MIN_W = 1000
WINDOW_MIN_H = 700
COMPACT_BREAKPOINT = 1200   # 窄于该宽度进入紧凑模式

# ── 各栏高度 ──────────────────────────────────────────────
TITLE_H = 42          # 共享 TitleBar 实际高度
TOOLBAR_H = 56        # 主工具栏（视图切换 + 搜索 + 级别 + 清空/暂停/自动滚动/导出/配置）
TOOLBAR_H_COMPACT = 52
COMMAND_H = 76        # 命令坞
COMMAND_H_COMPACT = 72
STATUS_H = 32         # 状态栏
PANE_HEAD_H = 50      # 各视图标题行

# ── 详情抽屉 ──────────────────────────────────────────────
DRAWER_W = 360
DRAWER_W_COMPACT = 330
DRAWER_COLLAPSED_W = 44
DETAIL_COLLAPSED_W = DRAWER_COLLAPSED_W   # 兼容旧名

# ── 工具栏控件 ────────────────────────────────────────────
TOOL_BTN_H = 34
NAV_BTN_H = 36
LEVEL_SELECT_H = 30
SEARCH_H = 36
SEARCH_W = 248
SEARCH_W_COMPACT = 190
ICON_BTN_W = 36

# ── 命令坞 ────────────────────────────────────────────────
CMD_BTN_H = 48
CMD_INPUT_H = 48
HISTORY_BTN_W = 96
HISTORY_BTN_W_COMPACT = 88
EXECUTE_BTN_W = 112
EXECUTE_BTN_W_COMPACT = 104

# ── 日志行 ────────────────────────────────────────────────
ROW_H = 40
TS_W = 150            # 时间戳列宽
LEVEL_COL_W = 88      # 级别列宽（徽章 66 居中偏左）
BADGE_W = 66          # 级别徽章宽
BADGE_H = 22          # 级别徽章高
COL_GAP = 12          # 列间距
LOG_PAD_X = 16        # 日志行左右内边距
LOG_HEADER_H = 34     # 列头高
LOG_FOOT_H = 34       # 日志页脚高
