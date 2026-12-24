"""Duo mode: user root + a real dictionary word, both orders. Offline, fakes only."""
import itertools
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes_gen import FakeLexicon, make_ctx  # noqa: E402
from englishdomain.gen import all_generator_ids  # noqa: E402
from englishdomain.gen.duo import DuoRoot  # noqa: E402
from englishdomain.lex.negative import is_negative  # noqa: E402
from englishdomain.ui.helpers import build_brief  # noqa: E402

ROOTS = ("deep", "nova", "forge", "logic", "bank")


class SegLexicon(FakeLexicon):
    """FakeLexicon.segment returns []; give it a tiny two-piece splitter over known words + the roots."""

    def segment(self, name):
        known = self.words | set(ROOTS)
        for i in range(3, len(name) - 2):
            if name[:i] in known and name[i:] in known:
                return [name[:i], name[i:]]
        return []


def run(roots, n=400, seed=1, **kw):
    kw.setdefault("min_len", 5)
    kw.setdefault("max_len", 14)
    ctx = make_ctx(seed=seed, lexicon=SegLexicon(), duo_roots=tuple(roots), **kw)
    return ctx, list(itertools.islice(DuoRoot().stream(ctx), n))


class DuoTests(unittest.TestCase):
    def test_a_empty_roots_yield_nothing(self):
        _, out = run(())
        self.assertEqual(out, [])

    def test_b_root_intact_and_in_segment(self):
        ctx, out = run(ROOTS)
        self.assertGreater(len(out), 20)
        for c in out:
            roots = [r for r in ROOTS if r in c.parts]
            self.assertTrue(roots, c)
            self.assertTrue(any(r in ctx.lexicon.segment(c.name) for r in roots), c.name)
            self.assertTrue(any(c.name.startswith(r) or c.name.endswith(r) for r in roots), c.name)
            self.assertEqual(c.recipe, "duo.root")

    def test_b2_every_root_is_used(self):
        _, out = run(ROOTS)
        used = {r for c in out for r in ROOTS if r in c.parts}
        self.assertEqual(used, set(ROOTS))

    def test_c_both_orders(self):
        _, out = run(("deep", "forge"))
        self.assertTrue(any(c.name.startswith(c.parts[0]) and c.parts[0] in ("deep", "forge") for c in out))
        self.assertTrue(any(c.name.endswith(c.parts[1]) and c.parts[1] in ("deep", "forge") for c in out))

    def test_d_lengths(self):
        for lo, hi in ((5, 8), (6, 14), (7, 9)):
            _, out = run(ROOTS, min_len=lo, max_len=hi)
            self.assertTrue(out, (lo, hi))
            for c in out:
                self.assertTrue(lo <= len(c.name) <= hi, (c.name, lo, hi))

    def test_e_no_negative_partner(self):
        _, out = run(ROOTS)
        for c in out:
            for part in c.parts:
                self.assertFalse(is_negative(part), c.name)

    def test_f_build_brief(self):
        b = build_brief(max_len=9, duo_roots=(" Deep ", "nova", "NOVA", "x", "a1b", "forge!", "bank"))
        self.assertEqual(b.duo_roots, ("deep", "nova", "bank"))
        self.assertEqual(b.max_len, 14)
        self.assertEqual(build_brief(duo_roots="deep, nova").duo_roots, ("deep", "nova"))
        many = build_brief(duo_roots=tuple("ab" + chr(97 + i) * 2 for i in range(15)))
        self.assertEqual(len(many.duo_roots), 10)
        self.assertEqual(build_brief(max_len=20, duo_roots=("deep",)).max_len, 20)
        plain = build_brief(max_len=9)
        self.assertEqual((plain.duo_roots, plain.max_len), ((), 9))

    def test_h_two_letter_root_is_usable(self):
        _, out = run(("ai",))
        self.assertGreater(len(out), 10)
        for c in out:
            self.assertTrue(c.name.startswith("ai") or c.name.endswith("ai"), c.name)
            self.assertIn("ai", c.parts)

    def test_i_root_without_neighbours_is_not_starved(self):
        class NoNeighbours(SegLexicon):
            def neighbors(self, word, themes=(), limit=50):
                return [] if word == "bank" else super().neighbors(word, themes, limit)
        ctx = make_ctx(seed=1, lexicon=NoNeighbours(), duo_roots=ROOTS, min_len=5, max_len=14)
        first = [c for c in itertools.islice(DuoRoot().stream(ctx), 60)]
        self.assertTrue(any("bank" in c.parts for c in first), "bank never appeared in the first 60 names")

    def test_g_still_ten_generators(self):
        self.assertEqual(len(all_generator_ids()), 10)
        self.assertNotIn("duo.root", all_generator_ids())


if __name__ == "__main__":
    unittest.main()
