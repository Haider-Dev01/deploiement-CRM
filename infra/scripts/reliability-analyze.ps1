# Analyse d'une campagne de fiabilité (phase 9) à partir des fichiers enregistrés :
#   rapports/fiabilite-<label>-sonde.csv  (1 mesure / s des 3 fonctions critiques)
#   rapports/fiabilite-<label>-pannes.csv (pannes injectées et réparation des composants)
# Usage : reliability-analyze.ps1 -Label optimisee [-MergeSec 5] [-WarmupSec 5]
param([Parameter(Mandatory)][string]$Label, [int]$MergeSec = 5, [int]$WarmupSec = 5)
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$raw = Import-Csv "$root\rapports\fiabilite-$Label-sonde.csv"
$injections = @(Import-Csv "$root\rapports\fiabilite-$Label-pannes.csv" -ErrorAction SilentlyContinue | ForEach-Object { $_.t = [datetime]$_.t; $_.reparationComposant = [double]$_.reparationComposant; $_ })
$start = ([datetime]$raw[0].ts).AddSeconds($WarmupSec)
$samples = $raw | Where-Object { ([datetime]$_.ts) -gt $start } | ForEach-Object {
    [pscustomobject]@{ t = [datetime]$_.ts; up = ($_.customers -eq "200" -and $_.stats -eq "200" -and $_.opportunities -eq "200"); c = $_.customers; s = $_.stats; o = $_.opportunities }
}
$total = ($samples[-1].t - $samples[0].t).TotalSeconds

# 1. Coupures brutes (échantillons consécutifs en échec)
$raw_eps = New-Object System.Collections.Generic.List[object]; $cur = $null
foreach ($s in $samples) {
    if (-not $s.up) {
        if (-not $cur) { $cur = [pscustomobject]@{ debut = $s.t; fin = $null; fonctions = @{}; arret = 0.0 } }
        if ($s.c -ne "200") { $cur.fonctions["clients"] = 1 }; if ($s.s -ne "200") { $cur.fonctions["KPI"] = 1 }; if ($s.o -ne "200") { $cur.fonctions["opportunités"] = 1 }
    } elseif ($cur) { $cur.fin = $s.t; $cur.arret = ($cur.fin - $cur.debut).TotalSeconds; $raw_eps.Add($cur); $cur = $null }
}
if ($cur) { $cur.fin = $samples[-1].t; $cur.arret = ($cur.fin - $cur.debut).TotalSeconds; $raw_eps.Add($cur) }

# 2. Regroupement en INCIDENTS : des coupures séparées de moins de MergeSec = une seule défaillance
#    (un service qui oscille pendant son redémarrage n'a subi qu'une panne)
$incidents = New-Object System.Collections.Generic.List[object]
foreach ($e in $raw_eps) {
    if ($incidents.Count -and ($e.debut - $incidents[-1].fin).TotalSeconds -lt $MergeSec) {
        $last = $incidents[-1]; $last.fin = $e.fin; $last.arret += $e.arret; $last.coupures++
        foreach ($k in $e.fonctions.Keys) { $last.fonctions[$k] = 1 }
    } else { $incidents.Add([pscustomobject]@{ debut = $e.debut; fin = $e.fin; arret = $e.arret; coupures = 1; fonctions = $e.fonctions.Clone() }) }
}

# 3. Indicateurs. TTR = début de la défaillance -> retour durable du service (fin de l'incident)
$n = $incidents.Count
$downtime = ($incidents | ForEach-Object { ($_.fin - $_.debut).TotalSeconds } | Measure-Object -Sum).Sum; if (-not $downtime) { $downtime = 0 }
$uptime = $total - $downtime
"===== [$Label] {0:N0} s observées · {1} pannes injectées · {2} défaillances du service ({3} coupures brutes regroupées) =====" -f $total, $injections.Count, $n, $raw_eps.Count
$prev = $samples[0].t; $ttfs = @()
foreach ($i in $incidents) {
    $ttf = ($i.debut - $prev).TotalSeconds; $ttfs += $ttf; $prev = $i.fin
    $cause = $injections | Where-Object { $_.t -le $i.debut.AddSeconds(2) -and $_.t -ge $i.debut.AddSeconds(-60) } | Select-Object -Last 1
    "  +{0,4:N0}s  TTF {1,6:N1} s  TTR {2,5:N1} s  ({3} coupure(s))  fonctions : {4,-26} cause : {5}" -f ($i.debut - $samples[0].t).TotalSeconds, $ttf, ($i.fin - $i.debut).TotalSeconds, $i.coupures, (($i.fonctions.Keys | Sort-Object) -join "+"), $(if ($cause) { $cause.type } else { "?" })
}
$res = [ordered]@{ label = $Label; duree_s = [math]::Round($total); pannes_injectees = $injections.Count; defaillances = $n; temps_arret_s = [math]::Round($downtime, 1);
                   disponibilite_pct = [math]::Round(100 * $uptime / $total, 3) }
if ($n -gt 0) {
    $res.mttf_s = [math]::Round($uptime / $n, 1); $res.mttr_s = [math]::Round($downtime / $n, 1); $res.mtbf_s = [math]::Round($total / $n, 1)
    "MTTF = {0} s · MTTR = {1} s · MTBF = {2} s (= MTTF + MTTR) · Disponibilité = {3} % (= MTTF / MTBF)" -f $res.mttf_s, $res.mttr_s, $res.mtbf_s, $res.disponibilite_pct
} else { "Aucune défaillance du service : MTTF > {0:N0} s, Disponibilité = {1} %" -f $uptime, $res.disponibilite_pct }
# Pannes masquées : composant tombé SANS défaillance visible (redondance, asynchrone)
# chaque incident a UNE cause : la panne injectée la plus récente qui le précède (60 s max)
$causes = @($incidents | ForEach-Object { $i = $_; $injections | Where-Object { $_.t -le $i.debut.AddSeconds(2) -and $_.t -ge $i.debut.AddSeconds(-60) } | Select-Object -Last 1 })
$masked = @($injections | Where-Object { $causes -notcontains $_ })
$res.pannes_masquees = $masked.Count
$res.mttr_composant_s = if ($injections) { [math]::Round(($injections | Measure-Object reparationComposant -Average).Average, 1) } else { $null }
"Pannes de composant MASQUÉES (aucun impact utilisateur) : {0}/{1} -> {2}" -f $masked.Count, $injections.Count, (($masked | ForEach-Object { $_.type }) -join ", ")
"MTTR des composants (pod recréé et prêt) : {0} s" -f $res.mttr_composant_s
$res | ConvertTo-Json | Set-Content "$root\rapports\fiabilite-$Label.json" -Encoding UTF8
