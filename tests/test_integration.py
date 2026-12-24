import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixtures  # noqa: E402
import mockserver  # noqa: E402
from englishdomain.config import Config  # noqa: E402
from englishdomain.db import Database  # noqa: E402
from englishdomain.http import BudgetExceeded, Http, HttpError  # noqa: E402
from englishdomain.pipeline import Finder, Planner  # noqa: E402
from englishdomain.rdap import AVAILABLE, REGISTERED, UNVERIFIED, RdapChecker, RdapUnavailable, supported_tlds  # noqa: E402

REGISTERED_WORDS = ["logic", "mind", "axiom", "vector", "matrix", "kernel", "cipher", "signal", "nexus",
                    "quantum", "photon", "atom", "proton", "orbit", "cosmos"]


def make_env(**world_kw):
    world = mockserver.World(**world_kw)
    srv = mockserver.start(world)
    _orig = srv.shutdown
    srv.shutdown = lambda: (_orig(), srv.server_close())          # close sockets cleanly in cleanup
    tmp = tempfile.mkdtemp()
    cfg = Config(db_path=os.path.join(tmp, "t.sqlite3"), seed=7, **mockserver.mock_config_overrides(world))
    return world, srv, cfg


class RdapTests(unittest.TestCase):
    def test_statuses_retry_and_bootstrap(self):
        world, srv, cfg = make_env(registered=["taken.si"], always_503=["flaky.si"], rate_limit_once=["slow.si"])
        self.addCleanup(srv.shutdown)
        rdap = RdapChecker(cfg, Http(cfg, Database(cfg.db_path)))
        self.assertTrue(rdap.base_url().endswith(f":{world.port}/rdap/"))   # taken from the bootstrap file
        self.assertEqual(rdap.check("taken.si").state, REGISTERED)
        free = rdap.check("freeword.si")
        self.assertEqual((free.state, free.http_status), (AVAILABLE, 404))
        self.assertEqual(rdap.check("slow.si").state, AVAILABLE)            # 429 -> retried -> 404
        self.assertEqual(world.rdap_requests.count("slow.si"), 2)
        flaky = rdap.check("flaky.si")                                       # 503 forever -> never "available"
        self.assertEqual(flaky.state, UNVERIFIED)
        self.assertEqual(world.rdap_requests.count("flaky.si"), cfg.max_retries + 1)

    def test_network_failure_is_unverified_not_available(self):
        cfg = Config(timeout=1.0, backoff_base=0.01, max_retries=1, min_interval=0.0)
        rdap = RdapChecker(cfg, Http(cfg))
        rdap._base = "http://127.0.0.1:1/rdap/"                  # nothing listens there
        res = rdap.check("anything.si")
        self.assertEqual(res.state, UNVERIFIED)
        self.assertIn("network", res.detail)

    def test_preflight_rejects_service_that_404s_everything(self):
        world, srv, cfg = make_env(rdap_always_404=True)
        self.addCleanup(srv.shutdown)
        with self.assertRaises(RdapUnavailable):
            RdapChecker(cfg, Http(cfg)).preflight()

    def test_preflight_ok_and_unsupported_tlds(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        RdapChecker(cfg, Http(cfg)).preflight()
        for tld in ("zz", "nourl", "xn--p1ai", "co.uk"):         # absent / no URL / IDN / invalid
            cfg.tld = tld
            with self.assertRaises(RdapUnavailable, msg=tld):
                RdapChecker(cfg, Http(cfg)).base_url()

    def test_supported_tlds_lists_only_usable_services(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        self.assertEqual(supported_tlds(cfg, Http(cfg)), ["com", "net", "org", "si"])

    def test_inconclusive_preflight_never_reports_available(self):
        world, srv, cfg = make_env()                              # the mock .org service 404s everything
        self.addCleanup(srv.shutdown)
        cfg.tld = "org"
        with self.assertRaises(RdapUnavailable):
            RdapChecker(cfg, Http(cfg)).preflight()
        cfg.tld = "net"                                           # advertised, but the service is unreachable
        with self.assertRaises(RdapUnavailable):
            RdapChecker(cfg, Http(cfg)).preflight()

    def test_check_refuses_wrong_tld(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        with self.assertRaises(ValueError):
            RdapChecker(cfg, Http(cfg)).check("logic.com")

    def test_request_budget(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        cfg.max_http_requests = 2
        http = Http(cfg)
        http.get(cfg.rdap_bootstrap)
        http.get(cfg.rdap_bootstrap)
        with self.assertRaises(BudgetExceeded):
            http.get(cfg.rdap_bootstrap)


class PipelineTests(unittest.TestCase):
    def run_finder(self, cfg, **kw):
        return Finder(cfg, Database(cfg.db_path), **kw).run()

    def test_planner_never_repeats_queries_and_rotates(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        db = Database(cfg.db_path)
        seen, strategies = set(), set()
        p = Planner(cfg, db, __import__("random").Random(3))
        for _ in range(300):
            t = p.next_task()
            self.assertNotIn((t.query, t.offset), seen)
            seen.add((t.query, t.offset))
            strategies.add(t.strategy)
            db.mark_query(t.source, t.strategy, t.query, t.offset, 0)
        self.assertEqual(strategies, {"concept", "prefix", "topic"})
        p2 = Planner(cfg, db, __import__("random").Random(99))     # "restart": different seed, same DB
        for _ in range(200):
            t = p2.next_task()
            self.assertNotIn((t.query, t.offset), seen)

    def test_finds_target_and_every_domain_was_really_checked(self):
        world, srv, cfg = make_env(registered=[w + ".si" for w in REGISTERED_WORDS], always_503=["theory.si"])
        self.addCleanup(srv.shutdown)
        res = self.run_finder(cfg)
        self.assertEqual(res.stop_reason, "target_reached", res.errors)
        self.assertEqual(len(res.rows), 20)
        domains = [r["domain"] for r in res.rows]
        self.assertEqual(len(set(domains)), 20)
        for r in res.rows:
            self.assertIn(r["domain"], world.rdap_requests)                     # genuine RDAP check
            self.assertEqual(r["rdap_http_status"], 404)
            self.assertNotIn(r["domain"], [w + ".si" for w in REGISTERED_WORDS])  # registered excluded
            self.assertNotEqual(r["domain"], "theory.si")                         # unverifiable excluded
            self.assertTrue(r["source_url"].startswith("http"))
            self.assertTrue(r["definition"])
            self.assertTrue(r["checked_at"])
        for bad in ("minds", "signals", "computed", "slurword", "cpu", "teh", "thee", "mina", "paris", "cafe", "latinism"):
            self.assertNotIn(bad + ".si", domains)
        scores = [r["score"] for r in res.rows]
        self.assertEqual(scores, sorted(scores, reverse=True))                   # best first
        self.assertTrue(all(r["domain"].endswith(".si") for r in res.rows))

    def test_two_runs_with_restart_never_repeat(self):
        world, srv, cfg = make_env(registered=[w + ".si" for w in REGISTERED_WORDS])
        self.addCleanup(srv.shutdown)
        first = self.run_finder(cfg)
        # "restart": brand-new Database/Finder/Http objects, different random seed, same file
        cfg.seed = 12345
        searches_before = list(world.search_log)
        second = self.run_finder(cfg)
        d1, d2 = {r["domain"] for r in first.rows}, {r["domain"] for r in second.rows}
        self.assertEqual(len(d1), 20)
        self.assertGreater(len(d2), 0)
        self.assertTrue(d1.isdisjoint(d2), d1 & d2)
        self.assertEqual(len(Database(cfg.db_path).displayed()), len(d1) + len(d2))
        # no (query, offset) was ever sent to the dictionary twice, across both runs
        self.assertEqual(len(world.search_log), len(set(world.search_log)))
        self.assertGreater(len(world.search_log), len(searches_before))

    def test_fewer_than_target_returns_actual_count_without_reuse(self):
        world, srv, cfg = make_env(registered=[w + ".si" for w in REGISTERED_WORDS])
        self.addCleanup(srv.shutdown)
        cfg.target = 200
        cfg.max_rounds, cfg.max_http_requests, cfg.max_seconds = 5000, 30000, 300
        a = self.run_finder(cfg)
        self.assertLess(len(a.rows), 200)
        self.assertEqual(a.stop_reason, "search_space_exhausted")
        b = self.run_finder(cfg)                                   # nothing new exists
        self.assertEqual(len(b.rows), 0)
        self.assertEqual(len(Database(cfg.db_path).displayed()), len(a.rows))

    def test_dictionary_outage_reported_honestly(self):
        world, srv, cfg = make_env(wiktionary_down=True)
        self.addCleanup(srv.shutdown)
        cfg.max_retries = 1
        res = self.run_finder(cfg)
        self.assertEqual(res.rows, [])
        self.assertEqual(res.stop_reason, "source_failure")
        self.assertTrue(any("discovery failed" in e for e in res.errors))
        self.assertEqual(Database(cfg.db_path).displayed(), [])

    def test_broken_rdap_blocks_everything(self):
        world, srv, cfg = make_env(rdap_always_404=True)
        self.addCleanup(srv.shutdown)
        res = self.run_finder(cfg)
        self.assertEqual((res.rows, res.stop_reason), ([], "rdap_unavailable"))
        self.assertEqual(world.api_requests, [])                  # did not even waste dictionary calls

    def test_request_budget_stops_the_run(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        cfg.max_http_requests = 12
        res = self.run_finder(cfg)
        self.assertEqual(res.stop_reason, "request_budget")
        self.assertLessEqual(world.rdap_requests.__len__() + len(world.api_requests), 12)

    def test_scores_and_breakdown_stored(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        res = self.run_finder(cfg)
        for r in res.rows:
            self.assertTrue(0 <= r["score"] <= 100)
            self.assertTrue(r["source_url"].endswith("#English"))
            self.assertIsNotNone(r["s_linguistic"])

    def test_registered_domain_is_not_rechecked_every_run(self):
        world, srv, cfg = make_env(registered=["logic.si"])
        self.addCleanup(srv.shutdown)
        self.run_finder(cfg)
        self.run_finder(cfg)
        self.assertEqual(world.rdap_requests.count("logic.si"), 1)


class MultiTldTests(unittest.TestCase):
    def run_finder(self, cfg):
        return Finder(cfg, Database(cfg.db_path)).run()

    def test_com_run_uses_com_service_and_excludes_registered(self):
        world, srv, cfg = make_env(registered=["theory.com", "pattern.com"])
        self.addCleanup(srv.shutdown)
        cfg.tld = "com"
        res = self.run_finder(cfg)
        self.assertEqual((res.stop_reason, len(res.rows)), ("target_reached", 20))
        for r in res.rows:
            self.assertTrue(r["domain"].endswith(".com"))
            self.assertEqual(world.rdap_services[r["domain"]], "rdap-com")   # asked the .com registry
            self.assertNotIn(r["domain"], ("theory.com", "pattern.com"))
        self.assertFalse(any(d.endswith(".si") for d in world.rdap_requests))

    def test_same_word_can_be_shown_once_per_tld(self):
        world, srv, cfg = make_env()
        self.addCleanup(srv.shutdown)
        a = self.run_finder(cfg)                      # .si
        cfg.tld = "com"
        b = self.run_finder(cfg)                      # same database, other TLD
        self.assertEqual((len(a.rows), len(b.rows)), (20, 20))
        self.assertTrue({r["word"] for r in a.rows} & {r["word"] for r in b.rows})   # words may repeat...
        doms = Database(cfg.db_path).displayed_domains()
        self.assertEqual(len(doms), 40)                                               # ...domains never do
        c = self.run_finder(cfg)
        self.assertTrue({r["domain"] for r in c.rows}.isdisjoint(doms))

    def test_unsupported_or_inconclusive_tld_accepts_nothing(self):
        for tld in ("zz", "nourl", "org", "net", "bad.tld"):
            world, srv, cfg = make_env()
            self.addCleanup(srv.shutdown)
            cfg.tld = tld
            res = self.run_finder(cfg)
            self.assertEqual((res.rows, res.stop_reason), ([], "rdap_unavailable"), tld)
            self.assertEqual(world.api_requests, [], tld)           # no dictionary work wasted
            self.assertEqual(Database(cfg.db_path).displayed(), [], tld)

    def test_rdap_error_statuses_are_unverified_not_available(self):
        world, srv, cfg = make_env(always_503=["theory.si"])
        self.addCleanup(srv.shutdown)
        cfg.target, cfg.max_rounds, cfg.max_http_requests, cfg.max_seconds = 200, 5000, 30000, 300
        res = self.run_finder(cfg)                                  # exhaust the space: theory.si is tried
        self.assertNotIn("theory.si", [r["domain"] for r in res.rows])
        with Database(cfg.db_path).conn() as c:
            row = c.execute("SELECT status FROM candidates WHERE domain='theory.si'").fetchone()
        self.assertEqual(row["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
