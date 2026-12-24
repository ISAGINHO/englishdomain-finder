"""Acceptance benchmark for the Smart hunt engine (offline: local mock RDAP + DNS, ~4% of names unregistered).

    python scripts/bench.py                # everything, prints a table, writes bench_results.json
    python scripts/bench.py runs           # only the 10 consecutive runs
    python scripts/bench.py smoke --block pronouncing,nltk,vaderSentiment,pyphen,dns   # reduced run, packages hidden
Sections: runs | quality | classic | sessions | sigint | smoke (default: all but smoke)
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
os.environ.setdefault("EDF_LEX_USE_NETWORK", "0")        # no Datamuse/Wiktionary: the benchmark is offline


def _block(names: list[str]) -> None:
    """Make `import <name>` fail, to prove every optional package has a working fallback."""
    class Blocker:
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in names:
                raise ImportError(f"{fullname} blocked by bench")
    sys.meta_path.insert(0, Blocker())
    for k in [k for k in sys.modules if k.split(".")[0] in names]:
        del sys.modules[k]


if "--block" in sys.argv:
    _block(sys.argv[sys.argv.index("--block") + 1].split(","))

from bench_world import HashWorld                         # noqa: E402
from mock_dns import MockDns, MockRdap                    # noqa: E402

from englishdomain.config import Config                   # noqa: E402
from englishdomain.contracts import Brief, Candidate      # noqa: E402
from englishdomain.db import Database                     # noqa: E402
from englishdomain.ui.engine_factory import build_engine  # noqa: E402

BRIEF = dict(text="short AI names, classical feel", themes=("ai_tech",), style=("classical",))
WORLD = HashWorld(40, "w1")


class Mock:
    """MockRdap + MockDns sharing one deterministic world; exports the env a subprocess needs."""
    def __enter__(self):
        self.rd, self.dns = MockRdap().__enter__(), MockDns().__enter__()
        self.rd.registered = self.dns.registered = WORLD
        os.environ["EDF_AVAIL_DNS_SERVERS"] = self.dns.server
        return self

    def __exit__(self, *a):
        self.rd.__exit__(*a)
        self.dns.__exit__(*a)

    def env(self, db_path: str) -> dict:
        return {"EDF_DB_PATH": db_path, "EDF_RDAP_BOOTSTRAP": self.rd.bootstrap, "EDF_TLD": "si", "EDF_MIN_INTERVAL": "0",
                "EDF_BACKOFF_BASE": "0.001", "EDF_MAX_RETRIES": "1", "EDF_TIMEOUT": "5", "EDF_AVAIL_DNS_SERVERS": self.dns.server,
                "EDF_AVAIL_DNS_TIMEOUT": "0.5", "EDF_LEX_USE_NETWORK": "0"}

    def cfg(self, db_path: str, **kw) -> Config:
        return Config(db_path=db_path, rdap_bootstrap=self.rd.bootstrap, tld="si", min_interval=0.0, backoff_base=0.001,
                      max_retries=1, timeout=5.0, research_enabled=False, **kw)


def smart_run(m: Mock, db: Database, target: int, seed: int, brief: dict | None = None):
    cfg = m.cfg(db.path, target=target, seed=seed)
    engine = build_engine(cfg, db, Brief(**(brief or BRIEF)), lambda e: None, None)
    r0, d0, t0 = len(m.rd.calls), len(m.dns.queries), time.time()
    res = engine.run()
    return res, dict(secs=round(time.time() - t0, 1), rdap=len(m.rd.calls) - r0, dns=len(m.dns.queries) - d0)


def section_runs(m: Mock, n: int = 10, target: int = 20) -> dict:
    db = Database(os.path.join(tempfile.mkdtemp(), "runs.sqlite3"))      # ONE db: consecutive runs share the store
    rows, shown = [], []
    for i in range(n):
        res, st = smart_run(m, db, target, seed=i + 1)
        shown += [r["domain"] for r in res.rows]
        rows.append(dict(run=i + 1, stop=res.stop_reason, found=len(res.rows), **st, errors=res.errors[:1]))
    ok = sum(r["stop"] == "target_reached" for r in rows)
    bad = [r["stop"] for r in rows if r["stop"] in ("exhausted", "round_limit")]
    print("\n== 10 consecutive Smart runs (target %d, shared DB, ~4%% free world)" % target)
    for r in rows:
        print(f"  run {r['run']:>2}: {r['stop']:<15} found={r['found']:>3}  {r['secs']:>5}s  rdap={r['rdap']:>3}  dns={r['dns']:>4} {r['errors'] or ''}")
    dup = len(shown) - len(set(shown))
    print(f"  target_reached {ok}/10 (need >=9) | exhausted/round_limit: {len(bad)} (need 0) | duplicate names: {dup}")
    return dict(rows=rows, ok=ok, bad=len(bad), dup=dup, passed=ok >= 9 and not bad and not dup,
                rdap=sum(r["rdap"] for r in rows), found=sum(r["found"] for r in rows))


def section_quality(m: Mock) -> dict:
    from englishdomain.judge import get_judge
    from englishdomain.judge.golden import BAD
    db = Database(os.path.join(tempfile.mkdtemp(), "q.sqlite3"))
    res, _ = smart_run(m, db, 50, seed=99)
    names = [r["domain"].rsplit(".", 1)[0] for r in res.rows][:50]
    from englishdomain.lex import get_lexicon
    judge, brief = get_judge(m.cfg(db.path), lexicon=get_lexicon(m.cfg(db.path), db), llm=None, db=db), Brief(**BRIEF)   # same wiring as the engine
    js = [judge.judge(Candidate(n, "x", "legacy"), brief) for n in names]
    golden = sorted(set(names) & set(BAD))
    tm = [(j.name, round(j.score)) for j in js if "trademark_like" in j.flags and j.score > 55]
    rej = [j.name for j in js if j.verdict == "reject"]
    print(f"\n== Top-{len(names)} of a target-50 run ({res.stop_reason})")
    print(f"  golden bad names shown: {golden or 'none'} | trademark_like >55: {tm or 'none'} | judge rejects: {rej or 'none'}")
    return dict(n=len(names), golden=golden, tm=tm, rej=rej, passed=len(names) == 50 and not golden and not tm and not rej)


def section_classic(m: Mock, smart: dict, target: int = 20, n: int = 3) -> dict:
    from englishdomain.pipeline import Finder
    calls = found = 0
    for i in range(n):
        db = Database(os.path.join(tempfile.mkdtemp(), "c.sqlite3"))
        cfg = m.cfg(db.path, target=target, seed=i + 1, kinds="invented", wiktionary_api="http://127.0.0.1:9/w")
        c0 = len(m.rd.calls)
        res = Finder(cfg, db).run()
        calls, found = calls + len(m.rd.calls) - c0, found + len(res.rows)
    classic, smart_pa = calls / max(found, 1), smart["rdap"] / max(smart["found"], 1)
    cut = 1 - smart_pa / classic
    print(f"\n== RDAP calls per accepted name (same mock world, preflight included on both sides)")
    print(f"  Classic (kinds=invented, {n} runs): {calls} calls / {found} found = {classic:.1f}")
    print(f"  Smart   (10 runs above)           : {smart['rdap']} calls / {smart['found']} found = {smart_pa:.1f}  -> reduction {cut:.0%} (need >=60%)")
    return dict(classic=round(classic, 2), smart=round(smart_pa, 2), cut=round(cut, 3), passed=cut >= 0.60)


def section_sessions(m: Mock) -> dict:
    db = Database(os.path.join(tempfile.mkdtemp(), "s.sqlite3"))
    allnames, not_free = [], []
    for i in range(3):                                           # three "restarts": a brand-new engine each time
        res, _ = smart_run(m, db, 15, seed=100 + i)
        allnames += [r["domain"] for r in res.rows]
        not_free += [r["domain"] for r in res.rows if WORLD.is_free(r["domain"]) is False]
    dup = len(allnames) - len(set(allnames))
    print(f"\n== 3 sessions with restarts: {len(allnames)} names shown, duplicates {dup}, shown-but-not-free (ground truth) {len(not_free)}")
    return dict(total=len(allnames), dup=dup, not_free=len(not_free), passed=dup == 0 and not not_free and len(allnames) >= 45)


def section_sigint(m: Mock) -> dict:
    path = os.path.join(tempfile.mkdtemp(), "k.sqlite3")
    env = {**os.environ, **m.env(path), "PYTHONPATH": ROOT}
    cmd = [sys.executable, "-m", "englishdomain.cli", "smart", "--brief", "short AI names classical", "--target", "40",
           "--llm", "none", "--json", "--quiet", "--seed", "5"]
    p = subprocess.Popen(cmd, env=env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t0, seen_rows = time.time(), 0
    while time.time() - t0 < 120 and p.poll() is None and seen_rows < 25:
        time.sleep(0.5)
        try:
            with sqlite3.connect(path, timeout=5) as c:
                seen_rows = c.execute("SELECT COUNT(*) FROM avail_seen").fetchone()[0]
        except sqlite3.Error:
            pass
    p.send_signal(signal.SIGINT)
    try:
        out1, err1 = p.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill(); out1, err1 = p.communicate()
    with sqlite3.connect(path) as c:
        first = c.execute("SELECT stop_reason FROM runs ORDER BY id").fetchall()
        saved = c.execute("SELECT COUNT(*) FROM brain_state").fetchone()[0]
    r2 = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=300)
    try:
        data = json.loads(r2.stdout)
    except ValueError:
        data = {}
    with sqlite3.connect(path) as c:
        runs = [x[0] for x in c.execute("SELECT stop_reason FROM runs ORDER BY id")]
        shown = [x[0] for x in c.execute("SELECT domain FROM displayed")]
    dup = len(shown) - len(set(shown))
    ok = (first and first[0][0] == "interrupted" and saved >= 1 and data.get("stop_reason") == "target_reached" and dup == 0
          and all(WORLD.is_free(d) for d in shown))
    print(f"\n== kill -INT mid-run then resume: 1st run={first[0][0] if first else '?'} (rc={p.returncode}, avail_seen at kill={seen_rows}),"
          f" checkpoint rows={saved}, 2nd run={data.get('stop_reason')} found={data.get('found')}, runs={runs}, duplicates={dup}")
    if not ok:
        print("  stderr1:", (err1 or "")[-300:], "| stderr2:", (r2.stderr or "")[-300:])
    return dict(first=first[0][0] if first else None, second=data.get("stop_reason"), dup=dup, passed=bool(ok))


def section_smoke(m: Mock) -> dict:
    db = Database(os.path.join(tempfile.mkdtemp(), "m.sqlite3"))
    out = []
    for i in range(3):
        res, st = smart_run(m, db, 10, seed=7 + i)
        out.append(res.stop_reason)
    blocked = sys.argv[sys.argv.index("--block") + 1] if "--block" in sys.argv else "(none)"
    mods = {k: (k in sys.modules) for k in ("dns", "pronouncing", "vaderSentiment", "nltk", "pyphen")}
    print(f"smoke blocked={blocked}: {out}; imported now: {mods}")
    return dict(blocked=blocked, stops=out, passed=all(s == "target_reached" for s in out))


def main() -> int:
    want = [a for a in sys.argv[1:] if not a.startswith("-") and a in ("runs", "quality", "classic", "sessions", "sigint", "smoke")]
    if "--block" in sys.argv:
        want = want or ["smoke"]
    want = want or ["runs", "quality", "classic", "sessions", "sigint"]
    results: dict = {}
    with Mock() as m:
        if "smoke" in want:
            results["smoke"] = section_smoke(m)
        if "runs" in want or "classic" in want:
            results["runs"] = section_runs(m)
        if "quality" in want:
            results["quality"] = section_quality(m)
        if "classic" in want:
            results["classic"] = section_classic(m, results["runs"])
        if "sessions" in want:
            results["sessions"] = section_sessions(m)
        if "sigint" in want:
            results["sigint"] = section_sigint(m)
    print("\n== SUMMARY")
    for k, v in results.items():
        print(f"  {k:<9} {'PASS' if v.get('passed') else 'FAIL'}")
    if "--block" not in sys.argv:
        with open(os.path.join(ROOT, "bench_results.json"), "w") as f:
            json.dump(results, f, indent=1, default=str)
    return 0 if all(v.get("passed") for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
