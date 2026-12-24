"""Meaning / coherence of a name: are the parts visible, positive, related; is it a junk phrase?"""
from __future__ import annotations

from .parts import GENERIC

DETERMINERS = set("""the my your our their this that these those another other every some any all first second third
fourth last next one two three four five six seven eight nine ten hundred thousand million very only just also much
many few here there now today""".split())
SOFT_GENERIC = GENERIC - DETERMINERS | {"pay", "free", "open", "close"}


def _plural_of_known(vocab, w: str) -> bool:
    return w.endswith("s") and not w.endswith(("ss", "us", "is", "ics")) and vocab.freq(w[:-1]) >= 3.5


def meaning(name: str, pieces: list, parts: tuple, brief, vocab, risk, lex=None) -> tuple:
    """Return (score 0-100, reasons, flags). `parts` are the generator's own components (may be empty)."""
    flags: list = []
    reasons: list = []
    if parts:
        joined = "".join(parts)
        if joined == name:
            score = 88.0
            reasons.append("Built from %s, all visible in the name." % " + ".join("'%s'" % p for p in parts))
        elif all(p[:max(3, len(p) - 2)] in name for p in parts if len(p) >= 3):
            score = 76.0
            reasons.append("Parts %s blend into the name." % " + ".join("'%s'" % p for p in parts))
        else:
            score = 48.0
            reasons.append("The stated parts are not clearly recognisable inside the name.")
    elif len(pieces) == 1:
        score = 80.0
        reasons.append("'%s' is a real English word." % name)
    elif pieces:
        score = 72.0
        reasons.append("Reads as %s." % " + ".join("'%s'" % p for p in pieces))
    else:
        score = 62.0
        reasons.append("An invented name with no built-in meaning, which keeps it flexible.")

    words = list(pieces) if len(pieces) >= 2 else [p for p in parts if len(p) >= 3]
    pos = [w for w in words if w in risk.positive] or ([name] if name in risk.positive else [])
    if pos:
        score += min(14.0, 7.0 * len(pos))
        reasons.append("'%s' reads as positive." % pos[0])
    if len(words) >= 2:
        a, b = words[0], words[-1]
        related = False
        if lex is not None:
            try:
                na = set(lex.neighbors(a, tuple(brief.themes or ()), 60))
                nb = set(lex.neighbors(b, tuple(brief.themes or ()), 60))
                related = b in na or a in nb or len(na & nb) >= 2
            except Exception:
                related = False
        if related:
            score += 8.0
            reasons.append("The parts are semantically related.")
        det = [w for w in words if w in DETERMINERS]
        soft = [w for w in words if w in SOFT_GENERIC]
        if det or (soft and not pos):
            flags.append("phrase_junk")
            score = min(score, 30.0)
            reasons.append("Reads like a generic phrase ('%s'), not a brand." % (det or soft)[0])
        elif _plural_of_known(vocab, b) and not pos:
            score -= 18.0
            reasons.append("A plural ending makes it sound like a phrase.")
        elif not pos and not related and vocab.freq(a) >= 4.3 and vocab.freq(b) >= 4.3:
            score -= 12.0
            reasons.append("Two everyday words with no clear shared theme.")
        if len(words) >= 3:
            score -= 15.0
    return max(0.0, min(100.0, score)), reasons, flags
