# Pilote l'injection de pannes sur TOUS les pods d'un service (port admin 9000, via kubectl exec)
# Exemples :
#   chaos.ps1 -Service customer-service -DelayMs 2000
#   chaos.ps1 -Service customer-service -ErrorRate 0.3
#   chaos.ps1 -Service customer-service -CrashBeforePublish
#   chaos.ps1 -Service notification-service -ErrorRate 1
#   chaos.ps1 -Service customer-service -Reset
param(
    [Parameter(Mandatory)][ValidateSet("customer-service", "notification-service")][string]$Service,
    [int]$DelayMs = 0,
    [double]$ErrorRate = 0,
    [switch]$CrashBeforePublish,
    [switch]$Reset
)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
if ($Reset) { $DelayMs = 0; $ErrorRate = 0; $CrashBeforePublish = $false }
$body = @{ delayMs = $DelayMs; errorRate = $ErrorRate; crashBeforePublish = [bool]$CrashBeforePublish } | ConvertTo-Json -Compress
# Encodage base64 : évite les guillemets, mal transmis aux exécutables natifs par PowerShell 5.1
$b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($body))

# Pods actifs uniquement (on exclut ceux en cours d'arrêt : deletionTimestamp positionné)
$pods = (kubectl get pods -n crm -l "app.kubernetes.io/name=$Service" -o json | ConvertFrom-Json).items | Where-Object { -not $_.metadata.deletionTimestamp -and $_.status.phase -eq 'Running' } | ForEach-Object { $_.metadata.name }
foreach ($pod in $pods) {
    if ($Service -eq "customer-service") {
        $code = "import base64,urllib.request; r = urllib.request.urlopen(urllib.request.Request('http://localhost:9000/chaos', data=base64.b64decode('$b64'), method='POST')); print(r.read().decode())"
        $out = kubectl exec -n crm $pod -c app -- python -c $code
    } else {
        $js = "fetch('http://localhost:9000/chaos',{method:'POST',headers:{'Content-Type':'application/json'},body:Buffer.from('$b64','base64').toString()}).then(r=>r.text()).then(console.log)"
        $out = kubectl exec -n crm $pod -c app -- node -e $js
    }
    Write-Host "$pod -> $out"
}
