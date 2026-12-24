"""Lexicon settings, read from EDF_LEX_* environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class LexSettings:
    use_network: bool = True            # Datamuse neighbours (only if an Http client is supplied)
    use_wordnet: bool = True            # nltk WordNet if installed and its data present
    wordnet_download: bool = False      # try nltk.download('wordnet') once (off by default)
    min_neighbor_freq: float = 3.0      # Zipf floor for neighbour words
    min_word_freq: float = 2.0          # Zipf floor for is_word()
    cache_ttl_days: float = 30.0
    datamuse_max: int = 40
    datamuse_url: str = "https://api.datamuse.com/words"
    wiktionary_url: str = "https://en.wiktionary.org/w/api.php"
    min_affix_words: int = 15           # harvest evidence: words listed under the affix category

    @classmethod
    def from_env(cls, cfg=None) -> "LexSettings":
        s = cls(
            use_network=_b("EDF_LEX_USE_NETWORK", True), use_wordnet=_b("EDF_LEX_USE_WORDNET", True),
            wordnet_download=_b("EDF_LEX_WORDNET_DOWNLOAD", False),
            min_neighbor_freq=_f("EDF_LEX_MIN_NEIGHBOR_FREQ", 3.0), min_word_freq=_f("EDF_LEX_MIN_WORD_FREQ", 2.0),
            cache_ttl_days=_f("EDF_LEX_CACHE_TTL_DAYS", 30.0), datamuse_max=int(_f("EDF_LEX_DATAMUSE_MAX", 40)),
            min_affix_words=int(_f("EDF_LEX_MIN_AFFIX_WORDS", 15)))
        s.datamuse_url = getattr(cfg, "datamuse_api", None) or s.datamuse_url
        s.wiktionary_url = getattr(cfg, "wiktionary_api", None) or s.wiktionary_url
        return s
