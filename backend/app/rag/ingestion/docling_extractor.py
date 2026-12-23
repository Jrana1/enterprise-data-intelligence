"""Local document extraction with Docling (PDF, Office, HTML, images) for offline ingestion.

Docling and its models are an optional install (``pip install -e ".[ingestion]"``); the API does
not need them. Models are downloaded once from Hugging Face on first use and then run locally.
Conversion is CPU-bound and synchronous, so it runs in a worker thread.
"""

import asyncio
import io
import threading
from pathlib import PurePath
from typing import Any

from app.rag.ingestion.extractors import ExtractedText, ExtractionError, normalize_markdown

_MAX_PAGE = 100_000


class DoclingExtractor:
    def __init__(self, *, do_ocr: bool = True, timeout_seconds: float = 1800.0) -> None:
        try:
            import docling  # noqa: F401
        except ImportError as exc:
            raise ExtractionError(
                'Docling is not installed; run: pip install -e ".[ingestion]" (from backend/)'
            ) from exc
        self._do_ocr = do_ocr
        self._timeout = timeout_seconds
        self._converter: Any = None
        self._lock = threading.Lock()

    def _get_converter(self) -> Any:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import (
            DocumentConverter,
            ImageFormatOption,
            PdfFormatOption,
        )

        if self._converter is None:
            options = PdfPipelineOptions(
                do_ocr=self._do_ocr,
                # Explicit ONNX backend: RapidOCR's PyTorch weights cannot be loaded by
                # PyTorch >= 2.6 (weights_only), which silently disables OCR.
                ocr_options=RapidOcrOptions(backend="onnxruntime"),
                do_table_structure=True,
                enable_remote_services=False,
            )
            self._converter = DocumentConverter(
                format_options={
                    InputFormat.PDF: PdfFormatOption(pipeline_options=options),
                    InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
                }
            )
        return self._converter

    def _convert(self, data: bytes, filename: str, first_page: int) -> str:
        from docling_core.types.io import DocumentStream

        with self._lock:  # one converter, models loaded once
            converter = self._get_converter()
            stream = DocumentStream(name=PurePath(filename).name, stream=io.BytesIO(data))
            kwargs: dict[str, Any] = {"raises_on_error": True}
            if PurePath(filename).suffix.lower() == ".pdf":
                kwargs["page_range"] = (first_page, _MAX_PAGE)
            result = converter.convert(stream, **kwargs)
            return str(result.document.export_to_markdown())

    async def extract(self, data: bytes, filename: str, *, first_page: int = 1) -> ExtractedText:
        try:
            async with asyncio.timeout(self._timeout):
                markdown = await asyncio.to_thread(self._convert, data, filename, first_page)
        except TimeoutError as exc:
            raise ExtractionError(f"{filename}: Docling timed out") from exc
        except ExtractionError:
            raise
        except Exception as exc:  # docling raises many library-specific errors
            raise ExtractionError(f"{filename}: Docling failed: {type(exc).__name__}") from exc
        label = "docling" if first_page == 1 else f"docling[{first_page}-]"
        return ExtractedText(markdown=normalize_markdown(markdown), extractor=label)
