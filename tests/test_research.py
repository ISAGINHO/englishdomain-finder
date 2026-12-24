import dataclasses
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import mockserver  # noqa: E402
from englishdomain.db import Database, now_iso  # noqa: E402
from englishdomain.pipeline import Finder  # noqa: E402
from englishdomain.research import Researcher, classify, manual_links  # noqa: E402
from test_integration import REGISTERED_WORDS, make_env  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def test_priority_rules(self):
        self.assertEqual(classify(0, 2, 2), "unknown")          # no evidence is never 'low'
        self.assertEqual(classify(4, 0, 2), "unknown")          # nothing researched
        self.assertEqual(classify(2, 2, 2), "low")
        self.assertEqual(classify(3, 2, 2), "medium")
        self.assertEqual(classify(5, 2, 2), "high")
        self.assertEqual(classify(6, 1, 2), "medium")           # partial research never says 'high'

    def test_manual_links_are_links_only(self):
        self.assertTrue(all(l["kind"] == "manual" and l["url"].startswith("https://") for l in manual_links("nodus")))


class ResearcherTests(unittest.TestCase):
    def env(self, **kw):
        world, srv, cfg = make_env(**kw)
        self.addCleanup(srv.shutdown)
        return world, cfg, Database(cfg.db_path)

    def test_signals_reasons_and_links(self):
        world, cfg, db = self.env()
        r = Researcher(cfg, db)
        hi, lo, none = r.research_word("vector"), r.research_word("kernel"), r.research_word("axiom")
        self.assertEqual((hi.priority, lo.priority, none.priority), ("high", "low", "unknown"))
        self.assertEqual(hi.status, "ok")
        self.assertIn("12000 stars", hi.reason)
        self.assertTrue(any(l["kind"] == "evidence" and "github.com" in l["url"] for l in hi.links))
        self.assertTrue(any(l["kind"] == "evidence" and "/wikipedia/wiki/" in l["url"] for l in hi.links))
        self.assertIn("No reliable evidence", none.reason)
        self.assertEqual(len([l for l in none.links if l["kind"] == "manual"]), 3)   # manual links even if unknown

    def test_results_are_cached(self):
        world, cfg, db = self.env()
        Researcher(cfg, db).research_word("vector")
        n = len(world.research_requests)
        again = Researcher(cfg, db).research_word("vector")      # new instance, same DB
        self.assertTrue(again.cached)
        self.assertEqual(len(world.research_requests), n)

    def test_failures_mean_unknown_and_retry_later(self):
        world, cfg, db = self.env(research_down=True)
        s = Researcher(cfg, db).research_word("vector")
        self.assertEqual((s.priority, s.status), ("unknown", "failed"))
        world.research_down = False                               # failed results are not cached for the long TTL
        cfg2 = dataclasses.replace(cfg, research_retry_hours=0.0)
        self.assertEqual(Researcher(cfg2, db).research_word("vector").priority, "high")

    def test_github_rate_limit_gives_partial_never_high(self):
        world, cfg, db = self.env(github_rate_limited=True)
        r = Researcher(cfg, db)
        s = r.research_word("vector")
        self.assertEqual(s.status, "partial")
        self.assertNotEqual(s.priority, "high")
        before = len(world.research_requests)
        r.research_word("kernel")
        gh = [p for p in world.research_requests[before:] if "github" in p]
        self.assertEqual(gh, [])                                  # stopped asking GitHub after the limit

    def test_request_budget_is_respected(self):
        world, cfg, db = self.env()
        cfg = dataclasses.replace(cfg, research_max_requests=3)
        got = Researcher(cfg, db).research_words(["vector", "kernel", "logic", "mind"])
        self.assertLessEqual(len(world.research_requests), 3)
        self.assertLess(len(got), 4)


class PipelineIntegrationTests(unittest.TestCase):
    def run_once(self, **kw):
        world, srv, cfg = make_env(registered=[w + ".si" for w in REGISTERED_WORDS], **kw)
        self.addCleanup(srv.shutdown)
        cfg.target = 8
        return world, cfg, Finder(cfg, Database(cfg.db_path)).run()

    def test_research_attached_and_scores_unchanged(self):
        _, cfg_a, a = self.run_once()
        self.assertEqual(a.stop_reason, "target_reached")
        self.assertTrue(all(r["research_priority"] in ("high", "medium", "low", "unknown") for r in a.rows))
        world, srv, cfg_b = make_env(registered=[w + ".si" for w in REGISTERED_WORDS])
        self.addCleanup(srv.shutdown)
        cfg_b.target, cfg_b.research_enabled = 8, False
        b = Finder(cfg_b, Database(cfg_b.db_path)).run()
        self.assertEqual([(r["domain"], r["score"]) for r in a.rows], [(r["domain"], r["score"]) for r in b.rows])
        self.assertEqual(world.research_requests, [])
        self.assertTrue(all(r["research_priority"] is None for r in b.rows))   # not researched -> UI shows unknown

    def test_research_outage_does_not_change_the_workflow(self):
        _, cfg, res = self.run_once(research_down=True)
        self.assertEqual((res.stop_reason, len(res.rows)), ("target_reached", 8))
        self.assertTrue(all(r["research_priority"] == "unknown" for r in res.rows))

    def test_provenance_recorded_without_duplicates(self):
        _, cfg, res = self.run_once()
        db = Database(cfg.db_path)
        w = res.rows[0]["word"]
        src = db.word_sources(w)
        self.assertTrue(src and all(s["source"] == "Wiktionary" for s in src))
        self.assertEqual(len(src), len({s["via"] for s in src}))


class UpgradeTests(unittest.TestCase):
    def test_old_database_keeps_its_data(self):
        path = os.path.join(tempfile.mkdtemp(), "old.sqlite3")
        c = sqlite3.connect(path)
        c.execute("CREATE TABLE displayed (domain TEXT PRIMARY KEY, word TEXT NOT NULL, pos TEXT, definition TEXT, "
                  "source_url TEXT, score REAL NOT NULL, s_linguistic REAL, s_brevity REAL, s_memorability REAL, "
                  "s_brandability REAL, s_spelling REAL, rdap_url TEXT, rdap_http_status INTEGER, "
                  "checked_at TEXT NOT NULL, displayed_at TEXT NOT NULL, run_id INTEGER)")
        c.execute("INSERT INTO displayed(domain,word,score,checked_at,displayed_at) VALUES ('old.si','old',55,'t','t')")
        c.commit(); c.close()
        db = Database(path)                                      # additive migration on open
        rows = db.displayed()
        self.assertEqual([(r["domain"], r["score"], r["research_priority"]) for r in rows], [("old.si", 55.0, None)])
        db.research_put("old", "low", "ok", "x", "[]", "[]")
        self.assertEqual(db.displayed()[0]["research_priority"], "low")


if __name__ == "__main__":
    unittest.main()
