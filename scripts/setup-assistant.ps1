<#
.SYNOPSIS
  Provision Azure AI Search, Document Intelligence and Content Safety, write their settings into
  backend/.env and ingest the knowledge base.

.DESCRIPTION
  1. terraform apply limited to the AI resources (search service, Document Intelligence, Content
     Safety for Prompt Shields, the backend identity's roles on Search and Content Safety). The
     container apps are NOT touched, so running images are never replaced. Terraform shows the
     plan and asks for confirmation.
  2. Reads endpoints and keys from Terraform outputs and writes them into backend/.env
     (git-ignored). Secrets are never printed.
  3. Ingests the corpus: Markdown/text only by default (fast, no Document Intelligence quota);
     -AllDocuments also extracts PDFs/Office files (DI free tier for pages 1-2, Docling for the
     rest; needs `pip install -e ".[ingestion]"` and can take an hour or more).

  Requirements: az login (subscription Owner, for the role assignment), Terraform,
  infra/terraform/backend.hcl, backend/.venv. Basic search is billed monthly.

.EXAMPLE
  .\scripts\setup-assistant.ps1
  .\scripts\setup-assistant.ps1 -SkipApply -AllDocuments
  .\scripts\setup-assistant.ps1 -SearchLocation westeurope -DocumentIntelligenceLocation westeurope
#>
[CmdletBinding()]
param(
    [switch]$SkipApply,
    [switch]$SkipIngest,
    [switch]$AllDocuments,
    [switch]$AutoApprove,
    [string]$SearchLocation,
    [string]$DocumentIntelligenceLocation,
    [ValidateSet('SALES', 'HR', 'PURCHASING')]
    [string[]]$Departments
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TerraformDir = Join-Path $RepoRoot 'infra\terraform'
$BackendDir = Join-Path $RepoRoot 'backend'
$EnvFile = Join-Path $BackendDir '.env'
$Python = Join-Path $BackendDir '.venv\Scripts\python.exe'
$Corpus = Join-Path $RepoRoot 'knowledge_base\public_corpus\downloads'

function Set-EnvValues {
    <# Upserts KEY=value lines in a .env file (UTF-8 without BOM), leaving other lines intact. #>
    param([string]$Path, [System.Collections.Specialized.OrderedDictionary]$Values)
    $lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path $Path) {
        foreach ($line in [System.IO.File]::ReadAllLines($Path)) { $lines.Add($line) }
    }
    foreach ($key in $Values.Keys) {
        $entry = "$key=$($Values[$key])"
        $index = -1
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match "^\s*#?\s*$([regex]::Escape($key))=") { $index = $i; break }
        }
        if ($index -ge 0) { $lines[$index] = $entry } else { $lines.Add($entry) }
    }
    [System.IO.File]::WriteAllLines($Path, $lines, (New-Object System.Text.UTF8Encoding($false)))
}

function Invoke-Checked {
    param([string]$Description, [scriptblock]$Command)
    Write-Host "==> $Description" -ForegroundColor Cyan
    # Native tools write warnings/logs to stderr; Windows PowerShell 5.1 turns those into errors
    # under 'Stop'. Success is decided by the exit code only.
    $ErrorActionPreference = 'Continue'
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Description failed (exit code $LASTEXITCODE)" }
}

function Get-TerraformOutput {
    param([string]$Name)
    $ErrorActionPreference = 'Continue'
    $value = & terraform "-chdir=$TerraformDir" output -raw $Name 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $value) {
        throw "Terraform output '$Name' is missing; run without -SkipApply first."
    }
    return $value
}

