"""FakeEngine: a deterministic demo engine that speaks the Engine/progress-event contract.
Used when the Smart modules are not installed, and by the UI/CLI tests. It invents NOTHING real:
its domains are labelled demo and are never RDAP-checked."""
from __future__ import annotations

import random
import threading
import time

from ..contracts import Brief
from ..pipeline import RunResult

_PARTS = ("cogni", "nexus", "logo", "mind", "sophi", "vera", "luma", "axio", "neuro", "terra", "cyber", "ortho")
_RECIPES = (("blend.overlap", "blend"), ("classical.combine", "classical"), ("compound.pair", "compound"),
            ("affix.suffix", "affix"), ("clip.trim", "clip"))
_FLAGS = ("hidden_word", "awkward", "trademark_like")


class FakeEngine:
    """run() emits events, honours stop(), and can crash on demand (crash_after=N found names)."""
    is_demo = True

    def __init__(self, cfg, db, brief: Brief, progress=None, llm=None, *, delay: float | None = None,
                 crash_after: int | None = None, rounds: int | None = None):
        self.cfg, self.db, self.brief, self.llm = cfg, db, brief, llm
        self.progress = progress or (lambda ev: None)
        self.delay = 0.0 if delay is None else delay
        self.crash_after, self.rounds = crash_after, rounds
        self._stop = threading.Event()
        self._arms: dict[str, dict] = {}
        self._stats = {"dns_checks": 0, "rdap_checks": 0, "cache_hits": 0, "rate_limited": 0}

    def stop(self) -> None:
        self._stop.set()

    def arm_table(self) -> list[dict]:
        return [{"recipe": k, "pulls": v["pulls"], "yield": round(v["reward"], 3)} for k, v in self._arms.items()]

    def checker_stats(self) -> dict:
        return dict(self._stats)

    def run(self) -> RunResult:
        rng = random.Random(getattr(self.cfg, "seed", 0) or 1)
        target, tld = int(getattr(self.cfg, "target", 5)), self.brief.tld
        gen = judged = passed = dns = rdap = 0
        rows: list[dict] = []
        taken: set[str] = set()
        self.progress({"type": "status", "msg": "Demo engine: nothing here is checked against a real registry."})
        for rnd in range(self.rounds or 10_000):
            if self._stop.is_set():
                return self._done(rows, "user_stop")
            if len(rows) >= target:
                return self._done(rows, "target_reached")
            recipe, family = _RECIPES[rnd % len(_RECIPES)]
            a, b = rng.sample(_PARTS, 2)
            name = (a + b)[: self.brief.max_len].ljust(self.brief.min_len, "x")
            gen += 3
            judged += 3
            if f"{name}.{tld}" in taken:             # never show the same name twice
                continue
            taken.add(f"{name}.{tld}")
            ok = rng.random() < 0.7
            passed += ok
            arm = self._arms.setdefault(recipe, {"pulls": 0, "reward": 0.0})
            arm["pulls"] += 1
            self.progress({"type": "status", "msg": f"Trying the {recipe} strategy: {a} + {b}."})
            if ok:
                dns += 1
                rdap += 1
                self._stats["dns_checks"] += 1
                self._stats["rdap_checks"] += 1
                score = round(self.brief.quality_floor + rng.random() * (100 - self.brief.quality_floor), 1)
                arm["reward"] = (arm["reward"] * (arm["pulls"] - 1) + 1) / arm["pulls"]
                flags = [rng.choice(_FLAGS)] if rng.random() < 0.3 else []
                rows.append({"domain": f"{name}.{tld}", "name": name, "score": score, "verdict": "accept" if score >= 75 else "maybe",
                             "recipe": recipe, "family": family, "rationale": f"Demo name joining '{a}' and '{b}'.",
                             "reasons": [f"+ Easy to say: {name}", "- Demo data, not a real check"], "flags": flags,
                             "parts": {"pronounceability": round(rng.uniform(60, 99)), "memorability": round(rng.uniform(50, 95)),
                                       "spelling": round(rng.uniform(60, 99))},
                             "method": "demo", "http_status": None, "checked_at": "demo", "url": ""})
                self.progress({"type": "found", "domain": f"{name}.{tld}", "score": score, "recipe": recipe})
                if self.crash_after is not None and len(rows) >= self.crash_after:
                    raise RuntimeError("FakeEngine crashed on purpose")
            else:
                arm["reward"] = arm["reward"] * (arm["pulls"] - 1) / arm["pulls"]
            self.progress({"type": "arm", "recipe": recipe, "pulls": arm["pulls"], "reward": round(arm["reward"], 3)})
            self.progress({"type": "funnel", "generated": gen, "judged": judged, "judge_pass": passed, "dns_checked": dns,
                           "rdap_checked": rdap, "available": len(rows), "shown": len(rows)})
            if self.delay:
                time.sleep(self.delay)
        return self._done(rows, "exhausted")

    def _done(self, rows: list, reason: str) -> RunResult:
        self.progress({"type": "done", "found": len(rows), "msg": reason})
        return RunResult(run_id=0, rows=rows, stop_reason=reason, errors=[], counters={"demo": True})
