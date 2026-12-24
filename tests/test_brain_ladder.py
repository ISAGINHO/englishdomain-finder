import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_brain_engine import make  # noqa: E402
from fakes_brain import FakeGen, FakeLexicon  # noqa: E402
from englishdomain.contracts import Brief, LLMError, Morpheme  # noqa: E402


def finite_world(lexicon, quota_base=500):
    world = {"produced": 0}
    q = lambda lex: quota_base * (1 + lex.generation)  # noqa: E731
    return [FakeGen("fin.a", "a", quota=q, world=world), FakeGen("fin.b", "b", quota=q, world=world)], world


B = Brief(text="calm science of the mind")


def episodes(seq):
    """Split ladder letters into escalation episodes (a new 'a' starts a new one after a recovery)."""
    out = []
    for x in seq:
        if x == "a" or not out:
            out.append([])
        out[-1].append(x)
    return out


def letters(events):
    return [m.group(1) for e in events if e["type"] == "note" for m in [re.match(r"Ladder \((\w)\)", e["msg"])] if m]


class LadderTests(unittest.TestCase):
    def test_expandable_lexicon_keeps_the_run_going_in_documented_order(self):
        lex = FakeLexicon(expand_batches=[[Morpheme("novo", "root", "new", "latin")]])
        gens, world = finite_world(lex)
        eng, db, chk, ev = make(target=10**6, gens=gens, lexicon=lex, rates={"a": 0.02, "b": 0.02}, brief=B)
        res = eng.run()
        self.assertEqual(res.stop_reason, "exhausted")
        seq = letters(ev)
        for ep in episodes(seq):
            self.assertEqual(ep, sorted(ep), seq)                # documented order inside every episode
        self.assertIn(["a", "b", "c"], [ep[:3] for ep in episodes(seq)])
        self.assertGreater(world["produced"], 500, "the run did not continue after the lexicon expanded")
        self.assertEqual(lex.generation, 1)
        self.assertIn("exhausted", res.stop_reason)
        self.assertTrue(res.counters["explanation"])
        self.assertTrue(any("pulled 1 extra roots" in e["msg"] for e in ev if e["type"] == "note"))
        self.assertEqual(len(chk.checked), len(set(chk.checked)))

    def test_exhausted_only_when_lexicon_has_nothing(self):
        lex = FakeLexicon()                                   # nothing to expand
        gens, world = finite_world(lex)
        eng, db, chk, ev = make(target=10**6, gens=gens, lexicon=lex, rates={"a": 0.02, "b": 0.02}, brief=B)
        res = eng.run()
        self.assertEqual(res.stop_reason, "exhausted")
        self.assertEqual(letters(ev)[-5:], ["a", "b", "c", "d", "e"])
        skipped = [e["msg"] for e in ev if e["type"] == "note" and e["msg"].startswith("Ladder (c)")]
        self.assertTrue(skipped and "skipped" in skipped[0])
        self.assertLessEqual(world["produced"], 500)
        self.assertIn("quality floor", res.counters["explanation"])
        self.assertEqual(eng.brief.quality_floor, 60.0)

    def test_theme_broadening_and_llm_step(self):
        class Llm:
            name, available = "fake", True

            def __init__(self):
                self.calls = 0

            def complete(self, prompt, system="", max_tokens=800, json_mode=False):
                self.calls += 1
                return '{"roots":[{"text":"novo","kind":"root","meaning":"new","origin":"latin"}]}'
        lex = FakeLexicon(vocab=("neuro", "novo", "new"))
        gens, world = finite_world(lex)
        llm = Llm()
        eng, db, chk, ev = make(target=10**6, gens=gens, lexicon=lex, llm=llm, brief=Brief(text="smart machines", themes=("ai_tech",)),
                                rates={"a": 0.02, "b": 0.02})
        res = eng.run()
        msgs = [e["msg"] for e in ev if e["type"] == "note"]
        self.assertTrue(any(m.startswith("Ladder (d)") and "science_math" in m for m in msgs))
        self.assertTrue(any(m.startswith("Ladder (e)") and "new roots" in m for m in msgs))
        self.assertGreaterEqual(llm.calls, 1)
        self.assertEqual(res.stop_reason, "exhausted")

    def test_failing_llm_degrades_to_a_skipped_step(self):
        class Bad:
            name, available = "bad", True

            def complete(self, *a, **k):
                raise LLMError("offline")
        lex = FakeLexicon()
        gens, _ = finite_world(lex)
        eng, db, chk, ev = make(target=10**6, gens=gens, lexicon=lex, llm=Bad(), rates={"a": 0.02, "b": 0.02})
        self.assertEqual(eng.run().stop_reason, "exhausted")
        self.assertTrue(any("LLM unavailable" in e["msg"] for e in ev if e["type"] == "note"))

    def test_low_yield_widens_but_never_stops_an_endless_stream(self):
        gens = [FakeGen("end.a", "a")]
        eng, db, chk, ev = make(target=10**6, gens=gens, rates={"a": 0.0}, max_checks=900, window_cost=60)
        res = eng.run()
        self.assertEqual(res.stop_reason, "request_budget")      # alive-but-poor never claims "exhausted"
        self.assertIn("a", letters(ev))
        self.assertIn("b", letters(ev))                           # length window 5-7 widened inside 4-9
        self.assertTrue(any("never lowered" in e["msg"] for e in ev if e["type"] == "note"))
        self.assertEqual(eng.brief.quality_floor, 60.0)


if __name__ == "__main__":
    unittest.main()
