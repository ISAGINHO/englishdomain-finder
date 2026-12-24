"""GeneratorMux: weighted round-robin over generator streams; survives raising/exhausted generators."""
from __future__ import annotations

from typing import Dict, Iterator, List, Optional

from ..contracts import Candidate, GenContext
from .dedupe import NearDup
from .settings import GenSettings


class GeneratorMux:
    def __init__(self, generators, ctx: GenContext, weights: Optional[Dict[str, float]] = None,
                 settings: Optional[GenSettings] = None):
        self.ctx = ctx
        self.settings = settings or GenSettings.from_env()
        self._gens = {g.id: g for g in generators}
        self._iters: dict = {}
        self._cur: Dict[str, float] = {}
        self._emitted: set = set()
        self._weights: Dict[str, float] = {}
        self.notes: List[str] = []
        self.dropped: Dict[str, str] = {}
        self.counts: Dict[str, int] = {i: 0 for i in self._gens}
        self.weights = weights or {}

    # ---- weights (settable at runtime by the Brain)
    @property
    def weights(self) -> Dict[str, float]:
        return dict(self._weights)

    @weights.setter
    def weights(self, w: Dict[str, float]) -> None:
        clean = {}
        for k, v in (w or {}).items():
            try:
                clean[str(k)] = max(0.0, float(v))
            except (TypeError, ValueError):
                self.notes.append(f"ignored bad weight for {k!r}")
        self._weights = clean

    @property
    def alive(self) -> List[str]:
        return [i for i in self._gens if i not in self.dropped]

    # ---- internals
    def _drop(self, gid: str, reason: str) -> None:
        self.dropped[gid] = reason
        self.notes.append(f"generator {gid} dropped: {reason}")

    def _pull(self, gid: str) -> Optional[Candidate]:
        for _ in range(200):                           # skip names another generator already produced
            try:
                it = self._iters.get(gid)
                if it is None:
                    it = self._iters[gid] = iter(self._gens[gid].stream(self.ctx))
                c = next(it)
            except StopIteration:
                self._drop(gid, "exhausted")
                return None
            except Exception as e:
                self._drop(gid, f"raised {type(e).__name__}: {e}")
                return None
            if c.name in self._emitted:
                continue
            self._emitted.add(c.name)
            self.counts[gid] = self.counts.get(gid, 0) + 1
            return c
        return None

    def _choose(self, ids: List[str]) -> str:
        """Smooth weighted round-robin (deterministic; equal weights = plain round-robin)."""
        ws = {i: self._weights.get(i, 1.0) for i in ids}
        if sum(ws.values()) <= 0:
            ws = {i: 1.0 for i in ids}
        total = sum(ws.values())
        for i in ids:
            self._cur[i] = self._cur.get(i, 0.0) + ws[i]
        best = max(ids, key=lambda i: self._cur[i])
        self._cur[best] -= total
        return best

    def _resolve(self, recipe: Optional[str]) -> List[str]:
        ids = self.alive
        if recipe is None:
            return ids
        hit = [i for i in ids if i == recipe or i.startswith(recipe + ".") or self._gens[i].family == recipe]
        if not hit and recipe not in self._gens:
            self.notes.append(f"unknown recipe {recipe!r}")
        return hit

    # ---- public
    def __iter__(self) -> Iterator[Candidate]:
        return self

    def __next__(self) -> Candidate:
        while True:
            ids = self.alive
            if not ids:
                raise StopIteration
            c = self._pull(self._choose(ids))
            if c is not None:
                return c

    def next_batch(self, n: int, recipe: Optional[str] = None) -> List[Candidate]:
        """Up to n candidates (no near-duplicates inside the batch); only from `recipe` when given."""
        out: List[Candidate] = []
        nd = NearDup(self.settings.near_dup_min_len)
        cap, tries = max(0, n) * self.settings.batch_attempts + 100, 0
        while len(out) < n and tries < cap:
            ids = [i for i in self._resolve(recipe) if i not in self.dropped]
            if not ids:
                break
            tries += 1
            c = self._pull(self._choose(ids))
            if c is not None and nd.add(c.name):
                out.append(c)
        return out
