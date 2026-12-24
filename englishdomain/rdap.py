"""RDAP availability checks against the registry's official service (found via the IANA bootstrap file).

A TLD is only usable when the IANA bootstrap advertises an RDAP URL for it AND the service passes a
self-test (a known-registered name returns 200, a random unused name returns 404). Anything else is
unsupported/inconclusive and is never reported as available.
"""
from __future__ import annotations

import json
import random
import re
import string
import threading
from dataclasses import dataclass

from .db import now_iso
from .http import Http, HttpError

AVAILABLE, REGISTERED, UNVERIFIED = "available", "registered", "unverified"
TLD_RE = re.compile(r"[a-z]{2,63}")          # plain ASCII TLDs only (no IDN / punycode)

KNOWN_CONTROLS = {                            # names known to be registered (used by the self-test)
    "si": ["arnes.si", "gov.si", "google.si"],
    "com": ["google.com", "example.com"],
    "net": ["example.net", "google.net"],
    "org": ["example.org", "wikipedia.org"],
}
GENERIC_CONTROL_LABELS = ["nic", "google", "example", "domain", "registry"]


class RdapUnavailable(Exception):
    """The TLD has no usable RDAP service, or it failed its self-test; no result can be trusted."""


def normalize_tld(tld: str) -> str:
    t = (tld or "").strip().lower().lstrip(".")
    if not TLD_RE.fullmatch(t):
        raise RdapUnavailable(f"'{tld}' is not a valid ASCII TLD")
    return t


def parse_bootstrap(body: str) -> dict[str, str]:
    """Map each ASCII TLD to its RDAP base URL (https preferred). TLDs without a URL are left out."""
    try:
        services = json.loads(body)["services"]
        out: dict[str, str] = {}
        for tlds, urls in services:
            urls = [u for u in urls if isinstance(u, str) and u.startswith(("https://", "http://"))]
            if not urls:
                continue
            base = next((u for u in urls if u.startswith("https://")), urls[0])
            base = base if base.endswith("/") else base + "/"
            for t in tlds:
                t = str(t).lower()
                if TLD_RE.fullmatch(t):
                    out.setdefault(t, base)
        return out
    except (ValueError, KeyError, TypeError) as e:
        raise RdapUnavailable(f"IANA RDAP bootstrap file is malformed: {e}") from e


def fetch_bootstrap(cfg, http: Http) -> dict[str, str]:
    try:
        r = http.get(cfg.rdap_bootstrap, use_cache=True, accept="application/json")
    except HttpError as e:
        raise RdapUnavailable(f"could not download the IANA RDAP bootstrap file: {e}") from e
    if r.status != 200:
        raise RdapUnavailable(f"IANA RDAP bootstrap returned HTTP {r.status}")
    return parse_bootstrap(r.body)


def supported_tlds(cfg, http: Http | None = None) -> list[str]:
    """TLDs for which IANA advertises an RDAP service (sorted). Raises RdapUnavailable on failure."""
    return sorted(fetch_bootstrap(cfg, http or Http(cfg)))


@dataclass
class RdapResult:
    domain: str
    state: str                 # available (= HTTP 404, apparently unregistered) | registered | unverified
    http_status: int | None
    detail: str
    url: str
    checked_at: str


class RdapChecker:
    def __init__(self, cfg, http: Http):
        self.cfg, self.http = cfg, http
        self._base: str | None = None
        self._lock = threading.Lock()

    def base_url(self) -> str:
        with self._lock:
            if self._base:
                return self._base
            tld = normalize_tld(self.cfg.tld)
            base = fetch_bootstrap(self.cfg, self.http).get(tld)
            if not base:
                raise RdapUnavailable(f".{tld} has no usable RDAP service in the IANA bootstrap file "
                                      f"(unsupported); availability cannot be checked")
            self._base = base
            return base

    def check(self, domain: str) -> RdapResult:
        if not domain.endswith("." + normalize_tld(self.cfg.tld)):
            raise ValueError(f"{domain} is not under .{self.cfg.tld}")
        url = self.base_url() + "domain/" + domain
        try:
            r = self.http.get(url, accept="application/rdap+json, application/json")
        except HttpError as e:
            return RdapResult(domain, UNVERIFIED, None, f"{e.kind}: {e}", url, now_iso())
        if r.status == 200:
            return RdapResult(domain, REGISTERED, 200, "RDAP returned a registration record", url, now_iso())
        if r.status == 404:
            code = None
            try:
                code = json.loads(r.body).get("errorCode")
            except (ValueError, AttributeError):
                pass
            if code not in (None, 404):
                return RdapResult(domain, UNVERIFIED, 404, f"404 with unexpected errorCode {code}", url, now_iso())
            return RdapResult(domain, AVAILABLE, 404, "RDAP 404: apparently unregistered", url, now_iso())
        return RdapResult(domain, UNVERIFIED, r.status, f"unexpected HTTP {r.status}", url, now_iso())

    def controls(self) -> list[str]:
        tld = normalize_tld(self.cfg.tld)
        given = [c.strip().lower() for c in self.cfg.rdap_control_registered.split(",") if c.strip()]
        given = [c for c in given if c.endswith("." + tld)]
        return given or KNOWN_CONTROLS.get(tld) or [f"{lab}.{tld}" for lab in GENERIC_CONTROL_LABELS]

    def preflight(self) -> str:
        """Prove the service distinguishes registered from unregistered names. Raises RdapUnavailable."""
        base = self.base_url()
        tld = normalize_tld(self.cfg.tld)
        controls = self.controls()
        if not any(self.check(c).state == REGISTERED for c in controls):
            raise RdapUnavailable(f"RDAP self-test inconclusive for .{tld}: none of the control domains "
                                  f"({', '.join(controls)}) returned HTTP 200 at {base}; nothing is reported "
                                  f"as available (set EDF_RDAP_CONTROL_REGISTERED to names you know are registered)")
        junk = "zzq" + "".join(random.choices(string.ascii_lowercase, k=14)) + "." + tld
        res = self.check(junk)
        if res.state != AVAILABLE:
            raise RdapUnavailable(f"RDAP self-test failed: a random unused name returned {res.state} "
                                  f"(HTTP {res.http_status}) at {base}")
        return base
