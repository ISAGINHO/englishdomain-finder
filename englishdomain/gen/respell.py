"""respell.tweak: controlled respelling of a real word that stays pronounceable and guessable."""
from __future__ import annotations

from .base import DONE, BaseGenerator, Draw
from .text import VOWELS, edit_distance, gl, repair_suffix

LETTER_SWAPS = (("c", "k"), ("k", "c"), ("s", "z"), ("z", "s"), ("i", "y"), ("y", "i"), ("g", "j"))
GROUP_SWAPS = (("ck", "k"), ("ph", "f"), ("f", "ph"), ("oo", "u"), ("ee", "ea"), ("ea", "ee"), ("ou", "ow"),
               ("ight", "ite"), ("le", "el"), ("cks", "x"), ("ks", "x"), ("qu", "kw"), ("er", "or"), ("or", "er"))


def singles(w: str) -> list:
    """Every single, sensible respelling of `w` as (new_word, description); deduplicated, order stable."""
    out, seen = [], {w}

    def add(new, note):
        if new not in seen and len(new) >= 3:
            seen.add(new)
            out.append((new, note))

    for i, ch in enumerate(w):
        if i == 0:
            continue
        nxt = w[i + 1:i + 2]
        for a, b in LETTER_SWAPS:
            if ch == a and not (a == "c" and nxt in ("h", "e", "i", "y", "k")) and not (a == "k" and nxt in "e i y".split()):
                add(w[:i] + b + w[i + 1:], f"{a} written as {b}")
        if ch in VOWELS and 0 < i < len(w) - 1 and w[i - 1] not in VOWELS and w[i + 1] not in VOWELS:
            add(w[:i] + w[i + 1:], "drops an inner vowel")
    if w[0] == "c" and w[1:2] in ("a", "o", "u", "r", "l"):
        add("k" + w[1:], "c written as k")
    for a, b in GROUP_SWAPS:
        j = w.find(a, 1)
        if j > 0:
            add(w[:j] + b + w[j + len(a):], f"{a} written as {b}")
    if w.endswith("e") and len(w) > 4 and w[-2] not in VOWELS + "l":
        add(w[:-1], "drops the silent e")
    return out


class RespellTweak(BaseGenerator):
    id, family = "respell.tweak", "respell"

    def tiers(self, ctx, P, st):
        rng, hi = ctx.rng, int(ctx.brief.max_len)
        words = [m for m in P.widen(P.get(("word",)), 700, 40) if 4 <= len(m.text) <= hi + 1]
        if not words:
            return []
        cache: dict = {}

        def sing(w):
            if w not in cache:
                cache[w] = singles(w)
            return cache[w]

        def build(m, name, notes, max_dist):
            if name == m.text or name in P.index or edit_distance(name, m.text, max_dist) > max_dist \
                    or P.common_word(name):
                return None
            return Draw(name, (m.text,), lambda: (
                f"A respelling of {gl(m.text, m.meaning)}: {'; '.join(notes)}, so it still reads as the real word."))

        flat = [(m, n, d) for m in words for n, d in sing(m.text)]
        rng.shuffle(flat)
        it = iter(flat)

        def one():
            item = next(it, None)
            return DONE if item is None else build(item[0], item[1], [item[2]], 1)

        def two():
            m = rng.choice(words)
            s1 = sing(m.text)
            if not s1:
                return None
            n1, d1 = rng.choice(s1)
            s2 = sing(n1)
            if not s2:
                return None
            n2, d2 = rng.choice(s2)
            return build(m, n2, [d1, d2], 2)

        def three():
            m = rng.choice(words)
            cur, notes = m.text, []
            for _ in range(3):
                s = sing(cur)
                if not s:
                    return None
                cur, d = rng.choice(s)
                notes.append(d)
            return build(m, cur, notes, 3)

        def ended():
            m = rng.choice(words)
            s1 = sing(m.text)
            if not s1:
                return None
            n1, d1 = rng.choice(s1)
            e = rng.choice(("a", "o", "i", "io", "ix", "ly", "on"))
            return build(m, repair_suffix(n1, e), [d1, f"a light -{e} ending"], 4)

        return [one, two, three, ended]
