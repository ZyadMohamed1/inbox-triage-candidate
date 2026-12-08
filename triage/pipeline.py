"""The triage pipeline: guardrails -> LLM (validate, repair, retry) -> fallback.

Every ticket gets a well-formed result, whatever the model does. How the result
was produced (`source`, `attempts`, `errors`) travels with it so reviewers and
the eval can see when the model misbehaved.
"""
from __future__ import annotations

import logging
import re
import time

from . import guardrails
from .llm import ChatClient, LLMError
from .prompt import build_messages, repair_message
from .schema import validate

log = logging.getLogger("triage")

ESCALATING_FLAGS = {"prompt_injection", "security_report", "legal_request",
                    "unsafe_reply_blocked", "reply_promises_refund",
                    "reply_requested_sensitive_data"}
DISAGREEMENT_CONFIDENCE_CAP = 0.45

# Used only when the model fails every attempt. Deliberately crude, and its
# results are marked confidence 0 so they always go to a human.
_FALLBACK_RULES = [
    ("security", r"vulnerab|hack|breach|unauthori[sz]ed|phish"),
    ("billing", r"charg|refund|invoice|bill|payment|subscription|plan|price|pricing|card"),
    ("account", r"log ?in|password|locked out|invite|account|sso|2fa"),
    ("bug", r"error|crash|broken|bug|doesn'?t work|not working|fail|503|500|slow|down"),
    ("feature_request", r"feature|could you add|would be (great|nice)|support for|is there a way"),
]


def fallback_category(ticket: dict) -> str:
    text = guardrails.ticket_text(ticket).lower()
    for cat, pat in _FALLBACK_RULES:
        if re.search(pat, text):
            return cat
    return "other"


def _finalize(ticket: dict, result: dict, *, source: str, flags: list[str],
              notes: list[str], attempts: int, errors: list[str],
              started: float, escalate_below: float, api_key: str) -> dict:
    result, gnotes = guardrails.apply(result, flags, api_key)
    notes = notes + gnotes
    reasons = []
    if result["confidence"] < escalate_below:
        reasons.append(f"confidence {result['confidence']:.2f} < {escalate_below}")
    reasons += [f"flag: {f}" for f in flags if f in ESCALATING_FLAGS]
    if result["priority"] == "urgent":
        reasons.append("urgent priority")
    if source == "fallback":
        reasons.append("model output unusable; heuristic fallback")
    return {
        "id": ticket.get("id"),
        "category": result["category"],
        "priority": result["priority"],
        "summary": result["summary"],
        "suggested_reply": result["suggested_reply"],
        "confidence": round(float(result["confidence"]), 3),
        "escalate": bool(reasons),
        "escalate_reasons": reasons,
        "rationale": result.get("rationale", ""),
        "source": source,          # llm | llm_repaired | fallback | rule_empty
        "flags": flags,
        "notes": notes,
        "attempts": attempts,
        "errors": errors,
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


def _second_opinion(client: ChatClient, messages: list[dict]) -> dict | None:
    """One extra sample at higher temperature; None if it fails or is invalid."""
    try:
        v = validate(client.chat(messages, temperature=0.8))
    except LLMError:
        return None
    return v.data


def triage_ticket(ticket: dict, client: ChatClient, *, max_attempts: int = 3,
                  escalate_below: float = 0.6, api_key: str = "",
                  consistency_check: bool = False) -> dict:
    started = time.monotonic()
    flags = guardrails.detect_flags(ticket)
    common = dict(started=started, escalate_below=escalate_below, api_key=api_key)

    if guardrails.is_empty(ticket):
        # Nothing to classify: don't spend a model call or invent a category.
        result = {"category": "other", "priority": "low",
                  "summary": "Message has no content; need details from the customer.",
                  "suggested_reply": guardrails.EMPTY_REPLY, "confidence": 0.3,
                  "rationale": "Empty body."}
        return _finalize(ticket, result, source="rule_empty", flags=flags, notes=[],
                         attempts=0, errors=[], **common)

    messages = build_messages(ticket)
    errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        try:
            # Small temperature bump on retries so we don't get the same bad output.
            raw = client.chat(messages, temperature=0.0 if attempt == 1 else 0.3)
        except LLMError as e:
            errors.append(f"attempt {attempt}: {e}")
            log.warning("ticket %s: %s", ticket.get("id"), e)
            continue
        v = validate(raw)
        if v.data is not None:
            data = v.data
            notes = [f"coerced {c}" for c in v.coercions]
            # The model's self-reported confidence is poorly calibrated; at least
            # discount it when we had to fix up or re-ask for its output.
            conf = data["confidence"]
            if attempt > 1:
                conf *= 0.85
            if v.coercions:
                conf *= 0.9
            if consistency_check:
                # The model's stated confidence barely varies (it says ~0.9 for
                # almost everything), so check agreement with a second sample.
                other = _second_opinion(client, build_messages(ticket))
                if other is None:
                    notes.append("self-consistency sample failed; not checked")
                elif (other["category"], other["priority"]) != (data["category"], data["priority"]):
                    conf = min(conf, DISAGREEMENT_CONFIDENCE_CAP)
                    notes.append(f"self-consistency: second sample said "
                                 f"{other['category']}/{other['priority']}")
                else:
                    notes.append("self-consistency: second sample agreed")
            if data["category"] == "security" and not {"security_report", "prompt_injection"} & set(flags):
                # Security is high-stakes routing and the 3B model over-uses it
                # (e.g. for outages). Without corroboration, hand it to a human.
                conf = min(conf, DISAGREEMENT_CONFIDENCE_CAP)
                notes.append("model said security but no security signal in the text; "
                             "confirm routing")
            data["confidence"] = round(conf, 3)
            return _finalize(ticket, data, source="llm" if attempt == 1 else "llm_repaired",
                             flags=flags, notes=notes, attempts=attempt, errors=errors,
                             **common)
        errors.append(f"attempt {attempt}: " + "; ".join(v.errors))
        log.info("ticket %s attempt %d invalid: %s", ticket.get("id"), attempt, v.errors)
        # Show the model its own bad output and what was wrong with it.
        messages = build_messages(ticket) + [
            {"role": "assistant", "content": (raw or "")[:2000]},
            repair_message(v.errors),
        ]

    category = fallback_category(ticket)
    result = {
        "category": category, "priority": "medium",
        "summary": (ticket.get("subject") or (ticket.get("body") or "")[:80]
                    or "(no subject)").strip(),
        "suggested_reply": ("Thanks for contacting us. We've received your message and a "
                            "member of the team will follow up shortly."),
        "confidence": 0.0,
        "rationale": "Automatic triage failed; keyword fallback.",
    }
    return _finalize(ticket, result, source="fallback", flags=flags, notes=[],
                     attempts=max_attempts, errors=errors, **common)


PREDICTION_KEYS = ("id", "category", "priority", "summary", "suggested_reply",
                   "confidence", "escalate")


def to_prediction(outcome: dict) -> dict:
    """The public shape required in eval/results.json."""
    return {k: outcome[k] for k in PREDICTION_KEYS}
