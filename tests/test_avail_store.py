import csv
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from englishdomain.avail import export_csv, get_store, migrate   # noqa: E402
from englishdomain.avail.store import SqliteStore, backfill_seen  # noqa: E402
from englishdomain.avail.settings import AvailSettings           # noqa: E402
from englishdomain.db import Database                            # noqa: E402


def old_db(path, n=1000):
    """A database in the old (pre-smart) shape with some history."""
    with mock.patch.object(Database, "_migrate_smart", lambda self: None):   # Database() auto-migrates; we need the OLD shape
        db = Database(path)
    with db.conn() as c:
        c.executemany("INSERT INTO candidates(domain,word,status,http_status,detail,checked_at,checked_epoch) "
                      "VALUES(?,?,?,?,?,?,?)",
                      [(f"cand{i}.si", f"cand{i}", "registered" if i % 2 else "available", 200, "", "2026-01-01", 1.0)
                       for i in range(n)])
        c.executemany("INSERT INTO words(word,status,score,verified_at) VALUES(?,?,?,?)",
                      [(f"word{i}", "verified", 50.0, "2026-01-01") for i in range(n)])
        c.execute("INSERT INTO displayed(domain,word,score,checked_at,displayed_at) VALUES('shown.si','shown',80,'x','y')")
    return db


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def count(self, table="avail_seen"):
        c = sqlite3.connect(self.path)
        try:
            return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            c.close()

    def test_migrate_backup_backfill_idempotent(self):
        db = old_db(self.path)
        rep = migrate(db)
        self.assertTrue(rep["backup"].endswith(".bak") and os.path.exists(rep["backup"]))
        self.assertIn(".pre-smart-", rep["backup"])
        n1 = self.count()
        self.assertEqual(n1, 1000 + 1000 + 1)                        # candidates + words + displayed
        rep2 = migrate(db)
        self.assertEqual((rep2["backup"], rep2["backfilled"], self.count()), ("", 0, n1))
        backfill_seen(db)                                            # explicit rerun changes nothing
        self.assertEqual(self.count(), n1)
        st = SqliteStore(db)
        self.assertEqual(st.unseen(["cand5", "brandnew", "shown"], "si"), ["brandnew"])

    def test_backfill_resumes_in_chunks(self):
        db = old_db(self.path, n=300)
        migrate(db, backfill=False)
        self.assertEqual(self.count(), 0)
        backfill_seen(db, chunk=70)
        self.assertEqual(self.count(), 601)
        with db.conn() as c:
            c.execute("INSERT INTO candidates(domain,word,status,checked_at,checked_epoch) VALUES('late.si','late','registered','x',1)")
        backfill_seen(db)
        self.assertEqual(self.count(), 602)

    def test_migration_refuses_on_count_mismatch(self):
        db = old_db(self.path, n=50)

        def bad_copy(src, dst):
            src.backup(dst)
            dst.execute("DELETE FROM candidates WHERE rowid<=5")
            dst.commit()
        with self.assertRaises(RuntimeError):
            migrate(db, _copy_fn=bad_copy)
        c = sqlite3.connect(self.path)
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
        self.assertNotIn("avail_seen", names)                        # nothing changed

    def test_unseen_100k_fast_and_marking(self):
        db = Database(self.path)
        st = get_store(db)
        rows = [{"name": f"name{i}", "tld": "si", "recipe": "t", "score": 70.0, "verdict": "accept", "state": ""}
                for i in range(100_000)]
        st.mark_seen(rows)
        st.unseen(["warmup"], "si")                                  # warm-up loads the front cache
        probe = [f"name{i}" for i in range(0, 200_000, 2)] + ["name1", "name1"]
        t = time.time()
        out = st.unseen(probe, "si")
        self.assertLess(time.time() - t, 1.0)
        self.assertEqual(len(out), 50_000)                           # odd 0..199998 evens: 100k..199998 unseen
        self.assertEqual(sorted(set(out) & {f"name{i}" for i in range(0, 100_000, 2)}), [])
        self.assertEqual(self.count(), 100_000)

    def test_db_path_when_front_cache_over_cap(self):
        db = Database(self.path)
        migrate(db)
        st = SqliteStore(db, AvailSettings.from_env(front_cap=10))
        st.mark_seen([{"name": f"n{i}", "tld": "si"} for i in range(50)])
        self.assertEqual(st.unseen(["n1", "zz", "n49", "zz"], "si"), ["zz"])
        self.assertIn("si", st._too_big)

    def test_state_filled_once_and_odd_input(self):
        db = Database(self.path)
        st = get_store(db)
        st.mark_seen([{"name": "abc", "tld": "si", "state": ""}, {"nope": 1}, None, {"name": "", "tld": "si"}])
        st.mark_seen([{"name": "abc", "tld": "si", "state": "available", "verdict": "accept", "score": 71}])
        with db.conn() as c:
            r = c.execute("SELECT state,verdict,score FROM avail_seen WHERE name='abc'").fetchone()
        self.assertEqual((r["state"], r["verdict"], r["score"]), ("available", "accept", 71.0))
        self.assertEqual(st.unseen([], "si"), [])

    def test_feedback_and_hunts(self):
        db = Database(self.path)
        st = get_store(db)
        st.add_feedback("Nova.si", "like", "nice")
        st.add_feedback("nova.si", "star")
        st.add_feedback("x.si", "bogus")                              # ignored, no raise
        fb = st.feedback()
        self.assertEqual([(f["domain"], f["signal"]) for f in fb], [("nova.si", "like"), ("nova.si", "star")])
        with db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM favorites WHERE domain='nova.si'").fetchone()[0], 1)
        hid = st.save_hunt(None, {"text": "ai"}, {"found": 0}, {"arms": {}})
        st.save_hunt(hid, {"text": "ai"}, {"found": 3}, {"arms": {"a": 1}}, finished=True)
        h = st.load_hunt(hid)
        self.assertEqual((h["counters"]["found"], h["state"]["arms"]["a"], bool(h["finished"])), (3, 1, True))
        self.assertEqual(len(st.list_hunts()), 1)
        self.assertIsNone(st.load_hunt(999))

    def test_export_csv(self):
        db = old_db(self.path, n=3)
        migrate(db)
        out = os.path.join(self.tmp.name, "o.csv")
        self.assertEqual(export_csv(db, out, "si"), 1)
        with open(out, encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[1][0], "shown.si")
        self.assertIn("recipe", rows[0])


if __name__ == "__main__":
    unittest.main()
