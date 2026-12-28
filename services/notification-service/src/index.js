// notification-service : consommateur ASYNCHRONE (Dapr pub/sub).
// Simule l'envoi d'e-mails à l'équipe commerciale lors des événements métier.
const express = require('express');
const dapr = require('./dapr');
const { traceMiddleware } = require('./trace');
const { APP_VERSION, INSTANCE, createLogger, identityHeaders, gracefulShutdown } = require('./common');

const SERVICE = 'notification-service';
const PORT = process.env.PORT || 3000;
const INDEX_KEY = 'notifications-index';
const DLQ_INDEX_KEY = 'dead-letters-index';
const DLQ_TOPIC = 'notifications-dead-letter';
const MAX_KEPT = 100;

// Injection de pannes (phase 6), pilotée par le port d'administration 9000 (non exposé) :
// errorRate = part des messages en échec (fournisseur d'e-mail indisponible simulé).
// Un client dont le nom contient "POISON" échoue TOUJOURS : message empoisonné.
const chaos = { errorRate: 0 };

const log = createLogger(SERVICE);
const app = express();
app.use(traceMiddleware);
// Dapr livre les messages au format CloudEvents (content-type application/cloudevents+json)
app.use(express.json({ type: ['application/json', 'application/cloudevents+json'] }));
app.use(identityHeaders);

// Champs obligatoires par topic : un message incomplet est rejeté (DROP), jamais transformé
// en notification "undefined"
const REQUIRED = {
  'customer-created': ['id', 'name', 'email'],
  'opportunity-won': ['id', 'title', 'customerName', 'amount'],
};

// Lecteur tolérant : la donnée peut arriver en objet (publication directe) ou en chaîne JSON
// (projection de l'outbox Dapr)
function readData(event) {
  let data = event.data;
  if (typeof data === 'string') { try { data = JSON.parse(data); } catch { return null; } }
  return data && typeof data === 'object' ? data : null;
}

const MESSAGES = {
  'customer-created': (c) => `Nouveau client : ${c.name}${c.company ? ` (${c.company})` : ''} – ${c.email}`,
  'opportunity-won': (o) => `Vente gagnée : « ${o.title} » pour ${o.customerName} – ${o.amount} TND`,
};

// Abonnement programmatique : Dapr appelle cette route au démarrage pour connaître les topics.
// deadLetterTopic : après épuisement des réessais, le message est déplacé dans la DLQ (pas perdu,
// et ne bloque plus le flux).
app.get('/dapr/subscribe', (req, res) =>
  res.json([
    ...Object.keys(MESSAGES).map((topic) => ({
      pubsubname: dapr.PUBSUB,
      topic,
      route: `/events/${topic}`,
      deadLetterTopic: DLQ_TOPIC,
    })),
    { pubsubname: dapr.PUBSUB, topic: DLQ_TOPIC, route: '/dead-letter' },
  ]));

app.post('/events/:topic', async (req, res) => {
  const event = req.body || {};
  const build = MESSAGES[req.params.topic];
  const data = readData(event);
  const missing = build && data ? REQUIRED[req.params.topic].filter((f) => data[f] == null) : ['data'];
  if (!build || missing.length) {
    log.warn('message invalide rejeté (DROP)', { eventId: event.id, topic: req.params.topic, missing });
    return res.json({ status: 'DROP' });
  }

  const notifKey = `notification-${event.id}`;
  try {
    // Idempotence : la livraison est « at-least-once », un même événement peut arriver 2 fois
    const { value: already } = await dapr.getState(notifKey);
    if (already) {
      log.warn('événement déjà traité, ignoré', { eventId: event.id });
      return res.json({ status: 'SUCCESS' });
    }

    if (Math.random() < chaos.errorRate) throw new Error('fournisseur e-mail indisponible (panne injectée)');
    if (JSON.stringify(data).includes('POISON')) throw new Error('message empoisonné : données invalides');

    const notification = {
      id: event.id,
      topic: req.params.topic,
      channel: 'email (simulé)',
      message: build(data),
      createdAt: new Date().toISOString(),
    };
    await dapr.saveState(notifKey, notification);
    await dapr.updateWithEtag(INDEX_KEY, (keys) => [notifKey, ...(keys || [])].slice(0, MAX_KEPT));
    log.info(`📧 ${notification.message}`, { eventId: event.id, topic: req.params.topic });
    res.json({ status: 'SUCCESS' });
  } catch (err) {
    // RETRY : Dapr relivrera le message plus tard (pas de perte)
    log.error('traitement échoué, nouvelle tentative demandée', { eventId: event.id, error: err.message });
    res.json({ status: 'RETRY' });
  }
});

// DLQ : on conserve les messages en échec définitif pour analyse et rejeu manuel par un opérateur
app.post('/dead-letter', async (req, res) => {
  const event = req.body || {};
  const key = `dead-letter-${event.id}`;
  try {
    await dapr.saveState(key, { id: event.id, topic: event.topic, data: event.data, receivedAt: new Date().toISOString() });
    await dapr.updateWithEtag(DLQ_INDEX_KEY, (keys) => [...new Set([key, ...(keys || [])])].slice(0, MAX_KEPT));
    log.error('message déplacé en dead-letter', { eventId: event.id, originalTopic: event.topic });
    res.json({ status: 'SUCCESS' });
  } catch (err) {
    res.json({ status: 'RETRY' });
  }
});

app.get('/notifications/dead-letters', async (req, res, next) => {
  try {
    const { value: keys } = await dapr.getState(DLQ_INDEX_KEY);
    res.json(await dapr.bulkGet(keys || []));
  } catch (err) { next(err); }
});

app.get('/notifications', async (req, res, next) => {
  try {
    const { value: keys } = await dapr.getState(INDEX_KEY);
    res.json(await dapr.bulkGet(keys || []));
  } catch (err) { next(err); }
});

app.get('/health', (req, res) =>
  res.json({ status: 'UP', service: SERVICE, version: APP_VERSION, instance: INSTANCE }));

app.use((err, req, res, next) => {
  log.error('erreur interne', { error: err.message });
  res.status(500).json({ error: 'erreur interne', detail: err.message });
});

const server = app.listen(PORT, () => log.info(`démarré sur le port ${PORT}`, { version: APP_VERSION }));
gracefulShutdown(server, log);

const admin = express();
admin.use(express.json());
admin.get('/chaos', (req, res) => res.json(chaos));
admin.post('/chaos', (req, res) => {
  chaos.errorRate = Math.min(1, Math.max(0, Number(req.body?.errorRate) || 0));
  res.json(chaos);
});
admin.listen(process.env.ADMIN_PORT || 9000);
