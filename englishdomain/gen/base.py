"""BaseGenerator: tiered sampling + vetting + the never-raise stream loop shared by all generators."""
from __future__ import annotations

from typing import Callable, Iterator, List, NamedTuple, Optional

from ..contracts import Candidate, GenContext
from .phonotactics import plausible
from .pools import Pools
from .settings import GenSettings
from .style import StyleBias

try:                                               # reuse the project's blocklist, with a safe fallback
    from ..lexicon import BLOCKED_FRAGMENTS as _LEX_BLOCKED
except Exception:                                  # pragma: no cover
    _LEX_BLOCKED = ["fuck", "shit", "cunt", "dick", "cock", "piss", "slut", "whor", "rape", "nazi", "fag",
                    "nig", "porn", "sex", "anus", "tit", "cum", "kkk"]
BLOCKED = tuple(sorted(set(_LEX_BLOCKED)))
DONE = object()                                    # a tier returns DONE when its finite supply is used up


class Draw(NamedTuple):
    name: str
    parts: tuple
    note: Callable[[], str]                        # lazily builds the one-sentence rationale


class Vetter:
    """Hard rules every candidate must pass: letters only, length, blocklist, avoid list, plausibility."""

    def __init__(self, ctx: GenContext):
        b = ctx.brief
        self.lo, self.hi = int(b.min_len), int(b.max_len)
        avoid = [str(a).lower() for a in (b.avoid or ()) if a and str(a).strip()]
        self.blocked = BLOCKED + tuple(a for a in avoid if a.isalpha())

    def ok(self, name: str) -> bool:
        if not self.lo <= len(name) <= self.hi:
            return False
        for f in self.blocked:
            if f in name:
                return False
        return plausible(name)


class BaseGenerator:
    id = ""
    family = ""

    def __init__(self, settings: Optional[GenSettings] = None):
        self.settings = settings
        self.errors: List[str] = []
        self.exhausted = False

    def tiers(self, ctx: GenContext, pools: Pools, st: GenSettings) -> List[Callable[[], object]]:
        """Return draw functions, richest-meaning first. Each returns Draw, None (miss) or DONE."""
        return []

    def stream(self, ctx: GenContext) -> Iterator[Candidate]:
        st = self.settings or GenSettings.from_env()
        try:
            vet = Vetter(ctx)
            if vet.lo > vet.hi:
                return
            pools = Pools(ctx, st)
            tiers = self.tiers(ctx, pools, st)
            style = StyleBias(ctx.brief.style, pools, st.style_floor)
        except Exception as e:
            self.errors.append(f"{self.id} setup: {type(e).__name__}: {e}")
            return
        emitted: set = set()
        rng, tier, miss, errs = ctx.rng, 0, 0, 0
        while tier < len(tiers):
            cand = None
            try:
                d = tiers[tier]()
                if d is DONE:
                    tier, miss = tier + 1, 0
                    continue
                if d is not None and d.name not in emitted and vet.ok(d.name) and not _seen(ctx, d.name) \
                        and style.accept(d.name, d.parts, rng):
                    emitted.add(d.name)
                    parts = tuple(d.parts) or (d.name,)
                    note = d.note() or ""
                    cand = Candidate(d.name, self.id, self.family, parts,
                                     note if note.strip() else f"{d.name}: built from {' + '.join(parts)}.",
                                     pools.themes_of(parts), {"tier": tier})
            except Exception as e:
                errs += 1
                if len(self.errors) < 20:
                    self.errors.append(f"{self.id} tier {tier}: {type(e).__name__}: {e}")
                if errs >= 25:
                    return
            if cand is not None:
                miss = 0
                yield cand
            else:
                miss += 1
                if miss >= st.patience:
                    tier, miss = tier + 1, 0
        self.exhausted = True


def _seen(ctx: GenContext, name: str) -> bool:
    try:
        return bool(ctx.seen(name))
    except Exception:
        return False
