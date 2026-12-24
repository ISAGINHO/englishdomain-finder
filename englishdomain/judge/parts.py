"""Explainable sub-scores (0-100). Each returns (score, reasons) with short human sentences."""
from __future__ import annotations

import re

from .phono import PhonoModel, pronounceability, syllable_count, syllable_split

OPEN_END = set("aeiouy")
GOOD_END = ("ora", "ix", "ex", "ia", "io", "on", "um", "ar", "el", "is", "ova", "ity", "us", "ion", "ara", "eo",
            "ano", "ero", "ino", "oro", "ura", "ira", "ela", "ena", "ona", "ana", "ify", "ly", "ai")
BAD_END = ("tion", "sion", "ness", "ment", "able", "ible", "ing", "ed", "ful", "less", "ship", "ally")
STYLE_END = {
    "classical": ("us", "um", "ia", "is", "or", "os", "ion", "ara", "ora", "ium", "ius", "eon", "on"),
    "techy": ("x", "ix", "ex", "ax", "io", "ai", "ly", "ify", "tron", "on", "ron", "ora"),
    "serious": ("on", "us", "um", "er", "ar", "or", "ia", "ex"),
    "playful": ("y", "ly", "oo", "ie", "ee", "o", "ito", "ie"),
}
SOFT, HARD = set("lmnrsvwyfh"), set("ktpgxzqcdb")
GENERIC = set("""the my your our their free best top new online daily weekly monthly yearly used another other next last
first second third fourth every some any all more most very only just also much many few one two three four five six
seven eight nine ten hundred thousand million this that these those here there now today get got make made need want
use using used buy sell send view see check open close read write download upload install installs""".split())


def pronounce(model: PhonoModel, name: str, pieces: list, vocab) -> tuple:
    """Pronounceability; a name made of real words is at least as readable as its hardest word."""
    score, why = pronounceability(model, name)
    if vocab.freq(name) >= 3.0:
        score = max(score, 88.0)
    elif len(pieces) >= 2:
        score = max(score, min(pronounceability(model, p)[0] for p in pieces) - 5.0)
    n = syllable_count(name)
    last = name[-1]
    reasons = []
    if score >= 75:
        reasons.append("Easy to say: %d syllable%s, ends on %s." % (n, "" if n == 1 else "s",
                       "a vowel" if last in OPEN_END else "'%s'" % last))
    elif score >= 50:
        reasons.append("Sayable but slightly unusual letter flow.")
    else:
        reasons.append("Hard to pronounce: %s." % (why[0] if why else "unusual letter sequence"))
    return score, reasons


def spell(name: str, word_freq: float, pieces: list) -> tuple:
    """How guessable the spelling is from the sound (digraphs, silent letters, c/k, ph/f ...)."""
    if word_freq >= 3.0:
        return 95.0, ["Spelling is a known English word."]
    base = 88.0 if len(pieces) >= 2 else 84.0
    s, risks = base, []
    for pat, pts, txt in ((r"ph|gh", 8, "'ph/gh' can be spelled with f"), (r"kn|wr|rh|mb$", 8, "silent letters"),
                          (r"ae|oe|ough", 8, "unusual vowel digraph"), (r"c[eiy]|g[eiy]", 5, "soft c/g"),
                          (r"^k[aou]|^c[aou]", 5, "c/k at the start"), (r"y", 6, "'y' as a vowel"),
                          (r"q", 6, "'q'"), (r"(.)\1", 4, "double letter"), (r"x", 3, "'x' vs 'ks'"),
                          (r"[aeiou]{3,}", 6, "long vowel run")):
        hits = len(re.findall(pat, name))
        if hits:
            s -= pts * min(hits, 2)
            risks.append(txt)
    reason = ("Spelling is easy to guess from the sound." if s >= 78 else
              "Spelling may be mistyped (%s)." % ", ".join(risks[:2]))
    return max(0.0, s), [reason]


