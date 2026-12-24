"""SQLite persistence owned by the Brain: brain_arms, brain_state, brain_notes, brain_llm_cache, brain_found."""
from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS brain_arms (
    tld TEXT NOT NULL, arm TEXT NOT NULL, recipe TEXT NOT NULL, theme TEXT NOT NULL DEFAULT '',
    lo INTEGER NOT NULL, hi INTEGER NOT NULL, pulls INTEGER NOT NULL DEFAULT 0,
    checks REAL NOT NULL DEFAULT 0, successes REAL NOT NULL DEFAULT 0, failures REAL NOT NULL DEFAULT 0,
    cost REAL NOT NULL DEFAULT 0, step INTEGER NOT NULL DEFAULT 0, last_used TEXT,
    PRIMARY KEY (tld, arm));
CREATE TABLE IF NOT EXISTS brain_state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS brain_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, ts TEXT NOT NULL, step TEXT, msg TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS brain_llm_cache (hash TEXT PRIMARY KEY, task TEXT, response TEXT NOT NULL, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS brain_found (
    domain TEXT PRIMARY KEY, recipe TEXT, family TEXT, theme TEXT, score REAL, run_id INTEGER, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS brain_seen (
    name TEXT NOT NULL, tld TEXT NOT NULL, recipe TEXT, score REAL, verdict TEXT, state TEXT, ts TEXT NOT NULL,
    PRIMARY KEY (name, tld));
CREATE TABLE IF NOT EXISTS brain_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT NOT NULL, signal TEXT NOT NULL, note TEXT, ts TEXT NOT NULL);
"""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class BrainDB:
    """Thin wrapper over `Database.conn()`; never alters existing tables."""

    def __init__(self, db):
        self.db = db
        with db.conn() as c:
            c.executescript(SCHEMA)

    # arms ------------------------------------------------------------------
    def load_arms(self, tld: str) -> list[dict]:
        with self.db.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM brain_arms WHERE tld=?", (tld,))]

    def save_arms(self, tld: str, arms: list[dict]) -> None:
        if not arms:
            return
        with self.db.conn() as c:
            c.executemany(
                "INSERT INTO brain_arms(tld,arm,recipe,theme,lo,hi,pulls,checks,successes,failures,cost,step,last_used) "
                "VALUES (:tld,:arm,:recipe,:theme,:lo,:hi,:pulls,:checks,:successes,:failures,:cost,:step,:last_used) "
                "ON CONFLICT(tld,arm) DO UPDATE SET pulls=excluded.pulls, checks=excluded.checks, "
                "successes=excluded.successes, failures=excluded.failures, cost=excluded.cost, "
                "step=excluded.step, last_used=excluded.last_used",
                [dict(a, tld=tld) for a in arms])

    # key/value state (hunt checkpoint) --------------------------------------
    def get_state(self, key: str) -> dict:
        with self.db.conn() as c:
            r = c.execute("SELECT value FROM brain_state WHERE key=?", (key,)).fetchone()
        try:
            return json.loads(r[0]) if r else {}
        except (ValueError, TypeError):
            return {}

    def set_state(self, key: str, value: dict) -> None:
        with self.db.conn() as c:
            c.execute("INSERT INTO brain_state(key,value,updated) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE "
                      "SET value=excluded.value, updated=excluded.updated", (key, json.dumps(value), _now()))

    # notes ---------------------------------------------------------------------
    def add_note(self, run_id, msg: str, step: str = "") -> None:
        with self.db.conn() as c:
            c.execute("INSERT INTO brain_notes(run_id,ts,step,msg) VALUES (?,?,?,?)", (run_id, _now(), step, msg))

    def notes(self, run_id=None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM brain_notes", []
        if run_id is not None:
            sql, args = sql + " WHERE run_id=?", [run_id]
        with self.db.conn() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY id DESC LIMIT ?", args + [limit])]

    # llm cache ----------------------------------------------------------------
    def cache_get(self, h: str):
        with self.db.conn() as c:
            r = c.execute("SELECT response FROM brain_llm_cache WHERE hash=?", (h,)).fetchone()
        return r[0] if r else None

    def cache_put(self, h: str, task: str, response: str) -> None:
        with self.db.conn() as c:
            c.execute("INSERT OR REPLACE INTO brain_llm_cache(hash,task,response,ts) VALUES (?,?,?,?)",
                      (h, task, response, _now()))

    # provenance of shown names (feeds learning from feedback) -------------------
    def record_found(self, domain, recipe, family, theme, score, run_id) -> None:
        with self.db.conn() as c:
            c.execute("INSERT OR IGNORE INTO brain_found VALUES (?,?,?,?,?,?,?)",
                      (domain, recipe, family, theme, score, run_id, _now()))

    def record_found_many(self, rows: list) -> None:
        if not rows:
            return
        with self.db.conn() as c:
            c.executemany("INSERT OR IGNORE INTO brain_found VALUES (?,?,?,?,?,?,?)", [(*r, _now()) for r in rows])

    def found_info(self, domains: list) -> dict:
        out: dict = {}
        with self.db.conn() as c:
            for d in domains:
                r = c.execute("SELECT * FROM brain_found WHERE domain=?", (d,)).fetchone()
                if r:
                    out[d] = dict(r)
        return out


class DbStore:
    """Fallback `Store` (contract) on brain_seen / brain_feedback, used only when no other Store is injected."""

    def __init__(self, db):
        self.db = db
        BrainDB(db)

    def unseen(self, names: list, tld: str) -> list:
        if not names:
            return []
        with self.db.conn() as c:
            known = {r[0] for r in c.execute("SELECT name FROM brain_seen WHERE tld=?", (tld,))} \
                if len(names) > 500 else {n for n in names if c.execute(
                    "SELECT 1 FROM brain_seen WHERE name=? AND tld=?", (n, tld)).fetchone()}
        return [n for n in names if n not in known]

    def mark_seen(self, rows: list) -> None:
        with self.db.conn() as c:
            c.executemany("INSERT OR REPLACE INTO brain_seen VALUES (?,?,?,?,?,?,?)",
                          [(r["name"], r.get("tld", ""), r.get("recipe"), r.get("score"), r.get("verdict"),
                            r.get("state"), _now()) for r in rows])

    def add_feedback(self, domain: str, signal: str, note: str = "") -> None:
        with self.db.conn() as c:
            c.execute("INSERT INTO brain_feedback(domain,signal,note,ts) VALUES (?,?,?,?)",
                      (domain, signal, note, _now()))

    def feedback(self) -> list:
        with self.db.conn() as c:
            return [dict(r) for r in c.execute("SELECT domain,signal,note,ts FROM brain_feedback ORDER BY id")]
