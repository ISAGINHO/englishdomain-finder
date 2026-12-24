import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from englishdomain.avail import get_checker                       # noqa: E402
from englishdomain.avail.settings import AvailSettings           # noqa: E402
from englishdomain.config import Config                          # noqa: E402
from englishdomain.db import Database                            # noqa: E402
from englishdomain.http import Http                              # noqa: E402
from mock_dns import MockDns, MockRdap                           # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, rdap, dns, **kw):
        cfg = Config(db_path=os.path.join(self.tmp.name, "t.sqlite3"), rdap_bootstrap=rdap.bootstrap, tld="si",
                     min_interval=0.0, backoff_base=0.001, max_retries=1, timeout=5.0, **kw)
        db = Database(cfg.db_path)
        http = Http(cfg, db)
        s = AvailSettings.from_env(dns_servers=dns.server if dns else "", dns_timeout=0.5, dns_retries=1,
                                   rate_floor_interval=0.001, rate_ceiling_interval=0.05, workers=8,
                                   dns_enabled=dns is not None)
        from englishdomain.avail.checker import StagedChecker
        return StagedChecker(cfg, http, db, s), http, db


class FunnelTests(Base):
    def test_dns_registered_skips_rdap_and_nx_goes_to_rdap(self):
        reg = {f"reg{i}.si" for i in range(40)}
        free = [f"free{i}.si" for i in range(10)]
        with MockRdap(registered=reg) as rd, MockDns(registered=reg) as dns:
            ch, _, _ = self.make(rd, dns)
            ch.preflight("si")
            rd.calls.clear()
            res = ch.check_many(sorted(reg) + free)
        by = {r.domain: r for r in res}
        self.assertTrue(all(by[d].state == "registered" and by[d].method == "dns" for d in reg))
        self.assertTrue(all(by[d].state == "available" and by[d].method == "rdap" for d in free))
        self.assertEqual(sorted(rd.calls), sorted(free))             # registered never hit RDAP
        self.assertEqual(ch.stats()["dns_saved_calls"], 40)

    def test_lying_resolver_disables_dns_stage(self):
        reg = {"taken1.si", "taken2.si"}
        with MockRdap(registered=reg) as rd, MockDns(registered=reg, lie_nxdomain=True) as dns:
            ch, _, _ = self.make(rd, dns)
            res = ch.check_many(["taken1.si", "taken2.si", "open1.si"])
        self.assertEqual([r.state for r in res], ["registered", "registered", "available"])
        self.assertTrue(all(r.method == "rdap" for r in res))
        self.assertFalse(ch.stats()["dns_stage"]["si"][0])

    def test_hijacking_resolver_disables_dns_stage(self):
        with MockRdap() as rd, MockDns(hijack=True) as dns:
            ch, _, _ = self.make(rd, dns)
            res = ch.check_many(["open1.si"])
        self.assertEqual((res[0].state, res[0].method), ("available", "rdap"))

    def test_dns_servfail_is_unknown_and_goes_to_rdap(self):
        with MockRdap() as rd, MockDns(servfail={"odd.si"}) as dns:
            ch, _, _ = self.make(rd, dns)
            res = ch.check_many(["odd.si"])
        self.assertEqual((res[0].state, res[0].method), ("available", "rdap"))

    def test_rate_limit_is_unverified_never_available(self):
        with MockRdap(rate_limited={"slow.si"}) as rd, MockDns() as dns:
            ch, http, _ = self.make(rd, dns)
            before = ch.rate.slowdowns
            res = ch.check_many(["slow.si", "fine.si"])
        self.assertEqual(res[0].state, "unverified")
        self.assertNotEqual(res[0].state, "available")
        self.assertEqual(res[1].state, "available")
        self.assertGreater(ch.rate.slowdowns, before)

    def test_order_duplicates_and_bad_input(self):
        with MockRdap(registered={"a.si"}) as rd:
            ch, _, _ = self.make(rd, None)
            inp = ["b.si", "a.si", "b.si", "x.com", "", "A.SI"]
            res = ch.check_many(inp)
        self.assertEqual([r.domain for r in res], ["b.si", "a.si", "b.si", "x.com", "", "a.si"])
        self.assertEqual([r.state for r in res], ["available", "registered", "available", "unverified",
                                                  "unverified", "registered"])
        self.assertEqual(rd.calls.count("b.si"), 1)

    def test_cache_rules(self):
        reg = {"held.si"}
        with MockRdap(registered=reg) as rd:
            ch, _, _ = self.make(rd, None)
            ch.check_many(["held.si", "open.si"])
            rd.calls.clear()
            res = ch.check_many(["held.si", "open.si"])
        self.assertEqual((res[0].state, res[0].method), ("registered", "cache"))
        self.assertEqual((res[1].state, res[1].method), ("available", "rdap"))   # available never from cache
        self.assertEqual(rd.calls, ["open.si"])

    def test_500_domains_fast(self):
        reg = {f"r{i}.si" for i in range(460)}
        names = sorted(reg) + [f"f{i}.si" for i in range(40)]
        with MockRdap(registered=reg) as rd, MockDns(registered=reg) as dns:
            ch, _, _ = self.make(rd, dns)
            t = time.time()
            res = ch.check_many(names)
            dt = time.time() - t
        self.assertEqual(sum(r.state == "available" for r in res), 40)
        self.assertLess(dt, 8.0)

    def test_works_without_dnspython(self):
        import englishdomain.avail.dns as d
        be = d.make_backend(["127.0.0.1:9"], 0.1, 0, 4, use_dnspython=False)
        self.assertEqual(be.name, "stdlib")
        reg = {"held.si"}
        with MockRdap(registered=reg) as rd, MockDns(registered=reg) as dns:
            ch, _, _ = self.make(rd, dns)
            ch.s.use_dnspython = False
            res = ch.check_many(["held.si"])
        self.assertEqual((res[0].state, res[0].method), ("registered", "dns"))

    def test_dnspython_backend_when_installed(self):
        try:
            import dns.resolver  # noqa: F401
        except ImportError:
            self.skipTest("dnspython not installed")
        import englishdomain.avail.dns as d
        with MockDns(registered={"held.si"}) as dns:
            be = d.make_backend([dns.server], 1.0, 1, 4, True)
            self.assertEqual(be.name, "dnspython")
            self.assertEqual(be.query_ns("held.si"), "delegated")
            self.assertEqual(be.query_ns("nope.si"), "nxdomain")


if __name__ == "__main__":
    unittest.main()
