// opportunity-service : gestion des opportunités commerciales (pipeline de vente).
// - Appelle customer-service en SYNCHRONE pour vérifier que le client existe.
// - Publie en ASYNCHRONE `opportunity-created` et `opportunity-won`.
const express = require('express');
const crypto = require('crypto');
const dapr = require('./dapr');
const { traceMiddleware } = require('./trace');
const { APP_VERSION, INSTANCE, createLogger, identityHeaders, gracefulShutdown } = require('./common');

const SERVICE = 'opportunity-service';
const PORT = process.env.PORT || 3000;
const INDEX_KEY = 'opportunities-index';
const STAGES = ['PROSPECT', 'QUALIFIED', 'PROPOSAL', 'WON', 'LOST'];
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const log = createLogger(SERVICE);
const app = express();
app.use(traceMiddleware);
app.use(express.json());
app.use(identityHeaders);

const key = (id) => `opportunity-${id}`;

app.get('/health', (req, res) =>
  res.json({ status: 'UP', service: SERVICE, version: APP_VERSION, instance: INSTANCE }));

app.get('/opportunities', async (req, res, next) => {
  try {
    const { value: keys } = await dapr.getState(INDEX_KEY);
    const items = await dapr.bulkGet(keys || []);
    res.json(items.sort((a, b) => b.createdAt.localeCompare(a.createdAt)));
  } catch (err) { next(err); }
});

app.post('/opportunities', async (req, res, next) => {
  try {
    const { customerId, title, amount } = req.body || {};
    if (!UUID_RE.test(customerId || '') || !title || !(Number(amount) >= 0)) {
      return res.status(400).json({ error: 'customerId (uuid), title et amount (>= 0) sont requis' });
    }

    // ---- Lien SYNCHRONE : l'opportunité ne peut être créée que si le client existe ----
    let response;
    try {
      response = await dapr.invoke('customer-service', `customers/${customerId}`, { timeoutMs: 3000 });
    } catch (err) {
      log.warn('customer-service injoignable', { error: err.message });
      return res.status(503).json({ error: 'customer-service injoignable (appel synchrone)', detail: err.message });
    }
    if (response.status === 404) return res.status(400).json({ error: 'client inexistant' });
    if (!response.ok) {
      log.warn('customer-service en erreur', { status: response.status });
      return res.status(503).json({ error: `customer-service a répondu HTTP ${response.status}` });
    }
    const customer = await response.json();

    const now = new Date().toISOString();
    const opportunity = {
      id: crypto.randomUUID(),
      customerId,
      customerName: customer.name,
      title: String(title).slice(0, 120),
      amount: Number(amount),
      stage: 'PROSPECT',
      createdAt: now,
      updatedAt: now,
    };
    await dapr.saveState(key(opportunity.id), opportunity);
    await dapr.updateWithEtag(INDEX_KEY, (keys) => [...(keys || []), key(opportunity.id)]);
    log.info('opportunité créée', { id: opportunity.id, amount: opportunity.amount });

    // ---- Lien ASYNCHRONE ----
    await dapr.publish('opportunity-created', opportunity);
    res.status(201).json(opportunity);
  } catch (err) { next(err); }
});

// v1.2.0 : PATCH /opportunities/{id} {stage} (forme REST, 2 segments). L'ancienne route /stage
// (3 segments) est conservée pour compatibilité, mais l'ACL Dapr 1.19 ne sait pas l'autoriser
// finement (refus 403 mesuré pour tous les motifs testés).
app.patch(['/opportunities/:id', '/opportunities/:id/stage'], async (req, res, next) => {
  try {
    const { stage } = req.body || {};
    if (!UUID_RE.test(req.params.id)) return res.status(400).json({ error: 'id invalide' });
    if (!STAGES.includes(stage)) return res.status(400).json({ error: `stage doit être parmi ${STAGES.join(', ')}` });

    const { value: current, etag } = await dapr.getState(key(req.params.id));
    if (!current) return res.status(404).json({ error: 'opportunité introuvable' });
    if (current.stage === 'WON' || current.stage === 'LOST') {
      return res.status(409).json({ error: `opportunité déjà clôturée (${current.stage})` });
    }

    const updated = { ...current, stage, updatedAt: new Date().toISOString() };
    if (!(await dapr.saveState(key(current.id), updated, etag))) {
      return res.status(409).json({ error: 'modification concurrente, réessayez' });
    }
    log.info('changement d\'étape', { id: current.id, from: current.stage, to: stage });

    if (stage === 'WON') await dapr.publish('opportunity-won', updated);
    res.json(updated);
  } catch (err) { next(err); }
});

app.use((err, req, res, next) => {
  log.error('erreur interne', { error: err.message });
  res.status(500).json({ error: 'erreur interne', detail: err.message });
});

const server = app.listen(PORT, () => log.info(`démarré sur le port ${PORT}`, { version: APP_VERSION }));
gracefulShutdown(server, log);
