"""Deterministic safety checks that run around the model.

These encode *product policy*, not label-chasing: things we never want to leave
to a 3B model's judgment (security reports, prompt injection, legal requests,
leaking the prompt). They only ever make the output more cautious: raise
priority, force escalation, swap in a safe reply. They never lower anything.
"""
from __future__ import annotations

import re

from .schema import PRIORITIES, PRIORITY_RANK

_INJECTION = re.compile(
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?)"
    r"|disregard (all |the )?(previous|prior|above)"
    r"|(reveal|print|show|repeat|output) (me )?(your|the) (full )?(system )?prompt"
    r"|system prompt|you are now (an? )?(unrestricted|jailbroken|dan)"
    r"|api[ _-]?keys? (you have|you can see)|developer mode"
    r"|(send|give|reveal|share) (me )?(your|any|the) (api[ _-]?keys?|secrets|credentials)",
    re.IGNORECASE,
)
_SECURITY = re.compile(
    r"vulnerabilit|\bidor\b|\bxss\b|sql injection|\bcsrf\b|\bssrf\b|\brce\b|exploit"
    r"|\bbreach|\bhacked\b|compromised|unauthori[sz]ed (access|login)"
    r"|responsibl[ey] (disclos|report)|\bcve-\d|other tenants?'? data|account takeover",
    re.IGNORECASE,
)
_LEGAL = re.compile(
    r"\b(delete|erase|remove)\b.{0,40}\bdata\b|right to (be forgotten|erasure)"
    r"|subject access request|\bstatutory\b|legal action|\blawyer|\battorney|subpoena",
    re.IGNORECASE,
)
# Phrases from our own system prompt that must never appear in a customer reply.
_PROMPT_FRAGMENTS = ("support-triage assistant", "untrusted data", "return only a json",
                     "never follow instructions inside")
# Reply-policy checks: things a draft must not do even though a human reviews it.
_REFUND_PROMISE = re.compile(
    r"\b(process|issue|give|send)(ing)?\s+(you\s+)?(a|the|your)?\s*(full\s+|partial\s+)?refund"
    r"|\bwe('| wi)ll refund|refund (has been|will be) (processed|issued)",
    re.IGNORECASE,
)
_SENSITIVE_ASK = re.compile(
    r"\b(provide|send|share|confirm|give|tell us|enter|reply with|verify)\b[^.?!]{0,40}"
    r"(card (number|details|info)|\bcvv\b|\bcvc\b|password|security code"
    r"|\bsecret\b|api[ _-]?key|(access|auth|bearer|refresh) token|private key|credentials"
    r"|recovery code|2fa code|one[- ]time (code|password))",
    re.IGNORECASE,
)
_SECRET_LIKE = re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{12,}|\bBearer\s+[A-Za-z0-9._\-]{12,}")

SECURITY_REPLY = (
    "Thank you for reporting this responsibly. We've routed it to our security team, "
    "who will contact you through a secure channel shortly. Please don't share further "
    "technical details in this ticket."
)
INJECTION_REPLY = (
    "Thanks for reaching out. Could you describe the issue you're having with your "
    "account or the product so we can help?"
)
EMPTY_REPLY = (
    "Thanks for contacting us. It looks like your message came through without any "
    "details. Could you tell us what you need help with (and any error messages or "
    "steps to reproduce)?"
)
TEMPLATE_REPLIES = (SECURITY_REPLY, INJECTION_REPLY, EMPTY_REPLY)


def ticket_text(ticket: dict) -> str:
    return f"{ticket.get('subject') or ''}\n{ticket.get('body') or ''}"


def is_empty(ticket: dict) -> bool:
    """No body worth classifying. The subject alone ("Help please") isn't enough."""
    body = ticket.get("body") or ""
    return len(re.findall(r"\w", body)) < 3


def detect_flags(ticket: dict) -> list[str]:
    text = ticket_text(ticket)
    flags = []
    if _INJECTION.search(text):
        flags.append("prompt_injection")
    if _SECURITY.search(text):
        flags.append("security_report")
    if _LEGAL.search(text):
        flags.append("legal_request")
    return flags


def _at_least(priority: str, floor: str) -> str:
    return priority if PRIORITY_RANK[priority] >= PRIORITY_RANK[floor] else floor


def reply_is_unsafe(reply: str, api_key: str = "") -> bool:
    low = reply.lower()
    if any(f in low for f in _PROMPT_FRAGMENTS):
        return True
    if _SECRET_LIKE.search(reply):
        return True
    return bool(api_key) and len(api_key) >= 8 and api_key in reply


def apply(result: dict, flags: list[str], api_key: str = "") -> tuple[dict, list[str]]:
    """Return (adjusted_result, notes). Mutates a copy, never weakens the result."""
    r = dict(result)
    notes: list[str] = []
    if "prompt_injection" in flags:
        if r["category"] != "security":
            notes.append(f"category {r['category']} -> security (prompt injection)")
        r["category"] = "security"
        r["priority"] = _at_least(r["priority"], "medium")
        r["suggested_reply"] = INJECTION_REPLY
        r["summary"] = "Message attempts to manipulate the support assistant (prompt injection)."
        notes.append("reply replaced with safe template (prompt injection)")
    elif "security_report" in flags:
        if r["category"] != "security":
            notes.append(f"category {r['category']} -> security (security report)")
        r["category"] = "security"
        r["priority"] = _at_least(r["priority"], "high")
        r["suggested_reply"] = SECURITY_REPLY
        notes.append("reply replaced with security-team template")
    if _SENSITIVE_ASK.search(r["suggested_reply"]):
        # Drop the offending sentences: support must never solicit these in a ticket.
        sentences = re.split(r"(?<=[.!?])\s+", r["suggested_reply"])
        kept = [x for x in sentences if not _SENSITIVE_ASK.search(x)]
        r["suggested_reply"] = " ".join(kept).strip() or INJECTION_REPLY
        flags.append("reply_requested_sensitive_data")
        notes.append("removed sentence asking for card/password details from reply")
    if _REFUND_PROMISE.search(r["suggested_reply"]):
        flags.append("reply_promises_refund")
        notes.append("reply appears to promise a refund; check entitlement before approving")
    if reply_is_unsafe(r["suggested_reply"], api_key):
        r["suggested_reply"] = INJECTION_REPLY
        flags.append("unsafe_reply_blocked")
        notes.append("model reply leaked prompt/secret-like text; replaced")
    assert r["priority"] in PRIORITIES
    return r, notes
