"""Convert HTML documents in a downloaded corpus to Markdown and update their metadata.

Usage (from backend/):
    python -m app.rag.ingestion.convert_html_corpus ..\\knowledge_base\\public_corpus\\downloads

For each metadata/*.json whose document is .htm/.html, writes <same path>.md next to it and
sets ``file`` to the Markdown file, keeping the source in ``original_file``. Re-runnable: it
always converts from ``original_file``.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from app.rag.ingestion.html_extractor import HtmlExtractionError, extract_html

HTML_SUFFIXES = {".htm", ".html"}
CONVERTER = "app.rag.ingestion.html_extractor"


def convert_document(corpus: Path, meta_path: Path) -> dict[str, Any] | None:
    meta: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
    source_rel = meta.get("original_file") or meta["file"]
    source = (corpus / source_rel).resolve()
    if source.suffix.lower() not in HTML_SUFFIXES:
        return None
    if not source.is_relative_to(corpus.resolve()):
        raise HtmlExtractionError(f"{meta_path.name}: file points outside the corpus")

    extracted = extract_html(source.read_bytes())
    target = source.with_suffix(".md")
    target.write_text(extracted.markdown, encoding="utf-8", newline="\n")

    meta.update(
        file=target.relative_to(corpus.resolve()).as_posix(),
        original_file=source.relative_to(corpus.resolve()).as_posix(),
        converter=CONVERTER,
        converted_sha256=hashlib.sha256(extracted.markdown.encode("utf-8")).hexdigest(),
        table_count=extracted.table_count,
    )
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, help="Corpus root containing metadata/*.json")
    args = parser.parse_args(argv)
    corpus: Path = args.corpus

    failures = 0
    converted = 0
    for meta_path in sorted((corpus / "metadata").glob("*.json")):
        try:
            meta = convert_document(corpus, meta_path)
        except (HtmlExtractionError, OSError, KeyError, json.JSONDecodeError) as exc:
            failures += 1
            print(f"FAILED {meta_path.name}: {exc}", file=sys.stderr)
            continue
        if meta is not None:
            converted += 1
            print(f"ok {meta['document_id']} -> {meta['file']} ({meta['table_count']} tables)")
    print(f"Converted {converted} HTML documents, {failures} failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
