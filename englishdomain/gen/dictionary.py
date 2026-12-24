"""dictionary.theme: plain real words that fit the theme (short, familiar), then their near neighbours/forms."""
from __future__ import annotations

from .base import DONE, BaseGenerator, Draw
from .text import gl, repair_suffix, theme_label

FORMS = ("s", "er", "ers", "ing", "ed", "y", "ly", "ness", "ful", "less", "able", "al")


class DictionaryTheme(BaseGenerator):
    id, family = "dictionary.theme", "dictionary"

    def tiers(self, ctx, P, st):
        rng, lo, hi = ctx.rng, int(ctx.brief.min_len), int(ctx.brief.max_len)
        base = [m for m in P.get(("word",)) if lo <= len(m.text) <= hi]
        if not base:
            return []
        familiar = [m for m in base if m.freq >= 2.5] or base
        label = theme_label(ctx.brief.themes)
        order1 = list(familiar)
        rng.shuffle(order1)
        it1 = iter(order1)
        queue: list = []

        def plain():
            m = next(it1, None)
            if m is None:
                return DONE
            return Draw(m.text, (m.text,), lambda: (
                f"{gl(m.text, m.meaning)}: a plain English word that fits {label}."))

        def neighbours():
            if not queue:
                srcs = list(base)
                rng.shuffle(srcs)
                for m in srcs:
                    for w in P.neigh(m.text):
                        if lo <= len(w) <= hi and w not in P.index:
                            queue.append((w, m))
                    if len(queue) > 5000:
                        break
                rng.shuffle(queue)
                queue.append(None)
            item = queue.pop(0) if queue else None
            if item is None:
                return DONE
            w, m = item
            return Draw(w, (w,), lambda: f"{gl(w, P.meaning(w))}: a real English word close in meaning to '{m.text}'.")

        def derived():
            m = rng.choice(base)
            w = m.text if rng.random() < 0.5 else (rng.choice(P.neigh(m.text) or [m.text]))
            form = repair_suffix(w, rng.choice(FORMS))
            if form == w or not lo <= len(form) <= hi or not P.is_word(form):
                return None
            return Draw(form, (w,), lambda: f"{form}: an inflected or derived form of the real word '{w}' ({label}).")

        return [plain, neighbours, derived]
