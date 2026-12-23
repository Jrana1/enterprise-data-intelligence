"""Turn an uploaded or downloaded file into Markdown.

Markdown and plain text are read locally. Binary formats (PDF, Office, HTML, images) go to Azure
AI Document Intelligence (layout model, Markdown output) and/or Docling, see RoutingExtractor.
Every file is checked by extension AND content before anything is sent anywhere.
"""

import asyncio
import io
import re
import unicodedata
import zipfile
from pathlib import PurePath
from typing import Protocol

from azure.ai.documentintelligence.aio import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeDocumentRequest, DocumentContentFormat
from azure.core.credentials import AzureKeyCredential
from azure.identity.aio import DefaultAzureCredential
from pydantic import BaseModel, ConfigDict
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from app.config import DocumentIntelligenceSettings
from app.rag.ingestion.html_extractor import html_table_to_markdown, looks_like_html

LOCAL_TEXT_SUFFIXES = frozenset({".md", ".markdown", ".txt"})
DOCUMENT_INTELLIGENCE_SUFFIXES = frozenset(
    {
        ".pdf",
        ".docx",
        ".pptx",
        ".xlsx",
        ".html",
        ".htm",
        ".png",
        ".jpg",
        ".jpeg",
        ".tif",
        ".tiff",
        ".bmp",
    }
)
SUPPORTED_SUFFIXES = LOCAL_TEXT_SUFFIXES | DOCUMENT_INTELLIGENCE_SUFFIXES

_OFFICE_PARTS = {".docx": "word/", ".pptx": "ppt/", ".xlsx": "xl/"}
_IMAGE_MAGIC = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".bmp": (b"BM",),
}
_DI_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_DI_TABLE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_DI_FIGURE_TAG = re.compile(r"</?(?:figure|figcaption)\b[^>]*>", re.IGNORECASE)


class ExtractionError(ValueError):
    """The file is unsupported, malformed or could not be extracted."""


class ExtractedText(BaseModel):
    model_config = ConfigDict(frozen=True)

    markdown: str
    extractor: str


class TextExtractor(Protocol):
    async def extract(self, data: bytes, filename: str) -> ExtractedText: ...


def validate_file(data: bytes, filename: str, *, max_bytes: int) -> str:
    """Return the normalised suffix, or raise if the content does not match the extension."""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ExtractionError(f"unsupported file type {suffix or '(none)'}")
    if not data:
        raise ExtractionError("file is empty")
    if len(data) > max_bytes:
        raise ExtractionError(f"file exceeds {max_bytes} bytes")
    if not _content_matches(data, suffix):
        raise ExtractionError(f"content does not match {suffix}")
    return suffix


def _content_matches(data: bytes, suffix: str) -> bool:
    if suffix == ".pdf":
        return data[:1024].lstrip().startswith(b"%PDF")
    if suffix in _OFFICE_PARTS:
        return _is_office_without_macros(data, _OFFICE_PARTS[suffix])
    if suffix in {".html", ".htm"}:
        return looks_like_html(data)
    if suffix in _IMAGE_MAGIC:
        return data.startswith(_IMAGE_MAGIC[suffix])
    if b"\x00" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _is_office_without_macros(data: bytes, part_prefix: str) -> bool:
    if not data.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return False
    has_parts = "[Content_Types].xml" in names and any(n.startswith(part_prefix) for n in names)
    has_macros = any(n.lower().endswith("vbaproject.bin") for n in names)
    return has_parts and not has_macros


