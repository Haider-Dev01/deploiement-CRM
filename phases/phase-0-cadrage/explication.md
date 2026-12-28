# Phase 0 : cadrage, choix du CRM et architecture

> **Objectif de la phase :** comprendre le sujet, justifier chaque choix et figer l'architecture cible **avant** d'écrire du code.
> cette phase répond à la question : **« Pourquoi avez-vous fait comme ça ? »**

---

## 1. Ce qu'il faut savoir (notions clés)

### CRM
Un **Customer Relationship Management** centralise la relation client : les **clients** (fiche, contact), les **opportunités** (ventes en cours, montant, statut), les **interactions** (notifications, suivi) et le **reporting** (CA gagné, taux de conversion).

### Monolithe et microservices
| | Monolithe | Microservices |
|---|---|---|
| Déploiement | Un seul bloc | Chaque service est déployé indépendamment |
| Scalabilité | On réplique tout | On réplique seulement le service chargé |
| Panne | Tout tombe | Panne isolée, si la communication est bien conçue |
| Technologies | Une seule stack | Polyglotte (ici Python et Node) |
| Complexité | Faible | Élevée : réseau, cohérence, supervision |

**Phrase clé :** les microservices déplacent la complexité **du code vers la communication et l'exploitation**. C'est exactement ce que le sujet nous demande d'étudier.

### Cloud-native
Une application conçue pour le cloud : **conteneurisée** (Docker), **orchestrée** (Kubernetes), **sans état dans les pods** (l'état est stocké à l'extérieur), **observable** et **résiliente** (elle se relève seule).

### Dapr (Distributed Application Runtime)
Dapr est un **runtime** qui tourne en **sidecar** à côté de chaque microservice, c'est-à-dire un second conteneur dans le même pod. Le service ne parle qu'à son sidecar, en HTTP ou gRPC sur `localhost:3500`, et c'est Dapr qui gère :
- l'**invocation de service** (synchrone) : découverte, mTLS, retries, traces ;
- le **pub/sub** (asynchrone) : publication et abonnement à des événements ;
- le **state store** : stockage clé/valeur ;
- les **secrets**, les bindings et les politiques de **résilience**.

```
┌──────────── Pod ────────────┐        ┌──────────── Pod ────────────┐
│ opportunity-service (Node)  │        │ customer-service (Python)   │
│        │ localhost:3500     │        │        ▲                    │
│   ┌────▼─────┐   mTLS/gRPC  │        │   ┌────┴─────┐              │
│   │  daprd   │──────────────┼────────┼──▶│  daprd   │              │
│   └──────────┘              │        │   └──────────┘              │
└─────────────────────────────┘        └─────────────────────────────┘
```

