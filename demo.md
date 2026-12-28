# Démonstration du projet : déroulé pas à pas (≈ 20 min)

> Toutes les commandes se lancent depuis la racine du projet, dans PowerShell :
> `cd C:\Users\Haider\Desktop\projets\deploiement-crm`
> Raccourci utilisé ci-dessous : `$S = ".\infra\scripts"` puis `& "$S\<script>.ps1"`.
> Pour chaque étape : **ce que je montre → la commande → ce qu'on doit voir → la phrase à dire.**

---

## 0. Préparation 

```powershell
$S = ".\infra\scripts"
wsl -d docker-desktop sh -c "sync; echo 3 > /proc/sys/vm/drop_caches"      # libère la RAM
docker stop hive-server hive-metastore datanode postgres-db hive-metastore-postgresql namenode 2>$null
kubectl get nodes                                    # 3 nœuds Ready
& "$S\healthcheck.ps1"                               # verdict : SAIN
& "$S\e2e-test.ps1"                                  # TOUS LES TESTS SONT PASSÉS
# mot de passe Grafana (à noter) :
[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl get secret grafana-admin -n monitoring -o jsonpath='{.data.admin-password}')))
```
Ouvrir **3 onglets** dans le navigateur :
1. CRM : http://localhost:8080
2. Grafana : http://localhost:3000 → dashboard « Mini-CRM : supervision »
3. Jaeger : http://localhost:9411

Ouvrir **2 terminaux** PowerShell à la racine : T1 pour les commandes, T2 pour la sonde.

Si un test échoue : `& "$S\deploy-crm.ps1" -SkipImageLoad`, puis relancer `e2e-test.ps1`.

---

## 1. Architecture en direct 

```powershell
kubectl get pods -n crm -o wide
kubectl get svc -n crm
```
**On voit :** 5 services en `2/2` (application + sidecar `daprd`), gateway et customer en 2 réplicas sur 2 nœuds différents, `redis-0` ; des Services `*-dapr` que je n'ai pas déclarés.
**À dire :** « Chaque pod contient mon application et un sidecar Dapr injecté automatiquement. Les services ne se parlent jamais directement : ils passent par leur sidecar. Les Services `-dapr` sont créés par Dapr lui-même. »

---

## 2. Le CRM fonctionne  — onglet CRM

1. Créer un client (nom, e-mail, société).
2. Créer une opportunité pour ce client, puis passer son étape à **WON**.
3. Montrer que le **tableau de bord** (KPI) et les **notifications** se mettent à jour quelques instants après.

**À dire :** « La création d'opportunité appelle customer-service en **synchrone** pour vérifier que le client existe. La notification et les KPI sont mis à jour en **asynchrone**, par événements : c'est la cohérence éventuelle. »

---

## 3. Synchrone contre asynchrone : la panne  — cœur du sujet

### 3a. Panne d'un consommateur asynchrone → rien ne casse
```powershell
& "$S\lifecycle.ps1" stop -Service notification-service
```
- Dans le CRM : créer un client → **ça marche**.
- Dans Grafana : panneau **« Lag par groupe de consommateurs »** → le lag monte à 1.
```powershell
& "$S\lifecycle.ps1" start -Service notification-service
```
- Le lag retombe à 0 et la notification apparaît dans le CRM.

**À dire :** « En asynchrone, la panne est absorbée : le message attend dans Redis Streams. Mais elle est **silencieuse** côté producteur ; seul le lag la révèle, c'est pourquoi j'ai une alerte dessus. »

### 3b. Panne lente d'un service synchrone → le circuit breaker protège
```powershell
& "$S\chaos.ps1" -Service customer-service -DelayMs 4000
& "$S\bench.ps1" -Path customers -Count 15 -IntervalMs 0
& "$S\chaos.ps1" -Service customer-service -Reset
```
**On voit :** les premières requêtes plafonnent à ~2,6 s (budget de temps), puis échouent en ~13 ms : le circuit est ouvert.
**À dire :** « Un service lent est plus dangereux qu'un service mort. Sans résilience, chaque utilisateur attendait 4 s. Le timeout et le circuit breaker de Dapr transforment la lenteur en échec rapide, et ça se règle en YAML, sans code. »

---

## 4. Trace distribuée  — onglet Jaeger

Service `api-gateway` → **Find Traces** → ouvrir une trace « CallLocal/customer-service/customers » de type POST.
**À montrer :** une seule trace qui part de la gateway, passe par customer-service, Redis, puis se divise vers notification ET analytics **en parallèle**, après que la gateway a déjà répondu.
**À dire :** « Le contexte de trace traverse même le broker. On voit le découplage : le client a sa réponse avant la fin du traitement asynchrone. »

---

