# Phase 3 : déploiement du mini-CRM dans le cluster kind (idempotent, relançable)
# Usage : powershell -ExecutionPolicy Bypass -File infra\scripts\deploy-crm.ps1 [-Version 1.0.0] [-SkipImageLoad]
param([string]$Version = "1.0.0", [switch]$SkipImageLoad)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$k8s = "$root\infra\k8s"
$services = "api-gateway", "customer-service", "opportunity-service", "notification-service", "analytics-service"

kubectl config use-context kind-crm | Out-Null

Write-Host "== 1. Namespace (Pod Security restricted) + sécurité ==" -ForegroundColor Cyan
kubectl apply -f "$k8s\namespace.yaml"
# Identités, droits et pare-feu AVANT les pods (phase 7)
kubectl apply -f "$k8s\security\service-accounts.yaml" -f "$k8s\security\rbac.yaml" -f "$k8s\security\network-policies.yaml"
# Budget de ressources du namespace (phase 8)
kubectl apply -f "$k8s\planning\quota.yaml"

Write-Host "== 2. Secret Redis (généré une seule fois, jamais stocké dans le dépôt) ==" -ForegroundColor Cyan
if (-not (kubectl get secret redis-auth -n crm --ignore-not-found -o name)) {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $password = [Convert]::ToBase64String($bytes) -replace '[+/=]', ''
    kubectl create secret generic redis-auth -n crm --from-literal=redis-password=$password
} else { Write-Host "Secret déjà présent" }

Write-Host "== 3. Redis (StatefulSet + volume persistant) ==" -ForegroundColor Cyan
kubectl apply -f "$k8s\redis\redis.yaml"
kubectl rollout status statefulset/redis -n crm --timeout=180s

Write-Host "== 4. Composants, Configurations (ACL) et résilience Dapr ==" -ForegroundColor Cyan
kubectl apply -f "$k8s\dapr\"

if (-not $SkipImageLoad) {
    # Chaque service a sa propre version : on lit le tag dans son manifest (source de vérité)
    Write-Host "== 5. Chargement des images dans kind ==" -ForegroundColor Cyan
    foreach ($s in $services) {
        $image = (Select-String -Path "$k8s\apps\$s.yaml" -Pattern "image: (crm/\S+)").Matches[0].Groups[1].Value
        Write-Host $image; kind load docker-image $image --name crm | Out-Null
    }
}

Write-Host "== 6. Microservices + autoscaling ==" -ForegroundColor Cyan
kubectl apply -f "$k8s\apps\"
kubectl apply -f "$k8s\autoscaling\hpa.yaml"
# Maintenance (phase 8) : sauvegardes planifiées de Redis + budgets d'interruption (PDB)
kubectl apply -f "$k8s\maintenance\"
foreach ($s in $services) { kubectl rollout status deployment/$s -n crm --timeout=180s }

Write-Host "== 7. État final ==" -ForegroundColor Cyan
kubectl get pods,svc,pvc -n crm -o wide
Write-Host "`nCRM disponible sur http://localhost:8080" -ForegroundColor Green
