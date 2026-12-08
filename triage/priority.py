"""Priority as product policy: derived by rule from facts the model extracts.

A 3B model applies a four-level rubric inconsistently (it called a duplicate
charge "medium" while the rubric says "money charged incorrectly -> high"), but
it is far better at answering narrow factual questions ("is the customer
blocked?"). So the model extracts the facts and this module applies the rubric,
which is the same rubric as in the prompt, line for line:

  urgent  production outage / core service down for a team or more
  high    customer blocked, money charged incorrectly, security risk, repeated
          unanswered contact / churn risk, legal request with a deadline,
          production down for a single person
  low     low-stakes (how-to, cosmetic, nice-to-have, paperwork, thanks, spam)
          with no time pressure
  medium  everything else (degraded but usable, ordinary requests,
          time-bound questions, cancellations)

Every rule is general support policy. None refers to a specific ticket.
"""
from __future__ import annotations


def derive(signals: dict, flags: list[str] = ()) -> tuple[str, str]:
    """Return (priority, reason) from parsed signals (see schema.parse_signals)."""
    s = signals
    if s["production_down"] and s["impact"] in ("team", "many_or_all"):
        return "urgent", f"production down, impact {s['impact']}"
    high = [k for k in ("blocked", "money_wrong", "security_risk", "repeat_contact")
            if s[k]]
    if s["production_down"]:
        high.append("production_down")
    if s["deadline"] and "legal_request" in flags:
        high.append("legal deadline")
    if high:
        return "high", ", ".join(high)
    if s["low_stakes"] and not s["deadline"]:
        return "low", "low stakes, no time pressure"
    return "medium", "default"
