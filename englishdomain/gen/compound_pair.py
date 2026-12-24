"""compound.pair: two whole words from the SAME theme (or true neighbours), so the meaning is coherent."""
from __future__ import annotations

from .base import BaseGenerator, Draw
from .pools import Buckets
from .text import gl, theme_label


class CompoundPair(BaseGenerator):
    id, family = "compound.pair", "compound"

    def tiers(self, ctx, P, st):
        rng, hi = ctx.rng, int(ctx.brief.max_len)
        allw = [m for m in P.widen(P.get(("word",))) if len(m.text) >= 2]
        if len(allw) < 2:
            return []
        groups = P.by_theme(("word",))
        gkeys = sorted(groups)
        gb = {t: Buckets(g, lambda m: len(m.text)) for t, g in groups.items()}
        allb = Buckets(allw, lambda m: len(m.text))

        def pair(a, b, label):
            if b is None or a.text == b.text:
                return None
            name = a.text + b.text
            return Draw(name, (a.text, b.text), lambda: (
                f"{gl(a.text, a.meaning)} + {gl(b.text, b.meaning)}: two {label} words fused so the name carries both ideas."))

        def same_theme():
            t = rng.choice(gkeys)
            a = rng.choice(groups[t])
            return pair(a, gb[t].pick(rng, hi - len(a.text), 2), theme_label((t,)))

        def neighbours():
            a = rng.choice(allw)
            nb = [w for w in P.neigh(a.text) if len(a.text) + len(w) <= hi]
            if not nb:
                return None
            w = rng.choice(nb)
            m = P.index.get(w)
            if m is not None:
                return pair(a, m, "related")
            return Draw(a.text + w, (a.text, w), lambda: (
                f"{gl(a.text, a.meaning)} + {gl(w, P.meaning(w))}: two related words fused into one name."))

        def cross():
            a = rng.choice(allw)
            return pair(a, allb.pick(rng, hi - len(a.text), 2), "brief-related")

        def triple():
            a = allb.pick(rng, hi - 4, 2)
            b = allb.pick(rng, hi - len(a.text) - 2, 2) if a else None
            c = allb.pick(rng, hi - len(a.text) - len(b.text), 2) if b else None
            if c is None or len({a.text, b.text, c.text}) < 3:
                return None
            return Draw(a.text + b.text + c.text, (a.text, b.text, c.text), lambda: (
                f"{a.text} + {b.text} + {c.text}: a three-word compound built from short, brief-related words."))

        return ([same_theme] if gkeys else []) + [neighbours, cross, triple]
