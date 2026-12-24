"""Duo mode through the Streamlit sidebar: the field reaches the stored brief and 'Resume last hunt' restores it."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from test_ui_app import AppBase  # noqa: E402
    HAVE_ST = True
except ImportError:                    # streamlit not installed
    AppBase, HAVE_ST = unittest.TestCase, False

from englishdomain.db import Database  # noqa: E402
from englishdomain.ui import store  # noqa: E402


@unittest.skipUnless(HAVE_ST, "streamlit not installed")
class DuoUiTests(AppBase):
    def test_duo_field_reaches_the_stored_brief_and_resume_restores_it(self):
        at = self.boot()
        at.text_input(key="sm_duo_roots").set_value("Deep, nova, x1").run()
        at, _ = self.start_and_finish(at)
        self.assertFalse(at.exception)
        brief = store.last_hunt(Database(self.db))["brief"]
        self.assertEqual(brief.duo_roots, ("deep", "nova"))
        self.assertEqual(brief.max_len, 14)
        at.text_input(key="sm_duo_roots").set_value("").run()
        at.button(key="sm_resume_btn").click().run()
        at.session_state["smart_runner"].join(20)
        at.run()
        self.assertEqual(at.text_input(key="sm_duo_roots").value, "deep, nova")
        self.assertFalse(at.exception)

    def test_empty_field_keeps_normal_mode(self):
        at = self.boot()
        at, _ = self.start_and_finish(at)
        brief = store.last_hunt(Database(self.db))["brief"]
        self.assertEqual((brief.duo_roots, brief.max_len), ((), 9))


if __name__ == "__main__":
    unittest.main()
