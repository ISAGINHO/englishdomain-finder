"""blend.overlap: portmanteaus where the end of A overlaps the start of B (cogni + nexus -> cognexus)."""
from __future__ import annotations

from .base import BaseGenerator, Draw
from .text import gl, trim_tail_vowel

KINDS = ("word", "root", "combining")


def _of(ma: str, mb: str) -> str:
    return f"a coinage joining the ideas of '{ma}' and '{mb}'" if ma and mb else "a blend of both words"


class BlendOverlap(BaseGenerator):
    id, family = "blend.overlap", "blend"

    def tiers(self, ctx, P, st):
        rng, hi = ctx.rng, int(ctx.brief.max_len)
        ms = [m for m in P.widen(P.get(KINDS)) if len(m.text) >= 3]
        if len(ms) < 2:
            return []
        ends = {k: {} for k in (1, 2, 3)}
        starts = {k: {} for k in (1, 2, 3)}
        tends = {k: {} for k in (1, 2)}
        for m in ms:
            t = m.text
            for k in (1, 2, 3):
                if len(t) > k + 1:
                    ends[k].setdefault(t[-k:], []).append(m)
                    starts[k].setdefault(t[:k], []).append(m)
            tr = trim_tail_vowel(t)
            if tr != t:
                for k in (1, 2):
                    if len(tr) > k:
                        tends[k].setdefault(tr[-k:], []).append((m, tr))
        ck = {k: sorted(set(ends[k]) & set(starts[k])) for k in (1, 2, 3)}
        tk = {k: sorted(set(tends[k]) & set(starts[k])) for k in (1, 2)}

        def exact():
            k = rng.choice((1, 2, 2, 3))
            if not ck[k]:
                return None
            key = rng.choice(ck[k])
            a, b = rng.choice(ends[k][key]), rng.choice(starts[k][key])
            return self._mk(a, a.text, b, k, key, hi)

        def trimmed():
            k = rng.choice((1, 1, 2))
            if not tk[k]:
                return None
            key = rng.choice(tk[k])
            a, tr = rng.choice(tends[k][key])
            return self._mk(a, tr, rng.choice(starts[k][key]), k, key, hi)

        grams: dict = {}
        for m in ms:
            for i in range(1, len(m.text) - 2):
                grams.setdefault(m.text[i:i + 2], []).append((m, i))
        gkeys = sorted(k for k, v in grams.items() if len({x.text for x, _ in v}) >= 2)

        def crossover():
            key = rng.choice(gkeys)
            (a, i), (b, j) = rng.choice(grams[key]), rng.choice(grams[key])
            head, tail = a.text[:i + 2], b.text[j + 2:]
            if a is b or len(tail) < 2 or len(head) < 3 or len(head) < 0.4 * len(a.text) \
                    or len(b.text) - j < 0.4 * len(b.text) or len(head + tail) > hi:
                return None
            return Draw(head + tail, (a.text, b.text), lambda: (
                f"{gl(a.text, a.meaning)} and {gl(b.text, b.meaning)} share '{key}', so {head + tail} "
                f"hops from one word to the other at that point."))

        def chain():
            first = exact() if rng.random() < 0.6 else trimmed()
            if first is None:
                return None
            for k in (2, 1):
                pool = starts[k].get(first.name[-k:])
                if pool:
                    c = rng.choice(pool)
                    if c.text in first.name or len(first.name) + len(c.text) - k > hi:
                        return None
                    a, b = first.parts
                    name = first.name + c.text[k:]
                    return Draw(name, (a, b, c.text), lambda: (
                        f"{a}, {b} and {c.text} chained by overlaps: {name} stacks {P.meaning(a) or a}, "
                        f"{P.meaning(b) or b} and {P.meaning(c.text) or c.text}."))
            return None

        return [t for t, ok in ((exact, any(ck.values())), (trimmed, any(tk.values())), (crossover, bool(gkeys)),
                                 (chain, any(ck.values()))) if ok]

    @staticmethod
    def _mk(a, a_text, b, k, key, limit):
        if a is b or a.text in b.text or b.text in a.text or len(b.text) - k < 2:
            return None
        name = a_text + b.text[k:]
        if len(name) > limit:
            return None
        ma, mb = a.meaning, b.meaning
        return Draw(name, (a.text, b.text), lambda: (
            f"{gl(a.text, ma)} + {gl(b.text, mb)}: they overlap on '{key}', so {name} reads as {_of(ma, mb)}."))
