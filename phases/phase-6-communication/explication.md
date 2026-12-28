# Phase 6 : analyse de la communication entre microservices (synchrone et asynchrone)

> **Objectif (cœur du sujet) :** provoquer **volontairement** les pannes typiques d'un système distribué, **mesurer** leur impact sur les liens synchrones et asynchrones, puis les corriger avec les mécanismes de résilience de Dapr. Chaque correction est **remesurée**.
> Au jury, cette phase répond à : **« Quels problèmes de communication avez-vous rencontrés, et comment les avez-vous résolus ? »**

---

## 1. Ce qu'il faut savoir

### Les 8 illusions de l'informatique distribuée (Deutsch, Sun, 1994)
Le réseau est fiable · la latence est nulle · la bande passante est infinie · le réseau est sûr · la topologie ne change pas · il y a un seul administrateur · le transport ne coûte rien · le réseau est homogène.
Un monolithe fait des **appels de fonction**, qui ne tombent jamais en panne « à moitié ». Les microservices font des **appels réseau**, qui peuvent être lents, échouer, réussir sans que l'appelant le sache, ou arriver deux fois.

### Synchrone et asynchrone : le comparatif
| Critère | Synchrone (service invocation) | Asynchrone (pub/sub) |
|---|---|---|
| Couplage temporel | **Fort** : les deux services doivent être UP | **Faible** : le broker sert de tampon |
| Panne de l'appelé | **Se propage** à l'appelant (cascade) | **Invisible** pour l'émetteur, le message attend |
| Latence | **S'additionne** le long de la chaîne | Le client n'attend pas le traitement |
| Cohérence | Immédiate | **Éventuelle** |
| Détection d'une panne | Immédiate (erreurs 5xx) | **Silencieuse** : visible uniquement par le *lag* |
| Livraison | Exactement 1 appel… ou plusieurs avec les réessais | **Au moins une fois** (*at-least-once*), donc des doublons possibles |
| Usage dans le CRM | Valider qu'un client existe (on a **besoin** de la réponse) | Notifier, calculer des KPI (on **informe**) |

