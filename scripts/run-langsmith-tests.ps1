<#
.SYNOPSIS
    Runs the backend tests marked `langsmith` and logs them to LangSmith as a test suite.

.DESCRIPTION
    Reads EDI_LANGSMITH__API_KEY (and optional EDI_LANGSMITH__ENDPOINT) from backend/.env for this
    process only and runs `pytest -m langsmith`. Each run appears in LangSmith under
    Datasets & Experiments as an experiment of the dataset named by -Suite. The tests use fake
    models and data, so nothing sensitive is uploaded. Without this script tracking is off.

.EXAMPLE
    .\scripts\run-langsmith-tests.ps1
#>
param(
    [string]$Suite = "edi-backend-evaluation-tests"
)

$ErrorActionPreference = "Stop"
$backend = Join-Path $PSScriptRoot "..\backend"
$envFile = Join-Path $backend ".env"
if (-not (Test-Path $envFile)) { throw "backend/.env not found" }

$values = @{}
foreach ($line in Get-Content $envFile) {
    if ($line -match '^\s*(EDI_LANGSMITH__API_KEY|EDI_LANGSMITH__ENDPOINT)\s*=\s*(.+?)\s*$') {
        $values[$Matches[1]] = $Matches[2]
    }
}
if (-not $values["EDI_LANGSMITH__API_KEY"]) { throw "EDI_LANGSMITH__API_KEY is not set in backend/.env" }

$env:LANGSMITH_API_KEY = $values["EDI_LANGSMITH__API_KEY"]
if ($values["EDI_LANGSMITH__ENDPOINT"]) { $env:LANGSMITH_ENDPOINT = $values["EDI_LANGSMITH__ENDPOINT"] }
$env:LANGSMITH_TEST_SUITE = $Suite
Remove-Item Env:LANGSMITH_TEST_TRACKING -ErrorAction SilentlyContinue

Push-Location $backend
try {
    & .\.venv\Scripts\pytest.exe -m langsmith -q
    $code = $LASTEXITCODE
} finally {
    Pop-Location
    Remove-Item Env:LANGSMITH_API_KEY, Env:LANGSMITH_ENDPOINT, Env:LANGSMITH_TEST_SUITE -ErrorAction SilentlyContinue
}
exit $code
