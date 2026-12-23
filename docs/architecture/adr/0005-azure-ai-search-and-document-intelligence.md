# 0005. Azure AI Search and Document Intelligence for document RAG

- Status: Accepted (supersedes the pgvector plan for documents in Phase 5)
- Date: 2026-12-22

## Context
The original plan stored document chunks in PostgreSQL + pgvector. The knowledge base now
contains long, unstructured, table-heavy documents (SEC 10-K/10-Q filings, regulations, scanned
and layout-rich PDFs, contracts), and the platform already runs on Azure. Requirements: hybrid
(keyword + vector) retrieval, access control enforced inside the query, layout-aware extraction
of PDFs/Office files including tables, and no new self-managed infrastructure.

## Decision
- **Azure AI Search** is the document index (`app/rag/vector_store/azure_search.py`): one index
  with `department` and `required_permission` filterable fields, an HNSW cosine vector field
  (`mistral-embed`, 1024 dimensions) and searchable `title`/`section`/`content`. Queries are
  hybrid; an optional semantic ranker configuration is used on paid tiers.
- Access control: every query carries an OData filter built from closed enums and the caller's
  permissions, with `vectorFilterMode=preFilter`; empty permission sets raise instead of querying
  (deny by default). The retriever re-checks the department and drops any out-of-filter chunk.
- **Azure AI Document Intelligence** (`prebuilt-layout`, Markdown output) extracts PDF, Office,
  HTML and image files; tables are converted to Markdown tables. Markdown/text files are read
  locally because Document Intelligence does not accept them.
- Amendment 2026-12-23: PDFs are split between Document Intelligence (pages 1–2, sent as a
  small PDF) and **Docling** (pages 3+; open source, runs locally during ingestion); Office/HTML
  files go to Docling. The free tier (F0, which reads only two pages and 4 MB) was the reason;
  Azure for Students rejects F0 (`SpecialFeatureOrQuotaIdRequired`), so dev runs **S0 in
  `switzerlandnorth`** with the same 2-page split to keep the billed page count small (~2 pages
  per document). Removing `EDI_DOCUMENT_INTELLIGENCE__MAX_PAGES` lets S0 read whole files.
  Search runs on the **Basic** tier (15 GB, semantic ranker) so the full corpus fits.
- Runtime least privilege: the API's managed identity has only *Search Index Data Reader*.
  Ingestion (index writes, Document Intelligence) runs offline with operator credentials.
- PostgreSQL remains in the stack for LangGraph conversation checkpoints and the long-term store.

## Consequences
- Retrieval quality features (hybrid search, semantic ranker) come without custom code. The free
  search tier (50 MB, no semantic ranker) fits the Markdown corpus but not the full FAR and CUAD
  PDFs, hence Basic.
- Embedding dimensions are fixed by the index; changing the embedding model requires
  `--recreate-index` and re-ingestion.
- Document Intelligence S0 is billed per page; the 2-page split keeps that to about two pages
  per document, but pages 1–2 and 3+ come from different engines (a table spanning pages 2–3 is
  split) and ingestion needs Docling's local models (PyTorch, a few GB; an optional install, not
  in the API image).
- Local development needs an Azure AI Search service (there is no local emulator); unit tests use
  stubs.