### Les patterns de résilience (fournis par Dapr, sans code)
| Pattern | Rôle | Danger s'il est mal réglé |
|---|---|---|
| **Timeout** | Ne jamais attendre indéfiniment | Trop long : les ressources restent bloquées ; trop court : fausses pannes |
| **Retry** (réessai) | Absorber les erreurs **transitoires** | Doublons (POST non idempotent), **amplification** des appels, aggravation de la surcharge |
| **Circuit breaker** | Après N échecs, **échouer immédiatement** pendant un temps (protège l'appelant ET laisse le service récupérer) | S'ouvrir sur de simples erreurs transitoires et **aggraver** la panne |
| **Dead-letter queue** | Mettre à l'écart un message qui échoue toujours, sans bloquer le flux | Sans réessais préalables, **chaque** erreur passagère finit en DLQ |
| **Idempotence** | Traiter 2 fois le même message ou la même requête = 1 seul effet | — |
| **Transactional outbox** | Enregistrer et publier de façon **atomique** | — |

### États du circuit breaker
```
          N échecs                 délai (10 s) écoulé
 FERMÉ ─────────────▶ OUVERT ─────────────────▶ DEMI-OUVERT ── 1 appel test réussi ──▶ FERMÉ
 (normal)             (échec immédiat)           (1 appel autorisé) ── échec ──▶ OUVERT
```

---

## 2. Outillage construit

| Outil | Rôle |
|---|---|
| **Injection de pannes** dans `customer-service` 1.4.0+ | Latence (`delayMs`), erreurs 500 aléatoires (`errorRate`), crash entre écriture et publication (`crashBeforePublish`) |
| **Injection de pannes** dans `notification-service` 1.2.0+ | Taux d'échec du consommateur ; message **empoisonné** (nom contenant `POISON`) |
| `infra/scripts/chaos.ps1` | Active ou désactive les pannes sur **tous** les pods d'un service, via un **port d'administration 9000** (ni exposé par un Service ni relayé par Dapr : seul un opérateur avec `kubectl exec` y accède) |
| `infra/scripts/bench.ps1` | N requêtes : taux de succès, codes HTTP, p50/p95/max |
| `infra/scripts/probe.ps1` | Disponibilité continue (phase 4) |
| `infra/scripts/node-failure.ps1` | Arrêt brutal d'un nœud, chronologie et disponibilité |

Pendant les mesures, le **HPA de customer-service est figé à 2 réplicas**. Un premier essai avait été faussé : le HPA avait créé des pods **sans** panne injectée au milieu de la mesure. C'est un biais à toujours contrôler.

---

## 3. Résultats : AVANT et APRÈS la politique de résilience

La politique finale est dans `infra/k8s/dapr/resiliency.yaml` (une ressource `Resiliency`, appliquée par les sidecars).

### Tableau de synthèse
| # | Scénario | Mesure | **AVANT** (sans résilience) | **APRÈS** (politique finale) |
|---|---|---|---|---|
| S0 | Nominal | GET clients / POST opportunités | 100 % · p50 31 ms / 100 % · p50 64 ms | 100 % · p50 37 ms / 100 % · p50 76 ms (surcoût négligeable) |
| **S3** | **30 % d'erreurs 500** sur customer | GET clients (gateway → customer) | **70,0 %** | **99,0 %** (p95 240 ms) |
| | | POST opportunités (opp. → customer) | **66,7 %** | **98–100 %** |
| **S2** | **Latence 4 s** sur customer | GET clients | 100 % mais **4 070 ms** chacune | Pire cas **2,6 s**, puis circuit ouvert : **échec en 13 ms** |
| | | POST opportunités | 0 %, **3 032 ms** chacune (timeout applicatif) | Pire cas **2,8 s**, puis **13 ms** |
| | | GET stats (analytics, non concerné) | 100 %, 17 ms | 100 %, 24 ms : **pas de contagion** |
| **S1** | **customer arrêté** (0 pod) | GET clients / POST opportunités | 0 %, échec **rapide** (20–36 ms) | 0 %, échec rapide (12–25 ms) |
| | | GET stats | 100 % | 100 % |
| **S4** | **Rolling restart** de customer (sonde) | Disponibilité | 99,88 % (phase 4 : 1 erreur) | **100 % (2 essais, 0 erreur sur 1 303)** |
| **S6a** | **Consommateur en panne 8 s** | Sort du message | **En DLQ en 2 s, après 1 seule tentative** | **Livré** à +15 s, après rétablissement, **sans DLQ** |
| **S6b** | **Message empoisonné** | Sort du message | — | **DLQ après 7 tentatives (13,8 s)** ; les autres messages passent |
| **S7** | **Même événement livré 2 fois** | KPI / notifications | — | KPI +1 (pas +2), 1 notification, log « déjà traité, ignoré » |
| **S9** | **Crash entre écriture et publication** | Cohérence | **Client enregistré ×2**, 0 événement, KPI désynchronisé, l'utilisateur voit une erreur | **1 client, 1 événement, 1 notification**, l'utilisateur reçoit **201** |

### Lecture scénario par scénario

**S3 : erreurs transitoires et réessais.** 3 tentatives indépendantes à 30 % d'échec : 0,3³ = 2,7 % d'échec résiduel en théorie (2 réessais), contre 1 % mesuré. Le prix : le p95 passe de ~50 à ~240 ms, puisque les réessais coûtent du temps.

**S2 : latence et circuit breaker.** Avant, chaque utilisateur attend 4 s (ou 3 s pour un échec), et les ressources de **tous** les services de la chaîne restent bloquées. Après, le **budget de temps** coupe à 2,6 s au pire, puis le circuit s'ouvre et l'échec est **immédiat**. La **dégradation est contrôlée** : analytics et l'interface restent fonctionnels.
> « Lent » est pire que « mort » : un service mort échoue vite (S1 : 20 ms), un service lent **immobilise** ses appelants. Le timeout et le circuit breaker transforment une lenteur en échec rapide.

**S1 : service arrêté.** Sans pod, Dapr échoue déjà vite (aucune adresse à joindre). Le lien synchrone **propage** la panne : créer une opportunité est impossible. Analytics reste à 100 %, car il ne dépend pas de customer.

**S4 : rolling restart.** L'erreur résiduelle de la phase 4 (connexion gRPC réutilisée vers un pod qui s'arrête) est absorbée par **un** réessai de 100 ms : **100 %**.

