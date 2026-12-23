# Knowledge base

AdventureWorks contains no departmental policy documents. Documents in `demo_documents/` will be **synthetic demonstration documents** (Phase 5), each starting with a visible notice:

> SYNTHETIC DEMONSTRATION DOCUMENT — not a real company policy.

They are ingested with `synthetic: true` metadata and answers citing them say so.

| Folder | Content |
|---|---|
| `demo_documents/sales/` | Discount policy, revenue definitions, reporting guidelines |
| `demo_documents/hr/` | Leave policy, onboarding, training guidelines |
| `demo_documents/purchasing/` | Procurement policy, vendor onboarding, approval process |
| `metadata/` | Per-document metadata (department, version, access permissions) |

## Public real-world corpus

For realistic, complex, unstructured documents (long PDFs, SEC filings with dense tables,
regulations, policy handbooks), `scripts/download_public_corpus.py` downloads the sources listed in
`public_corpus/sources.json` into `public_corpus/downloads/<department>/` (git-ignored). Each
document gets a metadata file in `public_corpus/downloads/metadata/` with `department`,
`required_permission`, `source_url`, `licence`, `sha256` and `synthetic: false`.

```powershell
# from the repository root (standard library only)
python knowledge_base\scripts\download_public_corpus.py --sec-contact you@example.com
# add the large sources: full FAR PDF (~13 MB) and CUAD (~105 MB, ~510 contract PDFs)
python knowledge_base\scripts\download_public_corpus.py --include-large --cuad-limit 100
```

- SEC EDGAR requires a contact email in the User-Agent (`--sec-contact` or `SEC_CONTACT_EMAIL`);
  without it SEC sources are skipped.
- Existing files are skipped; use `--force` to re-download. Limit with `--departments HR SALES`.
- Sources are US Government works (public domain), SEC public filings, the GitLab handbook (MIT)
  and CUAD (CC BY 4.0). Downloaded files are not committed; check licences before redistributing.
- SEC filings and regulation pages are `.htm`/`.html`. Convert them to Markdown (headings and
  tables preserved; scripts, navigation, hidden elements and the inline-XBRL header removed) with
  the backend HTML extractor. It writes `<name>.md` next to each file and updates the metadata
  (`file` → Markdown, `original_file` → HTML, `table_count`). After converting you can delete
  the HTML files (also remove `original_file` from the metadata); the downloader skips documents
  that already have a converted Markdown file unless you pass `--force`.

  ```powershell
  # from backend/
  .\.venv\Scripts\python.exe -m app.rag.ingestion.convert_html_corpus ..\knowledge_base\public_corpus\downloads
  ```

## Ingesting into the assistant's index

Any corpus with the same layout (`<department>/<file>` + `metadata/<document_id>.json`) can be
ingested into Azure AI Search. Markdown is read locally; PDFs go to Azure AI Document
Intelligence for pages 1-2 (free tier) and to Docling for the rest; Office/HTML files go to
Docling (`pip install -e ".[ingestion]"` in `backend/`). See [docs/architecture/agentic-rag.md](../docs/architecture/agentic-rag.md).

```powershell
# from backend/: check extraction and chunking without embedding or writing the index
.\.venv\Scripts\python.exe -m app.rag.ingestion.ingest_corpus ..\knowledge_base\public_corpus\downloads --dry-run
# index everything (or --departments HR, --only <document_id>, --recreate-index)
.\.venv\Scripts\python.exe -m app.rag.ingestion.ingest_corpus ..\knowledge_base\public_corpus\downloads
```

`required_permission` must belong to the document's department (`sales:read`, `hr:read` or
`hr:sensitive:read`, `purchasing:read`); other values are rejected.
