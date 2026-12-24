import json
import os
import tempfile
import unittest

from englishdomain.contracts import Brief, Candidate
from englishdomain.judge import JudgeSettings, get_judge, llm_review
from fakes_judge import FakeDb, FakeLLM

ST = JudgeSettings(cache_dir=os.path.join(tempfile.gettempdir(), "edf_judge_test_cache"))
c = lambda n: Candidate(name=n, recipe="t", family="legacy")


class Learning(unittest.TestCase):
    LIKED = ["lumera", "nexora", "velora", "zenira", "kalora", "orivia"]
    DISLIKED = ["strengths", "mightyfun", "thickness", "brokenness", "stretching", "plainness"]

    def test_not_ready_and_explain(self):
        j = get_judge(ST)
        j.learn(["nexora"], ["strengths"])
        self.assertIn("Not enough", j.explain_learning())
        base = j.judge(c("lumera"), Brief()).score
        self.assertEqual(base, get_judge(ST).judge(c("lumera"), Brief()).score)

    def test_learning_bounded_and_hard_rejects_kept(self):
        j = get_judge(ST, db=FakeDb())
        before = {n: j.judge(c(n), Brief()).score for n in self.LIKED + self.DISLIKED}
        j.learn(self.LIKED, self.DISLIKED)
        self.assertTrue(j.learner.ready)
        self.assertIn("prefer", j.explain_learning())
        for n, s in before.items():
            a = j.judge(c(n), Brief()).score
            self.assertLessEqual(abs(a - s), 10.0 + 0.11, n)
        self.assertGreater(j.judge(c("lumera"), Brief()).score, before["lumera"] - 0.01)
        self.assertEqual(j.judge(c("sexualact"), Brief()).verdict, "reject")

    def test_persistence(self):
        db = FakeDb()
        j = get_judge(ST, db=db)
        j.learn(self.LIKED, self.DISLIKED)
        j2 = get_judge(ST, db=db)
        self.assertTrue(j2.learner.ready)
        self.assertEqual(j.judge(c("kalora"), Brief()).score, j2.judge(c("kalora"), Brief()).score)

    def test_learn_odd_input(self):
        j = get_judge(ST)
        j.learn([None, "", "x" * 999, "é"], [])      # must not raise
        j.learn(None, None)


class LlmReview(unittest.TestCase):
    def setUp(self):
        llm_review._MEM.clear()

    def reply(self, d):
        return json.dumps({"results": d})

    def test_veto_and_annotate_never_raise_score(self):
        llm = FakeLLM(self.reply([{"name": "nexora", "ok": False, "note": "Sounds rude in Klingon."},
                                  {"name": "lumera", "ok": True, "note": "Pleasant."}]))
        j = get_judge(ST, llm=llm)
        base = {n: j.judge(c(n), Brief()) for n in ("nexora", "lumera")}
        out = j.judge_many([c("nexora"), c("lumera")], Brief(), use_llm=True)
        self.assertEqual(out[0].verdict, "reject")
        self.assertIn("llm_veto", out[0].flags)
        self.assertEqual(out[1].score, base["lumera"].score)
        self.assertTrue(any("Pleasant" in r for r in out[1].reasons))

    def test_cached_by_name(self):
        llm = FakeLLM(self.reply([{"name": "lumera", "ok": True, "note": ""}]))
        llm_review.review(["lumera"], Brief(), llm)
        llm_review.review(["lumera"], Brief(), llm)
        self.assertEqual(llm.calls, 1)

    def test_soft_failures(self):
        b = Brief()
        self.assertEqual(llm_review.review(["lumera"], b, None), {})
        self.assertEqual(llm_review.review(["lumera"], b, FakeLLM(available=False)), {})
        self.assertEqual(llm_review.review(["lumera"], b, FakeLLM(raises=True)), {})
        self.assertEqual(llm_review.review(["lumera"], b, FakeLLM(reply="not json")), {})
        self.assertEqual(llm_review.review(["lumera"], b, FakeLLM(reply=self.reply([{"name": "other", "ok": True}]))), {})
        self.assertEqual(llm_review.review(["lumera"], b, FakeLLM(reply=self.reply([{"name": "lumera", "ok": "yes"}]))), {})

    def test_default_off_and_batch_limit(self):
        llm = FakeLLM(self.reply([]))
        j = get_judge(ST, llm=llm)
        j.judge_many([c("lumera")], Brief())
        self.assertEqual(llm.calls, 0)
        names = ["name%s" % chr(97 + i % 26) * 1 for i in range(40)]
        llm_review.review(["abc%s" % "".join(chr(97 + (i // 26) % 26) + chr(97 + i % 26) for _ in [0]) for i in range(40)], Brief(), llm)
        self.assertEqual(llm.calls, 1)      # capped at 30 names -> one prompt

    def test_hard_reject_not_reviewed(self):
        llm = FakeLLM(self.reply([]))
        get_judge(ST, llm=llm).judge_many([c("sexualact")], Brief(), use_llm=True)
        self.assertEqual(llm.calls, 0)


if __name__ == "__main__":
    unittest.main()
