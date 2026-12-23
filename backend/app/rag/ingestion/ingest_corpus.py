"""Ingest a document corpus (files + metadata/*.json) into Azure AI Search.

Usage (from backend/):
    python -m app.rag.ingestion.ingest_corpus ..\\knowledge_base\\public_corpus\\downloads --dry-run
    python -m app.rag.ingestion.ingest_corpus ..\\knowledge_base\\public_corpus\\downloads
    python -m app.rag.ingestion.ingest_corpus <corpus> --departments HR --recreate-index

--dry-run extracts and chunks only (no embeddings, no index writes). PDFs/Office files are still
extracted (Document Intelligence and/or Docling, see RoutingExtractor); add --local-only to check
only Markdown/text files quickly.
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from pydantic import ValidationError

from app.config import Settings, get_settings
from app.rag.embeddings.factory import DimensionCheckedEmbeddings, build_embeddings
from app.rag.ingestion.extractors import (
    LOCAL_TEXT_SUFFIXES,
    DocumentIntelligenceExtractor,
    ExtractionError,
    PageRangeExtractor,
    RoutingExtractor,
)
from app.rag.ingestion.pipeline import IngestionPipeline
from app.rag.models import DocumentMetadata
from app.rag.vector_store.azure_search import AzureSearchStore
from app.security.permissions import Department

logger = logging.getLogger(__name__)


def load_corpus(
    corpus: Path, departments: set[Department] | None, only: set[str] | None
) -> list[tuple[DocumentMetadata, Path]]:
    root = corpus.resolve()
    items: list[tuple[DocumentMetadata, Path]] = []
    for meta_path in sorted((root / "metadata").glob("*.json")):
        try:
            metadata = DocumentMetadata.model_validate(
                json.loads(meta_path.read_text(encoding="utf-8"))
            )
        except (ValidationError, json.JSONDecodeError) as exc:
            print(f"SKIP {meta_path.name}: invalid metadata: {exc}", file=sys.stderr)
            continue
        if departments and metadata.department not in departments:
            continue
        if only and metadata.document_id not in only:
            continue
        path = (root / metadata.file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            print(f"SKIP {metadata.document_id}: file missing or outside corpus", file=sys.stderr)
            continue
        items.append((metadata, path))
    return items


def build_extractor(settings: Settings, *, local_only: bool = False) -> RoutingExtractor:
    di = settings.document_intelligence
    docling: PageRangeExtractor | None = None
    if not local_only:
        try:
            from app.rag.ingestion.docling_extractor import DoclingExtractor

            docling = DoclingExtractor(
                do_ocr=settings.ingestion.docling_ocr,
                timeout_seconds=settings.ingestion.docling_timeout_seconds,
            )
        except ExtractionError as exc:
            print(
                f"note: {exc}; PDFs beyond Document Intelligence limits will fail", file=sys.stderr
            )
    return RoutingExtractor(
        DocumentIntelligenceExtractor(di) if di.is_configured and not local_only else None,
        docling,
        di_max_pages=di.max_pages,
        di_max_request_bytes=di.max_request_bytes,
    )


async def run(args: argparse.Namespace, settings: Settings) -> int:
    departments = {Department(d) for d in args.departments} if args.departments else None
    items = load_corpus(args.corpus, departments, set(args.only) if args.only else None)
    if args.limit:
        items = items[: args.limit]
    extractor = build_extractor(settings, local_only=args.local_only)

    store: AzureSearchStore | None = None
    embedder: DimensionCheckedEmbeddings | None = None
    pipeline: IngestionPipeline
    if args.dry_run:
        pipeline = IngestionPipeline(settings.ingestion, extractor)
    else:
        embedder = build_embeddings(settings.embedding_model)
        store = AzureSearchStore(settings.search)
        await store.ensure_index(embedder.dimensions, recreate=args.recreate_index)
        pipeline = IngestionPipeline(settings.ingestion, extractor, embedder, store)

    failures = 0
    skipped = 0
    total_chunks = 0
    try:
        for metadata, path in items:
            if args.local_only and path.suffix.lower() not in LOCAL_TEXT_SUFFIXES:
                print(f"skip  {metadata.document_id}: not Markdown/text (--local-only)")
                skipped += 1
                continue
            data = path.read_bytes()
            try:
                if args.dry_run:
                    prepared = await pipeline.prepare(metadata, data, path.name)
                    count = len(prepared.chunks)
                    longest = max(len(c.content) for c in prepared.chunks)
                    detail = f"{prepared.extractor}, longest chunk {longest} chars"
                else:
                    count = await pipeline.ingest(metadata, data, path.name)
                    detail = "indexed"
            except ExtractionError as exc:
                failures += 1
                print(f"FAIL  {metadata.document_id}: {exc}", file=sys.stderr)
                continue
            except Exception as exc:  # report per document, keep going with the rest
                failures += 1
                print(f"FAIL  {metadata.document_id}: {type(exc).__name__}: {exc}", file=sys.stderr)
                continue
            total_chunks += count
            print(f"ok    {metadata.document_id} [{metadata.department}] {count} chunks ({detail})")
    finally:
        if store is not None:
            await store.close()
        if embedder is not None:
            await embedder.aclose()
    done = len(items) - failures - skipped
    print(f"\n{done} documents, {total_chunks} chunks, {skipped} skipped, {failures} failed.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("corpus", type=Path, help="Corpus root containing metadata/*.json")
    parser.add_argument("--departments", nargs="+", choices=[d.value for d in Department])
    parser.add_argument("--only", nargs="+", help="Only these document IDs")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true", help="Extract and chunk only")
    parser.add_argument(
        "--local-only", action="store_true", help="Only Markdown/text files (no DI, no Docling)"
    )
    parser.add_argument(
        "--recreate-index", action="store_true", help="Delete and recreate the index first"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    return asyncio.run(run(args, get_settings()))


if __name__ == "__main__":
    raise SystemExit(main())
