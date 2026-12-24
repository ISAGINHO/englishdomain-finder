"""Judge settings, read from EDF_JUDGE_* environment variables (same pattern as config.py)."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field, fields


def _default_cache_dir() -> str:
    return os.path.join(tempfile.gettempdir(), "edf_judge_cache")


@dataclass
class JudgeSettings:
    vocab_size: int = 40000          # wordfreq top-N words used to train the letter model
    seg_min_zipf: float = 3.0        # words usable as pieces when segmenting a name
    common_zipf: float = 4.3         # "very common word" threshold for the distinctiveness check
    learn_min_examples: int = 8      # feedback examples needed before the learned adjustment applies
    learn_max_adjust: float = 10.0   # +/- points the learned model may move a score
    use_vader: bool = True           # optional second opinion on sentiment (ignored if not installed)
    use_cmu: bool = True             # optional `pronouncing` syllable/stress check (ignored if missing)
    cache_dir: str = field(default_factory=_default_cache_dir)
    max_name_len: int = 30           # longer names are rejected immediately

    @classmethod
    def from_env(cls) -> "JudgeSettings":
        s = cls()
        for f in fields(cls):
            raw = os.environ.get("EDF_JUDGE_" + f.name.upper())
            if raw is None:
                continue
            cur = getattr(s, f.name)
            try:
                if isinstance(cur, bool):
                    val = raw.strip().lower() in ("1", "true", "yes", "on")
                elif isinstance(cur, int):
                    val = int(raw)
                elif isinstance(cur, float):
                    val = float(raw)
                else:
                    val = raw
            except ValueError:
                continue
            setattr(s, f.name, val)
        return s
