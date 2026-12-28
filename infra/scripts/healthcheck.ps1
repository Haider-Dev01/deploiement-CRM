# Contrôle de santé quotidien du CRM (phase 8, exploitation) : un rapport en une commande.
# Usage : healthcheck.ps1            -> affiche le rapport et l'enregistre dans rapports/sante-<date>.md
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$lines = New-Object System.Collections.Generic.List[string]
$worst = 0
function Add($niveau, $controle, $detail) {
    $icone = @{ 0 = "OK"; 1 = "ATTENTION"; 2 = "CRITIQUE" }[$niveau]
    $script:worst = [math]::Max($script:worst, $niveau)
    $script:lines.Add("| $icone | $controle | $detail |")
}

# --- Prometheus (port-forward temporaire) ---
$pf = Start-Process kubectl -ArgumentList "port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 19090:9090" -WindowStyle Hidden -PassThru
$deadline = (Get-Date).AddSeconds(20)
do { Start-Sleep 1; try { Invoke-RestMethod "http://localhost:19090/-/ready" -TimeoutSec 2 | Out-Null; $prom = $true } catch { $prom = $false } } until ($prom -or (Get-Date) -gt $deadline)
function Q($expr) { (Invoke-RestMethod "http://localhost:19090/api/v1/query?query=$([uri]::EscapeDataString($expr))").data.result }

# 1. Nœuds
$nodes = (kubectl get nodes -o json | ConvertFrom-Json).items
$notReady = @($nodes | Where-Object { ($_.status.conditions | Where-Object type -eq Ready).status -ne "True" })
Add $(if ($notReady) { 2 } else { 0 }) "Nœuds" "$($nodes.Count - $notReady.Count)/$($nodes.Count) prêts $(if ($notReady) { '— KO : ' + ($notReady.metadata.name -join ', ') })"

# 2. Déploiements
$deps = (kubectl get deploy,statefulset -n crm -o json | ConvertFrom-Json).items
foreach ($d in $deps) {
    $want = [int]$d.spec.replicas; $ready = [int]$d.status.readyReplicas
    $img = ($d.spec.template.spec.containers[0].image -split ':')[-1]
    Add $(if ($ready -eq 0 -and $want -gt 0) { 2 } elseif ($ready -lt $want) { 1 } else { 0 }) "$($d.metadata.name)" "$ready/$want prêts · v$img"
}

# 3. Redémarrages (24 h)
$pods = (kubectl get pods -n crm -o json | ConvertFrom-Json).items
$restarts = ($pods.status.containerStatuses.restartCount | Measure-Object -Sum).Sum
Add $(if ($restarts -gt 5) { 1 } else { 0 }) "Redémarrages de conteneurs" "$restarts au total sur $($pods.Count) pods"

# 4. Autoscaling et quota
foreach ($h in (kubectl get hpa -n crm -o json | ConvertFrom-Json).items) {
    $atMax = $h.status.currentReplicas -ge $h.spec.maxReplicas
    Add $(if ($atMax) { 1 } else { 0 }) "HPA $($h.metadata.name)" "$($h.status.currentReplicas) réplicas (min $($h.spec.minReplicas), max $($h.spec.maxReplicas))"
}
$q = (kubectl get resourcequota budget-crm -n crm -o json | ConvertFrom-Json).status
function Pct($used, $hard) {
    function N($v) { if ($v -match '^(\d+(\.\d+)?)m$') { [double]$matches[1] / 1000 } elseif ($v -match '^(\d+)Mi$') { [double]$matches[1] } elseif ($v -match '^(\d+)Gi$') { [double]$matches[1] * 1024 } else { [double]$v } }
    [math]::Round(100 * (N $used) / (N $hard))
}
$cpuPct = Pct $q.used.'requests.cpu' $q.hard.'requests.cpu'; $memPct = Pct $q.used.'requests.memory' $q.hard.'requests.memory'
Add $(if ([math]::Max($cpuPct, $memPct) -gt 85) { 1 } else { 0 }) "Quota budget-crm" "CPU réservé $cpuPct % · mémoire réservée $memPct % · pods $($q.used.pods)/$($q.hard.pods)"