### Synchrone et asynchrone
- **Synchrone** (requête/réponse) : l'appelant **attend** la réponse. C'est simple et la cohérence est immédiate, mais le couplage est fort : si l'appelé tombe, l'appelant échoue (**panne en cascade**), et les latences s'additionnent.
- **Asynchrone** (événements) : l'émetteur **publie et continue**. Le découplage permet d'absorber les pics, et la panne d'un consommateur reste invisible pour l'émetteur. En contrepartie, la cohérence est **éventuelle**, les messages peuvent être dupliqués (il faut donc de l'**idempotence**) et le débogage est plus difficile.

---

## 2. Choix du CRM : pourquoi un mini-CRM développé nous-mêmes

**Option écartée : un CRM open source existant** (SuiteCRM, EspoCRM, Odoo, Twenty).
- Ce sont des **monolithes**, ou presque : une application et une base de données. Ils ne correspondent donc pas à une « architecture microservices ».
- Aucun n'utilise **Dapr**. Il faudrait les découper, ce qui demande des mois de travail sur un code qu'on ne maîtrise pas.
- Ils sont lourds (PHP, MySQL, plusieurs Go de RAM) et peu adaptés à la contrainte « capacité de nos machines ».

**Option retenue : un mini-CRM microservices conçu pour le sujet.**
- **On maîtrise 100 % du code**, donc on peut expliquer chaque appel au jury.
- **L'architecture est conçue pour contenir les deux types de liens** (synchrone et asynchrone), ce qui rend l'analyse demandée démontrable.
- Le code métier est **volontairement simple** (CRUD). L'effort porte sur ce qui est évalué : le déploiement, la communication, l'administration et la fiabilité.
- C'est **léger** : chaque service consomme environ 50 à 100 Mo, donc le tout tient sur un PC portable.
- Il est **polyglotte** (Python et Node), ce qui démontre un atout clé de Dapr : il est indépendant du langage.

> **Argument jury :** « Le sujet évalue le déploiement et l'administration, pas le développement d'un CRM complet. Un CRM existant aurait été un monolithe sans Dapr. J'ai donc conçu un CRM minimal mais **réaliste**, dont l'architecture est taillée pour exposer les problématiques de communication demandées. »

---

## 3. Architecture retenue

```
                         ┌───────────────────────────┐
     Navigateur ───────▶ │ api-gateway (Node/Express)│  sert aussi l'interface web
                         └─────┬──────────────┬──────┘
                Dapr invoke    │              │    Dapr invoke         ── SYNCHRONE
                     ┌─────────▼───┐    ┌─────▼──────────────┐
                     │ customer-   │◀───│ opportunity-       │  « le client existe-t-il ? »
                     │ service     │    │ service            │
                     │ (Python)    │    │ (Node)             │
                     └──────┬──────┘    └────────┬───────────┘
              publish        │                    │ publish                 ── ASYNCHRONE
         « client.created »  ▼                    ▼ « opportunity.won »
                   ┌──────────────────────────────────────────┐
                   │       Dapr Pub/Sub  (Redis Streams)      │
                   └───────────┬───────────────────┬──────────┘
                               ▼                   ▼
                   ┌────────────────────┐ ┌────────────────────┐
                   │ notification-      │ │ analytics-service  │
                   │ service (Node)     │ │ (Python)           │
                   └────────────────────┘ └────────────────────┘

        Dapr State Store (Redis) : chaque service a ses propres clés (préfixe = app-id)
```

| Service | Langage | Rôle | Communication |
|---|---|---|---|
| `api-gateway` | Node (Express) | Point d'entrée unique, sert l'UI web | **Appelle** tous les services en synchrone |
| `customer-service` | Python (FastAPI) | CRUD clients | **Reçoit** des appels synchrones, **publie** `client.created` |
| `opportunity-service` | Node (Express) | CRUD opportunités (ventes) | **Appelle** customer-service en synchrone, **publie** `opportunity.won` |
| `notification-service` | Node (Express) | Simule l'envoi d'e-mails ou d'alertes | **S'abonne** aux événements (asynchrone) |
| `analytics-service` | Python (FastAPI) | KPI : nombre de clients, CA gagné | **S'abonne** aux événements, est interrogé en synchrone par la gateway |

**Pourquoi ce découpage ?** Chaque service correspond à un **domaine métier** (un *bounded context*, au sens du DDD). Il possède **ses propres données** (pattern *database per service*, réalisé avec le préfixe de clé Dapr) et peut être déployé, mis à jour et répliqué **indépendamment**.

**Où se trouvent les cas d'étude de la phase 6 ?**
1. Création d'une opportunité : appel **synchrone** à `customer-service`. Si celui-ci est en panne, la création échoue, ce qui illustre une **panne en cascade**.
2. Une opportunité passe à « gagnée » : un événement **asynchrone** est publié. Si `notification-service` est en panne, la vente est **quand même enregistrée** et la notification arrive au redémarrage, ce qui illustre le **découplage**.

---

## 4. Choix techniques et justifications

| Besoin | Choix | Alternatives | Pourquoi |
|---|---|---|---|
| Conteneurs | **Docker** | Podman | Standard, déjà installé |
| Cluster K8s local | **kind** (Kubernetes in Docker) | minikube, k3d, Docker Desktop K8s | Léger, **multi-nœuds** (1 control-plane et 2 workers, pour simuler la perte d'un nœud), création et destruction en quelques secondes |
| Communication | **Dapr** | Appels HTTP directs, Istio | Imposé par le sujet. Contrairement à Istio, qui ne fait que du réseau, Dapr fournit **en plus** le pub/sub et le state store. Il est plus léger et indépendant du langage |
| Langages | **Python (FastAPI)** et **Node (Express)** | Java, .NET | Images légères, démarrage rapide, démonstration du polyglottisme |
| Broker pub/sub | **Redis Streams** | RabbitMQ, Kafka | Un seul Redis sert de state store **et** de broker, ce qui économise la RAM. Grâce à Dapr, on peut passer à RabbitMQ **sans changer le code** (il suffit de modifier le fichier du composant) |
| Packaging | **Manifests YAML**, puis **Helm** pour l'outillage | Kustomize | YAML d'abord pour bien comprendre et expliquer chaque objet. Helm sert à installer Dapr, Redis et la supervision |
| Supervision | **Prometheus, Grafana, Zipkin** | ELK, Datadog | Open source, intégré nativement avec Dapr (métriques et traces) |
| Sécurité images | **Trivy** | Snyk | Gratuit, en ligne de commande |

> **Argument clé sur Dapr :** « Le code métier ne connaît ni Redis ni l'adresse des autres services. Il parle à `localhost:3500`. Changer de broker, ajouter des retries ou du mTLS se fait **par configuration** et non dans le code. C'est le principe de *separation of concerns* appliqué à l'infrastructure. »

---

## 5. Contrainte « capacité de nos machines »

**Machine :** Intel i5-13420H (8 cœurs, 12 threads) et 23,7 Go de RAM.

**Budget mémoire prévu** (avec des *requests/limits* sur chaque pod) :

| Composant | RAM estimée |
|---|---|
| 5 microservices × (app ~80 Mo et sidecar Dapr ~60 Mo), 1 réplica | ~0,7 Go |
| Plan de contrôle Dapr (operator, sentry, placement, injector) | ~0,4 Go |
| Redis | ~0,1 Go |
| Prometheus, Grafana, Zipkin | ~1,2 Go |
| Nœuds kind (3 conteneurs) et Kubernetes | ~2 Go |
| **Total** | **~4,5 Go**, avec de la marge pour monter à 3 réplicas et pour les tests de charge |

**Mesures prises :**
- `resources.requests/limits` sur chaque conteneur ;
- un seul Redis mutualisé ;
- des images `-slim` ou `-alpine` ;
- Docker Desktop limité à environ 8 Go ;
- `kubectl scale --replicas=0` pour éteindre ce qui ne sert pas.

---

## 6. Plan des phases

| # | Phase | Livrable principal |
|---|---|---|
| 0 | Cadrage et architecture | Ce document |
| 1 | Environnement | Cluster kind et Dapr opérationnels, scripts d'installation |
| 2 | Développement et Docker | 5 services et leurs images `v1` |
| 3 | Déploiement K8s et Dapr | CRM fonctionnel dans le cluster |
| 4 | Cycle de vie | Start/stop, rolling update, rollback, scaling, HPA |
| 5 | Supervision | Dashboards Grafana, traces Zipkin, alertes |
| 6 | Communication | Scénarios de panne sync/async, politiques de résilience |
| 7 | Sécurité | mTLS, contrôle d'accès Dapr, RBAC, NetworkPolicies, Trivy |
| 8 | Administration | Sauvegardes, runbooks, quotas, planification |
| 9 | Fiabilité | Mesures MTTF, MTBF et MTTR avant et après optimisation |
| 10 | Soutenance | Slides, démo, questions/réponses |

La supervision (phase 5) passe **avant** l'analyse de la communication (phase 6), parce qu'on ne peut pas analyser ce qu'on ne voit pas. Les traces Zipkin serviront de **preuves** dans la phase 6.

---

## 7. Questions probables du jury

**Q : Pourquoi ne pas avoir pris un vrai CRM ?**
Voir la section 2 : ce sont des monolithes sans Dapr, trop lourds, et le sujet évalue l'exploitation, pas le métier.

**Q : Pourquoi des microservices pour un si petit CRM ?**
Dans la réalité, un petit CRM serait un monolithe. Ici, l'objectif est **pédagogique** : étudier les problématiques propres aux microservices (communication, déploiement indépendant, résilience) dans un contexte métier compréhensible.

**Q : Pourquoi Dapr plutôt que des appels HTTP directs ?**
Avec des appels directs, il faut coder soi-même la découverte de services, les retries, le chiffrement, les traces et le client du broker, dans **chaque** langage. Dapr fournit tout cela de façon uniforme, via un sidecar, et par configuration.

**Q : Quelle différence entre Dapr et un service mesh comme Istio ?**
Istio agit au niveau **réseau** (mTLS, routage, retries). Dapr agit au niveau **applicatif** : en plus de l'invocation, il propose le pub/sub, le state, les secrets et les bindings. Les deux peuvent cohabiter.

**Q : Quel est le coût du sidecar ?**
Environ 50 à 60 Mo de RAM et quelques millisecondes de latence par appel. C'est le prix de l'abstraction, et nous le mesurerons en phase 5 et en phase 6.

**Q : Pourquoi Redis comme broker et pas Kafka ?**
Pour la contrainte de ressources : Kafka demande plusieurs Go. Redis Streams suffit pour notre volume. Comme Dapr abstrait le broker, la migration se ferait sans toucher au code.
