# Phase 4 : cycle de vie (démarrage/arrêt, versions, rollback, réplicas, autoscaling)

> **Objectif :** maîtriser et **mesurer** chaque opération de cycle de vie demandée par le sujet : démarrer et arrêter, déployer une nouvelle version, revenir en arrière, gérer les réplicas, en tenant compte de la capacité de la machine.
> Au jury, cette phase répond à : **« Pouvez-vous mettre à jour le CRM sans coupure, et le prouver ? »**

---

## 1. Ce qu'il faut savoir

### Stratégies de déploiement
| Stratégie | Principe | Coupure | Coût en ressources |
|---|---|---|---|
| **Recreate** | Arrêter tous les anciens pods, puis démarrer les nouveaux | **Oui** | Aucun pod en plus |
| **RollingUpdate** (retenue) | Remplacer les pods un par un | Non, si c'est bien réglé | +`maxSurge` pods temporaires |
| Blue/Green | Deux environnements complets, on bascule le trafic | Non | ×2 |
| Canary | Un petit pourcentage du trafic sur la nouvelle version | Non | Faible, mais demande un routage fin (service mesh) |

Le RollingUpdate est le bon compromis pour **nos machines** : un seul pod supplémentaire pendant la mise à jour.

### Les réglages du RollingUpdate
- `maxSurge: 1` : au plus 1 pod **en plus** du nombre voulu pendant la mise à jour.
- `maxUnavailable: 0` : **jamais** moins de pods disponibles que demandé. Un ancien pod n'est retiré que lorsqu'un nouveau est **prêt**.
- `minReadySeconds: 5` : un nouveau pod doit rester prêt 5 s avant d'être compté comme disponible, ce qui écarte un pod qui plante juste après son démarrage.
- `revisionHistoryLimit: 5` : 5 versions conservées pour le rollback.

### La séquence d'arrêt d'un pod (clé de la « zéro coupure »)
```
t=0    Pod marqué "Terminating" → retiré des Endpoints/DNS  ┐ ces 2 actions sont
       Hook preStop exécuté, PUIS SIGTERM au conteneur      ┘ SIMULTANÉES (course)
t=…    Les appelants mettent du temps à "oublier" le pod (cache DNS, connexions ouvertes)
t=45s  terminationGracePeriodSeconds écoulé → SIGKILL
```
Sans précaution, le pod s'arrête **pendant que des requêtes lui arrivent encore**. Notre solution :
- **app** : `preStop: sleep 20s`. L'application continue de servir pendant que les appelants l'oublient.
- **sidecar** : `dapr.io/block-shutdown-duration: 15s`. Dapr continue de servir 15 s, puis se retire **avant** l'application.
- **gateway** : `preStop: httpGet /drain` sur un port d'administration interne. Elle répond avec `Connection: close` pour forcer les clients keep-alive à se reconnecter vers le nouveau pod.

### Réplicas et HPA
- **Mise à l'échelle manuelle** : `kubectl scale --replicas=N`.
- **HPA** (*HorizontalPodAutoscaler*) : toutes les 15 s, il calcule `réplicas = ⌈réplicas × utilisation actuelle / cible⌉`, à partir des métriques de **metrics-server**.
- **`ContainerResource`** : on mesure le CPU du conteneur `app` **seul**. Avec la métrique `Resource` classique, la request du sidecar Dapr serait additionnée et fausserait le pourcentage.
- **Fenêtre de stabilisation** : on monte immédiatement (0 s), on redescend prudemment (60 s), pour éviter le *flapping* (oscillation permanente).

---

## 2. Ce qui a été fait

| Élément | Fichier |
|---|---|
| Stratégie RollingUpdate, `topologySpreadConstraints`, `preStop`, `block-shutdown` | `infra/k8s/apps/*.yaml` |
| HPA customer-service (2 à 5) et api-gateway (1 à 3) | `infra/k8s/autoscaling/hpa.yaml` |
| Générateur de charge k6 (Job dans le cluster) | `infra/k8s/load/k6-load.yaml` |
| metrics-server (Helm, `--kubelet-insecure-tls` pour kind) | installé dans `kube-system` |
| Démarrer, arrêter, mettre à l'échelle, état | `infra/scripts/lifecycle.ps1` |
| Sonde de disponibilité (1 requête / 100 ms, délai de 3 s) | `infra/scripts/probe.ps1` |
| Build versionné, liste de services | `infra/scripts/build-images.ps1` |

