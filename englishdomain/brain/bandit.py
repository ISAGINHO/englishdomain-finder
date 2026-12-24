"""Multi-armed bandit over arms = (recipe id, theme, length bucket).

Reward per check = available-and-accepted / cost spent (cache 0.05, dns 0.2, rdap 1.0 per check).
Thompson sampling on the per-check success rate, divided by the arm's average cost per check. Evidence decays
(lazily, per global step) so a recipe that dried up is abandoned; recipe-level pooling lets "recipe A is dead"
carry over to its other themes/lengths; 10% of pulls explore (but never arms that are confidently dead).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

POOL_K = 3.0          # pseudo-counts of recipe-level evidence lent to a fresh arm
PRIOR_CAP = 3.0       # bound on any learned/critique prior per arm (pseudo-counts)


def arm_key(recipe: str, theme: str, lo: int, hi: int) -> str:
    return f"{recipe}|{theme}|{lo}-{hi}"


@dataclass
class Arm:
    recipe: str
    theme: str
    lo: int
    hi: int
    pulls: int = 0
    checks: float = 0.0
    successes: float = 0.0
    failures: float = 0.0
    cost: float = 0.0
    step: int = 0
    last_used: str = ""
    exhausted: bool = False        # stream ended / saturated; not persisted (revived by the ladder)

    @property
    def key(self) -> str:
        return arm_key(self.recipe, self.theme, self.lo, self.hi)

    def row(self) -> dict:
        return {"arm": self.key, "recipe": self.recipe, "theme": self.theme, "lo": self.lo, "hi": self.hi,
                "pulls": self.pulls, "checks": self.checks, "successes": self.successes,
                "failures": self.failures, "cost": self.cost, "step": self.step, "last_used": self.last_used}


class Bandit:
    def __init__(self, rng, decay: float = 0.985, explore: float = 0.10):
        self.rng, self.decay, self.explore = rng, decay, explore
        self.arms: dict[str, Arm] = {}
        self.priors: dict[tuple, list] = {}          # (recipe|"", theme|"") -> [a, b], bounded
        self.step = 0
        self.lock = threading.RLock()

    # ---- arms -------------------------------------------------------------------
    def add(self, recipe: str, theme: str, lo: int, hi: int, saved: dict | None = None) -> Arm:
        with self.lock:
            k = arm_key(recipe, theme, lo, hi)
            if k in self.arms:
                return self.arms[k]
            a = Arm(recipe, theme, lo, hi)
            if saved:
                for f in ("pulls", "checks", "successes", "failures", "cost", "step", "last_used"):
                    setattr(a, f, saved.get(f, getattr(a, f)))
            self.arms[k] = a
            return a

    def _decayed(self, a: Arm) -> tuple[float, float, float, float]:
        """(checks, successes, failures, cost) after lazily applying decay since the arm's last update."""
        f = self.decay ** max(0, self.step - a.step)
        return a.checks * f, a.successes * f, a.failures * f, a.cost * f

    def set_prior(self, recipe: str, theme: str, a: float, b: float) -> None:
        with self.lock:
            self.priors[(recipe, theme)] = [min(max(a, 0.0), PRIOR_CAP), min(max(b, 0.0), PRIOR_CAP)]

    def _prior(self, arm: Arm) -> tuple[float, float]:
        pa = pb = 0.0
        for k in ((arm.recipe, arm.theme), (arm.recipe, ""), ("", arm.theme)):
            if k in self.priors and k != ("", ""):
                pa += self.priors[k][0]
                pb += self.priors[k][1]
        return min(pa, PRIOR_CAP + 1), min(pb, PRIOR_CAP + 1)

    def _recipe_rates(self) -> dict:
        """Pooled (rate, evidence weight) per recipe over all its arms (computed once per selection)."""
        acc: dict[str, list] = {}
        for a in self.arms.values():
            _, ds, df, _ = self._decayed(a)
            x = acc.setdefault(a.recipe, [0.0, 0.0])
            x[0], x[1] = x[0] + ds, x[1] + df
        return {r: ((s / (s + f)) if s + f else 0.0, s + f) for r, (s, f) in acc.items()}

    def posterior(self, arm: Arm, rates: dict | None = None) -> tuple[float, float, float]:
        """(alpha, beta, avg cost per check)."""
        ch, s, f, cost = self._decayed(arm)
        pa, pb = self._prior(arm)
        rate, n = (rates if rates is not None else self._recipe_rates()).get(arm.recipe, (0.0, 0.0))
        w = POOL_K * min(1.0, n / 10.0) * (1.0 if ch < 20 else 0.3)     # lend recipe evidence to young arms
        alpha = 1.0 + s + pa + w * rate
        beta = 1.0 + f + pb + w * (1.0 - rate)
        avg_cost = (cost + 2.0) / (ch + 2.0)
        return alpha, beta, max(avg_cost, 0.05)

    def mean(self, arm: Arm, rates: dict | None = None) -> float:
        a, b, _ = self.posterior(arm, rates)
        return a / (a + b)

    def is_dead(self, arm: Arm, best: float, rates: dict | None = None) -> bool:
        ch = self._decayed(arm)[0]
        return ch >= 6 and self.mean(arm, rates) < 0.25 * best

    # ---- selection ----------------------------------------------------------------
    def choose(self, allowed: set | None = None) -> Arm | None:
        """Pick the next arm to pull, or None if no active arm remains."""
        with self.lock:
            live = [a for a in self.arms.values() if not a.exhausted and (allowed is None or a.key in allowed)]
            if not live:
                return None
            rates = self._recipe_rates()
            if self.rng.random() < self.explore and len(live) > 1:
                best = max(self.mean(a, rates) for a in live)
                pool = [a for a in live if not self.is_dead(a, best, rates)] or live
                return pool[self.rng.randrange(len(pool))]
            best_arm, best_val = None, -1.0
            for a in live:
                al, be, cost = self.posterior(a, rates)
                v = self.rng.betavariate(al, be) / cost
                if v > best_val:
                    best_arm, best_val = a, v
            return best_arm

    # ---- updates --------------------------------------------------------------------
    def tick(self) -> None:
        with self.lock:
            self.step += 1

    def record(self, key: str, checks: int = 0, successes: int = 0, cost: float = 0.0,
               pulled: bool = False, barren: float = 0.0) -> Arm | None:
        """Apply evidence to an arm (decay is materialised first so old evidence keeps fading)."""
        with self.lock:
            a = self.arms.get(key)
            if a is None:
                return None
            ch, s, f, c = self._decayed(a)
            a.checks, a.successes, a.failures, a.cost = ch + checks, s + successes, f + (checks - successes) + barren, c + cost
            a.step = self.step
            if pulled:
                a.pulls += 1
                a.last_used = time.strftime("%Y-%m-%dT%H:%M:%S")
            return a

    def soften(self, factor: float = 0.3) -> None:
        """Ladder step (a): make every arm forget most of its evidence so recipes get a fresh look."""
        with self.lock:
            for a in self.arms.values():
                ch, s, f, c = self._decayed(a)
                a.checks, a.successes, a.failures, a.cost, a.step = ch * factor, s * factor, f * factor, c * factor, self.step

    # ---- reporting ------------------------------------------------------------------
    def table(self) -> list[dict]:
        with self.lock:
            live = [a for a in self.arms.values() if not a.exhausted]
            rates = self._recipe_rates()
            best = max([self.mean(a, rates) for a in live] or [0.0])
            out = []
            for a in self.arms.values():
                ch, s, _, cost = self._decayed(a)
                state = ("exhausted" if a.exhausted else "new" if a.pulls == 0 else
                         "dead" if self.is_dead(a, best, rates) else "active")
                out.append({"recipe": a.recipe, "theme": a.theme, "lengths": f"{a.lo}-{a.hi}", "pulls": a.pulls,
                            "checks": round(a.checks, 1), "successes": round(a.successes, 1),
                            "yield": round(a.successes / a.checks, 4) if a.checks else 0.0,
                            "reward": round(s / cost, 4) if cost else 0.0, "state": state})
            return sorted(out, key=lambda r: (-r["pulls"], r["recipe"]))
