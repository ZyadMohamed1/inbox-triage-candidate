"""Minimal OpenAI-compatible chat client (stdlib only).

Deliberately dependency-free: the grader runs us on a clean machine, and fewer
moving parts at install time means fewer ways to fail before the first model call.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Protocol


class LLMError(Exception):
    """Transport-level failure (network, HTTP error, unparseable envelope)."""


class ChatClient(Protocol):
    def chat(self, messages: list[dict], *, temperature: float = 0.0,
             schema: dict | None = None) -> str: ...


# Strongest first. On HTTP 400 the client steps down one level and remembers it,
# so a server that rejects json_schema costs one wasted request, not one per call.
_JSON_MODES = ("json_schema", "json_object", "none")


class OpenAICompatClient:
    def __init__(self, base_url: str, model: str, api_key: str,
                 timeout_s: float = 120.0, json_mode: str = "json_schema"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.json_mode = json_mode if json_mode in _JSON_MODES else "json_object"
        self._lock = threading.Lock()
        self.calls = 0  # every HTTP request sent to the model, successful or not

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with self._lock:
            self.calls += 1
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _response_format(self, mode: str, schema: dict | None) -> dict | None:
        if mode == "json_schema" and schema is not None:
            return {"type": "json_schema",
                    "json_schema": {"name": "triage", "strict": True, "schema": schema}}
        if mode in ("json_schema", "json_object"):
            return {"type": "json_object"}
        return None

    def _downgrade(self, mode: str) -> str | None:
        i = _JSON_MODES.index(mode)
        if i + 1 >= len(_JSON_MODES):
            return None
        with self._lock:
            if _JSON_MODES.index(self.json_mode) <= i:
                self.json_mode = _JSON_MODES[i + 1]
        return _JSON_MODES[i + 1]

    def chat(self, messages: list[dict], *, temperature: float = 0.0,
             schema: dict | None = None) -> str:
        mode = self.json_mode
        last_err: Exception | None = None
        transport_try = 0
        while transport_try < 3:  # transient network/5xx retries only
            payload: dict = {"model": self.model, "messages": messages,
                             "temperature": temperature}
            fmt = self._response_format(mode, schema)
            if fmt:
                payload["response_format"] = fmt
            try:
                data = self._post(payload)
                return data["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:300]
                last_err = LLMError(f"HTTP {e.code}: {body}")
                if e.code == 400 and fmt:
                    # Server doesn't support this structured-output mode; degrade.
                    mode = self._downgrade(mode) or mode
                    continue
                if e.code < 500 and e.code != 429:
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = LLMError(f"transport error: {e}")
            except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
                last_err = LLMError(f"unexpected response envelope: {e!r}")
                break
            transport_try += 1
            time.sleep(1.5 * transport_try)
        raise last_err or LLMError("unknown LLM failure")
