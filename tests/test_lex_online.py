import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from englishdomain.contracts import Morpheme
from englishdomain.db import Database
from englishdomain.lex import get_lexicon
from fakes_lex import FakeHttp, datamuse_route


def wik(url, p):
    return "wiktionary" in url


class OnlineTests(unittest.TestCase):
    def test_datamuse_neighbors_enrich_and_cache(self):
        http = FakeHttp({datamuse_route({"robot": ["computer", "murderer", "xq1"]}):
                         [{"word": "computer"}, {"word": "machine"}, {"word": "murder"}, {"word": "xq1"}]})
        with tempfile.TemporaryDirectory() as d:
            db = Database(os.path.join(d, "t.sqlite3"))
            lx = get_lexicon(db=db, http=http)
            nb = lx.neighbors("robot", limit=50)
            self.assertIn("computer", nb)
            self.assertNotIn("murder", nb)
            self.assertNotIn("xq1", nb)
            n = len(http.calls)
            http.fail = True                       # served from lex_cache now
            self.assertIn("computer", get_lexicon(db=db, http=http).neighbors("robot", limit=50))
            self.assertEqual(len(http.calls), n)

    def test_network_failure_is_soft(self):
        lx = get_lexicon(http=FakeHttp(fail=True))
        self.assertTrue(lx.neighbors("mind"))
        self.assertTrue(lx.expand_theme("robot"))
        r = lx.harvest(limit=5)
        self.assertEqual(r["learned"], 0)

    def test_learn_persists_and_merges(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.sqlite3")
            lx = get_lexicon(db=Database(path))
            base = len(lx.morphemes())
            lx.learn([Morpheme("zorbix", "root", "test root", "other", ("ai_tech",), 0.0, "llm"),
                      Morpheme("murder", "root", "bad", "other"),      # negative -> refused
                      Morpheme("Bad1", "root", "bad", "other")])        # invalid -> refused
            self.assertEqual(len(lx.morphemes()), base + 1)
            lx2 = get_lexicon(db=Database(path))
            self.assertIn("zorbix", {m.text for m in lx2.morphemes(themes=("ai_tech",))})
            self.assertNotIn("murder", {m.text for m in lx2.morphemes()})

    def test_harvest_wiktionary(self):
        def route(url, p):
            return "wiktionary" in url
        calls = {"n": 0}

        class H(FakeHttp):
            def get(self, url, params=None, **kw):
                self.calls.append((url, params))
                import json
                from types import SimpleNamespace
                p = params or {}
                if p.get("list") == "categorymembers":
                    body = {"query": {"categorymembers": [{"title": "zeta-"}, {"title": "-ology"}, {"title": "-xyzolo"},
                                                          {"title": "Template:foo"}, {"title": "kappa-"}]}} \
                        if "prefixes" in p["cmtitle"] or "suffixes" in p["cmtitle"] else {"query": {"categorymembers": []}}
                else:
                    titles = p["titles"].split("|")
                    pages = {str(i): {"title": t, "categoryinfo": {"pages": 40 if "zeta" in t or "ology" in t else 3}}
                             for i, t in enumerate(titles)}
                    body = {"query": {"pages": pages}}
                return SimpleNamespace(status=200, body=json.dumps(body), headers={}, from_cache=False, url=url)

        lx = get_lexicon(http=H(None))
        before = {m.text for m in lx.morphemes()}
        r = lx.harvest(limit=10)
        after = {m.text: m for m in lx.morphemes()}
        self.assertGreaterEqual(r["learned"], 1, r)
        new = set(after) - before
        self.assertTrue(new <= {"zeta", "ology", "xyzolo", "kappa"})
        self.assertTrue(all(after[t].source == "wiktionary" for t in new))
        self.assertNotIn("kappa" if "kappa" not in before else "zzz", new)   # only 3 words -> no evidence

    def test_thread_safety(self):
        lx = get_lexicon()
        errs = []

        def work():
            try:
                for _ in range(10):
                    lx.segment("neuronexus"); lx.morphemes(themes=("ai_tech",), limit=5)
                    lx.expand_theme("quantum music"); lx.neighbors("mind"); lx.syllables("logic")
            except Exception as e:      # pragma: no cover
                errs.append(e)
        ts = [threading.Thread(target=work) for _ in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
