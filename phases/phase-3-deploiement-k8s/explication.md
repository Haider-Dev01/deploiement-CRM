# Phase 3 : déploiement du CRM sur Kubernetes avec Dapr

> **Objectif :** faire tourner le mini-CRM dans le cluster kind, avec Redis persistant, les composants Dapr, des sondes de santé et des limites de ressources, puis **prouver** l'auto-réparation et la persistance.
> Au jury, cette phase répond à : **« Comment votre CRM est-il déployé et que fait Kubernetes pour vous ? »**

---

## 1. Ce qu'il faut savoir

### Les objets Kubernetes utilisés
| Objet | Utilisé pour | Pourquoi cet objet |
|---|---|---|
| **Namespace** `crm` | Isoler le CRM | Séparé de `dapr-system`, et demain de `monitoring` |
| **Secret** `redis-auth` | Mot de passe Redis | Jamais écrit dans un fichier du dépôt ; généré aléatoirement au premier déploiement |
| **StatefulSet** `redis` | Base de données | Identité stable (`redis-0`) et **volume persistant dédié** ; un Deployment est fait pour les applications **sans état** |
| **PersistentVolumeClaim** | Disque de Redis (1 Gi) | Les données survivent à la mort du pod |
| **Service headless** `redis` | DNS stable vers `redis-0` | `clusterIP: None` : le DNS renvoie directement l'IP du pod |
| **Deployment** (×5) | Les microservices | Sans état, donc réplicables et remplaçables à volonté |
| **Service NodePort** `api-gateway` | Accès depuis le navigateur | **Seul** point d'entrée exposé (port 30080, soit `localhost:8080`) |
| **Component** Dapr (×2) | `statestore`, `pubsub` | Ressources personnalisées (CRD) lues par les sidecars |
| **Configuration** Dapr | `appconfig` | Réglages communs des sidecars (métriques, puis tracing et ACL) |

### Les sondes (probes)
| Sonde | Question posée | Si elle échoue |
|---|---|---|
| **readiness** | « Le pod peut-il recevoir du trafic ? » | Le pod est **retiré** des destinations, sans être tué |
| **liveness** | « Le processus est-il encore vivant ? » | Kubernetes **redémarre** le conteneur |

### Requests et limits
- **requests** : ce qui est **réservé** au conteneur. Le *scheduler* place le pod sur un nœud qui dispose de cette capacité.
- **limits** : le **plafond**. Au-delà de la limite mémoire, le conteneur est tué (`OOMKilled`).
- **Choix assumé : pas de limite CPU.** Une limite CPU provoque du *throttling* (ralentissement artificiel) même quand le nœud est inoccupé. On réserve du CPU (requests) et on plafonne la mémoire, ce qui est la pratique recommandée.

### Qualité de service (QoS)
Comme nos requests sont inférieures aux limits, les pods sont en **Burstable**. En cas de manque de mémoire sur un nœud, Kubernetes expulse d'abord les pods **BestEffort**, puis les Burstable qui dépassent leur request, et en dernier les **Guaranteed**.

---

## 2. Ce qui a été fait

### Arborescence des manifests
```
infra/k8s/
├── namespace.yaml
├── redis/redis.yaml            Service headless + StatefulSet + PVC 1 Gi
├── dapr/components.yaml        statestore + pubsub (Redis, mot de passe via Secret, scopes)
├── dapr/configuration.yaml     appconfig (métriques activées)
└── apps/                       1 fichier par microservice (Deployment [+ Service])
    ├── api-gateway.yaml        + Service NodePort 30080
    ├── customer-service.yaml
    ├── opportunity-service.yaml
    ├── notification-service.yaml
    └── analytics-service.yaml
```

### Déploiement en une commande : `infra/scripts/deploy-crm.ps1`
L'ordre respecte les **dépendances** :
1. le namespace ;
2. le Secret (créé seulement s'il n'existe pas) ;
3. Redis, en attendant qu'il soit `Ready` ;
4. les composants Dapr ;
5. le chargement des images dans kind ;
6. les microservices, en attendant chaque `rollout`.