**Versions livrées :**
- `customer-service` **1.1.0** : recherche `?q=`, nouvelle fonctionnalité.
- `api-gateway` **1.1.0** : champ de recherche, puis **1.1.1**, correctif du drainage.
- `customer-service` **1.2.0** : volontairement défectueuse, pour la démo du rollback.

On applique le **versionnement sémantique** `MAJEUR.MINEUR.CORRECTIF` : 1.1.0 ajoute une fonctionnalité, 1.1.1 corrige un bug.

**Répartition sur les nœuds** : `topologySpreadConstraints` (`maxSkew: 1` par hostname) place les réplicas sur des workers **différents**. La perte d'un nœud n'emporte donc pas tous les réplicas (testé en phase 6).

---

## 3. Résultats mesurés (sonde : 1 requête / 100 ms, délai de 3 s)

### A. Mises à jour : la démarche d'optimisation
| # | Opération | Réglage | Requêtes | Erreurs | Disponibilité | Plus longue coupure |
|---|---|---|---|---|---|---|
| 1 | customer 1.0.0 → 1.1.0 (2 réplicas) | RollingUpdate brut | 606 | 2 | 99,67 % | 3,0 s |
| 2 | customer restart | + preStop 8 s / sidecar 10 s | 765 | 4 | 99,48 % | 3,0 s |
| 3 | customer restart | **preStop 20 s / sidecar 15 s** | 850 | **1** | **99,88 %** | 3,0 s |
| 4 | customer restart | **Recreate** (comparaison) | 673 | **49** | **92,72 %** | **8,4 s** |
| 5 | gateway 1.0.0 → 1.1.0 | preStop sleep | 655 | 46 | 92,98 % | 5,0 s |
| 6 | gateway restart | **v1.1.1 drainage keep-alive** | 699 | **0** | **100 %** | **0** |

**Analyse (à raconter au jury) :**
1. **Essai 1** : les erreurs coïncident avec l'arrêt des anciens pods. Le pod reçoit SIGTERM au moment même où il est retiré du DNS.
2. **Essai 2, pire** : la chronologie des événements Kubernetes montre que les erreurs tombent **exactement** quand l'application s'arrête (SIGTERM + 8 s). Deux causes : le sidecar (10 s) **survivait à l'application** (8 s), donc il acceptait des requêtes sans personne derrière ; et les appelants envoyaient encore du trafic **plus de 8 s** après le retrait.
3. **Essai 3** : l'application vit plus longtemps que le sidecar, et la fenêtre est plus longue. Il reste 1 erreur, au moment précis de l'arrêt du sidecar (SIGTERM + 15 s). Cause : le sidecar appelant **réutilise sa connexion gRPC** vers l'ancien pod au lieu de refaire une résolution DNS. La dernière requête échoue, et le réessai intégré de Dapr (*backoff* de 1 s) dépasse notre délai de 3 s. **C'est traité en phase 6** par une politique de résilience Dapr (réessais rapides).
4. **Essai 4** : Recreate cause une **vraie coupure de 8,4 s**, ce qui justifie le RollingUpdate.
5. **Essai 5** : la gateway coupe 5 s, pour une autre raison. Le client externe garde une **connexion TCP keep-alive** établie vers l'ancien pod. kube-proxy ne modifie que les **nouvelles** connexions.
6. **Essai 6** : le correctif 1.1.1 (`Connection: close` pendant le drainage) donne **100 %**.

> **Message clé :** « Le RollingUpdate de Kubernetes ne garantit pas à lui seul la zéro coupure. Il faut gérer la **séquence d'arrêt** : délai de propagation, ordre application/sidecar, connexions persistantes. Je l'ai démontré par la mesure, en corrigeant une cause à la fois. »

