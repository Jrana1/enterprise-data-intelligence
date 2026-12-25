"""Ingestion: validate -> extract -> chunk -> embed -> replace the document's indexed chunks."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.config import IngestionSettings
from app.rag.ingestion.chunking import chunk_markdown, split_front_matter
from app.rag.ingestion.extractors import ExtractionError, TextExtractor, validate_file
from app.rag.models import Chunk, DocumentMetadata, chunk_id, document_year


class DocumentEmbedder(Protocol):
    dimensions: int

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...


class ChunkWriter(Protocol):
    async def replace_document(
        self, document_id: str, chunks: Sequence[Chunk], vectors: Sequence[Sequence[float]]
    ) -> int: ...


@dataclass(frozen=True)
class PreparedDocument:
    metadata: DocumentMetadata
    chunks: list[Chunk]
    extractor: str


def embedding_text(chunk: Chunk) -> str:
    """Title and section give short chunks the context they need to be found."""
    header = " | ".join(part for part in (chunk.title, chunk.section) if part)
    return f"{header}\n\n{chunk.content}"


class IngestionPipeline:
    def __init__(
        self,
        settings: IngestionSettings,
        extractor: TextExtractor,
        embedder: DocumentEmbedder | None = None,
        writer: ChunkWriter | None = None,
    ) -> None:
        self._settings = settings
        self._extractor = extractor
        self._embedder = embedder
        self._writer = writer

    async def prepare(
        self, metadata: DocumentMetadata, data: bytes, filename: str
    ) -> PreparedDocument:
        validate_file(data, filename, max_bytes=self._settings.max_file_bytes)
        extracted = await self._extractor.extract(data, filename)
        _, body = split_front_matter(extracted.markdown)
        pieces = chunk_markdown(
            body,
            max_chars=self._settings.chunk_max_chars,
            overlap_chars=self._settings.chunk_overlap_chars,
        )
        if not pieces:
            raise ExtractionError(f"{metadata.document_id}: no text could be extracted")
        chunks = [
            Chunk(
                chunk_id=chunk_id(metadata.document_id, metadata.version, index),
                document_id=metadata.document_id,
                chunk_index=index,
                title=metadata.title,
                section=piece.section,
                content=piece.content,
                department=metadata.department,
                required_permission=metadata.required_permission,
                source_url=str(metadata.source_url) if metadata.source_url else None,
                synthetic=metadata.synthetic,
                year=document_year(metadata),
                version=metadata.version,
            )
            for index, piece in enumerate(pieces)
        ]
        return PreparedDocument(metadata=metadata, chunks=chunks, extractor=extracted.extractor)

    async def ingest(self, metadata: DocumentMetadata, data: bytes, filename: str) -> int:
        if self._embedder is None or self._writer is None:
            raise RuntimeError(
                "ingest() needs an embedder and a writer; use prepare() for dry runs"
            )
        prepared = await self.prepare(metadata, data, filename)
        texts = [embedding_text(c) for c in prepared.chunks]
        vectors: list[list[float]] = []
        batch = self._settings.embedding_batch_size
        for start in range(0, len(texts), batch):
            vectors.extend(await self._embedder.embed_documents(texts[start : start + batch]))
        return await self._writer.replace_document(metadata.document_id, prepared.chunks, vectors)
