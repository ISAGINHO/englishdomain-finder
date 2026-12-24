"""The Judge: combines sub-scores, hard rejects, trademark risk, learned adjustment and optional LLM veto."""
from __future__ import annotations

import re

from ..contracts import Brief, Candidate, Judgement
from . import llm_review, meaning as meaning_mod, parts as P
from .learn import Learner, featurize
from .phono import get_model
from .risk import Risk, ascii_fold
from .settings import JudgeSettings
from .vocab import get_vocab, load_json

HARD = ("offensive_substring", "hidden_word", "negative_part", "unpronounceable", "avoid_hit", "phrase_junk",
        "invalid", "too_long", "technical_term")


class JudgeImpl:
    """Implements contracts.Judge. Deterministic; never raises from its public methods."""

    def __init__(self, st: JudgeSettings, lexicon=None, llm=None, db=None) -> None:
        self.st, self.lex, self.llm, self.db = st, lexicon, llm, db
        self.vocab = get_vocab(st)
        self.model = get_model(st)
        self.risk = Risk(self.vocab, lexicon)
        w = load_json("weights.json")
        self.weights = {k: float(v) for k, v in w.items() if not k.startswith("_")}
        self.learner = Learner(st.learn_min_examples, st.learn_max_adjust, db)
        self._facts: dict = {}
        self._vader = None
        if st.use_vader:
            try:
                from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore
                self._vader = SentimentIntensityAnalyzer()
            except Exception:
                self._vader = None

    # ---- name-level facts (independent of the brief); cached ----------------------------------
    def _name_facts(self, name: str) -> dict:
        f = self._facts.get(name)
        if f is not None:
            return f
        pieces = self.vocab.segment(name)
        if not pieces and self.lex is not None:
            try:
                pieces = [p for p in (self.lex.segment(name) or []) if isinstance(p, str)]
            except Exception:
                pieces = []
        if not pieces and name[:2] == "my" and len(name) >= 6 and self.vocab.freq(name[2:]) >= 3.8:
            pieces = ["my", name[2:]]
        freq = self.vocab.freq(name)
        pron, pron_why = P.pronounce(self.model, name, pieces, self.vocab)
        f = {"pieces": pieces, "freq": freq, "pron": (pron, pron_why), "spell": P.spell(name, freq, pieces),
             "memo": P.memorable(name, self.st.use_cmu), "distinct": P.distinct(name, self.vocab),
             "unsafe": self.risk.unsafe(name), "tm": self.risk.trademark(name)}
        if len(self._facts) > 100000:
            self._facts.clear()
        self._facts[name] = f
        return f

    def _vader_negative(self, words: list) -> list:
        if self._vader is None:
            return []
        out = []
        for w in words:
            try:
                if len(w) >= 4 and self._vader.polarity_scores(w)["compound"] <= -0.5:
                    out.append(w)
            except Exception:
                pass
        return out

    # ---- single judgement ------------------------------------------------------------------------
    def judge(self, c: Candidate, brief: Brief) -> Judgement:
        try:
            return self._judge(c, brief)
        except Exception:      # contract: never raise on odd input
            return Judgement(name=str(getattr(c, "name", "")), score=0.0, verdict="reject",
                             reasons=["This name could not be evaluated."], flags=["invalid"])

    def _judge(self, c: Candidate, brief: Brief) -> Judgement:
        raw = str(c.name or "")
        name = ascii_fold(raw)
        allow_digits = bool(c.meta.get("allow_digits")) if isinstance(c.meta, dict) else False
        if allow_digits:
            name = re.sub(r"[^a-z0-9]", "", raw.lower())
        if len(name) < 2 or name != raw.lower().strip():
            return Judgement(raw, 0.0, "reject", ["Empty or invalid name: only plain letters a-z are allowed."], {}, ["invalid"])
        if len(name) > self.st.max_name_len:
            return Judgement(raw, 0.0, "reject", ["Far too long for a domain name."], {}, ["too_long"])
        f = self._name_facts(name)
        pieces = f["pieces"]
        parts_in = tuple(ascii_fold(p) for p in (c.parts or ()))
        flags: list = []
        bad: list = []        # hard-reject reasons
        for kind, stem in f["unsafe"]:
            flags.append(kind)
            bad.append("Contains '%s', which is offensive or embarrassing in some language." % stem
                       if kind == "offensive_substring" else
                       "Hides the unfortunate word '%s' when read in another split." % stem)
        neg = self.risk.negative_parts(name, pieces, parts_in)
        neg += [w for w in self._vader_negative(list(pieces)) if w not in neg]
        if neg:
            flags.append("negative_part")
            bad.append("'%s' reads as negative." % neg[0])
        tech = self.risk.technical_hit(name)
        if tech:
            flags.append("technical_term")
            bad.append("Reads like a chemical or technical term ('%s'), not a brand." % tech)
        hit = self.risk.avoid(name, brief.avoid)
        if hit:
            flags.append("avoid_hit")
            bad.append("Contains '%s', which you asked to avoid." % hit[0])
        pron, pron_why = f["pron"]
        if pron < 25 and f["freq"] < 3.0:
            flags.append("unpronounceable")
            bad.append("Unpronounceable: %s." % (pron_why[0] if pron_why else "odd letter sequence"))
        mean, mean_why, mflags = meaning_mod.meaning(name, pieces, parts_in, brief, self.vocab, self.risk, self.lex)
        for fl in mflags:
            if fl not in flags:
                flags.append(fl)
                bad.append(mean_why[-1])
        sub = {"pronounceability": pron, "spelling": f["spell"][0], "memorability": f["memo"][0],
               "brevity": P.brevity(name, brief)[0], "distinctiveness": f["distinct"][0], "meaning": mean,
               "brand_fit": P.brand_fit(name, brief, self.vocab)[0]}
        score = sum(self.weights.get(k, 0.0) * v for k, v in sub.items())
        vec = featurize(name, sub, f["freq"] >= 3.0, len(pieces))
        adj = self.learner.adjust(vec)
        reasons: list = []
        brand, kind = f["tm"]
        if brand:
            flags.append("trademark_like")
            score = min(score, 55.0)
            reasons.append("Heuristic warning (not legal advice): %s the known brand '%s'." % (
                {"is": "is", "close": "is nearly identical to", "contains": "contains"}[kind], brand))
        if "awkward" not in flags and pron < 50 and "unpronounceable" not in flags:
            flags.append("awkward")
        if not bad:
            score = max(0.0, min(100.0, score + adj))
            if brand:
                score = min(score, 55.0)
        hard = [x for x in flags if x in HARD]
        if hard:
            score = min(score, 39.0)
        floor = float(brief.quality_floor)
        verdict = "reject" if hard else ("accept" if score >= floor else "maybe" if score >= floor - 10 else "reject")
        reasons = bad + reasons
        for src in (f["pron"][1], f["memo"][1][:1], mean_why[:1], P.brevity(name, brief)[1], f["spell"][1],
                    f["distinct"][1]):
            for r in src:
                if r and r not in reasons:
                    reasons.append(r)
        if len(reasons) < 2:
            reasons.append("Overall score %.0f out of 100." % score)
        return Judgement(name=name, score=round(score, 1), verdict=verdict, reasons=reasons[:5],
                         parts={k: round(v, 1) for k, v in sub.items()}, flags=flags)

    # ---- batch + optional LLM ----------------------------------------------------------------------
    def judge_many(self, cs: list, brief: Brief, use_llm: bool = False) -> list:
        out = [self.judge(c, brief) for c in cs]
        if use_llm and self.llm is not None and getattr(self.llm, "available", False):
            self._apply_llm(out, brief)
        return out

    def _apply_llm(self, js: list, brief: Brief) -> None:
        names = [j.name for j in js if j.verdict != "reject"]
        res: dict = {}
        for i in range(0, len(names), 30):
            res.update(llm_review.review(names[i:i + 30], brief, self.llm, self.db))
        for j in js:
            r = res.get(j.name)
            if not r:
                continue
            if not r["ok"]:
                j.flags.append("llm_veto")
                j.verdict, j.score = "reject", min(j.score, 39.0)
                msg = ("AI second opinion: " + r["note"]) if r["note"] else "AI second opinion vetoed this name."
                j.reasons = ([msg] + j.reasons)[:5]
            elif r["note"]:
                j.reasons = (j.reasons[:4] + ["AI second opinion: " + r["note"]]) if len(j.reasons) >= 5 \
                    else j.reasons + ["AI second opinion: " + r["note"]]

    # ---- learning ------------------------------------------------------------------------------------
    def learn(self, liked: list, disliked: list) -> None:
        try:
            brief = Brief()
            lab, vecs = {}, {}
            for names, label in ((liked or [], 1), (disliked or [], 0)):
                for n in names:
                    n = ascii_fold(str(n).split(".")[0])
                    if len(n) < 2 or len(n) > self.st.max_name_len:
                        continue
                    j = self.judge(Candidate(name=n, recipe="feedback", family="legacy"), brief)
                    f = self._name_facts(n)
                    vecs[n] = featurize(n, j.parts, f["freq"] >= 3.0, len(f["pieces"]))
                    lab[n] = label
            self.learner.fit(lab, vecs)
        except Exception:
            pass

    def explain_learning(self) -> str:
        return self.learner.explain()
