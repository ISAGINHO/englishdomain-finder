"""ui_* SQLite tables: the last hunts (for "Resume last hunt") and local feedback clicks.
API keys are never stored here; a Brief only holds search wishes."""
from __future__ import annotations

import json
from dataclasses import asdict

from ..contracts import Brief
from ..db import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS ui_hunts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, brief_json TEXT, target INTEGER,
    seed INTEGER, stop_reason TEXT, found INTEGER, rows_json TEXT);
CREATE TABLE IF NOT EXISTS ui_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT, signal TEXT, note TEXT, ts TEXT);
"""


def ensure(db) -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)


def save_hunt(db, brief: Brief, target: int, seed: int, stop_reason: str, rows: list) -> int:
    """Persist a finished/stopped hunt. Returns its id (0 on failure: never raises)."""
    try:
        ensure(db)
        with db.conn() as c:
            cur = c.execute("INSERT INTO ui_hunts(started_at,brief_json,target,seed,stop_reason,found,rows_json)"
                            " VALUES (?,?,?,?,?,?,?)",
                            (now_iso(), json.dumps(asdict(brief), default=list), target, seed, stop_reason,
                             len(rows), json.dumps(rows, default=str)))
            return int(cur.lastrowid)
    except Exception:
        return 0


def last_hunt(db) -> dict | None:
    """Most recent hunt as {brief: Brief, target, seed, stop_reason, found, rows, started_at} or None."""
    try:
        ensure(db)
        with db.conn() as c:
            r = c.execute("SELECT * FROM ui_hunts ORDER BY id DESC LIMIT 1").fetchone()
        if r is None:
            return None
        raw = json.loads(r["brief_json"] or "{}")
        known = Brief.__dataclass_fields__
        brief = Brief(**{k: (tuple(v) if isinstance(v, list) else v) for k, v in raw.items() if k in known})
        return {"brief": brief, "target": r["target"], "seed": r["seed"], "stop_reason": r["stop_reason"],
                "found": r["found"], "rows": json.loads(r["rows_json"] or "[]"), "started_at": r["started_at"]}
    except Exception:
        return None


def record_feedback(db, domain: str, signal: str, note: str = "") -> None:
    """Fallback sink for 👍/👎/⭐ when no engine Store is wired yet. Never raises."""
    try:
        ensure(db)
        with db.conn() as c:
            c.execute("INSERT INTO ui_feedback(domain,signal,note,ts) VALUES (?,?,?,?)",
                      (domain, signal, note, now_iso()))
    except Exception:
        pass


def feedback_rows(db) -> list[dict]:
    try:
        ensure(db)
        with db.conn() as c:
            return [dict(r) for r in c.execute("SELECT domain,signal,note,ts FROM ui_feedback ORDER BY id")]
    except Exception:
        return []
