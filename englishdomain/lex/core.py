"""LexiconImpl: curated table + learned morphemes + offline word knowledge + optional online enrichment."""
from __future__ import annotations

import json
import re
import threading
from dataclasses import replace
from pathlib import Path

from ..contracts import Morpheme
from . import net, theme
from .negative import is_negative
from .segment import segment_k
from .settings import LexSettings
from .store import LexStore
from .words import Words, zipf

_AZ = re.compile(r"[a-z]+")
KINDS = ("word", "root", "prefix", "suffix", "combining")
ORIGINS = ("english", "greek", "latin", "germanic", "romance", "other")
_MEAN_STOP = frozenset("of the to a an in on or and with from for be as by is one who what that which use used using having thing things state act made make "
    "being relating belonging full like not without very".split())
DATA = Path(__file__).parent / "data" / "morphemes.json"


def stem(w: str) -> str:
    """Light lemmatiser: robotics -> robot, machines -> machine, thinking -> think."""
    w = (w or "").lower()
    for suf in ("ics", "ing", "ies", "es", "ed", "s", "ic", "al", "ly"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            base = w[: -len(suf)]
            if suf == "ies":
                return base + "y"
            if suf in ("es", "ed") and not base.endswith(("ch", "sh", "x", "ss", "z")):
                return w[:-1] if w.endswith("es") or w.endswith("ed") else base
            return base
    return w


def _tokens(meaning: str) -> list:
    return [t for t in re.findall(r"[a-z]+", meaning.lower()) if t not in _MEAN_STOP and len(t) >= 3]


class LexiconImpl:
    def __init__(self, cfg=None, db=None, http=None, settings: LexSettings | None = None):
        self.s = settings or LexSettings.from_env(cfg)
        self.http = http
        self.store = LexStore(db)
        self.words = Words(self.s.use_wordnet, self.s.wordnet_download, self.s.min_word_freq)
        self._lock = threading.RLock()
        self._loaded = False
        self._entries: dict = {}        # (text, kind) -> Morpheme
        self._brand: dict = {}
        self._link: dict = {}
        self._meaning_idx: dict = {}    # stem -> [(text, kind)]
        self._dyn: dict = {}            # theme key -> [Morpheme]
        self._seg_cache: dict = {}
    # -- loading ------------------------------------------------------------------------------------
    def _load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            rows = []
            try:
                rows = json.loads(DATA.read_text(encoding="utf-8"))
            except Exception:
                rows = []
            for r in rows:
                self._add(r, "curated")
            for r in self.store.load_learned():
                self._add(r, r.get("source", "learned"))
            self._loaded = True

    def _add(self, r: dict, source: str) -> bool:
        text, kind = str(r.get("text", "")).lower(), r.get("kind", "word")
        if not _AZ.fullmatch(text) or kind not in KINDS or (text, kind) in self._entries:
            return False
        origin = r.get("origin", "other")
        m = Morpheme(text=text, kind=kind, meaning=str(r.get("meaning", "")),
                     origin=origin if origin in ORIGINS else "other",
                     themes=tuple(r.get("themes", ())), freq=zipf(text), source=source)
        self._entries[(text, kind)] = m
        self._brand[(text, kind)] = float(r.get("brand", 0.4))
        if r.get("link"):
            self._link[text] = r["link"]
        for t in {stem(x) for x in _tokens(m.meaning)}:
            self._meaning_idx.setdefault(t, []).append((text, kind))
        self._seg_cache.clear()
        return True

    # -- helpers used by theme.py / net.py ------------------------------------------------------------
    stem = staticmethod(stem)

    def is_negative(self, text: str) -> bool:
        return is_negative(text)

    def brand_of(self, m: Morpheme) -> float:
        return self._brand.get((m.text, m.kind), 0.3)

    def link_vowel(self, text: str) -> str:
        """Linking vowel for a combining form ('o' for neuro, 'i' for cogni) or ''."""
        self._load()
        return self._link.get(text, "")

    def has(self, text: str, kind: str) -> bool:
        self._load()
        return (text, kind) in self._entries

    def count(self) -> int:
        self._load()
        return len(self._entries)

    def lookup_text(self, text: str) -> list:
        self._load()
        return [m for k in KINDS if (m := self._entries.get((text, k)))]

    def lookup_meaning(self, word: str) -> list:
        self._load()
        out = [self._entries[k] for k in self._meaning_idx.get(stem(word), ())]
        return out + [m for m in self.lookup_text(word) if m not in out]

    def make_word(self, text: str, meaning: str) -> Morpheme:
        src = "wordnet" if self.words._get_wn() is not None else "datamuse"
        return Morpheme(text=text, kind="word", meaning=meaning, origin="english", themes=(),
                        freq=zipf(text), source=src)

    def remember_theme(self, key: str, ms: list) -> None:
        with self._lock:
            self._dyn[key] = list(ms)
        self.store.cache_put("theme:" + key, [[m.text, m.kind, m.meaning, m.origin, m.source] for m in ms])

    def _dyn_get(self, key: str) -> list:
        with self._lock:
            if key in self._dyn:
                return self._dyn[key]
        cached = self.store.cache_get("theme:" + key, 3650)
        if not cached:
            return []
        ms = [Morpheme(text=t, kind=k, meaning=mn, origin=o, themes=(key,), freq=zipf(t), source=s)
              for t, k, mn, o, s in cached if _AZ.fullmatch(t)]
        with self._lock:
            self._dyn[key] = ms
        return ms

    # -- contract API -----------------------------------------------------------------------------------
    def morphemes(self, themes: tuple = (), kinds: tuple = (), origin: tuple = (), limit: int = 0) -> list:
        try:
            self._load()
            themes = tuple(themes or ())
            pool = dict(self._entries)
            dyn_hits: set = set()
            for th in themes:
                if th not in ("ai_tech", "science_math", "mind_knowledge", "business_finance",
                              "creative_media", "nature_energy"):
                    for m in self._dyn_get(th):
                        pool.setdefault((m.text, m.kind), m)
                        dyn_hits.add((m.text, m.kind))
            scored = []
            for k, m in pool.items():
                if kinds and m.kind not in kinds or origin and m.origin not in origin:
                    continue
                match = len(set(themes) & set(m.themes)) + (1 if k in dyn_hits else 0)
                if themes and not match:
                    continue
                s = self._brand.get(k, 0.3) * 3 + 1.5 * match + max(0, 6 - len(m.text)) * 0.2 \
                    + (0.3 if m.kind == "word" else 0)
                scored.append((-s, m.text, m.kind, m))
            scored.sort(key=lambda x: x[:3])
            out, seen = [], set()
            for x in scored:
                if x[1] not in seen:
                    seen.add(x[1])
                    out.append(x[3])
            return out[:limit] if limit and limit > 0 else out
        except Exception:
            return []

    def _clean(self, w: str, ref: str) -> bool:
        return bool(_AZ.fullmatch(w)) and 3 <= len(w) <= 12 and w != ref and not is_negative(w) \
            and self.freq(w) >= self.s.min_neighbor_freq

    def neighbors(self, word: str, themes: tuple = (), limit: int = 50) -> list:
        try:
            w = (word or "").lower().strip()
            if not _AZ.fullmatch(w) or limit <= 0:
                return []
            self._load()
            scored: dict = {}

            def put(x: str, s: float):
                if self._clean(x, w) and scored.get(x, -1) < s:
                    scored[x] = s
            hits = self.lookup_meaning(w)
            hit_tokens = {stem(t) for m in hits for t in _tokens(m.meaning)}
            for m in hits:
                for t in _tokens(m.meaning):
                    put(t, 3.0)
            for t in hit_tokens:
                for k in self._meaning_idx.get(t, ()):
                    m = self._entries[k]
                    if m.kind == "word":
                        put(m.text, 2.0 + (0.5 if set(themes) & set(m.themes) else 0))
            for m in hits:
                for k, o in self._entries.items():
                    if o.kind == "word" and set(m.themes) & set(o.themes) and (not themes or set(themes) & set(o.themes)):
                        put(o.text, 1.0 + self._brand.get(k, 0) * 0.1)
            for x in self.words.wn_related(w):
                put(x, 1.5)
            for rel in ("ml", "rel_trg"):
                for i, x in enumerate(net.datamuse_words(self.http, self.s, self.store, w, rel)):
                    put(x, 1.2 - i * 0.01)
            ranked = sorted(scored.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))
            return [x for x, _ in ranked[:limit]]
        except Exception:
            return []

    def expand_theme(self, text: str, limit: int = 60) -> list:
        return theme.expand(self, text, limit)

    def is_word(self, text: str) -> bool:
        return self.words.is_word(text)

    def freq(self, text: str) -> float:
        return self.words.freq(text)

    def gloss(self, text: str) -> str:
        try:
            t = (text or "").lower().strip()
            self._load()
            for m in self.lookup_text(t):
                if m.meaning:
                    return m.meaning
            return self.words.wn_gloss(t)
        except Exception:
            return ""

    def syllables(self, text: str) -> list:
        try:
            return self.words.syllables(text)
        except Exception:
            return []

    def _unit_cost(self, s: str):
        if len(s) < 3:
            return None
        best = None
        for k in KINDS:
            if (s, k) in self._entries:
                best = 0.9 - self._brand.get((s, k), 0.3) * 0.2
                break
        z = zipf(s)
        if z >= 3.0 and not is_negative(s) or z >= 3.0 and best is None:
            wc = 1.0 + (0.4 if len(s) == 3 else 0) - min(z, 6.0) / 15
            best = wc if best is None else min(best, wc)
        return best

    def segment_all(self, name: str, k: int = 3) -> list:
        """Up to k alternative splits of `name`, best first (used to spot hidden words)."""
        try:
            self._load()
            n = (name or "").lower().strip(); key = (n, k)
            if key not in self._seg_cache:
                self._seg_cache[key] = segment_k(n, self._unit_cost, k)
            return [list(x) for x in self._seg_cache[key]]
        except Exception:
            return []

    def segment(self, name: str) -> list:
        alts = self.segment_all(name, 1)
        return alts[0] if alts else []

    def learn(self, morphemes: list) -> None:
        try:
            self._load()
            rows = []
            for m in morphemes or []:
                r = m if isinstance(m, dict) else {
                    "text": m.text, "kind": m.kind, "meaning": m.meaning, "origin": m.origin,
                    "themes": m.themes, "source": m.source}
                text = str(r.get("text", "")).lower()
                if not _AZ.fullmatch(text) or not 2 <= len(text) <= 8 or is_negative(text):
                    continue
                src = r.get("source", "learned")
                r = dict(r, text=text, brand=r.get("brand", 0.4), source=src if src != "curated" else "learned")
                with self._lock:
                    ok = self._add(r, r["source"])
                if ok:
                    rows.append(r)
            self.store.save_learned(rows)
        except Exception:
            pass

    def harvest(self, http=None, limit: int = 40) -> dict:
        """Learn affixes from Wiktionary categories. Never raises; returns a small report dict."""
        try:
            self._load()
            return net.harvest_affixes(http or self.http, self.s, self, limit)
        except Exception as e:
            return {"learned": 0, "checked": 0, "notes": [f"harvest failed: {type(e).__name__}"]}
