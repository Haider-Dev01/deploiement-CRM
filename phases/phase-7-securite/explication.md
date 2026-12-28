# Phase 7 : sécurité

> **Objectif :** sécuriser le CRM **en profondeur**, couche par couche (identité, communication, réseau, conteneurs, droits, images), en **prouvant** chaque protection par une attaque mesurée avant et après.
> Au jury, cette phase répond à : **« Si un attaquant prend le contrôle d'un pod, que peut-il faire ? »**

---

## 1. Ce qu'il faut savoir

### Défense en profondeur
Aucune protection n'est parfaite : on **empile** des couches indépendantes, pour que la faille de l'une soit rattrapée par une autre.
```
 ┌─ Images        : peu de vulnérabilités, pas d'outils inutiles (Trivy, multi-stage)
 ├─ Conteneurs    : non-root, lecture seule, aucune capability, seccomp (Pod Security)
 ├─ Identité      : 1 ServiceAccount par service, sans jeton ni droit (RBAC)
 ├─ Réseau        : tout est fermé, seuls les flux nécessaires sont ouverts (NetworkPolicy)
 ├─ Communication : chiffrement + authentification mutuelle (mTLS Dapr)
 ├─ Autorisation  : qui peut appeler quelle opération (ACL Dapr)
 ├─ Secrets       : mots de passe aléatoires dans des Secrets, jamais dans le dépôt
 └─ Bordure       : un seul point d'entrée, en-têtes HTTP de sécurité
```

