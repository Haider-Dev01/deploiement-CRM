"""customer-service : gestion des clients du CRM.

- Reçoit des appels SYNCHRONES (api-gateway, opportunity-service) via Dapr service invocation.
- Publie l'événement ASYNCHRONE `customer-created` via Dapr pub/sub.
"""
import asyncio
import json
import logging
import os
import random
import socket
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import chaos
from . import dapr_client as dapr
from . import trace
from .logging_config import setup_logging

SERVICE = "customer-service"
APP_VERSION = os.getenv("APP_VERSION", "1.0.0")
INSTANCE = socket.gethostname()
INDEX_KEY = "customers-index"

setup_logging(SERVICE)
log = logging.getLogger(SERVICE)
app = FastAPI(title=SERVICE, version=APP_VERSION)
chaos.start_admin_server()


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    company: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=30)


def key(customer_id) -> str:
    return f"customer-{customer_id}"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@app.middleware("http")
async def identity_headers(request: Request, call_next):
    trace.set_from_headers(request.headers)   # contexte de trace relayé vers les appels Dapr

    # Injection de pannes (phase 6) : uniquement sur l'API métier, jamais sur /health
    # (sinon Kubernetes redémarrerait le pod et masquerait le comportement étudié)
    if request.url.path.startswith("/customers"):
        if chaos.config["delayMs"]:
            await asyncio.sleep(chaos.config["delayMs"] / 1000)
        if random.random() < chaos.config["errorRate"]:
            log.warning("panne injectée : HTTP 500")
            response = JSONResponse({"error": "panne injectée (chaos)"}, status_code=500)
            response.headers["X-Instance"] = INSTANCE
            response.headers["X-Version"] = APP_VERSION
            return response

    # Permet de voir quel pod / quelle version a répondu (démo réplicas et rolling update)
    response = await call_next(request)
    response.headers["X-Instance"] = INSTANCE
    response.headers["X-Version"] = APP_VERSION
    return response


@app.get("/health")
async def health():
    return {"status": "UP", "service": SERVICE, "version": APP_VERSION, "instance": INSTANCE}


@app.get("/customers")
async def list_customers(q: str | None = None):
    keys, _ = await dapr.get_state(INDEX_KEY)
    customers = await dapr.bulk_get(keys or [])
    if q:  # v1.1.0 : recherche par nom, société ou e-mail
        needle = q.lower()
        customers = [c for c in customers
                     if any(needle in (c.get(f) or "").lower() for f in ("name", "company", "email"))]
    return sorted(customers, key=lambda c: c["createdAt"], reverse=True)


@app.get("/customers/{customer_id}")
async def get_customer(customer_id: uuid.UUID):
    customer, _ = await dapr.get_state(key(customer_id))
    if customer is None:
        raise HTTPException(status_code=404, detail="client introuvable")
    return customer


@app.post("/customers", status_code=201)
async def create_customer(payload: CustomerIn, request: Request):
    """Création ATOMIQUE et IDEMPOTENTE (v1.5.0).

    - Idempotence : la gateway envoie un en-tête Idempotency-Key unique par requête utilisateur.
      Si Dapr réessaie l'appel (réseau, crash), la même clé ramène le même client : pas de doublon.
    - Transactional outbox : l'enregistrement du client ET la publication de "customer-created"
      sont faits par UNE transaction Dapr (composant customer-store). Plus de "dual write".
    """
    idem_key = request.headers.get("idempotency-key")
    customer_id = str(uuid.uuid4())
    if idem_key:
        previous, _ = await dapr.get_state(f"idem-{idem_key}")
        if previous:  # réessai d'une requête déjà vue : on reprend le même identifiant
            customer_id = previous["customerId"]
            existing, _ = await dapr.get_state(key(customer_id))
            if existing:
                log.warning("requête rejouée (Idempotency-Key=%s), client existant renvoyé", idem_key)
                await add_to_index(customer_id)   # répare l'index si le crash a eu lieu avant
                return existing
        else:
            # Écrit HORS transaction (une écriture simple ne déclenche pas l'outbox)
            await dapr.save_state(f"idem-{idem_key}", {"customerId": customer_id, "at": now()})

    # Index AVANT la transaction (v1.5.1) : si le processus meurt ensuite, l'entrée d'index orpheline
    # est filtrée à la lecture (invisible) ; l'ordre inverse rendait un client existant invisible.
    await add_to_index(customer_id)

    customer = {"id": customer_id, **payload.model_dump(), "createdAt": now(), "updatedAt": now()}
    ok = await dapr.transaction([
        # 1. l'état réellement stocké
        {"operation": "upsert", "request": {"key": key(customer_id), "value": customer}},
        # 2. la "projection" : ce qui est PUBLIÉ par l'outbox (non stocké), en JSON
        {"operation": "upsert", "request": {
            "key": key(customer_id), "value": json.dumps(customer, ensure_ascii=False),
            "metadata": {"outbox.projection": "true", "datacontenttype": "application/json"}}},
    ])
    if not ok:
        raise HTTPException(status_code=503, detail="enregistrement impossible, réessayez")
    log.info("client créé id=%s name=%s (outbox)", customer_id, customer["name"])

    if chaos.config["crashBeforePublish"]:
        # Même crash qu'en v1.4.0, au pire moment : l'outbox a déjà garanti la publication
        log.error("CRASH simulé juste après la transaction")
        os._exit(1)

    return customer


async def add_to_index(customer_id):
    await dapr.update_with_etag(
        INDEX_KEY, lambda keys: (keys or []) + ([key(customer_id)] if key(customer_id) not in (keys or []) else []))


@app.put("/customers/{customer_id}")
async def update_customer(customer_id: uuid.UUID, payload: CustomerIn):
    existing, etag = await dapr.get_state(key(customer_id))
    if existing is None:
        raise HTTPException(status_code=404, detail="client introuvable")
    updated = {**existing, **payload.model_dump(), "updatedAt": now()}
    if not await dapr.save_state(key(customer_id), updated, etag):
        raise HTTPException(status_code=409, detail="modification concurrente, réessayez")
    return updated


@app.delete("/customers/{customer_id}", status_code=204)
async def delete_customer(customer_id: uuid.UUID):
    await dapr.delete_state(key(customer_id))
    await dapr.update_with_etag(INDEX_KEY, lambda keys: [k for k in (keys or []) if k != key(customer_id)])
    log.info("client supprimé id=%s", customer_id)
