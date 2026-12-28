// Client minimal de l'API HTTP du sidecar Dapr (pas de SDK : on voit chaque appel).
// Chaque appel relaie le contexte de trace de la requête en cours (traceparent).
const { traceHeaders } = require('./trace');
const DAPR_URL = `http://localhost:${process.env.DAPR_HTTP_PORT || 3500}`;
const STATE_STORE = process.env.STATE_STORE || 'statestore';
const PUBSUB = process.env.PUBSUB || 'pubsub';

async function getState(key) {
  const r = await fetch(`${DAPR_URL}/v1.0/state/${STATE_STORE}/${encodeURIComponent(key)}`, { headers: traceHeaders() });
  if (!r.ok) throw new Error(`lecture état '${key}' : HTTP ${r.status}`);
  const text = await r.text();
  return { value: text ? JSON.parse(text) : null, etag: r.headers.get('etag') };
}

async function saveState(key, value, etag) {
  const item = { key, value };
  if (etag) Object.assign(item, { etag, options: { concurrency: 'first-write' } });
  const r = await fetch(`${DAPR_URL}/v1.0/state/${STATE_STORE}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...traceHeaders() },
    body: JSON.stringify([item]),
  });
  return r.ok;
}

async function bulkGet(keys) {
  if (!keys || keys.length === 0) return [];
  const r = await fetch(`${DAPR_URL}/v1.0/state/${STATE_STORE}/bulk`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...traceHeaders() },
    body: JSON.stringify({ keys }),
  });
  if (!r.ok) throw new Error(`lecture groupée : HTTP ${r.status}`);
  return (await r.json()).filter((i) => i.data != null).map((i) => i.data);
}

// Lecture -> modification -> écriture conditionnelle (ETag), avec réessai en cas de conflit
async function updateWithEtag(key, mutate, retries = 5) {
  for (let i = 0; i < retries; i++) {
    const { value, etag } = await getState(key);
    const next = mutate(value);
    if (await saveState(key, next, etag)) return next;
    await new Promise((res) => setTimeout(res, 50));
  }
  throw new Error(`conflit persistant sur la clé ${key}`);
}

// Lien ASYNCHRONE : publication d'un événement, sans attendre de consommateur
async function publish(topic, data) {
  try {
    const r = await fetch(`${DAPR_URL}/v1.0/publish/${PUBSUB}/${topic}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...traceHeaders() },
      body: JSON.stringify(data),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return true;
  } catch (err) {
    console.warn(JSON.stringify({ level: 'warn', msg: `publication '${topic}' échouée : ${err.message}` }));
    return false;
  }
}

// Lien SYNCHRONE : invocation d'un autre service via son sidecar (découverte + mTLS + traces)
function invoke(appId, method, { httpMethod = 'GET', body, headers = {}, timeoutMs = 5000 } = {}) {
  return fetch(`${DAPR_URL}/v1.0/invoke/${appId}/method/${method}`, {
    method: httpMethod,
    headers: { ...traceHeaders(), ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...headers },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  });
}

module.exports = { getState, saveState, bulkGet, updateWithEtag, publish, invoke, PUBSUB };
