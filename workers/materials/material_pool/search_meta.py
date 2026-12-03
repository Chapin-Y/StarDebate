"""search_meta.py — 资料池搜索结果的数据加工（纯函数，不依赖 Qt）
=================================================================
供检索页与详情页共用的派生逻辑：

- classify_source / source_badge : 主来源分类（AI > 全文命中 > BM25）
- count_sources                  : 命中来源分布（三组相加 = 命中总数）
- normalize_bm25                 : BM25 分数组内归一化（仅用于评分条）
- filter_results / sort_results   : 前端筛选与排序
- build_suggestions              : 相关检索建议（本地启发式）
- extract_tags                   : 详情页相关标签
- build_stats                    : 「本次检索」统计口径
- highlight_html                 : 摘要命中词高亮（返回富文本）

所有函数只读入 item dict 并返回新值，不修改入参、不访问磁盘。
"""
from __future__ import annotations

import html
import re

# ── 来源分类 ──────────────────────────────────────────────

SOURCE_AI = "ai"
SOURCE_FULLTEXT = "fulltext"
SOURCE_BM25 = "bm25"

SOURCE_LABELS = {
    SOURCE_AI: "AI 语义",
    SOURCE_FULLTEXT: "全文命中",
    SOURCE_BM25: "关键词",
}

SORT_RELEVANCE = "relevance"
SORT_BM25 = "bm25"
SORT_MTIME = "mtime"

SORT_LABELS = {
    SORT_RELEVANCE: "按相关度",
    SORT_BM25: "按关键词得分",
    SORT_MTIME: "按修改时间",
}

# 分页每页条数（与 manager._page_size 保持一致）
PAGE_SIZE = 10

_STOPWORDS = {
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
    "没有", "看", "好", "自己", "这个", "那个", "我们", "你们", "他们",
}

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+.#-]*")
# 无 jieba 时的轻量切分：按虚词断开，避免 2-gram 噪声
_PARTICLE_SPLIT = re.compile(r"[的了是在和与就也都而并或把被对为以及其之]+")


def _normalize(text: str) -> str:
    """小写并去掉全部空白，用于判定「包含」。"""
    return re.sub(r"\s+", "", (text or "").lower())


def item_key(item: dict) -> str:
    return (item.get("rel_path") or item.get("file")
            or item.get("file_path") or "")


