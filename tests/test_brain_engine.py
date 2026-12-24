import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes_brain import FakeChecker, FakeGen, FakeJudge, FakeLexicon, FakeStore  # noqa: E402
from englishdomain.brain import SmartEngine  # noqa: E402
from englishdomain.brain.settings import BrainSettings  # noqa: E402
from englishdomain.brain.state import BrainDB, DbStore  # noqa: E402
from englishdomain.config import Config  # noqa: E402
from englishdomain.contracts import Brief, LLMError  # noqa: E402
from englishdomain.db import Database  # noqa: E402


def make(target=20, rates=None, default=0.03, gens=None, lexicon=None, store=None, llm=None, db=None,
         checker=None, brief=None, seed=1, judge=None, **settings):
    db = db or Database(os.path.join(tempfile.mkdtemp(), "t.db"))
    cfg = Config(target=target, seed=seed)
    checker = checker or FakeChecker(rates, default)
    events: list = []
    kw = dict(max_checks=6000)
    kw.update(settings)
    eng = SmartEngine(cfg, db, brief or Brief(tld="si"), events.append, llm,
                      lexicon=lexicon or FakeLexicon(), mux_factory=lambda b: gens or [FakeGen("g.one", "q")],
                      judge=judge or FakeJudge(), checker=checker, store=store or FakeStore(), settings=BrainSettings(**kw))
    return eng, db, checker, events


class FunnelTests(unittest.TestCase):
    def test_three_percent_world_reaches_target(self):
        eng, db, chk, ev = make(target=20, default=0.03)
        res = eng.run()
        self.assertEqual(res.stop_reason, "target_reached")
        self.assertGreaterEqual(len(res.rows), 20)
        self.assertLess(len(chk.checked), 6000)
        self.assertEqual(len(chk.checked), len(set(chk.checked)), "a name was checked twice")
        for r in res.rows:                                # every persisted row is genuinely available
            self.assertTrue(chk.truth(r["word"]))
        self.assertEqual(len({r["domain"] for r in res.rows}), len(res.rows))
        self.assertEqual(ev[-1], {"type": "done", "found": len(res.rows), "msg": "target_reached"})
        kinds = {e["type"] for e in ev}
        self.assertTrue({"status", "funnel", "found", "arm"} <= kinds)
        f = [e for e in ev if e["type"] == "funnel"][-1]
        self.assertEqual(set(f) - {"type"}, {"generated", "judged", "judge_pass", "dns_checked", "rdap_checked",
                                              "available", "shown"})
        self.assertTrue(all(r["name_kind"] for r in res.rows))           # save_meta wrote the family

    def test_every_touched_name_is_marked_seen_once(self):
        store = FakeStore()
        eng, db, chk, _ = make(target=5, store=store)
        eng.run()
        names = [r["name"] for r in store.marks]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(set(chk.checked) <= set(names))

    def test_quality_floor_is_never_lowered(self):
        eng, db, chk, _ = make(target=10**6, default=0.0, max_checks=300, window_cost=60)
        eng.brief.quality_floor = 80.0
        res = eng.run()
        self.assertEqual(res.stop_reason, "request_budget")
        self.assertEqual(eng.brief.quality_floor, 80.0)
        j = FakeJudge()
        self.assertTrue(all(j.judge_many([type("C", (), {"name": n})()], None)[0].score >= 80 for n in chk.checked))

    def test_unverified_is_never_available(self):
        eng, db, chk, _ = make(target=5, checker=FakeChecker(state_override="unverified"), max_failures=3)
        res = eng.run()
        self.assertEqual(res.stop_reason, "source_failure")
        self.assertEqual(res.rows, [])

    def test_preflight_failure(self):
        eng, db, chk, _ = make(checker=FakeChecker(preflight_error=True))
        self.assertEqual(eng.run().stop_reason, "rdap_unavailable")
        self.assertEqual(chk.checked, [])

    def test_avoid_and_length_filters(self):
        b = Brief(tld="si", min_len=6, max_len=6, avoid=("qa",))
        eng, db, chk, _ = make(target=5, brief=b)
        eng.run()
        self.assertTrue(all(len(n) == 6 and "qa" not in n for n in chk.checked))

    def test_llm_null_and_failing_both_complete(self):
        class Bad:
            name, available = "bad", True

            def complete(self, *a, **k):
                raise LLMError("down")
        for llm in (None, Bad()):
            eng, db, chk, ev = make(target=5, llm=llm)
            self.assertEqual(eng.run().stop_reason, "target_reached")

    def test_missing_modules_raise_clear_error(self):
        import importlib.util
        if importlib.util.find_spec("englishdomain.lex"):
            self.skipTest("module lex is installed")
        eng = SmartEngine(Config(), Database(os.path.join(tempfile.mkdtemp(), "t.db")), Brief())
        with self.assertRaises(RuntimeError) as cm:
            eng.run()
        self.assertIn("not installed", str(cm.exception))

    def test_feedback_reaches_judge_and_priors(self):
        store = FakeStore()
        eng, db, chk, _ = make(target=3, store=store)
        BrainDB(db).record_found("liked.si", "g.one", "blend", "", 80, 1)
        store.add_feedback("liked.si", "like")
        store.add_feedback("bad.si", "dislike")
        eng.run()
        self.assertEqual(eng.judge.learned, (["liked"], ["bad"]))
        self.assertIn(("g.one", ""), eng.bandit.priors)
        self.assertLessEqual(eng.bandit.priors[("g.one", "")][0], 3.0)

    def test_arm_table_and_persistence(self):
        eng, db, chk, _ = make(target=5)
        eng.run()
        t = eng.arm_table()
        self.assertTrue(t and {"recipe", "pulls", "yield", "state"} <= set(t[0]))
        self.assertTrue(BrainDB(db).load_arms("si"))


