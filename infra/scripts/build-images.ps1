# Construit les images des microservices avec un tag de version (versionnement sémantique)
# Usage : powershell -File infra\scripts\build-images.ps1 -Version 1.0.0 [-Services customer-service,api-gateway] [-LoadKind]
param(
    [string]$Version = "1.0.0",
    [string[]]$Services = @("api-gateway", "customer-service", "opportunity-service", "notification-service", "analytics-service"),
    [switch]$LoadKind   # charge aussi les images dans le cluster kind (phase 3)
)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Services = $Services | ForEach-Object { $_ -split "," } | Where-Object { $_ }   # accepte "a,b" via -File

foreach ($svc in $Services) {
    $image = "crm/${svc}:$Version"
    Write-Host "== Build $image ==" -ForegroundColor Cyan
    docker build --build-arg APP_VERSION=$Version -t $image "$root\services\$svc"
    if ($LASTEXITCODE -ne 0) { throw "échec du build de $svc" }
    if ($LoadKind) { kind load docker-image $image --name crm }
}
docker images "crm/*" --format "table {{.Repository}}:{{.Tag}}`t{{.Size}}`t{{.CreatedSince}}"
