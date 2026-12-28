"""Injection de pannes contrôlée (phase 6) : latence, erreurs aléatoires, crash avant publication.

Pilotée par un serveur d'administration sur un port séparé (9000), non déclaré au sidecar Dapr ni
exposé par un Service : seul un opérateur ayant accès au pod (kubectl exec) peut l'activer.
  GET  http://localhost:9000/chaos            -> configuration courante
  POST http://localhost:9000/chaos  {"delayMs": 2000, "errorRate": 0.3, "crashBeforePublish": false}
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

config = {"delayMs": 0, "errorRate": 0.0, "crashBeforePublish": False}


class _Handler(BaseHTTPRequestHandler):
    def _reply(self, code=200):
        body = json.dumps(config).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        update = json.loads(self.rfile.read(length) or b"{}")
        config["delayMs"] = max(0, int(update.get("delayMs", 0)))
        config["errorRate"] = min(1.0, max(0.0, float(update.get("errorRate", 0))))
        config["crashBeforePublish"] = bool(update.get("crashBeforePublish", False))
        self._reply()

    def log_message(self, *args):
        pass


def start_admin_server():
    port = int(os.getenv("ADMIN_PORT", "9000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
