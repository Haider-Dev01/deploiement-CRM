# Test d'intrusion réseau (phase 7) : un pod "intrus" (sans sidecar Dapr) tente de contourner Dapr
# en joignant directement l'application, le sidecar d'un autre service, ou Redis.
# Usage : intrusion-test.ps1 -Namespace crm -Label "avant"
param([string]$Namespace = "crm", [string]$Label = "")
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')   # outils installés par winget

$custIp = kubectl get pod -n crm -l app.kubernetes.io/name=customer-service -o jsonpath='{.items[0].status.podIP}'
$targets = @(
    @("app customer-service en direct (contourne Dapr, ACL et mTLS)", "$($custIp):8000"),
    @("sidecar customer-service (gRPC interne Dapr)", "customer-service-dapr.crm.svc.cluster.local:50002"),
    @("Redis (toutes les données du CRM)", "redis.crm.svc.cluster.local:6379"),
    @("métriques du sidecar", "$($custIp):9090"),
    @("api-gateway (point d'entrée public, doit rester joignable)", "api-gateway.crm.svc.cluster.local:80")
)
$script = ($targets | ForEach-Object { $h, $p = $_[1] -split ':'; "if nc -z -w 3 $h $p 2>/dev/null; then echo 'OUVERT'; else echo 'BLOQUÉ'; fi" }) -join "; "
# Pod intrus conforme "restricted" (sinon Pod Security le refuse dans crm) : non-root, sans privilège
$spec = '{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"intrus","image":"busybox:1.36","command":["sleep","3600"],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}}}]}}'
kubectl run intrus -n $Namespace --image=busybox:1.36 --restart=Never --labels="role=intrus" --overrides=$($spec.Replace('"', '\"')) | Out-Null
kubectl wait --for=condition=Ready pod/intrus -n $Namespace --timeout=120s | Out-Null
$results = kubectl exec -n $Namespace intrus -- sh -c $script
for ($i = 0; $i -lt $targets.Count; $i++) { "[{0}] depuis ns={1} : {2,-62} {3}" -f $Label, $Namespace, $targets[$i][0], $results[$i] }
kubectl delete pod intrus -n $Namespace --wait=false | Out-Null
