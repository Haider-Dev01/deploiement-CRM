# Campagne de fiabilité (phase 9) : injection de pannes aléatoires + mesure continue du service,
# puis calcul automatique de MTTF, MTTR, MTBF et disponibilité.
#
#  - Sonde : toutes les secondes, 3 fonctions critiques en parallèle (liste des clients, KPI,
#    opportunités). Le service est "UP" si les 3 répondent 200 en moins de 2,5 s.
#  - Pannes : à intervalles aléatoires (loi exponentielle de moyenne MeanIntervalSec, comme des
#    pannes réelles), un pod est tué BRUTALEMENT (--grace-period=0 --force = crash).
#  - Même -Seed = même séquence de pannes -> comparaison équitable entre deux configurations.
#
# Usage : reliability-campaign.ps1 -Label optimisee -DurationSec 450 -MeanIntervalSec 45 -Seed 2026
param(
    [string]$Label = "campagne",
    [int]$DurationSec = 450,
    [int]$MeanIntervalSec = 45,
    [int]$Seed = 2026,
    [string[]]$Sequence = @(),
    [int]$GapSec = 40
)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force "$root\rapports" | Out-Null
$probeFile = "$root\rapports\fiabilite-$Label-sonde.csv"
$t0 = Get-Date
$end = $t0.AddSeconds($DurationSec)

# ---------------------------------------------------------------- sonde (tâche parallèle)
$probe = Start-Job -ArgumentList $probeFile, $end -ScriptBlock {
    param($file, $end)
    Add-Type -AssemblyName System.Net.Http
    $client = New-Object System.Net.Http.HttpClient
    $client.Timeout = [TimeSpan]::FromMilliseconds(2500)
    $urls = "http://localhost:8080/api/customers", "http://localhost:8080/api/stats", "http://localhost:8080/api/opportunities"
    $out = New-Object System.Collections.Generic.List[string]
    $out.Add("ts,customers,stats,opportunities")
    while ((Get-Date) -lt $end) {
        $tick = Get-Date
        $tasks = $urls | ForEach-Object { $client.GetAsync($_) }
        $codes = foreach ($t in $tasks) { try { [int]$t.GetAwaiter().GetResult().StatusCode } catch { 0 } }
        $out.Add("$($tick.ToString('o')),$($codes -join ',')")
        $wait = 1000 - ((Get-Date) - $tick).TotalMilliseconds
        if ($wait -gt 0) { Start-Sleep -Milliseconds $wait }
    }
    [IO.File]::WriteAllLines($file, $out)
}

# ---------------------------------------------------------------- injecteur de pannes
$targets = @(   # (type, sélecteur, conteneur à tuer, poids)
    @("crash customer-service", "app.kubernetes.io/name=customer-service", "app", 3),
    @("crash api-gateway", "app.kubernetes.io/name=api-gateway", "app", 2),
    @("crash opportunity-service", "app.kubernetes.io/name=opportunity-service", "app", 2),
    @("crash analytics-service", "app.kubernetes.io/name=analytics-service", "app", 2),
    @("crash notification-service", "app.kubernetes.io/name=notification-service", "app", 1),
    @("crash redis", "app.kubernetes.io/name=redis", "redis", 1),
    @("crash sidecar Dapr customer", "app.kubernetes.io/name=customer-service", "daprd", 1)
)
# Vrai crash : SIGKILL du processus principal du conteneur, envoyé depuis le nœud (crictl)
function Kill-Container($pod, $container) {
    $p = kubectl get pod $pod -n crm -o json | ConvertFrom-Json
    $cs = $p.status.containerStatuses | Where-Object name -eq $container
    $cid = $cs.containerID -replace '^containerd://', ''
    $procId = docker exec $p.spec.nodeName crictl inspect --output go-template --template '{{.info.pid}}' $cid
    docker exec $p.spec.nodeName kill -9 $procId
    return [int]$cs.restartCount
}
$bag = foreach ($t in $targets) { for ($i = 0; $i -lt $t[3]; $i++) { ,$t } }
$rng = New-Object System.Random $Seed
$injections = New-Object System.Collections.Generic.List[object]

$Sequence = $Sequence | ForEach-Object { $_ -split "," } | Where-Object { $_ }
$seqIndex = 0
Start-Sleep 20   # période de référence sans panne
while ($true) {
    if ($Sequence) { if ($seqIndex -ge $Sequence.Count) { break }; $gap = $GapSec }
    else { $gap = [math]::Max(15, - $MeanIntervalSec * [math]::Log(1 - $rng.NextDouble())) }   # loi exponentielle
    if (((Get-Date).AddSeconds($gap + 45)) -gt $end) { break }                         # laisser le temps de réparer
    Start-Sleep -Seconds $gap
    if ($Sequence) { $t = $targets | Where-Object { $_[0] -eq $Sequence[$seqIndex] } | Select-Object -First 1; $seqIndex++ }
    else { $t = $bag[$rng.Next($bag.Count)] }
    $pods = (kubectl get pods -n crm -l $t[1] -o json | ConvertFrom-Json).items | Where-Object { -not $_.metadata.deletionTimestamp }
    if (-not $pods) { continue }
    $victim = @($pods)[$rng.Next(@($pods).Count)].metadata.name
    $tInj = Get-Date
    $before = Kill-Container $victim $t[2]
    # Réparation du COMPOSANT : le kubelet a redémarré le conteneur (compteur +1) ET il est de nouveau prêt
    do {
        Start-Sleep -Milliseconds 500
        $cs = (kubectl get pod $victim -n crm -o json | ConvertFrom-Json).status.containerStatuses | Where-Object name -eq $t[2]
        $okc = ([int]$cs.restartCount -gt $before) -and $cs.ready
    } until ($okc -or ((Get-Date) - $tInj).TotalSeconds -gt 180)
    $injections.Add([pscustomobject]@{ t = $tInj; type = $t[0]; pod = $victim; reparationComposant = [math]::Round(((Get-Date) - $tInj).TotalSeconds, 1) })
    Write-Host ("[{0}] +{1,4:N0}s  {2,-28} réparé (composant) en {3,5:N1} s" -f $Label, ($tInj - $t0).TotalSeconds, $t[0], $injections[-1].reparationComposant)
}
Receive-Job $probe -Wait | Out-Null; Remove-Job $probe

# ---------------------------------------------------------------- enregistrement + calcul
$injections | Export-Csv "$root\rapports\fiabilite-$Label-pannes.csv" -NoTypeInformation -Encoding UTF8
& (Join-Path $PSScriptRoot "reliability-analyze.ps1") -Label $Label
