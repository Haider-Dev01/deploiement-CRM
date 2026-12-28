"""analytics-service : indicateurs commerciaux (KPI) du CRM.

- Consommateur ASYNCHRONE des événements customer-created, opportunity-created, opportunity-won.
- Exposé en SYNCHRONE à la gateway (GET /stats).
- Mise à jour atomique (transaction Dapr) : KPI + marqueur « événement traité » -> idempotence.
"""
import asyncio
import json
import logging
import os
import socket
from datetime import datetime, timezone

from fastapi import FastAPI, Request

from . import dapr_client as dapr
from . import trace
from .logging_config import setup_logging

SERVICE = "analytics-service"
APP_VERSION = os.getenv("APP_VERSION", "1.0.0")
INSTANCE = socket.gethostname()
STATS_KEY = "stats"
TOPICS = ["customer-created", "opportunity-created", "opportunity-won"]

setup_logging(SERVICE)
log = logging.getLogger(SERVICE)
app = FastAPI(title=SERVICE, version=APP_VERSION)


def empty_stats() -> dict:
    return {"customers": 0, "opportunities": 0, "pipelineAmount": 0.0,
            "wonCount": 0, "wonAmount": 0.0, "lastEventAt": None}


def apply(stats: dict, topic: str, data: dict) -> dict:
    stats = {**stats}
    if topic == "customer-created":
        stats["customers"] += 1
    elif topic == "opportunity-created":
        stats["opportunities"] += 1
        stats["pipelineAmount"] += float(data.get("amount", 0))
    elif topic == "opportunity-won":
        stats["wonCount"] += 1
        stats["wonAmount"] += float(data.get("amount", 0))
    stats["lastEventAt"] = datetime.now(timezone.utc).isoformat()
    return stats


@app.middleware("http")
async def identity_headers(request: Request, call_next):
    trace.set_from_headers(request.headers)   # contexte de trace relayé vers les appels Dapr
    response = await call_next(request)
    response.headers["X-Instance"] = INSTANCE
    response.headers["X-Version"] = APP_VERSION
    return response


@app.get("/dapr/subscribe")
async def subscribe():
    # Abonnement programmatique : Dapr interroge cette route au démarrage du sidecar
    return [{"pubsubname": dapr.PUBSUB, "topic": t, "route": f"/events/{t}"} for t in TOPICS]


@app.post("/events/{topic}")
async def on_event(topic: str, request: Request):
    event = await request.json()
    event_id, data = event.get("id"), event.get("data")
    if isinstance(data, str):   # lecteur tolérant : projection outbox = chaîne JSON
        try:
            data = json.loads(data)
        except ValueError:
            data = None
    if topic not in TOPICS or not event_id or not isinstance(data, dict) or "id" not in data:
        log.warning("message invalide rejeté (DROP) topic=%s id=%s", topic, event_id)
        return {"status": "DROP"}

    marker = f"event-{event_id}"
    try:
        done, _ = await dapr.get_state(marker)
        if done:
            log.warning("événement déjà traité, ignoré id=%s", event_id)
            return {"status": "SUCCESS"}

        for _ in range(5):
            stats, etag = await dapr.get_state(STATS_KEY)
            new_stats = apply(stats or empty_stats(), topic, data)
            stats_op = {"key": STATS_KEY, "value": new_stats}
            if etag:
                stats_op.update(etag=etag, options={"concurrency": "first-write"})
            # Transaction : les KPI et le marqueur sont écrits ensemble ou pas du tout
            ok = await dapr.transaction([
                {"operation": "upsert", "request": stats_op},
                {"operation": "upsert", "request": {"key": marker, "value": True}},
            ])
            if ok:
                log.info("KPI mis à jour topic=%s id=%s", topic, event_id)
                return {"status": "SUCCESS"}
            await asyncio.sleep(0.05)
        raise dapr.ConcurrencyError("conflit persistant sur les KPI")
    except Exception as exc:
        log.error("traitement échoué, nouvelle tentative demandée id=%s : %s", event_id, exc)
        return {"status": "RETRY"}


@app.get("/stats")
async def get_stats():
    stats, _ = await dapr.get_state(STATS_KEY)
    stats = stats or empty_stats()
    rate = 100 * stats["wonCount"] / stats["opportunities"] if stats["opportunities"] else 0
    return {**stats, "conversionRate": round(rate, 1)}


@app.get("/health")
async def health():
    return {"status": "UP", "service": SERVICE, "version": APP_VERSION, "instance": INSTANCE}
