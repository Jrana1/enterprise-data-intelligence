# 0001. Modular monorepo with strict layering

- Status: Accepted
- Date: 2026-12-09

## Context
The platform combines an API, multi-agent orchestration, two data stores, a SPA, evaluation datasets and Copilot customizations. These evolve together across ten phases.

## Decision
Single repository (`backend/`, `frontend/`, `database/`, `knowledge_base/`, `evaluation/`, `docs/`, `infra/`, `.github/`). Backend packages follow a downward-only dependency rule (`api → orchestration → agents → services → data`). Department agent packages do not import each other; shared logic goes to `agents/shared`.

## Consequences
One CI pipeline validates cross-cutting changes atomically. Layering must be reviewed (software-architect agent) because Python does not enforce it.
