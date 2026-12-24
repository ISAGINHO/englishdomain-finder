import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from englishdomain.gen.dedupe import NearDup, edit1, normalize_key  # noqa: E402
from englishdomain.gen.phonotactics import plausible  # noqa: E402
from englishdomain.gen.style import SCORERS, StyleBias  # noqa: E402
from englishdomain.gen.text import edit_distance, repair_prefix, repair_suffix, syllabify, trim_tail_vowel  # noqa: E402

REAL = ("algorithm quantum strength rhythm night crystal symphony knowledge philosophy cognition neuron nexus pulse "
        "orbit prism vector matrix cipher quartz ember river forge atlas beacon harbor lantern compass summit anchor "
        "canvas story melody palette sketch vision ledger market vault yield bloom grove cedar brook solar tidal wave "
        "lumen network electron universe thermal resonance catalyst analytics horizon momentum synthesis equilibrium "
        "frequency probability innovation curiosity creative sphinx lynx myth rhythms bright thought through wrench "
        "schedule science psychology technology cognexus neurix aurora tripod kiosk blitz yarn squid").split()


class PlausibleTests(unittest.TestCase):
    def test_real_words_pass(self):
        self.assertEqual([w for w in REAL if not plausible(w)], [])

    def test_junk_fails(self):
        for w in "bkzt aaax qxe tgfm xkcd nnnn ctkzs ab zzzzz qat bgnorf aeiouae hhello vvx".split():
            self.assertFalse(plausible(w), w)

    def test_odd_input_never_raises(self):
        for w in ("", "A", "Neuro", "né", "a-b", "12", "x" * 40, None.__class__.__name__):
            self.assertIsInstance(plausible(w), bool)


class TextTests(unittest.TestCase):
    def test_syllabify(self):
        self.assertEqual(syllabify("algorithm"), ["al", "go", "rithm"])
        self.assertEqual(syllabify("quantum"), ["quan", "tum"])
        self.assertEqual(syllabify("make"), ["make"])
        self.assertEqual("".join(syllabify("equilibrium")), "equilibrium")
        self.assertEqual(syllabify(""), [])

    def test_repair(self):
        self.assertEqual(repair_suffix("happy", "ly"), "happily")
        self.assertEqual(repair_suffix("copy", "ify"), "copify")
        self.assertEqual(repair_suffix("make", "ing"), "making")
        self.assertEqual(repair_suffix("full", "ly"), "fully")
        self.assertEqual(repair_suffix("climb", "ify"), "climify")
        self.assertEqual(repair_prefix("neo", "organ"), "neorgan")
        self.assertEqual(trim_tail_vowel("cogni"), "cogn")
        self.assertEqual(trim_tail_vowel("aio"), "aio")

    def test_edit_distance(self):
        self.assertEqual(edit_distance("kitten", "sitting", 5), 3)
        self.assertEqual(edit_distance("a", "abcdefgh", 2), 3)


class NearDupTests(unittest.TestCase):
    def test_edit1(self):
        self.assertTrue(edit1("planet", "planat"))
        self.assertTrue(edit1("planet", "plant"))
        self.assertFalse(edit1("planet", "planet"))
        self.assertFalse(edit1("planet", "plaxxt"))

    def test_normalized_twins_and_neighbours_suppressed(self):
        nd = NearDup()
        self.assertTrue(nd.add("lumenix"))
        self.assertFalse(nd.add("lumenix"))
        self.assertFalse(nd.add("lumeniks"))        # edit distance 1
        self.assertFalse(nd.add("lumennix"))        # doubled letter -> same key
        self.assertTrue(nd.add("photron"))
        self.assertEqual(normalize_key("phocus"), normalize_key("fokus"))

    def test_short_names_only_exact_keys(self):
        nd = NearDup(min_len_ed1=5)
        self.assertTrue(nd.add("neon"))
        self.assertTrue(nd.add("noon"))             # 4 letters: ed-1 not applied


class StyleTests(unittest.TestCase):
    def test_scorers_prefer_their_style(self):
        s = lambda style, n: SCORERS[style](n, (), _Stub(), None)  # noqa: E731
        self.assertGreater(s("classical", "neurion"), s("classical", "zapfly"))
        self.assertGreater(s("soft", "lumara"), s("soft", "tikpex"))
        self.assertGreater(s("hard", "tikpex"), s("hard", "lumara"))
        self.assertGreater(s("techy", "cyberix"), s("techy", "lumara"))
        self.assertGreater(s("short", "nova"), s("short", "novanimus"))
        self.assertGreater(s("playful", "bubbly"), s("playful", "senate"))
        self.assertGreater(s("serious", "equity"), s("serious", "gloopy"))

    def test_unknown_style_ignored_and_floor(self):
        import random
        sb = StyleBias(("nonsense",), _Stub())
        self.assertEqual(sb.styles, [])
        self.assertTrue(sb.accept("abc", (), random.Random(1)))
        sb = StyleBias("hard", _Stub(), floor=0.2)
        hits = sum(sb.accept("lumara", (), random.Random(i)) for i in range(400))
        self.assertGreater(hits, 20)                # floor keeps the stream alive


class _Stub:
    def origin(self, t):
        return ""

    def is_word(self, t):
        return False


if __name__ == "__main__":
    unittest.main()
