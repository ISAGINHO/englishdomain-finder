"""Judge package: taste, meaning and risk scoring for candidate domain names.

Usage: judge = get_judge(); judge.judge(Candidate(...), Brief(...))
"""
from __future__ import annotations

from .settings import JudgeSettings

__all__ = ["get_judge", "JudgeSettings"]


def get_judge(cfg=None, lexicon=None, llm=None, db=None):
    """Build a Judge. `cfg` may be a JudgeSettings (anything else is ignored); env EDF_JUDGE_* applies."""
    from .core import JudgeImpl
    st = cfg if isinstance(cfg, JudgeSettings) else JudgeSettings.from_env()
    return JudgeImpl(st, lexicon=lexicon, llm=llm, db=db)