**S6 : asynchrone, réessais et dead-letter.** Le constat AVANT est contre-intuitif : avec une DLQ mais **sans** politique de réessai, Dapr envoie le message en DLQ **dès le premier échec**. Une panne de 8 s du fournisseur d'e-mail obligerait un opérateur à rejouer chaque message à la main. APRÈS, la livraison est réessayée de façon exponentielle (0,5 s → 5 s, 6 fois, ≈ 20 s) : la panne passagère est **absorbée**, et seul le vrai message empoisonné finit en DLQ, consultable via `GET /api/notifications/dead-letters`.

**S7 : idempotence.** Le même CloudEvent (même `id`) publié deux fois : analytics vérifie son marqueur `event-<id>` (transaction atomique), notification vérifie la clé `notification-<id>`. **Effet unique.**

**S9 : écriture double (*dual write*).** C'est le problème le plus subtil :
```
AVANT (v1.4.0) : save(client) ──✓──  💥 crash  ──✗── publish(customer-created)
  → client en base, AUCUN événement : KPI et notifications désynchronisés pour toujours
  → le réessai Dapr du POST a recréé le client : 2 enregistrements (POST non idempotent)
  → l'utilisateur reçoit une erreur 500 alors que la création a eu lieu
```
**Solution en 2 volets (v1.5.1 et gateway 1.3.1) :**
1. **Transactional outbox de Dapr** (composant `customer-store`). L'enregistrement **et** la publication font partie d'**une seule transaction**. Dapr écrit d'abord le message dans une file interne, valide la transaction, puis publie. Un crash à n'importe quel moment ne peut plus séparer l'état de l'événement.
2. **Clé d'idempotence** : la gateway (et l'interface, par saisie de formulaire) envoie un `Idempotency-Key`. Le service le mémorise **avant** la transaction. Un réessai, de Dapr ou de l'utilisateur, avec la même clé renvoie le **même** client.

```
APRÈS : crash juste après la transaction
  → l'outbox publie quand même customer-created          (KPI +1, notification reçue)
  → le réessai Dapr atteint l'autre pod : « requête rejouée, client existant renvoyé » → 201
  → 1 seul enregistrement, l'utilisateur ne voit rien
```

---

## 4. Ce que les mesures nous ont appris (erreurs de réglage corrigées)

| # | Réglage initial | Problème mesuré | Réglage final |
|---|---|---|---|
| 1 | Circuit breaker `consecutiveFailures >= 5` | Les compteurs portent sur les **tentatives** (réessais inclus). Avec 30 % d'erreurs, le circuit s'ouvrait sur un pod : **32,5 % d'échecs, pire que sans résilience (30 %)** | `consecutiveFailures >= 8 \|\| (requests >= 20 && totalFailures*2 >= requests)` : s'ouvre seulement sur une panne franche |
| 2 | Timeout 2 s + 3 réessais **sur tous les services**, y compris opportunity | **Amplification** : la gateway réessaie opportunity (×4), qui réessaie customer (×4), soit jusqu'à **16 appels** par requête utilisateur, et des pires cas à **5 s** | Réessais **uniquement au plus près de la panne** (customer, notification, analytics) ; **aucun** réessai sur la création d'opportunité |
| 3 | Réessais sur un POST de création | **Doublons** (S9 AVANT : 2 clients) | **Idempotency-Key** et outbox |
| 4 | Délais non coordonnés | Un appelant abandonnait **avant** son appelé : travail gâché | **Budget décroissant** : gateway 5 s > appel opportunity 4 s > timeout applicatif 3 s > tentatives vers customer 3 × 800 ms + 2 × 100 ms = 2,6 s |
| 5 | Retry sur `DeadlineExceeded` (gRPC 4) | Réessayer un appel qui a déjà pris trop de temps multiplie l'attente | Codes réessayés : `2,8-11,13,14` (pas 1 ni 4) |
| 6 | DLQ sans réessai | Chaque erreur passagère part en DLQ | `retry-livraison` exponentielle avant la DLQ |
| 7 | Outbox : objet JSON publié tel quel | Dapr publie `map[name:B]` (format Go) ; et **chaque** opération de la transaction est publiée | **Projection** (`outbox.projection: "true"`) : on stocke l'objet, on publie une chaîne JSON maîtrisée ; l'index est écrit **hors** transaction |
| 8 | Consommateurs naïfs | Un message mal formé produisait « Nouveau client : undefined » | **Lecteur tolérant** (objet ou chaîne JSON) et **validation** des champs obligatoires, sinon DROP |
| 9 | Ordre index → transaction | Crash après la transaction, avant l'index : client **invisible** dans la liste | Index **avant** la transaction : une entrée orpheline est filtrée à la lecture, donc sans effet |

