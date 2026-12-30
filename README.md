# Déploiement et administration d'un CRM Cloud-Native (Microservices + Dapr)

Projet réalisé seul. Docker, Kubernetes (kind), Dapr, Python(FastAPI) et Node.js (Express).

**Démonstration:** voir [`demo.md`](demo.md) (déroulé pas à pas).
(projet realisé par Hayder Ghrbi et Souhayel Mbarki ) 
## Organisation de dépôt

Chaque phase a son dossier dans `phases/`, avec un fichier `explication.md` qui résume :
- les notions à maîtriser ;
- ce qui a été fait concrètement ;
- les arguments .

| Phase | Dossier | Contenu | État |
|---|---|---|---|
| 0 | `phases/phase-0-cadrage` | Cadrage, choix du CRM, architecture, choix techniques | ✅ |
| 1 | `phases/phase-1-environnement` | Installation : cluster kind, Helm, Dapr | ✅ |
| 2 | `phases/phase-2-developpement` | Développement et conteneurisation du mini-CRM | ✅ |
| 3 | `phases/phase-3-deploiement-k8s` | Déploiement Kubernetes et Dapr | ✅ |
| 4 | `phases/phase-4-cycle-de-vie` | Démarrage/arrêt, versions, rollback, réplicas, HPA | ✅ |
| 5 | `phases/phase-5-supervision` | Prometheus, Grafana, Jaeger, Loki, alertes | ✅ |
| 6 | `phases/phase-6-communication` | Analyse sync/async, pannes, résilience Dapr | ✅ |
| 7 | `phases/phase-7-securite` | mTLS, ACL Dapr, RBAC, NetworkPolicies, Pod Security, Trivy | ✅ |
| 8 | `phases/phase-8-administration` | Maintenance, exploitation, planification (+ `runbooks.md`) | ✅ |
| 9 | `phases/phase-9-fiabilite` | MTTF, MTBF, MTTR, disponibilité (campagnes de pannes) | ✅ |

