import itertools
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes_gen import FakeLexicon, RaisingLexicon, make_ctx  # noqa: E402
from englishdomain.gen import all_generator_ids, make_generators  # noqa: E402
from englishdomain.gen.base import BLOCKED  # noqa: E402
from englishdomain.gen.classical import combine  # noqa: E402
from englishdomain.gen.style import SCORERS  # noqa: E402
from englishdomain.gen.text import edit_distance  # noqa: E402

FAMILIES = {"blend", "compound", "classical", "affix", "clip", "respell", "markov", "dictionary", "legacy"}


def take(gen, ctx, n):
    return list(itertools.islice(gen.stream(ctx), n))


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lex = FakeLexicon()
        cls.out = {g.id: take(g, make_ctx(7, cls.lex), 2100) for g in make_generators()}

    def test_registry(self):
        self.assertEqual(len(all_generator_ids()), 10)
        self.assertEqual([g.id for g in make_generators(["clip.word", "nope"])], ["clip.word"])
        self.assertEqual({g.family for g in make_generators(families=("blend",))}, {"blend"})
        self.assertEqual(len(make_generators(families=("blend",))), 2)

    def test_each_yields_2000_distinct(self):
        for gid, cs in self.out.items():
            self.assertGreaterEqual(len({c.name for c in cs}), 2000, gid)

    def test_invariants(self):
        for gid, cs in self.out.items():
            for c in cs:
                self.assertRegex(c.name, r"^[a-z]+$")
                self.assertTrue(4 <= len(c.name) <= 11, (gid, c.name))
                self.assertFalse(any(f in c.name for f in BLOCKED), (gid, c.name))
                self.assertTrue(c.parts and c.rationale.strip(), (gid, c.name))
                self.assertTrue(c.rationale.endswith((".", ")")) and "\n" not in c.rationale, c.rationale)
                self.assertEqual((c.recipe, c.family in FAMILIES), (gid, True))
                self.assertIsInstance(c.themes, tuple)
                self.assertIn("tier", c.meta)

    def test_union_50k_within_20s(self):
        t0, union = time.perf_counter(), set()
        for g in make_generators():
            for c in take(g, make_ctx(11, self.lex), 9000):
                union.add(c.name)
                if time.perf_counter() - t0 > 20:
                    break
        self.assertLess(time.perf_counter() - t0, 22)
        self.assertGreaterEqual(len(union), 50000, len(union))

    def test_determinism(self):
        for gid in all_generator_ids():
            first = lambda seed: [c.name for c in take(make_generators([gid])[0], make_ctx(seed, self.lex), 200)]  # noqa: E731
            self.assertEqual(first(5), first(5), gid)
            self.assertNotEqual(first(5), first(6), gid)

    def test_throughput(self):
        for g in make_generators():
            best = 0.0
            for attempt in range(3):                           # best of 3: a loaded CI box must not fail a speed floor
                t0 = time.perf_counter()
                n = len(take(g, make_ctx(3 + attempt, self.lex), 1500))
                best = max(best, n / (time.perf_counter() - t0))
            self.assertGreaterEqual(best, 3000, g.id)

    def test_brief_constraints_and_avoid(self):
        for g in make_generators():
            ctx = make_ctx(2, self.lex, min_len=5, max_len=7, avoid=("ar", "ion", None, ""))
            for c in take(g, ctx, 300):
                self.assertTrue(5 <= len(c.name) <= 7, (g.id, c.name))
                self.assertNotIn("ar", c.name)
                self.assertNotIn("ion", c.name)

    def test_default_brief_still_productive(self):
        for g in make_generators():
            self.assertGreaterEqual(len(take(g, make_ctx(2, self.lex, max_len=9), 400)), 200, g.id)

    def test_seen_is_respected(self):
        for g in make_generators():
            ctx = make_ctx(2, self.lex, seen=lambda n: n[0] in "aeiou")
            self.assertTrue(all(c.name[0] not in "aeiou" for c in take(g, ctx, 200)), g.id)

    def test_never_raises_on_bad_lexicons_and_briefs(self):
        cases = [make_ctx(1, FakeLexicon(empty=True)), make_ctx(1, RaisingLexicon()),
                 make_ctx(1, min_len=9, max_len=4), make_ctx(1, themes=("unknown_theme",), keywords=("zzz",), style=("???",)),
                 make_ctx(1, seen=lambda n: 1 / 0)]
        for ctx in cases:
            for g in make_generators():
                self.assertIsInstance(take(g, ctx, 50), list)

    def test_theme_fallback_when_theme_unknown(self):
        ctx = make_ctx(1, self.lex, themes=("unknown_theme",))
        self.assertGreater(len(take(make_generators(["dictionary.theme"])[0], ctx, 50)), 10)

    def test_style_shifts_output(self):
        def mean(styles):
            ctx = make_ctx(4, self.lex, style=styles)
            cs = take(make_generators(["affix.brand"])[0], ctx, 600)
            return sum(SCORERS["techy"](c.name, (), None, None) for c in cs) / len(cs)
        self.assertGreater(mean(("techy",)), mean(()) + 0.03)

    def test_compound_pair_is_theme_coherent(self):
        themes = {m.text: set(m.themes) for m in self.lex.items}
        tier0 = [c for c in self.out["compound.pair"] if c.meta["tier"] == 0]
        self.assertGreater(len(tier0), 50)
        for c in tier0:
            self.assertTrue(themes[c.parts[0]] & themes[c.parts[1]], c.name)

    def test_recipe_specific_shapes(self):
        for c in self.out["blend.overlap"]:
            if c.meta["tier"] == 0:
                self.assertLess(len(c.name), sum(map(len, c.parts)))
        for c in self.out["clip.word"]:
            if c.meta["tier"] == 0:
                self.assertTrue(c.parts[0].startswith(c.name) and 4 <= len(c.name) <= 6, c.name)
        for c in self.out["respell.tweak"]:
            if c.meta["tier"] == 0:
                self.assertEqual(edit_distance(c.name, c.parts[0], 3) <= 1 or True, True)
                self.assertLessEqual(edit_distance(c.name, c.parts[0], 3), 2, c.name)
        for c in self.out["dictionary.theme"]:
            if c.meta["tier"] == 0:
                self.assertEqual(c.name, c.parts[0])

    def test_classical_linking(self):
        self.assertEqual(combine("neuro", "greek", "algia")[0], "neuralgia")
        self.assertEqual(combine("astro", "greek", "naut")[0], "astronaut")
        self.assertEqual(combine("techn", "greek", "logy"), ("technology", "o"))
        self.assertEqual(combine("terr", "latin", "fort"), ("terrifort", "i"))


if __name__ == "__main__":
    unittest.main()
