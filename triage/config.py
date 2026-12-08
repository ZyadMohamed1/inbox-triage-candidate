"""Runtime configuration.

Only three variables are expected from the environment (LLM_BASE_URL, LLM_MODEL,
LLM_API_KEY). Everything else has a working default so the app boots with nothing
but those set -- and even those default to a local Ollama.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_timeout_s: float
    llm_max_attempts: int  # total attempts per ticket, including the first
    llm_json_mode: str  # "json_object" | "none"
    escalate_below: float  # confidence threshold for escalation
    consistency_check: bool  # spend one extra model call per ticket to check agreement
    tickets_path: Path
    labels_path: Path
    store_path: Path
    eval_dir: Path
    eval_concurrency: int
    host: str
    port: int


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        llm_base_url=env.get("LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/"),
        llm_model=env.get("LLM_MODEL", "llama3.2:3b"),
        # Ollama ignores the key, but OpenAI-compatible servers want *something*.
        llm_api_key=env.get("LLM_API_KEY", "ollama"),
        llm_timeout_s=_float("LLM_TIMEOUT_S", 120.0),
        llm_max_attempts=max(1, _int("LLM_MAX_ATTEMPTS", 3)),
        llm_json_mode=env.get("LLM_JSON_MODE", "json_object"),
        escalate_below=_float("TRIAGE_ESCALATE_BELOW", 0.6),
        consistency_check=env.get("TRIAGE_CONSISTENCY_CHECK", "1") not in ("0", "false", "no"),
        tickets_path=Path(env.get("TICKETS_PATH", ROOT / "data" / "tickets.json")),
        labels_path=Path(env.get("LABELS_PATH", ROOT / "data" / "labels.json")),
        store_path=Path(env.get("STORE_PATH", ROOT / "var" / "store.json")),
        eval_dir=Path(env.get("EVAL_DIR", ROOT / "eval")),
        eval_concurrency=max(1, _int("EVAL_CONCURRENCY", 2)),
        host=env.get("HOST", "127.0.0.1"),
        port=_int("PORT", 8000),
    )
