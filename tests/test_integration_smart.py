"""Integration wiring tests (offline): real SmartEngine + real collaborators against local mock RDAP/DNS."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from bench_world import HashWorld                                  # noqa: E402
from mock_dns import MockDns, MockRdap                             # noqa: E402

from englishdomain.config import Config                            # noqa: E402
from englishdomain.contracts import Brief, Candidate               # noqa: E402
from englishdomain.db import Database                              # noqa: E402
from englishdomain.integration import shared_filter                # noqa: E402
from englishdomain.ui import engine_factory                        # noqa: E402


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "i.sqlite3")

    def test_database_init_creates_avail_tables(self):
        db = Database(self.db_path)
        with db.conn() as c:
            names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"avail_seen", "avail_feedback", "avail_cache"} <= names)

    def test_smart_run_end_to_end_and_feedback(self):
        world = HashWorld()
        with MockRdap() as rd, MockDns() as dns, mock.patch.dict(os.environ, {
                "EDF_AVAIL_DNS_SERVERS": dns.server, "EDF_AVAIL_DNS_TIMEOUT": "0.5", "EDF_LEX_USE_NETWORK": "0"}):
            rd.registered = dns.registered = world
            cfg = Config(db_path=self.db_path, rdap_bootstrap=rd.bootstrap, tld="si", min_interval=0.0,
                         backoff_base=0.001, max_retries=1, timeout=5.0, target=3, seed=1, research_enabled=False)
            db = Database(self.db_path)
            events = []
            eng = engine_factory.build_engine(cfg, db, Brief(text="short AI names", themes=("ai_tech",)), events.append, None)
            self.assertFalse(engine_factory.is_demo(eng))
            res = eng.run()
        self.assertEqual(res.stop_reason, "target_reached")
        self.assertGreaterEqual(len(res.rows), 3)
        self.assertTrue(all(world.is_free(r["domain"]) for r in res.rows))     # shown == apparently unregistered
        self.assertTrue(any(e.get("type") == "done" for e in events))
        domain = res.rows[0]["domain"]
        engine_factory.build_feedback_cb(db, eng)(domain, "like")
        self.assertTrue(any(f["domain"] == domain and f["signal"] == "like" for f in eng.store.feedback()))
        st = eng.checker_stats()
        self.assertGreater(st["dns"], 0)                                          # DNS pre-filter ran
        self.assertGreater(st["dns_saved_calls"], 0)                              # and saved RDAP calls

    def test_shared_filter_drops_twins_and_inflected_dictionary_forms(self):
        class G:
            id, family = "g", "dictionary"
            def stream(self, ctx):
                yield Candidate("matera", "g", "clip")
                yield Candidate("matero", "g", "clip")                      # edit-1 neighbour of matera
                yield Candidate("motors", "g", "dictionary", meta={"tier": 2})
                yield Candidate("lumen", "g", "dictionary", meta={"tier": 0})
        out = [c.name for c in shared_filter([G()])[0].stream(None)]
        self.assertEqual(out, ["matera", "lumen"])


if __name__ == "__main__":
    unittest.main()