def memorable(name: str, use_cmu: bool = True) -> tuple:
    """Rhythm (2-3 syllables), open ending, sound play, no repeated chunks."""
    n = syllable_count(name, use_cmu)
    s = {1: 78.0, 2: 96.0, 3: 92.0, 4: 66.0}.get(n, 35.0)
    why = ["%d syllables give a %s rhythm." % (n, "tight, memorable" if n in (2, 3) else "less ideal")]
    if name[-1] in OPEN_END:
        s += 4
    sy = syllable_split(name)
    if len(sy) >= 2 and sy[0][:1] == sy[1][:1] and sy[0][:1] not in OPEN_END:
        s += 5
        why.append("Alliteration adds stickiness.")
    if len(sy) >= 2 and sy[-1][-2:] == sy[-2][-2:] and len(sy[-1]) >= 2:
        s += 3
    if re.search(r"(..+).*\1", name) and len(name) >= 6:
        s -= 10
        why.append("A repeated chunk makes it look clumsy.")
    if len(name) > 10:
        s -= 15
    return max(0.0, min(100.0, s)), why[:2]


def brevity(name: str, brief) -> tuple:
    """Length relative to the brief's range (not a fixed table)."""
    lo, hi = max(3, int(brief.min_len or 4)), max(4, int(brief.max_len or 9))
    hi = max(hi, lo)
    n = len(name)
    sweet = lo + (0.0 if "short" in (brief.style or ()) else 0.35 * (hi - lo))
    if n < 3:
        s = 20.0
    elif n < lo:
        s = 100.0 - 10.0 * (lo - n)
    elif n <= sweet:
        s = 100.0
    elif n <= hi:
        s = 100.0 - 40.0 * (n - sweet) / max(1.0, hi - sweet)
    else:
        s = 60.0 - 18.0 * (n - hi)
    why = "%d letters: %s." % (n, "short and punchy" if s >= 85 else "within your range" if s >= 55 else "outside your length range")
    return max(0.0, s), [why]


def distinct(name: str, vocab) -> tuple:
    """Penalise common words and near-copies (typos) of very common words."""
    f = vocab.freq(name)
    if f >= vocab.st.common_zipf:
        return 45.0, ["'%s' is a very common word, so it is hard to stand out." % name]
    near = [w for w in vocab.common_idx.near(name) if w != name]
    if near and f < 3.0:
        w = near[0]
        if len(w) >= 4 and (name[:-1] == w[:-1] or name[:-1] == w or w[:-1] == name):
            return 62.0, ["A variant of the common word '%s'." % w]
        return 30.0, ["Looks like a misspelling of '%s'." % w]
    if f >= 3.0:
        return 80.0, []
    return 92.0, ["Distinctive: not a copy of a common word."]


def brand_fit(name: str, brief, vocab) -> tuple:
    """Endings, vowel/consonant flavour and the requested style."""
    s, why = 58.0, []
    if name.endswith(GOOD_END):
        s += 10
    if name[-1] in OPEN_END:
        s += 10
    elif name[-1] in "nrxslm":
        s += 5
    if name.endswith(BAD_END):
        s -= 18
        why.append("Generic grammatical ending weakens it as a brand.")
    s += min(8, 4 * sum(c in name for c in "xzvk"))
    vr = sum(c in "aeiou" for c in name) / max(1, len(name))
    s -= 12 * max(0.0, abs(vr - 0.42) - 0.15) / 0.15
    styles = [x for x in (brief.style or ()) if x]
    if styles:
        pts = []
        for st in styles:
            if st in STYLE_END:
                pts.append(1.0 if name.endswith(STYLE_END[st]) else 0.2)
            elif st == "soft":
                pts.append(sum(c in SOFT or c in "aeiou" for c in name) / len(name))
            elif st == "hard":
                pts.append(min(1.0, 3 * sum(c in HARD for c in name) / len(name)))
            elif st == "short":
                pts.append(1.0 if len(name) <= 6 else 0.3)
            elif st == "invented":
                pts.append(0.2 if vocab.freq(name) >= 3.0 else 1.0)
        if pts:
            m = sum(pts) / len(pts)
            s += 20 * (m - 0.4)
            why.append("Matches the %s style." % "/".join(styles) if m >= 0.7 else "Only partly matches the %s style." % "/".join(styles))
    if not why and s >= 75:
        why.append("Ending and sound pattern feel brand-like.")
    return max(0.0, min(100.0, s)), why[:1]
