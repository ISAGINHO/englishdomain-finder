"""Small stdlib HTTP client: per-host politeness, retries with backoff, request budget, optional cache."""
from __future__ import annotations

import email.utils
import math
import random
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone


class HttpError(Exception):
    """Raised when a request could not be completed. `kind` is one of
    timeout | network | rate_limited | server."""

    def __init__(self, kind: str, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after        # seconds the server asked us to wait (429), if it said so


class BudgetExceeded(Exception):
    pass


def header_value(headers: dict, name: str):
    """Case-insensitive header lookup (urllib keeps the server's capitalisation)."""
    low = name.lower()
    for k, v in (headers or {}).items():
        if str(k).lower() == low:
            return v
    return None


def parse_retry_after(value) -> float | None:
    """Seconds from a Retry-After header (delta-seconds or HTTP-date). None when missing or unusable."""
    if value is None:
        return None
    v = str(value).strip()
    if not v:
        return None
    try:
        secs = float(v)
        return secs if math.isfinite(secs) and secs >= 0 else None
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


@dataclass
class Response:
    status: int
    body: str
    headers: dict = field(default_factory=dict)
    from_cache: bool = False
    url: str = ""


class Http:
    def __init__(self, cfg, db=None, sleep=time.sleep):
        self.cfg = cfg
        self.db = db
        self.sleep = sleep
        self.requests_made = 0
        self._lock = threading.Lock()
        self._next_ok: dict[str, float] = {}
        self.host_interval: dict[str, float] = {}     # optional per-host override of cfg.min_interval
        # per-host 429 policy: (wait when Retry-After is missing/unusable, longest wait we will sleep through)
        self.host_rate_policy: dict[str, tuple[float, float]] = {}
        self._host_locks: dict[str, threading.Lock] = {}   # hosts whose requests are strictly one at a time
        self.rate_limit_events = 0                    # 429 answers seen from hosts that have a policy
        self.rate_limit_wait = 0.0                    # seconds slept because of them
        self.on_rate_limit = None                     # optional callback(host, seconds) for progress messages

    def serialize_host(self, host: str):
        """Make requests to this host strictly sequential (also across retries and their waits)."""
        self._host_locks.setdefault(host, threading.Lock())

    # -- budget / politeness -------------------------------------------------
    def _reserve_slot(self, host: str):
        with self._lock:
            if self.requests_made >= self.cfg.max_http_requests:
                raise BudgetExceeded(f"request budget of {self.cfg.max_http_requests} reached")
            self.requests_made += 1
            now = time.monotonic()
            wait = max(0.0, self._next_ok.get(host, 0.0) - now)
            gap = self.host_interval.get(host, self.cfg.min_interval)
            self._next_ok[host] = max(now, self._next_ok.get(host, 0.0)) + gap
        if wait:
            self.sleep(wait)

    def _backoff(self, attempt: int, retry_after: str | None = None):
        delay = self.cfg.backoff_base * (2 ** attempt) + random.uniform(0, self.cfg.backoff_base / 2)
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), 30.0))
            except ValueError:
                pass
        self.sleep(min(delay, 30.0))

    # -- main entry ----------------------------------------------------------
    def get(self, url: str, params: dict | None = None, use_cache: bool = False,
            accept: str = "*/*", extra_headers: dict | None = None) -> Response:
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        if use_cache and self.db is not None:
            hit = self.db.cache_get(url, self.cfg.cache_ttl_hours)
            if hit:
                return Response(hit[0], hit[1], {}, True, url)
        host = urllib.parse.urlparse(url).netloc
        lock = self._host_locks.get(host)
        if lock is None:
            return self._fetch(url, host, use_cache, accept, extra_headers)
        with lock:
            return self._fetch(url, host, use_cache, accept, extra_headers)

    def _fetch(self, url, host, use_cache, accept, extra_headers) -> Response:
        last_err: HttpError | None = None
        for attempt in range(self.cfg.max_retries + 1):
            self._reserve_slot(host)
            req = urllib.request.Request(url, headers={"User-Agent": self.cfg.user_agent, "Accept": accept,
                                                        **(extra_headers or {})})
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.timeout) as r:
                    status, headers, raw = r.status, dict(r.headers), r.read()
            except urllib.error.HTTPError as e:
                status, headers, raw = e.code, dict(e.headers or {}), (e.read() if e.fp else b"")
            except (socket.timeout, TimeoutError) as e:
                last_err = HttpError("timeout", f"timeout contacting {host}: {e}")
                if attempt < self.cfg.max_retries:
                    self._backoff(attempt)
                continue
            except (urllib.error.URLError, ConnectionError, OSError) as e:
                last_err = HttpError("network", f"network error contacting {host}: {getattr(e, 'reason', e)}")
                if attempt < self.cfg.max_retries:
                    self._backoff(attempt)
                continue
            body = raw.decode("utf-8", errors="replace")
            if status == 429:
                asked = parse_retry_after(header_value(headers, "Retry-After"))
                last_err = HttpError("rate_limited", f"rate limited by {host} (HTTP 429)", asked)
                policy = self.host_rate_policy.get(host)
                if policy is None:                                  # other hosts: the original behaviour
                    if attempt < self.cfg.max_retries:
                        self._backoff(attempt, header_value(headers, "Retry-After"))
                    continue
                default_wait, longest = policy
                wait = asked if asked is not None else default_wait   # honour Retry-After; else >= default
                self.rate_limit_events += 1
                if wait > longest:                                  # too long to block on: report it instead
                    last_err = HttpError("rate_limited", f"rate limited by {host} (HTTP 429); it asked us to "
                                         f"wait {wait:.0f} s", wait)
                    raise last_err
                if attempt < self.cfg.max_retries:
                    if self.on_rate_limit:
                        self.on_rate_limit(host, wait)
                    self.sleep(wait)
                    self.rate_limit_wait += wait
                    with self._lock:                                # keep the polite gap after the pause
                        gap = self.host_interval.get(host, self.cfg.min_interval)
                        self._next_ok[host] = max(self._next_ok.get(host, 0.0), time.monotonic() + gap)
                continue
            if status in (500, 502, 503, 504):
                last_err = HttpError("server", f"{host} answered HTTP {status}")
                if attempt < self.cfg.max_retries:
                    self._backoff(attempt, headers.get("Retry-After"))
                continue
            if use_cache and self.db is not None and status == 200:
                self.db.cache_put(url, status, body)
            return Response(status, body, headers, False, url)
        assert last_err is not None
        raise last_err
