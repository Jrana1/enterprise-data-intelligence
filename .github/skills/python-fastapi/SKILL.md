---
name: python-fastapi
description: Conventions for writing backend Python 3.12 / FastAPI code in this repo - settings, dependencies, auth, error envelope, typing, async I/O and tests. Use when adding or changing API endpoints, services or backend configuration.
---

# Python & FastAPI development

## Structure
- App factory: `backend/app/main.py:create_app(settings, verifier)` — tests inject both.
- Routers in `app/api/routes/<area>.py`, included in `create_app`. Prefix business routes `/api/v1`.
- Settings: add fields to `app/config.py` (Pydantic, env prefix `EDI_`, nested `__`), document
  in `.env.example`. Never default model names, endpoints or secrets in code. Secrets → `SecretStr`.

## Endpoint recipe
```python
@router.get("/sales/kpis", response_model=list[KpiValue])
async def sales_kpis(
    principal: Annotated[Principal, Depends(require_permissions(Permission.SALES_READ))],
    service: Annotated[DashboardService, Depends(get_dashboard_service)],
) -> list[KpiValue]:
    return await service.sales_kpis(principal)
```
- Always authenticate (`CurrentPrincipal`/`require_permissions`) except `/health/*`.
- Pass the `Principal` down; services re-check authorization (defence in depth).
- Request/response bodies are Pydantic models with constraints (`Field(max_length=...)`).
- Raise `HTTPException` with generic messages; the global handler builds
  `{"error": {"code", "message", "request_id"}}`. Never return exception text or SQL errors.

## Code rules
- `mypy --strict` clean for `app/`; absolute imports; ruff (line length 100).
- Async all the way; wrap unavoidable blocking calls with `run_in_threadpool`.
- Log with `logging.getLogger(__name__)` and `extra={...}`; never log tokens, prompts with PII,
  or secrets. Request ID is attached automatically.

## Tests
- `tests/api`: use the `client` and `make_token(roles)` fixtures from `tests/conftest.py`.
- For each endpoint: 401 without token, 403 without permission, happy path, validation error.
- Run: `.\.venv\Scripts\pytest.exe -q` and `.\.venv\Scripts\mypy.exe app tests` from `backend/`.
