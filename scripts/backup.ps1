# Backup the Postgres data (logical dump) + encryption key note (Windows).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\backup.ps1 [output_dir]
param([string]$OutDir = "")
if (-not $OutDir) {
  $OutDir = Join-Path ".\backups" (Get-Date -Format "yyyyMMdd-HHmmss")
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Write-Host "Dumping database to $OutDir\db.sql ..."
# Use cmd redirection via docker compose output file to keep SQL bytes exact.
docker compose exec -T db pg_dump -U netcomply -d netcomply --clean --if-exists | Out-File -Encoding utf8 (Join-Path $OutDir "db.sql")
if (Test-Path .env) {
  $line = Select-String -Path .env -Pattern '^NETCOMPLY_SECRET_ENCRYPTION_KEY=' | Select-Object -First 1
  if ($line) {
    $line.Line | Out-File -Encoding ascii (Join-Path $OutDir "encryption-key.env")
    Write-Host "Encryption key written to $OutDir\encryption-key.env (keep OFF this machine, never commit)."
  } else {
    Write-Warning "NETCOMPLY_SECRET_ENCRYPTION_KEY not found in .env."
  }
}
Write-Host "Backup complete: $OutDir"
