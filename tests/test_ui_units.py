import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fakes_ui  # noqa: E402
from englishdomain.config import Config  # noqa: E402
from englishdomain.contracts import Brief, LLMError  # noqa: E402
from englishdomain.db import Database  # noqa: E402
from englishdomain.ui import cli_smart, engine_factory, helpers, llm_clients, store  # noqa: E402
from englishdomain.ui.runner import HuntRunner  # noqa: E402

SECRET = "test-key-placeholder"


def make_db():
    return Database(os.path.join(tempfile.mkdtemp(), "ui.sqlite3"))


def run_engine(cls, target=5, **kw):
    cfg = Config()
    cfg.target = target
    r = HuntRunner.create(lambda emit: cls(cfg, None, Brief(), emit, None, **kw), target=target, secrets=(SECRET,))
    return r.start()


class HelperTests(unittest.TestCase):
    def test_build_brief_and_free_themes(self):
        b = helpers.build_brief("x", ["ai_tech"], "Deep sea, poetry", ["short"], 9, 4, ".SI", "War, death")
        self.assertEqual((b.min_len, b.max_len, b.tld), (4, 9, "si"))
        self.assertEqual(b.themes, ("ai_tech", "deep_sea", "poetry"))
        self.assertEqual(b.avoid, ("war", "death"))
        self.assertEqual(b.quality_floor, 60.0)

    def test_redact_and_normalize_are_safe(self):
        self.assertNotIn(SECRET, helpers.redact(f"x {SECRET} y", (SECRET,)))
        self.assertNotIn("sk-ant-abcdefghijk", helpers.redact("k sk-ant-abcdefghijk"))
        r = helpers.normalize_row({"domain": "a.si", "score": None, "flags": "x|y", "s_spelling": 80})
        self.assertEqual((r["score"], r["flags"], r["parts"]), (0.0, ["x", "y"], {"spelling": 80}))
        self.assertEqual(helpers.normalize_row(None)["domain"], "")

    def test_csv_has_no_settings_and_trend(self):
        csv_text = helpers.smart_csv([{"domain": "a.si", "score": 70, "reasons": ["+ ok"], "parts": {"x": 1}}])
        self.assertIn("a.si", csv_text)
        self.assertEqual(helpers.trend([0.1, 0.1, 0.5]), "▲")
        self.assertEqual(helpers.trend([0.5]), "•")

    def test_diagnostics_helpers(self):
        names = {p["package"] for p in helpers.packages_status()}
        self.assertEqual(names, set(helpers.OPTIONAL_PACKAGES))
        info = helpers.db_overview(make_db())
        self.assertIn("runs", info["tables"])


class StoreTests(unittest.TestCase):
    def test_hunt_roundtrip_and_feedback(self):
        db = make_db()
        self.assertIsNone(store.last_hunt(db))
        brief = Brief(text="t", themes=("ai_tech",), style=("short",), avoid=("war",))
        self.assertGreater(store.save_hunt(db, brief, 7, 42, "user_stop", [{"domain": "a.si"}]), 0)
        last = store.last_hunt(db)
        self.assertEqual((last["brief"], last["target"], last["stop_reason"]), (brief, 7, "user_stop"))
        store.record_feedback(db, "a.si", "like")
        self.assertEqual([(f["domain"], f["signal"]) for f in store.feedback_rows(db)], [("a.si", "like")])


class RunnerTests(unittest.TestCase):
    def test_full_run_collects_state(self):
        r = run_engine(fakes_ui.FakeEngine, 5)
        self.assertTrue(r.join(10))
        r.drain()
        self.assertEqual((r.stop_reason(), len(r.rows()), len(r.found)), ("target_reached", 5, 5))
        self.assertEqual(r.funnel["shown"], 5)
        self.assertEqual(r.done["msg"], "target_reached")
        self.assertTrue(r.arm_rows() and r.finished)

    def test_stop_ends_with_user_stop(self):
        r = run_engine(fakes_ui.FakeEngine, 100, delay=0.02)
        r.stop()
        self.assertTrue(r.join(10))
        r.drain()
        self.assertEqual(r.stop_reason(), "user_stop")

    def test_thread_crash_is_an_error_not_a_blank(self):
        r = run_engine(fakes_ui.FakeEngine, 10, crash_after=2)
        self.assertTrue(r.join(10))
        r.drain()
        self.assertEqual(r.stop_reason(), "crashed")
        self.assertTrue(any("crashed on purpose" in e for e in r.errors))

    def test_secret_never_reaches_state(self):
        fakes_ui.LeakyEngine.secret = SECRET
        r = run_engine(fakes_ui.LeakyEngine, 2)
        r.join(10)
        r.drain()
        self.assertNotIn(SECRET, json.dumps([r.feed, r.errors]))

    def test_full_queue_never_blocks_the_engine(self):
        from englishdomain.ui.settings import UiSettings
        r = HuntRunner(None, settings=UiSettings(queue_max=3))
        for i in range(50):
            r.emit({"type": "status", "msg": str(i)})
        r.drain()
        self.assertEqual(r.feed[-1], "49")


