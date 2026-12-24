"""One funnel pass: generate -> store.unseen -> judge -> best N -> availability -> persist -> mark_seen -> stats."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..contracts import Candidate, Judgement

NAME_RE = re.compile(r"^[a-z]{2,63}$")
NAME_DIGITS_RE = re.compile(r"^[a-z0-9]{2,63}$")
BANNED_STATES = ("registered", "unverified")


class BatchFailure(Exception):
    """A judge/store/checker call failed in a way that is not RDAP being unavailable (counted, never fatal)."""


@dataclass
class Item:
    cand: Candidate
    j: Judgement
    arm: str
    theme: str


@dataclass
class Outcome:
    generated: int = 0
    fresh: int = 0
    passed: int = 0
    checks: int = 0
    unverified: int = 0
    successes: int = 0
    shown: int = 0
    cost: float = 0.0
    exhausted: bool = False


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def is_unavailable_error(e: Exception) -> bool:
    return type(e).__name__ == "RdapUnavailable"


class Funnel:
    def __init__(self, engine):
        self.e = engine
        self.sec_per_check = 0.05           # EWMA of wall time per availability check
        self.pass_rate = 0.3                # EWMA of the judge's pass rate

    def sizes(self) -> tuple[int, int]:
        s = self.e.settings
        check_n = _clamp(int(s.batch_seconds / max(self.sec_per_check, 1e-3)), s.check_min, s.check_max)
        gen_n = _clamp(int(check_n / max(self.pass_rate, 0.05)), s.min_batch, s.max_batch)
        return gen_n, check_n

    def _valid(self, c: Candidate) -> bool:
        e, n = self.e, c.name
        rx = NAME_DIGITS_RE if (c.meta or {}).get("digits") else NAME_RE
        if not isinstance(n, str) or not rx.match(n) or not (e.brief.min_len <= len(n) <= e.brief.max_len):
            return False
        return not any(a and a.lower() in n for a in e.brief.avoid)

    def run_batch(self, arm) -> Outcome:
        e, out = self.e, Outcome()
        gen_n, check_n = self.sizes()
        cands, exhausted = e.pool.pull(arm.key, arm.recipe, e.brief, arm.theme, *e.pull_range(arm), gen_n)
        out.generated, out.exhausted = len(cands), exhausted
        e.counters["generated"] += len(cands)
        batch, names = [], set()
        for c in cands:
            if self._valid(c) and c.name not in e.seen and c.name not in names:
                names.add(c.name)
                batch.append(c)
        try:
            fresh_names = set(e.store.unseen([c.name for c in batch], e.tld))
        except Exception as ex:             # noqa: BLE001
            raise BatchFailure(f"store.unseen failed: {ex}") from ex
        e.seen.update(names - fresh_names)  # already known to the store: never touch again
        fresh = [c for c in batch if c.name in fresh_names]
        out.fresh = len(fresh)
        rows: list[dict] = []
        if fresh:
            try:
                js = e.judge.judge_many(fresh, e.brief)
            except Exception as ex:         # noqa: BLE001
                raise BatchFailure(f"judge failed: {ex}") from ex
            jmap = {j.name: j for j in js or [] if isinstance(j, Judgement)}
            e.counters["judged"] += len(fresh)
            for c in fresh:
                e.seen.add(c.name)
                j = jmap.get(c.name)
                if j is None or j.verdict == "reject" or j.score < e.brief.quality_floor:
                    why = "rejected" if j is None or j.verdict == "reject" else "below_floor"
                    rows.append(self._row(c, j, why))
                else:
                    e.pending[c.name] = Item(c, j, arm.key, arm.theme)
                    out.passed += 1
            e.counters["judge_pass"] += out.passed
            self.pass_rate = 0.7 * self.pass_rate + 0.3 * (out.passed / len(fresh))
        self._trim(rows)
        if rows:
            self._mark(rows)
        if e.pending:
            self._check(check_n, out)
        if out.passed == 0 and out.checks == 0:
            e.bandit.record(arm.key, cost=0.01 * len(cands), pulled=True, barren=0.25)
        else:
            e.bandit.record(arm.key, cost=0.01 * len(cands), pulled=True)
        e.dry[arm.key] = 0 if out.fresh else e.dry.get(arm.key, 0) + 1
        return out

    # ---- availability + persistence ---------------------------------------------------------
    def _check(self, check_n: int, out: Outcome) -> None:
        e = self.e
        items = sorted(e.pending.values(), key=lambda it: (-it.j.score, it.cand.name))[:check_n]
        domains = [f"{it.cand.name}.{e.tld}" for it in items]
        t0 = time.monotonic()
        try:
            results = e.checker.check_many(domains)
        except Exception as ex:             # noqa: BLE001
            if is_unavailable_error(ex):
                raise
            raise BatchFailure(f"availability check failed: {ex}") from ex
        dt = time.monotonic() - t0
        by_domain = {getattr(r, "domain", None): r for r in results or []}
        shown_before = e.found
        rows: list[dict] = []
        for it, dom in zip(items, domains):
            res = by_domain.get(dom)
            e.pending.pop(it.cand.name, None)
            if res is None:                 # not answered: never guess; leave it unseen for a later run
                out.unverified += 1
                continue
            method = res.method if res.method in ("cache", "dns", "rdap") else "rdap"
            cost = {"cache": e.settings.cost_cache, "dns": e.settings.cost_dns}.get(method, e.settings.cost_rdap)
            e.counters[{"cache": "cache_hits", "dns": "dns_checked"}.get(method, "rdap_checked")] += 1
            out.cost += cost
            if res.state == "unverified":
                out.unverified += 1
                e.bandit.record(it.arm, checks=0, cost=cost)
                rows.append(self._row(it.cand, it.j, "unverified"))
                continue
            ok = res.state == "available" and self._persist(it, res)
            out.checks += 1
            out.successes += 1 if ok else 0
            e.bandit.record(it.arm, checks=1, successes=1 if ok else 0, cost=cost)
            rows.append(self._row(it.cand, it.j, res.state))
        if rows:
            self._mark(rows)
        n = max(len(items), 1)
        self.sec_per_check = 0.7 * self.sec_per_check + 0.3 * (dt / n)
        out.shown = e.found - shown_before

    def _persist(self, it: Item, res) -> bool:
        """Store a genuinely-available name. The DB's UNIQUE constraint is the final arbiter."""
        from ..db import now_iso
        e, c, j = self.e, it.cand, it.j
        p = j.parts or {}
        row = {"domain": res.domain, "word": c.name, "pos": c.family, "definition": c.rationale or None,
               "source_url": "", "score": float(j.score),
               "s_linguistic": p.get("pronounceability"), "s_brevity": p.get("brevity", p.get("length")),
               "s_memorability": p.get("memorability"), "s_brandability": p.get("brandability", p.get("meaning")),
               "s_spelling": p.get("spelling"), "rdap_url": res.url or None, "rdap_http_status": res.http_status,
               "checked_at": res.checked_at or now_iso(), "displayed_at": now_iso(), "run_id": e.run_id}
        if not e.db.insert_displayed(row):
            return False
        topic = it.theme or (e.brief.themes[0] if e.brief.themes else "any")
        e.db.save_meta(res.domain, c.family or "legacy", topic, c.rationale or None)
        e.found_buf.append((res.domain, c.recipe, c.family, it.theme, float(j.score), e.run_id))   # flushed per batch
        e.rows.append(row)
        e.found += 1
        e.counters["available"] += 1
        e.counters["shown"] = e.found
        e.emit(type="found", domain=res.domain, score=float(j.score), recipe=c.recipe)
        return True

    def _row(self, c: Candidate, j, state: str) -> dict:
        return {"name": c.name, "tld": self.e.tld, "recipe": c.recipe, "score": float(j.score) if j else 0.0,
                "verdict": j.verdict if j else "reject", "state": state}

    def _mark(self, rows: list[dict]) -> None:
        try:
            self.e.store.mark_seen(rows)
        except Exception as ex:             # noqa: BLE001
            self.e.note(f"Could not record {len(rows)} names as seen ({ex}).", "warn")

    def _trim(self, rows: list[dict]) -> None:
        e = self.e
        extra = len(e.pending) - e.settings.backlog_max
        if extra > 0:
            for it in sorted(e.pending.values(), key=lambda it: it.j.score)[:extra]:
                e.pending.pop(it.cand.name, None)
                rows.append(self._row(it.cand, it.j, "skipped"))
