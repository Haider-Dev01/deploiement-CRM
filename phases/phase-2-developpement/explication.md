# Phase 2 : développement et conteneurisation du mini-CRM

> **Objectif :** développer les 5 microservices, les faire communiquer **uniquement via Dapr**, les empaqueter en images Docker `1.0.0` et **prouver** qu'ils fonctionnent, avant Kubernetes.
> Au jury, cette phase répond à : **« Comment vos microservices communiquent-ils, concrètement ? »**

---

## 1. Ce qu'il faut savoir

### L'API Dapr : tout passe par `localhost:3500`
Le code n'utilise **aucun SDK** Dapr : de simples requêtes HTTP vers le sidecar. Chaque appel est donc visible et explicable.

| Brique Dapr | Requête HTTP vers le sidecar | Usage dans le CRM |
|---|---|---|
| **Service invocation** (sync) | `GET/POST localhost:3500/v1.0/invoke/<app-id>/method/<chemin>` | gateway → services, opportunity → customer |
| **Pub/Sub** (async) | `POST localhost:3500/v1.0/publish/pubsub/<topic>` | publication des événements métier |
| **State store** | `GET/POST localhost:3500/v1.0/state/statestore[/<clé>]` | persistance des données de chaque service |
| **Transaction d'état** | `POST localhost:3500/v1.0/state/statestore/transaction` | mise à jour atomique dans analytics |
| **Abonnement** | Dapr appelle `GET /dapr/subscribe` sur l'application | déclaration des topics écoutés |

> **Phrase clé :** « Mes services ne connaissent ni Redis, ni l'adresse IP des autres services. Ils connaissent seulement un **app-id** et un **nom de composant**. Tout le reste est de la configuration Dapr. »

### Le format CloudEvents
Dapr enveloppe chaque message publié dans un **CloudEvent** (standard de la CNCF) : `id` unique, `source`, `type`, `topic`, `traceid` et `data` (notre objet métier). L'`id` sert à l'**idempotence**.

### Livraison « at-least-once »
Dapr garantit qu'un message est livré **au moins une fois**. Il peut donc arriver **deux fois** (après un redémarrage ou un timeout). Le consommateur doit être **idempotent** : traiter deux fois le même message doit donner le même résultat.

Le consommateur répond à Dapr :
- `SUCCESS` : message traité, on l'acquitte ;
- `RETRY` : échec temporaire, Dapr le relivrera ;
- `DROP` : message invalide, on l'abandonne.

### Concurrence optimiste (ETag)
Plusieurs réplicas peuvent modifier la même clé en même temps (en phase 4). Chaque lecture renvoie un **ETag** (version de la donnée), et l'écriture est **conditionnelle** : elle échoue si quelqu'un a modifié la clé entre-temps. On relit alors et on réessaie. Sans cela, on aurait des **mises à jour perdues** (*lost updates*).

---

## 2. Ce qui a été fait

### Les 5 microservices
| Service | Langage | Port | Endpoints | Rôle Dapr |
|---|---|---|---|---|
| `api-gateway` | Node 22 / Express | 3000 | `/`, `/api/*`, `/api/health` | **Appelant sync** de tous les services ; sert l'interface web |
| `customer-service` | Python 3.12 / FastAPI | 8000 | CRUD `/customers` | **Appelé sync** ; **publie** `customer-created` |
| `opportunity-service` | Node 22 / Express | 3000 | `/opportunities`, `PATCH …/stage` | **Appelle sync** customer-service ; **publie** `opportunity-created`, `opportunity-won` |
| `notification-service` | Node 22 / Express | 3000 | `/notifications` | **Abonné** à `customer-created` et `opportunity-won` |
| `analytics-service` | Python 3.12 / FastAPI | 8000 | `/stats` | **Abonné** aux 3 topics ; appelé en sync par la gateway |

### Flux métier complet
```
1. POST /api/customers ──sync──▶ customer-service ──save──▶ state store
                                        └──publish "customer-created"──▶ notification, analytics

2. POST /api/opportunities ──sync──▶ opportunity-service
                                        ├──sync GET customers/{id}──▶ customer-service  (le client existe ?)
                                        │      404 → 400 « client inexistant »
                                        │      panne → 503 « customer-service injoignable »
                                        └──publish "opportunity-created"──▶ analytics

3. PATCH /api/opportunities/{id}/stage {WON} ──▶ opportunity-service
                                        └──publish "opportunity-won"──▶ notification, analytics
```

