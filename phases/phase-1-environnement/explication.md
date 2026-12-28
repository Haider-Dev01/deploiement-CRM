# Phase 1 : mise en place de l'environnement

> **Objectif :** obtenir un cluster Kubernetes local **multi-nœuds**, avec Dapr installé, **reproductible** et **sobre en ressources**.
> Au jury, cette phase répond à : **« Sur quoi tourne votre CRM et comment l'avez-vous installé ? »**

---

## 1. Ce qu'il faut savoir

### Docker
- **Image** : un modèle immuable (le code et ses dépendances). **Conteneur** : une instance en cours d'exécution d'une image.
- Sous Windows, Docker tourne dans une VM Linux légère (**WSL2**). Tous les conteneurs partagent son noyau.

### Kubernetes (K8s), le vocabulaire minimal
| Objet | Rôle |
|---|---|
| **Cluster** | Ensemble de machines (nœuds) gérées comme un tout |
| **Nœud control-plane** | Le cerveau : `kube-apiserver`, `etcd` (base d'état), `scheduler`, `controller-manager` |
| **Nœud worker** | Exécute les pods (via `kubelet` et `containerd`) |
| **Pod** | Plus petite unité déployable : un ou plusieurs conteneurs qui partagent le réseau (`localhost`) |
| **Deployment** | Maintient N réplicas d'un pod et gère les mises à jour |
| **Service** | Adresse réseau stable devant des pods éphémères |
| **Namespace** | Cloisonnement logique (ici : `crm`, `dapr-system`) |

**Principe fondamental : la réconciliation.** On **déclare** l'état voulu (« 3 réplicas »). Kubernetes **compare en boucle** cet état à l'état réel et corrige les écarts. Si un pod meurt, il est recréé.

### kind (Kubernetes IN Docker)
Chaque **nœud** Kubernetes est un **conteneur Docker**. On obtient un vrai cluster multi-nœuds, conforme à la spécification Kubernetes, sur un seul PC, et on le crée ou le détruit en environ 30 secondes.

### Helm
Le **gestionnaire de paquets** de Kubernetes. Un *chart* est un ensemble de manifests paramétrables, et un fichier *values* permet de les personnaliser. Une commande (`helm upgrade --install`) installe ou met à jour un logiciel complet, et `helm rollback` permet de revenir en arrière.

### Le plan de contrôle Dapr (namespace `dapr-system`)
| Composant | Rôle |
|---|---|
| **dapr-sidecar-injector** | *Webhook* d'admission : il **ajoute automatiquement** le conteneur `daprd` aux pods annotés `dapr.io/enabled: "true"` |
| **dapr-operator** | Surveille les ressources Dapr (*Components*, *Configurations*, *Resiliency*) et les transmet aux sidecars |
| **dapr-sentry** | **Autorité de certification** : délivre les certificats mTLS des sidecars |
| **dapr-placement** | Répartition des *actors* Dapr (non utilisé par notre CRM, mais installé par défaut) |
| **dapr-scheduler** | Jobs et rappels planifiés. Il embarque **etcd**, d'où **3 réplicas** |

**Pourquoi 3 réplicas du scheduler alors que la haute disponibilité est désactivée ?** etcd utilise l'algorithme de consensus **Raft** : une écriture est validée quand une **majorité** (un quorum) l'accepte. Avec 3 membres, le système tolère 1 panne. Avec 2, il n'en tolère aucune, ce qui n'apporte rien. Le chart fixe donc 3 en dur. C'est un bon exemple de **compromis entre fiabilité et ressources**.

---

## 2. Ce qui a été fait

### Outils installés (via `winget`)
| Outil | Version | Rôle |
|---|---|---|
| Docker | 29.9.3 | Moteur de conteneurs (déjà présent) |
| kubectl | 1.36.1 | Client Kubernetes (déjà présent) |
| **kind** | 0.33.0 | Création du cluster |
| **Helm** | 4.3.3 | Installation de Dapr, puis de Redis et de la supervision |
| **Dapr CLI** | 1.19.1 | Diagnostic (`dapr status -k`, `dapr dashboard -k`) |

### Cluster `crm` : 3 nœuds (`infra/kind/kind-config.yaml`)
```
crm-control-plane   control-plane   (ports 8080, 3000 et 9411 exposés vers Windows)
crm-worker          worker          (tier=apps)
crm-worker2         worker          (tier=apps)
Kubernetes v1.37.0 · runtime containerd
```
- **Pourquoi 2 workers ?** Pour **répartir les réplicas** sur deux machines et pouvoir **simuler la perte d'un nœud** (`docker stop crm-worker`) dans les phases 6 et 9.
- **`extraPortMappings`** : le CRM (NodePort 30080) sera accessible sur `http://localhost:8080`, Grafana sur le port 3000 et Zipkin sur le port 9411.

### Dapr 1.19.3 installé via Helm (`infra/dapr/dapr-values.yaml`)
- `global.ha.enabled: false` : 1 réplica par composant, pour économiser la RAM.
- `global.mtls.enabled: true` : chiffrement et authentification mutuelle entre services (phase 7).
- `logAsJson: true` : logs structurés, exploitables en phase 5.
- **requests/limits** sur chaque composant, pour respecter la capacité de la machine.

**Pourquoi Helm plutôt que `dapr init -k` ?** Les deux fonctionnent. Helm est la méthode **recommandée en production** : la configuration est **versionnée dans un fichier**, ce qui permet les montées de version (`helm upgrade`) et les retours arrière (`helm rollback`). C'est l'approche *Infrastructure as Code*.

### Namespace applicatif
`infra/k8s/namespace.yaml` crée le namespace `crm`, qui isole le CRM de l'infrastructure (`dapr-system`, puis `monitoring` en phase 5).

### Scripts reproductibles
- `infra/scripts/setup-cluster.ps1` recrée **tout** l'environnement en une commande, et peut être relancé sans risque (idempotent).
- `infra/scripts/teardown-cluster.ps1` détruit le cluster et libère la RAM.

---

## 3. Vérifications (preuves pour le rapport)

**Nœuds :**
```
NAME                STATUS   ROLES           VERSION
crm-control-plane   Ready    control-plane   v1.37.0
crm-worker          Ready    <none>          v1.37.0
crm-worker2         Ready    <none>          v1.37.0
```

**Dapr (`dapr status -k`) :** les composants operator, sentry, placement, sidecar-injector et scheduler (×3) sont tous à `HEALTHY True`.

**Test d'injection du sidecar** (`infra/k8s/smoke-test-dapr.yaml`) : un pod nginx annoté `dapr.io/enabled: "true"` a donné :
```
smoke-test-746566469-kdfvm   2/2   Running        ← 2 conteneurs : web + daprd
web    nginx:alpine
daprd  ghcr.io/dapr/daprd:1.19.3                  ← injecté automatiquement
GET localhost:3500/v1.0/healthz  →  HTTP 204       ← le sidecar répond
```
Cela prouve que **l'application ne déclare jamais le sidecar** : c'est le *webhook* `sidecar-injector` qui l'ajoute à la création du pod.

**Consommation mesurée (`docker stats`) :**
| Nœud | RAM |
|---|---|
| crm-control-plane | ~666 Mo |
| crm-worker | ~256 Mo |
| crm-worker2 | ~344 Mo |
| **Total cluster et Dapr** | **~1,3 Go**, soit moins que les ~2,4 Go estimés en phase 0 |

---

## 4. Commandes à connaître pour la démo
```powershell
kubectl get nodes -o wide              # état des nœuds
kubectl get pods -A                    # tous les pods, tous namespaces
dapr status -k                         # santé du plan de contrôle Dapr
dapr dashboard -k                      # interface web Dapr (http://localhost:8080)
helm list -A                           # logiciels installés via Helm
docker stats --no-stream               # consommation des nœuds kind
```

---

## 5. Questions probables du jury

**Q : Pourquoi kind plutôt que minikube ?**
kind est plus léger (un conteneur par nœud, pas de VM), il est **multi-nœuds** nativement et il est utilisé par le projet Kubernetes lui-même pour ses tests (CI). minikube est surtout mono-nœud par défaut.

**Q : Un cluster local, est-ce représentatif de la production ?**
L'API Kubernetes est **identique** : les mêmes manifests YAML se déploient sur un cluster managé (AKS, EKS, GKE). Seuls changent l'infrastructure sous-jacente (vraies VM, load balancer cloud, stockage) et la haute disponibilité du control-plane.

**Q : Que se passe-t-il si le control-plane tombe ?**
Les pods déjà lancés **continuent de tourner** sur les workers. En revanche, on ne peut plus rien modifier et Kubernetes ne recrée plus les pods morts. En production, on met donc 3 control-planes, pour la même logique de quorum etcd que le scheduler Dapr.

**Q : Comment le sidecar arrive-t-il dans le pod ?**
Par un **Mutating Admission Webhook**. Quand l'API server reçoit la création d'un pod annoté `dapr.io/enabled`, il consulte `dapr-sidecar-injector`, qui **modifie la spécification du pod** pour y ajouter le conteneur `daprd`.

**Q : À quoi sert Sentry ?**
C'est l'autorité de certification. Chaque sidecar reçoit un certificat à durée courte, renouvelé automatiquement, qui sert à chiffrer **et** authentifier les échanges entre services (mTLS). On le détaillera en phase 7.