### B. Version défectueuse et rollback
```
kubectl set image … customer-service:1.2.0
customer-service-65845fc9b9-tffbz  0/2  CrashLoopBackOff  3     ← nouvelle version : plante
customer-service-6864d5fbdd-q9jcc  2/2  Running           0     ← anciens pods : toujours là
customer-service-6864d5fbdd-x4h8r  2/2  Running           0
logs : {"level":"error","msg":"variable DATABASE_URL manquante, arrêt"}

kubectl rollout undo …  →  rollback en 0,8 s, image crm/customer-service:1.1.0
Sonde pendant TOUTE l'opération : 974 requêtes, 0 erreur, 100 %
```
Grâce à `maxUnavailable: 0` et à la **readiness probe**, une version cassée **ne reçoit jamais de trafic**. Le rollback est quasi instantané, parce que les anciens pods n'ont jamais été supprimés.

Historique traçable (`kubectl rollout history`, via `kubernetes.io/change-cause`) :
```
3   v1.1.0 : recherche de clients
…
9   v1.2.0 : nouvelle config (DÉFECTUEUSE)
```

### C. Démarrer et arrêter
**Arrêt d'un consommateur asynchrone** (`lifecycle.ps1 stop -Service notification-service`) :
- 3 clients créés pendant l'arrêt : **le CRM fonctionne normalement**.
- La gateway voit `notification-service : HTTP 500`. La dégradation est détectée mais isolée.
- Au redémarrage, les 3 notifications sont traitées immédiatement (13:31:59). Le **lag** du groupe de consommateurs Redis Streams revient à 0.

**Arrêt et redémarrage complets** (`stop-all` / `start-all`) :
| Mesure | Valeur |
|---|---|
| RAM du cluster avec le CRM | 2 682 Mo |
| RAM avec le CRM arrêté | 2 227 Mo (**455 Mo libérés**) |
| Redémarrage complet | **13,7 s** |
| Données | 7 clients avant, **7 après** (volume persistant) |

Ordre réfléchi :
- **arrêt** : la gateway d'abord (plus de nouvelles requêtes), puis les services, puis Redis ;
- **démarrage** : Redis, puis les consommateurs, puis les producteurs, puis la gateway.

`lifecycle.ps1` **mémorise** le nombre de réplicas dans une annotation et le restaure au démarrage.

### D. Autoscaling sous charge (k6 : 20 utilisateurs virtuels, 170 s)
| t (s) | CPU customer (% de la request) | Réplicas customer | CPU gateway | Réplicas gateway |
|---|---|---|---|---|
| 0 | 8 % | 2 | 4 % | 1 |
| 46 | 1 186 % | **3** | 1 170 % | 1 |
| 62 | 1 739 % | **5** (max) | 1 364 % | **3** (max) |
| 108–184 | ~1 050 % | 5 | ~490 % | 3 |
| 215 | 78 % (fin de charge) | 5 | 17 % | 3 |
| 276–322 | ~10 % | 4 → 3 | ~4 % | 2 → 1 |

Bilan k6 : **25 693 requêtes, 0 % d'échec**, p95 = **148 ms**, max = 885 ms, **151 requêtes/s**.

**Lecture critique :**
- La montée est **rapide** (2 → 5 en environ 30 s) et la descente **progressive** (1 pod / 30 s après 60 s de stabilisation), conformément au `behavior` configuré.
- Au maximum, le CPU reste à environ 1 000 % de la request : le service est **saturé au plafond fixé** (5 réplicas). Le HPA ne peut pas dépasser la capacité qu'on lui autorise. Le plafond `maxReplicas` est une **décision de planification de capacité** (phase 8).
- La request CPU de 50m est volontairement basse (machine locale), d'où des pourcentages élevés. En production, on la calibrerait sur la consommation réelle observée (phase 5).

---

## 4. Pièges rencontrés (et résolus) : de bons sujets de discussion

