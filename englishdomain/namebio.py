"""Optional, manual NameBio lookup. Uses ONLY the free RetailStats endpoint (no account, no key):
    POST https://api.namebio.com/retailstats   form field: keyword

Never called during discovery: only app.py's explicit button calls `lookup`.
The numbers are historical retail-sale statistics for the KEYWORD (all TLDs, all placements). They are
not a valuation of the domain and not a prediction of any sale. Data: NameBio.com (attribution required).
"""
from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

ATTRIBUTION = "Retail sales statistics from [NameBio.com](https://namebio.com)"
DISCLAIMER = ("Historical keyword statistics (recorded retail sales of $100 or more, all extensions). "
              "They are not a valuation of this domain and not a sale prediction, and they are "
              "separate from the score.")
PLACEMENTS = ("exact", "start", "end", "middle")
_KEYWORD = re.compile(r"^[a-z]{1,63}$")


@dataclass
class NameBioResult:
    status: str                       # ok | no_data | rate_limited | unavailable
    keyword: str
    message: str = ""
    data: dict = field(default_factory=dict)   # placement -> {sale_count, price_sum, price_avg, price_max, price_stddev}
    fetched_at: str = ""
    from_cache: bool = False


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def parse(keyword: str, payload) -> NameBioResult:
    """Validate a RetailStats JSON payload. Anything unexpected is 'unavailable', never a guess."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return NameBioResult("unavailable", keyword, "NameBio returned an unexpected response.")
    out = {}
    for p in PLACEMENTS:
        raw = payload["data"].get(p)
        if not isinstance(raw, dict):
            return NameBioResult("unavailable", keyword, "NameBio returned an unexpected response.")
        out[p] = {k: _num(raw.get(k)) for k in ("sale_count", "price_sum", "price_avg", "price_max", "price_stddev")}
    if all(v["sale_count"] <= 0 for v in out.values()):
        return NameBioResult("no_data", keyword, "No recorded data for this keyword.", out)
    return NameBioResult("ok", keyword, "", out)


def cached(db, keyword: str, max_age_days: float) -> NameBioResult | None:
    """Local cache read only: no network."""
    row = db.namebio_get(keyword)
    if not row or time.time() - row["fetched_epoch"] > max_age_days * 86400:
        return None
    try:
        res = parse(keyword, json.loads(row["response"]))
    except ValueError:
        return None
    if res.status not in ("ok", "no_data"):
        return None
    res.fetched_at, res.from_cache = row["fetched_at"], True
    return res


def lookup(cfg, db, keyword: str, timeout: float | None = None) -> NameBioResult:
    """One manual lookup. Never raises. Failures are returned, never cached, never touch other tables."""
    keyword = (keyword or "").strip().lower()
    if not _KEYWORD.match(keyword):
        return NameBioResult("unavailable", keyword, "Unavailable: the keyword must be letters a-z only.")
    try:
        hit = cached(db, keyword, cfg.namebio_cache_days)
        if hit:
            return hit
        wait = db.namebio_wait_seconds(cfg.namebio_max_per_minute)
        if wait > 0:
            return NameBioResult("rate_limited", keyword,
                                 f"Unavailable: NameBio allows {cfg.namebio_max_per_minute} lookups per minute. "
                                 f"Try again in about {int(wait) + 1} seconds.")
        db.namebio_log_request()                      # counted even if the request then fails
        body = urllib.parse.urlencode({"keyword": keyword}).encode()
        req = urllib.request.Request(cfg.namebio_url, data=body, method="POST", headers={
            "User-Agent": cfg.user_agent, "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or cfg.timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, (e.read() if e.fp else b"")
        if status == 429:
            db.namebio_log_request(cfg.namebio_max_per_minute)       # NameBio asks for a one-minute pause
            return NameBioResult("rate_limited", keyword,
                                 "Unavailable: NameBio rate limit reached. Wait one minute and try again.")
        if status != 200:
            return NameBioResult("unavailable", keyword, f"Unavailable: NameBio answered HTTP {status}.")
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(payload, dict) and payload.get("status") == "error":
            msg = str(payload.get("status_message") or "")
            if "rate" in msg.lower():
                db.namebio_log_request(cfg.namebio_max_per_minute)
                return NameBioResult("rate_limited", keyword,
                                     "Unavailable: NameBio rate limit reached. Wait one minute and try again.")
            return NameBioResult("unavailable", keyword, "Unavailable: NameBio reported an error.")
        res = parse(keyword, payload)
        if res.status in ("ok", "no_data"):
            db.namebio_put(keyword, json.dumps(payload))
            row = db.namebio_get(keyword)
            res.fetched_at = row["fetched_at"] if row else ""
        return res
    except (socket.timeout, TimeoutError):
        return NameBioResult("unavailable", keyword, "Unavailable: NameBio timed out.")
    except (urllib.error.URLError, ConnectionError, OSError):
        return NameBioResult("unavailable", keyword, "Unavailable: could not reach NameBio.")
    except ValueError:
        return NameBioResult("unavailable", keyword, "Unavailable: NameBio returned an unreadable response.")
    except Exception as e:                            # never let an optional lookup break the app
        return NameBioResult("unavailable", keyword, f"Unavailable: {type(e).__name__}.")
