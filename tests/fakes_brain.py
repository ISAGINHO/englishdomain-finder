"""Tiny fakes for the Brain tests (no other subsystem's package is imported)."""
from __future__ import annotations

import string
import zlib

from englishdomain.contracts import AvailResult, Candidate, Judgement, Morpheme
from englishdomain.rdap import RdapUnavailable


def h(name: str) -> int:
    return zlib.crc32(name.encode()) % 1000


class FakeLexicon:
    """expand_batches: scripted lists of Morphemes handed out one per expand_theme call (the 'can expand' lexicon)."""

    def __init__(self, expand_batches=None, vocab=("neuro", "cogni", "data", "mind")):
        self.batches = list(expand_batches or [])
        self.vocab = set(vocab)
        self.generation = 0
        self.learned: list = []
        self.expand_calls = 0

    def morphemes(self, themes=(), kinds=(), origin=(), limit=0):
        return [Morpheme(w, "word", w, "english") for w in sorted(self.vocab)]

    def neighbors(self, word, themes=(), limit=50):
        return []

    def expand_theme(self, text, limit=60):
        self.expand_calls += 1
        return self.batches.pop(0) if self.batches else []

    def is_word(self, text):
        return text in self.vocab

    def freq(self, text):
        return 4.0 if text in self.vocab else 0.0

    def gloss(self, text):
        return ""

    def syllables(self, text):
        return [text]

    def segment(self, name):
        return [name] if name in self.vocab else []

    def learn(self, morphemes):
        self.learned.extend(morphemes)
        self.vocab |= {m.text for m in morphemes}
        self.generation += 1


class FakeGen:
    """Endless generator whose names all start with `lead` (so the fake world can score them by recipe)."""

    def __init__(self, gid, lead, family="blend", quota=None, world=None):
        self.id, self.family, self.lead, self.quota, self.world = gid, family, lead, quota, world

    def stream(self, ctx):
        b = ctx.brief
        while True:
            if self.quota is not None and self.world["produced"] >= self.quota(ctx.lexicon):
                return
            n = ctx.rng.randint(b.min_len, b.max_len)
            name = self.lead + "".join(ctx.rng.choice(string.ascii_lowercase) for _ in range(n - 1))
            if ctx.seen(name):
                continue
            if self.world is not None:
                self.world["produced"] += 1
            yield Candidate(name, self.id, self.family, (name[:2], name[2:]), f"{name} is a test name.",
                            tuple(b.themes))


class FakeJudge:
    def __init__(self):
        self.learned = None

    def judge(self, c, brief):
        s = 50 + h(c.name) % 50
        return Judgement(c.name, float(s), "accept" if s >= 70 else "maybe" if s >= 55 else "reject",
                         ["ok"], {"pronounceability": 80.0, "spelling": 90.0})

    def judge_many(self, cs, brief):
        return [self.judge(c, brief) for c in cs]

    def learn(self, liked, disliked):
        self.learned = (list(liked), list(disliked))


class FakeChecker:
    """Deterministic world: a name is available iff h(name) < rate(first letter) * 1000."""

    def __init__(self, rates=None, default=0.03, state_override=None, preflight_error=False):
        self.rates, self.default, self.override, self.pre_err = rates or {}, default, state_override, preflight_error
        self.checked: list[str] = []

    def truth(self, name: str) -> bool:
        return h(name) < self.rates.get(name[0], self.default) * 1000

    def preflight(self, tld):
        if self.pre_err:
            raise RdapUnavailable("fake RDAP is down")
        return "fake"

    def check_many(self, domains):
        out = []
        for d in domains:
            name = d.split(".")[0]
            self.checked.append(name)
            st = self.override or ("available" if self.truth(name) else "registered")
            out.append(AvailResult(d, st, "rdap", "fake", 404 if st == "available" else 200, "2026-01-01T00:00:00", "u"))
        return out


class FakeStore:
    def __init__(self):
        self.seen: dict = {}
        self.fb: list = []
        self.marks: list = []

    def unseen(self, names, tld):
        return [n for n in names if (n, tld) not in self.seen]

    def mark_seen(self, rows):
        for r in rows:
            self.seen[(r["name"], r["tld"])] = r
            self.marks.append(r)

    def add_feedback(self, domain, signal, note=""):
        self.fb.append({"domain": domain, "signal": signal, "note": note, "ts": ""})

    def feedback(self):
        return list(self.fb)
