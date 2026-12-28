"""Client minimal de l'API HTTP du sidecar Dapr (pas de SDK : on voit chaque appel)."""
import asyncio
import logging
import os

import httpx

from .trace import trace_headers

DAPR_URL = f"http://localhost:{os.getenv('DAPR_HTTP_PORT', '3500')}"
STATE_STORE = os.getenv("STATE_STORE", "statestore")
PUBSUB = os.getenv("PUBSUB", "pubsub")

log = logging.getLogger("dapr")
_client = httpx.AsyncClient(timeout=5.0)


class ConcurrencyError(Exception):
    pass


async def get_state(key: str):
    """Retourne (valeur, etag) ou (None, None) si la clé n'existe pas."""
    r = await _client.get(f"{DAPR_URL}/v1.0/state/{STATE_STORE}/{key}", headers=trace_headers())
    r.raise_for_status()
    if r.status_code == 204 or not r.content:
        return None, None
    return r.json(), r.headers.get("ETag")


async def save_state(key: str, value, etag: str | None = None) -> bool:
    item = {"key": key, "value": value}
    if etag:
        # Concurrence optimiste : l'écriture échoue si la clé a changé depuis la lecture
        item.update(etag=etag, options={"concurrency": "first-write"})
    r = await _client.post(f"{DAPR_URL}/v1.0/state/{STATE_STORE}", json=[item], headers=trace_headers())
    return r.is_success


async def delete_state(key: str) -> None:
    r = await _client.delete(f"{DAPR_URL}/v1.0/state/{STATE_STORE}/{key}", headers=trace_headers())
    r.raise_for_status()


async def bulk_get(keys: list[str]) -> list:
    if not keys:
        return []
    r = await _client.post(f"{DAPR_URL}/v1.0/state/{STATE_STORE}/bulk", json={"keys": keys}, headers=trace_headers())
    r.raise_for_status()
    return [item["data"] for item in r.json() if item.get("data") is not None]


async def update_with_etag(key: str, mutate, retries: int = 5):
    """Lecture -> modification -> écriture conditionnelle, avec réessai en cas de conflit."""
    for _ in range(retries):
        value, etag = await get_state(key)
        new_value = mutate(value)
        if await save_state(key, new_value, etag):
            return new_value
        await asyncio.sleep(0.05)
    raise ConcurrencyError(f"conflit persistant sur la clé {key}")


async def transaction(operations: list[dict]) -> bool:
    r = await _client.post(
        f"{DAPR_URL}/v1.0/state/{STATE_STORE}/transaction", json={"operations": operations},
        headers=trace_headers(),
    )
    return r.is_success


async def publish(topic: str, data: dict) -> bool:
    """Publication asynchrone. Un échec est journalisé mais ne bloque pas l'appelant."""
    try:
        r = await _client.post(f"{DAPR_URL}/v1.0/publish/{PUBSUB}/{topic}", json=data, headers=trace_headers())
        r.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("publication sur '%s' échouée : %s", topic, exc)
        return False
