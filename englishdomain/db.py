"""SQLite storage. Uniqueness is enforced by constraints and triggers, not by in-memory filtering."""
from __future__ import annotations

import os
import sqlite3
import time

from .quality import familiar
from .online_roots import SCHEMA as ONLINE_ROOTS_SCHEMA
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS words (
    word TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('verified','rejected')),
    reason TEXT,
    pos TEXT,
    definition TEXT,
    labels TEXT,
    source_name TEXT,
    source_url TEXT,
    score REAL,
    verified_at TEXT
);
CREATE TABLE IF NOT EXISTS candidates (
    domain TEXT PRIMARY KEY,
    word TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('available','registered','unverified')),
    http_status INTEGER,
    detail TEXT,
    checked_at TEXT NOT NULL,
    checked_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS displayed (
    domain TEXT PRIMARY KEY,
    word TEXT NOT NULL,
    pos TEXT,
    definition TEXT,
    source_url TEXT,
    score REAL NOT NULL,
    s_linguistic REAL, s_brevity REAL, s_memorability REAL, s_brandability REAL, s_spelling REAL,
    rdap_url TEXT,
    rdap_http_status INTEGER,
    checked_at TEXT NOT NULL,
    displayed_at TEXT NOT NULL,
    run_id INTEGER
);
CREATE INDEX IF NOT EXISTS displayed_word ON displayed(word);
CREATE TRIGGER IF NOT EXISTS displayed_no_delete BEFORE DELETE ON displayed
BEGIN SELECT RAISE(ABORT, 'displayed domains are permanent'); END;
CREATE TRIGGER IF NOT EXISTS displayed_no_update BEFORE UPDATE OF domain, word ON displayed
BEGIN SELECT RAISE(ABORT, 'displayed domains are permanent'); END;
CREATE TABLE IF NOT EXISTS queries_done (
    source TEXT NOT NULL, strategy TEXT NOT NULL, query TEXT NOT NULL, offset TEXT NOT NULL,
    done_at TEXT NOT NULL, result_count INTEGER,
    PRIMARY KEY (source, query, offset)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL, finished_at TEXT, tld TEXT, target INTEGER, found INTEGER DEFAULT 0,
    words_verified INTEGER DEFAULT 0, rdap_checks INTEGER DEFAULT 0, http_requests INTEGER DEFAULT 0,
    stop_reason TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS http_cache (
    url TEXT PRIMARY KEY, fetched_epoch REAL NOT NULL, status INTEGER NOT NULL, body TEXT NOT NULL
);
-- additive: market-signal screening (word-level, separate from the quality score) and word provenance
CREATE TABLE IF NOT EXISTS research (
    word TEXT PRIMARY KEY,
    priority TEXT NOT NULL CHECK (priority IN ('high','medium','low','unknown')),
    status TEXT NOT NULL CHECK (status IN ('ok','partial','failed')),
    reason TEXT, evidence TEXT, links TEXT,
    researched_at TEXT NOT NULL, researched_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS word_sources (
    word TEXT NOT NULL, source TEXT NOT NULL, via TEXT NOT NULL, first_seen TEXT NOT NULL,
    PRIMARY KEY (word, source, via)
);
"""


# Additive migration (v2): new tables only. Existing tables, triggers and rows are never touched.
MIGRATION_V2 = """
CREATE TABLE IF NOT EXISTS favorites (
    domain TEXT PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'researching'
        CHECK (status IN ('researching','purchased','listed','sold')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS namebio_cache (
    keyword TEXT PRIMARY KEY,
    response TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    fetched_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS namebio_requests (      -- request log: enforces the 4-per-minute limit across sessions
    epoch REAL NOT NULL
);
"""
# Additive migration (v3): new tables only (advanced search provenance and per-word recency evidence).
# `displayed` and every other existing table, trigger and row stay exactly as they are.
MIGRATION_V3 = """
CREATE TABLE IF NOT EXISTS displayed_meta (        -- how a shown domain was found; absent for older rows
    domain TEXT PRIMARY KEY,
    kind TEXT NOT NULL,                            -- dictionary | emerging | invented | roots
    topic TEXT,
    origin TEXT,                                   -- human-readable label (e.g. 'Invented name, not a dictionary word')
    evidence TEXT,                                 -- e.g. the Wiktionary statement behind an 'emerging' claim
    evidence_url TEXT,
    topic_bonus REAL NOT NULL DEFAULT 0,           -- ordering aids only; never part of the stored score
    pref_bonus REAL NOT NULL DEFAULT 0,
    pref_note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS word_traits (           -- one row per word whose entry was inspected for recency
    word TEXT PRIMARY KEY,
    checked_at TEXT NOT NULL,
    recent_kind TEXT,                              -- etymology | label | NULL (no evidence)
    recent_year INTEGER,
    evidence TEXT,
    source_url TEXT
);
"""
FAVORITE_STATUSES = ("researching", "purchased", "listed", "sold")
HISTORY_SORTS = {
    "score_desc": "d.score DESC, d.displayed_at DESC, d.domain",
    "newest": "d.displayed_at DESC, d.score DESC, d.domain",
    "score_asc": "d.score ASC, d.displayed_at DESC, d.domain",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.init()

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def init(self):
        self._backup_before_migration()
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            c.executescript(MIGRATION_V2)
            c.executescript(MIGRATION_V3)
            c.executescript(ONLINE_ROOTS_SCHEMA)
        self._migrate_smart()

    def _migrate_smart(self):
        """Additive availability tables (avail_*), created after a verified backup. Skipped if the module is missing."""
        if self.path == ":memory:":
            return
        try:
            from .avail import migrate                      # noqa: PLC0415 (lazy: optional module)
        except ImportError:
            return
        migrate(self)

    def _backup_before_migration(self):
        """If this is an existing database that still lacks tables added by a later version, keep a full,
        verified copy first (SQLite online-backup API: consistent even with WAL). One copy per migration:
        <db>.pre-v2-<UTC>.bak for a database older than v2, <db>.pre-v3-<UTC>.bak for a v2 database.
        If the copy cannot be verified, the migration is aborted and nothing is changed."""
        if self.path == ":memory:" or not os.path.exists(self.path) or os.path.getsize(self.path) == 0:
            return
        src = sqlite3.connect(self.path, timeout=30)
        try:
            names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "displayed" not in names:                               # nothing to preserve
                return
            if "favorites" not in names:
                tag = "pre-v2"
            elif "displayed_meta" not in names or "word_traits" not in names:
                tag = "pre-v3"
            elif not {"online_roots", "online_word_pairs", "online_root_queries"} <= names:
                tag = "pre-v4"
            else:                                                      # already migrated
                return
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            dst_path = f"{self.path}.{tag}-{stamp}.bak"
            dst = sqlite3.connect(dst_path)
            try:
                src.backup(dst)
                for table in sorted(names & {"displayed", "words", "candidates", "favorites", "runs"}):
                    a = src.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    b = dst.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if a != b:
                        raise RuntimeError(f"backup verification failed for table {table} ({a} != {b}); "
                                           f"migration aborted, database untouched: {dst_path}")
            finally:
                dst.close()
        finally:
            src.close()

    # ---- words -----------------------------------------------------------
    def known_words(self, titles, status=None):
        titles = list(titles)
        out = set()
        extra, args = (" AND status=?", [status]) if status else ("", [])
        with self.conn() as c:
            for i in range(0, len(titles), 500):
                chunk = titles[i:i + 500]
                q = ",".join("?" * len(chunk))
                out.update(r[0] for r in c.execute(
                    f"SELECT word FROM words WHERE word IN ({q}){extra}", chunk + args))
        return out

    def save_word(self, word, status, reason=None, pos=None, definition=None, labels=None,
                  source_name=None, source_url=None, score=None):
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO words(word,status,reason,pos,definition,labels,source_name,source_url,score,verified_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (word, status, reason, pos, definition, labels, source_name, source_url, score, now_iso()))

    # SQL fragment: only words whose entry carried evidence of being recent (advanced 'emerging' search)
    _RECENT = (" AND EXISTS (SELECT 1 FROM word_traits t WHERE t.word = w.word AND t.recent_kind IS NOT NULL)")

    def pending_words(self, min_score, tld, limit=200, min_len=None, max_len=None, recent_only=False,
                      min_word_frequency=0.0):
        """Verified words whose <word>.<tld> domain was never evaluated or displayed (best first)."""
        with self.conn() as c:
            c.create_function("edf_familiar", 2,
                              lambda word, labels: familiar(word, labels, min_word_frequency))
            rows = c.execute(
                "SELECT * FROM words w WHERE status='verified' AND score >= ? "
                + " AND edf_familiar(w.word, w.labels) "
                + (self._RECENT if recent_only else "") +
                " AND NOT EXISTS (SELECT 1 FROM candidates c WHERE c.domain = w.word || '.' || ?) "
                "AND NOT EXISTS (SELECT 1 FROM displayed d WHERE d.domain = w.word || '.' || ?) "
                "AND (? IS NULL OR length(w.word) >= ?) AND (? IS NULL OR length(w.word) <= ?) "
                "ORDER BY score DESC, word LIMIT ?",
                (min_score, tld, tld, min_len, min_len, max_len, max_len, limit)).fetchall()
        return [dict(r) for r in rows]

    def recheckable_words(self, min_score, tld, unverified_hours, registered_days, limit=200,
                          min_len=None, max_len=None, recent_only=False, min_word_frequency=0.0):
        """Words whose earlier check was inconclusive/expired and may be tried again."""
        now = time.time()
        with self.conn() as c:
            c.create_function("edf_familiar", 2,
                              lambda word, labels: familiar(word, labels, min_word_frequency))
            rows = c.execute(
                "SELECT w.* FROM words w JOIN candidates c ON c.domain = w.word || '.' || ? "
                "WHERE w.status='verified' AND w.score >= ? "
                + " AND edf_familiar(w.word, w.labels) "
                + (self._RECENT if recent_only else "") +
                " AND NOT EXISTS (SELECT 1 FROM displayed d WHERE d.domain = c.domain) "
                "AND ((c.status='unverified' AND ? - c.checked_epoch > ?) "
                "  OR (c.status='registered' AND ? - c.checked_epoch > ?)) "
                "AND (? IS NULL OR length(w.word) >= ?) AND (? IS NULL OR length(w.word) <= ?) "
                "ORDER BY w.score DESC LIMIT ?",
                (tld, min_score, now, unverified_hours * 3600, now, registered_days * 86400,
                 min_len, min_len, max_len, max_len, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---- word traits (recency evidence read from the dictionary entry) -------
    def number_base_words(self, min_len, max_len, recent_only=False, min_word_frequency=0.0):
        """Bare-name availability must not exclude a word from numbered variants."""
        with self.conn() as c:
            c.create_function("edf_familiar", 2,
                              lambda word, labels: familiar(word, labels, min_word_frequency))
            rows = c.execute(
                "SELECT w.* FROM words w WHERE status='verified' AND length(word) BETWEEN ? AND ? "
                + " AND edf_familiar(w.word, w.labels) "
                + (self._RECENT if recent_only else "") + " ORDER BY score DESC, word",
                (min_len, max_len)).fetchall()
        return [dict(row) for row in rows]

    def traits_checked(self, words) -> set:
        words = list(words)
        out = set()
        with self.conn() as c:
            for i in range(0, len(words), 500):
                chunk = words[i:i + 500]
                q = ",".join("?" * len(chunk))
                out.update(r[0] for r in c.execute(f"SELECT word FROM word_traits WHERE word IN ({q})", chunk))
        return out

    def save_trait(self, word, evidence: dict | None, source_url=None):
        """Record that the entry was inspected; `evidence` is recent_evidence()'s result or None."""
        with self.conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO word_traits(word,checked_at,recent_kind,recent_year,evidence,source_url) "
                "VALUES (?,?,?,?,?,?)",
                (word, now_iso(), (evidence or {}).get("kind"), (evidence or {}).get("year"),
                 (evidence or {}).get("evidence"), source_url))

    def get_traits(self, words) -> dict:
        words = list(words)
        out = {}
        with self.conn() as c:
            for i in range(0, len(words), 500):
                chunk = words[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in c.execute(f"SELECT * FROM word_traits WHERE word IN ({q})", chunk):
                    out[r["word"]] = dict(r)
        return out

    # ---- candidate domains already evaluated (used by generated-name search) --
    def candidate_states(self, domains) -> dict:
        domains = list(domains)
        out = {}
        with self.conn() as c:
            for i in range(0, len(domains), 500):
                chunk = domains[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in c.execute(f"SELECT domain,status,checked_epoch FROM candidates WHERE domain IN ({q})", chunk):
                    out[r["domain"]] = (r["status"], r["checked_epoch"])
        return out

    # ---- candidates ------------------------------------------------------
    def save_candidate(self, domain, word, status, http_status, detail):
        with self.conn() as c:
            c.execute(
                "INSERT INTO candidates(domain,word,status,http_status,detail,checked_at,checked_epoch) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(domain) DO UPDATE SET status=excluded.status, "
                "http_status=excluded.http_status, detail=excluded.detail, checked_at=excluded.checked_at, "
                "checked_epoch=excluded.checked_epoch",
                (domain, word, status, http_status, detail, now_iso(), time.time()))

    # ---- displayed -------------------------------------------------------
    def insert_displayed(self, row: dict) -> bool:
        """Returns False if the domain was already displayed: the DB decides."""
        cols = ",".join(row)
        qs = ",".join("?" * len(row))
        try:
            with self.conn() as c:
                c.execute(f"INSERT INTO displayed({cols}) VALUES ({qs})", list(row.values()))
            return True
        except sqlite3.IntegrityError:
            return False

    _DISPLAYED_SQL = (
        "SELECT d.*, r.priority AS research_priority, r.reason AS research_reason, "
        "r.links AS research_links, r.researched_at AS research_checked_at, "
        "m.kind AS name_kind, m.topic AS name_topic, m.origin AS name_origin, m.evidence AS name_evidence, "
        "m.evidence_url AS name_evidence_url, m.topic_bonus AS topic_bonus, m.pref_bonus AS pref_bonus, "
        "m.pref_note AS pref_note "
        "FROM displayed d LEFT JOIN research r ON r.word = d.word "
        "LEFT JOIN displayed_meta m ON m.domain = d.domain ")

    def displayed(self, run_id=None, sort=None):
        """run_id=None returns the full history. `sort` (history only): score_desc | newest | score_asc;
        omitted keeps the original newest-first order."""
        with self.conn() as c:
            if run_id is None:
                order = HISTORY_SORTS.get(sort, HISTORY_SORTS["newest"])
                rows = c.execute(self._DISPLAYED_SQL + "ORDER BY " + order).fetchall()
            else:
                rows = c.execute(self._DISPLAYED_SQL + "WHERE d.run_id=? ORDER BY d.score DESC, d.domain",
                                 (run_id,)).fetchall()
        return [dict(r) for r in rows]

    def save_meta(self, domain, kind, topic=None, origin=None, evidence=None, evidence_url=None,
                  topic_bonus=0.0, pref_bonus=0.0, pref_note=None):
        """How a newly shown domain was found (additive table; never touches `displayed`)."""
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO displayed_meta(domain,kind,topic,origin,evidence,evidence_url,"
                "topic_bonus,pref_bonus,pref_note,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (domain, kind, topic, origin, evidence, evidence_url, topic_bonus, pref_bonus, pref_note, now_iso()))

    def displayed_domains(self):
        with self.conn() as c:
            return {r[0] for r in c.execute("SELECT domain FROM displayed")}

    # ---- query log -------------------------------------------------------
    def query_done(self, source, query, offset) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM queries_done WHERE source=? AND query=? AND offset=?",
                             (source, query, str(offset))).fetchone() is not None

    def mark_query(self, source, strategy, query, offset, count):
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO queries_done VALUES (?,?,?,?,?,?)",
                      (source, strategy, query, str(offset), now_iso(), count))

    # ---- runs ------------------------------------------------------------
    def start_run(self, target, tld=None) -> int:
        with self.conn() as c:
            return c.execute("INSERT INTO runs(started_at,tld,target) VALUES (?,?,?)",
                             (now_iso(), tld, target)).lastrowid

    def finish_run(self, run_id, **fields):
        sets = ",".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE runs SET finished_at=?, {sets} WHERE id=?", [now_iso(), *fields.values(), run_id])

    def runs(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC")]

    def last_run_id(self):
        with self.conn() as c:
            return c.execute("SELECT MAX(id) FROM runs").fetchone()[0]

    # ---- provenance --------------------------------------------------------
    def save_word_sources(self, words, source, via):
        """Remember where each (already normalised) word was discovered. Duplicates are ignored."""
        ts = now_iso()
        with self.conn() as c:
            c.executemany("INSERT OR IGNORE INTO word_sources(word,source,via,first_seen) VALUES (?,?,?,?)",
                          [(w, source, via, ts) for w in words])

    def word_sources(self, word):
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT source, via, first_seen FROM word_sources WHERE word=? ORDER BY first_seen", (word,))]

    # ---- research (market-signal screening) --------------------------------
    def research_get(self, word, ttl_days, retry_hours):
        """Cached screening result if still fresh (complete: ttl_days; partial/failed: retry_hours)."""
        with self.conn() as c:
            r = c.execute("SELECT * FROM research WHERE word=?", (word,)).fetchone()
        if not r:
            return None
        age = time.time() - r["researched_epoch"]
        limit = ttl_days * 86400 if r["status"] == "ok" else retry_hours * 3600
        return dict(r) if age < limit else None

    def research_put(self, word, priority, status, reason, evidence_json, links_json):
        with self.conn() as c:
            c.execute(
                "INSERT INTO research(word,priority,status,reason,evidence,links,researched_at,researched_epoch) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(word) DO UPDATE SET priority=excluded.priority, "
                "status=excluded.status, reason=excluded.reason, evidence=excluded.evidence, links=excluded.links, "
                "researched_at=excluded.researched_at, researched_epoch=excluded.researched_epoch",
                (word, priority, status, reason, evidence_json, links_json, now_iso(), time.time()))

    # ---- favorites / watchlist (additive table) ----------------------------
    def favorite_save(self, domain, note="", status="researching"):
        """Add a favorite, or update its note/status. Never touches `displayed`."""
        if status not in FAVORITE_STATUSES:
            raise ValueError(f"status must be one of {FAVORITE_STATUSES}")
        ts = now_iso()
        with self.conn() as c:
            c.execute(
                "INSERT INTO favorites(domain,note,status,created_at,updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(domain) DO UPDATE SET note=excluded.note, status=excluded.status, "
                "updated_at=excluded.updated_at", (domain, (note or "").strip()[:500], status, ts, ts))

    def favorite_remove(self, domain):
        with self.conn() as c:
            c.execute("DELETE FROM favorites WHERE domain=?", (domain,))

    def favorites(self):
        """Watchlist joined with the (read-only) history row when the domain exists there."""
        with self.conn() as c:
            rows = c.execute(
                "SELECT f.domain, f.note, f.status, f.created_at, f.updated_at, d.score, d.word, d.definition "
                "FROM favorites f LEFT JOIN displayed d ON d.domain = f.domain "
                "ORDER BY f.updated_at DESC, f.domain").fetchall()
        return [dict(r) for r in rows]

    def favorites_with_details(self):
        """Watchlist rows with the word, definition and found-as kind (for preference learning). Read-only."""
        with self.conn() as c:
            rows = c.execute(
                "SELECT f.domain, f.status, d.word, d.definition, m.kind "
                "FROM favorites f JOIN displayed d ON d.domain = f.domain "
                "LEFT JOIN displayed_meta m ON m.domain = f.domain").fetchall()
        return [dict(r) for r in rows]

    def favorite_domains(self):
        with self.conn() as c:
            return {r[0] for r in c.execute("SELECT domain FROM favorites")}

    # ---- NameBio RetailStats cache (successful lookups only) -----------------
    def namebio_get(self, keyword):
        with self.conn() as c:
            r = c.execute("SELECT * FROM namebio_cache WHERE keyword=?", (keyword,)).fetchone()
        return dict(r) if r else None

    def namebio_put(self, keyword, response_json):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO namebio_cache(keyword,response,fetched_at,fetched_epoch) "
                      "VALUES (?,?,?,?)", (keyword, response_json, now_iso(), time.time()))

    def namebio_wait_seconds(self, max_per_minute):
        """0 if a request may be sent now, else seconds until the 60-second window has room."""
        now = time.time()
        with self.conn() as c:
            c.execute("DELETE FROM namebio_requests WHERE epoch < ?", (now - 120,))   # own log table only
            ts = sorted(r[0] for r in c.execute("SELECT epoch FROM namebio_requests WHERE epoch >= ?", (now - 60,)))
        if len(ts) < max_per_minute:
            return 0.0
        return max(0.0, ts[len(ts) - max_per_minute] + 60.0 - now)

    def namebio_log_request(self, n=1):
        """Record n requests (n>1 is used to start a one-minute cooldown after a rate-limit reply)."""
        now = time.time()
        with self.conn() as c:
            c.executemany("INSERT INTO namebio_requests(epoch) VALUES (?)", [(now,)] * n)

    # ---- http cache ------------------------------------------------------
    def cache_get(self, url, ttl_hours):
        with self.conn() as c:
            r = c.execute("SELECT * FROM http_cache WHERE url=?", (url,)).fetchone()
        if r and time.time() - r["fetched_epoch"] < ttl_hours * 3600:
            return r["status"], r["body"]
        return None

    def cache_put(self, url, status, body):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO http_cache VALUES (?,?,?,?)", (url, time.time(), status, body))

    def stats(self):
        with self.conn() as c:
            g = lambda q: c.execute(q).fetchone()[0]
            return {
                "displayed": g("SELECT COUNT(*) FROM displayed"),
                "words_verified": g("SELECT COUNT(*) FROM words WHERE status='verified'"),
                "words_rejected": g("SELECT COUNT(*) FROM words WHERE status='rejected'"),
                "domains_checked": g("SELECT COUNT(*) FROM candidates"),
                "registered": g("SELECT COUNT(*) FROM candidates WHERE status='registered'"),
                "queries_done": g("SELECT COUNT(*) FROM queries_done"),
                "runs": g("SELECT COUNT(*) FROM runs"),
            }
