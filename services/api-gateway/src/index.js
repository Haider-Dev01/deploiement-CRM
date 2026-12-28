// api-gateway : point d'entrée unique du CRM.
// - Sert l'interface web (public/).
// - Route /api/<ressource> vers le bon microservice via Dapr service invocation (SYNCHRONE).
const express = require('express');
const path = require('path');
const crypto = require('crypto');
const dapr = require('./dapr');
const { traceMiddleware } = require('./trace');
const { APP_VERSION, INSTANCE, createLogger, gracefulShutdown } = require('./common');

const SERVICE = 'api-gateway';
const PORT = process.env.PORT || 3000;
const UPSTREAM_TIMEOUT_MS = Number(process.env.UPSTREAM_TIMEOUT_MS || 5000);

// Table de routage : ressource publique -> app-id Dapr
const ROUTES = {
  customers: 'customer-service',
  opportunities: 'opportunity-service',
  notifications: 'notification-service',
  stats: 'analytics-service',
};

const ADMIN_PORT = process.env.ADMIN_PORT || 9000;
const DRAIN_SECONDS = Number(process.env.DRAIN_SECONDS || 20);

const log = createLogger(SERVICE);
const app = express();
app.disable('x-powered-by');   // ne pas révéler la technologie du serveur
app.use(traceMiddleware);

// En-têtes de sécurité HTTP (v1.4.0, phase 7)
app.use((req, res, next) => {
  res.set({
    'X-Content-Type-Options': 'nosniff',          // pas d'interprétation abusive du type MIME
    'X-Frame-Options': 'DENY',                     // anti-clickjacking (pas d'affichage dans une iframe)
    'Referrer-Policy': 'no-referrer',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
    // L'interface (fichier unique) contient du CSS/JS en ligne : 'unsafe-inline' est assumé ;
    // tout le reste (scripts externes, frames, envoi de formulaires ailleurs) est interdit.
    'Content-Security-Policy': "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
  });
  next();
});
app.use(express.json());

// Drainage (v1.1.1) : avant l'arrêt du pod, on demande aux clients de fermer leur connexion
// keep-alive. Sinon une connexion TCP déjà établie reste collée à l'ancien pod via kube-proxy.
let draining = false;
app.use((req, res, next) => {
  res.set('X-Gateway-Instance', INSTANCE);
  res.set('X-Gateway-Version', APP_VERSION);
  if (draining) res.set('Connection', 'close');
  next();
});

app.get('/health', (req, res) =>
  res.json({ status: 'UP', service: SERVICE, version: APP_VERSION, instance: INSTANCE }));

app.get('/api/info', (req, res) => res.json({ service: SERVICE, version: APP_VERSION, instance: INSTANCE }));

// Santé de tous les services, vue depuis la gateway (utile pour la démo de pannes)
app.get('/api/health', async (req, res) => {
  const entries = await Promise.all(Object.values(ROUTES).map(async (appId) => {
    const started = Date.now();
    try {
      const r = await dapr.invoke(appId, 'health', { timeoutMs: 2000 });
      return [appId, { status: r.ok ? 'UP' : `HTTP ${r.status}`, ...(r.ok ? await r.json() : {}), latencyMs: Date.now() - started }];
    } catch (err) {
      return [appId, { status: 'DOWN', error: err.message, latencyMs: Date.now() - started }];
    }
  }));
  res.json(Object.fromEntries(entries));
});

app.all(/^\/api\/(customers|opportunities|notifications|stats)(\/.*)?$/, async (req, res) => {
  const [resource, rest = ''] = [req.params[0], req.params[1]];
  const appId = ROUTES[resource];
  const query = req.originalUrl.includes('?') ? req.originalUrl.slice(req.originalUrl.indexOf('?')) : '';
  const method = `${resource}${rest === '/' ? '' : rest}${query}`;
  const hasBody = ['POST', 'PUT', 'PATCH'].includes(req.method);
  const started = Date.now();

  try {
    // Idempotency-Key (v1.3.0) : une clé unique par requête utilisateur d'écriture. Si Dapr réessaie
    // l'appel, la clé est identique et le service ne crée pas de doublon. Celle du client est conservée.
    const headers = hasBody ? { 'Idempotency-Key': req.get('Idempotency-Key') || crypto.randomUUID() } : {};
    const upstream = await dapr.invoke(appId, method, {
      httpMethod: req.method,
      body: hasBody ? req.body : undefined,
      headers,
      timeoutMs: UPSTREAM_TIMEOUT_MS,
    });
    const text = await upstream.text();
    for (const h of ['content-type', 'x-instance', 'x-version']) {
      if (upstream.headers.get(h)) res.set(h, upstream.headers.get(h));
    }
    const traceId = (upstream.headers.get('traceparent') || '').split('-')[1];
    log.info('requête relayée', { method: req.method, appId, path: method, status: upstream.status, ms: Date.now() - started, ...(traceId && { traceId }) });
    res.status(upstream.status).send(text);
  } catch (err) {
    log.warn('service injoignable', { appId, path: method, error: err.message, ms: Date.now() - started });
    res.status(502).json({ error: `${appId} injoignable`, detail: err.message });
  }
});

app.use(express.static(path.join(__dirname, '..', 'public')));

const server = app.listen(PORT, () => log.info(`démarré sur le port ${PORT}`, { version: APP_VERSION }));
gracefulShutdown(server, log);

// Port d'administration interne (non exposé par le Service) : appelé par le hook preStop de Kubernetes
const admin = express();
admin.get('/drain', (req, res) => {
  draining = true;
  server.closeIdleConnections();
  log.info(`drainage démarré pour ${DRAIN_SECONDS} s`);
  setTimeout(() => res.send('drained'), DRAIN_SECONDS * 1000);
});
admin.listen(ADMIN_PORT);
