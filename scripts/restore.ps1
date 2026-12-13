# Restore a backup made by backup.ps1 (Windows). Destructive: prompts CONFIRM.
param([Parameter(Mandatory=$true)][string]$BackupDir)
$dump = Join-Path $BackupDir "db.sql"
if (-not (Test-Path $dump)) { Write-Error "No db.sql in $BackupDir"; exit 1 }
$answer = Read-Host "Restore $dump into the netcomply database? Type CONFIRM"
if ($answer -ne "CONFIRM") { Write-Host "Aborted."; exit 1 }
Get-Content $dump -Raw | docker compose exec -T db psql -U netcomply -d netcomply -v ON_ERROR_STOP=1
Write-Host "Restore complete. Ensure NETCOMPLY_SECRET_ENCRYPTION_KEY in .env matches the backup, then: docker compose up -d --build"
