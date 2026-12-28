# Scan de vulnérabilités des images (phase 7) avec Trivy (exécuté dans un conteneur, rien à installer).
# Usage : scan-images.ps1 [-Severity HIGH,CRITICAL]
param([string]$Severity = "HIGH,CRITICAL")
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget

# Images réellement déployées (lues dans le cluster, pas supposées)
$images = @((kubectl get pods -n crm -o json | ConvertFrom-Json).items.spec.containers.image |
    Where-Object { $_ -and $_ -notmatch "daprd" } | Sort-Object -Unique)
$images += "ghcr.io/dapr/daprd:1.19.3"

$cache = "trivy-cache"   # volume Docker : la base de vulnérabilités n'est téléchargée qu'une fois
$rows = foreach ($img in $images) {
    $json = docker run --rm -v //var/run/docker.sock:/var/run/docker.sock -v "${cache}:/root/.cache/" aquasec/trivy:0.58.1 `
        image --quiet --format json --severity $Severity --scanners vuln $img 2>$null | Out-String
    $r = $json | ConvertFrom-Json
    $vulns = @($r.Results | ForEach-Object { $_.Vulnerabilities } | Where-Object { $_ })
    $fixable = @($vulns | Where-Object { $_.FixedVersion })
    [pscustomobject]@{
        Image     = $img
        Base      = "$($r.Metadata.OS.Family) $($r.Metadata.OS.Name)"
        CRITICAL  = @($vulns | Where-Object Severity -eq "CRITICAL").Count
        HIGH      = @($vulns | Where-Object Severity -eq "HIGH").Count
        Corrigeables = $fixable.Count
        Exemples  = ($vulns | Sort-Object Severity | Select-Object -First 3 | ForEach-Object { "$($_.VulnerabilityID) ($($_.PkgName))" }) -join ", "
    }
}
$rows | Format-Table Image, Base, CRITICAL, HIGH, Corrigeables -AutoSize | Out-String -Width 200
$rows | Where-Object { $_.Exemples } | ForEach-Object { "$($_.Image) : $($_.Exemples)" }
