"""Style bias: a soft acceptance filter (never a hard block) for classical/soft/hard/techy/... requests."""
from __future__ import annotations

import re
from typing import Callable, Dict

CLASSICAL_END = ("us", "um", "ia", "ion", "is", "on", "ix", "ora", "ium", "ax", "ex", "or", "eon", "ica")
TECH_END = ("tron", "ix", "on", "ex", "sys", "ics", "oid", "ar", "or", "ax", "yx", "eon", "tek", "tix", "ium")
PLAY_END = ("y", "ie", "oo", "o", "ly", "let", "ee", "ito", "ino", "ee")
SERIOUS_END = ("um", "ity", "ion", "al", "ent", "ance", "ium", "ics", "ore", "is")
_SOFT, _PLOS = set("aeiouylmnrwh"), set("kqxztpbdgc")
_REDUP = re.compile(r"(..)\1")


def _frac(n: str, chars) -> float:
    return sum(c in chars for c in n) / max(1, len(n))


def _classical(n, parts, p, lex) -> float:
    known = [p.origin(x) for x in parts if p.origin(x)]
    o = sum(x in ("greek", "latin") for x in known) / len(known) if known else 0.35
    return 0.65 * o + (0.35 if n.endswith(CLASSICAL_END) else 0.0)


def _soft(n, parts, p, lex) -> float:
    return max(0.0, min(1.0, _frac(n, _SOFT) * 1.1 - _frac(n, _PLOS) * 0.9))


def _hard(n, parts, p, lex) -> float:
    return min(1.0, _frac(n, _PLOS) * 2.2 + (0.2 if n[-1] in "ktxdp" else 0.0))


def _techy(n, parts, p, lex) -> float:
    return min(1.0, (0.5 if n.endswith(TECH_END) else 0.0) + (0.3 if any(c in n for c in "xkzq") else 0.0)
               + (0.2 if "tr" in n or "cy" in n or "ny" in n else 0.0))


def _playful(n, parts, p, lex) -> float:
    s = 0.0
    s += 0.35 if re.search(r"(.)\1", n) else 0.0
    s += 0.35 if n.endswith(PLAY_END) else 0.0
    s += 0.2 if _REDUP.search(n) else 0.0
    return min(1.0, s + (0.15 if len(n) <= 7 else 0.0))


def _serious(n, parts, p, lex) -> float:
    return max(0.0, min(1.0, 0.5 + (0.3 if n.endswith(SERIOUS_END) else 0.0) - (0.3 if n.endswith(("y", "ie", "oo", "ee")) else 0.0)))


def _short(n, parts, p, lex) -> float:
    return {4: 1.0, 5: 1.0, 6: 0.7, 7: 0.45, 8: 0.25}.get(len(n), 1.0 if len(n) < 4 else 0.1)


def _invented(n, parts, p, lex) -> float:
    return 0.0 if p.is_word(n) else 1.0


SCORERS: Dict[str, Callable] = {"classical": _classical, "soft": _soft, "hard": _hard, "techy": _techy,
                                "playful": _playful, "serious": _serious, "short": _short, "invented": _invented}


class StyleBias:
    def __init__(self, styles, pools, floor: float = 0.2):
        if isinstance(styles, str):
            styles = (styles,)
        self.styles = [s.lower() for s in (styles or ()) if isinstance(s, str) and s.lower() in SCORERS]
        self.pools, self.floor = pools, max(0.0, min(1.0, floor))

    def score(self, name: str, parts=()) -> float:
        if not self.styles:
            return 1.0
        vals = [SCORERS[s](name, parts, self.pools, getattr(self.pools, "lex", None)) for s in self.styles]
        return sum(vals) / len(vals)

    def accept(self, name: str, parts, rng) -> bool:
        if not self.styles:
            return True
        return rng.random() < self.floor + (1.0 - self.floor) * self.score(name, parts)
