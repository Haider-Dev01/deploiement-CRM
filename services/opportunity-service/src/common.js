// Éléments communs aux services Node : logs JSON, en-têtes d'identité, arrêt propre.
const os = require('os');
const { currentTraceId } = require('./trace');

const APP_VERSION = process.env.APP_VERSION || '1.0.0';
const INSTANCE = os.hostname();

function createLogger(service) {
  const write = (level) => (msg, extra = {}) =>
    console.log(JSON.stringify({ ts: new Date().toISOString(), level, service, msg, traceId: currentTraceId(), ...extra }));
  return { info: write('info'), warn: write('warn'), error: write('error') };
}

// Permet de voir quel pod / quelle version a répondu (démo réplicas et rolling update)
function identityHeaders(req, res, next) {
  res.set('X-Instance', INSTANCE);
  res.set('X-Version', APP_VERSION);
  next();
}

// SIGTERM est envoyé par Kubernetes avant l'arrêt d'un pod : on termine les requêtes en cours
function gracefulShutdown(server, log) {
  process.on('SIGTERM', () => {
    log.info('SIGTERM reçu, arrêt propre');
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(1), 10000).unref();
  });
}

module.exports = { APP_VERSION, INSTANCE, createLogger, identityHeaders, gracefulShutdown };
