# Banc de mesure : envoie N requêtes (GET ou POST) et résume codes HTTP et latences (p50/p95/max).
# Exemples :
#   bench.ps1 -Path customers -Count 100
#   bench.ps1 -Path opportunities -Method POST -Body '{"customerId":"…","title":"T","amount":10}' -Count 20
param(
    [string]$BaseUrl = "http://localhost:8080/api",
    [string]$Path = "customers",
    [ValidateSet("GET", "POST")][string]$Method = "GET",
    [string]$Body = "",
    [int]$Count = 50,
    [int]$IntervalMs = 50,
    [int]$TimeoutMs = 15000,
    [string]$Label = ""
)
Add-Type -AssemblyName System.Net.Http
$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [TimeSpan]::FromMilliseconds($TimeoutMs)
$results = @()
for ($i = 0; $i -lt $Count; $i++) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        if ($Method -eq "POST") {
            $content = New-Object System.Net.Http.StringContent($Body, [Text.Encoding]::UTF8, "application/json")
            $r = $client.PostAsync("$BaseUrl/$Path", $content).GetAwaiter().GetResult()
        } else { $r = $client.GetAsync("$BaseUrl/$Path").GetAwaiter().GetResult() }
        $code = [int]$r.StatusCode; $r.Dispose()
    } catch { $code = 0 }
    $results += [pscustomobject]@{ code = $code; ms = $sw.ElapsedMilliseconds }
    if ($IntervalMs -gt 0) { Start-Sleep -Milliseconds $IntervalMs }
}
$sorted = @($results.ms | Sort-Object)
$pct = { param($p) $sorted[[math]::Min($sorted.Count - 1, [math]::Floor($p * $sorted.Count))] }
$ok = @($results | Where-Object { $_.code -ge 200 -and $_.code -lt 300 }).Count
$tag = if ($Label) { "[$Label] " } else { "" }
"{0}{1} {2} x{3} : succes={4:N1}%  codes={5}  p50={6} ms  p95={7} ms  max={8} ms" -f $tag, $Method, $Path, $Count, (100 * $ok / $Count),
    (($results | Group-Object code | Sort-Object Name | ForEach-Object { "$($_.Name)x$($_.Count)" }) -join ","), (& $pct 0.5), (& $pct 0.95), ($sorted | Select-Object -Last 1)