def normalize_markdown(text: str) -> str:
    """Shared cleanup: soft hyphens from line breaks, image placeholders, blank-line runs."""
    text = text.replace("\u00ad ", "").replace("\u00ad", "")
    text = text.replace("<!-- image -->", "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return unicodedata.normalize("NFC", text).strip() + "\n"


def normalize_document_intelligence_markdown(content: str) -> str:
    """DI Markdown embeds HTML tables, page comments and checkbox markers; make it plain."""
    text = _DI_COMMENT.sub("", content)
    text = _DI_TABLE.sub(lambda m: f"\n\n{html_table_to_markdown(m.group(0))}\n\n", text)
    text = _DI_FIGURE_TAG.sub("", text)
    text = text.replace(":selected:", "☒").replace(":unselected:", "☐")
    return normalize_markdown(text)


def pdf_page_count(data: bytes) -> int:
    try:
        return len(PdfReader(io.BytesIO(data)).pages)
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ExtractionError(f"PDF could not be read: {type(exc).__name__}") from exc


def first_pages_pdf(data: bytes, pages: int) -> bytes:
    """A new PDF with only the first ``pages`` pages (Document Intelligence F0 reads only two
    pages and accepts at most 4 MB, so sending just those pages also keeps requests small)."""
    try:
        reader = PdfReader(io.BytesIO(data))
        writer = PdfWriter()
        for page in reader.pages[:pages]:
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ExtractionError(f"PDF could not be split: {type(exc).__name__}") from exc
    return out.getvalue()


class LocalTextExtractor:
    async def extract(self, data: bytes, filename: str) -> ExtractedText:
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        return ExtractedText(markdown=unicodedata.normalize("NFC", text), extractor="local")


class DocumentIntelligenceExtractor:
    def __init__(self, settings: DocumentIntelligenceSettings) -> None:
        if settings.endpoint is None:
            raise ExtractionError("Document Intelligence is not configured")
        self._settings = settings

    async def extract(self, data: bytes, filename: str) -> ExtractedText:
        endpoint = str(self._settings.endpoint)
        key = self._settings.api_key
        if key is not None:
            async with DocumentIntelligenceClient(
                endpoint, AzureKeyCredential(key.get_secret_value())
            ) as client:
                content = await self._analyze(client, data)
        else:
            async with (
                DefaultAzureCredential() as credential,
                DocumentIntelligenceClient(endpoint, credential) as client,
            ):
                content = await self._analyze(client, data)
        markdown = normalize_document_intelligence_markdown(content)
        return ExtractedText(
            markdown=markdown, extractor=f"document-intelligence:{self._settings.model_id}"
        )

    async def _analyze(self, client: DocumentIntelligenceClient, data: bytes) -> str:
        poller = await client.begin_analyze_document(
            self._settings.model_id,
            AnalyzeDocumentRequest(bytes_source=data),
            output_content_format=DocumentContentFormat.MARKDOWN,
        )
        # Long documents can take minutes; never wait forever on the service.
        async with asyncio.timeout(self._settings.timeout_seconds):
            result = await poller.result()
        return str(result.content or "")


class PageRangeExtractor(Protocol):
    async def extract(
        self, data: bytes, filename: str, *, first_page: int = 1
    ) -> ExtractedText: ...


class RoutingExtractor:
    """Chooses the extractor per file, and for PDFs per page range.

    - Markdown/text: read locally.
    - PDF with Document Intelligence limited to ``di_max_pages`` (free tier F0: 2): pages
      1..N go to Document Intelligence (as a small PDF), the remaining pages to Docling, and the
      two Markdown parts are joined. Without a page limit (S0) DI reads the whole PDF.
    - Images: Document Intelligence when it is configured and the file is small enough.
    - Office/HTML: Docling when DI is page-limited (F0 would silently truncate them), else DI.
    - Anything DI cannot take falls back to Docling, and the extractor label says which ran.
    """

    def __init__(
        self,
        document_intelligence: TextExtractor | None,
        docling: PageRangeExtractor | None,
        *,
        di_max_pages: int | None = None,
        di_max_request_bytes: int | None = None,
    ) -> None:
        self._local = LocalTextExtractor()
        self._di = document_intelligence
        self._docling = docling
        self._di_max_pages = di_max_pages
        self._di_max_bytes = di_max_request_bytes

    async def extract(self, data: bytes, filename: str) -> ExtractedText:
        suffix = PurePath(filename).suffix.lower()
        if suffix in LOCAL_TEXT_SUFFIXES:
            return await self._local.extract(data, filename)
        if suffix == ".pdf":
            return await self._extract_pdf(data, filename)
        if suffix in _IMAGE_MAGIC and self._di is not None and self._fits_di(data):
            return await self._di.extract(data, filename)
        if self._di is not None and self._di_max_pages is None and self._fits_di(data):
            return await self._di.extract(data, filename)
        return await self._require_docling(filename).extract(data, filename)

    async def _extract_pdf(self, data: bytes, filename: str) -> ExtractedText:
        if self._di is None:
            return await self._require_docling(filename).extract(data, filename)
        if self._di_max_pages is None:
            if self._fits_di(data):
                return await self._di.extract(data, filename)
            return await self._require_docling(filename).extract(data, filename)

        pages = pdf_page_count(data)
        head = data if pages <= self._di_max_pages else first_pages_pdf(data, self._di_max_pages)
        if not self._fits_di(head):
            # Even the first pages are too large for the DI tier (e.g. full-page scans).
            return await self._require_docling(filename).extract(data, filename)
        first = await self._di.extract(head, filename)
        if pages <= self._di_max_pages:
            return first
        rest = await self._require_docling(filename).extract(
            data, filename, first_page=self._di_max_pages + 1
        )
        return ExtractedText(
            markdown=f"{first.markdown.rstrip()}\n\n{rest.markdown}",
            extractor=f"{first.extractor}[1-{self._di_max_pages}]+{rest.extractor}",
        )

    def _fits_di(self, data: bytes) -> bool:
        return self._di_max_bytes is None or len(data) <= self._di_max_bytes

    def _require_docling(self, filename: str) -> PageRangeExtractor:
        if self._docling is None:
            raise ExtractionError(
                f'{filename}: needs Docling (pip install -e ".[ingestion]") or Document '
                "Intelligence without page limits"
            )
        return self._docling
