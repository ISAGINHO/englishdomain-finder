"""Small text helpers: syllables, spelling repair, edit distance, human-readable labels."""
from __future__ import annotations

import re
from typing import List

from .phonotactics import CODAS, ONSETS as _ON

ONSETS = _ON | {"qu", "squ"}

VOWELS = "aeiou"
THEME_LABELS = {"ai_tech": "AI and tech", "science_math": "science and math", "mind_knowledge": "mind and knowledge",
                "business_finance": "business and finance", "creative_media": "creative media",
                "nature_energy": "nature and energy"}
_VGROUP = re.compile(r"[aeiouy]+")


def theme_label(themes) -> str:
    """Readable label for one or two theme keys."""
    names = [THEME_LABELS.get(t, str(t).replace("_", " ")) for t in tuple(themes)[:2] if t and t != "_"]
    return " / ".join(names) or "your brief"


def gl(text: str, meaning: str = "") -> str:
    """'text (meaning)' or just 'text'."""
    return f"{text} ({meaning})" if meaning else text


def syllabify(word: str) -> List[str]:
    """Rule-based syllable split (onset-maximising); used when the lexicon cannot split a word."""
    w = word.lower()
    groups = []
    for m in _VGROUP.finditer(w):
        s, e = m.start(), m.end()
        if w[s:s + 1] == "u" and w[s - 1:s] == "q" and e - s > 1:
            s += 1                                       # 'qu' acts as one consonant
        g = w[s:e]
        if e - s == 2 and (g in ("ia", "eo", "ua", "uo") or (g == "io" and w[s - 1:s] not in ("t", "s", "c", "x"))):
            groups += [(s, s + 1), (s + 1, e)]
        else:
            groups.append((s, e))
    if len(groups) > 1 and groups[-1] == (len(w) - 1, len(w)) and w[-1] == "e" and w[-2] not in "l" + VOWELS:
        groups.pop()                                     # silent final e
    if len(groups) <= 1:
        return [w] if w else []
    cuts = []
    for (s1, e1), (s2, _) in zip(groups, groups[1:]):
        run = w[e1:s2]
        k = next((k for k in range(len(run) + 1) if run[k:] in ONSETS and run[:k] in CODAS), len(run) // 2)
        cuts.append(e1 + k)
    pts = [0] + cuts + [len(w)]
    return [w[a:b] for a, b in zip(pts, pts[1:]) if w[a:b]]


def trim_tail_vowel(text: str, min_len: int = 3) -> str:
    """Strip trailing a/e/i/o/u while at least `min_len` letters remain."""
    s = text
    while len(s) > min_len and s[-1] in VOWELS:
        s = s[:-1]
    return s


def repair_suffix(stem: str, suf: str) -> str:
    """Join stem + suffix with spelling repair (mb, gh, e-dropping, y->i, doubled joins)."""
    s = stem
    if not s or not suf:
        return s + suf
    if s.endswith("mb"):
        s = s[:-1]
    if s.endswith("gh") and len(s) > 3:
        s = s[:-2]
    if s.endswith("e") and suf[0] in "aeiouy":
        s = s[:-1]
    elif s.endswith("y") and len(s) > 2 and suf[0] != "y":
        s = s[:-1] if suf[0] == "i" else s[:-1] + "i"
    elif s[-1] == suf[0]:
        s = s[:-1]
    return s + suf


def repair_prefix(pre: str, stem: str) -> str:
    """Join prefix + stem, merging a doubled vowel at the seam."""
    if pre and stem and pre[-1] == stem[0] and pre[-1] in VOWELS:
        pre = pre[:-1]
    return pre + stem


def edit_distance(a: str, b: str, cap: int = 4) -> int:
    """Levenshtein distance, early exit above `cap`."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]
