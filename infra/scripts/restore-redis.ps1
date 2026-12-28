# Restauration de Redis depuis une sauvegarde (phase 8) : procédure de reprise après sinistre.
# Usage : restore-redis.ps1 [-Backup latest | dump-20261228T175500Z.rdb] [-Yes]
# ATTENTION : écrase les données actuelles ; tout ce qui a été écrit après la sauvegarde est perdu (RPO).
param([string]$Backup = "latest", [switch]$Yes)
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
if (-not $Yes) { throw "Restauration destructive : relancer avec -Yes pour confirmer." }

# Le volume de Redis (local-path) est lié à un nœud : le pod de restauration doit y être placé
$pv = kubectl get pvc data-redis-0 -n crm -o jsonpath='{.spec.volumeName}'
$node = ((kubectl get pv $pv -o json | ConvertFrom-Json).spec.nodeAffinity.required.nodeSelectorTerms[0].matchExpressions[0].values)[0]
Write-Host "Volume Redis sur le nœud $node" -ForegroundColor Cyan

$t0 = Get-Date
Write-Host "1. Arrêt de Redis (le CRM devient indisponible)" -ForegroundColor Cyan
kubectl scale statefulset redis -n crm --replicas=0 | Out-Null
kubectl wait --for=delete pod/redis-0 -n crm --timeout=120s 2>$null | Out-Null

Write-Host "2. Remplacement des fichiers de données par la sauvegarde '$Backup'" -ForegroundColor Cyan
$select = if ($Backup -eq "latest") { 'FILE=$(ls -1t /backup/dump-*.rdb | head -1)' } else { "FILE=/backup/$Backup" }
# PIÈGE découvert au premier test de restauration : avec appendonly=yes, Redis 7 ne charge PAS
# dump.rdb quand le journal AOF est absent : il crée un AOF VIDE (le CRM était reparti à 0 client).
# Solution : un Redis temporaire charge la sauvegarde RDB, puis régénère l'AOF à partir d'elle.
$script = @(
    "set -e", $select, "test -s `"`$FILE`"",
    "rm -rf /data/appendonlydir /data/dump.rdb", "cp `"`$FILE`" /data/dump.rdb", "echo sauvegarde: `$FILE",
    "(redis-server --port 6380 --dir /data --dbfilename dump.rdb --appendonly no --save '' --pidfile /tmp/r.pid --logfile '' &)",
    "until redis-cli -p 6380 ping 2>/dev/null | grep -q PONG; do sleep 1; done",
    "echo cles chargees: `$(redis-cli -p 6380 dbsize)",
    "redis-cli -p 6380 config set appendonly yes",
    "sleep 1; until redis-cli -p 6380 info persistence | grep -q 'aof_rewrite_in_progress:0'; do sleep 1; done",
    "until redis-cli -p 6380 info persistence | grep -q 'aof_rewrite_scheduled:0'; do sleep 1; done",
    "redis-cli -p 6380 shutdown || true", "sleep 1", "ls -l /data/appendonlydir"
) -join "; "
$manifest = @"
apiVersion: v1
kind: Pod
metadata: { name: redis-restore, namespace: crm }
spec:
  nodeName: $node
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext: { runAsNonRoot: true, runAsUser: 999, runAsGroup: 999, fsGroup: 999, seccompProfile: { type: RuntimeDefault } }
  containers:
    - name: restore
      image: redis:7-alpine
      command: ["sh", "-c", '$($script.Replace("'", "''"))']
      securityContext: { allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: { drop: [ALL] } }
      volumeMounts: [ { name: data, mountPath: /data }, { name: backups, mountPath: /backup }, { name: tmp, mountPath: /tmp } ]
  volumes:
    - { name: tmp, emptyDir: { medium: Memory, sizeLimit: 16Mi } }
    - { name: data, persistentVolumeClaim: { claimName: data-redis-0 } }
    - { name: backups, persistentVolumeClaim: { claimName: redis-backups } }
"@
$manifest | kubectl apply -f - | Out-Null
$deadline = (Get-Date).AddSeconds(120)
do { Start-Sleep 2; $phase = kubectl get pod redis-restore -n crm -o jsonpath='{.status.phase}' } until ($phase -in "Succeeded", "Failed" -or (Get-Date) -gt $deadline)
kubectl logs redis-restore -n crm
kubectl delete pod redis-restore -n crm --wait=false | Out-Null
if ($phase -ne "Succeeded") { kubectl scale statefulset redis -n crm --replicas=1 | Out-Null; throw "Échec de la copie : Redis redémarré SANS restauration" }

Write-Host "3. Redémarrage de Redis" -ForegroundColor Cyan
kubectl scale statefulset redis -n crm --replicas=1 | Out-Null
kubectl rollout status statefulset/redis -n crm --timeout=180s | Out-Null

Write-Host "4. Attente du retour du CRM" -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds(180)
do {
    Start-Sleep 2
    try { $ok = (Invoke-WebRequest http://localhost:8080/api/customers -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { $ok = $false }
} until ($ok -or (Get-Date) -gt $deadline)
Write-Host ("Restauration terminée : CRM disponible = {0}, durée d'indisponibilité (RTO mesuré) = {1:N0} s" -f $ok, ((Get-Date) - $t0).TotalSeconds) -ForegroundColor Green
