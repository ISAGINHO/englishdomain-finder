import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes_gen import BoomGen, FakeLexicon, SeqGen, make_ctx  # noqa: E402
from englishdomain.gen import GeneratorMux, make_generators  # noqa: E402
from englishdomain.gen.dedupe import NearDup  # noqa: E402


class MuxTests(unittest.TestCase):
    def setUp(self):
        self.lex = FakeLexicon()
        self.ctx = make_ctx(9, self.lex)

    def test_next_batch_specific_recipe(self):
        mux = GeneratorMux(make_generators(), self.ctx)
        b = mux.next_batch(30, "blend.overlap")
        self.assertEqual(len(b), 30)
        self.assertEqual({c.recipe for c in b}, {"blend.overlap"})
        fam = mux.next_batch(20, "blend")
        self.assertTrue(fam and {c.family for c in fam} == {"blend"})

    def test_batch_has_no_near_duplicates(self):
        b = GeneratorMux(make_generators(), self.ctx).next_batch(60)
        nd = NearDup()
        self.assertTrue(all(nd.add(c.name) for c in b))

    def test_unknown_recipe(self):
        mux = GeneratorMux(make_generators(), self.ctx)
        self.assertEqual(mux.next_batch(5, "nope"), [])
        self.assertTrue(any("unknown recipe" in n for n in mux.notes))

    def test_raising_and_exhausting_generators_are_dropped(self):
        gens = [BoomGen("boom", 3), SeqGen("tiny", names=["abcd", "efgh"]), SeqGen("ok", prefix="q")]
        mux = GeneratorMux(gens, self.ctx)
        got = [next(mux) for _ in range(40)]
        self.assertEqual(len(got), 40)
        self.assertIn("boom", mux.dropped)
        self.assertIn("raised RuntimeError", mux.dropped["boom"])
        self.assertEqual(mux.dropped["tiny"], "exhausted")
        self.assertEqual(mux.alive, ["ok"])
        self.assertTrue(any("boom" in n for n in mux.notes))

    def test_stops_when_everything_is_gone(self):
        mux = GeneratorMux([SeqGen("a", names=["abcd"])], self.ctx)
        self.assertEqual(len(list(mux)), 1)

    def test_weights_runtime(self):
        a, b = SeqGen("a", prefix="a"), SeqGen("b", prefix="b")
        mux = GeneratorMux([a, b], self.ctx, weights={"a": 3, "b": 1})
        first = [next(mux).recipe for _ in range(400)]
        self.assertAlmostEqual(first.count("a") / 400, 0.75, delta=0.03)
        mux.weights = {"a": 1, "b": 3}
        nxt = [next(mux).recipe for _ in range(400)]
        self.assertAlmostEqual(nxt.count("b") / 400, 0.75, delta=0.05)
        mux.weights = {"a": 0, "b": 0}                       # never starve: falls back to uniform
        self.assertEqual(len({next(mux).recipe for _ in range(10)}), 2)
        mux.weights = {"a": "bad"}
        self.assertTrue(any("bad weight" in n for n in mux.notes))

    def test_global_dedupe_and_laziness(self):
        a, b = SeqGen("a", prefix="z"), SeqGen("b", prefix="z")
        mux = GeneratorMux([a, b], self.ctx)
        self.assertEqual((a.started, b.started), (0, 0))
        names = [next(mux).name for _ in range(60)]
        self.assertEqual(len(names), len(set(names)))

    def test_mux_is_deterministic(self):
        run = lambda s: [c.name for c in GeneratorMux(make_generators(), make_ctx(s, self.lex)).next_batch(200)]  # noqa: E731
        self.assertEqual(run(4), run(4))
        self.assertNotEqual(run(4), run(5))


if __name__ == "__main__":
    unittest.main()
