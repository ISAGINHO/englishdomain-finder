"""Lightweight market-signal screening: a *manual-research priority* (high / medium / low / unknown).

This is a screening aid only. It is NOT a valuation, NOT a sale probability and NOT part of the 0-100
word-quality score. It looks for publicly discoverable evidence that a word is already used as a name in
technology, from two sources whose public APIs permit this kind of light, attributed use:

* Wikipedia search API (CC BY-SA; we store only article titles + links, never article text): how many
  technology-context articles carry the word in their title (excluding the plain dictionary-style title).
* GitHub REST API (public repository metadata, unauthenticated 10 search requests/min; an optional
  EDF_GITHUB_TOKEN only raises that limit): the most-starred repository named exactly like the word.

Reported domain SALES (NameBio, DNJournal, marketplaces) are NOT queried: they have no open API that we
could confirm permits automated use, so they only appear as manual-research links.

Existing use is ambiguous for resale: it can mean demand, but also an existing brand or trademark.
Every failure or absence of evidence yields "unknown" and never blocks the main workflow.
"""
from __future__ import annotations

import dataclasses
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field

from .http import BudgetExceeded, Http, HttpError

TECH_TERMS = ["software", "computing", "artificial intelligence", "machine learning", "technology",
              "startup", "programming", "internet", "robotics", "semiconductor"]
PRIORITIES = ("high", "medium", "low", "unknown")
DISCLAIMER = "Screening aid only: not a valuation or sale estimate; existing use may also mean trademark conflicts."
GITHUB_UNAUTH_INTERVAL = 6.5      # GitHub allows 10 unauthenticated search requests per minute
GITHUB_AUTH_INTERVAL = 2.2        # 30/min with a token


@dataclass
class Signal:
    word: str
    priority: str = "unknown"
    status: str = "failed"              # ok | partial | failed
    reason: str = ""
    evidence: list = field(default_factory=list)   # [{"source","label","url","detail"}]
    links: list = field(default_factory=list)      # evidence links + manual-research links
    cached: bool = False


def manual_links(word: str) -> list[dict]:
    q = urllib.parse.quote_plus(f'"{word}.com" domain sold')
    return [
        {"kind": "manual", "label": "NameBio (search the word manually)", "url": "https://namebio.com/"},
        {"kind": "manual", "label": "DNJournal sales charts", "url": "https://www.dnjournal.com/ytd-sales-charts.htm"},
        {"kind": "manual", "label": "Web search: reported sales", "url": f"https://duckduckgo.com/?q={q}"},
    ]


def _points_wiki(n: int) -> int:
    return 0 if n <= 0 else 1 if n == 1 else 2 if n <= 3 else 3


def _points_stars(stars: int) -> int:
    return 3 if stars >= 5000 else 2 if stars >= 500 else 1 if stars >= 50 else 0


def classify(points: int, ok_sources: int, total_sources: int) -> str:
    """No evidence -> unknown. Corroboration from both sources is needed for 'high'."""
    if ok_sources == 0 or points <= 0:
        return "unknown"
    prio = "high" if points >= 5 else "medium" if points >= 3 else "low"
    if ok_sources < total_sources and prio == "high":     # partial research never claims 'high'
        prio = "medium"
    return prio