def _numeric(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# ── 查询词 ────────────────────────────────────────────────

def split_terms(query: str) -> list[str]:
    """把查询拆成词列表（中文优先走 jieba，失败退 2-gram）。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    tokens: list[str] = []
    try:
        import jieba
        for w in jieba.cut_for_search(q):
            w = w.strip()
            if len(w) >= 2:
                tokens.append(w)
    except ImportError:
        tokens.extend(_ASCII_WORD.findall(q))
        for run in _CJK_RUN.findall(q):
            tokens.extend(p for p in _PARTICLE_SPLIT.split(run) if len(p) >= 2)
    tokens = [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]
    return list(dict.fromkeys(tokens))


def highlight_terms(query: str) -> list[str]:
    """高亮用词表：分词结果 + 整串（保证短语也能定位）。"""
    terms = split_terms(query)
    whole = _normalize(query)
    if len(whole) >= 2 and whole not in terms:
        terms.append(whole)
    return terms


# ── 来源分类 ──────────────────────────────────────────────

def classify_source(item: dict, query: str) -> str:
    """按主来源归类：AI > 全文命中 > BM25（三组可相加）。"""
    ai = item.get("ai_score")
    if ai is not None and _numeric(ai) > 0:
        return SOURCE_AI
    if _is_fulltext_hit(item, query):
        return SOURCE_FULLTEXT
    return SOURCE_BM25


def _is_fulltext_hit(item: dict, query: str) -> bool:
    """标题或文件名包含完整查询串（忽略空白），或包含全部查询词。"""
    q = _normalize(query)
    if not q:
        return False
    title = _normalize(item.get("title", ""))
    fname = _normalize(item.get("file", ""))
    if q in title or q in fname:
        return True
    words = [w for w in split_terms(query) if len(w) >= 2]
    if len(words) >= 2 and all(w in title for w in words):
        return True
    return False


def source_badge(item: dict, query: str) -> str:
    """返回卡片右上角徽章文案（纯文字，不用 emoji 图标）。"""
    kind = classify_source(item, query)
    if kind == SOURCE_AI:
        return f"AI {_numeric(item.get('ai_score')):.2f}"
    if kind == SOURCE_FULLTEXT:
        return "全文命中"
    score = _numeric(item.get("score"))
    if score >= 10:
        return f"BM25 {score:.0f}"
    return f"BM25 {score:.2f}"


def count_sources(items: list[dict], query: str) -> dict:
    """命中来源分布：{ai, fulltext, bm25}，相加等于 len(items)。"""
    counts = {SOURCE_AI: 0, SOURCE_FULLTEXT: 0, SOURCE_BM25: 0}
    for item in items:
        counts[classify_source(item, query)] += 1
    return counts


# ── 评分归一化 ────────────────────────────────────────────

def normalize_bm25(items: list[dict]) -> dict:
    """按组内最高 BM25 归一化到 0-1，返回 {item_key: 0..1}。"""
    if not items:
        return {}
    top = max((_numeric(i.get("score")) for i in items), default=0.0)
    if top <= 0:
        return {item_key(i): 0.0 for i in items}
    return {item_key(i): min(1.0, _numeric(i.get("score")) / top)
            for i in items}


def hybrid_score(item: dict) -> float:
    """与 AISearcher._hybrid_score 同口径：BM25 × 0.4 + AI × 60。"""
    return _numeric(item.get("score")) * 0.4 + _numeric(item.get("ai_score")) * 60


# ── 筛选 / 排序 ───────────────────────────────────────────

def filter_results(items: list[dict], mode: str, query: str) -> list[dict]:
    """前端筛选：all / ai / keyword（keyword = 非 AI 主来源）。"""
    if mode == "ai":
        return [i for i in items if classify_source(i, query) == SOURCE_AI]
    if mode == "keyword":
        return [i for i in items if classify_source(i, query) != SOURCE_AI]
    return list(items)


def sort_results(items: list[dict], mode: str) -> list[dict]:
    """前端排序，返回新列表（不改变入参顺序）。"""
    rows = list(items)
    if mode == SORT_MTIME:
        rows.sort(key=lambda i: _numeric((i.get("meta") or {}).get("mtime")),
                  reverse=True)
    elif mode == SORT_BM25:
        rows.sort(key=lambda i: _numeric(i.get("score")), reverse=True)
    else:  # relevance
        rows.sort(key=lambda i: (hybrid_score(i), _numeric(i.get("score"))),
                  reverse=True)
    return rows


def paginate(items: list[dict], page: int, page_size: int = PAGE_SIZE) -> tuple[list[dict], int]:
    """返回 (当前页切片, 总页数)，page 从 0 开始。"""
    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(0, min(page, pages - 1))
    start = page * page_size
    return items[start:start + page_size], pages


# ── 相关检索建议 ──────────────────────────────────────────

# 文档类通用词：不能作为「相关检索」建议
_GENERIC_WORDS = {
    "资料", "资料稿", "资料库", "文档", "文件", "笔记", "总结", "摘要",
    "内容", "草稿", "版本", "完整版", "补充", "正文", "全文",
    "辩题", "稿件", "文章", "作为",
}
_LEADING_PARTICLES = "的了与和是在把被对为及其之以干从到"
# 片段里出现这些字（虚词/代词）时不可作为标签或建议
_REJECT_CHARS = set("的了是在和与就也都而并或把被对为以及其之我你他她它")
# 仅用于标签/建议的额外噪声词
_NOISE_WORDS = {"综合", "综合总结", "本次", "本文", "上述", "如下", "以下"}
_EDGE_PUNCT = "，。：；、·—-—（）()[]【】<>《》 \t\r\n"


def _clean_fragment(text: str, from_end: bool = False) -> str:
    """取查询词旁的连续字串，去掉标点与虚词后截到 6 字。"""
    s = (text or "").strip(_EDGE_PUNCT)
    if from_end:
        s = s[::-1]
    while s and s[0] in _LEADING_PARTICLES:
        s = s[1:]
    match = re.match(r"[\u4e00-\u9fffA-Za-z0-9]+", s)
    if not match:
        return ""
    frag = match.group(0)[:6]
    return frag[::-1] if from_end else frag


def _cut_at_terms(fragment: str, terms: list[str]) -> str:
    """片段里再出现查询词时，只保留词前那一段。"""
    for term in terms:
        idx = fragment.find(term)
        if idx == 0:
            return ""
        if idx > 0:
            return fragment[:idx]
    return fragment


def _adjacent_fragments(text: str, terms: list[str]) -> list[str]:
    """提取紧邻查询词前后的片段（比 n-gram 更接近「短语」）。"""
    text = text or ""
    out: list[str] = []
    for term in terms:
        start = 0
        while True:
            idx = text.find(term, start)
            if idx < 0:
                break
            after = _clean_fragment(text[idx + len(term):])
            before = _clean_fragment(text[:idx], from_end=True)
            out.extend([_cut_at_terms(after, terms), _cut_at_terms(before, terms)])
            start = idx + len(term)
    return [f for f in out
            if len(f) >= 2 and f not in _GENERIC_WORDS and f not in _STOPWORDS
            and not (set(f) & _REJECT_CHARS)]


def _overlaps_query(word: str, query: str) -> bool:
    chars = set(word)
    if not chars:
        return True
    return len(chars & set(query)) / len(chars) > 0.5


def build_suggestions(items: list[dict], query: str, limit: int = 4) -> list[str]:
    """从命中结果的标题/摘要里提取紧邻查询词的片段，拼成「查询 + 片段」。"""
    q = _normalize(query)
    terms = [t for t in split_terms(query) if len(t) >= 2]
    if not q or not items or not terms:
        return []

    scores: dict[str, float] = {}
    for item in items:
        for frag in _adjacent_fragments(item.get("title") or "", terms):
            scores[frag] = scores.get(frag, 0.0) + 3.0
        body = (item.get("ai_summary") or item.get("summary")
                or item.get("snippet") or "")
        for frag in _adjacent_fragments(body, terms):
            scores[frag] = scores.get(frag, 0.0) + 1.0

    ranked = sorted(
        ((w, s) for w, s in scores.items() if s >= 2.0),
        key=lambda kv: (-kv[1], -len(kv[0]), kv[0]),
    )
    picked: list[str] = []
    for word, _ in ranked:
        if word in q or _overlaps_query(word, q):
            continue
        if any(word in p or p in word for p in picked):
            continue
        picked.append(word)
        if len(picked) >= limit:
            break
    return [f"{query.strip()} {w}" for w in picked]


# ── 相关标签 ──────────────────────────────────────────────

def _body_tokens(text: str) -> list[str]:
    """正文分词（jieba 优先；无 jieba 时只取 ASCII 词，避免 2-gram 噪声）。"""
    text = text or ""
    tokens: list[str] = []
    try:
        import jieba
        tokens = [w.strip().lower() for w in jieba.cut(text)]
    except ImportError:
        tokens = _ASCII_WORD.findall(text.lower())
        # 无 jieba：按虚词切出 2-6 字的短语片段（比 2-gram 噪声低）
        for run in _CJK_RUN.findall(text):
            for part in _PARTICLE_SPLIT.split(run):
                if 2 <= len(part) <= 6:
                    tokens.append(part)
    return [t for t in tokens
            if len(t) >= 2 and t not in _STOPWORDS
            and t not in _NOISE_WORDS and not (set(t) & _REJECT_CHARS)]


def extract_tags(item: dict, query: str, limit: int = 6) -> list[str]:
    """查询词 + 条目内命中的短语/词，去重后返回不超过 limit 个标签。"""
    q = _normalize(query)
    tags = list(split_terms(query))
    terms = [t for t in split_terms(query) if len(t) >= 2]
    body = " ".join(str(item.get(k, "")) for k in
                    ("title", "summary", "snippet"))
    for mp in item.get("matched_paragraphs") or []:
        if isinstance(mp, dict):
            body += " " + str(mp.get("text", ""))

    freq: dict[str, int] = {}
    for word in _adjacent_fragments(body, terms) + _body_tokens(body):
        if word in _GENERIC_WORDS or word in _NOISE_WORDS:
            continue
        freq[word] = freq.get(word, 0) + 1

    for word, count in sorted(freq.items(), key=lambda kv: (-kv[1], -len(kv[0]))):
        if len(tags) >= limit:
            break
        # 2 字词仅保留重复出现的，避免 2-gram 噪声
        if len(word) < 3 and count < 2:
            continue
        if word in tags or _overlaps_query(word, q):
            continue
        if any(word in t or t in word for t in tags):
            continue
        tags.append(word)
    return tags[:limit]


# ── 统计口径 ──────────────────────────────────────────────

def render_sort_label(mode: str, ai_available: bool) -> str:
    """右栏「排序」一行：混合需要 AI 可用，否则退化为关键词。"""
    if mode == SORT_MTIME:
        return "修改时间"
    if mode == SORT_BM25:
        return "关键词(BM25)"
    return "混合(AI+BM25)" if ai_available else "关键词(BM25)"


def format_duration(ms) -> str:
    """毫秒 → 「0.42 s」；未知返回空串。"""
    if ms is None:
        return ""
    try:
        return f"{max(0.0, float(ms)) / 1000:.2f} s"
    except (TypeError, ValueError):
        return ""


def format_size(num) -> str:
    """字节数 → 人类可读（与详情页原实现同口径）。"""
    try:
        n = int(num)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n > 1048576:
        return f"{n / 1048576:.1f} MB"
    if n > 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


# ── 命中词高亮 ────────────────────────────────────────────

def _find_ranges(text: str, terms: list[str]) -> list[tuple[int, int]]:
    lowered = (text or "").lower()
    ranges: list[tuple[int, int]] = []
    for term in sorted({t for t in terms if t}, key=len, reverse=True):
        start = 0
        tl = term.lower()
        while True:
            idx = lowered.find(tl, start)
            if idx < 0:
                break
            ranges.append((idx, idx + len(term)))
            start = idx + len(term)
    ranges.sort()
    merged: list[tuple[int, int]] = []
    for a, b in ranges:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def highlight_html(text: str, terms: list[str], color: str) -> str:
    """转义并把命中词包成富文本 span（颜色由调用方注入主题色）。"""
    if not text:
        return ""
    ranges = _find_ranges(text, terms)
    if not ranges:
        return html.escape(text).replace("\n", "<br/>")
    out: list[str] = []
    last = 0
    for a, b in ranges:
        out.append(html.escape(text[last:a]))
        out.append(
            f'<span style="color:{color};font-weight:600;">'
            f"{html.escape(text[a:b])}</span>"
        )
        last = b
    out.append(html.escape(text[last:]))
    return "".join(out).replace("\n", "<br/>")
