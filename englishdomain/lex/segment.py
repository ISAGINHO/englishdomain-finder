"""k-best dynamic-programming segmentation of a name into known words/morphemes."""
from __future__ import annotations

from typing import Callable, Optional

VOWELS = "aeiouy"
OVERLAP_COST = 0.7      # blends like cogn(i)+nexus share one letter
ELIDE_COST = 0.6        # a unit may lose its final vowel (cogni -> cogn)


def segment_k(name: str, unit_cost: Callable[[str], Optional[float]], k: int = 3, max_len: int = 32) -> list:
    """Return up to k cheapest segmentations as lists of unit strings ([] when none cover the whole name).

    unit_cost(s) -> cost or None for a candidate unit. Units may be elided (final vowel dropped) or overlap the
    previous unit by one letter; the returned pieces are always the full units (e.g. "cogni", "nexus").
    """
    n = len(name)
    if n < 3 or n > max_len or not name.isalpha():
        return []
    units: dict = {}        # end -> list of (start, display, cost)
    for s in range(n - 2):
        for e in range(s + 3, n + 1):
            sub = name[s:e]
            best = None
            c = unit_cost(sub)
            if c is not None:
                best = (sub, c)
            if e < n or True:
                for v in VOWELS:
                    c2 = unit_cost(sub + v)
                    if c2 is not None and (best is None or c2 + ELIDE_COST < best[1]):
                        best = (sub + v, c2 + ELIDE_COST)
            if best:
                units.setdefault(e, []).append((s, best[0], best[1]))
    table = [[] for _ in range(n + 1)]       # table[i] = [(cost, pieces)]
    table[0] = [(0.0, [])]
    for e in range(3, n + 1):
        cands = []
        for s, disp, c in units.get(e, ()):
            for p, extra in ((s, 0.0), (s + 1, OVERLAP_COST)):
                if p == 0 and extra:
                    continue
                for pc, pieces in table[p] if p <= n else ():
                    if extra and not pieces:
                        continue
                    cands.append((pc + c + extra, pieces + [disp]))
        cands.sort(key=lambda x: (x[0], len(x[1])))
        seen, kept = set(), []
        for cost, pieces in cands:
            key = tuple(pieces)
            if key not in seen:
                seen.add(key)
                kept.append((cost, pieces))
            if len(kept) >= k:
                break
        table[e] = kept
    return [p for _, p in table[n]]
