# Restore a backup made by backup.ps1. This REPLACES the current database contents.
# Usage:  .\scripts\restore.ps1 -File .\backups\quantedge_20261220_120000.dump
param([Parameter(Mandatory = $true)][string]$File)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path $File)) { throw "Backup file not found: $File" }
$answer = Read-Host "This replaces the QuantEdge database with $File. Type RESTORE to continue"
if ($answer -ne "RESTORE") { Write-Host "Cancelled."; exit 1 }

docker compose stop backend-api worker scheduler
docker compose cp $File postgres:/tmp/restore.dump
# TimescaleDB needs pre/post restore hooks around pg_restore.
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT timescaledb_pre_restore();" && pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner /tmp/restore.dump; psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT timescaledb_post_restore();"'
docker compose exec -T postgres rm -f /tmp/restore.dump
docker compose start backend-api worker scheduler
Write-Host "Restore finished. Check http://localhost:8080/health"
