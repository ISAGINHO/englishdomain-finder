"""Persistence of everything ever seen (avail_seen), feedback, hunt checkpoints and the availability cache."""
from __future__ import annotations

import csv
import dataclasses
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

from ..db import now_iso
from .settings import AvailSettings

SCHEMA = """
CREATE TABLE IF NOT EXISTS avail_seen (
    name TEXT NOT NULL, tld TEXT NOT NULL, recipe TEXT NOT NULL DEFAULT '', score REAL,
    verdict TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL,
    PRIMARY KEY (name, tld)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS avail_seen_tld ON avail_seen(tld);
CREATE TABLE IF NOT EXISTS avail_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT NOT NULL,
    signal TEXT NOT NULL CHECK (signal IN ('like','dislike','star','bought')),
    note TEXT NOT NULL DEFAULT '', ts TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS avail_feedback_domain ON avail_feedback(domain);
CREATE TABLE IF NOT EXISTS avail_hunts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT NOT NULL, finished TEXT,
    brief_json TEXT NOT NULL DEFAULT '{}', counters_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS avail_cache (
    domain TEXT PRIMARY KEY, state TEXT NOT NULL, method TEXT NOT NULL, detail TEXT,
    http_status INTEGER, checked_at TEXT NOT NULL, checked_epoch REAL NOT NULL);
CREATE TABLE IF NOT EXISTS avail_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
MAIN_TABLES = {"displayed", "words", "candidates", "favorites", "runs"}
SIGNALS = ("like", "dislike", "star", "bought")


def _tables(c) -> set:
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def verified_backup(path: str, names: set, copy_fn=None) -> str:
    """Online-backup `path` to <path>.pre-smart-<UTC>.bak and compare row counts of the main tables.
    Raises RuntimeError on mismatch (caller must then change nothing)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst_path = f"{path}.pre-smart-{stamp}.bak"
    src, dst = sqlite3.connect(path, timeout=30), sqlite3.connect(dst_path)
    try:
        (copy_fn or (lambda s, d: s.backup(d)))(src, dst)
        for t in sorted(names & MAIN_TABLES):
            a = src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            b = dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if a != b:
                raise RuntimeError(f"backup verification failed for table {t} ({a} != {b}); "
                                   f"migration aborted, database untouched: {dst_path}")
    finally:
        dst.close()
        src.close()
    return dst_path


def migrate(db, default_tld: str = "si", backfill: bool = True, _copy_fn=None) -> dict:
    """Idempotent, additive-only. Backs up an existing DB once (before avail_seen first exists), creates avail_*
    tables, then backfills avail_seen from words/candidates/displayed in resumable chunks."""
    report = {"backup": "", "backfilled": 0}
    path = getattr(db, "path", ":memory:")
    if path != ":memory:" and os.path.exists(path) and os.path.getsize(path) > 0:
        probe = sqlite3.connect(path, timeout=30)
        try:
            names = _tables(probe)
        finally:
            probe.close()
        if "displayed" in names and "avail_seen" not in names:
            report["backup"] = verified_backup(path, names, _copy_fn)
    with db.conn() as c:
        c.executescript(SCHEMA)
    if backfill:
        report["backfilled"] = backfill_seen(db, default_tld, AvailSettings.from_env().backfill_chunk)
    return report


_BACKFILL = {   # table -> (INSERT ... SELECT for rowid range, extra WHERE)
    "candidates": ("SELECT lower(substr(domain,1,instr(domain,'.')-1)), lower(substr(domain,instr(domain,'.')+1)),"
                   " 'legacy.candidate', NULL, '', status, checked_at FROM candidates"
                   " WHERE instr(domain,'.')>1 AND rowid>:lo AND rowid<=:hi"),
    "displayed": ("SELECT lower(substr(domain,1,instr(domain,'.')-1)), lower(substr(domain,instr(domain,'.')+1)),"
                  " 'legacy.displayed', score, 'accept', 'available', displayed_at FROM displayed"
                  " WHERE instr(domain,'.')>1 AND rowid>:lo AND rowid<=:hi"),
    "words": ("SELECT lower(word), :tld, 'legacy.word', score, '', '', COALESCE(verified_at, '') FROM words"
              " WHERE status='verified' AND rowid>:lo AND rowid<=:hi"),
}


