"""Pools: cached, defensive access to the Lexicon (morphemes, syllables, neighbours, glosses)."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

from ..contracts import Morpheme
from .settings import GenSettings
from .text import syllabify


def _clean(ms) -> list:
    out, seen = [], set()
    for m in ms or []:
        t = getattr(m, "text", "")
        if isinstance(t, str) and len(t) >= 2 and t.isascii() and t.isalpha() and t.islower() and t not in seen:
            seen.add(t)
            out.append(m)
    return out


class Buckets:
    """Items grouped by length so a partner that fits the remaining room can be drawn in O(#lengths)."""

    def __init__(self, items, key: Callable = len):
        self.by: Dict[int, list] = {}
        for it in items:
            self.by.setdefault(key(it), []).append(it)
        self.lens = sorted(self.by)

    def pick(self, rng, max_len: int, min_len: int = 0):
        opts, total = [], 0
        for ln in self.lens:
            if min_len <= ln <= max_len:
                opts.append(ln)
                total += len(self.by[ln])
        if not total:
            return None
        r = rng.randrange(total)
        for ln in opts:
            n = len(self.by[ln])
            if r < n:
                return self.by[ln][r]
            r -= n
        return None


class Pools:
    def __init__(self, ctx, settings: GenSettings):
        self.lex, self.brief, self.st = ctx.lexicon, ctx.brief, settings
        self.index: Dict[str, object] = {}
        self._get: dict = {}
        self._syl: dict = {}
        self._nb: dict = {}
        self._gl: dict = {}
        self._common: dict = {}
        self._extra: Optional[list] = None

    def extra(self) -> list:
        """Morphemes derived from the brief's free text and keywords (kept first: they match the user's words)."""
        if self._extra is None:
            text = " ".join([str(self.brief.text or "")] + [str(k) for k in (self.brief.keywords or ())]).strip()
            try:
                self._extra = _clean(self.lex.expand_theme(text, 60)) if text else []
            except Exception:
                self._extra = []
        return self._extra

    def get(self, kinds, origin=()) -> list:
        key = (tuple(kinds), tuple(origin))
        if key in self._get:
            return self._get[key]
        ms: list = []
        for themes in (tuple(self.brief.themes or ()), ()):
            try:
                ms = _clean(self.lex.morphemes(themes=themes, kinds=tuple(kinds), origin=tuple(origin),
                                               limit=self.st.pool_limit))
            except Exception:
                ms = []
            if ms or not themes:
                break
        ex = [m for m in self.extra() if m.kind in kinds and (not origin or m.origin in origin)]
        res = _clean(ex + ms)
        for m in res:
            self.index.setdefault(m.text, m)
        self._get[key] = res
        return res

    def widen(self, ms: list, target: int = 300, per: int = 15, min_len: int = 3) -> list:
        """Small pools never starve a generator: top up with lexicon neighbours of the whole words (as 'neighbor' morphemes)."""
        if len(ms) >= target:
            return ms
        have, out = {m.text for m in ms}, list(ms)
        for m in ms:
            if m.kind != "word":
                continue
            for w in self.neigh(m.text)[:per]:
                if w in have or len(w) < min_len:
                    continue
                have.add(w)
                nm = Morpheme(w, "word", self.meaning(w), "english", m.themes, 0.0, "neighbor")
                self.index.setdefault(w, nm)
                out.append(nm)
                if len(out) >= target:
                    return out
        return out

    def by_theme(self, kinds) -> Dict[str, list]:
        want = tuple(self.brief.themes or ())
        groups: Dict[str, list] = {}
        for m in self.get(kinds):
            ts = [t for t in m.themes if not want or t in want] or list(m.themes) or ["_"]
            for t in ts:
                groups.setdefault(t, []).append(m)
        return {t: g for t, g in groups.items() if len(g) >= 2}

    def syl(self, text: str) -> list:
        s = self._syl.get(text)
        if s is None:
            try:
                s = [str(x) for x in self.lex.syllables(text)]
                if not s or "".join(s) != text:
                    s = syllabify(text)
            except Exception:
                s = syllabify(text)
            self._syl[text] = s
        return s

    def neigh(self, word: str) -> list:
        r = self._nb.get(word)
        if r is None:
            try:
                raw = self.lex.neighbors(word, themes=tuple(self.brief.themes or ()), limit=self.st.neighbor_limit)
            except Exception:
                raw = []
            r = [w for w in (raw or []) if isinstance(w, str) and len(w) >= 2 and w.isascii() and w.isalpha()
                 and w.islower() and w != word]
            self._nb[word] = r
        return r

    def meaning(self, text: str) -> str:
        m = self.index.get(text)
        if m is not None and m.meaning:
            return m.meaning
        if text not in self._gl:
            try:
                self._gl[text] = str(self.lex.gloss(text) or "")
            except Exception:
                self._gl[text] = ""
        return self._gl[text]

    def origin(self, text: str) -> str:
        m = self.index.get(text)
        return m.origin if m is not None else ""

    def is_word(self, text: str) -> bool:
        try:
            return bool(self.lex.is_word(text))
        except Exception:
            return False

    def common_word(self, text: str) -> bool:
        """True if `text` is a familiar English word (so a clip/respelling of it would collide with it)."""
        r = self._common.get(text)
        if r is None:
            try:
                r = bool(self.lex.is_word(text)) and float(self.lex.freq(text)) >= 3.0
            except Exception:
                r = False
            self._common[text] = r
        return r

    def themes_of(self, parts) -> tuple:
        want = tuple(self.brief.themes or ())
        out: list = []
        for p in parts:
            m = self.index.get(p)
            for t in (m.themes if m is not None else ()):
                if t not in out and (not want or t in want):
                    out.append(t)
        return tuple((out or list(want))[:3])
