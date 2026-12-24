"""Risk checks: unsafe stems (multi-language), hidden words, negative connotation, trademark lookalikes."""
from __future__ import annotations

import unicodedata

from .vocab import DeleteIndex, Vocab, edit1, load_json


def ascii_fold(w: str) -> str:
    """Lowercase and strip accents; keeps only a-z (other characters dropped)."""
    s = unicodedata.normalize("NFKD", w.lower()).encode("ascii", "ignore").decode()
    return "".join(ch for ch in s if "a" <= ch <= "z")


class Risk:
    """Loads the curated lists once and answers risk questions about a name."""

    def __init__(self, vocab: Vocab, lex=None) -> None:
        self.vocab = vocab
        self.lex = lex
        u = load_json("unsafe.json")
        self.strong = {ascii_fold(w) for v in u.get("strong", {}).values() for w in v}
        self.weak = {ascii_fold(w) for v in u.get("weak", {}).values() for w in v}
        self.strong.discard("")
        self.weak.discard("")
        self.innocent = sorted((ascii_fold(w) for w in u.get("innocent", [])), key=len, reverse=True)
        self.technical = tuple(load_json("technical.json").get("stems", []))
        self.negative = set(load_json("negative.json").get("words", []))
        self.positive = set(load_json("positive.json").get("words", []))
        brands = [b for b in load_json("brands.json").get("brands", []) if b.isalpha()]
        self.brands = set(brands)
        self.brand_idx = DeleteIndex([b for b in brands if len(b) >= 4])
        self.brand_sub = {b for b in brands if len(b) >= 5 and (len(b) >= 7 or vocab.freq(b) < 3.8)}
        self.extra = self.weak | {w for w in self.negative if len(w) >= 4}
        self._lens = sorted({len(s) for s in self.strong})

    # ---- unsafe -------------------------------------------------------------------------------
    def unsafe(self, name: str) -> list:
        """List of (flag, stem): 'offensive_substring' (strong stem inside) or 'hidden_word' (weak stem as a split)."""
        out = []
        scrub = name
        for w in self.innocent:
            if w in scrub:
                scrub = scrub.replace(w, "#" * len(w))
        n = len(scrub)
        found = set()
        for ln in self._lens:
            for i in range(0, n - ln + 1):
                sub = scrub[i:i + ln]
                if sub in self.strong:
                    found.add(sub)
        out += [("offensive_substring", s) for s in sorted(found)]
        if not out:
            common = self.vocab.freq(name) >= 3.0
            if name in self.weak and not common:
                out.append(("offensive_substring", name))
            elif not common:
                for w in sorted(self.weak):
                    if len(w) >= 3 and len(name) - len(w) >= 3 and (name.startswith(w) or name.endswith(w)):
                        return out + [("hidden_word", w)]
                for split in self.vocab.segment_all(name, limit=40, extra=self.weak):
                    hit = next((p for p in split if p in self.weak and len(split) > 1), None)
                    if hit:
                        out.append(("hidden_word", hit))
                        break
        return out

    # ---- negative connotation -------------------------------------------------------------------
    def _is_neg(self, w: str) -> bool:
        if w in self.negative:
            return True
        for suf in ("s", "es", "d", "ed", "ing", "ness", "y", "ly", "er", "ers", "ful", "ous"):
            if w.endswith(suf) and len(w) - len(suf) >= 3 and w[:-len(suf)] in self.negative:
                return True
        if self.lex is not None:
            try:
                f = getattr(self.lex, "is_negative", None)
                return bool(f(w)) if callable(f) else False
            except Exception:
                return False
        return False

    def negative_parts(self, name: str, pieces: list, parts: tuple = ()) -> list:
        """Negative words found among the best split, the generator's parts, or at the edge of an unsplittable name."""
        cands = list(pieces) + [ascii_fold(p) for p in parts if len(ascii_fold(p)) >= 3]
        if len(pieces) == 1 and self.vocab.freq(name) < 4.5:      # a compound word: look at its alternative splits
            for split in self.vocab.segment_all(name, limit=12):
                cands += [p for p in split if len(p) >= 4] if len(split) > 1 else []
        stems = [w for w in self.negative if len(w) >= 5]
        cands += [w for p in list(cands) for w in stems if len(p) > len(w) + 2 and p.startswith(w)]
        if not pieces:
            cands.append(name)
            for w in self.negative:
                if len(w) >= 5 and (name.startswith(w) or name.endswith(w)):
                    cands.append(w)
        seen, out = set(), []
        for w in cands:
            if w not in seen and self._is_neg(w):
                seen.add(w)
                out.append(w)
        return out

    # ---- trademark -----------------------------------------------------------------------------
    def trademark(self, name: str) -> tuple:
        """(brand, kind) of the first brand lookalike found, or ('', '')."""
        if name in self.brands and len(name) >= 3:
            return name, "is"
        if len(name) >= 4:
            for b in self.brand_idx.near(name):
                if b != name:
                    return b, "close"
        if len(name) >= 4:
            for i in range(len(name) - 1):
                sw = name[:i] + name[i + 1] + name[i] + name[i + 2:]
                if sw != name and sw in self.brands:
                    return sw, "close"
        n = len(name)
        for ln in range(5, n + 1):
            for i in range(0, n - ln + 1):
                if name[i:i + ln] in self.brand_sub:
                    return name[i:i + ln], "contains"
        return "", ""

    def technical_hit(self, name: str) -> str:
        """Chemical/technical stem found in a long name ('' if none)."""
        if len(name) < 7:
            return ""
        return next((t for t in self.technical if t in name), "")

    def avoid(self, name: str, avoid: tuple) -> list:
        return [a for a in (ascii_fold(x) for x in avoid or ()) if a and a in name]


__all__ = ["Risk", "ascii_fold", "edit1"]
