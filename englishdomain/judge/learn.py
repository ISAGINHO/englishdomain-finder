"""Tiny pure-Python logistic model learning taste from likes/dislikes; bounded score adjustment."""
from __future__ import annotations

import json
import math
import time

FEATS = ("pronounceability", "spelling", "memorability", "brevity", "distinctiveness", "meaning", "brand_fit",
         "length", "vowel_ratio", "open_end", "xzvk", "is_word", "pieces")
PHRASES = {
    "pronounceability": ("easy-to-say names", "hard-to-say names"), "spelling": ("easy spellings", "tricky spellings"),
    "memorability": ("catchy rhythm", "plain rhythm"), "brevity": ("short names", "longer names"),
    "distinctiveness": ("distinctive names", "common-word names"), "meaning": ("names with clear meaning", "meaningless names"),
    "brand_fit": ("brand-like endings", "generic endings"), "length": ("longer names", "shorter names"),
    "vowel_ratio": ("vowel-rich names", "consonant-heavy names"), "open_end": ("endings on a vowel", "endings on a consonant"),
    "xzvk": ("sharp letters like x/z/v/k", "soft letters"), "is_word": ("real words", "invented words"),
    "pieces": ("compound names", "single-piece names"),
}
SCHEMA = ("CREATE TABLE IF NOT EXISTS judge_model (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL)")


def featurize(name: str, parts: dict, is_word: bool, n_pieces: int) -> list:
    """Feature vector (values roughly 0-1) from sub-scores and a few letter features."""
    n = max(1, len(name))
    v = [parts.get(k, 50.0) / 100.0 for k in FEATS[:7]]
    v += [min(n, 14) / 14.0, sum(c in "aeiou" for c in name) / n, 1.0 if name[-1:] in set("aeiouy") else 0.0,
          min(1.0, sum(c in name for c in "xzvk") / 2.0), 1.0 if is_word else 0.0, min(n_pieces, 3) / 3.0]
    return v


class Learner:
    """Holds labelled examples (name -> 1/0), fits weights, adjusts scores by at most +/- max_adjust."""

    def __init__(self, min_examples: int = 8, max_adjust: float = 10.0, db=None) -> None:
        self.min_examples, self.max_adjust, self.db = min_examples, max_adjust, db
        self.examples: dict = {}
        self.model: dict | None = None
        self._load()

    # -- persistence (best effort) --------------------------------------------------------------
    def _load(self) -> None:
        if self.db is None:
            return
        try:
            with self.db.conn() as c:
                c.execute(SCHEMA)
                rows = {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM judge_model")}
            self.examples = {k: int(v) for k, v in json.loads(rows.get("examples", "{}")).items()}
            self.model = json.loads(rows["weights"]) if "weights" in rows else None
        except Exception:
            self.examples, self.model = {}, None

    def _save(self) -> None:
        if self.db is None:
            return
        try:
            with self.db.conn() as c:
                c.execute(SCHEMA)
                for k, v in (("examples", self.examples), ("weights", self.model)):
                    c.execute("INSERT OR REPLACE INTO judge_model (key, value, updated) VALUES (?,?,?)",
                              (k, json.dumps(v), time.time()))
        except Exception:
            pass

    # -- fitting ---------------------------------------------------------------------------------
    def fit(self, labelled: dict, vectors: dict) -> bool:
        """Add examples (name -> 1 liked / 0 disliked) and refit. Returns True if the model is usable."""
        self.examples.update({n: int(l) for n, l in labelled.items() if n in vectors})
        data = [(vectors[n], l) for n, l in self.examples.items() if n in vectors]
        pos = sum(l for _, l in data)
        if len(data) < self.min_examples or pos < 2 or len(data) - pos < 2:
            self.model = None
            self._save()
            return False
        d = len(data[0][0])
        mean = [sum(x[i] for x, _ in data) / len(data) for i in range(d)]
        std = [math.sqrt(sum((x[i] - mean[i]) ** 2 for x, _ in data) / len(data)) or 1.0 for i in range(d)]
        z = [([(x[i] - mean[i]) / std[i] for i in range(d)], l) for x, l in data]
        wp, wn = len(data) / (2.0 * pos), len(data) / (2.0 * (len(data) - pos))
        w, b = [0.0] * d, 0.0
        for _ in range(300):
            gw, gb = [0.0] * d, 0.0
            for x, l in z:
                p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, b + sum(wi * xi for wi, xi in zip(w, x))))))
                e = (p - l) * (wp if l else wn)
                gb += e
                for i in range(d):
                    gw[i] += e * x[i]
            for i in range(d):
                w[i] -= 0.3 * (gw[i] / len(z) + 0.05 * w[i])
            b -= 0.3 * gb / len(z)
        self.model = {"w": w, "b": b, "mean": mean, "std": std, "n": len(data), "pos": pos}
        self._save()
        return True

    @property
    def ready(self) -> bool:
        return self.model is not None

    def adjust(self, vec: list) -> float:
        """Score adjustment in [-max_adjust, +max_adjust]; 0 when not enough feedback yet."""
        m = self.model
        if not m or len(vec) != len(m["w"]):
            return 0.0
        s = m["b"] + sum(wi * (xi - mu) / sd for wi, xi, mu, sd in zip(m["w"], vec, m["mean"], m["std"]))
        p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, s))))
        return self.max_adjust * (2.0 * p - 1.0)

    def explain(self) -> str:
        m = self.model
        if not m:
            n = len(self.examples)
            return ("Not enough feedback yet (%d example%s; need %d with at least 2 likes and 2 dislikes)."
                    % (n, "" if n == 1 else "s", self.min_examples))
        top = sorted(range(len(FEATS)), key=lambda i: -abs(m["w"][i]))[:3]
        bits = [PHRASES[FEATS[i]][0 if m["w"][i] > 0 else 1] for i in top if abs(m["w"][i]) > 0.05]
        if not bits:
            return "Learned from %d examples, but no clear preference stands out yet." % m["n"]
        return "From %d examples you seem to prefer %s (adjustment limited to +/-%g points)." % (
            m["n"], ", ".join(bits), self.max_adjust)
