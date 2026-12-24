"""Staged availability funnel: cache -> DNS pre-filter -> RDAP confirm (adaptive rate, bounded concurrency)."""
from __future__ import annotations

import copy
import dataclasses
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from ..contracts import AvailResult
from ..db import now_iso
from ..http import BudgetExceeded
from ..rdap import AVAILABLE, REGISTERED, UNVERIFIED, RdapChecker, RdapUnavailable, normalize_tld
from . import dns as dnsmod
from .rate import RateController
from .settings import AvailSettings
from .store import migrate

BAD_KINDS = ("timeout", "network", "rate_limited", "server")


def _unverified(domain: str, detail: str) -> AvailResult:
    return AvailResult(domain, UNVERIFIED, "rdap", detail, None, now_iso(), "")


class StagedChecker:
    def __init__(self, cfg, http, db, settings: AvailSettings | None = None, dns_backend=None):
        self.cfg, self.http, self.db = cfg, http, db
        self.s = settings or AvailSettings.from_env()
        self._rdap: dict = {}                      # tld -> RdapChecker
        self._dns: dict = {}                       # tld -> DnsPrefilter
        self._dns_backend = dns_backend
        self.rate = RateController(self.s.rate_floor_interval, self.s.rate_ceiling_interval,
                                   getattr(cfg, "min_interval", 0.25), self.s.rate_step, self.s.rate_streak)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._stats = {"cache": 0, "dns": 0, "rdap": 0, "dns_saved_calls": 0, "dns_nxdomain_hints": 0,
                       "dns_unknown": 0, "rdap_calls": 0, "rdap_bad": 0, "circuit_open": 0}
        migrate(db, getattr(cfg, "tld", "si"))

    # ---- helpers ----
    def stop(self) -> None:
        self._stop.set()

    def _rdap_for(self, tld: str) -> RdapChecker:
        if tld not in self._rdap:
            cfg = self.cfg
            if normalize_tld(cfg.tld) != tld:
                try:
                    cfg = dataclasses.replace(cfg, tld=tld)
                except TypeError:
                    cfg = copy.copy(cfg)
                    cfg.tld = tld
            self._rdap[tld] = RdapChecker(cfg, self.http)
        return self._rdap[tld]

    def _dns_for(self, tld: str):
        """DnsPrefilter for this TLD with its self-test run once; None when the stage is off."""
        if not self.s.dns_enabled:
            return None
        if tld not in self._dns:
            backend = self._dns_backend
            if backend is None:
                servers = [x for x in self.s.dns_servers.split(",") if x.strip()] or dnsmod.system_resolvers()
                backend = dnsmod.make_backend(servers, self.s.dns_timeout, self.s.dns_retries,
                                              self.s.dns_parallel, self.s.use_dnspython)
            pf = dnsmod.DnsPrefilter(backend)
            try:
                pf.selftest(self._rdap_for(tld).controls(), tld)
            except Exception as e:
                pf.enabled, pf.reason = False, f"self-test error: {e}"
            self._dns[tld] = pf
        return self._dns[tld] if self._dns[tld].enabled else None

    def _bump(self, key: str, n: int = 1):
        with self._lock:
            self._stats[key] += n

    def preflight(self, tld: str) -> str:
        """RDAP preflight (raises RdapUnavailable like today) + DNS self-test. Returns a short status text."""
        tld = normalize_tld(tld)
        rd = self._rdap_for(tld)
        base = rd.preflight() if getattr(self.cfg, "rdap_preflight", True) else rd.base_url()
        self._dns.pop(tld, None)
        pf = self._dns_for(tld)
        reason = self._dns[tld].reason if tld in self._dns else "disabled"
        return f"RDAP ok ({base}); DNS pre-filter {'on' if pf else 'off'} ({reason})" if self.s.dns_enabled \
            else f"RDAP ok ({base}); DNS pre-filter disabled by setting"

    # ---- cache ----
    def _cache_lookup(self, domains: list) -> dict:
        out, now = {}, time.time()
        reg_ttl = self.cfg.recheck_registered_after_days * 86400
        unv_ttl = self.cfg.retry_unverified_after_hours * 3600
        rows = {}
        with self.db.conn() as c:
            for i in range(0, len(domains), 500):
                part = domains[i:i + 500]
                q = ",".join("?" * len(part))
                for r in c.execute(f"SELECT domain,state,method,detail,http_status,checked_at,checked_epoch "
                                   f"FROM avail_cache WHERE domain IN ({q})", part):
                    rows[r["domain"]] = (r["state"], r["detail"], r["http_status"], r["checked_at"], r["checked_epoch"])
        for d, (st, det, hs, at, ep) in self.db.candidate_states(domains).items():
            if d not in rows or ep > rows[d][4]:
                rows[d] = (st, "", None, "", ep)
        for d, (st, det, hs, at, ep) in rows.items():
            age = now - ep
            if (st == REGISTERED and age <= reg_ttl) or (st == UNVERIFIED and age <= unv_ttl):
                out[d] = AvailResult(d, st, "cache", det or f"cached {st} result", hs, at or now_iso(), "")
        return out                                      # 'available' is never trusted from cache

    def _cache_store(self, results: list) -> None:
        rows = [(r.domain, r.state, r.method, r.detail, r.http_status, r.checked_at or now_iso(), time.time())
                for r in results if r.state in (REGISTERED, UNVERIFIED)]
        if rows:
            with self.db.conn() as c:
                c.executemany("INSERT OR REPLACE INTO avail_cache(domain,state,method,detail,http_status,"
                              "checked_at,checked_epoch) VALUES(?,?,?,?,?,?,?)", rows)

    # ---- main entry ----
    def check_many(self, domains: list) -> list:
        """One AvailResult per input domain, same order (duplicates share one check). Never raises."""
        try:
            return self._check_many(list(domains or []))
        except Exception as e:                                    # honesty: never 'available' on failure
            return [_unverified(str(d), f"checker error: {e}") for d in (domains or [])]

    def _check_many(self, domains: list) -> list:
        norm = [str(d or "").strip().lower() for d in domains]
        uniq = list(dict.fromkeys(norm))
        res: dict = {}
        todo: dict = {}                                           # tld -> [domain]
        for d in uniq:
            label, _, tld = d.rpartition(".")
            try:
                if not label or not tld or normalize_tld(tld) != tld:
                    raise RdapUnavailable("bad domain")
            except RdapUnavailable:
                res[d] = _unverified(d, "not a valid domain name")
                continue
            todo.setdefault(tld, []).append(d)
        valid = [d for ds in todo.values() for d in ds]
        for d, r in self._cache_lookup(valid).items():
            res[d] = r
            self._bump("cache")
        for tld, ds in todo.items():
            ds = [d for d in ds if d not in res]
            if not ds:
                continue
            hints = self._dns_stage(tld, ds, res)
            self._rdap_stage(tld, [d for d in ds if d not in res], hints, res)
        return [res[d] for d in norm]

    def _dns_stage(self, tld: str, ds: list, res: dict) -> dict:
        pf = self._dns_for(tld)
        if pf is None:
            return {}
        kinds = pf.classify_many(ds)
        hints, decided = {}, []
        for d in ds:
            k = kinds.get(d, dnsmod.UNKNOWN)
            if k == dnsmod.DELEGATED:
                r = AvailResult(d, REGISTERED, "dns", "DNS answered NS records: delegated, so registered", None, now_iso(), "")
                res[d] = r
                decided.append(r)
            else:
                hints[d] = k
        self._bump("dns", len(decided))
        self._bump("dns_saved_calls", len(decided))
        self._bump("dns_nxdomain_hints", sum(1 for k in hints.values() if k in (dnsmod.NXDOMAIN, dnsmod.NODATA)))
        self._bump("dns_unknown", sum(1 for k in hints.values() if k == dnsmod.UNKNOWN))
        self._cache_store(decided)
        return hints

    def _rdap_stage(self, tld: str, ds: list, hints: dict, res: dict) -> None:
        if not ds:
            return
        rd = self._rdap_for(tld)
        try:
            base = rd.base_url()
        except RdapUnavailable as e:
            for d in ds:
                res[d] = _unverified(d, f"RDAP unavailable: {e}")
            return
        host = urllib.parse.urlparse(base).netloc
        policies = getattr(self.http, "host_rate_policy", None)
        if isinstance(policies, dict):
            policies.setdefault(host, (2.0, 60.0))                # count + honour 429s inside Http
        order = sorted(ds, key=lambda d: 0 if hints.get(d) in (dnsmod.NXDOMAIN, dnsmod.NODATA) else 1)
        state = {"bad_run": 0, "open": False, "events": getattr(self.http, "rate_limit_events", 0)}
        slock = threading.Lock()

        def work(d: str) -> AvailResult:
            if self._stop.is_set():
                return _unverified(d, "stopped before this name was checked")
            if state["open"]:
                self._bump("circuit_open")
                return _unverified(d, "RDAP skipped: too many consecutive failures (circuit open)")
            self.rate.gate(host)
            self._set_interval(host)
            try:
                r = rd.check(d)
            except BudgetExceeded as e:
                return _unverified(d, f"request budget reached: {e}")
            except Exception as e:
                return _unverified(d, f"RDAP error: {e}")
            self._bump("rdap_calls")
            seen_429 = getattr(self.http, "rate_limit_events", 0)
            bad = r.state == UNVERIFIED and (r.http_status == 429 or any(r.detail.startswith(k) for k in BAD_KINDS))
            with slock:
                hit429 = seen_429 > state["events"]
                state["events"] = seen_429
                state["bad_run"] = state["bad_run"] + 1 if bad else 0
                if state["bad_run"] >= self.s.circuit_after:
                    state["open"] = True
            if bad or hit429:
                self._bump("rdap_bad")
                self.rate.bad(host, getattr(self.http, "last_retry_after", None))
            else:
                self.rate.ok(host)
            return AvailResult(d, r.state, "rdap", r.detail, r.http_status, r.checked_at, r.url)

        with ThreadPoolExecutor(max_workers=min(self.s.workers, len(order))) as ex:
            out = list(ex.map(work, order))
        for r in out:
            res[r.domain] = r
        self._bump("rdap", len(out))
        self._cache_store([r for r in out if r.state == UNVERIFIED and r.http_status is not None or r.state == REGISTERED])

    def _set_interval(self, host: str) -> None:
        hi = getattr(self.http, "host_interval", None)
        if isinstance(hi, dict):
            hi[host] = self.rate.interval(host)

    def stats(self) -> dict:
        with self._lock:
            out = dict(self._stats)
        out["dns_stage"] = {t: (p.enabled, p.reason) for t, p in self._dns.items()}
        out["rate_per_s"] = {u: round(self.rate.rate(u), 2) for u in list(getattr(self.http, "host_interval", {}) or {})}
        out["slowdowns"], out["speedups"] = self.rate.slowdowns, self.rate.speedups
        return out
