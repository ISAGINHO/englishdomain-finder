"""Deterministic mock world for the acceptance benchmark: ~4% of every name is unregistered, the rest is taken.
`HashWorld` plugs into tests/mock_dns.py (MockDns / MockRdap) as their `registered` set-like object."""
from __future__ import annotations

import hashlib

CONTROLS = {"arnes.si", "gov.si", "google.si"}


class HashWorld:
    def __init__(self, avail_permille: int = 40, salt: str = "w1"):
        self.avail_permille, self.salt = avail_permille, salt

    def is_free(self, domain: str) -> bool:
        d = domain.lower().rstrip(".")
        if d in CONTROLS:
            return False
        if d.startswith("zzq"):                        # RDAP/DNS self-test probes are always unregistered
            return True
        h = int(hashlib.sha1(f"{self.salt}:{d}".encode()).hexdigest()[:12], 16)
        return h % 1000 < self.avail_permille

    def __contains__(self, domain) -> bool:          # "registered" for the mock servers
        return not self.is_free(str(domain))
