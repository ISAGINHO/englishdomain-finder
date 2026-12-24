"""Thin adapter between the Brain and the generators.

The Brain pulls one stream per arm straight from each Generator, so the mux-level near-duplicate filter (gen.NearDup)
never runs. `shared_filter` wraps every generator so ONE NearDup is shared by all of an engine's streams, and drops
inflected dictionary forms (gen tier 2: 'motors', 'logics') which make poor brand names."""
from __future__ import annotations

from typing import Iterator

from .contracts import Candidate, GenContext


class FilteredGenerator:
    """Generator that forwards `inner` but skips spelling twins / edit-1 neighbours and inflected dictionary forms."""

    def __init__(self, inner, near) -> None:
        self.inner, self.near = inner, near
        self.id, self.family = inner.id, inner.family

    def stream(self, ctx: GenContext) -> Iterator[Candidate]:
        for c in self.inner.stream(ctx):
            try:
                if c.family == "dictionary" and (c.meta or {}).get("tier", 0) >= 2:
                    continue
                if not self.near.add(c.name):
                    continue
            except Exception:                                  # noqa: BLE001 - a filter must never kill a stream
                pass
            yield c


def shared_filter(generators: list) -> list:
    """Wrap generators with one shared NearDup (falls back to the plain generators if gen.dedupe is missing)."""
    try:
        from .gen.dedupe import NearDup                        # noqa: PLC0415
    except ImportError:
        return list(generators)
    near = NearDup()
    return [FilteredGenerator(g, near) for g in generators]
