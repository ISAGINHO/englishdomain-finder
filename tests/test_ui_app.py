"""Streamlit AppTest checks for both modes (offline: the IANA list fails fast, the demo engine is used)."""
import glob
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import fakes_ui  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from englishdomain.ui import smart_page  # noqa: E402

APP = os.path.join(ROOT, "app.py")
SECRET = "test-key-placeholder"


def page_text(at) -> str:
    parts = []
    for coll in (at.markdown, at.caption, at.error, at.warning, at.success, at.info, at.code):
        parts += [str(e.value) for e in coll]
    return "\n".join(parts)


class AppBase(unittest.TestCase):
    env = {}

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "app.sqlite3")
        env = {"EDF_DB_PATH": self.db, "EDF_RDAP_BOOTSTRAP": "http://127.0.0.1:9/none", "EDF_TARGET": "6",
               "EDF_UI_FAKE_DELAY": "0", "EDF_UI_DEFAULT_MODE": "smart", "EDF_UI_FORCE_DEMO": "1", **self.env}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def boot(self):
        return AppTest.from_file(APP, default_timeout=60).run()

    def start_and_finish(self, at):
        at.button(key="sm_start").click().run()
        runner = at.session_state["smart_runner"]
        self.assertTrue(runner.join(20))
        return at.run(), runner


class BootTests(AppBase):
    def test_smart_is_default_and_both_modes_boot(self):
        at = self.boot()
        self.assertFalse(at.exception)
        self.assertEqual(at.radio(key="app_mode").value, "Smart hunt")
        labels = [b.label for b in at.button]
        self.assertTrue({"▶ Start hunt", "■ Stop", "↻ Resume last hunt", "Test connection"} <= set(labels))
        self.assertIn("Demo engine", page_text(at))                      # visible banner
        at.radio(key="app_mode").set_value("Classic").run()
        self.assertFalse(at.exception)
        self.assertTrue(any("Find" in b.label and "New Domains" in b.label for b in at.button))


class DefaultModeTests(AppBase):
    def test_default_mode_switch(self):
        with mock.patch.dict(os.environ, {"EDF_UI_DEFAULT_MODE": "classic"}):
            self.assertEqual(self.boot().radio(key="app_mode").value, "Classic")
        with mock.patch.dict(os.environ, {"EDF_UI_DEFAULT_MODE": "auto"}):
            expect = "Smart hunt" if smart_page.smart_modules_present() else "Classic"
            self.assertEqual(self.boot().radio(key="app_mode").value, expect)


class SmartRunTests(AppBase):
    def test_full_run_shows_funnel_cards_and_done(self):
        at = self.boot()
        at.text_area(key="sm_brief").set_value("short classical AI names").run()
        at, runner = self.start_and_finish(at)
        self.assertFalse(at.exception)
        self.assertEqual(runner.stop_reason(), "target_reached")
        self.assertEqual(runner.funnel["shown"], 6)
        self.assertEqual(sum(1 for b in at.button if b.label.startswith("👍")), 6)
        self.assertIn("Target reached. Found 6 of 6.", page_text(at))
        self.assertTrue(at.get("download_button"))
        at.run()
        self.assertFalse(at.exception)

    def test_stop_mid_run_ends_with_user_stop(self):
        with mock.patch.dict(os.environ, {"EDF_UI_FAKE_DELAY": "0.05", "EDF_TARGET": "100"}):
            at = self.boot()
            at.button(key="sm_start").click().run()
            runner = at.session_state["smart_runner"]
            self.assertTrue(runner.running)
            at.button(key="sm_stop").click().run()
            self.assertTrue(runner.join(20))
            at.run()
        self.assertEqual(runner.stop_reason(), "user_stop")
        self.assertIn("Stopped by you", page_text(at))
        self.assertFalse(at.exception)

    def test_thread_exception_is_shown(self):
        crash = lambda cfg, db, brief, emit, llm: fakes_ui.FakeEngine(cfg, db, brief, emit, llm, crash_after=1)
        with mock.patch.object(smart_page, "build_engine", crash):
            at = self.boot()
            at, runner = self.start_and_finish(at)
        self.assertFalse(at.exception)
        self.assertTrue(any("crashed on purpose" in e.value for e in at.error), page_text(at))

    def test_resume_last_hunt_prefills_and_runs(self):
        at = self.boot()
        at.text_area(key="sm_brief").set_value("resume me").run()
        at, first = self.start_and_finish(at)
        at.text_area(key="sm_brief").set_value("something else").run()
        at.button(key="sm_resume_btn").click().run()
        second = at.session_state["smart_runner"]
        self.assertIsNot(first, second)
        second.join(20)
        at.run()
        self.assertEqual(at.text_area(key="sm_brief").value, "resume me")
        self.assertFalse(at.exception)


class FeedbackAndSecretsTests(AppBase):
    def test_feedback_callback_exactly_once_per_click(self):
        rec = fakes_ui.Recorder()
        with mock.patch.object(smart_page, "build_feedback_cb", lambda db, engine=None: rec):
            at = self.boot()
            at, _ = self.start_and_finish(at)
            like = next(b for b in at.button if b.label.startswith("👍"))
            like.click().run()
            self.assertEqual(len(rec.calls), 1)
            self.assertEqual(rec.calls[0][1], "like")
            at.run()                                                      # a plain rerun is not a click
            self.assertEqual(len(rec.calls), 1)
            next(b for b in at.button if b.label.startswith("⭐")).click().run()
            self.assertEqual([c[1] for c in rec.calls], ["like", "star"])

    def test_default_feedback_lands_in_ui_feedback_table(self):
        from englishdomain.db import Database
        from englishdomain.ui import store
        at = self.boot()
        at, _ = self.start_and_finish(at)
        next(b for b in at.button if b.label.startswith("👎")).click().run()
        self.assertEqual([f["signal"] for f in store.feedback_rows(Database(self.db))], ["dislike"])

    def test_api_key_never_in_page_db_logs_or_exports(self):
        leaky = lambda cfg, db, brief, emit, llm: fakes_ui.LeakyEngine(cfg, db, brief, emit, llm)
        fakes_ui.LeakyEngine.secret = SECRET
        with mock.patch.object(smart_page, "build_engine", leaky):
            at = self.boot()
            at.selectbox(key="sm_provider").set_value("openai").run()
            at.text_input(key="sm_key_openai").set_value(SECRET).run()
            at, runner = self.start_and_finish(at)
        self.assertFalse(at.exception)
        self.assertNotIn(SECRET, page_text(at))
        from englishdomain.ui.helpers import smart_csv
        self.assertNotIn(SECRET, smart_csv(runner.rows()))
        for path in glob.glob(os.path.join(self.dir, "*")):
            with open(path, "rb") as fh:
                self.assertNotIn(SECRET.encode(), fh.read(), path)       # DB (and any file next to it)


if __name__ == "__main__":
    unittest.main()
