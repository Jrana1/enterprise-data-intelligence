import io
import zipfile
from collections.abc import Sequence

import pytest
from pydantic import ValidationError
from pypdf import PdfWriter

from app.config import IngestionSettings
from app.rag.ingestion.chunking import chunk_markdown, split_front_matter
from app.rag.ingestion.extractors import (
    ExtractedText,
    ExtractionError,
    RoutingExtractor,
    normalize_document_intelligence_markdown,
    normalize_markdown,
    pdf_page_count,
    validate_file,
)
from app.rag.ingestion.pipeline import IngestionPipeline
from app.rag.models import Chunk, DocumentMetadata, chunk_id
from app.security.permissions import Department, Permission


def _metadata(**overrides: object) -> DocumentMetadata:
    values: dict[str, object] = {
        "document_id": "doc-1",
        "title": "Leave policy",
        "department": "HR",
        "required_permission": "hr:read",
        "file": "hr/leave.md",
    }
    values.update(overrides)
    return DocumentMetadata.model_validate(values)


def _docx(*, with_macros: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
        if with_macros:
            archive.writestr("word/vbaProject.bin", b"\x00macro")
    return buffer.getvalue()


# --- chunking -------------------------------------------------------------------------------


def test_chunks_follow_sections_and_never_cross_level_two_headings() -> None:
    markdown = "# Policy\n\nIntro.\n\n## Annual leave\n\n25 days.\n\n## Sick leave\n\nPaid."

    chunks = chunk_markdown(markdown, max_chars=1000, overlap_chars=100)

    assert [c.section for c in chunks] == [
        "Policy",
        "Policy > Annual leave",
        "Policy > Sick leave",
    ]
    assert chunks[1].content == "## Annual leave\n\n25 days."


def test_sec_item_lines_are_headings_and_page_artifacts_are_dropped() -> None:
    markdown = "ITEM 2. MANAGEMENT'S DISCUSSION\n\nSales grew.\n\n12\n\nTable of Contents\n\nMore."

    chunks = chunk_markdown(markdown, max_chars=1000, overlap_chars=0)

    assert len(chunks) == 1
    assert chunks[0].section == "ITEM 2. MANAGEMENT'S DISCUSSION"
    assert "12" not in chunks[0].content.split("\n")
    assert "Table of Contents" not in chunks[0].content


def test_oversized_table_is_split_by_rows_with_header_repeated() -> None:
    rows = "\n".join(f"| item {i} | {i * 100} |" for i in range(40))
    markdown = f"## Costs\n\n| Item | Amount |\n| --- | --- |\n{rows}"

    chunks = chunk_markdown(markdown, max_chars=300, overlap_chars=50)

    table_chunks = [c for c in chunks if "| item" in c.content]
    assert len(table_chunks) > 1
    for chunk in table_chunks:
        table = chunk.content[chunk.content.index("| Item") :]
        assert table.startswith("| Item | Amount |\n| --- | --- |")
        assert len(chunk.content) <= 300
    all_rows = [line for c in table_chunks for line in c.content.split("\n") if "| item" in line]
    assert len(all_rows) == 40


def test_size_splits_carry_text_overlap_but_respect_the_limit() -> None:
    paragraphs = "\n\n".join(f"Paragraph {i} " + "x" * 80 for i in range(10))

    chunks = chunk_markdown(paragraphs, max_chars=300, overlap_chars=120)

    assert len(chunks) > 1
    assert all(len(c.content) <= 300 for c in chunks)
    first_tail = chunks[0].content.split("\n\n")[-1]
    assert chunks[1].content.startswith(first_tail)


def test_front_matter_is_removed_and_title_returned() -> None:
    title, body = split_front_matter('---\ntitle: "Relocation"\ndescription: x\n---\n\n## Body\n')

    assert title == "Relocation"
    assert body.strip() == "## Body"


# --- validation and extraction --------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "filename", "message"),
    [
        (b"MZ\x90\x00binary", "report.pdf", "does not match"),
        (_docx(with_macros=True), "policy.docx", "does not match"),
        (b"%PDF-1.7", "archive.zip", "unsupported"),
        (b"", "empty.md", "empty"),
        (b"\x00\x01\x02", "notes.md", "does not match"),
    ],
)
def test_validate_file_rejects_mismatched_or_unsafe_content(
    data: bytes, filename: str, message: str
) -> None:
    with pytest.raises(ExtractionError, match=message):
        validate_file(data, filename, max_bytes=1024)


def test_validate_file_accepts_matching_content_and_enforces_size() -> None:
    assert validate_file(_docx(), "Policy.DOCX", max_bytes=10_000) == ".docx"
    with pytest.raises(ExtractionError, match="exceeds"):
        validate_file(b"%PDF-1.7" + b"0" * 100, "big.pdf", max_bytes=50)


def test_document_intelligence_markdown_is_normalised() -> None:
    content = (
        '# Report\n<!-- PageHeader="ACME" -->\n\n'
        "<table><tr><th>Item</th><th>Cost</th></tr><tr><td>Bike</td><td>$</td><td>100</td></tr>"
        "</table>\n<!-- PageBreak -->\n<figure>Chart</figure>\n:selected: Approved"
    )

    markdown = normalize_document_intelligence_markdown(content)

    assert "<!--" not in markdown
    assert "<table" not in markdown
    assert "<figure" not in markdown
    assert "| Bike | $100 |" in markdown
    assert "☒ Approved" in markdown


