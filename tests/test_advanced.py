"""Offline tests for the optional advanced search and the Wiktionary rate-limit handling.
No internet: a tiny local HTTP server and fake sleeps stand in for Wiktionary."""
import os
import random
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from englishdomain import names  # noqa: E402
from englishdomain.config import Config  # noqa: E402
from englishdomain.db import Database  # noqa: E402
from englishdomain.http import Http, HttpError, parse_retry_after  # noqa: E402
from englishdomain.scoring import breakdown, research_rank, score_generated  # noqa: E402
from englishdomain.wiktionary import WiktionarySource, recent_evidence  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    plan: list = []

    def do_GET(self):
        status, headers = type(self).plan.pop(0) if type(self).plan else (200, {})
        body = b"{}"
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _server(plan):
    handler = type("H", (_Handler,), {"plan": list(plan)})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class RetryAfterTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_retry_after("7"), 7.0)
        self.assertEqual(parse_retry_after(" 2.5 "), 2.5)
        self.assertIsNone(parse_retry_after(None))
        self.assertIsNone(parse_retry_after("soon"))
        self.assertIsNone(parse_retry_after("-3"))
        self.assertEqual(parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)   # date in the past


class WiktionaryRateLimitTests(unittest.TestCase):
    def _http(self, plan, **cfg_over):
        srv = _server(plan)
        self.addCleanup(srv.shutdown)
        cfg = Config(wiktionary_api=f"http://127.0.0.1:{srv.server_address[1]}/w/api.php",
                     wiktionary_interval=0.0, min_interval=0.0, max_retries=3, **cfg_over)
        sleeps: list[float] = []
        http = Http(cfg, sleep=sleeps.append)
        WiktionarySource(cfg, http)
        return cfg, http, sleeps

    def test_waits_five_seconds_without_header_and_honours_retry_after(self):
        cfg, http, sleeps = self._http([(429, {}), (429, {"Retry-After": "2"}), (200, {})])
        self.assertEqual(http.get(cfg.wiktionary_api).status, 200)
        self.assertEqual(sleeps, [5.0, 2.0])
        self.assertEqual(http.rate_limit_events, 2)

    def test_persistent_429_is_reported_as_rate_limited(self):
        cfg, http, sleeps = self._http([(429, {"Retry-After": "1"})] * 4)
        with self.assertRaises(HttpError) as cm:
            http.get(cfg.wiktionary_api)
        self.assertEqual(cm.exception.kind, "rate_limited")
        self.assertEqual(cm.exception.retry_after, 1.0)

    def test_very_long_retry_after_is_reported_not_slept_through(self):
        cfg, http, sleeps = self._http([(429, {"Retry-After": "3600"})])
        with self.assertRaises(HttpError) as cm:
            http.get(cfg.wiktionary_api)
        self.assertEqual(cm.exception.kind, "rate_limited")
        self.assertEqual(sleeps, [])


class EvidenceTests(unittest.TestCase):
    def test_recent_requires_entry_evidence(self):
        dated = "==English==\n===Etymology===\nCoined in 2019 by a developer.\n===Noun===\n# A thing.\n"
        old = "==English==\n===Etymology===\nFirst attested in 1650.\n===Noun===\n# A thing.\n"
        label = "==English==\n===Noun===\n# {{lb|en|informal|neologism}} A thing.\n"
        self.assertEqual(recent_evidence(dated)["year"], 2019)
        self.assertIsNone(recent_evidence(old))
        self.assertEqual(recent_evidence(label)["kind"], "label")
        self.assertIsNone(recent_evidence(None))


class GeneratedNameTests(unittest.TestCase):
    def test_invented_names_are_pronounceable_labelled_and_in_range(self):
        ideas = names.generate_invented(random.Random(1), "ai_tech", 4, 8, 60)
        self.assertTrue(ideas)
        for i in ideas:
            self.assertTrue(names.pronounceable(i.name))
            self.assertTrue(4 <= len(i.name) <= 8)
            self.assertEqual(i.kind, "invented")
            self.assertIn("not a dictionary word", i.origin)

    def test_generated_names_get_no_dictionary_credit(self):
        sc = score_generated("zorix", "invented")
        self.assertLessEqual(sc.linguistic, 50.0)

    def test_blocked_fragments_never_offered(self):
        self.assertFalse(names.pronounceable("shitora"))


class ScoringAndPreferenceTests(unittest.TestCase):
    def test_breakdown_points_add_up_to_score(self):
        row = {"score": 80.0, "s_linguistic": 90.0, "s_brevity": 85.0, "s_memorability": 70.0,
               "s_brandability": 60.0, "s_spelling": 100.0}
        pts = sum(b["points"] for b in breakdown(row))
        self.assertAlmostEqual(pts, 0.3 * 90 + 0.2 * 85 + 0.2 * 70 + 0.2 * 60 + 0.1 * 100, delta=0.3)

    def test_research_rank_is_an_ordering_aid_only(self):
        base = {"score": 70.0}
        self.assertEqual(research_rank(base), 70.0)
        self.assertEqual(research_rank({**base, "research_priority": "high"}), 76.0)

    def test_preferences_need_three_watchlist_items(self):
        d = tempfile.mkdtemp()
        db = Database(os.path.join(d, "t.sqlite3"))
        self.assertFalse(names.build_preferences(db).active)


class MigrationTests(unittest.TestCase):
    def test_v3_migration_backs_up_and_keeps_rows(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "t.sqlite3")
        db = Database(path)
        db.insert_displayed({"domain": "logic.si", "word": "logic", "score": 80.0, "checked_at": "x",
                             "displayed_at": "x"})
        c = sqlite3.connect(path)
        c.execute("DROP TABLE displayed_meta")
        c.execute("DROP TABLE word_traits")
        c.commit()
        c.close()
        db2 = Database(path)                                           # old (v2) database opened by new code
        self.assertTrue(any(f.startswith("t.sqlite3.pre-v3-") for f in os.listdir(d)))
        self.assertEqual([r["domain"] for r in db2.displayed()], ["logic.si"])


if __name__ == "__main__":
    unittest.main()
