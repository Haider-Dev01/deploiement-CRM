# Phase 5 : installation de la supervision (idempotent)
# Prometheus + Grafana + Alertmanager (kube-prometheus-stack), Loki + Alloy (logs), Jaeger (traces)
$ErrorActionPreference = "Stop"
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$mon = "$root\infra\monitoring"

kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -

Write-Host "== Secret admin Grafana (mot de passe aléatoire, généré une seule fois) ==" -ForegroundColor Cyan
if (-not (kubectl get secret grafana-admin -n monitoring --ignore-not-found -o name)) {
    $bytes = New-Object byte[] 18; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $pw = [Convert]::ToBase64String($bytes) -replace '[+/=]', ''
    kubectl create secret generic grafana-admin -n monitoring --from-literal=admin-user=admin --from-literal=admin-password=$pw
}

helm repo add prometheus-community https://prometheus-community.github.io/helm-charts 2>$null | Out-Null
helm repo add grafana https://grafana.github.io/helm-charts 2>$null | Out-Null
helm repo update | Out-Null

Write-Host "== kube-prometheus-stack ==" -ForegroundColor Cyan
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack --version 96.11.1 `
    -n monitoring -f "$mon\kube-prometheus-stack-values.yaml" --wait --timeout 10m

Write-Host "== Loki ==" -ForegroundColor Cyan
helm upgrade --install loki grafana/loki --version 7.8.0 -n monitoring -f "$mon\loki-values.yaml" --wait --timeout 10m

Write-Host "== Alloy ==" -ForegroundColor Cyan
helm upgrade --install alloy grafana/alloy --version 1.17.0 -n monitoring -f "$mon\alloy-values.yaml" --wait --timeout 5m

Write-Host "== Jaeger ==" -ForegroundColor Cyan
kubectl apply -f "$mon\jaeger.yaml"
kubectl rollout status deploy/jaeger -n monitoring --timeout=180s

Write-Host "== Scraping Dapr, règles d'alerte, dashboards ==" -ForegroundColor Cyan
kubectl apply -f "$mon\podmonitors.yaml" -f "$mon\alert-rules.yaml"
kubectl apply -f "$mon\dashboards\"

kubectl get pods -n monitoring
$pw = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl get secret grafana-admin -n monitoring -o jsonpath='{.data.admin-password}')))
Write-Host "`nGrafana : http://localhost:3000  (admin / $pw)" -ForegroundColor Green
Write-Host "Jaeger  : http://localhost:9411" -ForegroundColor Green
Write-Host "Prometheus : kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 9090" -ForegroundColor Green
