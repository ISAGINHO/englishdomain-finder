"""Availability settings, read from EDF_AVAIL_* environment variables (same idea as config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


@dataclass
class AvailSettings:
    workers: int = 4                 # RDAP concurrency (1..12)
    dns_enabled: bool = True         # DNS pre-filter stage
    dns_servers: str = ""            # comma list "host[:port]"; blank = system resolvers
    dns_timeout: float = 2.0
    dns_retries: int = 2
    dns_parallel: int = 100          # parallel DNS queries (1..200)
    use_dnspython: bool = True       # use dnspython when installed (stdlib client otherwise)
    rate_floor_interval: float = 0.1     # fastest allowed gap between RDAP calls (s)
    rate_ceiling_interval: float = 5.0   # slowest gap after repeated back-off (s)
    rate_step: float = 0.5           # requests/s added per clean streak (additive increase)
    rate_streak: int = 20            # clean results needed for one increase
    circuit_after: int = 30          # consecutive RDAP failures before the rest is left unverified
    front_cap: int = 1_000_000       # max names held in the in-memory "seen" front cache
    backfill_chunk: int = 50_000

    @classmethod
    def from_env(cls, **overrides) -> "AvailSettings":
        vals = {}
        for f in fields(cls):
            raw = os.environ.get("EDF_AVAIL_" + f.name.upper())
            if raw is None:
                continue
            try:
                if f.type in ("bool", bool):
                    vals[f.name] = raw.strip().lower() in ("1", "true", "yes", "on")
                elif f.type in ("int", int):
                    vals[f.name] = int(raw)
                elif f.type in ("float", float):
                    vals[f.name] = float(raw)
                else:
                    vals[f.name] = raw
            except ValueError:
                pass                                   # bad value: keep the default
        vals.update(overrides)
        s = cls(**vals)
        s.workers = _clamp(int(s.workers), 1, 12)
        s.dns_parallel = _clamp(int(s.dns_parallel), 1, 200)
        s.dns_retries = _clamp(int(s.dns_retries), 0, 5)
        s.rate_floor_interval = max(0.0, float(s.rate_floor_interval))
        s.rate_ceiling_interval = max(s.rate_floor_interval, float(s.rate_ceiling_interval))
        return s