### mTLS (mutual TLS) avec Dapr
- **Chiffrement** de tout le trafic entre sidecars.
- **Authentification mutuelle** : chaque sidecar prouve son identité avec un certificat X.509 délivré par **Sentry** (l'autorité de certification de Dapr). Son identité est un ID **SPIFFE** : `spiffe://public/ns/crm/api-gateway`.
- Certificats à **courte durée de vie**, renouvelés automatiquement, sans aucune action de l'opérateur.

### ACL Dapr (contrôle d'accès)
C'est la Configuration de l'application **appelée** qui dit **qui** (identité SPIFFE de l'appelant) peut appeler **quelles opérations** (chemin + verbe HTTP). La règle par défaut est `deny`.
L'**identité** est garantie par le mTLS, ce qui rend l'autorisation fiable : on ne peut pas usurper l'app-id d'un autre service.

### NetworkPolicy
Un pare-feu entre pods, appliqué par le plugin réseau (ici kindnet). Sans NetworkPolicy, **tout pod du cluster peut joindre tout pod**.

### Pod Security Admission (PSA)
Contrôleur intégré à Kubernetes qui **refuse la création** des pods non conformes à un niveau (`privileged`, `baseline`, `restricted`). `restricted` exige : non-root, pas d'élévation de privilèges, toutes les capabilities retirées, profil seccomp.

### RBAC
**R**ole-**B**ased **A**ccess **C**ontrol de l'API Kubernetes : un `Role` liste des actions autorisées sur des ressources, et un `RoleBinding` l'attribue à un utilisateur, un groupe ou un ServiceAccount.

---

## 2. État initial : les failles mesurées

| Contrôle | Résultat initial |
|---|---|
| Pod Security `restricted` (dry-run) | **8 pods sur 8 non conformes** : `allowPrivilegeEscalation`, capabilities, `runAsNonRoot`, seccomp |
| Pod « intrus » (namespace `default`) → app customer `:8000` en direct | **OUVERT** |
| Intrus → sidecar customer `:50002` / Redis `:6379` / métriques `:9090` | **OUVERT** (les 3) |
| **Exfiltration** : `wget http://<ip-pod-customer>:8000/customers` depuis `default` | **7 415 caractères de données clients récupérés**, en contournant Dapr, l'ACL et le mTLS |
| Contrôle d'accès entre services | Aucun : n'importe quel service pouvait appeler n'importe quelle opération |
| Scan Trivy des images (HIGH/CRITICAL) | Images Node : **1 CRITICAL + 41 HIGH** chacune ; images Python : **56 HIGH** chacune |

> **Leçon clé :** le mTLS et l'ACL de Dapr ne protègent **que ce qui passe par Dapr**. Un attaquant qui joint directement l'IP du pod **contourne tout**. D'où la nécessité d'une couche **réseau**.

---

## 3. Ce qui a été fait, couche par couche

### 3.1 mTLS (vérifié)
Déjà actif depuis la phase 1 (`global.mtls.enabled: true`). Preuves :
- **101 certificats** signés par Sentry (`dapr_sentry_cert_sign_success_total`) ;
- certificat racine valide **jusqu'au 27/12/2027** (`dapr mtls expiry` : 364 jours), à surveiller en exploitation (phase 8).

### 3.2 ACL Dapr : une Configuration par service (`infra/k8s/dapr/configurations.yaml`)
Générées par `build_configurations.py` à partir d'une **matrice des flux** :

| Appelant → appelé | Opérations autorisées |
|---|---|
| api-gateway → customer-service | `/customers/*` : GET, POST, PUT, DELETE · `/health` : GET |
| opportunity-service → customer-service | `/customers/*` : **GET uniquement** |
| api-gateway → opportunity-service | `/opportunities/*` : GET, POST, PATCH · `/health` |
| api-gateway → notification-service | `/notifications/*` : GET · `/health` |
| api-gateway → analytics-service | `/stats` : GET · `/health` |
| *personne* → api-gateway | — |

**Test « service compromis »** (appels lancés depuis l'intérieur des pods) :
```
opportunity-service  -> customer-service      GET    customers/<id> : 200  ✓ flux légitime
opportunity-service  -> customer-service      DELETE customers/<id> : 403  ✓ (verbe non autorisé)
opportunity-service  -> notification-service  GET    notifications  : 403  ✓
notification-service -> api-gateway           GET    health         : 403  ✓
customer-service     -> opportunity-service   GET    opportunities  : 403  ✓
analytics-service    -> customer-service      GET    customers      : 403  ✓ (pas de vol de données)
```

**Pièges de l'ACL Dapr 1.19 découverts par la mesure** (6 essais en 403 avant de comprendre) :
1. Dapr indexe les règles **par préfixe de chemin**. Deux règles `/opportunities` et `/opportunities/*` pour un même appelant **s'écrasent**, et une seule est gardée. → **Une seule règle par préfixe**.
2. `/x/*` couvre `/x` **et** ses sous-chemins. La finesse vient alors des **verbes** (DELETE refusé alors que GET, POST et PATCH sont permis).
3. L'API a été simplifiée en `PATCH /opportunities/<id>` (opportunity-service 1.2.0), une forme REST plus standard.

### 3.3 Réseau : NetworkPolicies (`infra/k8s/security/network-policies.yaml`)
| Règle | Effet |
|---|---|
| `refus-par-defaut` | **Tout** trafic entrant interdit dans `crm` |
| `dapr-sidecar-vers-sidecar` | Seuls les pods avec sidecar peuvent joindre un sidecar, uniquement sur `:50002` (gRPC mTLS) |
| `redis-depuis-dapr` | Redis joignable **uniquement** par les sidecars Dapr |
| `gateway-publique` | Le seul port ouvert à tous : gateway `:3000` |
| `supervision` | Prometheus (namespace `monitoring`) → `:9090` et `:9121` |
| `kubelet-sondes` | Nœuds → ports de santé et hook `preStop` |

Les applications (`:8000`, `:3000`) ne sont **jamais** joignables par le réseau : seul leur propre sidecar leur parle, via `localhost`.

### 3.4 Conteneurs durcis (`apps/*.yaml`, `redis/redis.yaml`) + Pod Security `restricted`
```yaml
securityContext:                       # pod
  runAsNonRoot: true
  seccompProfile: { type: RuntimeDefault }   # filtre les appels système dangereux
containers[].securityContext:
  runAsUser: 10001                     # (1000 pour Node, 999 pour Redis)
  allowPrivilegeEscalation: false      # pas de setuid / sudo
  readOnlyRootFilesystem: true         # binaires non modifiables (seul /tmp, en mémoire, est inscriptible)
  capabilities: { drop: [ALL] }
```
- Sidecar Dapr : `sidecarDropALLCapabilities: true` (Helm) et annotation `dapr.io/sidecar-seccomp-profile-type: RuntimeDefault`.
- Namespace `crm` : `pod-security.kubernetes.io/enforce: restricted`. **Tout pod non conforme est refusé** :
```
kubectl run pirate --privileged …  → Forbidden: violates PodSecurity "restricted:latest":
  privileged, allowPrivilegeEscalation != false, unrestricted capabilities, runAsNonRoot != true, seccompProfile
```

### 3.5 Identités et RBAC (`security/service-accounts.yaml`, `security/rbac.yaml`)
- **1 ServiceAccount par service**, avec `automountServiceAccountToken: false` : aucun jeton d'API Kubernetes dans les pods. Le sidecar utilise son propre jeton projeté (`dapr-identity-token`, audience Sentry) uniquement pour obtenir son certificat.
- Annotation `dapr.io/disable-builtin-k8s-secret-store: "true"` : le *secret store* intégré du sidecar exigeait un jeton d'API. Nos secrets sont résolus par l'opérateur Dapr (`secretKeyRef`).

| Identité | lire pods/logs | lire Secrets | patch/scale déploiements | supprimer pods | supprimer déploiements | créer des RoleBindings |
|---|---|---|---|---|---|---|
| Groupe `auditeurs` (rôle `crm-lecteur`) | **oui** | non | non | non | non | non |
| Utilisateur `exploitant` (rôle `crm-operateur`) | **oui** | non | **oui** | **oui** | non | non |
| ServiceAccount d'un service | non | non | non | non | non | non |

Résultats vérifiés avec `kubectl auth can-i --as=…`. L'exploitant peut **exploiter** (déployer, redimensionner, redémarrer) sans pouvoir **lire les secrets** ni **s'octroyer des droits** : c'est la séparation des responsabilités.

### 3.6 Images : scan Trivy et réduction de la surface d'attaque
`infra/scripts/scan-images.ps1` scanne les images **réellement déployées** (lues dans le cluster).

| Image | Avant (HIGH / CRITICAL) | Correction | **Après** |
|---|---|---|---|
| customer / analytics (Python) | 56 HIGH (dont 53 sans correctif : util-linux, login, mount… de Debian ; 3 dans `starlette`) | **Alpine** au lieu de Debian slim, **pip supprimé**, FastAPI 0.170 (starlette 1.11.2) | **0 / 0** · taille 203 → **110 Mo** |
| opportunity / notification / gateway (Node) | 41 HIGH + 1 CRITICAL (`cross-spawn`, `tar`… **dans npm**) | Build **multi-étapes**, **npm/npx/corepack/yarn supprimés** de l'image finale, `apk upgrade` | 2 HIGH (body-parser, path-to-regexp) |
| | | **Express 4.21.2 → 4.22.3** | **0 / 0** |
| redis:7-alpine, redis_exporter, daprd 1.19.3 | 8 · 32 · 5 HIGH (tiers) | Hors de notre code : surveiller les mises à jour des éditeurs | à suivre (phase 8) |

> **Principe :** les vulnérabilités venaient surtout d'**outils inutiles à l'exécution** (gestionnaires de paquets, utilitaires système). Ce qui n'est pas dans l'image ne peut pas être exploité.

Les images ont été **scannées avant d'être déployées**, puis livrées sous sonde : **1 242 requêtes, 0 erreur, 100 %** pendant le remplacement des 5 services.

### 3.7 Bordure : en-têtes HTTP (api-gateway 1.4.x)
```
X-Content-Type-Options: nosniff          Referrer-Policy: no-referrer
X-Frame-Options: DENY                    Permissions-Policy: camera=(), microphone=(), geolocation=()
Content-Security-Policy: default-src 'self'; … frame-ancestors 'none'; form-action 'self'
X-Powered-By : supprimé (ne pas révéler la technologie)
```

### 3.8 Secrets
- Mot de passe Redis et mot de passe admin Grafana : **générés aléatoirement** par les scripts, stockés dans des **Secrets Kubernetes**, **jamais** dans le dépôt.
- Dapr résout `secretKeyRef` via son opérateur, si bien que le mot de passe n'apparaît pas dans les composants.

---

## 4. Résultat : l'attaque rejouée APRÈS
| Tentative de l'intrus | AVANT | APRÈS |
|---|---|---|
| App customer `:8000` en direct (depuis `crm` ou `default`) | OUVERT (7 415 caractères exfiltrés) | **BLOQUÉ** |
| Sidecar customer `:50002` | OUVERT | **BLOQUÉ** |
| Redis `:6379` | OUVERT | **BLOQUÉ** |
| Métriques `:9090` | OUVERT | **BLOQUÉ** |
| api-gateway (public) | OUVERT | OUVERT (voulu) |
| Créer un pod root ou privilégié dans `crm` | accepté | **REFUSÉ** (PSA) |
| Un service appelle une opération non prévue | accepté | **403** (ACL) |
| Un pod lit les Secrets via l'API | (jeton monté) | **impossible** (pas de jeton, pas de droit) |

**Non-régression :** e2e 11/11 · Prometheus `up` sur les 7 sidecars et Redis · **0 redémarrage** de conteneur après la mise en place des NetworkPolicies.

---

## 5. Incident survenu pendant la phase (post-mortem)
**Ce qui s'est passé :** en migrant de la Configuration commune `appconfig` vers 5 Configurations par service, j'ai **supprimé `appconfig` alors que les anciens pods la référençaient encore**. Au redémarrage suivant de leur sidecar, Sentry a refusé leur certificat (`failed to get configuration`). En parallèle, les nouveaux pods échouaient pour une autre raison : leur jeton d'API était retiré, ce dont le secret store intégré avait besoin. **Le CRM a été indisponible pendant plusieurs minutes.**

**Rétablissement :** `appconfig` a été recréée, le secret store intégré désactivé, et les pods bloqués supprimés pour forcer leur redémarrage. **CRM rétabli 14 s après la correction.**

**Enseignements (à appliquer en exploitation, phase 8) :**
1. Une ressource référencée ne se supprime **qu'après** la migration de **tous** ses consommateurs : on crée d'abord le nouveau, on migre, on vérifie, puis on supprime l'ancien.
2. Le `RollingUpdate` avec `maxUnavailable: 0` protège d'une **nouvelle version** défectueuse, mais **pas** d'une modification d'une ressource **partagée** par les anciens pods.
3. Toujours valider sur **un** service avant d'appliquer partout.

C'est un cas réel de **MTTR** à intégrer dans la phase 9.

---

## 6. Limites assumées et perspectives
| Sujet | État | En production |
|---|---|---|
| Authentification des **utilisateurs** du CRM | Absente (hors périmètre infrastructure) | OIDC (Keycloak, Entra ID) ; middleware OAuth2 de Dapr ou gateway dédiée |
| HTTPS sur le point d'entrée | HTTP (NodePort local) | Ingress + **cert-manager** (Let's Encrypt) |
| Chiffrement des Secrets **au repos** (etcd) | Non (kind) : les Secrets sont en base64 dans etcd | `EncryptionConfiguration`, ou un coffre externe (Vault, Sealed Secrets, External Secrets) |
| Filtrage en **sortie** (egress) | Non : seul l'entrant est filtré | NetworkPolicies egress (DNS, Redis, Sentry, Jaeger uniquement) |
| Signature des images | Non | **cosign** + politique d'admission (Kyverno) n'acceptant que les images signées |
| Images tierces (redis, exporter, daprd) | Vulnérabilités HIGH résiduelles | Veille et mises à jour régulières (plan de maintenance, phase 8) |
| `unsafe-inline` dans la CSP | Assumé (interface en un seul fichier) | Scripts externes + nonces |

---

## 7. Commandes pour la démo
```powershell
infra\scripts\intrusion-test.ps1 -Namespace default -Label demo    # attaque réseau : tout BLOQUÉ sauf la gateway
kubectl run pirate -n crm --image=busybox --privileged             # refusé par Pod Security
kubectl auth can-i get secrets -n crm --as=exploitant              # no
kubectl auth can-i patch deployments -n crm --as=exploitant        # yes
infra\scripts\scan-images.ps1                                      # Trivy sur les images déployées
dapr mtls expiry                                                   # validité du certificat racine
kubectl get networkpolicy,configurations -n crm
```

---

## 8. Questions probables du jury

**Q : Le mTLS ne suffit-il pas ?**
Non. Le mTLS protège les échanges **entre sidecars**. Un attaquant qui joint directement l'application sur `<ip>:8000` ne passe pas par Dapr : nous l'avons démontré, avec des données clients exfiltrées. Ce sont les **NetworkPolicies** qui ferment cette porte.

**Q : Différence entre ACL Dapr et NetworkPolicy ?**
La NetworkPolicy agit au niveau **réseau** (couches 3/4 : IP et port) : « ce pod peut-il joindre ce port ? ». L'ACL agit au niveau **applicatif** (couche 7 : identité SPIFFE, chemin, verbe HTTP) : « ce service peut-il faire DELETE sur `/customers` ? ». Elles sont complémentaires.

**Q : Pourquoi supprimer npm et pip des images ?**
Ils ne servent qu'à **construire** l'image. À l'exécution, ce sont des outils qu'un attaquant pourrait utiliser pour installer ses propres programmes, et ils apportaient **la majorité des vulnérabilités** (41 HIGH + 1 CRITICAL dans npm). Le build multi-étapes les laisse dans l'étape de construction.

**Q : Pourquoi `readOnlyRootFilesystem` ?**
Un attaquant qui obtient l'exécution de code ne peut ni modifier les binaires, ni déposer un outil sur le disque. Seul `/tmp`, en mémoire et limité à 16 Mo, est inscriptible.

**Q : Que se passe-t-il quand le certificat racine de Sentry expire ?**
Les sidecars ne peuvent plus renouveler leurs certificats, et toute la communication s'arrête. D'où la surveillance de `dapr mtls expiry` (date relevée : 27/12/2027) et la procédure de rotation (`dapr mtls renew-certificate`) dans le plan de maintenance de la phase 8.

**Q : Pourquoi autoriser la gateway à faire DELETE sur les clients ?**
Parce que l'API publique le propose. L'ACL limite **qui** peut le faire (la gateway seule, pas opportunity-service). La question suivante, *quel utilisateur* peut supprimer, relève de l'authentification des utilisateurs, identifiée comme perspective.

**Q : Quelle a été la plus grande difficulté ?**
L'ACL de Dapr : 6 configurations refusées (403) avant de comprendre, **par des expériences contrôlées** (en changeant une variable à la fois), que deux règles de même préfixe s'écrasent. Et l'incident de la section 5, qui montre qu'une modification de sécurité est aussi un **risque de disponibilité**.
