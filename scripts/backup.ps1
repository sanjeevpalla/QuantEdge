# Back up the QuantEdge PostgreSQL database to .\backups (spec §20.2). Does not include .env.
# Usage:  .\scripts\backup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

$dir = Join-Path (Get-Location) "backups"
New-Item -ItemType Directory -Force $dir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$file = Join-Path $dir "quantedge_$stamp.dump"

# pg_dump custom format, written inside the container then copied out.
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/backup.dump'
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
docker compose cp postgres:/tmp/backup.dump $file
docker compose exec -T postgres rm -f /tmp/backup.dump

$size = [math]::Round((Get-Item $file).Length / 1MB, 2)
Write-Host "Backup written: $file ($size MB)"
