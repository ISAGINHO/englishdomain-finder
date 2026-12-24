"""classical.compound: Greek/Latin combining forms with correct linking vowels, plus classical endings."""
from __future__ import annotations

from .base import BaseGenerator, Draw
from .text import VOWELS, gl, trim_tail_vowel

SUFFIXES = (("ion", "act or state"), ("ium", "element, place"), ("ora", "plural, realm"), ("ix", "agent"),
            ("on", "unit, particle"), ("is", "state"), ("us", "thing"), ("um", "thing"), ("ia", "domain"),
            ("ax", "agent"), ("ex", "agent"), ("or", "doer"), ("eon", "age, being"), ("oid", "resembling"),
            ("ica", "matters of"), ("ara", "place"), ("ine", "of the nature of"))
PREFIXES = (("neo", "new"), ("pan", "all"), ("omni", "all"), ("meta", "beyond"), ("hyper", "over"),
            ("ultra", "beyond"), ("proto", "first"), ("syn", "together"), ("para", "beside"), ("trans", "across"),
            ("uni", "one"), ("pro", "forward"))
ROOTS = ("combining", "root", "prefix")


def link_vowel(origin: str) -> str:
    return "i" if origin == "latin" else "o"


def combine(a_text: str, a_origin: str, b: str):
    """Join combining form `a` to `b`; returns (name, link) with link '' when no vowel was needed."""
    stem, link = a_text, ""
    if stem[-1] not in VOWELS + "y":
        link = link_vowel(a_origin)
        stem += link
    if b[0] in VOWELS:
        return stem[:-1] + b, ""
    return stem + b, link


def _of(ma: str, mb: str) -> str:
    return f"a learned coinage joining '{ma}' and '{mb}'" if ma and mb else "a learned compound"


class ClassicalCompound(BaseGenerator):
    id, family = "classical.compound", "classical"

    def tiers(self, ctx, P, st):
        rng = ctx.rng
        base = P.get(ROOTS, origin=("greek", "latin")) or P.get(ROOTS)
        words = P.get(("word", "root", "combining"), origin=("greek", "latin")) or base
        if len(base) < 2 or len(words) < 2:
            return []
        sfx = list(SUFFIXES) + [(m.text, m.meaning) for m in P.get(("suffix",), origin=("greek", "latin"))
                                if m.text not in dict(SUFFIXES)]
        pfx = list(PREFIXES) + [(m.text, m.meaning) for m in P.get(("prefix",), origin=("greek", "latin"))
                                if m.text not in dict(PREFIXES)]

        def pair():
            a, b = rng.choice(base), rng.choice(words)
            if a is b or a.text == b.text:
                return None
            name, link = combine(a.text, a.origin, b.text)
            how = f"joined with the {'Latin' if a.origin == 'latin' else 'Greek'} linking vowel '{link}'" if link \
                else "joined directly"
            return Draw(name, (a.text, b.text), lambda: (
                f"{gl(a.text, a.meaning)} + {gl(b.text, b.meaning)}, {how}: {name} reads as {_of(a.meaning, b.meaning)}."))

        def with_suffix():
            a = rng.choice(base)
            s, sm = rng.choice(sfx)
            if s[0] in VOWELS:
                stem = trim_tail_vowel(a.text, 2)
            else:
                stem = a.text if a.text[-1] in VOWELS else a.text + link_vowel(a.origin)
            return Draw(stem + s, (a.text, "-" + s), lambda: (
                f"{gl(a.text, a.meaning)} with the classical ending -{s}: a Greek/Latin-style name for '{a.meaning or a.text}'."))

        def triple():
            a, b = rng.choice(base), rng.choice(words)
            s, _ = rng.choice(sfx)
            if a is b:
                return None
            core, _l = combine(a.text, a.origin, b.text)
            name = (trim_tail_vowel(core, 3) if s[0] in VOWELS else core) + s
            return Draw(name, (a.text, b.text, "-" + s), lambda: (
                f"{a.text} + {b.text} + -{s}: a three-part learned compound meaning {_of(a.meaning, b.meaning)}."))

        def prefixed():
            (p, pm), a = rng.choice(pfx), rng.choice(base)
            stem = a.text if a.text[-1] in VOWELS or rng.random() < 0.5 else a.text + link_vowel(a.origin)
            s, _ = rng.choice(sfx) if rng.random() < 0.5 else ("", "")
            if s:
                stem = trim_tail_vowel(stem, 2) if s[0] in VOWELS else stem
            head = p[:-1] if p[-1] == stem[0] and p[-1] in VOWELS else p
            name = head + stem + s
            parts = (p + "-", a.text) + (("-" + s,) if s else ())
            return Draw(name, parts, lambda: (
                f"{p}- ({pm}) + {gl(a.text, a.meaning)}{' + -' + s if s else ''}: {name} means '{pm} {a.meaning or a.text}'."))

        def triple_roots():
            a, b, c = rng.choice(base), rng.choice(base), rng.choice(words)
            if len({a.text, b.text, c.text}) < 3:
                return None
            ab, _l = combine(a.text, a.origin, b.text)
            name, _l2 = combine(ab, b.origin, c.text)
            return Draw(name, (a.text, b.text, c.text), lambda: (
                f"{a.text} + {b.text} + {c.text}: a chain of three classical roots."))

        return [pair, with_suffix, triple, prefixed, triple_roots]
