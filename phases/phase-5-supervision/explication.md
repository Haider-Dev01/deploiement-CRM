# Phase 5 : supervision (métriques, traces, logs, alertes)

> **Objectif :** rendre le CRM **observable**, c'est-à-dire savoir à tout instant ce qui fonctionne, ce qui ralentit et ce qui casse, **avant** que l'utilisateur ne s'en plaigne. Cette phase fournit aussi les **preuves visuelles** de la phase 6.
> Au jury, cette phase répond à : **« Comment savez-vous que votre CRM va bien, et comment trouvez-vous la cause d'un problème ? »**

---

## 1. Ce qu'il faut savoir

### Les 3 piliers de l'observabilité
| Pilier | Question | Outil | Exemple dans le CRM |
|---|---|---|---|
| **Métriques** | « Combien ? À quelle vitesse ? » (agrégé, numérique) | **Prometheus** et Grafana | 4,5 req/s de la gateway vers customer, p95 = 12 ms, lag = 2 |
| **Traces** | « Par où est passée **cette** requête, et où a-t-elle perdu du temps ? » | **Jaeger** (OpenTelemetry) | gateway → opportunity → customer → Redis : 12,3 ms |
| **Logs** | « Que s'est-il passé exactement ? » (événement détaillé) | **Loki** et Alloy | `customer-service injoignable (appel synchrone)` |

+ **Alertes** : prévenir automatiquement quand une métrique franchit un seuil (Prometheus vers **Alertmanager**).

### Supervision et observabilité
La **supervision** répond à des questions connues à l'avance (« le service est-il UP ? »). L'**observabilité** permet de répondre à des questions **imprévues** (« pourquoi cette requête-là a-t-elle pris 3 s ? ») grâce à la corrélation métriques + traces + logs. En microservices, la seconde est indispensable : une requête traverse 3 à 5 services.

