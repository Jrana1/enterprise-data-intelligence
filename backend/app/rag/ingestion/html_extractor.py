"""Convert untrusted HTML into clean Markdown for chunking.

Keeps the structure retrieval needs (headings, lists, tables) and drops everything that would
pollute embeddings: scripts/styles, site navigation, hidden elements and the inline-XBRL header
that SEC filings embed. The HTML is only parsed; nothing in it is executed or fetched.
"""

import re
import unicodedata
import warnings

from bs4 import BeautifulSoup, Comment, Tag, XMLParsedAsHTMLWarning
from bs4.element import NavigableString
from pydantic import BaseModel, ConfigDict

MAX_HTML_BYTES = 20 * 1024 * 1024
MAX_SPAN = 50

_DROP_TAGS = [
    "head", "script", "style", "noscript", "template", "iframe", "object", "embed", "svg",
    "canvas", "form", "button", "input", "select", "textarea", "nav", "header", "footer",
    "aside", "ix:header",
]  # fmt: skip
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "body", "blockquote", "pre", "dl", "dt", "dd",
    "figure", "figcaption", "address", "center", "caption", "li", "tr", "td", "th", "html",
}  # fmt: skip
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_HTML_SNIFF = re.compile(rb"<(?:!doctype\s+html|html|body|div|p|h[1-6]|table)\b", re.IGNORECASE)
_LEADING_SYMBOLS = {"$", "€", "£", "¥"}
_TRAILING_SYMBOLS = {")", "%", ")%", "%)"}
_SYMBOLS = _LEADING_SYMBOLS | _TRAILING_SYMBOLS
_NUMERIC = re.compile(r"^[$€£¥(]*[-\u2013\u2014]?[\d.,]*\d[\d.,]*[)%]*$|^[-\u2013\u2014]+$")
_HEADER_ROWS = 3


class HtmlExtractionError(ValueError):
    """The input is not acceptable HTML."""


class ExtractedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str | None
    markdown: str
    table_count: int


def looks_like_html(data: bytes) -> bool:
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<") and _HTML_SNIFF.search(head) is not None


def extract_html(data: bytes, *, max_bytes: int = MAX_HTML_BYTES) -> ExtractedDocument:
    if len(data) > max_bytes:
        raise HtmlExtractionError(f"HTML document exceeds {max_bytes} bytes")
    if not looks_like_html(data):
        raise HtmlExtractionError("content is not HTML")

    with warnings.catch_warnings():
        # SEC inline-XBRL filings are XHTML; the lenient HTML parser is intended for them.
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(data, "lxml")
    title = _clean(soup.title.get_text(" ")) if soup.title else None

    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup.find_all(_DROP_TAGS):
        if not tag.decomposed:
            tag.decompose()
    for tag in soup.find_all(_is_hidden):
        if not tag.decomposed:
            tag.decompose()

    root = soup.find("main") or soup.find(role="main") or soup.body or soup
    renderer = _MarkdownRenderer()
    if isinstance(root, Tag):
        renderer.visit(root)
    renderer.flush()

    blocks = renderer.blocks
    if title and not any(block.startswith("# ") for block in blocks):
        blocks.insert(0, f"# {title}")
    markdown = unicodedata.normalize("NFC", "\n\n".join(blocks)).strip() + "\n"
    return ExtractedDocument(
        title=title or None, markdown=markdown, table_count=renderer.table_count
    )


def html_table_to_markdown(table_html: str) -> str:
    """Render one HTML <table> (e.g. from Document Intelligence output) as Markdown."""
    soup = BeautifulSoup(table_html, "lxml")
    table = soup.find("table")
    if not isinstance(table, Tag):
        return _clean(soup.get_text(" "))
    renderer = _MarkdownRenderer()
    renderer.render_table(table)
    return "\n\n".join(renderer.blocks)


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden") or tag.get("aria-hidden") == "true":
        return True
    style = tag.get("style")
    return isinstance(style, str) and _HIDDEN_STYLE.search(style) is not None


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text.replace("\u200b", ""))
    return re.sub(r" ([,;:])(?= |$)", r"\1", text).strip()


def _cell_text(cell: Tag) -> str:
    text = _clean(cell.get_text(" "))
    text = re.sub(r"\(\s+(?=[\d$€£¥.])", "(", text)
    text = re.sub(r"(?<=[\d%])\s+\)", ")", text)
    return text.replace("|", "\\|")


