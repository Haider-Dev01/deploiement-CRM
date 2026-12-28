# Phase 9 : indicateurs de fiabilité (MTTF, MTBF, MTTR, disponibilité)

> **Objectif :** **mesurer** la fiabilité du CRM avec les indicateurs du sujet, à partir de **pannes réelles injectées et chronométrées automatiquement**, et quantifier ce que les phases 4 à 8 ont apporté.
> Au jury, cette phase répond à : **« Votre CRM est-il fiable ? Prouvez-le avec des chiffres. »**

---

## 1. Ce qu'il faut savoir

### Définitions (système **réparable**)
```
   ──── fonctionne ────┐ panne ┌── réparation ──┐ ──── fonctionne ────┐ panne
                       ▼       │                ▼                     ▼
   |<──────── TTF₁ ──────────>|<──── TTR₁ ────>|<────── TTF₂ ──────>|
   |<────────────── TBF₁ = TTF₁ + TTR₁ ─────────>|
```
| Indicateur | Définition | Formule |
|---|---|---|
| **MTTF** (*Mean Time To Failure*) | Durée moyenne de **bon fonctionnement** avant une défaillance | temps de fonctionnement total / nombre de défaillances |
| **MTTR** (*Mean Time To Repair*) | Durée moyenne d'**indisponibilité** par défaillance (de la panne au retour du service) | temps d'arrêt total / nombre de défaillances |
| **MTBF** (*Mean Time Between Failures*) | Durée moyenne entre **deux défaillances successives** | **MTBF = MTTF + MTTR** |
| **Disponibilité A** | Proportion du temps où le service fonctionne | **A = MTTF / (MTTF + MTTR) = MTTF / MTBF** |

**Les deux leviers de la disponibilité :** augmenter le MTTF (moins de défaillances **visibles**) ou réduire le MTTR (réparer plus vite). En cloud-native, on agit surtout sur le **MTTR** (auto-réparation) et sur le **masquage** des pannes (redondance, asynchrone), qui augmente le MTTF du **service** sans changer celui des composants.

### Composant ≠ service
- Une **panne de composant** est un pod qui plante.
- Une **défaillance de service** est ce que **l'utilisateur** constate.

Grâce à la redondance et à l'asynchrone, beaucoup de pannes de composants sont **masquées**. Nous mesurons les deux niveaux.

### Décomposition du MTTR
`MTTR = détection + diagnostic/décision + réparation + vérification`. Kubernetes automatise les quatre pour les pannes d'infrastructure (quelques secondes). Pour les erreurs humaines, la détection et le diagnostic dominent (minutes, voire heures).

### Les « neuf »
| Disponibilité | Indisponibilité par an |
|---|---|
| 99 % | 3,65 jours |
| 99,9 % | 8,8 heures |
| 99,99 % | 53 minutes |
| 99,999 % | 5,3 minutes |

---

## 2. Méthode : campagne de pannes automatisée

**Outils :** `infra/scripts/reliability-campaign.ps1` (injection + sonde) et `reliability-analyze.ps1` (calcul). Les données brutes sont dans `rapports/fiabilite-*.csv|json`.

| Élément | Choix |
|---|---|
| Sonde | Toutes les secondes, **3 fonctions critiques en parallèle** (liste des clients, KPI, opportunités). Service « UP » si les 3 répondent 200 en moins de 2,5 s |
| Panne | **Vrai crash** : `SIGKILL` du processus principal d'un conteneur, envoyé depuis le nœud (`crictl` + `kill -9`). Le kubelet doit le détecter et redémarrer le conteneur |
| Types | crash application (customer, gateway, opportunity, analytics, notification), crash du **sidecar Dapr**, crash de **Redis** |
| Mode aléatoire | Intervalles selon une **loi exponentielle** (moyenne 45 s), comme des pannes réelles, sans mémoire ; **même graine** (2026) pour comparer des configurations à séquence de pannes identique |
| Mode ciblé | Chaque type injecté une fois, toutes les 35 s, pour obtenir le **MTTR par type** |
| Réparation du composant | Mesurée de l'injection au moment où le conteneur **a redémarré ET est de nouveau prêt** |
| Calcul | Coupures séparées de moins de 5 s **regroupées en un seul incident** ; chaque incident est attribué à **une** cause (la panne la plus récente, à 60 s au plus) ; 5 s de préchauffage exclues |

