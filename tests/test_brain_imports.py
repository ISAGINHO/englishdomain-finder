import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ImportIsolationTests(unittest.TestCase):
    def test_no_other_subsystem_package_is_imported_at_import_time(self):
        code = ("import sys, englishdomain.brain\n"
                "bad = [m for m in sys.modules if m.split('.')[:2] in "
                "(['englishdomain','lex'],['englishdomain','gen'],['englishdomain','judge'],"
                "['englishdomain','avail'],['englishdomain','ui'])]\n"
                "assert not bad, bad\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_file_size_limit(self):
        d = os.path.join(ROOT, "englishdomain", "brain")
        for f in os.listdir(d):
            if f.endswith(".py"):
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    self.assertLess(len(fh.readlines()), 300, f)


if __name__ == "__main__":
    unittest.main()
