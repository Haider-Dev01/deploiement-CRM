# Maintenance planifiée d'un nœud SANS coupure (phase 8) : vidage, intervention, remise en service.
# Usage : maintenance-noeud.ps1 -Node crm-worker [-PauseSec 30]
# ATTENTION : le nœud qui porte Redis (volume local lié au nœud) ne peut pas être vidé sans
# coupure : Redis ne peut pas être déplacé. Sa maintenance se planifie dans une fenêtre annoncée.
param([Parameter(Mandatory)][string]$Node, [int]$PauseSec = 30)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
$mono = "opportunity-service", "notification-service", "analytics-service"

$redisNode = kubectl get pod redis-0 -n crm -o jsonpath='{.spec.nodeName}'
if ($redisNode -eq $Node) { throw "$Node porte Redis : maintenance impossible sans coupure (fenêtre de maintenance requise)." }

Write-Host "1. Services à 1 réplica passés à 2 (un par nœud)" -ForegroundColor Cyan
foreach ($d in $mono) { kubectl scale deploy/$d -n crm --replicas=2 | Out-Null }
foreach ($d in $mono) { kubectl rollout status deploy/$d -n crm --timeout=180s | Out-Null }

Write-Host "2. Nœud $Node : plus de nouveaux pods (cordon), puis évacuation en respectant les PDB (drain)" -ForegroundColor Cyan
# kubectl écrit des avertissements sur stderr : en PowerShell 5.1 avec "Stop", cela interrompait le script
# APRÈS le cordon mais AVANT le vidage (nœud bloqué à moitié) -> mode Continue pour cette commande
$ErrorActionPreference = "Continue"
kubectl drain $Node --ignore-daemonsets --delete-emptydir-data --timeout=300s 2>&1 | ForEach-Object { "$_" } | Select-String "evicting|drained|error" | ForEach-Object { "   $_" }
if ($LASTEXITCODE -ne 0) { kubectl uncordon $Node | Out-Null; throw "Vidage échoué : nœud remis en service" }
$ErrorActionPreference = "Stop"

Write-Host "3. Intervention de maintenance simulée ($PauseSec s)" -ForegroundColor Cyan
Start-Sleep $PauseSec

Write-Host "4. Remise en service du nœud (uncordon) et retour à 1 réplica" -ForegroundColor Cyan
kubectl uncordon $Node | Out-Null
foreach ($d in $mono) { kubectl scale deploy/$d -n crm --replicas=1 | Out-Null }
Write-Host "Maintenance terminée." -ForegroundColor Green
