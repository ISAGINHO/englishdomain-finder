"""Shared vocabulary: word frequencies, name segmentation (all splits), edit-distance-1 lookups."""
from __future__ import annotations

import json
import math
import os
import threading
from functools import lru_cache

from .settings import JudgeSettings

DATA = os.path.join(os.path.dirname(__file__), "data")
_LOCK = threading.Lock()
_CACHE: dict = {}


def load_json(name: str) -> dict:
    """Load a JSON file from judge/data; returns {} on any problem."""
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _wordfreq_zipf(top_n: int) -> dict:
    """Zipf frequency of the top_n English words (empty dict if wordfreq is missing)."""
    try:
        from wordfreq import get_frequency_dict
        fd = get_frequency_dict("en")
    except Exception:  # missing package or data: fall back to the tiny built-in list
        return {}
    top = sorted(fd.items(), key=lambda kv: -kv[1])[: top_n * 2]
    out = {}
    for w, f in top:
        if w.isascii() and w.isalpha() and f > 0:
            out[w] = math.log10(f) + 9.0
            if len(out) >= top_n:
                break
    return out


def edit1(a: str, b: str) -> bool:
    """True if Levenshtein distance(a, b) <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    if la == lb:
        return a[i + 1:] == b[i + 1:]
    return a[i:] == b[i + 1:]


def _variants(w: str) -> set:
    return {w} | {w[:i] + w[i + 1:] for i in range(len(w))}


class DeleteIndex:
    """Symmetric-delete index: fast 'is anything within edit distance 1?' lookups."""

    def __init__(self, words) -> None:
        self.idx: dict = {}
        for w in words:
            for v in _variants(w):
                self.idx.setdefault(v, []).append(w)

    def near(self, name: str) -> list:
        """Words at edit distance exactly 0 or 1 from `name`."""
        out, seen = [], set()
        for v in _variants(name):
            for w in self.idx.get(v, ()):
                if w not in seen and edit1(name, w):
                    seen.add(w)
                    out.append(w)
        return out


class Vocab:
    """Word frequencies + segmentation. Build once per process via get_vocab()."""

    def __init__(self, st: JudgeSettings) -> None:
        self.st = st
        self.zipf = _wordfreq_zipf(st.vocab_size)
        extra = {}
        for f in ("positive.json", "negative.json"):
            for w in load_json(f).get("words", []):
                extra[w] = 4.0
        for w, z in extra.items():            # fallback + coverage for sentiment words
            self.zipf.setdefault(w, z)
        floor = {3: 3.8, 4: 3.3}
        self.pieces = {w for w, z in self.zipf.items() if len(w) >= 3 and z >= max(st.seg_min_zipf, floor.get(len(w), 0.0))}
        self.common = [w for w, z in self.zipf.items() if len(w) >= 4 and z >= st.common_zipf]
        self.common_idx = DeleteIndex(self.common)
        self.maxlen = max((len(w) for w in self.pieces), default=3)

    def freq(self, w: str) -> float:
        return self.zipf.get(w, 0.0)

    def add_pieces(self, words) -> None:
        for w in words:
            if len(w) >= 3:
                self.pieces.add(w)
                self.maxlen = max(self.maxlen, len(w))

    def segment_all(self, name: str, limit: int = 40, extra=None) -> list:
        """All splits of `name` into pieces (words >= 3 letters, plus optional `extra` pieces); capped."""
        n = len(name)
        if n == 0 or n > 24:
            return []
        out: list = []

        def go(i: int, acc: tuple) -> None:
            if len(out) >= limit:
                return
            if i == n:
                out.append(acc)
                return
            for j in range(min(n, i + max(self.maxlen, 12)), i + 2, -1):
                p = name[i:j]
                if p in self.pieces or (extra is not None and p in extra):
                    go(j, acc + (p,))

        go(0, ())
        return out

    def segment(self, name: str) -> list:
        """Best split of `name` (fewest pieces, most frequent words); [] if it cannot be fully split."""
        splits = self.segment_all(name)
        if not splits:
            return []

        def cost(s: tuple) -> float:
            return sum(1.0 + max(0.0, 7.0 - self.freq(p)) * 0.15 for p in s)

        return list(min(splits, key=lambda s: (cost(s), s)))


def get_vocab(st: JudgeSettings | None = None) -> Vocab:
    st = st or JudgeSettings()
    key = (st.vocab_size, st.seg_min_zipf, st.common_zipf)
    with _LOCK:
        v = _CACHE.get(key)
        if v is None:
            v = Vocab(st)
            _CACHE[key] = v
        return v


@lru_cache(maxsize=1)
def vowels() -> frozenset:
    return frozenset("aeiou")
