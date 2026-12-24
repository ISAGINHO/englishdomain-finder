"""Deterministic 0-100 scoring. Weights: linguistic 30, brevity 20, memorability 20, brandability 20, spelling 10.

Brevity, memorability, brandability and spelling are transparent *heuristics* on the letters of the
word; they are judgments of style, not measurements. Linguistic score combines how standard the
Wiktionary entry looks (usage labels: 70%) with how relevant its definition is to the target themes (30%).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .lexicon import RELEVANCE_STEMS

WEIGHTS = {"linguistic": 30, "brevity": 20, "memorability": 20, "brandability": 20, "spelling": 10}
VOWELS = set("aeiou")
DATED_LABELS = {"archaic", "dated", "rare", "dialectal", "dialect", "regional"}
INFORMAL_LABELS = {"informal", "slang", "colloquial", "humorous", "jargon"}


@dataclass
class Scores:
    total: float
    linguistic: float
    brevity: float
    memorability: float
    brandability: float
    spelling: float
    relevance: float
    matched: list[str]


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def syllables(word: str) -> int:
    groups = re.findall(r"(?:ae|oe|au|[aeiouy])+", word)
    return max(1, len(groups))


def brevity(word: str) -> float:
    table = {3: 1.0, 4: 0.95, 5: 0.85, 6: 0.7, 7: 0.5, 8: 0.35, 9: 0.2}
    return table.get(len(word), 0.05 if len(word) > 9 else 0.0)


def memorability(word: str) -> float:
    n = len(word)
    ratio = sum(c in VOWELS for c in word) / n
    vowel = 1 - min(1.0, abs(ratio - 0.42) / 0.3)
    run = max((len(m) for m in re.findall(r"[^aeiou]+", word)), default=0)
    cluster = _clamp(1 - 0.35 * max(0, run - 2))
    syl = {1: 0.7, 2: 1.0, 3: 1.0, 4: 0.7}.get(syllables(word), 0.3)
    end = 1.0 if word[-1] in VOWELS else 0.5
    return _clamp(0.35 * vowel + 0.25 * cluster + 0.25 * syl + 0.15 * end)


def brandability(word: str) -> float:
    s = 0.4
    if word[-1] in VOWELS or word.endswith(("x", "s", "n", "r")):
        s += 0.2
    if word.endswith(("ex", "ix", "ox", "ax", "us", "um", "is", "io", "ia")):
        s += 0.05
    s += min(0.15, 0.1 * sum(word.count(c) > 0 for c in "xzv"))
    if word.endswith(("tion", "sion", "ness", "ment", "ity", "ible", "able")):
        s -= 0.2
    s += {1: 0.1, 2: 0.2, 3: 0.2}.get(syllables(word), 0.0)
    if len(set(word)) < len(word) - 2:
        s -= 0.1
    return _clamp(s)


def spelling(word: str) -> float:
    s = 1.0
    s -= 0.15 * sum(word.count(d) for d in ("ae", "oe", "ph", "th", "ch", "rh", "qu"))
    s -= 0.10 * len(re.findall(r"(.)\1", word))
    s -= 0.15 * word.count("y")
    s -= 0.10 * word.count("q")
    s -= 0.05 * len(re.findall(r"c[ei]|g[ei]", word))
    s -= 0.05 * word.count("x")
    s -= 0.10 * word.count("gn")
    return _clamp(s)


def authenticity(labels: list[str]) -> float:
    """Standard-register entries score highest; dated/rare or informal usage scores lower."""
    labs = set(labels)
    if labs & DATED_LABELS:
        return 0.6
    if labs & INFORMAL_LABELS:
        return 0.75
    return 0.95


def relevance(definition: str) -> tuple[float, list[str]]:
    text = definition.lower()
    cats, matched = set(), []
    for cat, stems in RELEVANCE_STEMS.items():
        for stem in stems:
            if re.search(r"\b" + re.escape(stem), text):
                cats.add(cat)
                matched.append(stem)
    if not cats:
        return 0.0, []
    return _clamp(0.35 * len(cats) + 0.05 * (len(matched) - len(cats))), sorted(set(matched))


def score_word(word: str, definition: str, labels: list[str]) -> Scores:
    rel, matched = relevance(definition)
    ling = 0.7 * authenticity(labels) + 0.3 * rel
    parts = {"linguistic": ling, "brevity": brevity(word), "memorability": memorability(word),
             "brandability": brandability(word), "spelling": spelling(word)}
    total = sum(WEIGHTS[k] * v for k, v in parts.items())
    return Scores(round(total, 1), *(round(parts[k] * 100, 1) for k in
                                     ("linguistic", "brevity", "memorability", "brandability", "spelling")),
                  rel, matched)


# --------------------------------------------------------------------------- generated names (invented / roots)
# Names that are not dictionary entries have no dictionary evidence, so their linguistic part is a fixed,
# deliberately lower credit (plus a small bonus when the meanings of their parts touch the usual themes).
GENERATED_LINGUISTIC_BASE = {"invented": 0.35, "roots": 0.50, "compound": 0.50}


def score_generated(name: str, kind: str, gloss: str = "") -> Scores:
    """Same weights and letter heuristics as score_word; only the linguistic part differs (see above)."""
    rel, matched = relevance(gloss) if gloss else (0.0, [])
    ling = _clamp(GENERATED_LINGUISTIC_BASE.get(kind, 0.35) + 0.3 * rel)
    parts = {"linguistic": ling, "brevity": brevity(name), "memorability": memorability(name),
             "brandability": brandability(name), "spelling": spelling(name)}
    total = sum(WEIGHTS[k] * v for k, v in parts.items())
    return Scores(round(total, 1), *(round(parts[k] * 100, 1) for k in
                                     ("linguistic", "brevity", "memorability", "brandability", "spelling")),
                  rel, matched)


# --------------------------------------------------------------------------- explaining the score
def score_numbered(name: str) -> Scores:
    """Transparent style heuristics, with no dictionary credit for the full label."""
    digits = "".join(c for c in name if c.isdigit())
    letters = "".join(c for c in name if c.isalpha())
    repeated = len(set(digits)) == 1
    palindrome = len(digits) > 1 and digits == digits[::-1]
    sequential = len(digits) > 1 and any(
        all((int(b) - int(a)) % 10 == direction for a, b in zip(digits, digits[1:]))
        for direction in (1, 9))
    memory = min(1.0, 0.55 + 0.25 * repeated + 0.15 * palindrome + 0.25 * sequential)
    if letters:
        memory = (memory + memorability(letters)) / 2
    parts = {"linguistic": 0.0, "brevity": max(0.05, 1 - 0.07 * max(0, len(name) - 3)),
             "memorability": memory, "brandability": 0.5,
             "spelling": max(0.2, 1 - 0.03 * max(0, len(name) - 4) - (0.15 if letters else 0))}
    return Scores(round(sum(WEIGHTS[k] * v for k, v in parts.items()), 1),
                  *(round(parts[k] * 100, 1) for k in WEIGHTS), 0.0, [])


_NUMBER_BASES = {
    "linguistic": "No dictionary credit for a numeric or alphanumeric construction",
    "brevity": "Heuristic: total characters; 100 up to 3, minus 7 per extra character (minimum 5)",
    "memorability": "Heuristic: repeated, palindromic or sequential digits; mixed names also use letter memorability",
    "brandability": "Neutral 50: no evidence-based brandability estimate for numbered names",
    "spelling": "Heuristic: 100 minus 3 per character beyond 4, minus 15 for mixed letters/digits (minimum 20)",
}


_BASIS = {
    "linguistic": ("Evidence: Wiktionary entry (70% register labels, 30% relevance of the definition to "
                   "AI/tech/logic/science/knowledge/innovation themes)"),
    "linguistic_generated": ("No dictionary evidence for a constructed name: fixed lower credit "
                             "(invented 35, root-built/word combinations 50) plus a small bonus for relevant part meanings"),
    "brevity": "Heuristic: shorter names score higher (3 letters = 100, 9 letters = 20)",
    "memorability": "Heuristic: vowel/consonant balance, short consonant runs, 2-3 syllables, open ending",
    "brandability": "Heuristic: ending sound, x/z/v flavour, avoids abstract suffixes and repeated letters",
    "spelling": "Heuristic: penalises digraphs, doubled letters, y, q and soft c/g that people mis-spell",
}


def breakdown(row: dict) -> list[dict]:
    """The stored 0-100 score as a table: part, weight, 0-100 value, points contributed, and its basis.
    Points add up to the total score. Parts marked 'Heuristic' are judgments of style, not measurements."""
    kind = row.get("name_kind") or "dictionary"
    out = []
    for key in ("linguistic", "brevity", "memorability", "brandability", "spelling"):
        value = row.get("s_" + key)
        if value is None:
            continue
        basis = _BASIS["linguistic_generated" if key == "linguistic" and kind in ("invented", "roots", "compound")
                       else key]
        if kind in ("numeric", "alphanumeric"):
            basis = _NUMBER_BASES[key]
        out.append({"part": key.capitalize(), "weight": WEIGHTS[key], "value": float(value),
                    "points": round(WEIGHTS[key] * float(value) / 100, 1), "basis": basis})
    return out


MARKET_BONUS = {"high": 6.0, "medium": 3.0, "low": 1.0, "unknown": 0.0}


def research_rank(row: dict) -> float:
    """Order for MANUAL RESEARCH, not a value: stored score + a small bonus for public market evidence
    (Wikipedia/GitHub screening) + 2 for names whose recency is evidence-backed + the optional preference
    adjustment (-8..+8) when it was enabled for that run. The stored score itself is never changed."""
    rank = float(row.get("score") or 0.0)
    rank += MARKET_BONUS.get(row.get("research_priority") or "unknown", 0.0)
    if (row.get("name_kind") == "emerging") and row.get("name_evidence"):
        rank += 2.0
    rank += float(row.get("pref_bonus") or 0.0)
    return round(rank, 1)
