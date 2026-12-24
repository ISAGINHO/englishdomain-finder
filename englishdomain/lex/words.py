"""Offline word knowledge: frequency, is_word, syllables, WordNet gloss. Every optional dep has a fallback."""
from __future__ import annotations

import re
import threading
from functools import lru_cache

from wordfreq import zipf_frequency

_AZ = re.compile(r"[a-z]+")
_VOWELS = "aeiouy"
_DIGRAPHS = ("th", "ch", "sh", "ph", "gh", "wh", "ck", "ng", "qu")


@lru_cache(maxsize=50000)
def zipf(text: str) -> float:
    if not text or not _AZ.fullmatch(text):
        return 0.0
    try:
        return float(zipf_frequency(text, "en"))
    except Exception:
        return 0.0


def vowel_split(word: str) -> list:
    """Vowel-group syllable splitter used when pyphen is missing (V-CV, VC-CV, silent final e)."""
    w = word.lower()
    if not _AZ.fullmatch(w):
        return [w] if w else []
    groups = [(m.start(), m.end()) for m in re.finditer(r"[aeiouy]+", w)]
    if len(groups) > 1 and w.endswith("e") and groups[-1] == (len(w) - 1, len(w)) \
            and not (len(w) > 2 and w[-2] == "l" and w[-3] not in _VOWELS):
        groups.pop()
    if len(groups) <= 1:
        return [w]
    cuts = []
    for (s1, e1), (s2, e2) in zip(groups, groups[1:]):
        cluster = w[e1:s2]
        if len(cluster) <= 1:
            cut = e1 if not cluster else s2 - 1 + 0
            cut = s2 - len(cluster)            # single consonant goes with next syllable
        else:
            first = 1
            if cluster[:2] in _DIGRAPHS:
                first = 0
            cut = e1 + first if cluster[:2] not in _DIGRAPHS else e1
            if cluster[-2:] in ("bl", "br", "cl", "cr", "dr", "fl", "fr", "gl", "gr", "pl", "pr", "tr") and len(cluster) == 2:
                cut = e1
        cuts.append(max(e1 - 0, min(cut, s2)))
    parts, prev = [], 0
    for c in cuts:
        parts.append(w[prev:c]); prev = c
    parts.append(w[prev:])
    return [p for p in parts if p]


class Words:
    """Thread-safe wrapper over wordfreq / pyphen / pronouncing / nltk-WordNet."""

    def __init__(self, use_wordnet: bool = True, wordnet_download: bool = False, min_word_freq: float = 2.0):
        self.min_word_freq = min_word_freq
        self._lock = threading.RLock()
        self._pyphen = False        # False = not tried, None = unavailable
        self._pron = False
        self._wn = False if use_wordnet else None
        self._wn_download = wordnet_download

    # -- optional backends (lazy; tests patch these) -------------------------------------------------
    def _get_pyphen(self):
        with self._lock:
            if self._pyphen is False:
                try:
                    import pyphen
                    self._pyphen = pyphen.Pyphen(lang="en_US")
                except Exception:
                    self._pyphen = None
            return self._pyphen

    def _get_pron(self):
        with self._lock:
            if self._pron is False:
                try:
                    import pronouncing
                    pronouncing.phones_for_word("test")
                    self._pron = pronouncing
                except Exception:
                    self._pron = None
            return self._pron

    def _get_wn(self):
        with self._lock:
            if self._wn is False:
                self._wn = None
                try:
                    from nltk.corpus import wordnet
                    try:
                        wordnet.synsets("dog")
                    except LookupError:
                        if not self._wn_download:
                            raise
                        import nltk
                        nltk.download("wordnet", quiet=True)
                        wordnet.synsets("dog")
                    self._wn = wordnet
                except Exception:
                    self._wn = None
            return self._wn

    # -- public --------------------------------------------------------------------------------------
    def freq(self, text: str) -> float:
        return zipf((text or "").lower().strip())

    def is_word(self, text: str) -> bool:
        t = (text or "").lower().strip()
        if not _AZ.fullmatch(t):
            return False
        z = zipf(t)
        return z >= (3.5 if len(t) <= 2 else self.min_word_freq)

    def syllables(self, text: str) -> list:
        t = (text or "").lower().strip()
        if not _AZ.fullmatch(t):
            return [t] if t else []
        cands = []
        py = self._get_pyphen()
        if py is not None:
            try:
                parts = py.inserted(t).split("-")
                if "".join(parts) == t:
                    cands.append(parts)
            except Exception:
                pass
        cands.append(vowel_split(t))
        pr = self._get_pron()
        if pr is not None:
            try:
                ph = pr.phones_for_word(t)
                if ph:
                    n = pr.syllable_count(ph[0])
                    for c in cands:
                        if len(c) == n:
                            return c
            except Exception:
                pass
        return cands[0]

    def wn_lookup(self, word: str) -> list:
        wn = self._get_wn()
        if wn is None:
            return []
        try:
            return list(wn.synsets(word))
        except Exception:
            return []

    def wn_gloss(self, word: str) -> str:
        syn = self.wn_lookup(word)
        if not syn:
            return ""
        try:
            d = (syn[0].definition() or "").strip()
            return d.split(";")[0][:90]
        except Exception:
            return ""

    def wn_related(self, word: str) -> list:
        """Synonym + hypernym lemma names (single a-z words), best first."""
        out: list = []
        for s in self.wn_lookup(word)[:4]:
            try:
                names = list(s.lemmas())
                for h in list(s.hypernyms())[:2]:
                    names += list(h.lemmas())
                for lem in names:
                    n = lem.name().lower()
                    if _AZ.fullmatch(n) and n != word and n not in out:
                        out.append(n)
            except Exception:
                continue
        return out
