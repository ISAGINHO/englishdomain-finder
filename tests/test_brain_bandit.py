import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_brain_engine import make  # noqa: E402
from fakes_brain import FakeGen  # noqa: E402
from englishdomain.brain.bandit import Bandit  # noqa: E402


class BanditTests(unittest.TestCase):
    def test_shifts_to_the_good_recipe_within_15_batches(self):
        for seed in range(1, 6):
            gens = [FakeGen("A.dead", "a"), FakeGen("B.good", "b")]
            eng, db, chk, ev = make(target=10**6, gens=gens, rates={"a": 0.0, "b": 0.3}, seed=seed)
            n = {"i": 0}

            def stopper(e):
                if e["type"] == "funnel":
                    n["i"] += 1
                    if n["i"] >= 15:
                        eng.stop()
            eng.progress = stopper
            self.assertEqual(eng.run().stop_reason, "user_stop")
            pulls = {"A.dead": 0, "B.good": 0}
            for r in eng.arm_table():
                pulls[r["recipe"]] += r["pulls"]
            share = pulls["B.good"] / sum(pulls.values())
            self.assertGreaterEqual(share, 0.8, f"seed {seed}: {pulls}")

    def test_dead_recipe_is_noted_and_floor_untouched(self):
        gens = [FakeGen("A.dead", "a"), FakeGen("B.good", "b")]
        eng, db, chk, ev = make(target=10**6, gens=gens, rates={"a": 0.0, "b": 0.3}, max_checks=1500, critique_every=5)
        eng.run()
        notes = [e["msg"] for e in ev if e["type"] == "note"]
        self.assertTrue(any("A.dead" in m and "dropped" in m for m in notes) or
                        any(r["recipe"] == "A.dead" and r["state"] == "dead" for r in eng.arm_table()))

    def test_decay_lets_a_dried_up_recipe_be_abandoned(self):
        b = Bandit(random.Random(3), decay=0.9)
        a = b.add("R", "", 5, 6)
        for _ in range(10):
            b.tick()
            b.record(a.key, checks=10, successes=5, cost=10, pulled=True)
        high = b.mean(a)
        for _ in range(30):
            b.tick()
            b.record(a.key, checks=10, successes=0, cost=10, pulled=True)
        self.assertLess(b.mean(a), high / 3)

    def test_exploration_floor_and_priors_bounded(self):
        b = Bandit(random.Random(5), explore=0.1)
        b.add("X", "", 5, 6)
        y = b.add("Y", "", 5, 6)
        b.set_prior("X", "", 99, 99)
        self.assertEqual(b.priors[("X", "")], [3.0, 3.0])
        for _ in range(5):
            b.record(y.key, checks=10, successes=0, cost=10, pulled=True)
        self.assertIsNotNone(b.choose())
        self.assertIsNone(Bandit(random.Random(1)).choose())


if __name__ == "__main__":
    unittest.main()
