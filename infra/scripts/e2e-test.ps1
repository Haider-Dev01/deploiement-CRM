# Test de bout en bout du mini-CRM (local docker-compose ou cluster Kubernetes)
# Usage : powershell -File infra\scripts\e2e-test.ps1 -BaseUrl http://localhost:8081
param([string]$BaseUrl = "http://localhost:8080")
$ErrorActionPreference = "Stop"
$failed = 0

function Check($label, $condition) {
    if ($condition) { Write-Host "  [OK]   $label" -ForegroundColor Green }
    else { Write-Host "  [FAIL] $label" -ForegroundColor Red; $script:failed++ }
}

function Api($method, $path, $body = $null) {
    $params = @{ Method = $method; Uri = "$BaseUrl/api/$path"; ContentType = "application/json; charset=utf-8" }
    if ($body) { $params.Body = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json)) }
    try { Invoke-RestMethod @params } catch { $_.Exception.Response }
}

Write-Host "1. Santé des services (gateway -> 4 services, synchrone)" -ForegroundColor Cyan
$health = Invoke-RestMethod "$BaseUrl/api/health"
foreach ($svc in $health.PSObject.Properties) { Check "$($svc.Name) = $($svc.Value.status)" ($svc.Value.status -eq "UP") }

$before = Api GET "stats"

Write-Host "2. Création d'un client (publie customer-created)" -ForegroundColor Cyan
$suffix = Get-Random -Maximum 99999
$customer = Api POST "customers" @{ name = "Client Test $suffix"; email = "test$suffix@exemple.tn"; company = "ENIT" }
Check "client créé (id=$($customer.id))" ($customer.id)

Write-Host "3. Création d'une opportunité (appel synchrone opportunity -> customer)" -ForegroundColor Cyan
$opp = Api POST "opportunities" @{ customerId = $customer.id; title = "Licence CRM $suffix"; amount = 12000 }
Check "opportunité créée, customerName=$($opp.customerName)" ($opp.customerName -eq $customer.name)

$bad = Api POST "opportunities" @{ customerId = [guid]::NewGuid().ToString(); title = "X"; amount = 1 }
Check "client inexistant refusé (HTTP 400)" ([int]$bad.StatusCode -eq 400)

Write-Host "4. Passage à WON (publie opportunity-won)" -ForegroundColor Cyan
$won = Api PATCH "opportunities/$($opp.id)" @{ stage = "WON" }
Check "étape = WON" ($won.stage -eq "WON")

Write-Host "5. Effets asynchrones (cohérence éventuelle, attente 3 s)" -ForegroundColor Cyan
Start-Sleep -Seconds 3
$after = Api GET "stats"
Check "analytics : clients +1 ($($before.customers) -> $($after.customers))" ($after.customers -eq $before.customers + 1)
Check "analytics : ventes gagnées +1 ($($before.wonCount) -> $($after.wonCount))" ($after.wonCount -eq $before.wonCount + 1)
$notifs = Api GET "notifications"
Check "notification client reçue" (@($notifs.message) -like "*Client Test $suffix*")
Check "notification vente reçue" (@($notifs.message) -like "*Licence CRM $suffix*")

Write-Host ""
if ($failed -eq 0) { Write-Host "TOUS LES TESTS SONT PASSÉS" -ForegroundColor Green; exit 0 }
else { Write-Host "$failed test(s) en échec" -ForegroundColor Red; exit 1 }
