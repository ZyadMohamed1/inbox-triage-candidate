"""The triage pipeline: guardrails -> LLM (validate, repair, retry) -> fallback.

Every ticket gets a well-formed result, whatever the model does. How the result
was produced (`source`, `attempts`, `errors`) travels with it so reviewers and
the eval can see when the model misbehaved.

Two layouts (TRIAGE_TWO_STAGE):
  * single-stage: one call returns classification, summary and reply;
  * two-stage: a short classification call, then a reply call conditioned on it.

Confidence is the model's self-report, discounted by signals we can observe:
repairs, coercions, a disagreeing second sample, an independent keyword
classifier that disagrees, and an uncorroborated "security" label.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field, replace

from . import guardrails, language, priority
from .llm import ChatClient, LLMError
from .prompt import (build_classify_messages, build_messages, build_reply_messages,
                     repair_message)
from .schema import ALL_FIELDS, CLASSIFY_FIELDS, REPLY_FIELDS, json_schema, validate

log = logging.getLogger("triage")

ESCALATING_FLAGS = {"prompt_injection", "security_report", "legal_request",
                    "unsafe_reply_blocked", "reply_promises_refund",
                    "reply_requested_sensitive_data", "reply_language_mismatch"}
DISAGREEMENT_CONFIDENCE_CAP = 0.45

# Independent keyword classifier. Used (a) as a cross-check on the model's
# category and (b) as the fallback when the model fails every attempt. Generic
# support-domain vocabulary, ordered from most to least specific.
_RULES = [
    ("security", r"vulnerab|hack|breach|unauthori[sz]ed|phish"),
    ("billing", r"charg|refund|invoice|bill|payment|subscription|plan|price|pricing|card"),
    ("account", r"log ?in|password|locked out|invite|account|sso|2fa"),
    ("bug", r"error|crash|broken|bug|doesn'?t work|not working|fail|503|500|slow|down"),
    ("feature_request", r"feature|could you add|would be (great|nice)|support for|is there a way"),
]


def rule_category(ticket: dict) -> str:
    """Keyword category, or "other" when no rule fires (= abstain)."""
    text = guardrails.ticket_text(ticket).lower()
    for cat, pat in _RULES:
        if re.search(pat, text):
            return cat
    return "other"


fallback_category = rule_category  # backwards-compatible name


@dataclass
class Options:
    max_attempts: int = 3
    escalate_below: float = 0.6
    api_key: str = ""
    consistency_check: bool = False
    rule_crosscheck: bool = True
    two_stage: bool = False
    priority_mode: str = "model"  # "model" | "rules" (rules need two_stage); app default: rules


def options_from(settings) -> Options:
    return Options(max_attempts=settings.llm_max_attempts,
                   escalate_below=settings.escalate_below,
                   api_key=settings.llm_api_key,
                   consistency_check=settings.consistency_check,
                   rule_crosscheck=settings.rule_crosscheck,
                   two_stage=settings.two_stage,
                   priority_mode=settings.priority_mode)


@dataclass
class Answer:
    data: dict | None
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    coercions: list[str] = field(default_factory=list)


def _ask(client: ChatClient, messages: list[dict], fields: tuple, *, max_attempts: int,
         rationale: bool = True, signals: bool = False, ticket_id: str = "") -> Answer:
    """Call the model until its output validates for `fields`, repairing in between."""
    keys = ((("rationale",) if rationale else ()) + (("signals",) if signals else ())
            + tuple(fields))
    schema = json_schema(fields, rationale=rationale, signals=signals)
    base, errors = messages, []
    for attempt in range(1, max_attempts + 1):
        try:
            # Small temperature bump on retries so we don't get the same bad output.
            raw = client.chat(messages, temperature=0.0 if attempt == 1 else 0.3,
                              schema=schema)
        except LLMError as e:
            errors.append(f"attempt {attempt}: {e}")
            log.warning("ticket %s: %s", ticket_id, e)
            continue
        v = validate(raw, fields)
        if v.data is not None:
            return Answer(v.data, attempt, errors, v.coercions)
        errors.append(f"attempt {attempt}: " + "; ".join(v.errors))
        log.info("ticket %s attempt %d invalid: %s", ticket_id, attempt, v.errors)
        # Show the model its own bad output and what was wrong with it.
        messages = base + [{"role": "assistant", "content": (raw or "")[:2000]},
                           repair_message(v.errors, keys)]
    return Answer(None, max_attempts, errors)


def _second_opinion(client: ChatClient, messages: list[dict], fields: tuple,
                    signals: bool = False) -> dict | None:
    """One extra sample at higher temperature; None if it fails or is invalid."""
    try:
        raw = client.chat(messages, temperature=0.8,
                          schema=json_schema(fields, signals=signals))
    except LLMError:
        return None
    return validate(raw, fields).data


def _rule_priority(data: dict, flags: list[str]) -> tuple[str, str] | None:
    """(priority, reason) derived from extracted signals, or None if unusable."""
    if not data.get("signals"):
        return None
    return priority.derive(data["signals"], flags)


def _finalize(ticket: dict, result: dict, *, source: str, flags: list[str],
              notes: list[str], attempts: int, errors: list[str],
              started: float, opts: Options, extra_reasons: list[str] = ()) -> dict:
    result, gnotes = guardrails.apply(result, flags, opts.api_key)
    notes = notes + gnotes
    mm = language.mismatch(guardrails.ticket_text(ticket), result["suggested_reply"])
    if mm and result["suggested_reply"] not in guardrails.TEMPLATE_REPLIES:
        flags.append("reply_language_mismatch")
        notes.append(f"customer wrote in {language.LANG_NAMES[mm[0]]}, draft reply is in "
                     f"{language.LANG_NAMES[mm[1]]}")
    reasons = []
    if result["confidence"] < opts.escalate_below:
        reasons.append(f"confidence {result['confidence']:.2f} < {opts.escalate_below}")
    reasons += [f"flag: {f}" for f in flags if f in ESCALATING_FLAGS]
    if result["priority"] == "urgent":
        reasons.append("urgent priority")
    if source == "fallback":
        reasons.append("model output unusable; heuristic fallback")
    reasons += list(extra_reasons)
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
        "signals": result.get("signals"),
        "model_priority": result.get("model_priority"),
        "source": source,          # llm | llm_repaired | fallback | rule_empty
        "flags": flags,
        "notes": notes,
        "attempts": attempts,
        "errors": errors,
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


def _fallback_summary(ticket: dict) -> str:
    return (ticket.get("subject") or (ticket.get("body") or "")[:80] or "(no subject)").strip()


GENERIC_REPLY = ("Thanks for contacting us. We've received your message and a member of "
                 "the team will follow up shortly.")


def triage_ticket(ticket: dict, client: ChatClient, opts: Options | None = None,
                  **overrides) -> dict:
    opts = replace(opts or Options(), **overrides)
    started = time.monotonic()
    tid = ticket.get("id", "")
    flags = guardrails.detect_flags(ticket)

    if guardrails.is_empty(ticket):
        # Nothing to classify: don't spend a model call or invent a category.
        result = {"category": "other", "priority": "low",
                  "summary": "Message has no content; need details from the customer.",
                  "suggested_reply": guardrails.EMPTY_REPLY, "confidence": 0.3,
                  "rationale": "Empty body."}
        return _finalize(ticket, result, source="rule_empty", flags=flags, notes=[],
                         attempts=0, errors=[], started=started, opts=opts)

    rules = opts.two_stage and opts.priority_mode == "rules"
    if opts.two_stage:
        cls_messages = build_classify_messages(ticket, signals=rules)
        cls_fields = CLASSIFY_FIELDS
    else:
        cls_messages, cls_fields = build_messages(ticket), ALL_FIELDS
    cls = _ask(client, cls_messages, cls_fields, max_attempts=opts.max_attempts,
               signals=rules, ticket_id=tid)

    if cls.data is None:
        result = {"category": rule_category(ticket), "priority": "medium",
                  "summary": _fallback_summary(ticket), "suggested_reply": GENERIC_REPLY,
                  "confidence": 0.0, "rationale": "Automatic triage failed; keyword fallback."}
        return _finalize(ticket, result, source="fallback", flags=flags, notes=[],
                         attempts=cls.attempts, errors=cls.errors, started=started, opts=opts)

    data = dict(cls.data)
    notes = [f"coerced {c}" for c in cls.coercions]
    attempts, errors, reasons = cls.attempts, list(cls.errors), []

    def final_priority(d: dict) -> str:
        if rules:
            derived = _rule_priority(d, flags)
            if derived:
                return derived[0]
        return d["priority"]

    if rules:
        derived = _rule_priority(data, flags)
        data["model_priority"] = data["priority"]
        if derived is None:
            notes.append("signals unusable; kept the model's own priority")
        else:
            data["priority"] = derived[0]
            agree = "agrees" if derived[0] == data["model_priority"] else (
                f"model said {data['model_priority']}")
            notes.append(f"priority {derived[0]} by rule ({derived[1]}); {agree}")

    # The model's self-reported confidence is poorly calibrated; discount it by
    # what we can observe.
    conf = data["confidence"]
    if cls.attempts > 1:
        conf *= 0.85
    if cls.coercions:
        conf *= 0.9
    if opts.consistency_check:
        other = _second_opinion(client, cls_messages, cls_fields, signals=rules)
        if other is None:
            notes.append("self-consistency sample failed; not checked")
        elif (other["category"], final_priority(other)) != (data["category"], data["priority"]):
            conf = min(conf, DISAGREEMENT_CONFIDENCE_CAP)
            notes.append(f"self-consistency: second sample said "
                         f"{other['category']}/{final_priority(other)}")
        else:
            notes.append("self-consistency: second sample agreed")
    if opts.rule_crosscheck:
        rule = rule_category(ticket)
        if rule != "other" and rule != data["category"]:
            # Two independent classifiers disagree: worth a human look.
            conf = min(conf, DISAGREEMENT_CONFIDENCE_CAP)
            notes.append(f"keyword classifier says {rule}; confirm category")
    if data["category"] == "security" and not {"security_report", "prompt_injection"} & set(flags):
        # Security is high-stakes routing and small models over-use it. Without
        # corroboration in the text, hand it to a human.
        conf = min(conf, DISAGREEMENT_CONFIDENCE_CAP)
        notes.append("model said security but no security signal in the text; confirm routing")
    data["confidence"] = round(conf, 3)

    if opts.two_stage:
        rep = _ask(client, build_reply_messages(ticket, data["category"], data["priority"]),
                   REPLY_FIELDS, max_attempts=opts.max_attempts, rationale=False, ticket_id=tid)
        attempts += rep.attempts
        errors += rep.errors
        if rep.data is None:
            data.update(summary=_fallback_summary(ticket), suggested_reply=GENERIC_REPLY)
            reasons.append("reply generation failed; generic reply used")
        else:
            data.update(summary=rep.data["summary"], suggested_reply=rep.data["suggested_reply"])
            notes += [f"coerced {c}" for c in rep.coercions]
        repaired = cls.attempts > 1 or rep.attempts > 1
    else:
        repaired = cls.attempts > 1

    return _finalize(ticket, data, source="llm_repaired" if repaired else "llm", flags=flags,
                     notes=notes, attempts=attempts, errors=errors, started=started,
                     opts=opts, extra_reasons=reasons)


PREDICTION_KEYS = ("id", "category", "priority", "summary", "suggested_reply",
                   "confidence", "escalate")


def to_prediction(outcome: dict) -> dict:
    """The public shape required in eval/results.json."""
    return {k: outcome[k] for k in PREDICTION_KEYS}
