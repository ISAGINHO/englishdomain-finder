"""Free-text theme expansion: text -> ranked Morphemes (works offline; online sources only enrich)."""
from __future__ import annotations

import re
from dataclasses import replace

STOP = frozenset("a an the and or but of in on at to for with without from by about as is are be into over under "
                 "very more most some any that this these those it its my our your their new old best good great "
                 "name names domain domains brand brands word words short long cool nice like want need make".split())

HINTS = {
    "ai_tech": "robot robots machine computer software digital data network internet code program algorithm cyber neural "
               "intelligence automat sensor drone chip cloud app tech technology ai learning model quantum device "
               "electronic hardware platform api".split(),
    "science_math": "science math mathematics physics chemistry space star planet atom number geometry lab research biology "
                    "medical quantum cosmos universe theory formula experiment particle".split(),
    "mind_knowledge": "mind brain think thought learn school teach knowledge wisdom book philosophy psychology education "
                      "memory idea study insight reason logic student library".split(),
    "business_finance": "business finance money bank invest market trade company startup economy price fund consult "
                        "insurance account sale commerce capital profit growth venture".split(),
    "creative_media": "art music film design video photo game story write paint media fashion theater podcast dance "
                      "studio creative color sound poetry movie".split(),
    "nature_energy": "nature energy solar wind water forest ocean green eco earth climate river power battery fuel garden "
                     "farm animal sea mountain underwater plant sun moon sky".split(),
}
_HINT = {w: t for t, ws in HINTS.items() for w in ws}


def tokens(text: str) -> list:
    out = []
    for t in re.findall(r"[a-z]+", (text or "").lower()):
        if t not in STOP and len(t) >= 3 and t not in out:
            out.append(t)
    return out


def theme_key(text: str) -> str:
    return "_".join(tokens(text)[:4]) or "custom"


def expand(lex, text: str, limit: int = 60) -> list:
    """See Lexicon.expand_theme. Never raises."""
    try:
        return _expand(lex, text, limit)
    except Exception:
        return lex.morphemes(limit=max(1, limit))[:limit]


def _expand(lex, text: str, limit: int) -> list:
    key = theme_key(text)
    score: dict = {}      # (text, kind) -> [score, Morpheme]

    def add(m, s: float):
        k = (m.text, m.kind)
        if m.kind == "suffix" or lex.is_negative(m.text) or len(m.text) > 8:
            return
        s += lex.brand_of(m)
        if k not in score or score[k][0] < s:
            score[k] = [s, m]

    forms: list = []
    for t in tokens(text):
        forms += [t, lex.stem(t)]
        if len(t) >= 7:
            for parts in lex.segment_all(t, 3):
                if len(parts) >= 2 and all(len(p) >= 3 and lex.is_word(p) for p in parts):
                    forms += [lex.stem(p) for p in parts]
                    break
    forms = list(dict.fromkeys(f for f in forms if len(f) >= 3))
    for f in forms:
        for m in lex.lookup_meaning(f):
            add(m, 3.0)
        for nb in lex.neighbors(f, limit=14):
            hits = lex.lookup_meaning(lex.stem(nb)) + lex.lookup_text(nb)
            for m in hits:
                add(m, 2.0)
            if not hits and 3 <= len(nb) <= 7 and lex.freq(nb) >= 3.5:
                add(lex.make_word(nb, f"related to {f}"), 1.2)
    if len(score) < 8:
        themes = [h for f in forms for h in [_HINT.get(f)] if h]
        for th in dict.fromkeys(themes) or ():
            for m in lex.morphemes(themes=(th,), limit=20):
                add(m, 1.0)
    if not score:
        for m in lex.morphemes(limit=limit):
            add(m, 0.5)
    ranked, seen = [], set()
    for sc, m in sorted(score.values(), key=lambda x: (-x[0], len(x[1].text), x[1].text)):
        if m.text not in seen:
            seen.add(m.text)
            ranked.append((sc, m))
    ranked = ranked[:limit]
    result = [replace(m, themes=tuple(dict.fromkeys(m.themes + (key,)))) for _, m in ranked]
    lex.remember_theme(key, result)
    return result