## 5. Cycle de vie : mise à jour sans coupure + rollback 

**T2** (sonde, laisser tourner) :
```powershell
& ".\infra\scripts\probe.ps1" -DurationSec 120
```
**T1** :
```powershell
kubectl rollout restart deploy/customer-service -n crm
kubectl rollout status deploy/customer-service -n crm
```
→ T2 affiche **disponibilité=100%**.

Version défectueuse puis rollback (relancer la sonde dans T2 avant) :
```powershell
kubectl set image deploy/customer-service -n crm app=crm/customer-service:1.2.0
kubectl get pods -n crm -l app.kubernetes.io/name=customer-service      # un pod en CrashLoopBackOff, les anciens Running
kubectl rollout undo deploy/customer-service -n crm
```
→ la sonde reste à **100 %**.
**À dire :** « Avec `maxUnavailable: 0` et la readiness probe, une version cassée ne reçoit jamais de trafic, et le rollback prend moins d'une seconde. »

(Optionnel) Réplicas et autoscaling : `kubectl get hpa -n crm`. Test de charge k6 :
`kubectl delete job k6-load -n crm --ignore-not-found; kubectl apply -f .\infra\k8s\load\k6-load.yaml`, puis `kubectl get hpa -n crm -w`.

---

## 6. Sécurité 

```powershell
& "$S\intrusion-test.ps1" -Namespace default -Label demo
kubectl run pirate -n crm --image=busybox:1.36 --restart=Never --privileged
kubectl auth can-i get secrets -n crm --as=exploitant
kubectl auth can-i patch deployments -n crm --as=exploitant
```
**On voit :** tout est **BLOQUÉ** sauf la gateway ; le pod privilégié est **refusé** (Pod Security) ; l'exploitant peut déployer (`yes`) mais pas lire les secrets (`no`).
**À dire :** « Avant les NetworkPolicies, ce même pod lisait 7 415 caractères de données clients en contournant Dapr. Le mTLS ne protège que ce qui passe par Dapr : il faut une défense en profondeur. Mes images sont aussi passées de 42–56 vulnérabilités graves à 0. »

---

## 7. Administration 

```powershell
& "$S\healthcheck.ps1"
kubectl create job --from=cronjob/redis-backup "redis-backup-demo-$(Get-Date -f HHmm)" -n crm
kubectl get jobs -n crm
```
**À montrer :** le rapport SAIN sur 18 contrôles ; la sauvegarde manuelle (`Complete`) ; le fichier `phases\phase-8-administration\runbooks.md` (une fiche par alerte).
**À dire :** « Sauvegarde toutes les 6 h, restauration **testée** en 14 s. Le premier test de restauration avait échoué : Redis repartait vide. Sans ce test, la première vraie restauration aurait tout effacé. »

---

## 8. Fiabilité : MTTF / MTBF / MTTR 

```powershell
& "$S\reliability-analyze.ps1" -Label cible-degradee
& "$S\reliability-analyze.ps1" -Label cible-optimisee
```
**On voit :** 7 crashs réels identiques dans les deux configurations ; 5 défaillances visibles contre 3 ; temps d'arrêt **24,2 s → 9,1 s** ; disponibilité **94,75 % → 98,03 %** ; MTTF 87,5 → 151 s ; MTTR 4,8 → 3,0 s.
**À dire :** « MTBF = MTTF + MTTR, disponibilité = MTTF / MTBF. Le test est accéléré pour comparer ; projeté sur une année, on obtient environ 99,996 %. Le prochain point faible est Redis, seul point unique de défaillance. »

---

## 9. Conclusion 

« Le CRM est déployé, mis à jour sans coupure, sécurisé et supervisé. Chaque mécanisme a été **provoqué, mesuré, corrigé, remesuré**, y compris mes propres erreurs. »

---

## Remise en état après la démo

```powershell
& "$S\chaos.ps1" -Service customer-service -Reset
& "$S\lifecycle.ps1" start -Service notification-service
kubectl delete pod pirate -n crm --ignore-not-found
kubectl apply -f .\infra\k8s\apps\customer-service.yaml          # le manifest reste la source de vérité après un rollback
& "$S\e2e-test.ps1"
```

## Plan B (si quelque chose ne répond pas)

| Symptôme | Action |
|---|---|
| `localhost:8080` ne répond pas | `kubectl get pods -n crm` ; `& "$S\deploy-crm.ps1" -SkipImageLoad` |
| Grafana ou Jaeger inaccessibles | `kubectl get pods -n monitoring` ; montrer les captures du rapport à la place |
| Machine lente | vider le cache WSL (étape 0) ; sauter le test de charge k6 |
| Un nœud kind arrêté | `docker start crm-worker crm-worker2` |
