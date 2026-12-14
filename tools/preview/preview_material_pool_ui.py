"""资料池检索页 / 详情页 双主题离屏预览（假数据，不读用户项目）。

用法:
    python -X utf8 tools/preview_material_pool_ui.py

输出:
    临时文件/material_pool_search_dark.png
    临时文件/material_pool_search_light.png
    临时文件/material_pool_detail_dark.png
    临时文件/material_pool_detail_light.png

说明:
    1. 只渲染 material_pool 两页，不启动主窗口、不访问网络；
    2. 主题色直接注入 theme_colors 缓存，不修改 config/config.json；
    3. QSS 由 style/qss_templates/*.qss 模板现场替换 @key@ 合成。
"""
import glob
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import QApplication, QWidget, QVBoxLayout

from components.theme import theme_colors
from workers.materials.material_pool import search_meta as sm

OUT_DIR = os.path.join(PROJECT_ROOT, "临时文件")
QUERY = "熬夜是现代人的药"
FULL_TEXT = (
    "熬夜是现代人的药，但不是治病的药，而是让人在高压生活中获得片刻自主的止痛片。\n\n"
    "本资料归纳了「熬夜是现代人的药」的核心论证：熬夜并非健康建议，而是当代人在"
    "白天被工作与通勤占满后，主动夺回可支配时间的一种补偿行为。\n\n"
    "关键论点：\n"
    "01 生理代价：长期熬夜影响注意力与代谢，资料建议区分「偶发熬夜」与「长期熬夜」。\n"
    "02 心理收益：夜晚提供无打扰的自主时间，缓解白天被安排的焦虑。\n"
    "03 论证边界：「药」有剂量与副作用，正方需同时承认健康风险。\n\n"
    "我们并不否认熬夜的代价，但正因为白天的时间不属于自己，夜晚才成为唯一可以自主支配的剂量。"
)


class _StubManager:
    """预览用空壳 manager：只接住页面会调用的回调。"""

    def back_to_welcome(self):
        pass

    def back_to_results(self):
        pass

    def prev_page(self):
        pass

    def next_page(self):
        pass

    def set_filter_mode(self, _mode):
        pass

    def set_sort_mode(self, _mode):
        pass

    def search_with_query(self, _query, sync_input=True):
        pass

    def on_card_activated(self, _item):
        pass

    def show_detail(self, _item):
        pass

    def focus_search_input(self):
        pass

    def _detail_copy(self):
        pass

    def _detail_export(self):
        pass

    def _detail_open_file(self):
        pass

    def _detail_to_stdb(self):
        pass


def _fake_items():
    base = {
        "file_type": ".docx",
        "source": "data_pool",
        "meta": {"size": 485, "mtime": 1764800000},
        "match_count": 2,
        "summary": "",
        "snippet": "",
        "ai_score": None,
    }
    rows = [
        dict(base, title="资料库 AI 综合总结", file="资料库 AI 综合总结.md",
             rel_path="资料库 AI 综合总结.md", file_type=".md", ai_score=0.97,
             meta={"size": 485, "mtime": 1764800000},
             ai_summary="综合 5 份资料，归纳熬夜作为「药」的三条论证路径：自由时间、情绪缓解与创造力。",
             ai_key_points=[
                 "生理代价：长期熬夜影响注意力与代谢，资料建议区分「偶发熬夜」与「长期熬夜」，避免绝对化。",
                 "心理收益：夜晚提供无打扰的自主时间，缓解白天被安排的焦虑，这是「药」的隐喻成立的主要依据。",
                 "论证边界：「药」有剂量与副作用，正方需同时承认健康风险，否则论点易被反方以「毒品」类比反击。",
             ],
             matched_paragraphs=[
                 {"text": "熬夜是现代人的药，但不是治病的药，而是让人在高压生活中获得片刻自主的止痛片。"},
                 {"text": "我们并不否认熬夜的代价，但正因为白天的时间不属于自己，夜晚才成为唯一可以自主支配的剂量。"},
             ]),
        dict(base, title="辩题：熬夜是现代人的药", file="辩题_熬夜是现代人的药.docx",
             rel_path="辩题_熬夜是现代人的药.docx", ai_score=0.95, score=6.4,
             ai_summary="正方立论：熬夜是当代人主动夺回时间的方式，是对白天被剥夺的补偿。",
             matched_paragraphs=[{"text": "谢谢主席，问候在场的各位。今天我方的立场是：熬夜是现代人的药。"}]),
        dict(base, title="资料稿：熬夜是当代人的药", file="资料稿_熬夜是当代人的药.docx",
             rel_path="资料稿_熬夜是当代人的药.docx", ai_score=0.80, score=4.8,
             ai_summary="从生理代价与心理收益两端展开，强调剂量、频率与个体差异。",
             matched_paragraphs=[{"text": "开篇问候与立场陈述，命中检索词中的「现代人」与「药」。"}]),
        dict(base, title="辩题：熬夜是现代人的药", file="辩题_熬夜是现代人的药_完整版.docx",
             rel_path="辩题_熬夜是现代人的药_完整版.docx", score=3.2),
        dict(base, title="谢谢主席，问候在场的各位。", file="开篇问候稿.docx",
             rel_path="开篇问候稿.docx", score=2.1),
        dict(base, title="资料稿：熬夜是当代人的药", file="资料稿_熬夜是当代人的药_补充.docx",
             rel_path="资料稿_熬夜是当代人的药_补充.docx", score=8.4),
    ]
    for i, r in enumerate(rows):
        r.setdefault("score", 3.0 + i)
        r["file_path"] = os.path.join(PROJECT_ROOT, "临时文件", r["file"])
        r["match_count"] = r.get("match_count", 1)
    return rows