class _MarkdownRenderer:
    def __init__(self) -> None:
        self.blocks: list[str] = []
        self.table_count = 0
        self._inline: list[str] = []
        self._list_depth = 0

    def flush(self) -> None:
        text = _clean("".join(self._inline))
        self._inline = []
        if not text:
            return
        if self._list_depth:
            self.blocks.append(f"{'  ' * (self._list_depth - 1)}- {text}")
        else:
            self.blocks.append(text)

    def visit(self, node: Tag) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                self._inline.append(str(child))
            elif isinstance(child, Tag):
                self._visit_tag(child)

    def _visit_tag(self, tag: Tag) -> None:
        name = tag.name
        if name in _HEADINGS:
            self.flush()
            text = _clean(tag.get_text(" "))
            if text:
                self.blocks.append(f"{'#' * _HEADINGS[name]} {text}")
        elif name == "table":
            self.flush()
            self.render_table(tag)
        elif name in {"ul", "ol"}:
            self.flush()
            self._list_depth += 1
            self.visit(tag)
            self.flush()
            self._list_depth -= 1
        elif name in {"br", "hr"}:
            self.flush()
        elif name in _BLOCK_TAGS:
            self.flush()
            self.visit(tag)
            self.flush()
        else:
            self.visit(tag)

    def render_table(self, table: Tag) -> None:
        rows = _table_grid(table)
        if not rows:
            return
        if len(rows) == 1 or len(rows[0]) == 1:
            # Layout table (one row or one column): keep the text, not the grid.
            self.blocks.extend(" ".join(cell for cell in row if cell) for row in rows)
            return
        width = len(rows[0])
        lines = [
            "| " + " | ".join(rows[0]) + " |",
            "|" + " --- |" * width,
            *("| " + " | ".join(row) + " |" for row in rows[1:]),
        ]
        self.blocks.append("\n".join(lines))
        self.table_count += 1


def _table_grid(table: Tag) -> list[list[str]]:
    grid: list[list[str]] = []
    # column index -> remaining rows still covered by a cell with rowspan > 1
    carried: dict[int, int] = {}
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        row: list[str] = []
        for cell in tr.find_all(["td", "th"], recursive=False):
            _fill_carried(row, carried)
            text = _cell_text(cell)
            # Numbers spanning a "$" cell belong in the last column, labels in the first.
            texts = [""] * _span(cell, "colspan")
            texts[-1 if _NUMERIC.match(text) else 0] = text
            rowspan = _span(cell, "rowspan")
            for value in texts:
                if rowspan > 1:
                    carried[len(row)] = rowspan - 1
                row.append(value)
        _fill_carried(row, carried)
        grid.append(row)
    grid = [row for row in grid if any(row)]
    if not grid:
        return []
    width = max(len(row) for row in grid)
    grid = [row + [""] * (width - len(row)) for row in grid]
    columns = _merge_symbol_columns(
        _drop_empty_columns([list(col) for col in zip(*grid, strict=True)])
    )
    return [list(row) for row in zip(*columns, strict=True)] if columns else []


def _fill_carried(row: list[str], carried: dict[int, int]) -> None:
    while carried.get(len(row), 0) > 0:
        carried[len(row)] -= 1
        row.append("")


def _span(cell: Tag, attribute: str) -> int:
    raw = cell.get(attribute)
    try:
        value = int(raw) if isinstance(raw, str) else 1
    except ValueError:
        return 1
    return min(max(value, 1), MAX_SPAN)


def _drop_empty_columns(columns: list[list[str]]) -> list[list[str]]:
    return [col for col in columns if any(col)]


def _can_merge(left: list[str], right: list[str]) -> bool:
    """Glue a lone '$' / ')' / '%' cell to its number, or a spanning header to its values."""
    if _is_header_over_numbers(left, right) or _is_header_over_numbers(right, left):
        return True
    if not (_LEADING_SYMBOLS & set(left) or _TRAILING_SYMBOLS & set(right)):
        return False
    for a, b in zip(left, right, strict=True):
        if not a or not b:
            continue
        symbol_pair = (a in _LEADING_SYMBOLS and b not in _SYMBOLS) or b in _TRAILING_SYMBOLS
        if not symbol_pair:
            return False
    return True


def _is_header_over_numbers(header: list[str], values: list[str]) -> bool:
    header_only = any(header[:_HEADER_ROWS]) and not any(header[_HEADER_ROWS:])
    complementary = not any(a and b for a, b in zip(header, values, strict=True))
    numbers = [v for v in values if v]
    return (
        header_only
        and complementary
        and bool(numbers)
        and all(_NUMERIC.match(v) or v in _SYMBOLS for v in numbers)
    )


def _merge_symbol_columns(columns: list[list[str]]) -> list[list[str]]:
    merged: list[list[str]] = []
    for col in columns:
        if merged and _can_merge(merged[-1], col):
            merged[-1] = [a + b for a, b in zip(merged[-1], col, strict=True)]
        else:
            merged.append(col)
    return merged