> **Message clé pour le jury :** « Les mécanismes de résilience ne sont pas magiques : **mal calibrés, ils aggravent les pannes**. Je l'ai mesuré (circuit breaker : 32,5 % d'échecs, amplification des réessais : 16 appels pour 1). La bonne configuration découle de mesures : budget de temps décroissant, réessais uniquement sur l'idempotent et au plus près de la panne, circuit breaker sur les pannes franches. »

### Particularités de Dapr découvertes
- Le circuit breaker d'une cible *app* est **par méthode** (`customer-service:customers/<id>`), et non par service.
- La politique `Resiliency` remplace les réessais intégrés de Dapr (`DaprBuiltInServiceRetries`, backoff de 1 s).
- Le timeout s'applique **par tentative**.

---

## 5. Perte d'un nœud (S8)

### S8-A : arrêt brutal de `crm-worker` avec les réglages par défaut de Kubernetes
Placement au moment de la panne : **les 2 réplicas de customer-service**, opportunity et analytics sur `crm-worker` ; gateway, notification et Redis sur `crm-worker2`.

Chronologie relevée par `node-failure.ps1` :
| Temps | Ce que voit Kubernetes |
|---|---|
| 0 s | `docker stop crm-worker` : le nœud disparaît brutalement |
| +4 s → +340 s | Les pods du nœud mort restent affichés **`2/2 Running`**. L'API ne sait pas qu'ils sont morts (statut figé, le kubelet ne répond plus) |
| ~+40 s | Le nœud passe `NotReady` et reçoit le taint `node.kubernetes.io/unreachable:NoExecute` |
| **+345 s** | **Éviction** des pods (`Terminating`) et création des remplaçants sur `crm-worker2` |
| +351–357 s | Remplaçants prêts (opportunity, analytics, customer ×2) |
| +421 s | Nœud redémarré |

**Durée d'indisponibilité de customer-service, opportunity-service et analytics-service : ≈ 6 minutes** (≈ 40 s de détection + **300 s de tolérance par défaut** + ≈ 10 s de démarrage).

**Trois enseignements :**
1. **Tolérance par défaut de 300 s.** Kubernetes attend 5 minutes avant d'évacuer les pods d'un nœud injoignable, au cas où ce ne serait qu'une coupure réseau passagère. Pour un service critique, c'est l'essentiel du **MTTR**.
2. **`ScheduleAnyway` n'est qu'une préférence** : les 2 réplicas de customer-service étaient sur **le même nœud**. Avoir 2 réplicas n'a donc **rien** apporté face à la perte de ce nœud.
3. **Redis est un point unique de défaillance (SPOF) et il est attaché à son nœud** : son volume `local-path` est lié physiquement à `crm-worker2`. Si **ce** nœud tombe, Redis ne peut pas être replacé ailleurs, et tout le CRM (état et pub/sub) est arrêté jusqu'au retour du nœud. En production : Redis répliqué (Sentinel) ou service managé, avec un stockage réseau.

> Les mesures de disponibilité des sondes n'ont pas pu être recueillies : la machine a manqué de mémoire pendant le test, et le processus de collecte a été arrêté par le système. La chronologie ci-dessus, relevée directement auprès de Kubernetes, reste valide.

