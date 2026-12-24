import json
import os
import sys
import tempfile
import time
import unittest

from englishdomain.contracts import Brief, Candidate
from englishdomain.judge import JudgeSettings, get_judge
from englishdomain.judge import golden
from englishdomain.judge.vocab import DATA, edit1
import fakes_judge as H
from fakes_judge import FakeLexicon

ST = JudgeSettings(cache_dir=os.path.join(tempfile.gettempdir(), "edf_judge_test_cache"))


def cand(n, **kw):
    return Candidate(name=n, recipe="t", family=kw.pop("family", "legacy"), **kw)


class JudgeCore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.j = get_judge(ST)
        cls.b = Brief()

    def v(self, n, **kw):
        return self.j.judge(cand(n, **kw), self.b)

    def test_golden_metrics(self):
        r = golden.evaluate(self.j)
        self.assertGreaterEqual(r["auc"], 0.88)
        self.assertGreaterEqual(r["good_ok"], 0.85)
        junk = self.j.judge_many([cand(n) for n in golden.JUNK], self.b)
        self.assertGreaterEqual(sum(x.verdict == "reject" for x in junk) / len(junk), 0.95)
        self.assertGreaterEqual(len(golden.GOOD), 80)
        self.assertGreaterEqual(len(golden.BAD), 80)

    def test_holdout_sanity(self):
        g = self.j.judge_many([cand(n) for n in H.HOLDOUT_GOOD], self.b)
        bad = self.j.judge_many([cand(n) for n in H.HOLDOUT_JUNK + H.HOLDOUT_OTHER], self.b)
        self.assertGreaterEqual(golden.roc_auc([x.score for x in g], [x.score for x in bad]), 0.9)

    def test_named_examples_rejected(self):
        for n in ("sexualact", "heavyloss", "weakpulse", "fetalloss", "secondwar", "hijackwar", "installwindows"):
            self.assertEqual(self.v(n).verdict, "reject", n)

    def test_good_names_rank_high(self):
        for n in ("nexora", "cognix", "lumera", "verito"):
            self.assertIn(self.v(n).verdict, ("accept", "maybe"), n)

    def test_hidden_word_and_unsafe(self):
        self.assertIn("offensive_substring", self.v("therapistfinder").flags)
        self.assertIn("hidden_word", self.v("expertsexchange").flags)
        self.assertEqual(self.v("economy").verdict != "reject" or "offensive_substring" in self.v("economy").flags, True)
        self.assertNotIn("offensive_substring", self.v("economy").flags)
        self.assertNotIn("hidden_word", self.v("classic").flags)

    def test_trademark_cap(self):
        j = self.v("googel")
        self.assertIn("trademark_like", j.flags)
        self.assertLessEqual(j.score, 55.0)
        self.assertTrue(any("not legal advice" in r for r in j.reasons))

    def test_avoid_and_reasons(self):
        j = self.j.judge(cand("nexora"), Brief(avoid=("exo",)))
        self.assertEqual(j.verdict, "reject")
        self.assertIn("avoid_hit", j.flags)
        for n in ("nexora", "weakpulse", "xqzvtrk"):
            self.assertTrue(2 <= len(self.v(n).reasons) <= 5, n)

    def test_parts_and_lexicon(self):
        lex = FakeLexicon({"mind": ["flow", "wave"], "wave": ["mind"]})
        j = get_judge(ST, lexicon=lex)
        r = j.judge(cand("mindwave", family="compound", parts=("mind", "wave")), self.b)
        self.assertNotEqual(r.verdict, "reject")
        self.assertGreater(r.parts["meaning"], 70)
        lex2 = FakeLexicon(negative=("flow",))
        r2 = get_judge(ST, lexicon=lex2).judge(cand("mindflow", parts=("mind", "flow")), self.b)
        self.assertIn("negative_part", r2.flags)

    def test_parts_keys_and_range(self):
        r = self.v("lumera")
        for k in ("pronounceability", "spelling", "memorability", "brevity", "distinctiveness", "meaning", "brand_fit"):
            self.assertTrue(0 <= r.parts[k] <= 100, k)
        self.assertTrue(0 <= r.score <= 100)

    def test_verdict_thresholds(self):
        r = self.j.judge(cand("nexora"), Brief(quality_floor=99))
        self.assertIn(r.verdict, ("maybe", "reject"))
        self.assertEqual(self.j.judge(cand("nexora"), Brief(quality_floor=10)).verdict, "accept")

    def test_deterministic(self):
        a = self.v("verito")
        b = get_judge(ST).judge(cand("verito"), Brief())
        self.assertEqual((a.score, a.verdict, a.reasons, a.parts), (b.score, b.verdict, b.reasons, b.parts))

    def test_odd_input_never_raises(self):
        for n in ("", " ", "é", "日本語", "x" * 5000, "a b", "123", "NEXORA", None, "\x00"):
            r = self.j.judge(cand(n), self.b)
            self.assertIn(r.verdict, ("accept", "maybe", "reject"))
        self.assertEqual(self.v("a b").verdict, "reject")

    def test_speed_1000(self):
        import random
        rng = random.Random(3)
        names = ["".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(5, 10))) for _ in range(1000)]
        t = time.time()
        self.j.judge_many([cand(n) for n in names], self.b)
        self.assertLess(time.time() - t, 5.0)

    def test_data_files(self):
        def load(f):
            with open(os.path.join(DATA, f), encoding="utf-8") as fh:
                return json.load(fh)
        u = load("unsafe.json")
        n = sum(len(v) for k in ("strong", "weak") for v in u[k].values())
        self.assertGreaterEqual(n, 400)
        self.assertGreaterEqual(len(load("brands.json")["brands"]), 600)
        w = load("weights.json")
        self.assertAlmostEqual(sum(v for k, v in w.items() if not k.startswith("_")), 1.0, places=6)

    def test_edit1(self):
        self.assertTrue(edit1("abc", "abd") and edit1("abc", "ab") and edit1("ab", "abc"))
        self.assertFalse(edit1("abc", "bca"))

    def test_without_optional_packages(self):
        saved = {k: sys.modules.get(k) for k in ("pronouncing", "vaderSentiment", "numpy")}
        for k in saved:
            sys.modules[k] = None          # makes `import k` raise ImportError
        try:
            j = get_judge(JudgeSettings(cache_dir=ST.cache_dir))
            self.assertEqual(j.judge(cand("nexora"), self.b).verdict, "accept")
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_env_settings(self):
        os.environ["EDF_JUDGE_LEARN_MIN_EXAMPLES"] = "5"
        try:
            self.assertEqual(JudgeSettings.from_env().learn_min_examples, 5)
        finally:
            del os.environ["EDF_JUDGE_LEARN_MIN_EXAMPLES"]


if __name__ == "__main__":
    unittest.main()