Le script est **idempotent** : le relancer ne casse rien, puisque `kubectl apply` est déclaratif.

### Anatomie d'un Deployment (extrait de `customer-service.yaml`)
```yaml
annotations:
  dapr.io/enabled: "true"            # → le webhook injecte le sidecar daprd
  dapr.io/app-id: "customer-service" # → nom utilisé pour l'invocation et le préfixe des clés
  dapr.io/app-port: "8000"           # → port où daprd joint l'application
  dapr.io/config: "appconfig"        # → Configuration Dapr appliquée
  dapr.io/sidecar-memory-limit: "128Mi"   # → le sidecar est aussi limité
containers:
  - image: crm/customer-service:1.0.0     # tag versionné, jamais "latest"
    imagePullPolicy: IfNotPresent         # image chargée dans kind, pas de registre
    readinessProbe / livenessProbe: GET /health
    resources: requests {cpu 50m, mem 64Mi}, limits {mem 128Mi}
```

### Sécurité de base, dès cette phase
- **Mot de passe Redis** aléatoire (24 octets), stocké dans un **Secret** et lu par Redis **et** par les composants Dapr via `secretKeyRef`. Il n'apparaît dans aucun fichier.
- **Scopes Dapr (moindre privilège)** : la gateway n'a **pas** accès au state store ni au pub/sub. Seuls les 4 services métier y ont droit.
- **Un seul service exposé** (la gateway). Les autres ne sont **pas joignables** depuis l'extérieur du cluster.

---

## 3. Preuves

### Le CRM tourne : 11/11 tests (`e2e-test.ps1 -BaseUrl http://localhost:8080`)
```
pod/analytics-service-…      2/2  Running  crm-worker
pod/api-gateway-…            2/2  Running  crm-worker
pod/customer-service-…       2/2  Running  crm-worker2
pod/notification-service-…   2/2  Running  crm-worker
pod/opportunity-service-…    2/2  Running  crm-worker2
pod/redis-0                  1/1  Running  crm-worker2      PVC data-redis-0 : Bound 1Gi
```
Le **scheduler** a réparti les pods sur les **2 workers** selon leurs *requests*.

### Les Services `*-dapr` créés automatiquement
```
service/customer-service-dapr   ClusterIP None   80, 50001, 50002, 9090
service/api-gateway             NodePort         80:30080        ← le seul déclaré par nous
```
On n'a **déclaré aucun Service** pour les microservices internes. C'est **l'opérateur Dapr** qui crée un Service headless `<app-id>-dapr` par application. Le sidecar appelant résout `customer-service` grâce au DNS de Kubernetes, puis contacte **le sidecar** cible, sur le port gRPC 50002 et en mTLS. Le port 9090 expose les métriques (phase 5).

### Auto-réparation (*self-healing*)
```
kubectl delete pod customer-service-…-jxxnw
→ nouveau pod customer-service-…-c7bc7 prêt (2/2) en 3,7 s
```
Le **ReplicaSet** constate que 0 réplica tourne alors qu'il en faut 1 : c'est la **boucle de réconciliation**. Cette mesure servira de base au **MTTR** en phase 9.

### Persistance des données
```
4 clients et KPI = 4  →  kubectl delete pod redis-0  →  4 clients et KPI = 4
```
Le pod Redis est recréé **avec le même nom** (`redis-0`) et **rattaché au même volume**, et le journal AOF restaure les données. C'est tout l'intérêt du StatefulSet.

### Scopes Dapr : la gateway est bien bloquée
```
gateway → GET localhost:3500/v1.0/state/statestore/stats
HTTP 500 ERR_STATE_STORE_NOT_CONFIGURED  "state store statestore is not configured"  appID: api-gateway
```
Le composant existe dans le namespace, mais **n'est pas chargé** dans le sidecar de la gateway.

