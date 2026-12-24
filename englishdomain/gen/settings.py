"""Settings for the generators, read from EDF_GEN_* environment variables (same pattern as config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _num(name: str, default, cast):
    try:
        return cast(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class GenSettings:
    pool_limit: int = 1500          # morphemes requested per pool from the lexicon
    patience: int = 1200            # consecutive failed draws before a generator moves to its next tier
    neighbor_limit: int = 40        # neighbours fetched per word
    style_floor: float = 0.2        # minimum acceptance probability when a style is requested
    markov_corpus_limit: int = 800  # morphemes used to train the letter model
    near_dup_min_len: int = 5       # edit-distance-1 suppression only for names at least this long
    batch_attempts: int = 25        # next_batch pulls at most n * batch_attempts + 100 candidates

    @classmethod
    def from_env(cls) -> "GenSettings":
        d = cls()
        return cls(
            pool_limit=_num("EDF_GEN_POOL_LIMIT", d.pool_limit, int),
            patience=_num("EDF_GEN_PATIENCE", d.patience, int),
            neighbor_limit=_num("EDF_GEN_NEIGHBOR_LIMIT", d.neighbor_limit, int),
            style_floor=_num("EDF_GEN_STYLE_FLOOR", d.style_floor, float),
            markov_corpus_limit=_num("EDF_GEN_MARKOV_CORPUS", d.markov_corpus_limit, int),
            near_dup_min_len=_num("EDF_GEN_NEARDUP_MIN_LEN", d.near_dup_min_len, int),
            batch_attempts=_num("EDF_GEN_BATCH_ATTEMPTS", d.batch_attempts, int),
        )
