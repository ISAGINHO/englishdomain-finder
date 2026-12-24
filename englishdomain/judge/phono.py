"""Letter trigram phonotactic model + pronounceability penalties. Pure Python, trained from wordfreq."""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import threading

from .settings import JudgeSettings
from .vocab import get_vocab

MODEL_VERSION = 4
SMOOTH = 40.0
VOW = set("aeiou")
_ONSETS = set("bl br ch cl cr dr dw fl fr gl gr kl kn kr ph pl pr ps qu sc sh sk sl sm sn sp sq st sw th tr tw wh wr "
              "str spr spl scr shr thr sch squ phr chr phl zh gh gn mn pn pt ts".split())
_SPLIT_V = ("ia", "io", "iu", "eo", "ua", "uo")
_BAD_END = set("qjv")
_LOCK = threading.Lock()
_MODELS: dict = {}
_CMU = {"mod": None, "tried": False}


def _cmu():
    """Optional `pronouncing` package (CMU dict); None if missing."""
    if not _CMU["tried"]:
        _CMU["tried"] = True
        try:
            import pronouncing  # type: ignore
            _CMU["mod"] = pronouncing
        except Exception:
            _CMU["mod"] = None
    return _CMU["mod"]


def syllable_count(name: str, use_cmu: bool = True) -> int:
    """Syllables of a lowercase a-z name (CMU dict if available and the word is known, else heuristic)."""
    if not name:
        return 0
    if use_cmu:
        mod = _cmu()
        if mod is not None:
            try:
                ph = mod.phones_for_word(name)
                if ph:
                    return mod.syllable_count(ph[0])
            except Exception:
                pass
    groups = re.findall(r"[aeiouy]+", name)
    n = sum(1 + sum(g.count(s) for s in _SPLIT_V if "qu" + s[1:] not in name) for g in groups)
    if name.endswith("e") and not name.endswith(("le", "ee", "ye")) and n > 1:
        n -= 1
    if name.endswith("es") and len(name) > 3 and name[-3] not in "sxzc" and n > 1:
        n -= 1
    return max(1, n)


def syllable_split(name: str) -> list:
    """Rough syllable strings (vowel-group based) for rhythm / rhyme checks."""
    parts = re.findall(r"[^aeiouy]*[aeiouy]+(?:[^aeiouy]+$)?|[^aeiouy]+$", name)
    return parts or [name]


def _pad(w: str) -> str:
    return "^^" + w + "$"


def _train(zipf: dict) -> dict:
    tri: dict = {}
    bi: dict = {}
    uni: dict = {}
    for w, z in zipf.items():
        if not (3 <= len(w) <= 14):
            continue
        wt = max(0.2, z - 2.0)
        s = _pad(w)
        for i in range(2, len(s)):
            c = s[i]
            uni[c] = uni.get(c, 0.0) + wt
            k2 = s[i - 1] + c
            bi[k2] = bi.get(k2, 0.0) + wt
            k3 = s[i - 2:i + 1]
            tri[k3] = tri.get(k3, 0.0) + wt
    return {"tri": tri, "bi": bi, "uni": uni}


class PhonoModel:
    """Per-letter log-probability under an interpolated trigram model, calibrated on real words."""

    def __init__(self, tables: dict, anchors: list) -> None:
        self.tri, self.bi, self.uni = tables["tri"], tables["bi"], tables["uni"]
        self.utot = sum(self.uni.values()) or 1.0
        self.ctx2: dict = {}
        for k, v in self.tri.items():
            self.ctx2[k[:2]] = self.ctx2.get(k[:2], 0.0) + v
        self.ctx1: dict = {}
        for k, v in self.bi.items():
            self.ctx1[k[0]] = self.ctx1.get(k[0], 0.0) + v
        self.anchors = anchors      # [(logprob, score)] ascending in logprob

    def logp(self, name: str) -> float:
        """Mean natural-log probability per letter (including the end marker)."""
        s = _pad(name)
        tot = 0.0
        for i in range(2, len(s)):
            c = s[i]
            p1 = (self.uni.get(c, 0.0) + 0.5) / (self.utot + 13.0)
            c1 = self.ctx1.get(s[i - 1], 0.0)
            p2 = (self.bi.get(s[i - 1] + c, 0.0) + 0.3 * p1 * 5) / (c1 + 1.5)
            c2 = self.ctx2.get(s[i - 2:i], 0.0)
            p3 = (self.tri.get(s[i - 2:i + 1], 0.0) + SMOOTH * p2) / (c2 + SMOOTH)
            tot += math.log(max(p3, 1e-9))
        return tot / (len(s) - 2)

    def base_score(self, name: str) -> float:
        lp = self.logp(name)
        xs = [a for a, _ in self.anchors]
        i = bisect.bisect_left(xs, lp)
        if i <= 0:
            lo = self.anchors[0]
            return max(0.0, lo[1] - (lo[0] - lp) * 14.0)
        if i >= len(xs):
            return float(self.anchors[-1][1])
        (x0, y0), (x1, y1) = self.anchors[i - 1], self.anchors[i]
        return y0 + (y1 - y0) * (lp - x0) / ((x1 - x0) or 1.0)


