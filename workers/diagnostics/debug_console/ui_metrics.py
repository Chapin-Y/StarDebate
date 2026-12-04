"""调试台 UI 尺寸常量 — 对齐像素级设计稿（1296×900）

设计稿来源：ui_states_app/index.html（22 个 state，每控件带精确坐标/尺寸）。
所有数值集中在此，避免散落在各 widget 里硬编码。

配色不在此模块：继续跟随当前主题（theme.json 键）。
"""

# ── 窗口 ──────────────────────────────────────────────────
WINDOW_W = 1296
WINDOW_H = 900
WINDOW_MIN_W = 1000
WINDOW_MIN_H = 700

# ── 各栏高度 ──────────────────────────────────────────────
TITLE_H = 44          # 设计稿 H44
TAB_H = 40            # 设计稿 T45 H40
TOOLBAR_H = 58        # 设计稿 T86 H58
COMMAND_H = 64        # 设计稿 T799 H64
STATUS_H = 36         # 设计稿 T864 H36

# ── 三栏宽度 ──────────────────────────────────────────────
LEFT_W = 250          # 设计稿 W250（19.3%）
RIGHT_W = 290         # 设计稿 W290（22.4%）
LEFT_MIN = 210
RIGHT_MIN = 240
DETAIL_COLLAPSED_W = 32

# ── 控件高度 ──────────────────────────────────────────────
TOOL_BTN_H = 34       # 设计稿 34px
LEVEL_SELECT_H = 30
SEARCH_H = 34
CMD_BTN_H = 36        # 设计稿 36px
CMD_INPUT_H = 36
TAB_BTN_H = 30        # 设计稿 tab H30

# ── 日志行 ────────────────────────────────────────────────
ROW_H = 28            # 设计稿 H28
TS_W = 142            # 时间戳列宽（Consolas 8，"[HH:MM:SS.mmm]" 实测 126px + 边距）
BADGE_W = 56          # 级别徽章列宽（徽章本身 44-48px）
BADGE_H = 18          # 设计稿徽章高 18px
LOG_HEADER_H = 36     # 设计稿 header 约 36px
