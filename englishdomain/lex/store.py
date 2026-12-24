"""SQLite persistence for the lexicon (tables lex_morphemes, lex_cache). No-op when no Database is given."""
from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS lex_morphemes (
    text TEXT NOT NULL, kind TEXT NOT NULL, meaning TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL DEFAULT 'other',
    themes TEXT NOT NULL DEFAULT '[]', brand REAL NOT NULL DEFAULT 0.4, source TEXT NOT NULL DEFAULT 'learned',
    created_epoch REAL NOT NULL, PRIMARY KEY (text, kind)
);
CREATE TABLE IF NOT EXISTS lex_cache (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, ts REAL NOT NULL
);
"""


class LexStore:
    def __init__(self, db=None):
        self.db = db
        self.ok = False
        if db is not None:
            try:
                with db.conn() as c:
                    c.executescript(SCHEMA)
                self.ok = True
            except Exception:
                self.ok = False

    def load_learned(self) -> list:
        if not self.ok:
            return []
        try:
            with self.db.conn() as c:
                rows = c.execute("SELECT * FROM lex_morphemes").fetchall()
            return [dict(r, themes=json.loads(r["themes"] or "[]")) for r in rows]
        except Exception:
            return []

    def save_learned(self, rows: list) -> None:
        if not self.ok or not rows:
            return
        try:
            with self.db.conn() as c:
                c.executemany(
                    "INSERT OR REPLACE INTO lex_morphemes(text,kind,meaning,origin,themes,brand,source,created_epoch)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    [(r["text"], r["kind"], r.get("meaning", ""), r.get("origin", "other"),
                      json.dumps(list(r.get("themes", ()))), float(r.get("brand", 0.4)),
                      r.get("source", "learned"), time.time()) for r in rows])
        except Exception:
            pass

    def cache_get(self, key: str, ttl_days: float):
        if not self.ok:
            return None
        try:
            with self.db.conn() as c:
                r = c.execute("SELECT value, ts FROM lex_cache WHERE key=?", (key,)).fetchone()
            if r and time.time() - r["ts"] < ttl_days * 86400:
                return json.loads(r["value"])
        except Exception:
            pass
        return None

    def cache_put(self, key: str, value) -> None:
        if not self.ok:
            return
        try:
            with self.db.conn() as c:
                c.execute("INSERT OR REPLACE INTO lex_cache(key,value,ts) VALUES(?,?,?)",
                          (key, json.dumps(value), time.time()))
        except Exception:
            pass
