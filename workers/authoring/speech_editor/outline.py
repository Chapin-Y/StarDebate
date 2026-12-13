# -*- coding: utf-8 -*-
"""一辩稿大纲解析器 —— 正文即真相，段落由标题行派生（纯逻辑，不依赖 Qt）

设计契约（v6.9.0-beta.x 起成立）：

1. **正文是唯一真相**：``content`` 里以 ``# `` / ``## `` 开头的行是节标题行，
   段落边界、编号、字数、口播时长全部由它实时解析，不再落盘 ``paragraphs``。
2. **id 取中文标题名**：``# 开篇立论`` → id ``开篇立论``；同名自动追加 ``-2``、``-3``。
   该 id 是 AI 工具调用与段落级 [DIFF] 的唯一引用键。
3. **出口净化**：导出 / 复制 / AI 投喂一律走 ``strip_heading_marks()``，
   不让 ``#`` 出现在稿纸与模型上下文里。
4. **无标题即旧稿**：整篇没有标题行时 ``has_headings`` 为 False，调用方据此
   显示「一键套用结构树 / 按空行分段」提示条，绝不静默改写用户文档。
"""

import re

# 标题行：# / ## 后必须跟空白，再跟非空标题文本
HEADING_RE = re.compile(r"^(#{1,2})[ \t]+(\S.*?)[ \t]*$")

# 默认口播语速（字/分钟），可在设置页调整
DEFAULT_CHARS_PER_MINUTE = 250

# id 规范化时剥掉的字符：空白 + 常见中英文标点
_ID_STRIP_RE = re.compile(r"[\s#*`~\-—–·:：,，。.、;；!！?？\"'“”‘’()（）\[\]【】<>《》/\\|]+")


def _normalize_id(name: str) -> str:
    """把标题文本规范成可引用的 id（保留中文，剥标点与空白）。"""
    cleaned = _ID_STRIP_RE.sub("", name or "")
    return cleaned or "未命名"


def count_chars(text: str) -> int:
    """正文字数：剥离全部空白后计数（与「字数统计」口径一致）。"""
    if not text:
        return 0
    return len(re.sub(r"\s+", "", text))


def format_duration(chars: int, chars_per_minute: int = DEFAULT_CHARS_PER_MINUTE) -> str:
    """把字数换算成口播时长，返回 ``m:ss``。"""
    cpm = chars_per_minute if chars_per_minute and chars_per_minute > 0 else DEFAULT_CHARS_PER_MINUTE
    seconds = int(round((chars or 0) * 60.0 / cpm))
    return f"{seconds // 60}:{seconds % 60:02d}"


class OutlineSection:
    """一个节标题及其正文范围（字符偏移以 ``content`` 为基准）。"""

    __slots__ = (
        "id", "name", "level", "number", "raw_line", "line_index",
        "char_start", "body_start", "char_end", "body",
    )

    def __init__(self, *, name, level, raw_line, line_index, char_start, body_start):
        self.name = name
        self.level = level
        self.raw_line = raw_line
        self.line_index = line_index
        self.char_start = char_start
        self.body_start = body_start
        self.char_end = body_start
        self.body = ""
        self.number = ""
        self.id = _normalize_id(name)

    # ── 派生量 ──
    @property
    def char_count(self) -> int:
        return count_chars(self.body)

    def duration(self, chars_per_minute: int = DEFAULT_CHARS_PER_MINUTE) -> str:
        return format_duration(self.char_count, chars_per_minute)

    @property
    def title_text(self) -> str:
        """不含 ``#`` 的标题文字（出口净化用）。"""
        return self.name

    def body_texts(self) -> list:
        """正文按空行切分为子段落，供 AI 投喂与旧插件契约使用。"""
        if not self.body.strip():
            return []
        parts = re.split(r"\n\s*\n", self.body.strip())
        return [p.strip() for p in parts if p.strip()]

    def to_paragraph(self) -> dict:
        """兼容旧 ``paragraphs`` 形状（id / slug / node_name / texts）。"""
        return {
            "id": self.id,
            "slug": self.id,
            "node_name": self.name,
            "texts": self.body_texts(),
            "level": self.level,
            "char_count": self.char_count,
        }

    def __repr__(self):  # pragma: no cover - 调试用
        return f"<Section {self.number} {self.id} L{self.level} {self.char_count}字>"


