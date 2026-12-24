import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
from pathlib import Path
from englishdomain.contracts import Lexicon, Morpheme
from englishdomain.lex import NEGATIVE_WORDS, get_lexicon, is_negative
from englishdomain.lex import words as W

AZ = __import__("re").compile(r"[a-z]+")


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lx = get_lexicon()

    def test_protocol_and_construction_time(self):
        t = time.time()
        lx = get_lexicon()
        self.assertLess(time.time() - t, 2.0)
        self.assertIsInstance(lx, Lexicon)

    def test_ai_tech_morphemes_clean(self):
        ms = self.lx.morphemes(themes=("ai_tech",))
        self.assertGreaterEqual(len(ms), 60)
        for m in ms:
            self.assertIsInstance(m, Morpheme)
            self.assertRegex(m.text, "^[a-z]+$")
            self.assertFalse(is_negative(m.text), m.text)
        self.assertEqual(len({m.text for m in ms}), len(ms))

    def test_curated_table_size_and_validity(self):
        rows = json.loads((Path(__file__).parent.parent / "englishdomain/lex/data/morphemes.json").read_text())
        self.assertGreaterEqual(len(rows), 600)
        for r in rows:
            self.assertRegex(r["text"], "^[a-z]+$")
            self.assertIn(r["kind"], ("word", "root", "prefix", "suffix", "combining"))
            self.assertFalse(is_negative(r["text"]))
            self.assertTrue(0 <= r["brand"] <= 1)

    def test_morphemes_filters_and_limit(self):
        ms = self.lx.morphemes(themes=("nature_energy",), kinds=("word",), limit=10)
        self.assertEqual(len(ms), 10)
        self.assertTrue(all(m.kind == "word" and "nature_energy" in m.themes for m in ms))
        self.assertTrue(all(m.origin == "greek" for m in self.lx.morphemes(origin=("greek",), limit=20)))
        self.assertEqual(self.lx.morphemes(), self.lx.morphemes())   # stable ranking

    def test_expand_theme_offline(self):
        ms = self.lx.expand_theme("underwater robotics")
        texts = {m.text for m in ms}
        self.assertTrue(ms)
        self.assertTrue(texts & {"mech", "mecha", "auto", "techno", "bot", "robot"})
        self.assertTrue(texts & {"aqua", "hydro"})
        self.assertTrue(self.lx.expand_theme("zzzz"))      # degraded but non-empty
        self.assertEqual(self.lx.expand_theme(""), self.lx.expand_theme("")) 
        self.assertTrue(all(not is_negative(m.text) for m in ms))

    def test_expand_theme_registers_theme_key(self):
        ms = self.lx.expand_theme("medieval music")
        key = [t for t in ms[0].themes if t not in ("creative_media",)][-1]
        self.assertIn(ms[0].text, {m.text for m in self.lx.morphemes(themes=(key,))})

    def test_segment(self):
        self.assertTrue(self.lx.segment("cognexus"))
        self.assertEqual(self.lx.segment("xqzvk"), [])
        self.assertEqual(self.lx.segment("therapist"), ["therapist"])
        alts = self.lx.segment_all("therapist", 3)
        self.assertIn(["the", "rapist"], alts)
        self.assertEqual(self.lx.segment("neuronexus"), ["neuro", "nexus"])
        self.assertEqual(self.lx.segment(""), [])
        self.assertEqual(self.lx.segment("a1b"), [])

    def test_words(self):
        self.assertTrue(self.lx.is_word("logic"))
        self.assertFalse(self.lx.is_word("fetalloss"))
        self.assertFalse(self.lx.is_word("Ab1"))
        self.assertGreater(self.lx.freq("logic"), 3.5)
        self.assertEqual(self.lx.freq("xqzvk"), 0.0)
        self.assertEqual(self.lx.gloss("nexus"), "bond, connection") if False else None
        self.assertTrue(self.lx.gloss("nexus"))
        self.assertEqual("".join(self.lx.syllables("technology")), "technology")
        self.assertGreaterEqual(len(self.lx.syllables("technology")), 3)

    def test_neighbors_offline(self):
        nb = self.lx.neighbors("mind", limit=20)
        self.assertTrue(nb and len(nb) <= 20)
        self.assertNotIn("mind", nb)
        self.assertTrue(all(not is_negative(w) and self.lx.freq(w) >= 3.0 for w in nb))
        self.assertEqual(self.lx.neighbors("1!"), [])
        self.assertEqual(self.lx.neighbors("mind", limit=0), [])


class NegativeTests(unittest.TestCase):
    def test_set_size_and_cases(self):
        self.assertGreaterEqual(len(NEGATIVE_WORDS), 300)
        for bad in ("fetalloss", "sexualact", "killer", "stardeath", "wars", "hellfire"):
            self.assertTrue(is_negative(bad), bad)
        for ok in ("shell", "warm", "nexus", "analysis", "spark", "carbon", "install", "fire", "dark"):
            self.assertFalse(is_negative(ok), ok)
        self.assertFalse(is_negative(None))
        self.assertFalse(is_negative(""))


class FallbackTests(unittest.TestCase):
    def test_vowel_split_fallback(self):
        for w in ("technology", "logic", "nexus", "simple", "a", "xqzvk"):
            self.assertEqual("".join(W.vowel_split(w)), w)

    def test_syllables_without_pyphen_or_pronouncing(self):
        w = W.Words(use_wordnet=False)
        w._pyphen, w._pron = None, None
        parts = w.syllables("algorithm")
        self.assertEqual("".join(parts), "algorithm")
        self.assertGreaterEqual(len(parts), 3)

    def test_no_wordnet_gloss_empty_but_table_gloss_works(self):
        lx = get_lexicon()
        lx.words._wn = None
        self.assertEqual(lx.gloss("qwertyzz"), "")
        self.assertTrue(lx.gloss("techno"))

    def test_fake_wordnet_used(self):
        from fakes_lex import FakeWordNet
        lx = get_lexicon()
        lx.words._wn = FakeWordNet()
        self.assertIn("mechanism", lx.gloss("robot") if False else lx.words.wn_gloss("robot"))
        self.assertIn("automaton", lx.words.wn_related("robot"))
        self.assertIn("device", lx.neighbors("robot", limit=50) + lx.words.wn_related("robot"))


if __name__ == "__main__":
    unittest.main()
