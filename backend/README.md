# Backend

FastAPI + LangGraph backend for the Enterprise Data Intelligence Platform.

## Local development

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --reload --port 8000
```

## Quality gates

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe --cov
```

Configuration is environment-driven (prefix `EDI_`, nested delimiter `__`); see the root
[`.env.example`](../.env.example). Architecture: [docs/architecture](../docs/architecture/overview.md).
