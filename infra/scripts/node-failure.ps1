# Simule la perte brutale d'un nœud kind (docker stop) et mesure l'impact sur le CRM.
# Usage : node-failure.ps1 -Node crm-worker -DownSec 420 -Label "defaut"
param([string]$Node = "crm-worker", [int]$DownSec = 420, [string]$Label = "")
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$probe = Join-Path $PSScriptRoot "probe.ps1"
$total = $DownSec + 90

"[$Label] placement initial :"
kubectl get pods -n crm -o custom-columns="POD:.metadata.name,NODE:.spec.nodeName" --no-headers

$jobs = @{
    "GET /api/customers (sync -> customer)" = Start-Job { param($p, $d) & $p -Url "http://localhost:8080/api/customers" -DurationSec $d -IntervalMs 250 } -ArgumentList $probe, $total
    "GET /api/stats (sync -> analytics)"    = Start-Job { param($p, $d) & $p -Url "http://localhost:8080/api/stats" -DurationSec $d -IntervalMs 250 } -ArgumentList $probe, $total
}
Start-Sleep 10
$t0 = Get-Date
docker stop $Node | Out-Null
"[$Label] $($t0.ToString('HH:mm:ss')) nœud $Node ARRÊTÉ"

$timeline = @(); $lastNode = ""; $lastPods = ""
while (((Get-Date) - $t0).TotalSeconds -lt $DownSec) {
    $el = [int]((Get-Date) - $t0).TotalSeconds
    $ns = ((kubectl get node $Node -o json 2>$null | ConvertFrom-Json).status.conditions | Where-Object type -eq 'Ready').status   # JSON : PowerShell 5.1 retire les guillemets du jsonpath
    if ($ns -ne $lastNode) { $timeline += "+${el}s  nœud Ready=$ns"; $lastNode = $ns }
    $pods = (kubectl get pods -n crm -o json | ConvertFrom-Json).items | Where-Object { $_.metadata.name -notlike "redis*" } |
        ForEach-Object { $r = @($_.status.containerStatuses | Where-Object ready).Count; "$($_.metadata.labels.'app.kubernetes.io/name')@$($_.spec.nodeName):$r/2$(if ($_.metadata.deletionTimestamp) {'(T)'})" } | Sort-Object
    $sig = $pods -join " "
    if ($sig -ne $lastPods) { $timeline += "+${el}s  $sig"; $lastPods = $sig }
    Start-Sleep 5
}
docker start $Node | Out-Null
"[$Label] +$([int]((Get-Date) - $t0).TotalSeconds)s nœud $Node REDÉMARRÉ"
$timeline
foreach ($k in $jobs.Keys) { "[$Label] $k : $((Receive-Job $jobs[$k] -Wait) | Select-Object -First 1)" }
Get-Job | Remove-Job -Force
