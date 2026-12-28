# Runbooks d'exploitation du mini-CRM

> Une fiche par alerte Prometheus (lien `runbook_url` de chaque alerte). Chaque fiche suit la même structure : **signification → impact → diagnostic → action → vérification**.
> Règle d'or : **rétablir d'abord, comprendre ensuite**. Une fois le service rétabli, rédiger un post-mortem sans recherche de coupable.

Commandes communes :
```powershell
infra\scripts\healthcheck.ps1                 # état général en 1 commande
kubectl get pods -n crm -o wide               # pods, nœuds, redémarrages
kubectl describe pod <pod> -n crm             # événements (Events) en bas
kubectl logs <pod> -n crm -c app|daprd [--previous]
```

---

## Disponibilité

### CRMServiceIndisponible
- **Signification :** un Deployment n'a plus **aucun** réplica disponible.
- **Impact :** fonctionnalité perdue (customer ou opportunity : création impossible ; notification ou analytics : file d'attente qui grossit).
- **Diagnostic :** `kubectl get deploy,pods -n crm -l app.kubernetes.io/name=<svc>` ; `kubectl describe pod` (ImagePullBackOff ? CrashLoop ? Pending pour quota ou capacité ?).
- **Action :** image absente → `kind load docker-image` ; version défectueuse → `kubectl rollout undo deploy/<svc> -n crm` ; pod Pending → `kubectl describe` (quota `budget-crm`, ressources du nœud) ; arrêt volontaire oublié → `lifecycle.ps1 start -Service <svc>`.
- **Vérification :** `kubectl rollout status deploy/<svc> -n crm` puis `e2e-test.ps1`.

### CRMServiceDegrade
- **Signification :** moins de réplicas disponibles que demandé depuis 3 min (rollout bloqué, nœud perdu).
- **Action :** `kubectl rollout status` ; si le rollout est bloqué → `kubectl rollout undo` ; si un nœud est perdu → voir *perte de nœud* plus bas.

### CRMPodCrashLoop
- **Signification :** un conteneur redémarre en boucle.
- **Diagnostic :** `kubectl logs <pod> -c <conteneur> --previous`. Causes vues dans ce projet : configuration absente (sidecar : `failed to get configuration`), jeton d'API absent pour le secret store intégré (`/home/nonroot/.kube/config`), variable manquante (version 1.2.0 de démonstration).
- **Action :** corriger la cause **ou** `kubectl rollout undo`. Ne **jamais** supprimer une ressource Dapr (Configuration, Component) encore référencée par des pods (incident de la phase 7).

### CRMRedemarragesFrequents
- **Diagnostic :** `kubectl describe pod` → `Last State: OOMKilled` ? → voir *CRMMemoireProcheLimite*. Liveness probe en échec ? → service trop lent (CPU) ou dépendance bloquée.

### CRMRedisIndisponible
- **Impact :** **critique**. Tout le CRM est touché (état et pub/sub) ; Redis est le point unique de défaillance.
- **Diagnostic :** `kubectl get pod redis-0 -n crm -o wide` ; `kubectl logs redis-0 -n crm -c redis`. Pod `Pending` → son nœud est indisponible (le volume local est lié au nœud).
- **Action :** relancer le nœud (`docker start crm-worker2`) ; données corrompues → **restauration** : `infra\scripts\restore-redis.ps1 -Yes` (RTO mesuré : 14 s).
- **Vérification :** `e2e-test.ps1` ; les KPI doivent être cohérents avec le nombre de clients.

---

## Communication

### CRMAppelsSynchronesEnEchec
- **Signification :** > 5 % de réponses 5xx sur un lien appelant → appelé.
- **Diagnostic :** Grafana, dashboard CRM, panneau « Réponses par code HTTP » ; trace Jaeger d'une requête en échec ; logs du sidecar appelant (`changed state` = circuit breaker).
- **Action :** traiter le service appelé (fiches ci-dessus). Si le circuit breaker est ouvert, il se referme seul 10 s après le rétablissement. Ne pas désactiver la résilience pendant l'incident.

### CRMAppelsSynchronesLents
- **Signification :** p95 > 1 s sur un lien.
- **Diagnostic :** Jaeger, pour voir quelle étape de la trace est lente ; `kubectl top pods` (saturation CPU) ; HPA au maximum ?
- **Action :** augmenter `maxReplicas` du HPA si la capacité le permet, ou traiter la dépendance lente.

### CRMConsommateurEnRetard
- **Signification :** des messages publiés ne sont pas consommés depuis 2 min (lag > 0).
- **Impact :** notifications ou KPI en retard. **Aucune perte** : les messages attendent dans Redis Streams.
- **Action :** relancer le consommateur (`lifecycle.ps1 start -Service <svc>`) ; si le consommateur tourne mais échoue → logs (`RETRY`) ; message empoisonné → il partira en DLQ après 7 tentatives.
- **Vérification :** le lag revient à 0 (Grafana, panneau « Lag par groupe »).

### CRMPublicationEnEchec
- **Signification :** un service n'arrive plus à publier : broker (Redis) injoignable.
- **Action :** voir *CRMRedisIndisponible*. Les créations de clients restent cohérentes grâce à l'outbox : l'événement part à la reprise.

### CRMTraitementEvenementEnEchec
- **Diagnostic :** logs de l'abonné ; `GET /api/notifications/dead-letters` (DLQ).
- **Action :** corriger la cause, puis **rejouer** les messages de la DLQ si nécessaire.

### CRMOutboxBloquee
- **Signification :** un message reste en attente dans la file interne de l'outbox (`crmcustomer-servicecustomer-createdoutbox`).
- **Impact observé (phase 8) :** le sidecar qui détient le message boucle silencieusement (**1,2 cœur** consommé, sans aucun log).
- **Diagnostic :**
  ```powershell
  redis-cli XPENDING crmcustomer-servicecustomer-createdoutbox customer-service - + 10   # id, consommateur, nb de livraisons
  redis-cli XRANGE  crmcustomer-servicecustomer-createdoutbox <id> <id>                  # contenu (topic vide = message invalide)
  ```
- **Action :** si le message est invalide : `XACK … customer-service <id>` puis `XDEL … <id>`, puis **redémarrer** le pod dont le sidecar boucle (la boucle est en mémoire).
- **Vérification :** `kubectl top pods -n crm --containers` → sidecar customer revenu à ~10m.

---

## Capacité

### CRMMemoireProcheLimite
- **Action :** augmenter la limite **et** la request dans le manifest (calibrage, phase 8), dans le respect du quota `budget-crm` ; vérifier qu'il ne s'agit pas d'une fuite (courbe en croissance continue sur le dashboard).

### CRMAutoscalingAuMaximum
- **Signification :** le HPA ne peut plus monter : la capacité est insuffisante.
- **Action :** augmenter `maxReplicas` si `kubectl describe resourcequota budget-crm -n crm` le permet ; sinon planifier de la capacité (nœud supplémentaire) ou optimiser le service.

### CRMVolumePresquePlein
- **Action :** PVC Redis → vérifier la taille de l'AOF (`BGREWRITEAOF`) ; PVC des sauvegardes → vérifier la rotation (7 fichiers) ; PVC Prometheus ou Loki → rétention.

### CRMConsommationCPUAnormale
- **Signification :** un conteneur consomme plus de 5 fois sa réservation CPU depuis 15 min, alors qu'il n'y a pas de pic de trafic.
- **Diagnostic :** comparer au trafic (dashboard) ; si le trafic est normal → boucle interne (cas réel : *CRMOutboxBloquee*).
- **Action :** identifier la cause, puis redémarrer le pod en dernier recours.

### CRMRedisMemoireHaute
- **Impact :** à 100 % de `maxmemory` (200 Mo), Redis **refuse les écritures** (politique `noeviction`).
- **Action :** vérifier la taille des streams (`XLEN` ; bornés à ~10 000 par `maxLenApprox`) ; purger les marqueurs d'idempotence anciens ; augmenter `maxmemory` et la limite du pod (planification).

---

## Maintenance

### CRMSauvegardeEnRetard
- **Signification :** aucune sauvegarde réussie depuis plus de 7 h : la perte de données maximale (RPO de 6 h) n'est plus garantie.
- **Action :** `kubectl get cronjob,jobs -n crm` ; lancer une sauvegarde manuelle : `kubectl create job --from=cronjob/redis-backup redis-backup-manuel-$(Get-Date -f HHmm) -n crm`.

### CRMSauvegardeEchouee
- **Diagnostic :** `kubectl logs job/<job> -n crm`. Causes possibles : Redis injoignable (NetworkPolicy `redis-depuis-dapr`), volume plein, mot de passe.
- **Action :** corriger, puis relancer manuellement (ci-dessus).

### CRMCertificatMTLSBientotExpire
- **Signification :** le certificat racine de Dapr (Sentry) expire dans moins de 30 jours (date actuelle : **27/12/2027**).
- **Impact à l'expiration :** les sidecars ne peuvent plus s'authentifier et **toute** la communication s'arrête.
- **Action (fenêtre de maintenance) :**
  ```powershell
  dapr mtls expiry
  dapr mtls renew-certificate -k --valid-until 365 --restart   # nouveau certificat + redémarrage du plan de contrôle
  kubectl rollout restart deploy -n crm                         # les sidecars récupèrent la nouvelle chaîne
  ```
- **Vérification :** `dapr mtls expiry` affiche la nouvelle date ; `e2e-test.ps1`.

---

## Perte d'un nœud (sans alerte dédiée : CRMServiceDegrade, puis CRMServiceIndisponible)
- Kubernetes évacue les pods après **30 s** de tolérance (réglage de la phase 6, contre 300 s par défaut).
- Si c'est le nœud de **Redis** : Redis ne peut pas être déplacé (volume local) → relancer le nœud, sinon restaurer la dernière sauvegarde **exportée** (`backups/`) sur un nouveau Redis.
- Maintenance **planifiée** d'un nœud : `infra\scripts\maintenance-noeud.ps1 -Node <nœud>` (refusée sur le nœud de Redis).