def backfill_seen(db, default_tld: str = "si", chunk: int = 50_000) -> int:
    """Copy old work into avail_seen (INSERT OR IGNORE; resumable via rowid markers). Returns rows offered."""
    total = 0
    with db.conn() as c:
        tables = _tables(c)
        for t, sql in _BACKFILL.items():
            if t not in tables:
                continue
            key = f"backfill_{t}"
            row = c.execute("SELECT value FROM avail_meta WHERE key=?", (key,)).fetchone()
            last = int(row[0]) if row else 0
            top = c.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {t}").fetchone()[0]
            while last < top:
                hi = min(top, last + chunk)
                params = {"lo": last, "hi": hi, "tld": default_tld}
                q = "INSERT OR IGNORE INTO avail_seen(name,tld,recipe,score,verdict,state,first_seen) " + sql
                total += c.execute(q, {k: v for k, v in params.items() if ":" + k in q}).rowcount
                last = hi
                c.execute("INSERT OR REPLACE INTO avail_meta(key,value) VALUES(?,?)", (key, str(last)))
                c.commit()
    return total


def _jdump(o) -> str:
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        o = dataclasses.asdict(o)
    return json.dumps(o if o is not None else {}, default=str)


class SqliteStore:
    """Store Protocol implementation with a lazy, memory-capped in-memory front cache per TLD."""

    def __init__(self, db, settings: AvailSettings | None = None):
        self.db, self.s = db, settings or AvailSettings.from_env()
        self._front: dict = {}            # tld -> set[str]  (absent = not loaded / over the cap)
        self._too_big: set = set()
        self._lock = threading.Lock()

    def _load_front(self, tld: str):
        with self._lock:
            if tld in self._front or tld in self._too_big:
                return
            with self.db.conn() as c:
                n = c.execute("SELECT COUNT(*) FROM avail_seen WHERE tld=?", (tld,)).fetchone()[0]
                if n > self.s.front_cap:
                    self._too_big.add(tld)
                    return
                self._front[tld] = {r[0] for r in c.execute("SELECT name FROM avail_seen WHERE tld=?", (tld,))}

    def unseen(self, names: list, tld: str) -> list:
        """Names (deduplicated, order kept) never generated/judged/checked before."""
        try:
            tld = (tld or "").lower().lstrip(".")
            uniq = list(dict.fromkeys(str(n).lower() for n in names if n))
            self._load_front(tld)
            front = self._front.get(tld)
            if front is not None:
                return [n for n in uniq if n not in front]
            seen = set()
            with self.db.conn() as c:
                for i in range(0, len(uniq), 500):
                    part = uniq[i:i + 500]
                    q = ",".join("?" * len(part))
                    seen.update(r[0] for r in c.execute(
                        f"SELECT name FROM avail_seen WHERE tld=? AND name IN ({q})", [tld, *part]))
            return [n for n in uniq if n not in seen]
        except sqlite3.Error:
            return []

    def mark_seen(self, rows: list) -> None:
        data = []
        for r in rows or []:
            try:
                name, tld = str(r["name"]).lower(), str(r.get("tld", "")).lower().lstrip(".")
            except (KeyError, TypeError, AttributeError):
                continue
            if name and tld:
                sc = r.get("score")
                data.append((name, tld, str(r.get("recipe") or ""), float(sc) if isinstance(sc, (int, float)) else None,
                             str(r.get("verdict") or ""), str(r.get("state") or ""), now_iso()))
        if not data:
            return
        with self.db.conn() as c:
            c.executemany(
                "INSERT INTO avail_seen(name,tld,recipe,score,verdict,state,first_seen) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(name,tld) DO UPDATE SET state=excluded.state, "
                "score=COALESCE(avail_seen.score, excluded.score), "
                "verdict=CASE WHEN avail_seen.verdict='' THEN excluded.verdict ELSE avail_seen.verdict END "
                "WHERE avail_seen.state='' AND excluded.state<>''", data)
        with self._lock:
            for d in data:
                if d[1] in self._front:
                    self._front[d[1]].add(d[0])

    def add_feedback(self, domain: str, signal: str, note: str = "") -> None:
        if signal not in SIGNALS or not domain:
            return
        domain = domain.strip().lower()
        with self.db.conn() as c:
            c.execute("INSERT INTO avail_feedback(domain,signal,note,ts) VALUES(?,?,?,?)",
                      (domain, signal, note or "", now_iso()))
            if signal == "star":                                      # mirror into the UI watchlist (best effort)
                try:
                    c.execute("INSERT OR IGNORE INTO favorites(domain,note,status,created_at,updated_at) "
                              "VALUES(?,?,'researching',?,?)", (domain, note or "", now_iso(), now_iso()))
                except sqlite3.Error:
                    pass

    def feedback(self) -> list:
        with self.db.conn() as c:
            return [dict(r) for r in c.execute("SELECT domain,signal,note,ts FROM avail_feedback ORDER BY id")]

    # ---- hunts (checkpoint / resume for the Brain) ----
    def save_hunt(self, hunt_id, brief=None, counters=None, state=None, finished: bool = False) -> int:
        with self.db.conn() as c:
            if hunt_id is None:
                cur = c.execute("INSERT INTO avail_hunts(started,brief_json,counters_json,state_json) VALUES(?,?,?,?)",
                                (now_iso(), _jdump(brief), _jdump(counters), _jdump(state)))
                hunt_id = cur.lastrowid
            else:
                c.execute("UPDATE avail_hunts SET brief_json=?, counters_json=?, state_json=?, "
                          "finished=CASE WHEN ? THEN ? ELSE finished END WHERE id=?",
                          (_jdump(brief), _jdump(counters), _jdump(state), int(finished), now_iso(), hunt_id))
            if finished:
                c.execute("UPDATE avail_hunts SET finished=COALESCE(finished,?) WHERE id=?", (now_iso(), hunt_id))
        return int(hunt_id)

    def load_hunt(self, hunt_id: int):
        with self.db.conn() as c:
            r = c.execute("SELECT * FROM avail_hunts WHERE id=?", (hunt_id,)).fetchone()
        if not r:
            return None
        return {"id": r["id"], "started": r["started"], "finished": r["finished"], "brief": json.loads(r["brief_json"]),
                "counters": json.loads(r["counters_json"]), "state": json.loads(r["state_json"])}

    def list_hunts(self, limit: int = 20) -> list:
        with self.db.conn() as c:
            return [dict(r) for r in c.execute("SELECT id,started,finished FROM avail_hunts ORDER BY id DESC LIMIT ?",
                                               (int(limit),))]


