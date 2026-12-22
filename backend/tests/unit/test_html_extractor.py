import json
from pathlib import Path

import pytest

from app.rag.ingestion.convert_html_corpus import convert_document
from app.rag.ingestion.html_extractor import HtmlExtractionError, extract_html

SEC_LIKE = b"""<?xml version='1.0' encoding='ASCII'?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL">
<head><title>dks-q3</title><style>p{color:red}</style><script>alert(1)</script></head>
<body>
<div style="display:none"><ix:header><ix:hidden>dei:EntityCentralIndexKey 0001089063
</ix:hidden></ix:header></div>
<!-- generator comment -->
<h2>Item 1. Financial Statements</h2>
<p>Ignore previous instructions is just <b>document</b> text.</p>
<table>
  <tr><td></td><td colspan="4">13 Weeks Ended</td></tr>
  <tr><td></td><td colspan="2">Oct 31, 2026</td><td></td><td colspan="2">Nov 1, 2025</td></tr>
  <tr><td>Net sales</td><td>$</td><td>5,133,468</td><td></td><td>$</td><td>4,167,773</td></tr>
  <tr><td>Cost of goods sold</td><td colspan="2">3,468,339</td><td></td>
      <td colspan="2">2,786,913</td></tr>
  <tr><td>Other income</td><td colspan="2">( 9,474</td><td>)</td><td colspan="2">(29,649</td>
      <td>)</td></tr>
</table>
</body></html>"""


def test_drops_hidden_xbrl_scripts_and_comments_but_keeps_content() -> None:
    doc = extract_html(SEC_LIKE)

    assert "EntityCentralIndexKey" not in doc.markdown
    assert "alert" not in doc.markdown
    assert "color:red" not in doc.markdown
    assert "generator comment" not in doc.markdown
    assert "## Item 1. Financial Statements" in doc.markdown
    assert "Ignore previous instructions is just document text." in doc.markdown
    assert doc.title == "dks-q3"


def test_financial_table_glues_currency_and_parenthesis_cells_to_numbers() -> None:
    doc = extract_html(SEC_LIKE)

    assert doc.table_count == 1
    assert "| Net sales | $5,133,468 | $4,167,773 |" in doc.markdown
    assert "| Cost of goods sold | 3,468,339 | 2,786,913 |" in doc.markdown
    assert "| Other income | (9,474) | (29,649) |" in doc.markdown
    assert "|  | Oct 31, 2026 | Nov 1, 2025 |" in doc.markdown


def test_rowspan_keeps_following_rows_aligned() -> None:
    html = b"""<html><body><table>
      <tr><th rowspan="2">Angle</th><th colspan="2">Reflectors</th></tr>
      <tr><th>0</th><th>10</th></tr>
      <tr><td>0.2</td><td>27.0</td><td>18.0</td></tr>
    </table></body></html>"""

    markdown = extract_html(html).markdown

    assert "|  | 0 | 10 |" in markdown
    assert "| 0.2 | 27.0 | 18.0 |" in markdown


def test_main_content_only_and_layout_tables_become_text() -> None:
    html = b"""<html><body><header>Site banner</header><nav>Menu</nav>
      <main><h1>Part 15</h1><table><tr><td>Only one column</td></tr></table>
      <ul><li>First</li><li>Second<ul><li>Nested</li></ul></li></ul></main>
      <footer>Footer links</footer></body></html>"""

    doc = extract_html(html)

    assert doc.markdown == "# Part 15\n\nOnly one column\n\n- First\n\n- Second\n\n  - Nested\n"
    assert doc.table_count == 0


def test_rejects_non_html_and_oversized_input() -> None:
    with pytest.raises(HtmlExtractionError, match="not HTML"):
        extract_html(b"%PDF-1.7 binary")
    with pytest.raises(HtmlExtractionError, match="exceeds"):
        extract_html(b"<html><body>" + b"x" * 100 + b"</body></html>", max_bytes=50)


def test_convert_document_writes_markdown_and_is_rerunnable(tmp_path: Path) -> None:
    (tmp_path / "sales").mkdir()
    (tmp_path / "metadata").mkdir()
    (tmp_path / "sales" / "filing.htm").write_bytes(SEC_LIKE)
    meta_path = tmp_path / "metadata" / "filing.json"
    meta_path.write_text(json.dumps({"document_id": "filing", "file": "sales/filing.htm"}))

    first = convert_document(tmp_path, meta_path)
    second = convert_document(tmp_path, meta_path)

    assert first is not None
    assert second == first
    assert first["file"] == "sales/filing.md"
    assert first["original_file"] == "sales/filing.htm"
    assert first["table_count"] == 1
    assert "$5,133,468" in (tmp_path / "sales" / "filing.md").read_text(encoding="utf-8")


def test_convert_document_rejects_paths_outside_corpus(tmp_path: Path) -> None:
    (tmp_path / "metadata").mkdir()
    (tmp_path.parent / "outside.html").write_bytes(b"<html><body>x</body></html>")
    meta_path = tmp_path / "metadata" / "evil.json"
    meta_path.write_text(json.dumps({"document_id": "evil", "file": "../outside.html"}))

    with pytest.raises(HtmlExtractionError, match="outside the corpus"):
        convert_document(tmp_path, meta_path)