class Researcher:
    def __init__(self, cfg, db, http: Http | None = None):
        self.cfg, self.db = cfg, db
        if http is None:
            rcfg = dataclasses.replace(cfg, max_http_requests=cfg.research_max_requests, max_retries=1)
            http = Http(rcfg, db)
        self.http = http
        gh_host = urllib.parse.urlparse(cfg.research_github_api).netloc
        gap = cfg.research_github_interval
        if gap < 0:
            gap = GITHUB_AUTH_INTERVAL if cfg.github_token else GITHUB_UNAUTH_INTERVAL
        self.http.host_interval.setdefault(gh_host, gap)
        self.github_blocked = False       # set once GitHub rate-limits us: stop asking for this run

    # ------------------------------------------------------------------ sources
    def _wikipedia(self, word: str):
        """Returns (points, evidence list, detail text). Raises HttpError/ValueError on failure."""
        query = f'"{word}" (' + " OR ".join(f'"{t}"' if " " in t else t for t in TECH_TERMS) + ")"
        r = self.http.get(self.cfg.research_wikipedia_api,
                          {"action": "query", "list": "search", "srsearch": query, "srnamespace": "0",
                           "srlimit": "20", "srprop": "snippet", "format": "json", "formatversion": "2"},
                          use_cache=True, accept="application/json")
        if r.status != 200:
            raise ValueError(f"Wikipedia API HTTP {r.status}")
        data = json.loads(r.body)
        if isinstance(data, dict) and "error" in data:
            raise ValueError("Wikipedia API error")
        tok = re.compile(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", re.I)
        tech = re.compile("|".join(re.escape(t) for t in TECH_TERMS), re.I)
        hits = []
        for h in data.get("query", {}).get("search", []):
            title, snippet = h.get("title", ""), re.sub(r"<[^>]+>", "", h.get("snippet", ""))
            if title.lower() == word or not tok.search(title):
                continue
            if tech.search(snippet) or tech.search(title):
                hits.append(title)
        ev = [{"source": "Wikipedia", "label": t,
               "url": self.cfg.research_wikipedia_wiki + urllib.parse.quote(t.replace(" ", "_")),
               "detail": "technology-context article titled with the word"} for t in hits[:3]]
        return _points_wiki(len(hits)), ev, len(hits)

    def _github(self, word: str):
        """Returns (points, evidence list, top_stars or None). Raises on failure / rate limit."""
        if self.github_blocked:
            raise ValueError("GitHub rate limit reached earlier in this run")
        hdr = {"X-GitHub-Api-Version": "2022-11-28"}
        if self.cfg.github_token:
            hdr["Authorization"] = f"Bearer {self.cfg.github_token}"
        r = self.http.get(self.cfg.research_github_api.rstrip("/") + "/search/repositories",
                          {"q": f"{word} in:name", "sort": "stars", "order": "desc", "per_page": "10"},
                          use_cache=True, accept="application/vnd.github+json", extra_headers=hdr)
        if r.status in (403, 429):
            self.github_blocked = True
            raise ValueError(f"GitHub API rate limit (HTTP {r.status})")
        if r.status != 200:
            raise ValueError(f"GitHub API HTTP {r.status}")
        items = json.loads(r.body).get("items", [])
        exact = [i for i in items if str(i.get("name", "")).lower() == word]
        if not exact:
            return 0, [], None
        top = max(exact, key=lambda i: int(i.get("stargazers_count") or 0))
        stars = int(top.get("stargazers_count") or 0)
        ev = [{"source": "GitHub", "label": top.get("full_name", word), "url": top.get("html_url", ""),
               "detail": f"most-starred repository named exactly '{word}' ({stars} stars)"}]
        return _points_stars(stars), ev, stars

    # ------------------------------------------------------------------ one word
    def research_word(self, word: str) -> Signal:
        cached = self.db.research_get(word, self.cfg.research_ttl_days, self.cfg.research_retry_hours)
        if cached:
            ev = json.loads(cached["evidence"] or "[]")
            return Signal(word, cached["priority"], cached["status"], cached["reason"] or "", ev,
                          json.loads(cached["links"] or "[]"), cached=True)
        points, evidence, parts, ok, failures = 0, [], [], 0, []
        for name, fn in (("Wikipedia", self._wikipedia), ("GitHub", self._github)):
            try:
                p, ev, info = fn(word)
            except BudgetExceeded:
                raise
            except (HttpError, ValueError, KeyError, TypeError) as e:
                failures.append(f"{name} unavailable ({e})")
                continue
            ok += 1
            points += p
            evidence += ev
            if name == "Wikipedia" and info:
                parts.append(f"{info} Wikipedia tech-context article title(s) contain '{word}'")
            if name == "GitHub" and info is not None:
                parts.append(f"top GitHub repo named '{word}' has {info} stars")
        prio = classify(points, ok, 2)
        status = "ok" if ok == 2 else "partial" if ok == 1 else "failed"
        if prio == "unknown":
            reason = ("No reliable evidence found in the checked sources." if ok else
                      "Research unavailable right now.") + (" " + "; ".join(failures) if failures else "")
        else:
            reason = "; ".join(parts) + (f" (partial: {'; '.join(failures)})" if failures else "") + "."
            reason = reason[0].upper() + reason[1:]
        links = [{"kind": "evidence", **{k: e[k] for k in ("label", "url")}, "source": e["source"]} for e in evidence]
        links += manual_links(word)
        sig = Signal(word, prio, status, reason, evidence, links)
        self.db.research_put(word, prio, status, reason, json.dumps(evidence), json.dumps(links))
        return sig

    # ------------------------------------------------------------------ many words
    def research_words(self, words, max_seconds: float | None = None) -> dict[str, Signal]:
        """Best effort within a time and request budget; words left over simply stay un-researched."""
        deadline = time.monotonic() + (self.cfg.research_max_seconds if max_seconds is None else max_seconds)
        out: dict[str, Signal] = {}
        for w in dict.fromkeys(words):
            if time.monotonic() > deadline:
                break
            try:
                out[w] = self.research_word(w)
            except BudgetExceeded:
                break
            except Exception:             # screening must never disturb the main workflow
                continue
        return out
