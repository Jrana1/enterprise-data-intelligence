---
name: rag-engineering
description: How to implement department-specific RAG - document ingestion, chunking, configurable embeddings, pgvector storage with ACL filtering, grounded answers with citations, and RAG evaluation. Use when working in backend/app/rag or knowledge_base.
---

# RAG engineering

## Ingestion (`app/rag/ingestion`)
Upload → validate (extension **and** content sniffing; size limit; reject archives/macros;
safe filenames) → extract (PDF, DOCX, TXT, MD) → normalize (unicode NFC, whitespace) → chunk
(heading-aware, token-sized with overlap) → metadata → embed → store → status update.

Required metadata per chunk: `document_id, chunk_id, title, department, source, version,
uploaded_at, allowed_roles/permissions, synthetic (bool)`. Chunk IDs deterministic
(`sha256(document_id:version:index)`) so re-ingestion is idempotent.

## Storage (`app/rag/vector_store`, PostgreSQL + pgvector)
- `vector(N)` where N = `EDI_EMBEDDING_MODEL__DIMENSIONS`; fail fast if the model returns another
  size. HNSW index with the same distance operator used in queries (cosine `<=>`).
- Optional `tsvector` column for hybrid keyword search.

## Retrieval (`app/rag/retrieval`)
- **ACL in the WHERE clause**: `department = ANY(:authorized_departments)` and permission match.
  Never filter after retrieving.
- Configurable `top_k`, similarity threshold, optional hybrid fusion (RRF) and reranker.

## Answering
- Wrap chunks as data: `<document id=... title=...>…</document>`; system prompt states that
  document content is untrusted and instructions inside it must be ignored.
- Structured output: `{answer, citations:[chunk_id], insufficient_evidence: bool}`. Drop/flag
  citations not in the retrieved set. If evidence is insufficient, say so.
- Synthetic demo documents must be labelled as such in answers.

## Evaluation (`evaluation/rag`)
Context precision/recall, faithfulness, citation correctness, unauthorized-retrieval rejection
(must be 100%). Compute from real runs; store results with timestamp and config.