| Piège | Ce qui s'est passé | Bonne pratique |
|---|---|---|
| `kubectl rollout undo` après `apply` | Avertissement : `last-applied-configuration` n'est pas mise à jour | Après un rollback d'urgence, **corriger le manifest** (source de vérité) : c'est le principe du GitOps |
| `replicas` dans le manifest et HPA | Retirer le champ a fait **redescendre à 1 pod** (événement `below Spec.MinReplicas`) avant que le HPA ne remonte à 2 | Ne **jamais** fixer `replicas` dans un manifest piloté par un HPA |
| `kubectl scale` sur un service avec HPA | Le HPA écrase la valeur manuelle | Modifier `minReplicas` / `maxReplicas` du HPA |
| Sonde de liveness et dépendances | Notre `/health` ne teste **pas** Redis | Volontaire : si Redis tombe, redémarrer **tous** les pods n'arrangerait rien (redémarrages en cascade) |
| docker-compose et pod (phase 2) | — | Le conteneur `pause` du pod résout le problème |

---

## 5. Commandes à connaître pour la démo
```powershell
# Démarrer / arrêter
infra\scripts\lifecycle.ps1 status
infra\scripts\lifecycle.ps1 stop  -Service notification-service
infra\scripts\lifecycle.ps1 start -Service notification-service
infra\scripts\lifecycle.ps1 stop-all ; infra\scripts\lifecycle.ps1 start-all

# Nouvelle version (impératif) ou modification du manifest (déclaratif, préféré)
kubectl set image deploy/customer-service -n crm app=crm/customer-service:1.1.0
kubectl apply -f infra\k8s\apps\customer-service.yaml
kubectl rollout status  deploy/customer-service -n crm
kubectl rollout history deploy/customer-service -n crm
kubectl rollout undo    deploy/customer-service -n crm [--to-revision=N]

# Réplicas
kubectl scale deploy/opportunity-service -n crm --replicas=3
kubectl get hpa -n crm -w
kubectl apply -f infra\k8s\load\k6-load.yaml ; kubectl logs -f job/k6-load -n crm

# Mesure de disponibilité pendant une opération (dans un 2e terminal)
infra\scripts\probe.ps1 -DurationSec 60
```

---

## 6. Questions probables du jury

**Q : Votre mise à jour est-elle vraiment sans coupure ?**
Mesurée : **100 %** pour la gateway (1.1.1) et **99,88 %** pour customer-service. La seule erreur restante est expliquée (connexion gRPC réutilisée) et traitée en phase 6. À comparer à **92,7 %** avec Recreate.

**Q : Pourquoi `maxUnavailable: 0` ?**
Pour ne jamais réduire la capacité pendant une mise à jour, et surtout pour qu'une version **cassée** ne remplace jamais une version qui fonctionne : la démo 1.2.0 l'a prouvé avec 0 erreur.

**Q : Différence entre liveness et readiness ?**
Readiness : « puis-je recevoir du trafic ? » ; en cas d'échec, le pod est retiré du trafic. Liveness : « suis-je bloqué ? » ; en cas d'échec, le conteneur est redémarré. Pendant le rollout, c'est la readiness qui décide quand l'ancien pod peut partir.

**Q : Pourquoi ne pas avoir fait du canary ?**
Le canary demande un routage par pourcentage (Istio, Argo Rollouts, Flagger), donc des ressources supplémentaires que nos machines ne justifient pas. Avec `maxUnavailable: 0` et la readiness, on obtient déjà la garantie essentielle : une version défectueuse ne sert jamais de trafic.

**Q : Pourquoi le HPA ne descend-il pas immédiatement ?**
À cause de la fenêtre de stabilisation de 60 s : on évite de supprimer des pods pour les recréer aussitôt si la charge revient. Monter vite, descendre lentement, c'est l'asymétrie classique.

**Q : Que se passe-t-il si le HPA veut plus de pods que la machine ne peut en porter ?**
Les pods en trop restent `Pending` (requests impossibles à satisfaire). C'est pourquoi `maxReplicas` est **borné** selon la capacité. En cloud, un **Cluster Autoscaler** ajouterait des nœuds.

**Q : Pourquoi arrêter un consommateur asynchrone ne casse-t-il pas le CRM ?**
Parce que les producteurs publient dans Redis Streams sans attendre. Les messages s'accumulent (*lag*) et sont consommés au redémarrage. À l'inverse, arrêter `customer-service` bloque la création d'opportunités (lien synchrone). C'est l'analyse détaillée en phase 6.
