// Propagation du contexte de trace W3C (traceparent) : Dapr crée les spans, mais c'est à
// l'application de RELAYER l'en-tête reçu vers ses appels sortants, sinon la trace est coupée.
const { AsyncLocalStorage } = require('async_hooks');

const storage = new AsyncLocalStorage();
const HEADERS = ['traceparent', 'tracestate'];

// Middleware Express : mémorise le contexte de la requête entrante pour toute la durée du traitement
function traceMiddleware(req, res, next) {
  const ctx = {};
  for (const h of HEADERS) if (req.headers[h]) ctx[h] = req.headers[h];
  storage.run(ctx, next);
}

function traceHeaders() {
  return { ...(storage.getStore() || {}) };
}

// traceparent = 00-<trace-id 32 hex>-<span-id>-<flags>
function currentTraceId() {
  const tp = (storage.getStore() || {}).traceparent;
  return tp ? tp.split('-')[1] : undefined;
}

module.exports = { traceMiddleware, traceHeaders, currentTraceId };
