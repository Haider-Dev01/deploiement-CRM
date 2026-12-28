# Cycle de vie des microservices : démarrer, arrêter, mettre à l'échelle, état
# Exemples :
#   lifecycle.ps1 status
#   lifecycle.ps1 stop  -Service notification-service      (mémorise le nombre de réplicas)
#   lifecycle.ps1 start -Service notification-service      (restaure le nombre mémorisé)
#   lifecycle.ps1 scale -Service customer-service -Replicas 3
#   lifecycle.ps1 stop-all / start-all                     (libère / restaure toute la capacité)
param(
    [Parameter(Mandatory)][ValidateSet("status", "stop", "start", "scale", "stop-all", "start-all")][string]$Action,
    [string]$Service,
    [int]$Replicas = -1
)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ns = "crm"
$apps = "api-gateway", "customer-service", "opportunity-service", "notification-service", "analytics-service"
$memo = "crm.lifecycle/replicas-before-stop"

function Stop-Svc($name, $kind = "deployment") {
    $current = kubectl get $kind $name -n $ns -o jsonpath='{.spec.replicas}'
    if ([int]$current -gt 0) { kubectl annotate $kind $name -n $ns "$memo=$current" --overwrite | Out-Null }
    kubectl scale $kind $name -n $ns --replicas=0 | Out-Null
    Write-Host "arrêté : $name (réplicas mémorisés : $current)"
}

function Start-Svc($name, $kind = "deployment", [int]$count = -1) {
    if ($count -lt 0) {
        $saved = kubectl get $kind $name -n $ns -o jsonpath="{.metadata.annotations.crm\.lifecycle/replicas-before-stop}"
        $count = if ($saved) { [int]$saved } else { 1 }
    }
    kubectl scale $kind $name -n $ns --replicas=$count | Out-Null
    Write-Host "démarré : $name ($count réplica(s))"
}

switch ($Action) {
    "status" {
        kubectl get deploy,statefulset -n $ns -o custom-columns="NOM:.metadata.name,VOULUS:.spec.replicas,PRÊTS:.status.readyReplicas,IMAGE:.spec.template.spec.containers[0].image"
    }
    "stop"  { Stop-Svc $Service }
    "start" { Start-Svc $Service -count $Replicas; kubectl rollout status deployment/$Service -n $ns --timeout=120s | Out-Null }
    "scale" { kubectl scale deployment $Service -n $ns --replicas=$Replicas; kubectl rollout status deployment/$Service -n $ns --timeout=120s | Out-Null }
    "stop-all" {
        # Ordre : point d'entrée d'abord (plus de nouvelles requêtes), puis services, puis données
        foreach ($a in $apps) { Stop-Svc $a }
        Stop-Svc "redis" "statefulset"
    }
    "start-all" {
        # Ordre inverse : données d'abord, puis consommateurs, puis producteurs, puis point d'entrée
        Start-Svc "redis" "statefulset"; kubectl rollout status statefulset/redis -n $ns --timeout=120s | Out-Null
        foreach ($a in "notification-service", "analytics-service", "customer-service", "opportunity-service", "api-gateway") { Start-Svc $a }
        foreach ($a in $apps) { kubectl rollout status deployment/$a -n $ns --timeout=180s | Out-Null }
        Write-Host "CRM prêt : http://localhost:8080"
    }
}
