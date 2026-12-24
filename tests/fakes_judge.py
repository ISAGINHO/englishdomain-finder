"""Tiny fakes for judge tests: Lexicon, LLM, and a sqlite-backed db with the Database.conn() shape."""
import sqlite3
from contextlib import contextmanager


class FakeLexicon:
    def __init__(self, neighbors=None, negative=()):
        self._nb, self._neg = neighbors or {}, set(negative)

    def neighbors(self, word, themes=(), limit=50):
        return list(self._nb.get(word, []))[:limit]

    def segment(self, name):
        return []

    def is_negative(self, w):
        return w in self._neg


class FakeLLM:
    def __init__(self, reply="", available=True, raises=False):
        self.name, self.available, self.reply, self.raises, self.calls = "fake", available, reply, raises, 0

    def complete(self, prompt, system="", max_tokens=800, json_mode=False):
        self.calls += 1
        if self.raises:
            raise RuntimeError("boom")
        return self.reply


class FakeDb:
    def __init__(self, path=":memory:"):
        self._c = sqlite3.connect(path, check_same_thread=False)
        self._c.row_factory = sqlite3.Row

    @contextmanager
    def conn(self):
        try:
            yield self._c
            self._c.commit()
        except Exception:
            self._c.rollback()
            raise

# --- held-out names, written AFTER tuning on judge/golden.py (used as a sanity check only) ---
HOLDOUT_GOOD = """velanta orbexa tamiro quillon serano brivana lunetta nordis kestrel harmonia fabrica elvora ardent mirabel
clarion tessera vitalis novara palmera ostara luminet sagena cadero brightpath clearwave quietmind openfield
greenpeak softlight stillwater goldcrest deepcurrent amberly zenvio kalyra mondis trevia solvera ilumia
pavona dellix runeva""".split()
HOLDOUT_JUNK = """thirdweek firstclick newsletters yourcloudhosting freeemailsite installdrivers usedfurniture hatecrime
deathmarch sickleave painkillers warcrimes drugdealer fraudulentsite brokenlinks wastedtime hurtfulwords
sufferingbox getupdates sendinvoices myaccount nextpage""".split()
HOLDOUT_OTHER = """qxzvwk ptkgbd rrtthhm ngkpsz wkbdfp jjqqxx therapistsunited whoreview pissweb dimethylaniline
tetraethyl nitrocellulose polyvinylchloride""".split()
