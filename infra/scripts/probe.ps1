# Sonde de disponibilité : interroge une URL en continu et mesure erreurs, coupures et versions servies.
# Usage : powershell -File infra\scripts\probe.ps1 -Url http://localhost:8080/api/customers -DurationSec 60 [-CsvOut probe.csv]
param(
    [string]$Url = "http://localhost:8080/api/customers",
    [int]$DurationSec = 60,
    [int]$IntervalMs = 100,
    [int]$TimeoutMs = 3000,
    [string]$CsvOut = ""
)
Add-Type -AssemblyName System.Net.Http
$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [TimeSpan]::FromMilliseconds($TimeoutMs)

$results = New-Object System.Collections.Generic.List[object]
$end = (Get-Date).AddSeconds($DurationSec)
while ((Get-Date) -lt $end) {
    $t0 = Get-Date
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        $r = $client.GetAsync($Url).GetAwaiter().GetResult()
        $code = [int]$r.StatusCode
        $ver = ($r.Headers.GetValues("X-Version") | Select-Object -First 1) 2>$null
        $inst = ($r.Headers.GetValues("X-Instance") | Select-Object -First 1) 2>$null
        $r.Dispose()
    } catch { $code = 0; $ver = ""; $inst = "" }
    $results.Add([pscustomobject]@{ ts = $t0.ToString("HH:mm:ss.fff"); time = $t0; code = $code; ms = $sw.ElapsedMilliseconds; version = $ver; instance = $inst })
    $wait = $IntervalMs - $sw.ElapsedMilliseconds
    if ($wait -gt 0) { Start-Sleep -Milliseconds $wait }
}

$total = $results.Count
$errors = @($results | Where-Object { $_.code -lt 200 -or $_.code -ge 300 })
# Plus longue coupure continue = de la première à la dernière requête d'une série d'erreurs consécutives
$maxOutage = 0; $start = $null
foreach ($r in $results) {
    if ($r.code -ge 200 -and $r.code -lt 300) {
        if ($start) { $maxOutage = [math]::Max($maxOutage, ($r.time - $start).TotalMilliseconds); $start = $null }
    } elseif (-not $start) { $start = $r.time }
}
if ($start) { $maxOutage = [math]::Max($maxOutage, ((Get-Date) - $start).TotalMilliseconds) }

$availability = if ($total) { [math]::Round(100 * ($total - $errors.Count) / $total, 2) } else { 0 }
Write-Output "requêtes=$total erreurs=$($errors.Count) disponibilité=$availability% plus_longue_coupure=$([math]::Round($maxOutage)) ms latence_moy=$([math]::Round(($results | Measure-Object ms -Average).Average)) ms"
Write-Output "codes : $(($results | Group-Object code | ForEach-Object { "$($_.Name)×$($_.Count)" }) -join ', ')"
Write-Output "versions servies : $(($results | Where-Object version | Group-Object version | ForEach-Object { "v$($_.Name)×$($_.Count)" }) -join ', ')"
Write-Output "instances : $(($results | Where-Object instance | Group-Object instance | ForEach-Object { "$($_.Name)×$($_.Count)" }) -join ', ')"
if ($errors.Count) { Write-Output "premières erreurs : $(($errors | Select-Object -First 5 | ForEach-Object { "$($_.ts)=$($_.code)" }) -join ' ')" }
if ($CsvOut) { $results | Select-Object ts, code, ms, version, instance | Export-Csv $CsvOut -NoTypeInformation -Encoding UTF8 }