class LlmTests(unittest.TestCase):
    def test_null_and_factory(self):
        n = llm_clients.make_llm("none")
        self.assertFalse(n.available)
        self.assertTrue(llm_clients.test_connection(n)[0])
        with mock.patch.dict(os.environ, {"EDF_UI_FORCE_DEMO": "1"}):
            self.assertIsInstance(engine_factory.build_engine(Config(), None, Brief(), lambda e: None, n), fakes_ui.FakeEngine)
        with self.assertRaises(LLMError):
            n.complete("x")

    def test_three_providers_against_mock_server(self):
        ai = fakes_ui.MockAI()
        self.addCleanup(ai.close)
        for prov, hdr in (("ollama", None), ("openai", "Authorization"), ("anthropic", "x-api-key")):
            llm = llm_clients.make_llm(prov, ai.url, "m", SECRET if hdr else "")
            ok, msg = llm_clients.test_connection(llm)
            self.assertTrue(ok, msg)
            self.assertNotIn(SECRET, msg + repr(llm))
            if hdr:
                sent = {k.lower(): v for k, v in ai.requests[-1]["headers"].items()}
                self.assertIn(SECRET, sent.get(hdr.lower(), ""))        # sent only to the provider

    def test_failure_message_hides_key(self):
        ai = fakes_ui.MockAI(status=401)
        self.addCleanup(ai.close)
        ok, msg = llm_clients.test_connection(llm_clients.make_llm("openai", ai.url, "m", SECRET))
        self.assertFalse(ok)
        self.assertNotIn(SECRET, msg)
        ok, msg = llm_clients.test_connection(llm_clients.make_llm("ollama", "http://127.0.0.1:9", "m"))
        self.assertFalse(ok)                                   # Ollama not running: a clear failure, not a crash

    def test_env_key_only_from_environment(self):
        os.environ["EDF_LLM_API_KEY"] = SECRET
        try:
            self.assertEqual(llm_clients.env_key("openai"), SECRET)
            self.assertEqual(llm_clients.env_key("ollama"), "")
        finally:
            del os.environ["EDF_LLM_API_KEY"]


class CliSmartTests(unittest.TestCase):
    def setUp(self):
        os.environ["EDF_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "cli.sqlite3")
        self.addCleanup(os.environ.pop, "EDF_DB_PATH", None)
        os.environ["EDF_UI_FORCE_DEMO"] = "1"                       # real wiring: tests/test_integration_smart.py
        self.addCleanup(os.environ.pop, "EDF_UI_FORCE_DEMO", None)

    def call(self, argv, build=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli_smart.main(argv, **({"build": build} if build else {}))
        return code, out.getvalue(), err.getvalue()

    def test_target_reached_json(self):
        code, out, err = self.call(["--brief", "short classical AI names", "--target", "4", "--tld", "si",
                                    "--quality", "60", "--llm", "none", "--json", "--quiet"])
        data = json.loads(out)
        self.assertEqual((code, data["stop_reason"], data["found"], data["demo"]), (0, "target_reached", 4, True))
        self.assertEqual(data["funnel"]["shown"], 4)
        self.assertTrue(all(r["domain"].endswith(".si") for r in data["results"]))
        self.assertIn("Demo engine", err)

    def test_text_output_shows_funnel(self):
        code, out, _ = self.call(["--target", "2", "--quiet"])
        self.assertEqual(code, 0)
        self.assertIn("Funnel:", out)

    def test_stopped_early_is_2_and_errors_are_1(self):
        short = lambda cfg, db, brief, p, llm: fakes_ui.FakeEngine(cfg, db, brief, p, llm, rounds=2)
        self.assertEqual(self.call(["--target", "50", "--quiet"], short)[0], 2)
        boom = lambda *a: (_ for _ in ()).throw(RuntimeError("nope"))
        self.assertEqual(self.call(["--quiet"], boom)[0], 1)
        self.assertEqual(self.call(["--min-len", "9", "--max-len", "3"])[0], 1)
        with self.assertRaises(SystemExit) as cm:
            self.call(["--llm", "bogus"])
        self.assertEqual(cm.exception.code, 1)

    def test_classic_cli_is_unchanged(self):
        from englishdomain import cli
        with self.assertRaises(SystemExit) as cm, redirect_stdout(io.StringIO()):
            cli.main(["--help"])
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
