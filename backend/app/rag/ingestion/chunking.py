"""Heading-aware Markdown chunking.

- Chunks never cross a level-1/2 heading, so each chunk belongs to one section.
- Tables are atomic; an oversized table is split by rows with its header repeated.
- Size-driven splits carry a short text overlap; tables are never used as overlap.
- SEC-style "PART II" / "ITEM 7." lines count as headings (filings rarely use real headings).
"""

import re
from dataclasses import dataclass, field

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_PSEUDO_HEADING = re.compile(r"^(PART\s+[IVX]+\b.*|ITEM\s+\d+[A-Z]?\..*)$", re.IGNORECASE)
_PAGE_ARTIFACT = re.compile(
    r"^(\d{1,4}|table of contents|« ?previous ?next ?»|page \d+( of \d+)?)$", re.I
)
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_FRONT_MATTER_TITLE = re.compile(r"^title:\s*[\"']?(.+?)[\"']?\s*$", re.MULTILINE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_MAX_SECTION_DEPTH = 3


@dataclass(frozen=True)
class TextChunk:
    section: str
    content: str


@dataclass
class _Block:
    text: str
    section: str
    is_table: bool = False


@dataclass
class _Builder:
    max_chars: int
    overlap_chars: int
    chunks: list[TextChunk] = field(default_factory=list)
    _blocks: list[_Block] = field(default_factory=list)

    @property
    def _size(self) -> int:
        return sum(len(b.text) + 2 for b in self._blocks)

    def add(self, block: _Block) -> None:
        if len(block.text) > self.max_chars:
            for piece in _split_oversized(block, self.max_chars):
                self.add(piece)
            return
        if self._blocks and self._size + len(block.text) > self.max_chars:
            overlap = self._overlap()
            self.flush()
            if sum(len(b.text) + 2 for b in overlap) + len(block.text) <= self.max_chars:
                self._blocks = overlap
        self._blocks.append(block)

    def flush(self) -> None:
        if self._blocks:
            content = "\n\n".join(b.text for b in self._blocks).strip()
            if content:
                self.chunks.append(TextChunk(section=self._blocks[-1].section, content=content))
        self._blocks = []

    def _overlap(self) -> list[_Block]:
        tail: list[_Block] = []
        size = 0
        for block in reversed(self._blocks):
            if block.is_table or size + len(block.text) > self.overlap_chars:
                break
            tail.insert(0, block)
            size += len(block.text)
        return tail


def split_front_matter(markdown: str) -> tuple[str | None, str]:
    """Remove YAML front matter (e.g. GitLab handbook pages); return (title, body)."""
    match = _FRONT_MATTER.match(markdown)
    if not match:
        return None, markdown
    title = _FRONT_MATTER_TITLE.search(match.group(1))
    return (title.group(1).strip() if title else None), markdown[match.end() :]


def chunk_markdown(markdown: str, *, max_chars: int, overlap_chars: int) -> list[TextChunk]:
    builder = _Builder(max_chars=max_chars, overlap_chars=overlap_chars)
    headings: list[tuple[int, str]] = []
    for raw in _raw_blocks(markdown):
        heading = _heading(raw)
        if heading is not None:
            level, text = heading
            if level <= 2:
                builder.flush()
            headings = [h for h in headings if h[0] < level] + [(level, text)]
            section = " > ".join(h[1] for h in headings[-_MAX_SECTION_DEPTH:])
            # The heading text starts the next chunk so the section is part of the content.
            builder.add(_Block(text=f"{'#' * level} {text}", section=section))
            continue
        if _PAGE_ARTIFACT.match(raw.strip()):
            continue
        section = " > ".join(h[1] for h in headings[-_MAX_SECTION_DEPTH:])
        builder.add(_Block(text=raw, section=section, is_table=raw.lstrip().startswith("|")))
    builder.flush()
    # Drop chunks that contain nothing but a heading line.
    return [c for c in builder.chunks if not _HEADING.match(c.content) or "\n" in c.content]


def _raw_blocks(markdown: str) -> list[str]:
    """Paragraph-level blocks; table rows and fenced code stay together."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    in_table = False
    for line in markdown.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            current.append(line)
            continue
        if in_fence:
            current.append(line)
            continue
        is_table_row = stripped.startswith("|")
        if in_table and not is_table_row:
            blocks.append("\n".join(current))
            current = []
        in_table = is_table_row
        if not stripped:
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        if _HEADING.match(stripped) and current:
            blocks.append("\n".join(current))
            current = []
        if is_table_row and current and not current[-1].strip().startswith("|"):
            blocks.append("\n".join(current))
            current = []
        current.append(line)
        if _HEADING.match(stripped):
            blocks.append("\n".join(current))
            current = []
    if current:
        blocks.append("\n".join(current))
    return [b.strip("\n") for b in blocks if b.strip()]


def _heading(block: str) -> tuple[int, str] | None:
    if "\n" in block:
        return None
    match = _HEADING.match(block.strip())
    if match:
        return len(match.group(1)), match.group(2).strip()
    text = block.strip()
    if len(text) <= 120 and _PSEUDO_HEADING.match(text):
        return 2, text
    return None


def _table_header(lines: list[str]) -> list[str]:
    """Header row plus the |---| separator when present."""
    if len(lines) > 2 and set(lines[1].replace("|", "").strip()) <= {"-", " ", ":"}:
        return lines[:2]
    return lines[:1]


def _split_oversized(block: _Block, max_chars: int) -> list[_Block]:
    if block.is_table:
        lines = block.text.split("\n")
        header = _table_header(lines)
        pieces: list[_Block] = []
        rows: list[str] = []
        budget = max_chars - sum(len(h) + 1 for h in header)
        for row in lines[len(header) :]:
            if rows and sum(len(r) + 1 for r in rows) + len(row) > budget:
                pieces.append(_Block("\n".join(header + rows), block.section, is_table=True))
                rows = []
            rows.append(row[: max(budget, 1)])
        if rows:
            pieces.append(_Block("\n".join(header + rows), block.section, is_table=True))
        return pieces
    pieces = []
    current = ""
    for sentence in _SENTENCE_END.split(block.text):
        while len(sentence) > max_chars:
            pieces.append(_Block(sentence[:max_chars], block.section))
            sentence = sentence[max_chars:]
        if current and len(current) + len(sentence) + 1 > max_chars:
            pieces.append(_Block(current, block.section))
            current = ""
        current = f"{current} {sentence}".strip()
    if current:
        pieces.append(_Block(current, block.section))
    return pieces
