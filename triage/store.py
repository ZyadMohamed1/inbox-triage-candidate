"""Tiny JSON-file store for tickets, triage results and review decisions.

A single process with a lock, flushed to disk on every write. Fine for one
review team on one box; see README for what would replace it.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .schema import CATEGORIES, PRIORITIES


class Store:
    def __init__(self, path: Path, tickets: list[dict]):
        self.path = path
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        saved = {}
        if path.exists():
            try:
                saved = json.loads(path.read_text()).get("items", {})
            except (json.JSONDecodeError, OSError):
                saved = {}
        for t in tickets:
            prev = saved.get(t["id"], {})
            self._items[t["id"]] = {
                "ticket": t,
                "triage": prev.get("triage"),
                "review": prev.get("review") or {"status": "pending"},
            }

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"items": self._items}, indent=1, ensure_ascii=False))
        os.replace(tmp, self.path)

    def list(self) -> list[dict]:
        with self._lock:
            return [json.loads(json.dumps(v)) for v in self._items.values()]

    def get(self, ticket_id: str) -> dict | None:
        with self._lock:
            item = self._items.get(ticket_id)
            return json.loads(json.dumps(item)) if item else None

    def pending_triage(self) -> list[dict]:
        with self._lock:
            return [v["ticket"] for v in self._items.values() if v["triage"] is None]

    def set_triage(self, ticket_id: str, triage: dict) -> None:
        with self._lock:
            item = self._items[ticket_id]
            item["triage"] = triage
            # A fresh triage invalidates an earlier decision.
            item["review"] = {"status": "pending"}
            self._flush()

    def review(self, ticket_id: str, action: str, *, reply: str | None = None,
               category: str | None = None, priority: str | None = None,
               note: str = "") -> dict:
        if action not in ("approve", "reject", "reset"):
            raise ValueError("action must be approve, reject or reset")
        if category is not None and category not in CATEGORIES:
            raise ValueError(f"category must be one of {CATEGORIES}")
        if priority is not None and priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {PRIORITIES}")
        with self._lock:
            item = self._items.get(ticket_id)
            if item is None:
                raise KeyError(ticket_id)
            if action == "reset":
                item["review"] = {"status": "pending"}
            else:
                t = item["triage"] or {}
                if action == "approve" and not (reply or t.get("suggested_reply", "")).strip():
                    raise ValueError("cannot approve an empty reply")
                item["review"] = {
                    "status": "approved" if action == "approve" else "rejected",
                    "final_reply": reply if reply is not None else t.get("suggested_reply"),
                    "final_category": category or t.get("category"),
                    "final_priority": priority or t.get("priority"),
                    "reply_edited": reply is not None and reply != t.get("suggested_reply"),
                    "note": note,
                    "reviewed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            self._flush()
            return json.loads(json.dumps(item))