### Choix de conception à défendre
| Choix | Justification |
|---|---|
| **Pas de SDK Dapr**, uniquement HTTP | Code transparent et identique en Python et en Node ; montre que Dapr est indépendant du langage |
| **Database per service** | Un seul Redis physique, mais Dapr **préfixe chaque clé par l'app-id** (`customer-service\|\|customer-…`) : aucun service ne peut lire les données d'un autre |
| **Clés préfixées** et **UUID validés** | `customer-<uuid>` : impossible de lire une clé interne (ex. l'index) via l'API |
| **Index avec ETag** | Redis ne permet pas de « lister » via l'API d'état Dapr : on maintient un index des clés, protégé par concurrence optimiste |
| **Dénormalisation** | L'opportunité stocke `customerName` : l'affichage ne dépend plus de customer-service (moins d'appels sync) |
| **Idempotence** dans les consommateurs | notification : la clé `notification-<id de l'événement>` existe déjà, donc on ignore. analytics : marqueur `event-<id>` |
| **Transaction** dans analytics | KPI et marqueur « déjà traité » sont écrits **ensemble ou pas du tout**, pour ne jamais compter deux fois |
| **Timeout de 3 s** sur l'appel sync | Un service lent ne doit pas bloquer l'appelant indéfiniment |
| **En-têtes `X-Instance` / `X-Version`** | Permettent de voir **quel pod** et **quelle version** a répondu (démos réplicas et rolling update en phase 4) |
| **Logs JSON** | Une ligne = un événement structuré, exploitable par Loki et Grafana (phase 5) |
| **Arrêt propre (SIGTERM)** | Kubernetes envoie SIGTERM avant de tuer un pod : on termine les requêtes en cours (zéro erreur pendant un rolling update) |
| **UI : blocs indépendants** | La panne d'un service n'empêche pas l'affichage des autres (dégradation gracieuse) |

### Images Docker
| Bonne pratique | Mise en œuvre |
|---|---|
| Image de base légère | `python:3.12-slim`, `node:22-alpine` |
| Cache des couches | Dépendances copiées et installées **avant** le code |
| Builds reproductibles | Versions figées (`requirements.txt`, `package-lock.json`, `npm ci`) |
| **Non-root** | `USER 10001` (Python) et `USER 1000` (Node), en **UID numérique** pour `runAsNonRoot` (phase 7) |
| Version dans l'image | `ARG/ENV APP_VERSION` injecté par `docker build --build-arg` |
| `.dockerignore` | Exclut `node_modules`, `__pycache__`, etc. |

Images produites : `crm/<service>:1.0.0`, via `infra/scripts/build-images.ps1 -Version 1.0.0`.

### Test local sans Kubernetes : `local/docker-compose.yml`
Chaque service est accompagné d'un conteneur `daprd` en `network_mode: service:<app>`, ce qui revient à **partager le même `localhost`**, exactement comme dans un pod. Les composants Dapr (`local/components/`) pointent vers un Redis local.

---

## 3. Preuves (résultats des tests)

### Test de bout en bout : `infra/scripts/e2e-test.ps1`, **11/11 OK**
```
[OK] customer-service / opportunity-service / notification-service / analytics-service = UP
[OK] client créé
[OK] opportunité créée, customerName récupéré par l'appel synchrone
[OK] client inexistant refusé (HTTP 400)
[OK] étape = WON
[OK] analytics : clients +1, ventes gagnées +1      ← effets asynchrones
[OK] notifications client et vente reçues            ← effets asynchrones
```

### Première démonstration synchrone / asynchrone (approfondie en phase 6)
| Scénario | Résultat observé | Conclusion |
|---|---|---|
| **Sync** : customer-service arrêté, puis création d'une opportunité | `HTTP 503` après **3 151 ms** (timeout) | **Couplage fort** : la panne se propage à opportunity-service |
| **Async** : notification-service arrêté, puis création d'un client | Client créé à **07:33:02** ; service redémarré à 07:33:13 ; notification traitée à **07:33:14** | **Découplage** : rien n'est perdu, le message attend dans Redis Streams |

### Isolation des données, vue dans Redis (`redis-cli --scan`)
```
analytics-service||stats                       ← données d'analytics
analytics-service||event-02439068-…            ← marqueurs d'idempotence
customer-service||customer-0e50102f-…          ← données de customer-service
customer-created                               ← le *stream* Redis du topic (file de messages)
```
Le préfixe `app-id||` est ajouté **par Dapr**, sans rien dans le code. On voit aussi que les topics pub/sub sont de simples **Redis Streams**.

### Découverte : le rôle du conteneur `pause` dans Kubernetes
En docker-compose, redémarrer **seulement** le conteneur applicatif casse son sidecar. L'application obtient un nouvel espace réseau, et le sidecar reste attaché à l'ancien. Dans Kubernetes, c'est le conteneur **`pause`** qui **détient l'espace réseau du pod**. L'application et le sidecar peuvent redémarrer sans perdre leur `localhost` commun. C'est un bon exemple de ce que le **pod** apporte par rapport à de simples conteneurs.

### Consommation mesurée (`docker stats`)
| Composant | RAM |
|---|---|
| Services Python (×2) | ~35 Mo chacun |
| Services Node (×3) | ~20 Mo chacun |
| Sidecars `daprd` (×5) | ~27 Mo chacun |
| Redis | ~4 Mo |
| **Total du CRM** | **~270 Mo** |

Le sidecar représente environ **55 %** de la mémoire : c'est le **coût de l'abstraction Dapr**, à mentionner au jury.

---

## 4. Limites connues (à assumer devant le jury)

1. **Écriture double (*dual write*)** : on enregistre l'état **puis** on publie l'événement. Si le service plante entre les deux, l'événement est perdu. La solution est le pattern **Transactional Outbox**, que Dapr supporte nativement (`outboxPublishPubsub` sur le state store). Nous l'aborderons en phase 6.
2. **Index des clés** : acceptable pour un mini-CRM. En production, on utiliserait une vraie base (PostgreSQL) avec des requêtes.
3. **Pas d'authentification utilisateur** : hors du périmètre du sujet, centré sur l'infrastructure. La sécurité **entre services** (mTLS et contrôle d'accès) est traitée en phase 7.

---

## 5. Commandes à connaître
```powershell
infra\scripts\build-images.ps1 -Version 1.0.0                 # construire les images
docker compose -f local\docker-compose.yml up -d              # lancer le CRM en local
infra\scripts\e2e-test.ps1 -BaseUrl http://localhost:8081      # test de bout en bout
docker compose -f local\docker-compose.yml logs -f notification-service
docker compose -f local\docker-compose.yml down               # tout arrêter
```
Interface web locale : **http://localhost:8081**

---

## 6. Questions probables du jury

**Q : Pourquoi deux langages ?**
Pour démontrer que Dapr est **indépendant du langage** : un service Node appelle un service Python sans rien savoir de lui. En entreprise, chaque équipe choisit la technologie adaptée à son service.

**Q : Pourquoi ne pas utiliser le SDK Dapr ?**
L'API HTTP suffit et rend chaque interaction **explicite**. Le SDK n'est qu'une surcouche de confort, et il aurait masqué les mécanismes à expliquer.

**Q : Pourquoi l'opportunité appelle-t-elle customer-service en synchrone, et pas en asynchrone ?**
Parce que c'est une **validation** : on a besoin de la réponse **avant** de créer l'opportunité. Une notification, en revanche, peut arriver plus tard. Règle : **synchrone quand on a besoin de la réponse pour continuer, asynchrone quand on informe**.

**Q : Que se passe-t-il si un message est reçu deux fois ?**
Rien : les consommateurs sont idempotents. L'`id` du CloudEvent est mémorisé, et un doublon est ignoré.

**Q : Deux réplicas d'analytics reçoivent-ils le même message ?**
Non. Les réplicas d'un même app-id forment un **groupe de consommateurs** Redis Streams (*competing consumers*) : chaque message est traité par **un seul** réplica. Et si une relivraison survient, l'idempotence protège.

**Q : Que veut dire « cohérence éventuelle » ?**
Juste après la création d'un client, le tableau de bord peut afficher l'ancien total pendant quelques millisecondes. Les données **finissent** par être cohérentes. C'est le prix du découplage asynchrone, en application du **théorème CAP** : on privilégie la disponibilité.
