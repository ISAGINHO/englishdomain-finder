"""blend.splice: start of A (cut at a syllable boundary) + end of B (cut at a syllable boundary)."""
from __future__ import annotations

from math import ceil

from .base import BaseGenerator, Draw
from .pools import Pools
from .text import gl

KINDS = ("word", "root", "combining")


class BlendSplice(BaseGenerator):
    id, family = "blend.splice", "blend"

    def tiers(self, ctx, P: Pools, st):
        rng = ctx.rng
        allm = [m for m in P.widen(P.get(KINDS)) if len(m.text) >= 4]
        groups = [g for g in P.by_theme(KINDS).values() if len(g) >= 2]
        if len(allm) < 2:
            return []

        def keep(piece: str, src: str) -> bool:
            return len(piece) >= 3 and len(piece) >= ceil(0.4 * len(src))

        def splice(pa, pb):
            a, b = rng.choice(pa), rng.choice(pb)
            if a is b:
                return None
            sa, sb = P.syl(a.text), P.syl(b.text)
            i, j = rng.randint(1, len(sa)), rng.randint(1, len(sb))
            if i == len(sa) and j == len(sb):
                return None
            head, tail = "".join(sa[:i]), "".join(sb[len(sb) - j:])
            if not (keep(head, a.text) and keep(tail, b.text)):
                return None
            name = head + tail
            return Draw(name, (a.text, b.text), lambda: (
                f"{head}- from {gl(a.text, a.meaning)} + -{tail} from {gl(b.text, b.meaning)}: "
                f"a splice that keeps the start of one word and the end of the other."))

        def same_theme():
            return splice(*(2 * [rng.choice(groups)]))

        def any_pair():
            return splice(allm, allm)

        def triple():
            a, b, c = rng.choice(allm), rng.choice(allm), rng.choice(allm)
            sa, sb, sc = P.syl(a.text), P.syl(b.text), P.syl(c.text)
            h, m, t = sa[0], rng.choice(sb), sc[-1]
            if len({a.text, b.text, c.text}) < 3 or min(len(h), len(m), len(t)) < 2:
                return None
            name = h + m + t
            return Draw(name, (a.text, b.text, c.text), lambda: (
                f"{h}- ({a.text}) + -{m}- ({b.text}) + -{t} ({c.text}): three word-pieces spliced into one coinage."))

        return ([same_theme] if groups else []) + [any_pair, triple]
