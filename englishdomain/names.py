"""Advanced English search: invented names, meaningful whole-word combinations, topic and preference fit.

Honesty rules enforced here:
* Invented names and word combinations have separate labels and never imply dictionary verification.
* Nothing here predicts a sale or a price. Topic and preference fits only change the *order* in which names
  are checked and shown; the stored 0-100 score is untouched.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import lexicon
from .scoring import VOWELS, relevance, syllables

KINDS = ("dictionary", "emerging", "invented", "roots")
KIND_LABELS = {
    "numeric": "Numbers-only domain",
    "alphanumeric": "Letters + numbers (constructed name)",
    "dictionary": "Dictionary word",
    "emerging": "Recent / emerging word (evidence from its Wiktionary entry)",
    "invented": "Invented name (not a dictionary word)",
    "roots": "Legacy root construction (not a dictionary word)",
    "compound": "Meaningful word combination",
}
SEARCH_KIND_LABELS = {**KIND_LABELS, "roots": "Meaningful word combinations (online roots)"}
INVENTED_NOTE = "Invented name, not a dictionary word. It may still resemble existing words, brands or trademarks."
ROOTS_NOTE = "Two complete English words paired by meaning; the full name is not necessarily a dictionary entry."
TOPIC_BONUS_MAX = 8.0
PREF_BONUS_MAX = 8.0
MIN_PREFERENCE_ITEMS = 3


def parse_kinds(raw: str | list | None) -> list[str]:
    items = raw if isinstance(raw, (list, tuple)) else str(raw or "dictionary").split(",")
    out = [k.strip().lower() for k in items if str(k).strip().lower() in KINDS]
    return list(dict.fromkeys(out)) or ["dictionary"]


def topic_key(topic: str | None) -> str:
    t = (topic or "any").strip().lower()
    return t if t in lexicon.TOPICS else "any"


# --------------------------------------------------------------------------- topic fit (ordering only)
def topic_bonus(definition: str, topic: str) -> float:
    """0..8 points for how many topic stems the definition touches. 'any' never adds anything."""
    topic = topic_key(topic)
    if topic == "any" or not definition:
        return 0.0
    text = definition.lower()
    hits = sum(1 for stem in lexicon.TOPICS[topic]["stems"] if re.search(r"\b" + re.escape(stem), text))
    return min(TOPIC_BONUS_MAX, 4.0 * hits)


# --------------------------------------------------------------------------- pronounceability
def pronounceable(name: str) -> bool:
    """Conservative letter-pattern check; a heuristic, not a linguistic proof."""
    if not re.fullmatch(r"[a-z]{3,20}", name):
        return False
    if any(frag in name for frag in lexicon.BLOCKED_FRAGMENTS):
        return False
    vowels = sum(c in VOWELS for c in name)
    if vowels == 0 or not 0.25 <= vowels / len(name) <= 0.65:
        return False
    if re.search(r"[^aeiou]{4,}", name) or re.search(r"[aeiou]{3,}", name):
        return False
    if re.search(r"(.)\1\1", name) or re.search(r"(?:q(?!u)|jj|vv|ww|xx|zz)", name):
        return False
    if re.search(r"[bcdfghjklmnpqrstvwxz]{3}$", name):          # no hard 3-consonant endings
        return False
    return True


# --------------------------------------------------------------------------- generators
@dataclass
class Idea:
    name: str
    kind: str                     # invented | compound
    origin: str                   # human-readable label of how it was made
    gloss: str = ""               # meanings of the parts (roots) used only for the relevance bonus
    parts: list = field(default_factory=list)


def _syllable(rng, final: bool) -> str:
    """Open syllables inside a name read smoothly; only the last one may take a closing consonant."""
    nucleus = rng.choice(lexicon.VOWEL_NUCLEI if final else lexicon.VOWEL_NUCLEI[:5])
    return rng.choice(lexicon.ONSETS) + nucleus + (rng.choice(lexicon.CODAS) if final else "")


def _clumsy(name: str) -> bool:
    """Repeated chunks ('airair'), more than one vowel digraph, or an internal 'x'."""
    return bool(re.search(r"(..)\1", name) or len(re.findall(r"[aeiou]{2}", name)) > 1
                or "x" in name[:-2])


def _topic_stems(topic: str) -> list[str]:
    seeds = lexicon.TOPICS[topic_key(topic)]["seeds"]
    return [s for s in seeds if len(s) >= 5]


def generate_invented(rng, topic: str, min_len: int, max_len: int, count: int = 300) -> list[Idea]:
    """Pronounceable invented names: syllable patterns with brand-style endings; with a topic, some are
    loose coinages echoing the first letters of a topic word (and say so)."""
    ideas, seen = [], set()
    stems = _topic_stems(topic)
    for _ in range(count * 6):
        if len(ideas) >= count:
            break
        if stems and rng.random() < 0.4:
            seed = rng.choice(stems)
            stem = seed[:rng.choice((3, 4))]
            name = stem + rng.choice(lexicon.BRAND_ENDINGS)
            origin = f"Invented coinage loosely echoing '{seed}'. " + INVENTED_NOTE
        else:
            n = rng.choice((2, 2, 3))
            name = "".join(_syllable(rng, i == n - 1) for i in range(n))
            if rng.random() < 0.35:
                name = name[:-1] + rng.choice(lexicon.BRAND_ENDINGS)
            origin = INVENTED_NOTE
        if name in seen or not (min_len <= len(name) <= max_len) or not pronounceable(name) or _clumsy(name):
            continue
        seen.add(name)
        ideas.append(Idea(name, "invented", origin))
    return ideas


def supported_length_range(kind: str, topic: str = "any") -> tuple[int, int] | None:
    if kind == "invented":
        return 4, 13
    if kind == "roots":
        return 4, 30  # two intact words; online vocabulary supplies the actual candidates
    return None


# --------------------------------------------------------------------------- preferences (from the watchlist)
STATUS_WEIGHT = {"researching": 1.0, "purchased": 2.0, "listed": 2.0, "sold": 3.0}


@dataclass
class Preferences:
    active: bool = False
    items: int = 0
    reason: str = ""
    mean_len: float = 0.0
    spread: float = 1.5
    vowel_end_share: float = 0.5
    syllable_share: dict = field(default_factory=dict)
    kind_share: dict = field(default_factory=dict)
    stems: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        if not self.active:
            return self.reason
        top = ", ".join(s for s, _ in self.stems.most_common(4)) or "none"
        return (f"Based on {self.items} watchlist name(s) (weighted by status): typical length "
                f"{self.mean_len:.1f} letters, {self.vowel_end_share:.0%} end in a vowel; frequent definition "
                f"words: {top}. Ordering only; scores are unchanged.")


def build_preferences(db) -> Preferences:
    """Learn simple, transparent tendencies from the watchlist (favorites; its status acts as a rating:
    sold > purchased/listed > researching). Fewer than 3 usable items = no adaptation."""
    rows = [r for r in db.favorites_with_details() if r.get("word")]
    if len(rows) < MIN_PREFERENCE_ITEMS:
        return Preferences(False, len(rows), f"Preferences not used: only {len(rows)} watchlist name(s) with "
                           f"history details (need {MIN_PREFERENCE_ITEMS}).")
    total = sum(STATUS_WEIGHT.get(r["status"], 1.0) for r in rows)
    w = lambda r: STATUS_WEIGHT.get(r["status"], 1.0)             # noqa: E731
    mean = sum(w(r) * len(r["word"]) for r in rows) / total
    var = sum(w(r) * (len(r["word"]) - mean) ** 2 for r in rows) / total
    p = Preferences(True, len(rows), "", mean, max(1.5, var ** 0.5))
    p.vowel_end_share = sum(w(r) for r in rows if r["word"][-1] in VOWELS) / total
    for r in rows:
        p.syllable_share[min(syllables(r["word"]), 4)] = p.syllable_share.get(min(syllables(r["word"]), 4), 0) + w(r) / total
        k = r.get("kind") or "dictionary"
        p.kind_share[k] = p.kind_share.get(k, 0) + w(r) / total
        for stem in set(relevance(r.get("definition") or "")[1]):
            p.stems[stem] += w(r)
    return p


def preference_fit(p: Preferences, name: str, kind: str, definition: str = "") -> tuple[float, str]:
    """(bonus in -8..+8, short reason). Zero when preferences are inactive."""
    if not p.active:
        return 0.0, ""
    length = max(0.0, 1 - abs(len(name) - p.mean_len) / (2 * p.spread))
    ends = p.vowel_end_share if name[-1] in VOWELS else 1 - p.vowel_end_share
    syl = p.syllable_share.get(min(syllables(name), 4), 0.0)
    kind_fit = p.kind_share.get(kind, 0.0)
    stems = set(relevance(definition)[1]) if definition else set()
    stem_fit = min(1.0, sum(1 for s in stems if s in p.stems) / 2)
    fit = 0.35 * length + 0.2 * ends + 0.15 * syl + 0.1 * kind_fit + 0.2 * stem_fit
    bonus = round((fit - 0.5) * 2 * PREF_BONUS_MAX, 1)
    bonus = max(-PREF_BONUS_MAX, min(PREF_BONUS_MAX, bonus))
    return bonus, f"length {len(name)} vs your typical {p.mean_len:.1f}; fit {fit:.2f}"
