---
name: documentation
description: How to write and maintain documentation in this repo - structure of docs/, ADR format, Mermaid diagrams, keeping env vars and the security matrix in sync with code. Use when writing or updating docs.
---

# Documentation

## Structure
- `README.md` — what it is, quick start, links.
- `docs/architecture/` — `overview.md`, `security.md`, `model-integration.md`, `adr/NNNN-*.md`.
- `docs/development/` — `setup.md`, `roadmap.md` (phase status).
- `docs/deployment/` — Docker and Azure target architecture.
- `docs/evaluation/` — evaluation strategy and result summaries (from real runs only).

## ADR template
```markdown
# NNNN. Title
- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD
## Context
## Decision
## Consequences
```

## Rules
- Document what exists; mark planned items with their phase.
- Verify commands, paths and env vars against the code before writing them.
- Mermaid for diagrams; relative links; no secrets; no fabricated outputs.
- When `Permission`/roles change, update the matrix in `docs/architecture/security.md`.
- When settings change, update `.env.example` and the configuration table.
