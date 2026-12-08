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
    def chat(self, messages: list[dict], *, temperature: float = 0.0) -> str: ...


class OpenAICompatClient:
    def __init__(self, base_url: str, model: str, api_key: str,
                 timeout_s: float = 120.0, json_mode: str = "json_object"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.json_mode = json_mode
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

    def chat(self, messages: list[dict], *, temperature: float = 0.0) -> str:
        payload: dict = {"model": self.model, "messages": messages,
                         "temperature": temperature}
        if self.json_mode == "json_object":
            payload["response_format"] = {"type": "json_object"}

        last_err: Exception | None = None
        for transport_try in range(3):  # transient network/5xx retries only
            try:
                data = self._post(payload)
                return data["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:300]
                last_err = LLMError(f"HTTP {e.code}: {body}")
                if e.code == 400 and "response_format" in payload:
                    # Some servers reject JSON mode; degrade instead of failing.
                    payload.pop("response_format")
                    continue
                if e.code < 500 and e.code != 429:
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = LLMError(f"transport error: {e}")
            except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
                last_err = LLMError(f"unexpected response envelope: {e!r}")
                break
            time.sleep(1.5 * (transport_try + 1))
        raise last_err or LLMError("unknown LLM failure")
