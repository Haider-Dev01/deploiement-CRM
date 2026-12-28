# Phase 8 : administration (maintenance, exploitation, planification)

> **Objectif :** passer de « le CRM fonctionne » à « le CRM est **administré** ». On prévoit les ressources (planification), on protège les données et on entretient le système (maintenance), on surveille et on réagit avec des procédures écrites (exploitation).
> Au jury, cette phase répond à : **« Que faites-vous au quotidien pour que le CRM continue de fonctionner, et que faites-vous quand ça casse ? »**

---

## 1. Ce qu'il faut savoir

| Volet | Question | Outils dans ce projet |
|---|---|---|
| **Planification** | De combien de ressources a-t-on besoin, aujourd'hui et demain ? | Mesures Prometheus, requests calibrées, ResourceQuota, LimitRange, projection de croissance |
| **Maintenance** | Comment protéger les données et entretenir le système sans l'arrêter ? | Sauvegardes planifiées (CronJob), restauration **testée**, PodDisruptionBudget, vidage de nœud, rotation des certificats, correctifs |
| **Exploitation** | Comment savoir que tout va bien et réagir vite sinon ? | Contrôle de santé quotidien, 19 alertes reliées à des **runbooks**, post-mortems |

### Vocabulaire clé
- **RPO** (*Recovery Point Objective*) : la quantité maximale de données qu'on accepte de perdre, soit l'intervalle entre deux sauvegardes.
- **RTO** (*Recovery Time Objective*) : la durée maximale d'indisponibilité acceptée pour restaurer.
- **Règle 3-2-1** : 3 copies des données, sur 2 supports différents, dont 1 hors site.
- **Interruption volontaire / involontaire** : un vidage de nœud pour maintenance est **volontaire**, et Kubernetes peut le ralentir pour respecter un **PDB**. Un crash est **involontaire** : seule la redondance protège.
- **Runbook** : procédure écrite pour un incident donné. On l'écrit **à froid**, pour l'exécuter **à chaud**, sans improviser.

---

## 2. Planification

### 2.1 Mesure de la consommation réelle (Prometheus, 12 h incluant les tests de charge)
| Conteneur | CPU p95 | RAM max | Ancienne request (CPU / RAM) | **Nouvelle request** |
|---|---|---|---|---|
| customer (app) | 65m | 56 Mi | 50m / 64 Mi | **75m / 80 Mi** |
| analytics (app) | 38m | 59 Mi | 50m / 64 Mi | **50m / 80 Mi** |
| api-gateway (app) | 64m | 64 Mi | 50m / 48 Mi | **75m / 80 Mi** |
| opportunity (app) | 23m | 41 Mi | 50m / 48 Mi | **40m / 64 Mi** |
| notification (app) | 30m | 36 Mi | 50m / 48 Mi | **40m / 64 Mi** |
| **sidecar daprd** (×5) | 19–40m | **65–95 Mi** | 25m / **32 Mi** | **40m / 96 Mi** |