def _penalties(name: str) -> list:
    """List of (points, human reason) penalties for clearly awkward letter patterns."""
    out = []
    c_runs = [m.group() for m in re.finditer(r"[^aeiouy]+", name)]
    longest = max((len(r) for r in c_runs), default=0)
    if longest >= 4 and not any(r in ("ngth", "ngths", "ntsh", "rtch", "tchr", "ghth") for r in c_runs):
        out.append((14.0 * (longest - 3), "has a run of %d consonants" % longest))
    v_runs = [m.group() for m in re.finditer(r"[aeiou]+", name)]
    if any(len(r) >= 3 and r not in ("eau", "iou", "ieu") for r in v_runs):
        out.append((12.0, "has three vowels in a row"))
    if not re.search(r"[aeiouy]", name):
        out.append((60.0, "has no vowel"))
    m = re.match(r"[^aeiou]+", name)
    if m and len(m.group()) >= 2 and m.group() not in _ONSETS and not (name[0] == "y" and len(m.group()) == 1):
        out.append((20.0, "starts with the unusual cluster '%s'" % m.group()))
    if name[-1] in _BAD_END or name.endswith(("hk", "bk", "gk", "dk", "tk", "pk", "fk", "wk")):
        out.append((10.0, "ends on a hard letter"))
    if re.search(r"(.)\1\1", name):
        out.append((20.0, "repeats one letter three times"))
    if re.search(r"q(?!u)", name):
        out.append((15.0, "has a 'q' without 'u'"))
    return out


_CACHE_FIELDS = ("tri", "bi", "uni", "anchors", "ver")


def _calibrate(model_tables: dict, zipf: dict) -> list:
    tmp = PhonoModel(model_tables, [(0.0, 0.0), (1.0, 1.0)])
    words = [w for w, _ in sorted(zipf.items(), key=lambda kv: -kv[1]) if 4 <= len(w) <= 10][:6000]
    lps = sorted(tmp.logp(w) for w in words[::2])
    if not lps:
        return [(-4.0, 20.0), (-2.0, 90.0)]

    def q(p: float) -> float:
        return lps[min(len(lps) - 1, int(p * len(lps)))]

    pts = [(0.002, 30.0), (0.01, 48.0), (0.05, 64.0), (0.15, 74.0), (0.35, 84.0), (0.6, 91.0), (0.9, 97.0)]
    anchors, last = [], -1e9
    for p, sc in pts:
        x = q(p)
        if x <= last:
            x = last + 1e-4
        anchors.append((x, sc))
        last = x
    return anchors


def get_model(st: JudgeSettings | None = None) -> PhonoModel:
    """Load the model from the disk cache, or train it once (about 1 s) and cache it."""
    st = st or JudgeSettings()
    key = (st.vocab_size, st.cache_dir)
    with _LOCK:
        if key in _MODELS:
            return _MODELS[key]
        path = os.path.join(st.cache_dir, "phono_v%d_%d.json" % (MODEL_VERSION, st.vocab_size))
        data = None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("ver") != MODEL_VERSION or not all(k in data for k in _CACHE_FIELDS):
                data = None
        except (OSError, ValueError):
            data = None
        if data is None:
            zipf = get_vocab(st).zipf
            tables = _train(zipf)
            data = dict(tables, anchors=_calibrate(tables, zipf), ver=MODEL_VERSION)
            try:
                os.makedirs(st.cache_dir, exist_ok=True)
                tmp = path + ".%d.tmp" % os.getpid()
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, path)
            except OSError:
                pass            # cache is optional
        model = PhonoModel(data, [tuple(a) for a in data["anchors"]])
        _MODELS[key] = model
        return model


def pronounceability(model: PhonoModel, name: str) -> tuple:
    """(score 0-100, list of human reasons) for how easy `name` is to say at first sight."""
    if not name:
        return 0.0, ["empty name"]
    score = model.base_score(name)
    pens = _penalties(name)
    for pts, _ in pens:
        score -= pts
    return max(0.0, min(100.0, score)), [r for _, r in pens]
