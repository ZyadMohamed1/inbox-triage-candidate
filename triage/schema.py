"""Output schema, plus tolerant parsing and strict validation of model output.

Policy: be lenient about *syntax* (code fences, prose around the JSON, "High" vs
"high", "80%") but strict about *semantics* (category/priority must land in the
allowed sets, summary/reply must be non-empty). Anything we had to coerce is
recorded so the pipeline can lower confidence accordingly.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

CATEGORIES = ("billing", "bug", "feature_request", "account", "security", "other")
PRIORITIES = ("low", "medium", "high", "urgent")
PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}

_CATEGORY_SYNONYMS = {
    "feature": "feature_request", "feature request": "feature_request",
    "feature-request": "feature_request", "enhancement": "feature_request",
    "payment": "billing", "payments": "billing", "invoice": "billing", "refund": "billing",
    "technical": "bug", "technical_issue": "bug", "outage": "bug", "incident": "bug",
    "login": "account", "access": "account", "account_access": "account",
    "spam": "other", "general": "other", "question": "other", "unknown": "other",
    "vulnerability": "security",
}
_PRIORITY_SYNONYMS = {
    "critical": "urgent", "p0": "urgent", "emergency": "urgent", "highest": "urgent",
    "p1": "high", "normal": "medium", "moderate": "medium", "p2": "medium",
    "p3": "low", "lowest": "low", "minor": "low",
}

MAX_SUMMARY_CHARS = 200
MAX_REPLY_CHARS = 2000


@dataclass
class Validated:
    data: dict | None
    errors: list[str] = field(default_factory=list)   # fatal: must re-ask the model
    coercions: list[str] = field(default_factory=list)  # fixed up, but worth noting


def extract_json_object(text: str) -> dict | None:
    """Return the first JSON object found in `text`, or None."""
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    # Fall back to scanning for a balanced {...} block (handles prose around JSON).
    start = s.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(s[start:i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        pass
                    break
        start = s.find("{", start + 1)
    return None


def _norm_token(v: object) -> str:
    return re.sub(r"\s+", " ", str(v).strip().lower())


def _enum(value: object, allowed: tuple, synonyms: dict, name: str, v: Validated):
    if value is None:
        v.errors.append(f"missing '{name}'")
        return None
    tok = _norm_token(value)
    if tok in allowed:
        return tok
    tok2 = tok.replace(" ", "_").replace("-", "_")
    if tok2 in allowed:
        v.coercions.append(f"{name}: {value!r} -> {tok2!r}")
        return tok2
    if tok in synonyms:
        v.coercions.append(f"{name}: {value!r} -> {synonyms[tok]!r}")
        return synonyms[tok]
    v.errors.append(f"'{name}' must be one of {list(allowed)}, got {value!r}")
    return None


def _confidence(value: object, v: Validated) -> float | None:
    if value is None:
        v.errors.append("missing 'confidence'")
        return None
    try:
        if isinstance(value, str):
            s = value.strip()
            c = float(s.rstrip("%")) / (100 if s.endswith("%") else 1)
        else:
            c = float(value)
    except (TypeError, ValueError):
        v.errors.append(f"'confidence' must be a number in [0,1], got {value!r}")
        return None
    if c != c:  # NaN
        v.errors.append("'confidence' is NaN")
        return None
    if 1.0 < c <= 100.0:  # model answered on a 0-100 scale
        v.coercions.append(f"confidence: {c} -> {c / 100}")
        c = c / 100
    if not 0.0 <= c <= 1.0:
        v.coercions.append(f"confidence: {c} clamped")
        c = min(1.0, max(0.0, c))
    return round(c, 3)


def _text(value: object, name: str, limit: int, v: Validated) -> str | None:
    if not isinstance(value, str) or not value.strip():
        v.errors.append(f"'{name}' must be a non-empty string")
        return None
    s = value.strip()
    if name == "summary":
        s = " ".join(s.split())  # one line
    if len(s) > limit:
        v.coercions.append(f"{name} truncated from {len(s)} chars")
        s = s[: limit - 1].rstrip() + "…"
    return s


CLASSIFY_FIELDS = ("category", "priority", "confidence")

# Observable facts the classifier extracts so priority can be derived by rule
# (see priority.py). Booleans plus one scope enum.
IMPACTS = ("none", "one_person", "team", "many_or_all")
SIGNAL_FLAGS = ("blocked", "production_down", "money_wrong", "security_risk",
                "deadline", "repeat_contact", "low_stakes")


def parse_signals(value: object) -> dict | None:
    """Tolerant parse of the signals object; None if unusable (never fatal)."""
    if not isinstance(value, dict):
        return None
    v = {re.sub(r"[\s-]+", "_", str(k).strip().lower()): x for k, x in value.items()}
    out = {}
    impact = _norm_token(v.get("impact", "")).replace(" ", "_")
    if impact not in IMPACTS:
        return None
    out["impact"] = impact
    for k in SIGNAL_FLAGS:
        x = v.get(k)
        if isinstance(x, bool):
            out[k] = x
        elif isinstance(x, str) and x.strip().lower() in ("true", "false", "yes", "no"):
            out[k] = x.strip().lower() in ("true", "yes")
        else:
            return None
    return out
REPLY_FIELDS = ("summary", "suggested_reply")
ALL_FIELDS = CLASSIFY_FIELDS + REPLY_FIELDS

_PARSERS = {
    "category": lambda val, v: _enum(val, CATEGORIES, _CATEGORY_SYNONYMS, "category", v),
    "priority": lambda val, v: _enum(val, PRIORITIES, _PRIORITY_SYNONYMS, "priority", v),
    "confidence": _confidence,
    "summary": lambda val, v: _text(val, "summary", MAX_SUMMARY_CHARS, v),
    "suggested_reply": lambda val, v: _text(val, "suggested_reply", MAX_REPLY_CHARS, v),
}


def validate(raw: str, fields: tuple = ALL_FIELDS) -> Validated:
    """Parse `raw` and validate the requested `fields` (plus optional rationale)."""
    obj = extract_json_object(raw)
    if obj is None:
        return Validated(None, ["output was not a JSON object"])
    # Accept case/spacing variants of keys ("Suggested Reply").
    obj = {re.sub(r"[\s-]+", "_", str(k).strip().lower()): val for k, val in obj.items()}
    v = Validated(None)
    out = {}
    for f in fields:
        out[f] = _PARSERS[f](obj.get(f), v)
    rationale = obj.get("rationale")
    out["rationale"] = " ".join(str(rationale).split())[:300] if rationale else ""
    out["signals"] = parse_signals(obj.get("signals"))
    if not v.errors:
        v.data = out
    return v


def json_schema(fields: tuple = ALL_FIELDS, rationale: bool = True,
                signals: bool = False) -> dict:
    """JSON Schema for constrained decoding (response_format=json_schema).

    Servers that honour it make out-of-enum values impossible; validate() still
    runs on every response because not every server honours it.
    """
    props = {
        "rationale": {"type": "string"},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "priority": {"type": "string", "enum": list(PRIORITIES)},
        "summary": {"type": "string"},
        "suggested_reply": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "signals": {
            "type": "object",
            "properties": {"impact": {"type": "string", "enum": list(IMPACTS)},
                           **{k: {"type": "boolean"} for k in SIGNAL_FLAGS}},
            "required": ["impact", *SIGNAL_FLAGS],
            "additionalProperties": False,
        },
    }
    keys = ((("rationale",) if rationale else ()) + (("signals",) if signals else ())
            + tuple(fields))
    return {"type": "object", "properties": {k: props[k] for k in keys},
            "required": list(keys), "additionalProperties": False}
