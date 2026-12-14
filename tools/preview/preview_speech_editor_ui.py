# -*- coding: utf-8 -*-
"""稿纸流编辑器离屏预览 — 按 920×760 抓图，核对版式与设计稿是否 1:1。

用法：
    .venv\\Scripts\\python.exe -X utf8 tools/preview_speech_editor_ui.py

输出：临时文件/speech_editor_<theme>.png
不修改任何配置、不写项目数据；仅注入 theme_colors 缓存用于渲染。
"""

import glob
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtGui import QFontDatabase, QPixmap, QPainter  # noqa: E402
from PyQt5.QtWidgets import QApplication, QStackedWidget  # noqa: E402

from components.theme import theme_colors  # noqa: E402

OUT_DIR = os.path.join(PROJECT_ROOT, "临时文件")

SAMPLE = """# 开篇立论

主席、评委、各位观众，大家好。

今天我方的立场是：在公共政策讨论中，举证责任应当由主张者承担。

我们将从定义、争议与三个论点依次展开。

# 定义阐释

所谓举证责任，是指在争议中提出主张的一方，需为其主张提供充分依据。

我方认为，责任的分配应当遵循「谁主张、谁举证」的原则。

对方若无法完成举证，其推论便不能成立。

## 核心争议

举证责任的归属，是本案的第一个分水岭。

其次是因果链条是否完整，这一点对方始终没有正面回答。

# 我方论点一

第一，从制度成本看，由主张方举证可以显著降低社会整体核验成本。

第二，从激励结构看，举证责任倒置会诱发大量无成本主张。

# 结语

综上，我方坚持举证责任应由主张者承担。谢谢各位。
"""


def load_fonts():
    font_dir = os.path.join(PROJECT_ROOT, "style", "font", "HarmonyOS_SansSC")
    for path in glob.glob(os.path.join(font_dir, "*.ttf")):
        QFontDatabase.addApplicationFont(path)


def theme_colors_of(theme_name: str) -> dict:
    path = os.path.join(PROJECT_ROOT, "style", "themes", theme_name, "theme.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("colors", {})


def inject_theme(colors: dict, theme_name: str):
    theme_colors._cache.update(
        {"loaded": True, "colors": colors, "theme_name": theme_name}
    )


def render_qss(colors: dict) -> str:
    path = os.path.join(PROJECT_ROOT, "style", "qss_templates", "speech_editor.qss")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    for key, value in colors.items():
        content = content.replace(f"@{key}@", value)
    return content


def build_page(colors: dict, size=(920, 760)):
    from tests.harness.speech_record import FakeMainWindow
    from workers.authoring.speech_editor.speech_editor_manager import SpeechEditorManager

    mw = FakeMainWindow(debate_path=os.path.join(PROJECT_ROOT, "临时文件", "preview.json"))
    manager = SpeechEditorManager(mw, QStackedWidget())
    page = manager.build_ui()
    manager._editor.setPlainText(SAMPLE)
    manager._editor.refresh_outline()
    manager._editor.set_glossary_terms({
        "举证责任": "在争议中提出主张的一方需为其主张提供充分依据",
        "谁主张、谁举证": "责任分配原则",
    })
    manager._set_chip_state("unsaved")
    manager._on_outline_changed()
    page.setStyleSheet(render_qss(colors))
    page.setFixedSize(*size)
    page.show()
    return manager, page


# 920×760 = 设计稿画布；1320×1000 = 1440p 下真实中央区的近似尺寸
SIZES = [(920, 760), (1320, 1000)]


def main() -> int:
    app = QApplication(sys.argv)
    load_fonts()
    os.makedirs(OUT_DIR, exist_ok=True)
    for theme_name in ("notion_dark", "notion_light"):
        colors = theme_colors_of(theme_name)
        inject_theme(colors, theme_name)
        for size in SIZES:
            manager, page = build_page(colors, size)
            app.processEvents()
            for _ in range(3):
                app.processEvents()
            shot = page.grab()
            suffix = "" if size == SIZES[0] else f"_{size[0]}x{size[1]}"
            out = os.path.join(OUT_DIR, f"speech_editor_{theme_name}{suffix}.png")
            shot.save(out)
            editor = manager._editor
            vp = editor.viewport().width()
            print(
                f"[{theme_name} {size[0]}x{size[1]}] editor={editor.width()} "
                f"viewport={vp} "
                f"font={editor.font().family()} {editor.font().pointSizeF()}pt "
                f"sections={len(editor.outline().sections)} "
                f"chars={editor.total_chars()} -> {out}"
            )
            page.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