# 5. Sauvegardes
$cj = kubectl get cronjob redis-backup -n crm -o json | ConvertFrom-Json
$jobs = (kubectl get jobs -n crm -o json | ConvertFrom-Json).items | Where-Object { $_.metadata.name -like "redis-backup*" -and $_.status.succeeded -ge 1 }
$last = ($jobs | ForEach-Object { [datetime]$_.status.completionTime } | Sort-Object -Descending | Select-Object -First 1)
$age = if ($last) { [math]::Round(((Get-Date) - $last).TotalHours, 1) } else { 999 }
Add $(if ($age -gt 7) { 2 } else { 0 }) "Dernière sauvegarde Redis" "il y a $age h (RPO cible 6 h) · prochaine planifiée : $($cj.spec.schedule)"
$export = Get-ChildItem "$root\backups" -Filter "dump-*.rdb" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$exportAge = if ($export) { [math]::Round(((Get-Date) - $export.LastWriteTime).TotalHours, 1) } else { 999 }
Add $(if ($exportAge -gt 24) { 1 } else { 0 }) "Dernier export hors cluster" $(if ($export) { "$($export.Name) (il y a $exportAge h)" } else { "aucun : lancer backup-export.ps1" })

# 6. Indicateurs Prometheus
if ($prom) {
    $firing = @(Q 'ALERTS{alertstate="firing", alertname=~"CRM.*"}')
    Add $(if ($firing | Where-Object { $_.metric.severity -eq "critical" }) { 2 } elseif ($firing) { 1 } else { 0 }) "Alertes CRM actives" $(if ($firing) { ($firing | ForEach-Object { $_.metric.alertname }) -join ", " } else { "aucune" })
    $lag = (Q 'sum(redis_stream_group_lag)')[0].value[1]
    Add $(if ([double]$lag -gt 0) { 1 } else { 0 }) "Messages en attente (lag)" "$lag"
    $mem = [math]::Round(100 * [double](Q 'redis_memory_used_bytes / redis_memory_max_bytes')[0].value[1], 1)
    Add $(if ($mem -gt 80) { 2 } elseif ($mem -gt 60) { 1 } else { 0 }) "Mémoire Redis" "$mem % de maxmemory"
    $days = [math]::Round([double](Q '(max(dapr_sentry_issuercert_expiry_timestamp) - time()) / 86400')[0].value[1])
    Add $(if ($days -lt 30) { 2 } elseif ($days -lt 90) { 1 } else { 0 }) "Certificat racine mTLS" "expire dans $days jours"
} else { Add 1 "Prometheus" "injoignable : indicateurs non vérifiés" }
Stop-Process -Id $pf.Id -ErrorAction SilentlyContinue

# 7. Test fonctionnel
try { $h = Invoke-RestMethod http://localhost:8080/api/health -TimeoutSec 5; $down = @($h.PSObject.Properties | Where-Object { $_.Value.status -ne "UP" }).Name } catch { $down = @("api-gateway") }
Add $(if ($down) { 2 } else { 0 }) "Test fonctionnel (gateway → 4 services)" $(if ($down) { "KO : $($down -join ', ')" } else { "tous UP" })

$verdict = @{ 0 = "SAIN"; 1 = "À SURVEILLER"; 2 = "INCIDENT" }[$worst]
$report = @("# Rapport de santé du CRM — $(Get-Date -Format 'dd/MM/yyyy HH:mm')", "", "**Verdict : $verdict**", "", "| État | Contrôle | Détail |", "|---|---|---|") + $lines
New-Item -ItemType Directory -Force "$root\rapports" | Out-Null
$file = "$root\rapports\sante-$(Get-Date -Format 'yyyyMMdd-HHmm').md"
[IO.File]::WriteAllLines($file, $report, (New-Object Text.UTF8Encoding $false))
$report | ForEach-Object { $_ }
"`nRapport enregistré : $file"