### Rigueur : 5 erreurs de méthode détectées et corrigées
| # | Erreur | Comment elle a été vue | Correction |
|---|---|---|---|
| 1 | Tableau de cibles « aplati » par PowerShell : **0 panne** injectée | Campagne sans injection | `,$t` |
| 2 | `kubectl delete pod --force` n'est **pas un crash** : l'ancien processus continuait de servir pendant le démarrage du remplaçant | La configuration **dégradée** paraissait **meilleure** (crash de l'unique gateway invisible) : résultat impossible | `SIGKILL` depuis le nœud |
| 3 | Un service qui oscille pendant son redémarrage était compté comme **4 défaillances** | MTTF anormalement bas | Regroupement des coupures à moins de 5 s |
| 4 | Pannes sans effet attribuées à tort à l'incident suivant | Décompte des pannes masquées incohérent | Une seule cause par incident |
| 5 | **Backoff** du kubelet hérité d'une campagne précédente (réparation de 18,6 s au lieu de ~8 s) | MTTR d'un composant anormal | Redémarrage de tous les pods avant chaque mesure |

> « Un indicateur n'a de valeur que si la mesure est juste. Le test de cohérence décisif : une configuration **dégradée** ne peut pas être **plus** fiable. »

---

## 3. Résultats

### 3.1 Test ciblé : MTTR par type de panne (7 crashs, pods neufs)
| Panne (SIGKILL) | MTTR composant | **Dégradée** : défaillance du service | **Optimisée** : défaillance du service | Pourquoi |
|---|---|---|---|---|
| customer-service | ~8 s | 6,1 s (clients) | **1,0 s** | 2 réplicas + réessai Dapr |
| api-gateway | ~8 s | **5,1 s, TOUT le CRM** | **masquée** | 2 réplicas (minReplicas 2, phase 6) |
| opportunity-service | ~8 s | 6,1 s | **2,0 s** | Résilience côté appelant |
| analytics-service | ~8 s | 6,0 s (KPI) | 6,1 s | **1 seul réplica dans les deux cas** : rien ne le masque |
| notification-service | ~8 s | **masquée** | **masquée** | **Asynchrone** : les messages attendent |
| sidecar Dapr customer | ~4 s | 1,0 s | **masquée** | 2 réplicas |
| Redis (1er crash) | ~3,5 s | masquée | masquée | Redémarrage rapide + réessais |

| Indicateur (fenêtre de 462 s) | **Dégradée** | **Optimisée** | Gain |
|---|---|---|---|
| Défaillances du service / pannes injectées | 5 / 7 | **3 / 7** | 4 pannes sur 7 masquées |
| Temps d'arrêt total | 24,2 s | **9,1 s** | **−63 %** |
| **MTTF** | 87,5 s | **151,1 s** | ×1,7 |
| **MTTR** | 4,8 s | **3,0 s** | −38 % |
| **MTBF** | 92,4 s | **154,2 s** | ×1,7 |
| **Disponibilité** (MTTF / MTBF) | 94,75 % | **98,03 %** | |

### 3.2 Campagnes aléatoires (loi exponentielle, graine 2026, 450 s)
| Configuration | Pannes / défaillances | Temps d'arrêt | MTTF | MTTR | MTBF | Disponibilité |
|---|---|---|---|---|---|---|
| Dégradée | 4 / 3 | 44,0 s | 133,1 s | 14,7 s | 147,7 s | 90,08 % |
| Optimisée (circuit 10 s) | 4 / 2 | 54,1 s | 194,1 s | **27,1 s** | 221,2 s | 87,76 % |
| **Optimisée (circuit 3 s)** | 5 / 3 | 39,8 s | 134,2 s | **13,3 s** | 147,4 s | **90,99 %** |

Le tirage a surtout désigné **Redis, 3 fois en 90 s**, ce qui illustre deux phénomènes majeurs :
1. **Backoff exponentiel du kubelet :** crash 1, réparation en ~3 s ; crash 2, **~13 s** ; crash 3, **~25–30 s**. Un composant qui plante **à répétition** est relancé de plus en plus lentement (10 s, 20 s, 40 s… jusqu'à 5 min). C'est une protection contre les boucles, mais elle allonge le MTTR.
2. **Le circuit breaker allonge le MTTR** des pannes de dépendance. Pendant la panne de Redis, les circuits de la gateway s'ouvrent. Une fois Redis revenu, ils restent ouverts jusqu'à **10 s** (logs : `open → half-open → open` répétés). **Optimisation mesurée :** `timeout` 10 s → **3 s**. Coupures Redis : **22,7 → 14,2 s** et **31,4 → 24,7 s** ; disponibilité de la campagne **87,8 → 91,0 %**.

> Ces campagnes **accélérées** (1 panne par minute environ) servent à **comparer** des configurations, pas à prédire la disponibilité réelle (voir la section 5).

### 3.3 Décomposition du MTTR d'un composant (~8 s)
```
SIGKILL ─► le kubelet constate la mort du processus (immédiat, via containerd)
        ─► redémarrage du conteneur (~1 s ; backoff au 2e crash)
        ─► démarrage de l'application (~1–2 s)
        ─► readiness : initialDelaySeconds 2 s + période de 5 s  ◄── poste principal
        ─► le pod réintègre le trafic
```
**Piste d'amélioration :** une `readinessProbe` avec `periodSeconds: 2` réduirait d'environ 3 s le MTTR de chaque composant, au prix de plus de requêtes de sonde.

---

## 4. MTTR de tous les incidents du projet
| Phase | Incident (réel ou provoqué) | MTTR mesuré | Ce qui a réduit le MTTR |
|---|---|---|---|
| 3 | Suppression d'un pod | 3,7 s | Auto-réparation (ReplicaSet) |
| 4 | Version défectueuse déployée (1.2.0) | **0 s d'impact**, rollback en 0,8 s | `maxUnavailable: 0` + readiness |
| 4 | Mise à jour Recreate (comparaison) | 8,4 s | → RollingUpdate : 0 s |
| 6 | Perte d'un nœud, réglages par défaut (S8-A) | **≈ 6 min** | — |
| 6 | Perte d'un nœud, corrigée (S8-B) | **20 s** (2 réplicas) / 82 s (1 réplica) | Tolérance 30 s + répartition stricte |
| 6 | Crash au milieu d'une écriture (*dual write*) | 0 s, l'utilisateur reçoit 201 | Outbox + idempotence |
| 7 | **Erreur humaine** : Configuration supprimée encore utilisée | **plusieurs minutes** (14 s après le diagnostic) | Runbook, rollback |
| 8 | Restauration de Redis après une suppression accidentelle | **RTO 14 s** | Procédure testée (après un 1er échec) |
| 8 | Redémarrage planifié de Redis | 2,7 s au plus (1 erreur sur 749) | Réessais vers le state store |
| 8 | Message bloqué dans l'outbox (1,2 cœur gaspillé) | Plusieurs heures (pas une coupure : une **dérive silencieuse**) | Alertes ajoutées → détection en 15 min |

**Constat :** les pannes **d'infrastructure** sont réparées en **secondes** par Kubernetes. Les MTTR **longs** viennent de la **détection** (outbox, avant alerte) et des **erreurs humaines** (phase 7). C'est pourquoi la phase 8 a ajouté runbooks, alertes et contrôle quotidien.

---

## 5. Projection sur une année (hypothèses explicites)
Les campagnes accélèrent les pannes. On combine donc les **MTTR mesurés** avec des **taux de panne réalistes, posés en hypothèse** :

| Hypothèse annuelle | Dégradée | Optimisée |
|---|---|---|
| Chacun des 7 composants plante 1 fois par semaine (364 crashs) | 52 × 24,2 s = 1 258 s | 52 × 9,1 s = **473 s** |
| 1 perte de nœud par trimestre | 4 × 360 s = 1 440 s | 4 × 82 s = **328 s** |
| 1 erreur humaine de configuration par an | 600 s | 600 s |
| **Indisponibilité annuelle** | **3 298 s ≈ 55 min** | **1 401 s ≈ 23 min** |
| **Disponibilité** | **99,990 %** | **99,996 %** |

**Lecture :**
- L'administration (phases 4 à 8) a **divisé par 2,4** l'indisponibilité annuelle, passée de « quatre neuf » de justesse à **99,996 %**.
- Dans la configuration optimisée, **l'erreur humaine représente 43 %** de l'indisponibilité restante. La prochaine marge de progrès n'est plus technique : c'est la **validation des changements** (revue, essai sur un seul service, GitOps).
- **Limite :** Redis reste un point unique de défaillance. Une **perte du nœud de Redis** (non incluse ci-dessus) coûterait jusqu'au rétablissement du nœud, ou à une restauration (RTO 14 s plus le temps de décision). Redis répliqué (Sentinel) est la priorité suivante.

---

## 6. Recommandations, classées par gain sur la disponibilité
1. **Redis redondant** (Sentinel ou service managé) : supprime le SPOF et les MTTR de 14 à 30 s observés en cascade.
2. **analytics-service et opportunity-service à 2 réplicas** : leurs crashs deviendraient masqués, comme pour customer (−6 s par crash d'analytics). Coût : environ 170 Mi de mémoire réservée, compatible avec le quota.
3. **Readiness probe plus fréquente** (2 s) : environ −3 s sur chaque MTTR de composant.
4. **Circuit breaker par instance** (éjection d'instance défaillante) : nécessite un service mesh, voir phase 8.
5. **Réduire le risque humain** : GitOps (Argo CD), revue des changements, déploiement progressif des modifications de configuration.

---

## 7. Commandes
```powershell
# Campagne aléatoire (même graine = même séquence de pannes)
infra\scripts\reliability-campaign.ps1 -Label test -DurationSec 450 -MeanIntervalSec 45 -Seed 2026
# Test ciblé : MTTR par type de panne
infra\scripts\reliability-campaign.ps1 -Label cible -DurationSec 470 -GapSec 35 `
  -Sequence "crash customer-service,crash api-gateway,crash opportunity-service,crash analytics-service,crash notification-service,crash sidecar Dapr customer,crash redis"
# Recalcul à partir des fichiers enregistrés
infra\scripts\reliability-analyze.ps1 -Label cible
```

---

## 8. Questions probables du jury

**Q : Différence entre MTTF et MTBF ?**
Le MTTF est la durée moyenne de **fonctionnement** avant une panne. Le MTBF est la durée **entre le début de deux pannes successives** : il inclut la réparation. MTBF = MTTF + MTTR. Pour un système non réparable, seul le MTTF a un sens. Pour un système réparable comme le nôtre, on utilise les deux. Quand le MTTR est très petit devant le MTTF, MTBF ≈ MTTF.

**Q : Comment avez-vous mesuré le MTTR ?**
Automatiquement : une sonde interroge les 3 fonctions critiques chaque seconde, et chaque crash est horodaté. Le MTTR est la durée moyenne des coupures **vues par l'utilisateur**. On mesure séparément le MTTR **des composants** (pod redémarré et prêt), environ 8 s.

**Q : Pourquoi le MTTR du service (3 s) est-il plus petit que celui des composants (8 s) ?**
Parce qu'une partie des pannes est **masquée** : quand un réplica redémarre, l'autre sert le trafic. Le service n'est indisponible que pendant la courte fenêtre où le trafic part encore vers le pod mort (avant que la readiness ne le retire), et les réessais Dapr en absorbent une partie.

**Q : Vos 98 % de disponibilité, est-ce bon ?**
C'est le résultat d'un test **accéléré** : une panne toutes les 66 s environ, ce qui n'arrive jamais en réalité. Il sert à **comparer** : 94,75 % → 98,03 % à pannes identiques. En projetant les MTTR mesurés sur des taux réalistes, on obtient **≈ 99,996 %**.

**Q : Pourquoi le circuit breaker a-t-il d'abord dégradé la disponibilité ?**
Il continue de refuser les appels pendant tout son temps d'ouverture, **même après la réparation** de la dépendance. Pour une panne de Redis, que la gateway ne peut pas contourner, il n'apportait rien et retardait le retour. Réduire ce temps à 3 s a ramené le MTTR de 27,1 à 13,3 s. C'est un réglage guidé par la mesure.

**Q : Qu'est-ce que le backoff, et pourquoi allonge-t-il le MTTR ?**
Quand un conteneur plante à répétition, le kubelet attend de plus en plus longtemps avant de le relancer (10 s, 20 s, 40 s… jusqu'à 5 min), pour éviter de saturer le nœud avec un service qui ne peut pas démarrer. Nous l'avons mesuré sur Redis : 3 s, puis 13 s, puis ~27 s.

**Q : Quelle est la principale limite de fiabilité de votre architecture ?**
**Redis**, point unique de défaillance attaché à un nœud. Toutes les autres pannes sont masquées ou réparées en quelques secondes. Celle-là touche tout le CRM, et elle ne peut pas être déplacée si son nœud disparaît.