### S8-B : corrections appliquées et mesurées
```yaml
topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: kubernetes.io/hostname
    whenUnsatisfiable: DoNotSchedule   # OBLIGATION de répartir (au lieu de ScheduleAnyway)
    nodeTaintsPolicy: Honor            # un nœud en panne n'est pas compté (sinon il bloque le replacement)
tolerations:                           # évacuation après 30 s au lieu de 300 s
  - { key: node.kubernetes.io/unreachable, operator: Exists, effect: NoExecute, tolerationSeconds: 30 }
  - { key: node.kubernetes.io/not-ready,  operator: Exists, effect: NoExecute, tolerationSeconds: 30 }
```
**Deux pièges supplémentaires découverts en appliquant ces corrections :**
1. **Le rollout faussait la répartition.** Malgré `DoNotSchedule`, les 2 nouveaux pods de customer-service ont été placés sur le même nœud. Le calcul comptait aussi les **anciens pods en cours d'arrêt**, situés sur l'autre nœud, et Kubernetes ne réévalue jamais la répartition après coup. Correction : `matchLabelKeys: [pod-template-hash]`, qui ne compare que les pods de la **même révision**.
2. **La gateway n'avait qu'un réplica.** C'est le point d'entrée **unique** : la perdre coupe tout le CRM. Son HPA passe à `minReplicas: 2`, avec un pod par nœud.

Placement au moment de la panne : gateway ×2 et customer ×2 **répartis sur les 2 nœuds** ; analytics et notification (1 réplica) sur `crm-worker` ; opportunity et Redis sur `crm-worker2`.

| Temps | Ce que voit Kubernetes |
|---|---|
| 0 s | `docker stop crm-worker` |
| ~+38 s | Nœud `NotReady` |
| **+77 s** | **Éviction** des pods du nœud mort (≈ 40 s de détection + **30 s** de tolérance), contre **+345 s** en S8-A |
| +83 s | Remplaçants d'analytics et de notification prêts sur `crm-worker2` |
| +153 s | Nœud redémarré |

| Mesure (sonde toutes les 250 ms) | S8-A (défaut) | **S8-B (corrigé)** |
|---|---|---|
| Éviction des pods du nœud mort | +345 s | **+77 s** (4,5 fois plus vite) |
| Service à 1 réplica (analytics) : plus longue coupure | ≈ 6 min (éviction + démarrage) | **82 s** |
| Service à 2 réplicas répartis (customer, via la gateway ×2) : plus longue coupure | ≈ 6 min (les 2 réplicas étaient sur le nœud mort) | **20 s** |
| Disponibilité sur la fenêtre de 240 s | — (mesure perdue) | analytics 65,5 % · **customer 85,4 %** |

**Pourquoi reste-t-il 20 s de coupure, alors qu'un réplica de chaque service survit ?** Pendant les ~40 s qui précèdent le passage `NotReady`, Kubernetes croit le nœud vivant. kube-proxy continue d'envoyer une partie des connexions vers la gateway morte, et le sidecar de la gateway survivante garde sa connexion gRPC vers le customer mort. Ces requêtes **attendent jusqu'au timeout** au lieu d'échouer immédiatement. Pour descendre en dessous, il faudrait une détection plus rapide (réglages du control-plane), des sondes actives côté répartiteur, ou un service mesh. C'est hors de portée d'un cluster kind, mais c'est une limite à connaître.

**Conclusion S8 :** la redondance **n'est réelle que si les réplicas sont sur des nœuds différents**, et le temps de bascule dépend surtout du **délai de détection et d'éviction**, pas du redémarrage des pods (≈ 6 s). Ces durées serviront de base au calcul du **MTTR** en phase 9.

---

## 6. Versions livrées pendant cette phase
| Service | Version | Apport |
|---|---|---|
| customer-service | 1.4.0 | Injection de pannes (port admin 9000) |
| | 1.5.0 → **1.5.1** | Transactional outbox, idempotence, index avant la transaction |
| notification-service | 1.2.0 → **1.3.0** | Injection de pannes, DLQ, lecteur tolérant, validation |
| analytics-service | **1.2.0** | Lecteur tolérant, validation |
| api-gateway | 1.3.0 → **1.3.1** | Idempotency-Key (gateway, puis interface) |
| — | `resiliency.yaml` | Politique de résilience Dapr |
| — | `customer-store.yaml` | State store avec outbox |