def _pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class _RecordingDI:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int | None]] = []

    async def extract(self, data: bytes, filename: str) -> ExtractedText:
        pages = pdf_page_count(data) if data.startswith(b"%PDF") else None
        self.calls.append((filename, pages))
        return ExtractedText(markdown="# From DI\n", extractor="document-intelligence:layout")


class _RecordingDocling:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def extract(self, data: bytes, filename: str, *, first_page: int = 1) -> ExtractedText:
        self.calls.append((filename, first_page))
        label = "docling" if first_page == 1 else f"docling[{first_page}-]"
        return ExtractedText(markdown="From Docling\n", extractor=label)


async def test_free_tier_pdf_is_split_between_document_intelligence_and_docling() -> None:
    di, docling = _RecordingDI(), _RecordingDocling()
    extractor = RoutingExtractor(di, docling, di_max_pages=2, di_max_request_bytes=4_000_000)

    result = await extractor.extract(_pdf(5), "report.pdf")

    assert di.calls == [("report.pdf", 2)]  # only the first two pages are sent
    assert docling.calls == [("report.pdf", 3)]
    assert result.markdown == "# From DI\n\nFrom Docling\n"
    assert result.extractor == "document-intelligence:layout[1-2]+docling[3-]"


async def test_short_pdf_uses_only_document_intelligence() -> None:
    di, docling = _RecordingDI(), _RecordingDocling()
    extractor = RoutingExtractor(di, docling, di_max_pages=2)

    result = await extractor.extract(_pdf(2), "memo.pdf")

    assert di.calls == [("memo.pdf", 2)]
    assert docling.calls == []
    assert result.extractor == "document-intelligence:layout"


async def test_too_large_first_pages_and_page_limited_office_files_go_to_docling() -> None:
    di, docling = _RecordingDI(), _RecordingDocling()
    extractor = RoutingExtractor(di, docling, di_max_pages=2, di_max_request_bytes=10)

    await extractor.extract(_pdf(3), "scan.pdf")
    await extractor.extract(b"PK...", "policy.docx")

    assert di.calls == []
    assert docling.calls == [("scan.pdf", 1), ("policy.docx", 1)]


async def test_unlimited_document_intelligence_reads_whole_files() -> None:
    di, docling = _RecordingDI(), _RecordingDocling()
    extractor = RoutingExtractor(di, docling)

    await extractor.extract(_pdf(5), "report.pdf")
    await extractor.extract(b"PK...", "policy.docx")

    assert di.calls == [("report.pdf", 5), ("policy.docx", None)]
    assert docling.calls == []


async def test_routing_extractor_without_docling_or_di_fails_clearly() -> None:
    extractor = RoutingExtractor(None, None)

    markdown = await extractor.extract(b"# Title\n", "notes.md")
    assert markdown.extractor == "local"
    with pytest.raises(ExtractionError, match="needs Docling"):
        await extractor.extract(_pdf(1), "report.pdf")
    with pytest.raises(ExtractionError, match="needs Docling"):
        await RoutingExtractor(_RecordingDI(), None, di_max_pages=2).extract(_pdf(4), "r.pdf")


def test_normalize_markdown_removes_soft_hyphens_and_image_placeholders() -> None:
    assert normalize_markdown("re\u00ad mains\n\n\n\n<!-- image -->\nend") == "remains\n\nend\n"


# --- metadata and pipeline ------------------------------------------------------------------


def test_metadata_rejects_permission_from_another_department() -> None:
    with pytest.raises(ValidationError, match="does not belong"):
        _metadata(department="SALES", required_permission="hr:read")
    assert _metadata(required_permission="hr:sensitive:read").required_permission is (
        Permission.HR_SENSITIVE_READ
    )


class _FakeExtractor:
    async def extract(self, data: bytes, filename: str) -> ExtractedText:
        return ExtractedText(markdown=data.decode(), extractor="fake")


class _FakeEmbedder:
    dimensions = 3

    def __init__(self) -> None:
        self.batches: list[int] = []

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.batches.append(len(texts))
        return [[0.1, 0.2, 0.3] for _ in texts]


class _FakeWriter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[Chunk], int]] = []

    async def replace_document(
        self, document_id: str, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]
    ) -> int:
        self.calls.append((document_id, list(chunks), len(vectors)))
        return len(chunks)


async def test_pipeline_ingests_chunks_with_acl_metadata_and_deterministic_ids() -> None:
    settings = IngestionSettings(chunk_max_chars=500, chunk_overlap_chars=0, embedding_batch_size=2)
    embedder = _FakeEmbedder()
    writer = _FakeWriter()
    pipeline = IngestionPipeline(settings, _FakeExtractor(), embedder, writer)
    text = "\n\n".join(f"## Section {i}\n\nBody {i}." for i in range(5)).encode()

    count = await pipeline.ingest(_metadata(), text, "leave.md")

    assert count == 5
    assert embedder.batches == [2, 2, 1]
    document_id, chunks, vectors = writer.calls[0]
    assert document_id == "doc-1"
    assert vectors == 5
    assert [c.chunk_id for c in chunks] == [chunk_id("doc-1", "1", i) for i in range(5)]
    assert {c.department for c in chunks} == {Department.HR}
    assert {c.required_permission for c in chunks} == {Permission.HR_READ}
