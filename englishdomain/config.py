"""Configuration. Every value can be overridden with an EDF_* environment variable."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields


@dataclass
class Config:
    # storage (local SQLite database)
    db_path: str = "data/englishdomain.sqlite3"
    # search goals / hard limits (these prevent infinite loops)
    target: int = 20
    max_rounds: int = 60
    max_http_requests: int = 800
    max_seconds: float = 420.0
    max_consecutive_source_failures: int = 6
    # candidate filters
    min_len: int = 3
    max_len: int = 9
    min_score: float = 35.0
    min_word_frequency: float = 3.5      # dictionary vocabulary: Zipf floor; 0 includes rare words
    # networking
    wiktionary_api: str = "https://en.wiktionary.org/w/api.php"
    wiktionary_wiki: str = "https://en.wiktionary.org/wiki/"
    rdap_bootstrap: str = "https://data.iana.org/rdap/dns.json"
    rdap_preflight: bool = True           # prove RDAP works before trusting any 404
    rdap_control_registered: str = ""     # optional known-registered names for the selected TLD (comma list)
    tld: str = "si"
    user_agent: str = "EnglishDomainFinder/1.0 (personal local tool; no commercial use)"
    timeout: float = 15.0
    max_retries: int = 3
    backoff_base: float = 1.0
    min_interval: float = 0.25            # polite minimum seconds between requests per host
    # English Wiktionary is asked politely: one request at a time, ~1 s apart, 429s honoured
    wiktionary_interval: float = 1.0      # seconds between Wiktionary requests (they are also serialized)
    wiktionary_429_default_wait: float = 5.0   # wait at least this long after a 429 without a usable Retry-After
    wiktionary_429_max_wait: float = 120.0     # a longer Retry-After is not slept through; the run reports it instead
    workers: int = 4                      # bounded concurrency
    cache_ttl_hours: float = 168.0        # dictionary / bootstrap response cache
    retry_unverified_after_hours: float = 6.0
    recheck_registered_after_days: float = 30.0
    pages_per_query: int = 4              # search result pages (50 each) per query
    # market-signal screening (optional, never blocks a run). Sources: Wikipedia API, GitHub REST API.
    research_enabled: bool = True
    research_max_requests: int = 40       # separate HTTP budget, so research can never starve the main run
    research_max_seconds: float = 90.0
    research_ttl_days: float = 30.0       # complete results are reused this long
    research_retry_hours: float = 6.0     # failed/partial results are retried after this
    research_wikipedia_api: str = "https://en.wikipedia.org/w/api.php"
    research_wikipedia_wiki: str = "https://en.wikipedia.org/wiki/"
    research_github_api: str = "https://api.github.com"
    research_github_interval: float = -1.0  # seconds between GitHub calls; -1 = automatic (6.5 s, 2.2 s with token)
    github_token: str = ""                # OPTIONAL (EDF_GITHUB_TOKEN): only raises GitHub's rate limit
    # optional manual NameBio lookup (free RetailStats endpoint only; never called during discovery)
    namebio_url: str = "https://api.namebio.com/retailstats"
    namebio_max_per_minute: int = 4       # NameBio's documented limit for this endpoint
    namebio_cache_days: float = 30.0      # successful lookups are reused this long
    # optional advanced English search (all defaults = the original behaviour)
    datamuse_api: str = "https://api.datamuse.com/words"
    root_words: str = ""                # optional comma-separated base words; blank discovers online
    root_min_frequency: float = 3.0      # familiarity of each part in an online combination
    kinds: str = "dictionary"             # comma list of: dictionary, emerging, invented, roots
    topic: str = "any"                    # any | ai_tech | science_math | mind_knowledge | business_finance | ...
    use_preferences: bool = False         # adapt ordering to the watchlist (never changes stored scores)
    number_mode: str = "letters"         # letters | mixed | numeric
    digit_count: int = 4                 # exact digit count, excludes the TLD
    number_position: str = "suffix"      # prefix | suffix | either (mixed mode)
    allow_leading_zeros: bool = False
    recent_since_year: int = 2005         # "emerging" needs entry evidence from this year on, or a neologism label
    seed: int | None = None               # fixed seed => reproducible strategy order (tests)

    @classmethod
    def from_env(cls, **overrides) -> "Config":
        cfg = cls()
        for f in fields(cls):
            raw = os.environ.get("EDF_" + f.name.upper())
            if raw is None:
                continue
            cur = getattr(cfg, f.name)
            if f.name == "seed":
                val = int(raw)
            elif isinstance(cur, bool):
                val = raw.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(cur, int):
                val = int(raw)
            elif isinstance(cur, float):
                val = float(raw)
            else:
                val = raw
            setattr(cfg, f.name, val)
        for k, v in overrides.items():
            setattr(cfg, k, v)
        return cfg
