<#
.SYNOPSIS
  TradeX reproducible PostgreSQL backup in pg_dump custom format.

.DESCRIPTION
  Writes a timestamped custom-format dump outside the Git repository and a
  SHA-256 checksum beside it. Never overwrites an existing backup. The password
  is taken from PGPASSWORD if already set, otherwise from the ignored local
  .env file in the repository root (DB_PASSWORD) when the host, port and user
  match the DB_* settings. It is handed to pg_dump through the child process
  environment only, never on the command line, and is never printed.

  Default backup directory: %USERPROFILE%\TradeX\backups\database (outside Git).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\db\backup.ps1 -Database tradex_test

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\db\backup.ps1 -Database backend_db -BackupDir D:\TradeXBackups
#>
[CmdletBinding()]
param(
    [string]$Database = "tradex_test",
    [string]$BackupDir = (Join-Path $env:USERPROFILE "TradeX\backups\database"),
    [string]$PGHost = "localhost",
    [int]$Port = 5432,
    [string]$UserName = "postgres",
    [string]$PgBin = "C:\Program Files\PostgreSQL\19\bin"
)

$ErrorActionPreference = "Stop"
$pgDump = Join-Path $PgBin "pg_dump.exe"
if (-not (Test-Path $pgDump)) { throw "pg_dump.exe not found at $pgDump. Pass -PgBin." }

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$backupDirFull = [System.IO.Path]::GetFullPath($BackupDir)
if ($backupDirFull.StartsWith($repoRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to write database dumps inside the Git repository ($repoRoot). Choose a directory outside it."
}

$password = $env:PGPASSWORD
$hadPassword = -not [string]::IsNullOrEmpty($password)
if (-not $hadPassword) {
    $envFile = Join-Path $repoRoot ".env"
    if (Test-Path $envFile) {
        $local = @{}
        foreach ($line in Get-Content $envFile) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
                $local[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
            }
        }
        if ($local.ContainsKey("DB_PASSWORD") -and
            $local["DB_HOST"] -eq $PGHost -and
            $local["DB_PORT"] -eq "$Port" -and
            $local["DB_USER"] -eq $UserName) {
            $password = $local["DB_PASSWORD"]
        }
    }
}
if ([string]::IsNullOrEmpty($password)) {
    throw "No PostgreSQL password available. Set PGPASSWORD in the process environment or use -PGHost/-Port/-UserName matching the local .env."
}

if (-not (Test-Path $backupDirFull)) { New-Item -ItemType Directory -Force -Path $backupDirFull | Out-Null }
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$backupFile = Join-Path $backupDirFull ("{0}_{1}.dump" -f $Database, $timestamp)
if (Test-Path $backupFile) { throw "Backup file already exists; refusing to overwrite: $backupFile" }

$previousPassword = $env:PGPASSWORD
$previousPgOptions = $env:PGOPTIONS
try {
    $env:PGPASSWORD = $password
    $env:PGOPTIONS = ""
    & $pgDump --format=custom --compress=6 --no-password --file=$backupFile --dbname=$Database --host=$PGHost --port=$Port --username=$UserName
    if ($LASTEXITCODE -ne 0) {
        if (Test-Path $backupFile) { Remove-Item -LiteralPath $backupFile -Force }
        throw "pg_dump failed with exit code $LASTEXITCODE. No backup file kept."
    }
}
finally {
    if ($hadPassword -or $null -ne $previousPassword) { $env:PGPASSWORD = $previousPassword } else { Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }
    if ($null -ne $previousPgOptions) { $env:PGOPTIONS = $previousPgOptions } else { Remove-Item Env:PGOPTIONS -ErrorAction SilentlyContinue }
}

$hash = Get-FileHash -Algorithm SHA256 -LiteralPath $backupFile
$checksumFile = "$backupFile.sha256"
if (Test-Path $checksumFile) { throw "Checksum file already exists; refusing to overwrite: $checksumFile" }
Set-Content -LiteralPath $checksumFile -Value ("{0}  {1}" -f $hash.Hash.ToLowerInvariant(), (Split-Path -Leaf $backupFile)) -Encoding ASCII
$size = (Get-Item -LiteralPath $backupFile).Length
Write-Output ("Backup written: {0} ({1} bytes)" -f $backupFile, $size)
Write-Output ("SHA-256: {0}" -f $hash.Hash.ToLowerInvariant())
Write-Output ("Checksum file: {0}" -f $checksumFile)
