# Export des sauvegardes Redis HORS du cluster (phase 8) : règle 3-2-1.
# Les sauvegardes du CronJob sont sur le même nœud que Redis : la perte de ce nœud les emporterait
# aussi. On copie donc la dernière sauvegarde sur le poste (dossier backups/ du projet).
# Usage : backup-export.ps1
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget
$ErrorActionPreference = "Stop"
$dest = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) "backups"
New-Item -ItemType Directory -Force $dest | Out-Null

$pv = kubectl get pvc redis-backups -n crm -o jsonpath='{.spec.volumeName}'
$node = ((kubectl get pv $pv -o json | ConvertFrom-Json).spec.nodeAffinity.required.nodeSelectorTerms[0].matchExpressions[0].values)[0]
@"
apiVersion: v1
kind: Pod
metadata: { name: backup-export, namespace: crm }
spec:
  nodeName: $node
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext: { runAsNonRoot: true, runAsUser: 999, runAsGroup: 999, seccompProfile: { type: RuntimeDefault } }
  containers:
    - name: export
      image: redis:7-alpine
      command: ["sleep", "300"]
      securityContext: { allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: { drop: [ALL] } }
      volumeMounts: [ { name: backups, mountPath: /backup, readOnly: true } ]
  volumes:
    - { name: backups, persistentVolumeClaim: { claimName: redis-backups } }
"@ | kubectl apply -f - | Out-Null
kubectl wait --for=condition=Ready pod/backup-export -n crm --timeout=120s | Out-Null
$latest = (kubectl exec -n crm backup-export -- sh -c "ls -1t /backup/dump-*.rdb | head -1").Trim()
$name = Split-Path $latest -Leaf
# kubectl cp sous Windows : "C:\..." serait lu comme "pod:chemin" -> chemin relatif depuis le dossier cible
Push-Location $dest; try { kubectl cp "crm/backup-export:$latest" $name 2>$null | Out-Null } finally { Pop-Location }
kubectl delete pod backup-export -n crm --wait=false | Out-Null
$size = (Get-Item "$dest\$name").Length
Write-Host "Exporté : $dest\$name ($size octets)" -ForegroundColor Green
# Rétention locale : 14 fichiers
Get-ChildItem $dest -Filter "dump-*.rdb" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 14 | Remove-Item
