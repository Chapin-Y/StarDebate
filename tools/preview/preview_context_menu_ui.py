"""右键菜单底座的双主题离屏预览（不启动主窗口、不改 config）。

用法:
    python -X utf8 tools/preview_context_menu_ui.py

输出:
    临时文件/context_menu_full_dark.png
    临时文件/context_menu_full_light.png
    临时文件/context_menu_long_dark.png
    临时文件/context_menu_long_light.png
    临时文件/context_menu_empty_dark.png
    临时文件/context_menu_empty_light.png

说明:
    1. 三种状态对齐 menu_spec.html：完整态 / 超长文本态 / 无目标态；
    2. 主题色直接注入 theme_colors 缓存，不修改 config/config.json；
    3. 只渲染菜单列表控件本体（阴影不参与离屏抓取），用于核对色值与列宽。
"""
import glob
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QFontDatabase, QMouseEvent, QPainter, QPixmap
from PyQt5.QtWidgets import QApplication

from components.theme import theme_colors

OUT_DIR = os.path.join(PROJECT_ROOT, "临时文件")

LONG_TERM = "大陆焦虑人群占比持续攀升并在一二线城市呈现年轻化趋势同时伴随睡眠障碍对消费决策产生显著影响"[:40]


def _load_fonts():
    font_dir = os.path.join(PROJECT_ROOT, "style", "font", "HarmonyOS_SansSC")
    for path in glob.glob(os.path.join(font_dir, "*.ttf")):
        QFontDatabase.addApplicationFont(path)


def _theme_colors(theme_name: str) -> dict:
    path = os.path.join(PROJECT_ROOT, "style", "themes", theme_name, "theme.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("colors", {})


def _inject_theme(colors: dict, theme_name: str):
    theme_colors._cache.update(
        {"loaded": True, "colors": colors, "theme_name": theme_name}
    )


def _items_full():
    from components.widgets.context_menu import MenuItem, sep

    return [
        MenuItem("剪切", icon="cut.svg", shortcut="Ctrl+X"),
        MenuItem("复制", icon="copy.svg", shortcut="Ctrl+C"),
        MenuItem("粘贴", icon="paste.svg", shortcut="Ctrl+V"),
        sep(),
        MenuItem("撤销", icon="undo.svg", shortcut="Ctrl+Z"),
        MenuItem("全选", icon="select_all.svg", shortcut="Ctrl+A"),
        sep(),
        MenuItem("绑定资料/便签（2 个来源）…", icon="link.svg"),
        MenuItem("删除索引", icon="trash.svg"),
        sep(),
        MenuItem("AI 扩写「大陆焦虑人群占比…」", icon="analysis.svg"),
        sep(),
        MenuItem("管理自定义索引（共 3 条）", icon="definition.svg"),
    ]


def _items_long():
    from components.widgets.context_menu import MenuItem

    items = _items_full()
    items[10] = MenuItem(f"AI 扩写「{LONG_TERM}」", icon="analysis.svg")
    return items


def _items_empty():
    from components.widgets.context_menu import MenuItem, sep

    return [
        MenuItem("粘贴", icon="paste.svg", shortcut="Ctrl+V"),
        sep(),
        MenuItem("撤销", icon="undo.svg", shortcut="Ctrl+Z", enabled=False),
        MenuItem("全选", icon="select_all.svg", shortcut="Ctrl+A"),
        sep(),
        MenuItem("管理自定义索引（共 3 条）", icon="definition.svg"),
    ]


STATES = [
    ("full", _items_full, 1),   # 第二行显示悬停态
    ("long", _items_long, 1),
    ("empty", _items_empty, 0),
]


def _simulate_hover(app, view, row: int) -> None:
    """真发一个 MouseMove 给 viewport。

    不要用 setCurrentRow 伪造成“悬停”：那样得到的是 State_Selected，
    而鼠标悬停在 Qt 里是 State_MouseOver —— 委托曾只认前者，截图一直比真机好看。
    """
    rect = view.visualItemRect(view.item(row))
    pos = QPointF(6, rect.center().y())
    event = QMouseEvent(
        QEvent.MouseMove, pos, Qt.NoButton, Qt.NoButton, Qt.NoModifier
    )
    QApplication.sendEvent(view.viewport(), event)
    app.processEvents()


def render(app, theme_name: str, state_name: str, factory, hover_row: int):
    from components.widgets.context_menu import build_menu

    menu = build_menu(None, factory())
    menu.show()
    app.processEvents()

    view = menu.view
    if hover_row:
        _simulate_hover(app, view, hover_row)

    print(
        f"[{theme_name}/{state_name}] view={view.width()}x{view.height()} "
        f"items={view.count()} menu={menu.width()}x{menu.height()}"
    )
    for row in range(view.count()):
        item = view.item(row)
        if item is not None and item.data(Qt.UserRole) is not None:
            print(f"    {row}: {item.text()!r}")

    view.setGraphicsEffect(None)  # 阴影不参与抓取，否则 grab 可能为空
    shot = view.grab()
    menu.close()

    pad = 26
    canvas = QPixmap(shot.width() + pad * 2, shot.height() + pad * 2)
    canvas.fill(Qt.black if theme_name == "notion_dark" else Qt.white)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawPixmap(pad, pad, shot)
    painter.end()

    os.makedirs(OUT_DIR, exist_ok=True)
    out = os.path.join(OUT_DIR, f"context_menu_{state_name}_{theme_name}.png")
    canvas.save(out)
    print(f"    -> {out}")


def main() -> int:
    app = QApplication(sys.argv)
    _load_fonts()

    for theme_name in ("notion_dark", "notion_light"):
        colors = _theme_colors(theme_name)
        # 每个主题都要重新注入：菜单每次构建时按当前 tc() 取色
        for state_name, factory, hover_row in STATES:
            _inject_theme(colors, theme_name)
            render(app, theme_name, state_name, factory, hover_row)

    return 0


if __name__ == "__main__":
    sys.exit(main())
