"""Shared interfaces (dataclasses and Protocols) between the subsystems: Brain, Lexicon, Generators, Judge, Availability.
The subsystems only depend on this module, never on each other, so each can be tested with fakes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional, Protocol, runtime_checkable

CONTRACT_VERSION = 1
THEMES = ("ai_tech", "science_math", "mind_knowledge", "business_finance", "creative_media", "nature_energy")
STOP_REASONS = ("target_reached", "user_stop", "time_limit", "request_budget", "rdap_unavailable",
                "source_failure", "interrupted", "exhausted")   # "exhausted" only when truly nothing is left


@dataclass(frozen=True)
class Morpheme:
    text: str            # lowercase a-z only
    kind: str            # word | root | prefix | suffix | combining   (combining = neuro, techno, logo ...)
    meaning: str         # short English gloss, e.g. "mind"
    origin: str          # english | greek | latin | germanic | romance | other
    themes: tuple = ()   # subset of THEMES (or free-text theme keys created by expand_theme)
    freq: float = 0.0    # wordfreq Zipf of `text` as an English word (0 if not a word)
    source: str = "curated"   # curated | wiktionary | datamuse | wordnet | llm | learned


@dataclass
class Brief:                      # what the user wants; built by the UI/Brain, read by everyone
    text: str = ""                # free text, e.g. "short AI names that sound classical"
    themes: tuple = ()
    keywords: tuple = ()
    min_len: int = 4
    max_len: int = 9
    tld: str = "si"
    style: tuple = ()             # any of: classical, techy, soft, hard, playful, serious, short, invented
    avoid: tuple = ()             # substrings/words the user does not want
    families: tuple = ()          # generator families to prefer; empty = all
    quality_floor: float = 60.0   # 0-100 minimum Judgement.score to be shown (never lowered automatically)
    duo_roots: tuple = ()         # user-chosen root words for duo mode; empty = normal mode


@dataclass
class Candidate:
    name: str                     # label before the TLD, lowercase a-z (digits only if a generator says so in meta)
    recipe: str                   # generator id, e.g. "blend.overlap"
    family: str                   # blend | compound | classical | affix | clip | respell | markov | dictionary | legacy
    parts: tuple = ()             # ordered components, e.g. ("cogni", "nexus")
    rationale: str = ""           # ONE human sentence: why this name exists / what it means
    themes: tuple = ()
    meta: dict = field(default_factory=dict)


@dataclass
class Judgement:
    name: str
    score: float                  # 0-100
    verdict: str                  # accept | maybe | reject
    reasons: list = field(default_factory=list)   # human sentences, positive and negative
    parts: dict = field(default_factory=dict)     # sub-scores 0-100: pronounceability, spelling, memorability, ...
    flags: list = field(default_factory=list)     # e.g. offensive_substring, hidden_word, trademark_like, awkward


@dataclass
class AvailResult:
    domain: str
    state: str                    # available | registered | unverified   (available == "apparently unregistered")
    method: str                   # cache | dns | rdap
    detail: str = ""
    http_status: Optional[int] = None
    checked_at: str = ""
    url: str = ""


@dataclass
class GenContext:
    brief: Brief
    lexicon: Any                  # a Lexicon
    rng: Any                      # random.Random (seeded by caller; use it, never the global random)
    seen: Callable[[str], bool]   # True if this name was already generated/used (skip it)


class LLMError(Exception):
    pass


@runtime_checkable
class LLM(Protocol):
    name: str
    available: bool               # False for the null LLM
    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str: ...  # raises LLMError


@runtime_checkable
class Lexicon(Protocol):
    def morphemes(self, themes: tuple = (), kinds: tuple = (), origin: tuple = (), limit: int = 0) -> list: ...   # list[Morpheme]
    def neighbors(self, word: str, themes: tuple = (), limit: int = 50) -> list: ...   # related words (str), best first
    def expand_theme(self, text: str, limit: int = 60) -> list: ...                    # free text -> list[Morpheme]
    def is_word(self, text: str) -> bool: ...        # real English word? (offline first)
    def freq(self, text: str) -> float: ...          # Zipf, 0 if unknown
    def gloss(self, text: str) -> str: ...           # short meaning or ""
    def syllables(self, text: str) -> list: ...      # list[str]
    def segment(self, name: str) -> list: ...        # best split of `name` into known words/morphemes, [] if none
    def learn(self, morphemes: list) -> None: ...    # persist newly found morphemes


@runtime_checkable
class Generator(Protocol):
    id: str
    family: str
    def stream(self, ctx: GenContext) -> Iterator[Candidate]: ...   # lazy; never raises; practically endless


@runtime_checkable
class Judge(Protocol):
    def judge(self, c: Candidate, brief: Brief) -> Judgement: ...
    def judge_many(self, cs: list, brief: Brief) -> list: ...
    def learn(self, liked: list, disliked: list) -> None: ...      # lists of names (str)


@runtime_checkable
class AvailabilityChecker(Protocol):
    def preflight(self, tld: str) -> str: ...                      # raises englishdomain.rdap.RdapUnavailable
    def check_many(self, domains: list) -> list: ...               # list[AvailResult], same order


@runtime_checkable
class Store(Protocol):
    def unseen(self, names: list, tld: str) -> list: ...           # names never generated/judged before
    def mark_seen(self, rows: list) -> None: ...                   # dicts: name, tld, recipe, score, verdict, state
    def add_feedback(self, domain: str, signal: str, note: str = "") -> None: ...   # signal: like | dislike | star | bought
    def feedback(self) -> list: ...                                # dicts: domain, signal, note, ts


@runtime_checkable
class Engine(Protocol):
    def run(self) -> Any: ...                                      # returns englishdomain.pipeline.RunResult
    def stop(self) -> None: ...                                    # cooperative; run() returns stop_reason "user_stop"


# Progress events (plain dicts passed to progress(ev)):
#   {"type":"status","msg":str}   {"type":"funnel", generated, judged, judge_pass, dns_checked, rdap_checked, available, shown}
#   {"type":"found","domain":str,"score":float,"recipe":str}   {"type":"arm","recipe":str,"pulls":int,"reward":float}
#   {"type":"note","msg":str}     {"type":"error","msg":str}   {"type":"done","found":int,"msg":stop_reason}
