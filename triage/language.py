"""Tiny stopword-based language guesser (stdlib, no models).

Good enough to answer one question: "is the draft reply in the customer's
language?" for the most common Latin-script languages. It returns None rather
than guess when there is too little signal (short or mixed text), and callers
treat None as "don't know" -- never as a mismatch.
"""
from __future__ import annotations

import re

LANG_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German",
              "pt": "Portuguese", "it": "Italian"}

# High-frequency function words. Words listed for more than one language are
# dropped below, so only discriminating words count.
_STOPWORDS = {
    "en": "the and is are you your with this that have not what when can please "
          "would could my our we it of to for on was were be been from there".split(),
    "es": "el la los las y es son usted su con este esta que no por para mi mis "
          "nuestro puedo pero como cuando gracias hola tengo".split(),
    "fr": "le la les et est sont vous votre avec ce cette que pas pour mon mes "
          "nous je merci bonjour mais comme quand avons".split(),
    "de": "der die das und ist sind sie ihr mit dieser nicht für mein meine wir "
          "ich danke hallo aber wie wann haben auf".split(),
    "pt": "o os as e é são você seu sua com este esta que não por para meu minha "
          "nós eu obrigado olá mas como quando tenho".split(),
    "it": "il lo gli le e è sono lei suo sua con questo questa che non per mio "
          "mia noi io grazie ciao ma come quando ho".split(),
}
_ALL = [w for ws in _STOPWORDS.values() for w in set(ws)]
_SETS = {k: {w for w in v if _ALL.count(w) == 1} for k, v in _STOPWORDS.items()}
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def detect(text: str, *, min_hits: int = 3, margin: float = 1.5) -> str | None:
    """Return a language code, or None when the evidence is weak or ambiguous."""
    words = [w.lower() for w in _WORD.findall(text or "")]
    scores = {lang: sum(w in s for w in words) for lang, s in _SETS.items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (best, top), (_, second) = ranked[0], ranked[1]
    if top < min_hits or top < margin * second:
        return None
    return best


def mismatch(customer_text: str, reply: str) -> tuple[str, str] | None:
    """(customer_lang, reply_lang) if both are confidently known and differ."""
    a, b = detect(customer_text), detect(reply)
    if a and b and a != b:
        return a, b
    return None