def _build_view(items):
    sources = sm.count_sources(items, QUERY)
    page_items, pages = sm.paginate(items, 0, sm.PAGE_SIZE)
    return {
        "query": QUERY,
        "page_items": page_items,
        "visible_items": items,
        "total": len(items),
        "page": 0,
        "pages": pages,
        "pool_total": 21,
        "elapsed_ms": 421,
        "ai_available": True,
        "ai_state": "done",
        "ai_completed": 3,
        "ai_total": 3,
        "filter_mode": "all",
        "sort_mode": sm.SORT_RELEVANCE,
        "sources": sources,
        "suggestions": sm.build_suggestions(items, QUERY, limit=4)
        or [f"{QUERY} 心理补偿", f"{QUERY} 健康代价", f"{QUERY} 自由时间"],
        "empty_hint": "没有匹配的资料，试试更换关键词。",
    }


def _load_colors(theme_name: str) -> dict:
    path = os.path.join(PROJECT_ROOT, "style", "themes", theme_name, "theme.json")
    with open(path, "r", encoding="utf-8") as f:
        theme = json.load(f)
    colors = dict(theme_colors._FALLBACK_COLORS)
    colors.update(theme.get("colors", {}))
    return colors


def _apply_theme(app, colors: dict, theme_name: str):
    theme_colors._cache.update(
        {"loaded": True, "colors": colors, "theme_name": theme_name})
    parts = []
    for path in sorted(glob.glob(os.path.join(PROJECT_ROOT, "style", "qss_templates", "*.qss"))):
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        for key, value in colors.items():
            text = text.replace(f"@{key}@", value)
        parts.append(f"/* {os.path.basename(path)} */\n{text}")
    app.setStyleSheet("\n".join(parts))


def _load_fonts():
    font_dir = os.path.join(PROJECT_ROOT, "style", "font", "HarmonyOS_SansSC")
    for path in glob.glob(os.path.join(font_dir, "*.ttf")):
        QFontDatabase.addApplicationFont(path)


def _make_host(page: QWidget):
    host = QWidget()
    host.setObjectName("previewHost")
    host.resize(1560, 980)
    ly = QVBoxLayout(host)
    ly.setContentsMargins(0, 0, 0, 0)
    ly.addWidget(page)
    return host


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    app = QApplication(sys.argv)
    _load_fonts()

    from workers.materials.material_pool.search_page import SearchPage
    from workers.materials.material_pool.detail_page import DetailPage

    mgr = _StubManager()
    items = _fake_items()
    view = _build_view(items)

    for theme_name in ("notion_dark", "notion_light"):
        colors = _load_colors(theme_name)
        _apply_theme(app, colors, theme_name)

        search = SearchPage(mgr)
        search.setStyleSheet("QWidget#previewHost { background: transparent; }")
        search.render(view)
        host = _make_host(search)
        host.show()
        app.processEvents()
        out = os.path.join(OUT_DIR, f"material_pool_search_{theme_name.split('_')[-1]}.png")
        host.grab().save(out)
        print("[preview]", out, search.width(), search.height())
        host.close()

        detail = DetailPage()
        detail.populate(items[0], FULL_TEXT, manager=mgr, query=QUERY,
                        index=0, total=len(items), related=items[1:4],
                        nav_items=items)
        host2 = _make_host(detail)
        host2.show()
        app.processEvents()
        suffix = theme_name.split('_')[-1]
        out2 = os.path.join(OUT_DIR, f"material_pool_detail_{suffix}.png")
        host2.grab().save(out2)
        print("[preview]", out2, detail.width(), detail.height())

        detail._switch_tab("match")
        app.processEvents()
        out3 = os.path.join(OUT_DIR, f"material_pool_detail_match_{suffix}.png")
        host2.grab().save(out3)
        print("[preview]", out3)

        detail._locate_in_full(items[0]["matched_paragraphs"][0]["text"])
        app.processEvents()
        out4 = os.path.join(OUT_DIR, f"material_pool_detail_full_{suffix}.png")
        host2.grab().save(out4)
        print("[preview]", out4)
        host2.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
