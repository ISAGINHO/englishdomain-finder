"""Generators: a large family of linguistically plausible, practically endless name creators."""
from __future__ import annotations

from typing import Iterable, List, Optional

from .affix_brand import AffixBrand
from .blend_overlap import BlendOverlap
from .blend_splice import BlendSplice
from .classical import ClassicalCompound
from .clip_word import ClipWord
from .compound_pair import CompoundPair
from .dictionary import DictionaryTheme
from .markov import MarkovTheme
from .mux import GeneratorMux
from .dedupe import NearDup
from .respell import RespellTweak
from .rhyme_alliter import RhymeAlliter

_CLASSES = [BlendOverlap, BlendSplice, ClassicalCompound, CompoundPair, AffixBrand, ClipWord, RespellTweak,
            MarkovTheme, RhymeAlliter, DictionaryTheme]

__all__ = ["make_generators", "all_generator_ids", "GeneratorMux", "NearDup"]


def all_generator_ids() -> List[str]:
    """Ids of every available generator, in registry order."""
    return [c.id for c in _CLASSES]


def make_generators(ids: Optional[Iterable[str]] = None, families: Iterable[str] = ()) -> list:
    """Fresh generator instances; `ids` selects by id (unknown ids ignored), `families` filters by family."""
    by_id = {c.id: c for c in _CLASSES}
    if isinstance(ids, str):
        ids = [ids]
    chosen = [by_id[i] for i in ids if i in by_id] if ids is not None else list(_CLASSES)
    fams = {families} if isinstance(families, str) else set(families or ())
    return [c() for c in chosen if not fams or c.family in fams]
