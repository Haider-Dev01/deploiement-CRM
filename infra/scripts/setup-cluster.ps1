# Phase 1 : création de l'environnement complet (idempotent)
# Usage : powershell -ExecutionPolicy Bypass -File infra\scripts\setup-cluster.ps1
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

Write-Host "== 1. Vérification des outils ==" -ForegroundColor Cyan
foreach ($t in "docker", "kubectl", "kind", "helm", "dapr") {
    if (-not (Get-Command $t -ErrorAction SilentlyContinue)) { throw "$t introuvable" }
}

Write-Host "== 2. Cluster kind 'crm' ==" -ForegroundColor Cyan
if ((kind get clusters) -notcontains "crm") {
    kind create cluster --config "$root\infra\kind\kind-config.yaml" --wait 120s
} else { Write-Host "Cluster déjà présent" }
kubectl config use-context kind-crm
kubectl get nodes -o wide

Write-Host "== 3. Dapr (plan de contrôle) via Helm ==" -ForegroundColor Cyan
helm repo add dapr https://dapr.github.io/helm-charts/ 2>$null
helm repo update
helm upgrade --install dapr dapr/dapr --namespace dapr-system --create-namespace --wait --timeout 5m `
    -f "$root\infra\dapr\dapr-values.yaml"

Write-Host "== 4. Namespace applicatif ==" -ForegroundColor Cyan
kubectl apply -f "$root\infra\k8s\namespace.yaml"

Write-Host "== 5. Vérification ==" -ForegroundColor Cyan
dapr status -k
kubectl get pods -n dapr-system
