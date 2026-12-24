"""rhyme.alliter: two short words that alliterate, rhyme or share a vowel, inside one theme."""
from __future__ import annotations

import re

from ..contracts import Morpheme
from .base import BaseGenerator, Draw
from .text import gl, theme_label

_VOW = re.compile(r"[aeiouy]+")
VERB = {"alliteration": "alliterate on", "rhyme": "rhyme on", "assonance": "share the vowel sound"}


def keys_of(w: str) -> dict:
    """relation -> key (alliteration on first letter, rhyme on last 3 letters, assonance on first vowel group)."""
    v = _VOW.search(w)
    k = {"alliteration": w[0], "assonance": v.group() if v else ""}
    if len(w) >= 4:
        k["rhyme"] = w[-3:]
    return {r: x for r, x in k.items() if x}


def _index(items) -> dict:
    idx: dict = {}
    for m in items:
        for r, k in keys_of(m.text).items():
            idx.setdefault((r, k), []).append(m)
    return {k: v for k, v in sorted(idx.items()) if len(v) >= 2}


class RhymeAlliter(BaseGenerator):
    id, family = "rhyme.alliter", "compound"

    def tiers(self, ctx, P, st):
        rng, hi = ctx.rng, int(ctx.brief.max_len)
        allw = [m for m in P.get(("word",)) if 3 <= len(m.text) <= max(3, hi - 3)]
        if len(allw) < 4:
            return []
        gidx = {t: _index(g) for t, g in sorted(P.by_theme(("word",)).items())}
        gidx = {t: i for t, i in gidx.items() if i}
        aidx = _index(allw)
        if not aidx:
            return []
        gkeys, akeys = sorted(gidx), list(aidx)
        hits: dict = {}

        def build(a, b, rel, key, label):
            if a is b or a.text in b.text or b.text in a.text:
                return None
            return Draw(a.text + b.text, (a.text, b.text), lambda: (
                f"{gl(a.text, a.meaning)} and {gl(b.text, b.meaning)} {VERB[rel]} '{key}' ({label}): "
                f"a pair that sticks in the ear."))

        def themed():
            t = rng.choice(gkeys)
            rel, key = rng.choice(list(gidx[t]))
            pool = gidx[t][(rel, key)]
            return build(rng.choice(pool), rng.choice(pool), rel, key, theme_label((t,)))

        def anywhere():
            rel, key = rng.choice(akeys)
            return build(rng.choice(aidx[(rel, key)]), rng.choice(aidx[(rel, key)]), rel, key, "brief-related")

        def related_hits(a):
            if a.text not in hits:
                ka = keys_of(a.text)
                hits[a.text] = [(w, r) for w in P.neigh(a.text) if 3 <= len(w) <= hi - len(a.text)
                                for r, k in keys_of(w).items() if ka.get(r) == k]
            return hits[a.text]

        def neighbours():
            a = rng.choice(allw)
            h = related_hits(a)
            if not h:
                return None
            w, rel = rng.choice(h)
            return Draw(a.text + w, (a.text, w), lambda: (
                f"{gl(a.text, a.meaning)} and {gl(w, P.meaning(w))} are related words that {VERB[rel]} "
                f"'{keys_of(w)[rel]}', so the pair is easy to remember."))

        wide: dict = {}

        def wide_pair():
            if not wide:
                extra = {m.text: m for m in allw}
                for m in allw:
                    for w in P.neigh(m.text):
                        if 3 <= len(w) <= max(3, hi - 3) and w not in extra:
                            extra[w] = Morpheme(w, "word", P.meaning(w), "english", (), 0.0, "neighbor")
                wide["idx"] = _index(extra.values())
                wide["keys"] = list(wide["idx"])
            if not wide["keys"]:
                return None
            rel, key = rng.choice(wide["keys"])
            pool = wide["idx"][(rel, key)]
            return build(rng.choice(pool), rng.choice(pool), rel, key, "related")

        def triple():
            rel, key = rng.choice(akeys)
            pool = [m for m in aidx[(rel, key)] if len(m.text) <= 5]
            if len(pool) < 3:
                return None
            a, b, c = rng.choice(pool), rng.choice(pool), rng.choice(pool)
            if len({a.text, b.text, c.text}) < 3:
                return None
            return Draw(a.text + b.text + c.text, (a.text, b.text, c.text), lambda: (
                f"{a.text}, {b.text} and {c.text} {VERB[rel]} '{key}': a chant-like three-word name."))

        return ([themed] if gkeys else []) + [anywhere, neighbours, wide_pair, triple]
