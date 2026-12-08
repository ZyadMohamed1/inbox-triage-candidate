"""HTTP API + review-queue UI (stdlib only).

    python3 -m triage.server          # http://127.0.0.1:8000

GET  /api/tickets                     all tickets with triage + review state
GET  /api/status                      model + background-triage progress
POST /api/triage                      triage an arbitrary ticket JSON (stateless)
POST /api/tickets/<id>/retriage       re-run triage for one ticket
POST /api/tickets/<id>/review         {"action": "approve"|"reject"|"reset",
                                       "reply"?, "category"?, "priority"?, "note"?}
"""
from __future__ import annotations

import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import ROOT, load_settings
from .llm import OpenAICompatClient
from .pipeline import triage_ticket
from .store import Store

log = logging.getLogger("triage.server")
MAX_BODY = 64 * 1024
WEB_DIR = ROOT / "web"


class App:
    def __init__(self, settings, client=None, store: Store | None = None):
        self.s = settings
        self.client = client or OpenAICompatClient(
            settings.llm_base_url, settings.llm_model, settings.llm_api_key,
            settings.llm_timeout_s, settings.llm_json_mode)
        if store is None:
            tickets = json.loads(Path(settings.tickets_path).read_text())
            store = Store(Path(settings.store_path), tickets)
        self.store = store
        self.in_flight: set[str] = set()
        self._lock = threading.Lock()

    def triage(self, ticket: dict) -> dict:
        return triage_ticket(ticket, self.client, max_attempts=self.s.llm_max_attempts,
                             escalate_below=self.s.escalate_below,
                             api_key=self.s.llm_api_key,
                             consistency_check=self.s.consistency_check)

    def retriage(self, ticket_id: str) -> dict:
        item = self.store.get(ticket_id)
        if item is None:
            raise KeyError(ticket_id)
        with self._lock:
            self.in_flight.add(ticket_id)
        try:
            self.store.set_triage(ticket_id, self.triage(item["ticket"]))
        finally:
            with self._lock:
                self.in_flight.discard(ticket_id)
        return self.store.get(ticket_id)

    def start_background_triage(self) -> None:
        """Triage untriaged tickets one at a time so the UI fills in progressively."""
        def work():
            for t in self.store.pending_triage():
                try:
                    self.retriage(t["id"])
                except Exception:  # keep going; the ticket stays untriaged and retryable
                    log.exception("background triage failed for %s", t["id"])
        threading.Thread(target=work, daemon=True, name="triage-worker").start()

    def status(self) -> dict:
        items = self.store.list()
        return {"model": self.s.llm_model, "base_url": self.s.llm_base_url,
                "total": len(items),
                "triaged": sum(i["triage"] is not None for i in items),
                "in_flight": sorted(self.in_flight)}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "triage/1.0"

        def log_message(self, fmt, *args):
            log.info("%s - " + fmt, self.address_string(), *args)

        def _send(self, code: int, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _json_body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("request body too large")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send(200, (WEB_DIR / "index.html").read_bytes(),
                                  "text/html; charset=utf-8")
            if path == "/api/tickets":
                return self._send(200, app.store.list())
            if path == "/api/status":
                return self._send(200, app.status())
            if path == "/healthz":
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                body = self._json_body()
                if path == "/api/triage":
                    if not isinstance(body.get("body", ""), str) or \
                            not isinstance(body.get("subject", ""), str):
                        raise ValueError("subject and body must be strings")
                    return self._send(200, app.triage(body))
                m = re.fullmatch(r"/api/tickets/([\w\-]+)/(retriage|review)", path)
                if not m:
                    return self._send(404, {"error": "not found"})
                tid, op = m.groups()
                if op == "retriage":
                    return self._send(200, app.retriage(tid))
                return self._send(200, app.store.review(
                    tid, str(body.get("action", "")),
                    reply=body.get("reply"), category=body.get("category"),
                    priority=body.get("priority"), note=str(body.get("note", ""))[:500]))
            except KeyError:
                self._send(404, {"error": "unknown ticket"})
            except (ValueError, json.JSONDecodeError) as e:
                self._send(400, {"error": str(e)})
            except Exception as e:  # never leak a stack trace to the client
                log.exception("unhandled error")
                self._send(500, {"error": f"internal error: {type(e).__name__}"})

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()
    app = App(s)
    app.start_background_triage()
    httpd = ThreadingHTTPServer((s.host, s.port), make_handler(app))
    print(f"Review queue on http://{s.host}:{s.port}  (model {s.llm_model} @ {s.llm_base_url})",
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