class Outline:
    """一篇一辩稿的解析结果。"""

    __slots__ = ("sections", "preamble", "has_headings", "untitled_blocks")

    def __init__(self, sections, preamble, untitled_blocks):
        self.sections = sections
        self.preamble = preamble
        self.has_headings = bool(sections)
        self.untitled_blocks = untitled_blocks

    @property
    def total_chars(self) -> int:
        total = count_chars(self.preamble)
        return total + sum(s.char_count for s in self.sections)

    def duration(self, chars_per_minute: int = DEFAULT_CHARS_PER_MINUTE) -> str:
        return format_duration(self.total_chars, chars_per_minute)

    def ids(self) -> list:
        return [s.id for s in self.sections]

    def find(self, section_id: str):
        for s in self.sections:
            if s.id == section_id:
                return s
        return None

    def section_at(self, position: int):
        """返回包含该字符位置的节（位置在首个标题行之前时返回 None）。"""
        hit = None
        for s in self.sections:
            if s.char_start <= position < s.char_end:
                return s
            if position >= s.char_end:
                hit = s
        return hit


def _split_lines_with_offsets(text: str):
    """按 ``\\n`` 切行，同时给出每行的起始偏移（不使用 str.splitlines 以免吞 \\r）。"""
    offset = 0
    for line in text.split("\n"):
        yield offset, line
        offset += len(line) + 1


def parse_outline(text: str) -> Outline:
    """解析正文得到大纲；无标题行时 ``has_headings`` 为 False。"""
    text = text or ""
    sections = []
    first_heading_start = None

    for offset, line in _split_lines_with_offsets(text):
        match = HEADING_RE.match(line)
        if not match:
            continue
        if first_heading_start is None:
            first_heading_start = offset
        level = len(match.group(1))
        name = match.group(2).strip()
        sections.append(
            OutlineSection(
                name=name,
                level=level,
                raw_line=line,
                line_index=offset,
                char_start=offset,
                body_start=offset + len(line) + 1,
            )
        )

    # 合并重复 id
    used = {}
    for section in sections:
        base = section.id
        if base in used:
            used[base] += 1
            section.id = f"{base}-{used[base]}"
        else:
            used[base] = 1

    # 计算正文范围与一级/二级编号
    top_no = 0
    sub_no = 0
    for idx, section in enumerate(sections):
        if idx + 1 < len(sections):
            section.char_end = sections[idx + 1].char_start
        else:
            section.char_end = len(text)
        section.body = text[section.body_start:section.char_end]

        if section.level == 1:
            top_no += 1
            sub_no = 0
            section.number = f"{top_no:02d}"
        else:
            sub_no += 1
            section.number = f"{top_no:02d}.{sub_no}" if top_no else f"{sub_no:02d}"

    # 无标题行时 preamble 就是全文，供「按空行分段」回退使用
    preamble = text[:first_heading_start] if first_heading_start is not None else text
    untitled = 0 if sections else len([b for b in re.split(r"\n\s*\n", text) if b.strip()])
    return Outline(sections, preamble, untitled)


def strip_heading_marks(text: str) -> str:
    """把标题行还原成裸标题文字，用于导出 / 复制 / AI 投喂。"""
    if not text:
        return ""
    out = []
    for line in text.split("\n"):
        match = HEADING_RE.match(line)
        out.append(match.group(2).strip() if match else line)
    return "\n".join(out)


def _blank_line_paragraphs(text: str) -> list:
    """无标题行时的段落：按空行分块，id 保持旧契约 para_1..（插件依赖）。"""
    paragraphs = []
    for idx, block in enumerate(re.split(r"\n\s*\n", (text or "").strip()), 1):
        block = block.strip()
        if not block:
            continue
        parts = [p.strip() for p in re.split(r"\n\s*\n", block) if p.strip()]
        paragraphs.append({
            "id": f"para_{idx}",
            "slug": f"para_{idx}",
            "node_name": f"段落{idx}",
            "texts": parts or [block],
            "level": 0,
            "char_count": count_chars(block),
        })
    return paragraphs


def outline_paragraphs(outline: Outline) -> list:
    """把大纲转换成旧插件契约的 ``paragraphs`` 形状。

    无标题行时退回「按空行分段 + para_N」，保证旧插件与旧测试仍然成立。
    """
    if not outline.has_headings:
        return _blank_line_paragraphs(outline.preamble)

    paragraphs = []
    if outline.preamble.strip():
        paragraphs.append({
            "id": "前言",
            "slug": "前言",
            "node_name": "前言",
            "texts": [p.strip() for p in re.split(r"\n\s*\n", outline.preamble.strip()) if p.strip()],
            "level": 0,
            "char_count": count_chars(outline.preamble),
        })
    paragraphs.extend(s.to_paragraph() for s in outline.sections)
    return paragraphs


