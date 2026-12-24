"""clip.word: shorten long theme words to a strong 4-6 letter core (algorithm -> algo, quantum -> quanta)."""
from __future__ import annotations

from .base import BaseGenerator, Draw
from .text import ONSETS, VOWELS, gl, repair_suffix

ENDINGS = ("a", "o", "i", "y", "ia", "io", "ix", "on", "um", "is", "ora", "ex", "ly", "ify", "eo", "ar", "el")


class ClipWord(BaseGenerator):
    id, family = "clip.word", "clip"

    def tiers(self, ctx, P, st):
        rng = ctx.rng
        src = [m for m in P.widen(P.get(("word", "root")), 250) if len(m.text) >= 6]
        if len(src) < 2:
            return []
        cuts: dict = {}

        def cores(m):
            """(core, ends_on_syllable_boundary) for prefixes of 3-6 letters that leave >= 2 letters behind."""
            if m.text not in cuts:
                sy, out, acc = P.syl(m.text), [], ""
                for i, s in enumerate(sy[:-1]):
                    acc += s
                    if 3 <= len(acc) <= 6:
                        out.append((acc, True))
                    nxt = sy[i + 1]
                    if nxt[0] not in VOWELS and nxt[0] in ONSETS and 3 <= len(acc) + 1 <= 6:
                        out.append((acc + nxt[0], False))
                cuts[m.text] = [(c, b) for c, b in out if len(m.text) - len(c) >= 3]
            return cuts[m.text]

        def clash(name, m):
            return name == m.text or P.common_word(name)

        def clip():
            m = rng.choice(src)
            cs = [c for c, b in cores(m) if b and len(c) >= 4]
            if not cs:
                return None
            c = rng.choice(cs)
            return None if clash(c, m) else Draw(c, (m.text,), lambda: (
                f"{c}: a clipped core of {gl(m.text, m.meaning)}, keeping its first stressed syllable(s)."))

        def onset_vowel():
            m = rng.choice(src)
            cs = [c for c, b in cores(m) if not b and c[-1] not in VOWELS]
            if not cs:
                return None
            core = rng.choice(cs)
            name = core + rng.choice("aoie")
            return None if clash(name, m) else Draw(name, (m.text,), lambda: (
                f"{name}: {core} (a clip of {gl(m.text, m.meaning)}) closed with a soft vowel."))

        def ending():
            m = rng.choice(src)
            cs = [c for c, b in cores(m) if b]
            if not cs:
                return None
            c, e = rng.choice(cs), rng.choice(ENDINGS)
            name = repair_suffix(c, e)
            return None if clash(name, m) else Draw(name, (m.text, "-" + e), lambda: (
                f"{name}: the core {c} of {gl(m.text, m.meaning)} with the light ending -{e}."))

        def pair():
            a, b = rng.choice(src), rng.choice(src)
            ca = [c for c, _ in cores(a) if len(c) <= 5]
            cb = [c for c, _ in cores(b) if len(c) <= 5]
            if a is b or not ca or not cb:
                return None
            x, y = rng.choice(ca), rng.choice(cb)
            name = x + ("" if x[-1] in VOWELS or y[0] in VOWELS else rng.choice("oia")) + y
            return Draw(name, (a.text, b.text), lambda: (
                f"{x}- (clip of {gl(a.text, a.meaning)}) + -{y} (clip of {gl(b.text, b.meaning)}): two clipped cores fused."))

        return [clip, onset_vowel, ending, pair]