**Règle appliquée :** request ≈ CPU p95, et request mémoire ≈ 1,3 × maximum observé ; limite mémoire = 2 × request.
**Constat principal :** la mémoire des sidecars était **réservée 3 fois trop bas**. Le scheduler croyait avoir de la place qu'il n'avait pas (risque de nœud surchargé et d'éviction). Le recalibrage a été livré sous sonde : **1 773 requêtes, 0 erreur**.

### 2.2 Incident découvert par l'analyse de capacité
Le tableau a révélé un sidecar `customer-service` à **1 276m de CPU (p95)**, soit 50 fois sa réservation, alors que le CRM était inactif.

| Étape | Constat |
|---|---|
| Observation | Un seul des 2 sidecars à ~1,2 cœur, **aucun log**, aucune alerte |
| Hypothèse 1 : bug du pod | Redémarrage : **le problème passe sur l'autre réplica**. C'est donc une **tâche détenue par un seul consommateur** |
| Analyse Redis | File interne de l'outbox `crmcustomer-servicecustomer-createdoutbox` : **1 message en attente, 14 livraisons** |
| Cause racine | Message laissé par un **essai de la phase 6** (transaction en erreur 500, mais message outbox déjà écrit, avec un `topic` vide), relivré en boucle par Dapr |
| Correction | `XACK` + `XDEL` du message, puis redémarrage du pod (la boucle était en mémoire) : **1 200m → 12m** |
| Prévention | Nouvelles alertes **CRMOutboxBloquee** et **CRMConsommationCPUAnormale**, et le stream de l'outbox ajouté à redis_exporter |

> « Les tests laissent des traces. Sans la revue de capacité, ce gaspillage d'un cœur entier serait passé inaperçu, et il aurait faussé l'autoscaling. »

### 2.3 Budget du namespace (`infra/k8s/planning/quota.yaml`)
Le calcul est détaillé dans le fichier : pleine charge (HPA au maximum) = **1 230m / 1 984 Mi**, plus les pods supplémentaires d'un rollout et les tâches ponctuelles.

| ResourceQuota `budget-crm` | Limite | Utilisé (état normal) |
|---|---|---|
| CPU réservé | 2 | 38 % |
| Mémoire réservée | 3 Gi | 42 % |
| Limites mémoire | 6 Gi | — |
| Pods | 30 | 8 |

Le **LimitRange** fixe des valeurs par défaut (50m / 64 Mi) pour les conteneurs qui n'en déclarent pas. Sinon, le quota refuserait les tâches et les pods de test.

### 2.4 Projection de croissance (mesures Redis)
| Mesure | Valeur |
|---|---|
| Un client | ~541 octets · une opportunité : ~544 octets |
| Un message de stream | **~800–870 octets** |
| Mémoire utilisée aujourd'hui | 2,66 Mo pour 725 clés (**1,3 %** de `maxmemory` = 200 Mo) |

**Problème identifié :** les streams pub/sub n'étaient **jamais purgés**, donc chaque événement restait en mémoire pour toujours. Correction : `maxLenApprox: 10000` sur le composant pub/sub, soit environ 8,5 Mo maximum par topic.
**Ordre de grandeur :** environ 200 Mo − ~30 Mo de streams bornés ≈ 170 Mo pour les données, à ~1,5 Ko par client avec ses enregistrements associés (notification, marqueurs, clé d'idempotence). Cela fait **environ 100 000 clients** avant d'atteindre `maxmemory`. La limite **arrivera plus tôt côté performance** : la liste des clients relit un index complet (O(n)), d'où une pagination à prévoir au-delà de quelques milliers de clients.
Alerte associée : **CRMRedisMemoireHaute** (> 80 %), car à 100 % Redis refuse les écritures (`noeviction`).

---

## 3. Maintenance

### 3.1 Sauvegardes de Redis (`infra/k8s/maintenance/redis-backup.yaml`)
Tout l'état du CRM est dans Redis, donc **une sauvegarde = un instantané cohérent** de tous les services.

| Élément | Choix |
|---|---|
| Fréquence | CronJob `0 */6 * * *` (Europe/Paris), soit un **RPO de 6 h** |
| Méthode | `redis-cli --rdb` : instantané envoyé par Redis (mécanisme de réplication), **sans arrêt** |
| Rétention | 7 sauvegardes dans le cluster (42 h), 14 hors cluster |
| Hors cluster | `backup-export.ps1` copie la dernière sauvegarde dans `backups/` sur le poste (règle 3-2-1 : le volume de sauvegarde est sur le même nœud que Redis) |
| Sécurité | Pod conforme `restricted`, ServiceAccount sans jeton, NetworkPolicy ouverte **uniquement** pour la tâche de sauvegarde |
| Robustesse | `concurrencyPolicy: Forbid`, 2 réessais, échec si le fichier est vide, alertes CRMSauvegardeEnRetard et CRMSauvegardeEchouee |

### 3.2 Test de restauration (`infra/scripts/restore-redis.ps1`)
**Scénario :** client A créé → **sauvegarde** → client B créé → client A **effacé par erreur** → restauration.

| Essai | Résultat |
|---|---|
| **1er essai** | ❌ Redis est reparti **vide** (0 client). Ses logs indiquent `Creating AOF base file … on server start` : avec `appendonly yes` et sans journal AOF, **Redis 7 ignore `dump.rdb`** et crée un journal vide |
| Correction | Le pod de restauration démarre un **Redis temporaire** qui charge la sauvegarde RDB puis **régénère le journal AOF** à partir d'elle ; le vrai Redis redémarre ensuite sur ce journal |
| **2e essai** | ✅ **729 clés** rechargées · client A **restauré** · client B **perdu** (RPO illustré) · KPI = 37 = nombre de clients (cohérence) · **RTO mesuré : 14 s** |

> **Message clé :** « Une sauvegarde qui n'a jamais été restaurée n'est **pas** une sauvegarde. Le premier test a échoué, et sans lui la première vraie restauration aurait détruit les données. »

Le script comporte aussi un **garde-fou** : si la copie échoue, Redis redémarre **sans** toucher aux données (vérifié lors d'une erreur de syntaxe pendant la mise au point).

### 3.3 Maintenance d'un nœud sans coupure (`maintenance-noeud.ps1` + `maintenance/pdb.yaml`)
**Procédure :**
1. Les services à 1 réplica passent temporairement à 2.
2. `kubectl drain` : cordon, puis éviction **en respectant les PDB**.
3. Intervention.
4. `uncordon`, puis retour à 1 réplica.

Le nœud de Redis est **refusé** par le script, car Redis ne peut pas être déplacé (SPOF documenté).

**Mesures (sondes toutes les 200 ms) :**
| Point | Observé |
|---|---|
| PDB | Kubernetes a **refusé** plusieurs évictions (`Cannot evict pod as it would violate the pod's disruption budget`) tant que l'autre réplica n'était pas prêt ✅ |
| `/api/customers` (2 réplicas répartis) | **99,78 %**, coupure max 2,7 s ✅ |
| `/api/stats` (analytics) | **77,5 %**, coupure de 20 s ❌ |

**Analyse de `/stats` :** le **circuit breaker de Dapr est global au service, pas à chaque instance**. Les échecs vers le réplica en cours d'arrêt l'ont ouvert, ce qui a coupé **aussi le réplica sain** (oscillation open / half-open / open relevée dans les logs). Dapr n'a pas d'éjection par instance (*outlier detection*) comme Envoy ou Istio.
**Pistes :** un `timeout` de circuit plus court (5 s), des seuils plus élevés pour les lectures multi-réplicas, ou un service mesh pour l'éjection par instance. C'est une limite à connaître, mesurée et non supposée.

**Bug de script trouvé au premier essai :** avec `$ErrorActionPreference = "Stop"`, un simple **avertissement** de `kubectl drain` (sur stderr) arrêtait le script **après le cordon mais avant le vidage**, laissant le nœud à moitié en maintenance. C'est corrigé, avec un `uncordon` automatique en cas d'échec.

### 3.4 Redémarrage planifié de Redis (changement de configuration de l'exporter)
**4 s de redémarrage, 1 seule erreur sur 749 requêtes (99,87 %)**. La politique de résilience de la phase 6 (réessais vers le state store) absorbe presque tout.

### 3.5 Plan de maintenance (calendrier)
| Fréquence | Tâche | Comment |
|---|---|---|
| Toutes les 6 h | Sauvegarde Redis | CronJob automatique |
| Quotidienne | Contrôle de santé, export de la sauvegarde hors cluster | `healthcheck.ps1`, `backup-export.ps1` |
| Hebdomadaire | Scan des vulnérabilités des images déployées | `scan-images.ps1` (Trivy) |
| Mensuelle | Correctifs : images de base, dépendances, Dapr / Helm (une version mineure à la fois) ; revue de capacité | rebuild + RollingUpdate sous sonde ; requête Prometheus de la section 2.1 |
| Trimestrielle | **Exercice de restauration** (prouve RPO et RTO) | `restore-redis.ps1` sur un scénario témoin |
| Annuelle | Renouvellement du certificat racine mTLS (**avant le 27/11/2027**, expiration le 27/12/2027) | `dapr mtls renew-certificate` (runbook) ; alerte à J-30 |

---

## 4. Exploitation

### 4.1 Alertes reliées à des procédures
**19 alertes** (13 en phase 5 et 6 nouvelles), chacune avec un `runbook_url` vers sa fiche dans `runbooks.md` :

| Nouvelle alerte | Pourquoi |
|---|---|
| CRMOutboxBloquee | Incident de la section 2.2 |
| CRMConsommationCPUAnormale | Même incident, détecté par la consommation |
| CRMRedisMemoireHaute | À 100 %, Redis refuse les écritures |
| CRMSauvegardeEnRetard / CRMSauvegardeEchouee | Le RPO n'est plus garanti |
| CRMCertificatMTLSBientotExpire | À l'expiration, plus aucune communication |

### 4.2 Runbooks (`runbooks.md`)
Une fiche par alerte : **signification → impact → diagnostic → action → vérification**. Elles intègrent les incidents **réellement vécus** dans le projet : suppression d'une Configuration encore utilisée (phase 7), secret store intégré sans jeton (phase 7), message bloqué dans l'outbox (phase 8), restauration Redis (phase 8).

### 4.3 Contrôle de santé quotidien (`healthcheck.ps1`)
18 contrôles en une commande : nœuds, déploiements et versions, redémarrages, HPA, quota, âge de la dernière sauvegarde et du dernier export, alertes actives, lag, mémoire Redis, expiration du certificat, test fonctionnel. Il produit un rapport daté dans `rapports/`, avec un verdict **SAIN / À SURVEILLER / INCIDENT**.
```
Verdict : SAIN — 18/18 OK (quota 38 % CPU / 42 % mémoire, sauvegarde il y a 0,3 h,
certificat dans 364 jours, aucune alerte, lag 0, Redis à 1,3 %)
```

---

## 5. Fichiers de la phase
| Fichier | Rôle |
|---|---|
| `infra/k8s/planning/quota.yaml` | ResourceQuota + LimitRange (calcul en commentaire) |
| `infra/k8s/maintenance/redis-backup.yaml` | PVC + CronJob de sauvegarde |
| `infra/k8s/maintenance/pdb.yaml` | PodDisruptionBudgets |
| `infra/scripts/restore-redis.ps1` | Restauration (avec régénération de l'AOF) |
| `infra/scripts/backup-export.ps1` | Export hors cluster |
| `infra/scripts/maintenance-noeud.ps1` | Maintenance d'un nœud |
| `infra/scripts/healthcheck.ps1` | Contrôle de santé quotidien |
| `phases/phase-8-administration/runbooks.md` | Procédures d'incident |
| `apps/*.yaml`, `dapr/components.yaml`, `redis/redis.yaml` | Requests calibrées, streams bornés, surveillance de l'outbox |

---

## 6. Questions probables du jury

**Q : Quel est votre RPO et votre RTO ?**
RPO = **6 h** (fréquence des sauvegardes). RTO **mesuré** = **14 s** pour la restauration elle-même. En situation réelle, il faut ajouter le temps de détection et de décision. Pour réduire le RPO : sauvegardes plus fréquentes, ou un réplica Redis (perte de quelques secondes au plus).

**Q : Comment savez-vous que vos sauvegardes fonctionnent ?**
Parce que je les ai **restaurées**, et que le premier essai a échoué : Redis 7 ignore le fichier RDB quand l'AOF est activé. Sans ce test, la première vraie restauration aurait remis le CRM à zéro. D'où l'exercice trimestriel du plan de maintenance.

**Q : Pourquoi exporter les sauvegardes hors du cluster ?**
Le volume de sauvegarde est sur le **même nœud** que Redis (volume local). Perdre ce nœud ferait perdre les données **et** leurs sauvegardes : c'est la règle 3-2-1.

**Q : Comment avez-vous choisi les valeurs de CPU et de mémoire ?**
Par la **mesure** : CPU p95 et mémoire maximale sur 12 h dans Prometheus, tests de charge compris. Les valeurs initiales étaient des estimations : la mémoire des sidecars était 3 fois sous-estimée.

**Q : À quoi sert un PodDisruptionBudget ?**
À empêcher une opération **volontaire** (vidage de nœud, mise à jour du cluster) de supprimer trop de réplicas à la fois. Nous l'avons vu refuser des évictions tant que le remplaçant n'était pas prêt. Il ne protège **pas** d'un crash : seule la redondance le fait.

**Q : Peut-on faire la maintenance de n'importe quel nœud sans coupure ?**
Non : **pas celui de Redis**, dont le volume est lié au nœud. Le script le refuse explicitement. Sa maintenance se planifie dans une fenêtre annoncée (environ 4 à 14 s de coupure mesurées), ou bien on rend Redis redondant (Sentinel ou service managé).

**Q : Qu'avez-vous appris en exploitant le système ?**
Trois choses que la conception n'avait pas montrées : un message d'essai bloqué peut consommer un cœur en silence ; le circuit breaker de Dapr est global au service ; et une restauration non testée peut tout effacer. **On ne découvre ces problèmes qu'en mesurant et en exerçant les procédures.**