---

## 7. Commandes pour la démo
```powershell
# Injecter / retirer une panne
infra\scripts\chaos.ps1 -Service customer-service -ErrorRate 0.3
infra\scripts\chaos.ps1 -Service customer-service -DelayMs 4000
infra\scripts\chaos.ps1 -Service customer-service -Reset
infra\scripts\chaos.ps1 -Service notification-service -ErrorRate 1

# Mesurer
infra\scripts\bench.ps1 -Path customers -Count 100

# Voir la politique et l'état des circuits
kubectl get resiliency -n crm -o yaml
kubectl logs deploy/api-gateway -n crm -c daprd | Select-String "changed state"

# Dead-letter
Invoke-RestMethod http://localhost:8080/api/notifications/dead-letters
```
**Démo conseillée (5 min) :**
1. Activer 30 % d'erreurs avec la résilience retirée (`kubectl delete resiliency crm-resiliency -n crm` puis restart) : ~70 %.
2. Réappliquer la politique : ~99 %.
3. Activer une latence de 4 s et montrer l'ouverture du circuit dans les logs et Grafana.
4. Créer un client « POISON » et le montrer en DLQ ; les autres clients sont notifiés normalement.

---

## 8. Questions probables du jury

**Q : Pourquoi ne pas tout faire en asynchrone, puisque c'est plus résilient ?**
Parce que certaines opérations ont **besoin de la réponse** pour continuer : on ne crée pas une opportunité pour un client inexistant. L'asynchrone apporte aussi la cohérence éventuelle, les doublons, la difficulté de débogage et la panne silencieuse. Règle : **synchrone pour interroger ou valider, asynchrone pour informer**.

**Q : Les réessais ne risquent-ils pas d'empirer une surcharge ?**
Si : c'est la **tempête de réessais** (*retry storm*). Nous l'avons mesurée (16 appels pour 1). Les remèdes appliqués : peu de réessais (2), seulement au plus près de la panne, et un circuit breaker qui coupe quand le service est vraiment en difficulté. En production, on ajoute de l'aléa (*jitter*) dans les délais.

**Q : Comment garantir qu'un message n'est traité qu'une fois ?**
On ne peut pas garantir « exactement une fois » sur un réseau. On garantit « **au moins une fois** » (le broker relivre) et on rend le consommateur **idempotent** : l'`id` du CloudEvent est mémorisé, dans la même transaction que l'effet pour analytics. « Au moins une fois » + idempotence = « effectivement une fois ».

**Q : Qu'est-ce que le problème du *dual write* ?**
Écrire dans deux systèmes (la base, puis le broker) sans transaction commune : un crash entre les deux laisse une incohérence **définitive**. Nous l'avons provoqué (client sans événement), puis résolu avec le **Transactional Outbox** de Dapr.

**Q : Pourquoi un circuit breaker si un timeout suffit ?**
Le timeout limite chaque appel à 800 ms, mais 1 000 utilisateurs attendraient quand même 800 ms chacun, et 1 000 appels continueraient d'accabler le service malade. Le circuit ouvert répond en **13 ms** et **n'envoie plus rien** au service, ce qui lui laisse le temps de récupérer.

**Q : Pourquoi la DLQ plutôt que réessayer indéfiniment ?**
Un message empoisonné réessayé à l'infini consomme des ressources pour rien et pollue les logs et les métriques. Mis à l'écart, il est **conservé** pour analyse et rejeu, et ne gêne plus les autres.

**Q : Avez-vous modifié le code pour la résilience ?**
Pour timeouts, réessais, circuit breaker et DLQ : **non**, c'est de la configuration Dapr (YAML). Le code a changé pour ce qui relève du **métier** : l'idempotence (seul le service sait ce qu'est « le même client ») et la validation des messages.
