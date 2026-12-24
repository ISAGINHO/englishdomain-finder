"""Lexicon layer: real morphemes, vocabulary and meaning. Entry point: get_lexicon()."""
from __future__ import annotations

from ..contracts import Morpheme
from .negative import NEGATIVE_WORDS, is_negative

__all__ = ["get_lexicon", "Morpheme", "NEGATIVE_WORDS", "is_negative"]


def get_lexicon(cfg=None, db=None, http=None):
    """Build a Lexicon (full contract Protocol plus segment_all/harvest/link_vowel extras)."""
    from .core import LexiconImpl
    return LexiconImpl(cfg=cfg, db=db, http=http)