class ResumeTests(unittest.TestCase):
    def test_stop_then_resume_never_rechecks(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "t.db"))
        store, chk = DbStore(db), FakeChecker(default=0.2)
        eng1, _, _, _ = make(target=10**6, db=db, store=store, checker=chk)
        n = {"i": 0}

        def stopper(ev):
            if ev["type"] == "funnel":
                n["i"] += 1
                if n["i"] == 3:
                    eng1.stop()
        eng1.progress = stopper
        r1 = eng1.run()
        self.assertEqual(r1.stop_reason, "user_stop")
        self.assertTrue(BrainDB(db).get_state(eng1._state_key))
        first = len(chk.checked)
        eng2, _, _, ev2 = make(target=5, db=db, store=DbStore(db), checker=chk)
        r2 = eng2.run()
        self.assertEqual(r2.stop_reason, "target_reached")
        self.assertGreater(len(chk.checked), first)
        self.assertEqual(len(chk.checked), len(set(chk.checked)), "resume re-checked a seen name")
        self.assertTrue(any("Resumed" in e.get("msg", "") for e in ev2 if e["type"] == "note"))
        self.assertEqual(len(db.displayed()), len(r1.rows) + len(r2.rows))

    def test_crash_is_recorded_and_resumable(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "t.db"))
        class BadJudge(FakeJudge):
            def judge_many(self, cs, brief):
                raise ValueError("judge crashed")   # an unexpected error inside the funnel is a BatchFailure
        eng, _, chk, _ = make(target=10**6, db=db, store=DbStore(db), judge=BadJudge(), max_failures=2)
        self.assertEqual(eng.run().stop_reason, "source_failure")

        class Boom(FakeChecker):
            def check_many(self, d):
                raise KeyboardInterrupt
        eng2, _, _, _ = make(target=5, db=db, store=DbStore(db), checker=Boom())
        with self.assertRaises(KeyboardInterrupt):
            eng2.run()
        self.assertEqual(db.runs()[0]["stop_reason"], "interrupted")


if __name__ == "__main__":
    unittest.main()


class AdaptTests(unittest.TestCase):
    def test_batch_sizes_adapt_to_check_speed(self):
        eng, *_ = make(target=1)
        eng.run()
        f = eng.funnel
        f.sec_per_check, f.pass_rate = 0.0001, 0.5
        fast_gen, fast_chk = f.sizes()
        f.sec_per_check = 2.0
        slow_gen, slow_chk = f.sizes()
        self.assertEqual(fast_chk, eng.settings.check_max)
        self.assertEqual(slow_chk, eng.settings.check_min)
        self.assertLessEqual(slow_gen, fast_gen)

    def test_time_limit_only_when_set(self):
        eng, db, chk, _ = make(target=10**6, default=0.0, max_seconds=0.2, max_checks=0)
        self.assertEqual(eng.run().stop_reason, "time_limit")

    def test_judged_but_unchecked_names_are_kept_and_resumed(self):
        db = Database(os.path.join(tempfile.mkdtemp(), "t.db"))
        chk = FakeChecker(default=0.0)
        eng, *_ = make(target=10**6, db=db, store=DbStore(db), checker=chk, check_min=4, check_max=4, min_batch=40)
        n = {"i": 0}

        def stopper(ev):
            if ev["type"] == "funnel":
                n["i"] += 1
                if n["i"] == 2:
                    eng.stop()
        eng.progress = stopper
        eng.run()
        waiting = len(eng.pending)
        self.assertGreater(waiting, 0)                         # judged names are not lost because only 4 were checked
        eng2, *_ = make(target=10**6, db=db, store=DbStore(db), checker=chk, check_min=4, check_max=4, max_checks=8)
        eng2.run()
        self.assertTrue(any(f"{waiting} judged names were waiting" in m for m in eng2.notes) or
                        any("judged names were waiting" in m for m in eng2.notes))
        self.assertEqual(len(chk.checked), len(set(chk.checked)))
