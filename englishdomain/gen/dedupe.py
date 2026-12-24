"""NearDup: keep one batch from containing several variants of the same name."""
from __future__ import annotations

import re

_SUBS = (("ph", "f"), ("ck", "k"), ("ch", "X"), ("c", "k"), ("ks", "x"), ("y", "i"), ("z", "s"), ("w", "v"))
_DOUBLE = re.compile(r"(.)\1+")


def normalize_key(name: str) -> str:
    """Spelling-insensitive key: ph/f, c/k, y/i, z/s merged, doubled letters collapsed."""
    n = name.lower()
    for a, b in _SUBS:
        n = n.replace(a, b)
    return _DOUBLE.sub(r"\1", n)


def _variants(n: str):
    yield n
    for i in range(len(n)):
        yield n[:i] + n[i + 1:]


def edit1(a: str, b: str) -> bool:
    """True if a and b differ by exactly one insertion, deletion or substitution."""
    if a == b:
        return False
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


class NearDup:
    """`add(name)` is True for a new name, False if it is a spelling twin or an edit-distance-1 neighbour."""

    def __init__(self, min_len_ed1: int = 5):
        self.min_len = min_len_ed1
        self._keys: set = set()
        self._index: dict = {}

    def near(self, name: str) -> bool:
        n = name.lower()
        if normalize_key(n) in self._keys:
            return True
        if len(n) >= self.min_len:
            for v in _variants(n):
                for other in self._index.get(v, ()):
                    if edit1(other, n):
                        return True
        return False

    def add(self, name: str) -> bool:
        if not name or self.near(name):
            return False
        n = name.lower()
        self._keys.add(normalize_key(n))
        if len(n) >= self.min_len:
            for v in _variants(n):
                self._index.setdefault(v, []).append(n)
        return True

    def __len__(self) -> int:
        return len(self._keys)
