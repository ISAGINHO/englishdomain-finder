"""affix.brand: a clean stem + a brand-style suffix/prefix, with spelling repair at the seam."""
from __future__ import annotations

from .base import BaseGenerator, Draw
from .text import gl, repair_prefix, repair_suffix

SUFFIXES = ("ly", "io", "ify", "ora", "ix", "ex", "ium", "ia", "eo", "ico", "ity", "ist", "ize", "able", "ous",
            "ic", "er", "ar", "el", "ie", "ster", "ova", "ery", "ify", "ly")
PREFIXES = ("un", "re", "neo", "pan", "omni", "meta", "ultra", "hyper", "pro", "uni", "inter", "trans", "syn", "co", "de")


class AffixBrand(BaseGenerator):
    id, family = "affix.brand", "affix"

    def tiers(self, ctx, P, st):
        rng = ctx.rng
        stems = [m for m in P.get(("word", "root", "combining")) if len(m.text) >= 3]
        if not stems:
            return []
        sfx = [(s, "") for s in dict.fromkeys(SUFFIXES)] + [(m.text, m.meaning) for m in P.get(("suffix",))
                                                           if m.text not in SUFFIXES]
        pfx = [(p, "") for p in PREFIXES] + [(m.text, m.meaning) for m in P.get(("prefix",)) if m.text not in PREFIXES]

        def stem_of(m):
            sy = P.syl(m.text)
            s = "".join(sy[:rng.randint(1, len(sy))])
            return s if len(s) >= 3 else None

        def suffixed():
            m = rng.choice(stems)
            stem, (s, sm) = stem_of(m), rng.choice(sfx)
            if not stem:
                return None
            name = repair_suffix(stem, s)
            return Draw(name, (m.text, "-" + s), lambda: (
                f"{gl(m.text, m.meaning)} given the brand-style ending -{s}{' (' + sm + ')' if sm else ''}: "
                f"{name} signals '{m.meaning or m.text}' in a ready-to-brand shape."))

        def prefixed():
            m = rng.choice(stems)
            stem, (p, pm) = stem_of(m), rng.choice(pfx)
            if not stem:
                return None
            name = repair_prefix(p, stem)
            return Draw(name, (p + "-", m.text), lambda: (
                f"{p}-{' (' + pm + ')' if pm else ''} + {gl(m.text, m.meaning)}: {name} adds a prefix to '{m.meaning or m.text}'."))

        def both():
            m = rng.choice(stems)
            stem, (p, pm), (s, sm) = stem_of(m), rng.choice(pfx), rng.choice(sfx)
            if not stem:
                return None
            name = repair_suffix(repair_prefix(p, stem), s)
            return Draw(name, (p + "-", m.text, "-" + s), lambda: (
                f"{p}- + {gl(m.text, m.meaning)} + -{s}: a fully affixed coinage around '{m.meaning or m.text}'."))

        return [suffixed, prefixed, both]