def export_csv(db, path: str, tld: str | None = None) -> int:
    """Write displayed domains (+ kind from displayed_meta and recipe/verdict from avail_seen when those
    tables exist) to CSV. Returns the number of rows."""
    with db.conn() as c:
        t = _tables(c)
        if "displayed" not in t:
            return 0
        sel = ["d.domain", "d.word", "d.score", "d.displayed_at"]
        join = ""
        if "displayed_meta" in t and "kind" in {r[1] for r in c.execute("PRAGMA table_info(displayed_meta)")}:
            sel.append("m.kind"); join += " LEFT JOIN displayed_meta m ON m.domain=d.domain"
        if "avail_seen" in t:
            sel += ["s.recipe", "s.verdict"]
            join += (" LEFT JOIN avail_seen s ON s.name=lower(substr(d.domain,1,instr(d.domain,'.')-1))"
                     " AND s.tld=lower(substr(d.domain,instr(d.domain,'.')+1))")
        where, args = ("WHERE d.domain LIKE ?", ["%." + tld.lstrip(".")]) if tld else ("", [])
        rows = c.execute(f"SELECT {','.join(sel)} FROM displayed d{join} {where} ORDER BY d.score DESC", args).fetchall()
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([s.split(".")[-1] for s in sel])
        for r in rows:
            w.writerow(list(r))
    return len(rows)
