"""Génère les Configurations Dapr (une par service) avec contrôle d'accès (phase 7).

Une Configuration Dapr est lue par le sidecar de l'application APPELÉE : ses règles accessControl
disent QUI (app-id de l'appelant, identité mTLS SPIFFE) peut appeler QUELLES opérations.
Matrice des flux autorisés (tout le reste est refusé) :

  appelant          -> appelé                opérations autorisées
  api-gateway       -> customer-service      GET/POST/PUT/DELETE /customers[/*], GET /health
  opportunity-svc   -> customer-service      GET /customers/*  (vérifier qu'un client existe)
  api-gateway       -> opportunity-service   GET/POST /opportunities, PATCH /opportunities/*, GET /health
  api-gateway       -> notification-service  GET /notifications[/*], GET /health
  api-gateway       -> analytics-service     GET /stats, GET /health
  (personne)        -> api-gateway

Règles d'écriture (mesurées sur Dapr 1.19, 6 essais en 403 avant de comprendre) :
  - Dapr indexe les opérations par PRÉFIXE (premier segment) : deux règles "/x" et "/x/*" pour un
    même appelant s'ÉCRASENT (une seule est gardée). -> UNE règle par préfixe.
  - "/x/*" couvre "/x" ET ses sous-chemins ; la finesse vient alors des VERBES autorisés
    (ex. DELETE /opportunities/<id> -> 403 car seul GET/POST/PATCH est permis).
  - API simplifiée en PATCH /opportunities/<id> {stage} (opportunity-service 1.2.0).

Usage : python infra/k8s/dapr/build_configurations.py  ->  configurations.yaml
"""
from pathlib import Path

COMMON = """  metric:
    enabled: true
  tracing:
    samplingRate: "1"
    otel:
      endpointAddress: "jaeger.monitoring.svc.cluster.local:4317"
      isSecure: false
      protocol: grpc
"""

ACL = {
    "api-gateway": {},
    "customer-service": {
        "api-gateway": [("/customers/*", ["GET", "POST", "PUT", "DELETE"]), ("/health", ["GET"])],
        "opportunity-service": [("/customers/*", ["GET"])],
    },
    "opportunity-service": {
        "api-gateway": [("/opportunities/*", ["GET", "POST", "PATCH"]), ("/health", ["GET"])],
    },
    "notification-service": {
        "api-gateway": [("/notifications/*", ["GET"]), ("/health", ["GET"])],
    },
    "analytics-service": {
        "api-gateway": [("/stats", ["GET"]), ("/health", ["GET"])],
    },
}

docs = ["# Généré par build_configurations.py : ne pas modifier à la main\n"]
for app, callers in ACL.items():
    lines = [
        "apiVersion: dapr.io/v1alpha1", "kind: Configuration", "metadata:",
        f"  name: config-{app}", "  namespace: crm", "spec:", COMMON.rstrip("\n"),
        "  accessControl:",
        "    defaultAction: deny        # tout appel non listé est refusé (moindre privilège)",
        "    trustDomain: public",
        "    policies:" if callers else "    policies: []               # aucun service n'a à appeler la gateway",
    ]
    for caller, ops in callers.items():
        lines += [f"      - appId: {caller}", "        defaultAction: deny", "        trustDomain: public",
                  "        namespace: crm", "        operations:"]
        for name, verbs in ops:
            lines += [f"          - name: {name}", f"            httpVerb: [{', '.join(verbs)}]", "            action: allow"]
    docs.append("\n".join(lines) + "\n")

out = Path(__file__).with_name("configurations.yaml")
out.write_text("---\n".join(docs), encoding="utf-8")
print(f"{out.name} : {len(ACL)} configurations")
