"""Stream pool: one lazy candidate stream per arm, built from the contract's `Generator` objects."""
from __future__ import annotations

from dataclasses import replace

from ..contracts import Brief, Candidate, GenContext


def normalize_generators(obj) -> list:
    """Accept a list of Generators, or an object exposing `.generators` (list or callable); [] otherwise."""
    if obj is None:
        return []
    gens = getattr(obj, "generators", None)
    if callable(gens):
        gens = gens()
    if gens is None:
        gens = obj
    try:
        return [g for g in list(gens) if hasattr(g, "stream") and getattr(g, "id", None)]
    except TypeError:
        return [obj] if hasattr(obj, "stream") and getattr(obj, "id", None) else []


class StreamPool:
    def __init__(self, generators: list, lexicon, rng, seen):
        self.gens = {g.id: g for g in generators}
        self.lexicon, self.rng, self.seen = lexicon, rng, seen
        self.streams: dict[str, object] = {}
        self.errors: list[str] = []

    def recipes(self) -> list[str]:
        return list(self.gens)

    def family(self, recipe: str) -> str:
        g = self.gens.get(recipe)
        return getattr(g, "family", "") if g else ""

    def reset(self, rng=None) -> None:
        """Drop all streams (they are re-created lazily, so generators re-read an enlarged lexicon)."""
        self.streams.clear()
        if rng is not None:
            self.rng = rng

    def pull(self, arm_key: str, recipe: str, brief: Brief, theme: str, lo: int, hi: int, n: int):
        """Take up to n candidates from the arm's stream. Returns (candidates, exhausted_flag)."""
        gen = self.gens.get(recipe)
        if gen is None:
            return [], True
        it = self.streams.get(arm_key)
        if it is None:
            variant = replace(brief, themes=(theme,) if theme else tuple(brief.themes), min_len=lo, max_len=hi,
                              families=())
            try:
                it = iter(gen.stream(GenContext(variant, self.lexicon, self.rng, self.seen)))
            except Exception as e:                       # noqa: BLE001 - generators must not raise, but be safe
                self.errors.append(f"{recipe}: {e}")
                return [], True
            self.streams[arm_key] = it
        out: list[Candidate] = []
        try:
            while len(out) < n:
                c = next(it)
                if isinstance(c, Candidate):
                    out.append(c)
        except StopIteration:
            return out, True
        except Exception as e:                           # noqa: BLE001
            self.errors.append(f"{recipe}: {e}")
            return out, True
        return out, False
