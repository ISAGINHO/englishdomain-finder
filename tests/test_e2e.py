import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import mockserver  # noqa: E402
from englishdomain.db import Database  # noqa: E402

REGISTERED = ["logic", "mind", "axiom", "vector", "matrix", "kernel", "cipher", "signal", "nexus", "quantum"]


def env_for(world, db_path):
    ov = mockserver.mock_config_overrides(world)
    return {"EDF_" + k.upper(): str(v) for k, v in ov.items()} | {"EDF_DB_PATH": db_path, "EDF_UI_DEFAULT_MODE": "classic"}


class RestartTests(unittest.TestCase):
    extra: list = []

    def setUp(self):
        self.world = mockserver.World(registered=[w + ".si" for w in REGISTERED])
        self.srv = mockserver.start(self.world)
        _orig = self.srv.shutdown
        self.addCleanup(lambda: (_orig(), self.srv.server_close()))
        self.db_path = os.path.join(tempfile.mkdtemp(), "e2e.sqlite3")

    def cli(self):
        env = {**os.environ, **env_for(self.world, self.db_path)}
        p = subprocess.run([sys.executable, "-m", "englishdomain.cli", "--json", "--quiet", *self.extra], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_two_separate_processes_never_repeat(self):
        first = self.cli()                      # process 1 ends = application "restart"
        second = self.cli()                     # process 2 starts from the same database file
        d1 = [r["domain"] for r in first["results"]]
        d2 = [r["domain"] for r in second["results"]]
        self.assertEqual((len(d1), len(d2)), (20, 20))
        self.assertTrue(set(d1).isdisjoint(d2), set(d1) & set(d2))
        self.assertEqual(Database(self.db_path).displayed_domains(), set(d1) | set(d2))
        for r in first["results"] + second["results"]:
            self.assertIn(r["domain"], self.world.rdap_requests)        # genuinely RDAP-checked
            self.assertEqual(r["rdap_http_status"], 404)
            self.assertTrue(r["source_url"] and r["definition"])        # verifiable linguistic source
        self.assertEqual(len(self.world.search_log), len(set(self.world.search_log)))
        self.assertEqual(first["stop_reason"], "target_reached")
        self.assertEqual(second["stop_reason"], "target_reached")


    def test_cli_tld_option_and_unsupported_tld(self):
        self.extra = ["--tld", "com", "--target", "5"]
        res = self.cli()
        self.assertTrue(all(r["domain"].endswith(".com") for r in res["results"]))
        self.assertEqual(len(res["results"]), 5)
        env = {**os.environ, **env_for(self.world, self.db_path)}
        p = subprocess.run([sys.executable, "-m", "englishdomain.cli", "--json", "--quiet", "--tld", "org"],
                           cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        out = json.loads(p.stdout)
        self.assertEqual((out["results"], out["stop_reason"]), ([], "rdap_unavailable"))
        self.assertEqual(p.returncode, 2)


class StreamlitUITests(unittest.TestCase):
    def setUp(self):
        from streamlit.testing.v1 import AppTest
        self.AppTest = AppTest
        self.world = mockserver.World(registered=[w + ".si" for w in REGISTERED])
        self.srv = mockserver.start(self.world)
        _orig = self.srv.shutdown
        self.addCleanup(lambda: (_orig(), self.srv.server_close()))
        self.db_path = os.path.join(tempfile.mkdtemp(), "ui.sqlite3")
        self._saved = dict(os.environ)
        os.environ.update(env_for(self.world, self.db_path))
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._saved)))

    def session(self):
        at = self.AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=180)
        at.run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        return at

    def shown(self, at):
        return {c.value for c in at.code if c.value.endswith(".si")}

    def tld_selectbox(self, at):
        return next(box for box in at.selectbox if box.label == "TLD (IANA-advertised RDAP only)")

    def test_selecting_com_and_unusable_tld_message(self):
        at = self.session()
        self.tld_selectbox(at).select("com").run()
        at.button[0].click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        doms = {c.value for c in at.code if c.value.endswith(".com") and "\n" not in c.value}
        self.assertEqual(len(doms), 20)
        at2 = self.session()
        self.tld_selectbox(at2).select("org").run()                   # advertised, but fails its self-test
        at2.button[0].click().run()
        self.assertTrue(any("NO domain was accepted" in w.value for w in at2.warning))
        self.assertEqual({c.value for c in at2.code if c.value.endswith(".org")}, set())

    def test_button_results_and_history_across_restart(self):
        at = self.session()
        self.assertEqual(at.button[0].label, "Find 20 New Domains")
        tld_box = self.tld_selectbox(at)
        self.assertEqual(tld_box.value, "si")                          # default
        self.assertEqual(tld_box.options, [".com", ".net", ".org", ".si"])   # only IANA-advertised, usable
        at.button[0].click().run()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        first = self.shown(at)
        self.assertGreaterEqual(len(first), 20)                       # 20 cards (+ copy-all block)
        self.assertTrue(any("20 of 20" in s.value or "Found 20 of 20" in s.value for s in at.success))
        at2 = self.session()                                          # fresh session = app restart
        at2.button[0].click().run()
        self.assertFalse(at2.exception, [e.value for e in at2.exception])
        second_new = {c.value for c in at2.code if c.value.endswith(".si") and "\n" not in c.value}
        first_single = {d for d in first if "\n" not in d}
        self.assertEqual(len(second_new), 20)
        self.assertTrue(second_new.isdisjoint(first_single))
        self.assertEqual(len(Database(self.db_path).displayed_domains()), 40)


if __name__ == "__main__":
    unittest.main()
