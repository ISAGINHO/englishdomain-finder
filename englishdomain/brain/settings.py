"""Brain settings: EDF_BRAIN_* environment variables (same pattern as config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields


@dataclass
class BrainSettings:
    llm_calls: int = 6              # LLM calls per run (cache hits are free)
    explore: float = 0.10           # exploration floor of the bandit
    decay: float = 0.985            # evidence decay per global step (old evidence fades)
    window_cost: float = 150.0      # cost units of recent checks examined for the yield test
    yield_threshold: float = 0.004  # successes per cost unit below which the ladder fires
    cooldown_windows: int = 2       # windows to wait after a ladder pass that found nothing to widen
    batch_seconds: float = 4.0      # target wall time of one availability batch
    min_batch: int = 20             # candidates generated per pull (lower / upper bound)
    max_batch: int = 400
    check_min: int = 4              # availability checks per batch (lower / upper bound)
    check_max: int = 48
    backlog_max: int = 600          # judged-but-unchecked names kept for later batches
    cost_cache: float = 0.05        # cost weight of a check by method
    cost_dns: float = 0.2
    cost_rdap: float = 1.0
    max_seconds: float = 0.0        # 0 = none: default is "until target or Stop"
    max_checks: int = 0             # 0 = none; otherwise stop with "request_budget"
    critique_every: int = 25        # batches between self-reviews
    max_failures: int = 6           # consecutive failing batches before "source_failure"
    sweet_lo: int = 5               # initial preferred length window, widened by the ladder
    sweet_hi: int = 7
    saturate_after: int = 3         # consecutive pulls with no new names before an arm is parked

    @classmethod
    def from_env(cls, **overrides) -> "BrainSettings":
        s = cls()
        for f in fields(cls):
            raw = os.environ.get("EDF_BRAIN_" + f.name.upper())
            if raw is None:
                continue
            try:
                setattr(s, f.name, type(getattr(s, f.name))(raw))
            except (TypeError, ValueError):
                continue
        for k, v in overrides.items():
            if hasattr(s, k):
                setattr(s, k, v)
        return s