### Prometheus : le modèle *pull*
Prometheus **va chercher** (*scrape*) les métriques toutes les 15 s sur un endpoint HTTP `/metrics` de chaque cible. Les cibles sont déclarées par des **PodMonitor** / **ServiceMonitor** (CRD de l'opérateur Prometheus). Le langage de requête est **PromQL** : `rate()`, `histogram_quantile()`, `sum by ()`.

### Dapr rend l'application observable « gratuitement »
Chaque sidecar `daprd` expose **ses propres métriques** (port 9090) et **émet des spans** de trace, sans une ligne de code de supervision dans les services. Seule exception : l'application doit **relayer l'en-tête `traceparent`** (voir 2.3).

### Traces distribuées : vocabulaire
- **Trace** : le parcours complet d'une requête, identifié par un `traceId` (32 caractères hexadécimaux).
- **Span** : une étape de ce parcours (un appel, une lecture d'état), avec un début et une durée.
- **Contexte W3C `traceparent`** : `00-<traceId>-<spanId>-01`, transmis d'un service à l'autre dans les en-têtes HTTP, et même **dans les messages pub/sub** (champ `traceparent` du CloudEvent).

---

## 2. Ce qui a été fait

### 2.1 Architecture de la supervision (namespace `monitoring`)
```
                          ┌──────────── Grafana (localhost:3000) ────────────┐
                          │ dashboard CRM · Explore · alertes · log→trace     │
                          └────┬──────────────┬───────────────┬──────────────┘
                               │ PromQL        │ LogQL         │ traces
                        ┌──────▼─────┐  ┌──────▼─────┐  ┌──────▼──────┐
     alertes ◀──────────│ Prometheus │  │    Loki    │  │   Jaeger    │ (localhost:9411)
  Alertmanager          └──────▲─────┘  └──────▲─────┘  └──────▲──────┘
                               │ scrape 15 s   │ push          │ OTLP gRPC :4317
        ┌──────────────────────┼───────────┐   │ Alloy         │
        │ sidecars daprd :9090 │ kube-state│   │ (lit les logs │ sidecars daprd
        │ redis_exporter :9121 │ node-exp. │   │  via l'API)   │ (sampling 100 %)
        │ plan de contrôle Dapr│ kubelet   │   │               │
        └──────────────────────┴───────────┘
```

| Composant | Installation | Rôle |
|---|---|---|
| **kube-prometheus-stack** 96.11.1 | Helm, `infra/monitoring/kube-prometheus-stack-values.yaml` | Prometheus, Alertmanager, Grafana, kube-state-metrics (état des objets K8s), node-exporter (état des nœuds) |
| **Loki** 3.6 (SingleBinary) | Helm, `loki-values.yaml` | Stockage des logs, 48 h de rétention |
| **Alloy** 1.23 | Helm, `alloy-values.yaml` | Collecte des logs des pods `crm` et `dapr-system`, extraction du `level` JSON |
| **Jaeger** 2.5 | `jaeger.yaml` | Réception des traces OTLP et interface de recherche |
| **redis_exporter** | Sidecar dans `redis.yaml` | Métriques Redis, dont **le lag des streams pub/sub** |
| PodMonitors | `podmonitors.yaml` | Scraping des sidecars Dapr, du plan de contrôle Dapr et de Redis |
| Règles d'alerte | `alert-rules.yaml` | 13 alertes CRM (voir 2.4) |
| Dashboard CRM | `dashboards/build_dashboard.py` → ConfigMap | 22 panneaux, chargé automatiquement |
| Script | `infra/scripts/setup-monitoring.ps1` | Installation complète et idempotente |

**Choix adaptés à la machine :** 1 réplica partout, rétention de 2 jours (1 Go au maximum) pour Prometheus, Loki sans caches memcached, Alloy en **1 seul pod** (il lit les logs par l'API Kubernetes au lieu d'un DaemonSet par nœud), et les composants que kind ne permet pas de scraper (etcd, scheduler…) désactivés pour éviter de **fausses alertes**.

### 2.2 Tracing Dapr (`infra/k8s/dapr/configuration.yaml`)
```yaml
tracing:
  samplingRate: "1"                                  # 100 % (démo) ; en production 1 à 10 %
  otel: { endpointAddress: "jaeger.monitoring.svc.cluster.local:4317", protocol: grpc, isSecure: false }
```
Ce seul fichier active les traces dans les 5 sidecars : c'est **de la configuration, pas du code**.

### 2.3 Propagation du contexte de trace (nouvelles versions des services)
**Problème :** quand `opportunity-service` reçoit une requête (avec `traceparent`) puis appelle `customer-service`, son sidecar ne peut pas deviner que les deux appels sont liés. Sans relais, on obtient **deux traces séparées**.

**Solution :** chaque service mémorise le `traceparent` entrant et le **réinjecte** dans tous ses appels au sidecar (invocation, état, publication) :
- **Node** : `AsyncLocalStorage` (`src/trace.js`), qui donne un contexte par requête même avec l'asynchrone ;
- **Python** : `contextvars` (`app/trace.py`), le même principe pour asyncio.

**Bonus :** le `traceId` est écrit dans **chaque log JSON**. Dans Grafana, un *derived field* Loki transforme ce `traceId` en **lien cliquable vers la trace Jaeger** (corrélation logs → traces).

| Service | Version | Changement |
|---|---|---|
| customer-service | 1.3.0 → **1.3.1** | Traces et logs, puis logs httpx silencieux (la 1.2.0 « brûlée » n'est **jamais réutilisée**) |
| api-gateway | **1.2.0** | Traces et logs (traceId lu dans la réponse Dapr) |
| opportunity / notification | **1.1.0** | Traces et logs |
| analytics-service | 1.1.0 → **1.1.1** | Traces et logs, puis logs httpx silencieux |

Livraison de 1.3.1 sous sonde : **703 requêtes, 0 erreur, 100 %**. Les réglages de la phase 4 tiennent.

### 2.4 Les alertes (13 règles, `alert-rules.yaml`)
| Famille | Alerte | Condition | Sévérité |
|---|---|---|---|
| Disponibilité | `CRMServiceIndisponible` | 0 réplica disponible pendant 1 min | critical |
| | `CRMServiceDegrade` | moins de réplicas que prévu pendant 3 min | warning |
| | `CRMPodCrashLoop` | CrashLoopBackOff | critical |
| | `CRMRedemarragesFrequents` | > 3 redémarrages en 15 min | warning |
| | `CRMRedisIndisponible` | `redis_up == 0` | critical |
| **Synchrone** | `CRMAppelsSynchronesEnEchec` | > 5 % de 5xx sur un lien appelant → appelé | critical |
| | `CRMAppelsSynchronesLents` | p95 > 1 s pendant 3 min | warning |
| **Asynchrone** | `CRMConsommateurEnRetard` | lag d'un groupe > 0 pendant 2 min | warning |
| | `CRMPublicationEnEchec` | publications `success="false"` | critical |
| | `CRMTraitementEvenementEnEchec` | événements traités en RETRY/DROP | warning |
| Capacité | `CRMMemoireProcheLimite` | > 90 % de la limite mémoire (risque d'OOMKill) | warning |
| | `CRMAutoscalingAuMaximum` | HPA bloqué au maximum pendant 5 min | warning |
| | `CRMVolumePresquePlein` | < 15 % libre sur un PVC | warning |

**Choix à défendre :**
- les **4xx ne sont pas des pannes** : « client inexistant » est une erreur métier normale, seuls les 5xx comptent ;
- le **lag** est l'indicateur clé de l'asynchrone : un consommateur arrêté **ne produit aucune erreur** côté producteur. Sans cette alerte, la panne serait **silencieuse**.

---

## 3. Preuves

### Toutes les cibles Prometheus sont `up`
```
dapr-sidecars : 7   dapr-control-plane : 7   redis : 1   kubelet : 9   node-exporter : 3
kube-state-metrics : 1   apiserver : 1   coredns : 2   grafana / alertmanager / prometheus / operator
```

### Une trace complète, du synchrone à l'asynchrone (création d'un client)
```
traceID=81fe52f5da681d916ff98b95bb7b7027  (15 spans)
   0.0 ms  +24.9 ms  api-gateway           CallLocal/customer-service/customers      ← réponse au client
   0.5 ms  +23.8 ms  customer-service      CallLocal/customer-service/customers
   6.6 ms  + 2.3 ms  customer-service      /v1.0/state/statestore                     ← enregistrement
  12.8 ms  + 0.5 ms  customer-service      /v1.0/state/statestore/customers-index
  20.2 ms  + 1.2 ms  customer-service      /v1.0/publish/pubsub/customer-created      ← publication
  21.6 ms  +18.1 ms  notification-service  pubsub/customer-created                    ← consommateur 1
  21.6 ms  +15.5 ms  analytics-service     pubsub/customer-created                    ← consommateur 2
  24.8 ms  + 0.5 ms  analytics-service     …/state/statestore/event-e55b…             ← contrôle d'idempotence
  33.6 ms  + 0.8 ms  analytics-service     …/state/statestore/transaction             ← mise à jour atomique
  36.1 ms  + 1.0 ms  notification-service  …/state/statestore
```
**Lecture :**
1. La gateway a répondu en **24,9 ms**, alors que les consommateurs travaillaient encore jusqu'à **37 ms**. Le client n'a **pas attendu** le traitement asynchrone : c'est le découplage, visible.
2. Les deux abonnés reçoivent le message **en parallèle** (21,6 ms tous les deux) : c'est le modèle *fan-out* du pub/sub.
3. Le contexte de trace a **traversé le broker Redis** : c'est la même trace, grâce au `traceparent` dans le CloudEvent.

### Une chaîne synchrone à 2 niveaux (création d'une opportunité)
```
traceID=e0b4bc1ef2ff514a17a6251a4c210fb2
   0.0 ms  +12.3 ms  api-gateway          CallLocal/opportunity-service/opportunities
   0.5 ms  +11.4 ms  opportunity-service  CallLocal/opportunity-service/opportunities
   2.4 ms  + 7.6 ms  opportunity-service  CallLocal/customer-service/customers/2d8f…   ← l'appelant ATTEND
   3.4 ms  + 5.9 ms  customer-service     CallLocal/customer-service/customers/2d8f…
   6.1 ms  + 0.7 ms  customer-service     /v1.0/state/statestore/customer-2d8f…
```
Les durées sont **imbriquées** : le temps de customer-service (5,9 ms) est **inclus** dans celui d'opportunity (11,4 ms), lui-même inclus dans celui de la gateway (12,3 ms). En synchrone, **les latences s'additionnent**.

### Corrélation log → trace (Loki)
```
{namespace="crm"} |= "e0b4bc1ef2ff514a17a6251a4c210fb2"
[api-gateway]      {"level":"info","msg":"requête relayée","traceId":"e0b4bc1e…","method":"POST","appId":"opportunity-service",…}
[customer-service] {"level":"info",…}
```

### Alertes en conditions réelles (arrêt de notification-service et création de 2 clients)
| Temps | Événement |
|---|---|
| 0 s | `lifecycle.ps1 stop -Service notification-service` |
| 50 s | `CRMServiceIndisponible` : **pending** |
| 65 s | `CRMConsommateurEnRetard` : **pending** (lag = 2) |
| 80 s | `CRMServiceIndisponible` : **firing** (critical) |
| 186 s | `CRMConsommateurEnRetard` : **firing** (warning) |
| redémarrage | lag → 0 en < 24 s |
| +39 s | **toutes les alertes résolues automatiquement** |

Reçu par Alertmanager :
```
CRITICAL CRMServiceIndisponible : notification-service n'a plus aucun réplica disponible
WARNING  CRMConsommateurEnRetard : Groupe notification-service : 2 message(s) non consommé(s) sur customer-created
```
L'état **pending** correspond à la clause `for:`. Elle évite les fausses alertes sur des incidents de quelques secondes, comme un pod qui redémarre.

### Coût de la supervision (`kubectl top`)
| Composant | RAM |
|---|---|
| Grafana (3 conteneurs) | 479 Mi |
| Prometheus | 397 Mi |
| Loki | 148 Mi |
| Jaeger | 80 Mi |
| Alloy | 73 Mi |
| Alertmanager, opérateur, kube-state-metrics, node-exporter ×3 | 137 Mi |
| **Total** | **≈ 1,3 Gi**, soit plus que le CRM lui-même (≈ 0,5 Gi) |

C'est un ordre de grandeur classique : **l'observabilité coûte**, et c'est un poste à planifier (phase 8).

---

## 4. Constats et pièges (de bons sujets de discussion)

| Constat | Explication |
|---|---|
| Les métriques `dapr_service_invocation_*` sont absentes | Dans Dapr 1.19 : **`dapr_runtime_service_invocation_*`**. Il faut toujours vérifier les noms réels dans Prometheus avant d'écrire des alertes |
| Le label de destination est `src_app_id` | Sur `res_recv_total` (réponse **reçue**), `src_app_id` désigne le service qui a **émis** la réponse, donc la destination de l'appel |
| Le HPA est monté à 4–5 réplicas pendant le test | La **sonde de supervision** (10 req/s) suffisait à dépasser 70 % d'une request de 50m. Les requests sont trop basses et doivent être **calibrées** sur la consommation observée (phase 8) |
| Le sidecar passe de 9m à ~50m de CPU sous trafic | Coût du **tracing à 100 %**. En production : `samplingRate` de 0.01 à 0.1 |
| Logs `HTTP Request: GET localhost:3500…` | Bruit de la bibliothèque httpx : passée en WARNING (1.3.1 / 1.1.1) |
| Pas de récepteur Alertmanager | Les alertes sont visibles dans Alertmanager et Grafana. En production, on ajouterait un `receiver` e-mail, Slack ou Teams (quelques lignes dans les values) |

---

## 5. Accès et commandes pour la démo
| Outil | URL | Identifiants |
|---|---|---|
| CRM | http://localhost:8080 | — |
| **Grafana** | http://localhost:3000 → dashboard « Mini-CRM : supervision » | `admin` / voir commande ci-dessous |
| **Jaeger** | http://localhost:9411 | — |
| Prometheus | `kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 9090` → http://localhost:9090 | — |
| Alertmanager | `kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-alertmanager 9093` | — |

```powershell
# Mot de passe Grafana
[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl get secret grafana-admin -n monitoring -o jsonpath='{.data.admin-password}')))

# Requêtes PromQL utiles
sum by (app_id, src_app_id) (rate(dapr_runtime_service_invocation_res_recv_total[1m]))   # débit synchrone
max by (stream, group) (redis_stream_group_lag)                                          # lag asynchrone
ALERTS{alertstate="firing"}                                                              # alertes actives

# Requêtes LogQL utiles (Grafana > Explore > Loki)
{namespace="crm", level="error"}
{namespace="crm", app="opportunity-service"} |= "injoignable"
```

**Scénario de démo conseillé** (3 min) : ouvrir le dashboard, arrêter `notification-service`, créer un client dans le CRM, puis montrer le lag qui monte, l'alerte en pending puis firing. Redémarrer le service : le lag revient à 0 et l'alerte se résout. Pour finir, ouvrir la trace de création du client dans Jaeger.

---

## 6. Questions probables du jury

**Q : Pourquoi Prometheus plutôt qu'une solution SaaS (Datadog…) ?**
C'est open source, gratuit, c'est le standard de la CNCF et Kubernetes l'intègre nativement. Dapr expose déjà ses métriques au format Prometheus. Une solution SaaS impliquerait un coût et l'envoi des données hors de l'infrastructure.

**Q : Pourquoi Jaeger et pas Zipkin ?**
Les deux fonctionnent avec Dapr. Jaeger v2 est bâti sur **OpenTelemetry**, le standard actuel : il reçoit l'OTLP nativement, il est plus léger que Zipkin (Java) et son interface est plus riche. Changer de backend ne toucherait que la Configuration Dapr.

**Q : Pourquoi le tracing à 100 % ? Ce n'est pas trop coûteux ?**
Si, et nous l'avons **mesuré** (sidecar de 9m à ~50m de CPU). C'est justifié en démo pour voir chaque requête. En production, on échantillonne de 1 à 10 % : statistiquement suffisant, pour un coût divisé d'autant.

**Q : Comment détectez-vous une panne d'un consommateur asynchrone, puisqu'aucune erreur n'est visible ?**
Par le **lag** des groupes de consommateurs Redis Streams (`redis_stream_group_lag`, via redis_exporter). C'est la différence fondamentale avec le synchrone : une panne synchrone se voit immédiatement (erreurs 5xx), une panne asynchrone est **silencieuse** et se voit seulement par **l'accumulation**.

**Q : Différence entre `pending` et `firing` ?**
La condition est vraie depuis moins longtemps que le `for:` : `pending`. Au-delà : `firing`, et l'alerte part vers Alertmanager. Cela filtre les incidents transitoires, comme un pod qui redémarre en 4 s.

**Q : Qui surveille la supervision ?**
L'alerte `Watchdog`, incluse dans kube-prometheus-stack, est **toujours** en `firing`. Si elle disparaît côté récepteur, c'est la chaîne d'alerte elle-même qui est en panne (*dead man's switch*).

**Q : Les logs JSON, pourquoi ?**
Un log JSON est **structuré** : Loki et Grafana filtrent par champ (`level`, `traceId`, `appId`) sans expression régulière fragile. C'est ce qui permet la corrélation automatique log → trace.
