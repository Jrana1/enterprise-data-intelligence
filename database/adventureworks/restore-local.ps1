<#
.SYNOPSIS
    Restores the Microsoft AdventureWorks2022 sample into a local (non-Docker) SQL Server instance.

.DESCRIPTION
    Downloads AdventureWorks2022.bak from Microsoft's official sql-server-samples release (if not
    already present next to this script), grants the SQL Server service account read access to it
    and restores it with Windows authentication. Requires sysadmin (or dbcreator) on the instance.

.EXAMPLE
    .\database\adventureworks\restore-local.ps1
    .\database\adventureworks\restore-local.ps1 -Server "localhost\SQLEXPRESS" -Replace
#>
[CmdletBinding()]
param(
    [string]$Server = "localhost",
    [string]$Database = "AdventureWorks2022",
    [switch]$Replace
)

$ErrorActionPreference = "Stop"
$backupUrl = "https://github.com/Microsoft/sql-server-samples/releases/download/adventureworks/AdventureWorks2022.bak"
$backupFile = Join-Path $PSScriptRoot "AdventureWorks2022.bak"

if (-not (Get-Command sqlcmd -ErrorAction SilentlyContinue)) {
    throw "sqlcmd was not found. Install the SQL Server command-line tools first."
}

function Invoke-Sql([string]$Query) {
    $output = sqlcmd -S $Server -E -b -h -1 -W -Q "SET NOCOUNT ON; $Query"
    if ($LASTEXITCODE -ne 0) { throw "sqlcmd failed: $output" }
    return $output
}

$exists = Invoke-Sql "SELECT COUNT(*) FROM sys.databases WHERE name = N'$Database';"
if ([int]($exists | Select-Object -First 1) -gt 0 -and -not $Replace) {
    Write-Host "Database '$Database' already exists on '$Server'. Use -Replace to restore over it."
    return
}

if (-not (Test-Path $backupFile)) {
    Write-Host "Downloading $backupUrl ..."
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $backupUrl -OutFile $backupFile -UseBasicParsing
}

# The restore is performed by the SQL Server service account, not by the current user.
$serviceAccount = Invoke-Sql "SELECT TOP 1 service_account FROM sys.dm_server_services WHERE servicename LIKE 'SQL Server (%';"
$serviceAccount = ($serviceAccount | Select-Object -First 1).Trim()
if ($serviceAccount) {
    icacls $backupFile /grant "${serviceAccount}:(R)" | Out-Null
}

$dataDir = (Invoke-Sql "SELECT CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS nvarchar(400));" | Select-Object -First 1).Trim()
$logDir = (Invoke-Sql "SELECT CAST(SERVERPROPERTY('InstanceDefaultLogPath') AS nvarchar(400));" | Select-Object -First 1).Trim()

$fileList = sqlcmd -S $Server -E -b -h -1 -W -s "|" -Q "SET NOCOUNT ON; RESTORE FILELISTONLY FROM DISK = N'$backupFile';"
if ($LASTEXITCODE -ne 0) { throw "Could not read backup file list: $fileList" }

$moves = foreach ($line in $fileList) {
    $columns = $line -split "\|"
    if ($columns.Count -lt 3) { continue }
    $logicalName = $columns[0].Trim()
    $type = $columns[2].Trim()
    $target = if ($type -eq "L") { Join-Path $logDir "${Database}_log.ldf" } else { Join-Path $dataDir "$Database.mdf" }
    "MOVE N'$logicalName' TO N'$target'"
}
if (-not $moves) { throw "Backup file list was empty." }

$options = @($moves) + @("RECOVERY", "STATS = 25")
if ($Replace) { $options += "REPLACE" }

Write-Host "Restoring '$Database' on '$Server' ..."
Invoke-Sql "RESTORE DATABASE [$Database] FROM DISK = N'$backupFile' WITH $($options -join ', ');" | Write-Host

$tables = Invoke-Sql "SELECT COUNT(*) FROM [$Database].sys.tables;"
Write-Host "Restored '$Database' with $(($tables | Select-Object -First 1).Trim()) tables."
