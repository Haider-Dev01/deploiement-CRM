"""Génère le dashboard Grafana du CRM (ConfigMap chargée automatiquement par le sidecar Grafana).

Usage : python infra/monitoring/dashboards/build_dashboard.py  ->  crm-dashboard.yaml
"""
import json
from pathlib import Path

PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
_id = 0
_y = 0


def nid():
    global _id
    _id += 1
    return _id


def row(title):
    global _y
    panel = {"type": "row", "title": title, "id": nid(), "collapsed": False,
             "gridPos": {"h": 1, "w": 24, "x": 0, "y": _y}}
    _y += 1
    return panel


def stat(title, expr, x, w=4, unit="short", thresholds=None, desc=""):
    return {
        "type": "stat", "title": title, "id": nid(), "datasource": PROM, "description": desc,
        "gridPos": {"h": 4, "w": w, "x": x, "y": _y},
        "targets": [{"expr": expr, "refId": "A", "instant": True}],
        "fieldConfig": {"defaults": {"unit": unit, "decimals": 2, "thresholds": thresholds or {
            "mode": "absolute", "steps": [{"color": "green", "value": None}]}}, "overrides": []},
        "options": {"colorMode": "background", "graphMode": "none", "reduceOptions": {"calcs": ["lastNotNull"]}},
    }


def ts(title, targets, x, w=8, h=8, unit="short", desc=""):
    return {
        "type": "timeseries", "title": title, "id": nid(), "datasource": PROM, "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": _y},
        "targets": [{"expr": e, "legendFormat": l, "refId": chr(65 + i)} for i, (e, l) in enumerate(targets)],
        "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2, "fillOpacity": 10}}, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                    "tooltip": {"mode": "multi"}},
    }


def advance(h):
    global _y
    _y += h


def red_at(v):
    return {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": v}]}


panels = []

# ---------------------------------------------------------------- vue d'ensemble
panels.append(row("Vue d'ensemble"))
panels += [
    stat("Services disponibles", 'count(kube_deployment_status_replicas_available{namespace="crm"} > 0) / count(kube_deployment_status_replicas_available{namespace="crm"})',
         0, unit="percentunit", thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}]}),
    stat("Appels synchrones /s", 'sum(rate(dapr_runtime_service_invocation_res_recv_total{namespace="crm"}[1m]))', 4, unit="reqps"),
    stat("Échecs synchrones (5xx)", 'sum(rate(dapr_runtime_service_invocation_res_recv_total{namespace="crm",status!~"[234].."}[2m])) / sum(rate(dapr_runtime_service_invocation_res_recv_total{namespace="crm"}[2m])) or vector(0)',
         8, unit="percentunit", thresholds=red_at(0.01)),
    stat("Événements publiés /s", 'sum(rate(dapr_component_pubsub_egress_count{namespace="crm",success="true"}[1m]))', 12, unit="ops"),
    stat("Messages en attente (lag)", 'sum(redis_stream_group_lag) or vector(0)', 16, thresholds=red_at(1),
         desc="Messages publiés mais pas encore consommés (consommateur arrêté ou lent)"),
    stat("Alertes CRM actives", 'count(ALERTS{alertstate="firing",alertname=~"CRM.*"}) or vector(0)', 20, thresholds=red_at(1)),
]
advance(4)

# ---------------------------------------------------------------- synchrone
panels.append(row("Communication SYNCHRONE (Dapr service invocation)"))
panels += [
    ts("Débit par lien appelant → appelé", [
        ('sum by (app_id, src_app_id) (rate(dapr_runtime_service_invocation_res_recv_total{namespace="crm"}[1m]))', "{{app_id}} → {{src_app_id}}")],
        0, unit="reqps"),
    ts("Réponses par code HTTP", [
        ('sum by (src_app_id, status) (rate(dapr_runtime_service_invocation_res_recv_total{namespace="crm"}[1m]))', "{{src_app_id}} [{{status}}]")],
        8, unit="reqps", desc="4xx = erreurs métier (ex. client inexistant), 5xx = pannes"),
    ts("Latence p95 par lien (ms)", [
        ('histogram_quantile(0.95, sum by (le, app_id, src_app_id) (rate(dapr_runtime_service_invocation_res_recv_latency_ms_bucket{namespace="crm"}[2m])))', "{{app_id}} → {{src_app_id}}")],
        16, unit="ms"),
]
advance(8)

# ---------------------------------------------------------------- asynchrone
panels.append(row("Communication ASYNCHRONE (Dapr pub/sub sur Redis Streams)"))
panels += [
    ts("Publications par topic", [
        ('sum by (app_id, topic, success) (rate(dapr_component_pubsub_egress_count{namespace="crm"}[1m]))', "{{app_id}} → {{topic}} (ok={{success}})")],
        0, unit="ops"),
    ts("Consommations par abonné", [
        ('sum by (app_id, topic, process_status) (rate(dapr_component_pubsub_ingress_count{namespace="crm"}[1m]))', "{{topic}} → {{app_id}} ({{process_status}})")],
        8, unit="ops"),
    ts("Lag par groupe de consommateurs", [
        ('max by (stream, group) (redis_stream_group_lag)', "{{stream}} / {{group}}")],
        16, desc="Doit revenir à 0 : sinon un abonné est arrêté ou en retard"),
]
advance(8)

# ---------------------------------------------------------------- ressources
panels.append(row("Ressources et cycle de vie"))
panels += [
    ts("CPU par pod (cores)", [
        ('sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="crm",container!=""}[1m]))', "{{pod}}")],
        0, w=6, unit="short"),
    ts("Mémoire par pod", [
        ('sum by (pod) (container_memory_working_set_bytes{namespace="crm",container!=""})', "{{pod}}")],
        6, w=6, unit="bytes"),
    ts("Réplicas disponibles", [
        ('kube_deployment_status_replicas_available{namespace="crm"}', "{{deployment}}")],
        12, w=6),
    ts("Redémarrages de conteneurs (15 min)", [
        ('sum by (pod, container) (increase(kube_pod_container_status_restarts_total{namespace="crm"}[15m])) > 0', "{{pod}}/{{container}}")],
        18, w=6),
]
advance(8)

# ---------------------------------------------------------------- logs
panels.append(row("Logs (Loki) : avertissements et erreurs"))
panels.append({
    "type": "logs", "title": "Logs warn/error du namespace crm (cliquer sur traceId → trace Jaeger)", "id": nid(),
    "datasource": LOKI, "gridPos": {"h": 10, "w": 24, "x": 0, "y": _y},
    "targets": [{"expr": '{namespace="crm", level=~"warn|warning|error"}', "refId": "A"}],
    "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True},
})

dashboard = {
    "uid": "crm-overview", "title": "Mini-CRM : supervision", "tags": ["crm", "dapr"],
    "timezone": "browser", "refresh": "10s", "schemaVersion": 39,
    "time": {"from": "now-30m", "to": "now"}, "panels": panels,
}

out = Path(__file__).with_name("crm-dashboard.yaml")
body = json.dumps(dashboard, ensure_ascii=False, indent=1)
yaml = ("# Généré par build_dashboard.py : ne pas modifier à la main\n"
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: crm-dashboard\n  namespace: monitoring\n"
        "  labels:\n    grafana_dashboard: \"1\"\ndata:\n  crm-dashboard.json: |\n"
        + "\n".join("    " + line for line in body.splitlines()) + "\n")
out.write_text(yaml, encoding="utf-8")
print(f"{out.name} : {len(panels)} panneaux")