def build_outline_context(
    outline: Outline,
    chars_per_minute: int = DEFAULT_CHARS_PER_MINUTE,
    current_id: str = "",
) -> str:
    """生成 AI 常驻上下文：只给大纲，不给正文。

    典型输出（6 节约 250 字，替代原来 2000+ 字的整篇投喂）::

        ## 一辩稿大纲（共 6 节，总计 1684 字，约 6:44）
        - [开篇立论] 开篇立论 · 312 字 · 约 1:15
        - [定义阐释] 定义阐释 · 286 字 · 约 1:08
        ...
        （正文按需读取：read_speech_paragraph(id)）
    """
    if not outline or not outline.sections:
        return "（当前一辩稿尚未结构化：正文没有 `# 标题` 行，只能按整篇处理）"

    lines = [
        f"## 一辩稿大纲（共 {len(outline.sections)} 节，"
        f"总计 {outline.total_chars} 字，约 {outline.duration(chars_per_minute)}）"
    ]
    for section in outline.sections:
        mark = " ←当前" if section.id == current_id else ""
        lines.append(
            f"- [{section.id}] {section.name} · {section.char_count} 字 · "
            f"约 {section.duration(chars_per_minute)}{mark}"
        )
    lines.append("（正文按需读取：read_speech_paragraph(id)，不要假设全文已在上下文里）")
    return "\n".join(lines)


def style_context_text(text: str, chars_per_minute: int = DEFAULT_CHARS_PER_MINUTE) -> str:
    """把编辑器正文转成「无 # 标记」的出口文本。"""
    return strip_heading_marks(text)


def insert_titles_by_names(text: str, names: list) -> str:
    """旧稿迁移：按章节名等分正文并插入标题行（可 Ctrl+Z 撤销）。

    这是**显式落文本**的启发式：用户在编辑器里看到结果后自己微调，
    而不是像旧实现那样每次保存都静默重算。
    """
    body = (text or "").strip()
    cleaned = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not body or not cleaned:
        return text

    if len(cleaned) == 1:
        return f"# {cleaned[0]}\n\n{body}"

    chunk = max(1, len(body) // len(cleaned))
    blocks = []
    cursor = 0
    for idx, name in enumerate(cleaned):
        if idx == len(cleaned) - 1:
            segment = body[cursor:]
        else:
            end = cursor + chunk
            # 尽量在换行处断开，避免把句子劈成两半
            newline = body.find("\n", end)
            if 0 <= newline <= end + 60:
                end = newline + 1
            segment = body[cursor:end]
            cursor = end
        blocks.append(f"# {name}\n\n{segment.strip()}")
    return "\n\n".join(blocks)


def insert_titles_by_blank_lines(text: str) -> str:
    """旧稿迁移：把每个空行分隔的正文块前面补一行 ``# 段落N``。"""
    raw = text or ""
    if not raw.strip():
        return raw
    blocks = [b for b in re.split(r"\n\s*\n", raw.strip()) if b.strip()]
    titled = [f"# 段落{idx}\n\n{block.strip()}" for idx, block in enumerate(blocks, 1)]
    return "\n\n".join(titled)


def _peer_groups(outline: Outline) -> dict:
    """把同级同父的节归组，组内才允许整节移动（跨父级交换会破坏层级）。"""
    groups = {}
    parent_id = ""
    for section in outline.sections:
        if section.level == 1:
            groups.setdefault((1, ""), []).append(section)
            parent_id = section.id
        else:
            groups.setdefault((2, parent_id), []).append(section)
    return groups


def move_section(text: str, section_id: str, delta: int) -> tuple:
    """整节上移/下移（``delta`` ±1），返回 ``(新正文, 光标应落到的偏移)``。

    只在同父同级的相邻节之间交换；到边界时原样返回，光标落回本节标题行。
    """
    outline = parse_outline(text)
    section = outline.find(section_id)
    if section is None:
        return text, 0

    group_key = None
    for key, members in _peer_groups(outline).items():
        if section in members:
            group_key = key
            break
    if group_key is None:
        return text, section.char_start

    peers = _peer_groups(outline)[group_key]
    index = peers.index(section)
    target_index = index + (1 if delta > 0 else -1)
    if target_index < 0 or target_index >= len(peers):
        return text, section.char_start

    blocks = [text[s.char_start:s.char_end].strip("\n") for s in outline.sections]
    order = list(range(len(outline.sections)))
    i = outline.sections.index(section)
    j = outline.sections.index(peers[target_index])
    order[i], order[j] = order[j], order[i]

    preamble = text[:outline.sections[0].char_start].strip("\n")
    parts = [blocks[k] for k in order]
    new_text = (preamble + "\n\n" if preamble else "") + "\n\n".join(parts)

    # 计算移动后本节标题行的偏移
    cursor = len(preamble) + 2 if preamble else 0
    moved_start = cursor
    for k in order:
        blocks_len = len(blocks[k])
        if k == i:
            moved_start = cursor
            break
        cursor += blocks_len + 2
    return new_text, moved_start
