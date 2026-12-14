"""外观设置页主题预览卡片颜色回归检查。

背景：预览卡片曾出现「底部色条区被染成激活主题底色」的问题——该区域是最早唯一
没有显式设色的控件，继承了祖先 QSS。现在预览由 ThemePreview 单控件自绘，
本脚本用离屏渲染 + 像素采样，逐个主题断言每个区域的颜色都来自 theme.json。

用法：
    python tools/check_theme_cards.py               # 检查全部主题
    python tools/check_theme_cards.py notion_dark   # 只检查指定主题
    python tools/check_theme_cards.py --stress      # 叠加祖先继承污染的对抗模式
    python tools/check_theme_cards.py --save        # 顺便把卡片截图存到 docs/screenshots
    python tools/check_theme_cards.py --offscreen   # 无 GUI 环境（注意：该平台画不出文字）

默认使用真实平台渲染并设置 WA_DontShowOnScreen，窗口不会真的弹出；
offscreen 平台在本机 Qt 下 drawText 不出字形，只适合做纯色断言。
退出码 0 表示全部通过，1 表示有不一致。
"""

from __future__ import annotations

TOOL_META = {
    "cmd": "theme",
    "desc": "主题预览卡片颜色回归检查",
    "timeout": 180,
}

import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _load_theme(theme_id: str) -> dict:
    path = os.path.join(_ROOT, "style", "themes", theme_id, "theme.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _all_theme_ids() -> list[str]:
    themes_root = os.path.join(_ROOT, "style", "themes")
    return sorted(
        entry
        for entry in os.listdir(themes_root)
        if os.path.isfile(os.path.join(themes_root, entry, "theme.json"))
    )


# 采样点（卡片内坐标）；预览区原点 = (16, 12)
_EXPECTATIONS = (
    ("preview-base", (171, 112), "base"),      # 正文右侧空白，色带之上
    ("title-bar", (150, 22), "surface"),       # 标题栏右侧空白（避开标题文字）
    ("sidebar", (21, 62), "surface"),          # 侧栏空白（短横线画到 x=18）
    ("swatch-strip", (171, 114), "base"),      # 底部色条区右侧空白（历史 bug 位置）
    ("card-bottom", (97, 215), "base"),        # 卡片底部空白（选中态卡片底色）
)
_SWATCH_Y = 126                      # 色点中心 y
_SWATCH_X0 = 25                      # 首个色点中心 x，步距 9


def _check_theme(theme_id: str, app, stress: bool = False, save_path: str = "") -> list[str]:
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QVBoxLayout, QWidget

    from workers.shell.settings.pages.appearance_page import ThemeCard, ThemePreview

    data = _load_theme(theme_id)
    colors = data.get("colors", {})
    card = ThemeCard(theme_id, data, is_current=True)
    card.setAttribute(Qt.WA_DontShowOnScreen, True)

    if stress:
        # 反向验证：给祖先套上会被子控件继承的「无选择器」背景色。
        # 自绘前，卡片里未设色的容器会被染成洋红；自绘后必须完全免疫。
        host = QWidget()
        host.setAttribute(Qt.WA_DontShowOnScreen, True)
        host.setStyleSheet("QWidget { background-color: #FF00FF; color: #FF00FF; }")
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(card)
        host.show()
    else:
        host = None
        card.show()

    app.processEvents()
    image = card.grab().toImage()
    if save_path:
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        image.save(save_path, "PNG")
        print(f"[保存] {save_path}")

    failures = []

    def expect(label: str, point: tuple[int, int], expected_key: str):
        x, y = point
        actual = image.pixelColor(x, y).name().upper()
        expected = str(colors.get(expected_key, "")).upper()
        if actual != expected:
            failures.append(
                f"{theme_id:14s} {label:12s} 期望 {expected}({expected_key}) 实际 {actual} @{x},{y}"
            )

    for label, point, key in _EXPECTATIONS:
        expect(label, point, key)

    for index, (key, _fallback) in enumerate(ThemePreview.ACCENT_KEYS):
        x = _SWATCH_X0 + 9 * index
        expect(f"swatch-{index + 1}", (x, _SWATCH_Y), key)

    card.deleteLater()
    if host is not None:
        host.deleteLater()
    return failures


def main(argv: list[str]) -> int:
    if "--offscreen" in argv:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    from PyQt5.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(argv)

    stress = "--stress" in argv
    save_dir = os.path.join(_ROOT, "docs", "screenshots") if "--save" in argv else ""
    theme_ids = [a for a in argv[1:] if not a.startswith("--")] or _all_theme_ids()
    all_failures: list[str] = []
    for theme_id in theme_ids:
        if not os.path.isfile(os.path.join(_ROOT, "style", "themes", theme_id, "theme.json")):
            print(f"[跳过] 未知主题: {theme_id}")
            continue
        save_path = os.path.join(save_dir, f"theme_card_{theme_id}.png") if save_dir else ""
        all_failures.extend(_check_theme(theme_id, app, stress=stress, save_path=save_path))

    if all_failures:
        print(f"\n[FAIL] {len(all_failures)} 处颜色与 theme.json 不一致：")
        for line in all_failures:
            print("  " + line)
        return 1

    suffix = "（已叠加祖先继承污染的对抗模式）" if stress else ""
    print(f"[OK] {len(theme_ids)} 个主题的预览卡片颜色全部来自 theme.json{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