### Le conteneur `pause` (lien avec la phase 2)
```
pod customer-service-…-c7bc7 → sandbox d602b40f…  (conteneur pause)
   ├── app    (uvicorn)
   └── daprd
```
Le *sandbox* (`pause`) détient l'espace réseau. `app` et `daprd` peuvent redémarrer sans perdre leur `localhost` commun, ce qui corrige le problème vu en docker-compose.

### Consommation (`docker stats`)
| | Phase 1 (cluster et Dapr) | Phase 3 (+ CRM et Redis) |
|---|---|---|
| control-plane | 666 Mo | 732 Mo |
| worker | 256 Mo | 623 Mo |
| worker2 | 344 Mo | 490 Mo |
| **Total** | **~1,3 Go** | **~1,85 Go** |

Le CRM complet ajoute donc environ **550 Mo**. On reste très loin de la limite (11,5 Go alloués à Docker), avec de la marge pour la supervision et la montée en réplicas.

---

## 4. Commandes à connaître pour la démo
```powershell
infra\scripts\deploy-crm.ps1                       # déployer / mettre à jour
kubectl get pods -n crm -o wide                    # pods + nœud d'exécution
kubectl get svc -n crm                             # voir les services *-dapr
kubectl describe pod <pod> -n crm                  # annotations, sondes, événements
kubectl logs <pod> -n crm -c app                   # logs de l'application
kubectl logs <pod> -n crm -c daprd                 # logs du sidecar
kubectl get components,configurations -n crm       # ressources Dapr
kubectl delete pod <pod> -n crm                    # démo auto-réparation
```
Interface : **http://localhost:8080**

---

## 5. Questions probables du jury

**Q : Pourquoi un StatefulSet pour Redis et des Deployments pour les services ?**
Les services sont **sans état** : n'importe quel réplica peut traiter n'importe quelle requête, et un pod remplacé est identique. Redis **détient des données** : il lui faut une identité stable et un disque qui le suit. C'est le rôle du StatefulSet et de son `volumeClaimTemplate`.

**Q : Redis est un point unique de défaillance (SPOF), non ?**
Oui, et c'est **assumé** pour la capacité de la machine. En production, on utiliserait Redis Sentinel ou Cluster (3 nœuds et plus), ou un service managé. Grâce à Dapr, ce changement ne toucherait **que le fichier du composant**, pas le code.

**Q : Pourquoi aucun Service Kubernetes pour customer-service ?**
Parce que personne ne l'appelle directement : tout passe par Dapr, qui crée son propre Service `customer-service-dapr`. Moins d'objets à gérer, et aucun accès possible qui contournerait Dapr (et donc le mTLS).

**Q : Pourquoi NodePort et pas Ingress ou LoadBalancer ?**
Sur kind, il n'y a pas de load balancer cloud. NodePort combiné au mapping de port kind est la solution la plus simple pour un environnement local. En production, on placerait un **Ingress Controller** (NGINX, Traefik) devant la gateway, avec TLS.

**Q : Que se passe-t-il si un service dépasse sa limite mémoire ?**
Le noyau tue le conteneur (`OOMKilled`), et Kubernetes le redémarre. Le compteur `RESTARTS` augmente. Si cela se répète, le pod passe en `CrashLoopBackOff`, avec des délais croissants entre les tentatives. Nous le surveillerons en phase 5.

**Q : Comment Redis et les sidecars obtiennent-ils le mot de passe ?**
Redis le reçoit en variable d'environnement depuis le Secret. Les sidecars Dapr le lisent via `secretKeyRef` dans le composant : c'est l'opérateur Dapr qui résout le Secret. Le mot de passe n'apparaît dans aucun fichier du dépôt.

**Q : Différence entre `kubectl apply` et `kubectl create` ?**
`create` est **impératif** : il échoue si l'objet existe déjà. `apply` est **déclaratif** : il calcule la différence avec l'état actuel et n'applique que les changements. C'est la base du *GitOps* et ce qui rend notre script relançable.
