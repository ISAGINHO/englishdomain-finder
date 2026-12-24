"""markov.theme: letter n-gram coinages trained on the theme's morphemes (they sound like the theme)."""
from __future__ import annotations

from itertools import accumulate

from .base import BaseGenerator, Draw
from .text import gl, theme_label

TEMPS = (0.8, 1.0, 1.25, 1.6)
KINDS = ("word", "root", "combining", "prefix")


class MarkovTheme(BaseGenerator):
    id, family = "markov.theme", "markov"

    def tiers(self, ctx, P, st):
        rng, hi = ctx.rng, int(ctx.brief.max_len)
        corpus = [m for m in P.get(KINDS) if len(m.text) >= 3][:st.markov_corpus_limit]
        if len(corpus) < 3:
            return []
        known = {m.text for m in corpus}
        first, last = {}, {}
        for m in corpus:
            first.setdefault(m.text[:2], m)
            last.setdefault(m.text[-2:], m)
        raw = {n: {} for n in (1, 2, 3)}
        for m in corpus:
            for n in raw:
                s = "^" * n + m.text + "$"
                for i in range(n, len(s)):
                    d = raw[n].setdefault(s[i - n:i], {})
                    d[s[i]] = d.get(s[i], 0) + 1
        models = {}
        for n, tab in raw.items():
            for ti, t in enumerate(TEMPS):
                models[(n, ti)] = {c: (sorted(d), list(accumulate(d[k] ** (1.0 / t) for k in sorted(d))))
                                   for c, d in tab.items()}
        label = theme_label(ctx.brief.themes)

        def sample(order, ti, limit):
            s, out = "^" * order, ""
            for _ in range(limit + 1):
                row = None
                for n in range(order, 0, -1):
                    row = models[(n, ti)].get(s[-n:])
                    if row:
                        break
                if not row:
                    return None
                ch = rng.choices(row[0], cum_weights=row[1])[0]
                if ch == "$":
                    return out
                out += ch
                s += ch
            return None

        def mk(name):
            if name in known:
                return None
            a, b = first.get(name[:2]) or corpus[0], last.get(name[-2:]) or corpus[-1]
            parts = (a.text,) if a is b else (a.text, b.text)
            return Draw(name, parts, lambda: (
                f"Invented coinage trained on the sound of {label} words: it opens like {gl(a.text, a.meaning)} "
                f"and closes like {b.text}."))

        def coin(ti_choices, orders):
            name = sample(rng.choice(orders), rng.choice(ti_choices), hi)
            return mk(name) if name else None

        def join():
            x, y = sample(2, 1, 5), sample(2, 1, 5)
            return mk(x + y) if x and y and len(x) >= 3 and len(y) >= 3 else None

        return [lambda: coin((0, 1, 2), (2, 3)), lambda: coin((2, 3), (2, 3, 1)), join]