function Invoke-Main {
    foreach ($tool in 'az', 'terraform') {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            throw "$tool is not installed or not on PATH"
        }
    }
    if (-not (Test-Path $Python)) { throw "backend\.venv not found; see docs\development\setup.md section 3" }
    $ErrorActionPreference = 'Continue'
    $account = az account show --query "{name:name, id:id}" -o json 2>$null | ConvertFrom-Json
    $ErrorActionPreference = 'Stop'
    if (-not $account) { throw "Not signed in to Azure; run: az login" }
    Write-Host "Azure subscription: $($account.name)"
    $env:ARM_SUBSCRIPTION_ID = $account.id

    if (-not $SkipApply) {
        if (-not (Test-Path (Join-Path $TerraformDir 'backend.hcl'))) {
            throw "infra\terraform\backend.hcl missing; copy backend.hcl.example and fill it in"
        }
        Invoke-Checked 'terraform init' {
            # Quoted: Windows PowerShell 5.1 splits unquoted "-x=a.b" arguments at the dot.
            terraform "-chdir=$TerraformDir" init '-input=false' '-backend-config=backend.hcl' | Out-Host
        }
        # Image variables are required by the configuration but unused by these targets.
        $applyArgs = @(
            "-chdir=$TerraformDir", 'apply', '-input=false', '-var-file=env/dev.tfvars',
            '-var', 'backend_image=unused', '-var', 'frontend_image=unused',
            '-target=azurerm_search_service.main',
            '-target=azurerm_cognitive_account.document_intelligence',
            '-target=azurerm_role_assignment.apps_search_reader',
            '-target=azurerm_cognitive_account.content_safety',
            '-target=azurerm_role_assignment.apps_content_safety_user'
        )
        if ($SearchLocation) { $applyArgs += @('-var', "search_location=$SearchLocation") }
        if ($DocumentIntelligenceLocation) {
            $applyArgs += @('-var', "document_intelligence_location=$DocumentIntelligenceLocation")
        }
        if ($AutoApprove) { $applyArgs += '-auto-approve' }
        Invoke-Checked 'terraform apply (AI resources only)' { terraform @applyArgs | Out-Host }
    }

    Write-Host '==> Writing Azure settings to backend\.env (values not shown)' -ForegroundColor Cyan
    $values = [ordered]@{
        'EDI_SEARCH__ENDPOINT'                         = Get-TerraformOutput 'search_endpoint'
        'EDI_SEARCH__API_KEY'                          = Get-TerraformOutput 'search_admin_key'
        'EDI_SEARCH__SEMANTIC_CONFIGURATION'           = 'edi-semantic'
        'EDI_DOCUMENT_INTELLIGENCE__ENDPOINT'          = Get-TerraformOutput 'document_intelligence_endpoint'
        'EDI_DOCUMENT_INTELLIGENCE__API_KEY'           = Get-TerraformOutput 'document_intelligence_key'
        'EDI_DOCUMENT_INTELLIGENCE__MAX_PAGES'         = '2'
        'EDI_DOCUMENT_INTELLIGENCE__MAX_REQUEST_BYTES' = '4194304'
        'EDI_CONTENT_SAFETY__ENDPOINT'                 = Get-TerraformOutput 'content_safety_endpoint'
        'EDI_CONTENT_SAFETY__API_KEY'                  = Get-TerraformOutput 'content_safety_key'
    }
    Set-EnvValues -Path $EnvFile -Values $values
    Write-Host "    updated: $($values.Keys -join ', ')"

    if ($SkipIngest) { return }
    if (-not (Test-Path (Join-Path $Corpus 'metadata'))) {
        throw "No corpus at $Corpus; run knowledge_base\scripts\download_public_corpus.py first"
    }
    $ingestArgs = @('-m', 'app.rag.ingestion.ingest_corpus', $Corpus)
    if (-not $AllDocuments) { $ingestArgs += '--local-only' }
    if ($Departments) { $ingestArgs += @('--departments') + $Departments }

    Push-Location $BackendDir
    try {
        $env:PYTHONIOENCODING = 'utf-8'
        if ($AllDocuments) {
            $ErrorActionPreference = 'Continue'
            & $Python -c 'import docling' 2>$null
            $ErrorActionPreference = 'Stop'
            if ($LASTEXITCODE -ne 0) {
                throw 'Docling missing; in backend\ run: .\.venv\Scripts\python.exe -m pip install -e ".[dev,ingestion]"'
            }
        }
        Invoke-Checked 'ingestion dry run (extract + chunk)' { & $Python @ingestArgs --dry-run | Out-Host }
        Invoke-Checked 'ingestion (embed + index)' { & $Python @ingestArgs | Out-Host }
    }
    finally {
        Pop-Location
    }
    Write-Host 'Done. Start the backend and look for the log line "Assistant ready".' -ForegroundColor Green
}

if ($MyInvocation.InvocationName -ne '.') { Invoke-Main }
