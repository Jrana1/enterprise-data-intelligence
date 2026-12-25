"""Write year/version metadata onto chunks that are already indexed (no extraction, no embeddings).

New ingestions store these fields directly; this updates an existing index after the fields were
introduced. The index schema is updated first (new filterable fields can be added in place).

Usage (from backend/):
    python -m app.rag.ingestion.backfill_metadata ..\\knowledge_base\\public_corpus\\downloads
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from app.config import Settings, get_settings
from app.rag.embeddings.factory import build_embeddings
from app.rag.ingestion.ingest_corpus import load_corpus
from app.rag.models import document_year
from app.rag.vector_store.azure_search import AzureSearchStore

logger = logging.getLogger(__name__)


async def run(corpora: list[Path], settings: Settings) -> int:
    embedder = build_embeddings(settings.embedding_model)
    store = AzureSearchStore(settings.search)
    try:
        await store.ensure_index(embedder.dimensions)
        documents = chunks = dated = 0
        for corpus in corpora:
            for metadata, _ in load_corpus(corpus, None, None):
                year = document_year(metadata)
                updated = await store.set_document_fields(
                    metadata.document_id, {"year": year, "version": metadata.version}
                )
                documents += 1
                chunks += updated
                dated += year is not None
                if not updated:
                    print(f"not indexed: {metadata.document_id}", file=sys.stderr)
        print(f"{documents} documents ({dated} dated), {chunks} chunks updated")
    finally:
        await store.close()
        await embedder.aclose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("corpora", nargs="+", type=Path, help="Corpus roots with metadata/*.json")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    return asyncio.run(run(args.corpora, get_settings()))


if __name__ == "__main__":
    raise SystemExit(main())
