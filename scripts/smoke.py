import os, sys, tempfile, time
sys.path.insert(0, os.getcwd()); sys.path.insert(0, os.path.join(os.getcwd(), "tests"))
from mock_dns import MockDns, MockRdap
from bench_world import HashWorld
from englishdomain.config import Config
from englishdomain.db import Database
from englishdomain.contracts import Brief
from englishdomain.ui.engine_factory import build_engine

target = int(sys.argv[1]) if len(sys.argv) > 1 else 5
tmp = tempfile.mkdtemp()
world = HashWorld()
with MockRdap() as rd, MockDns() as dns:
    rd.registered = world; dns.registered = world
    os.environ["EDF_AVAIL_DNS_SERVERS"] = dns.server
    cfg = Config(db_path=os.path.join(tmp, "s.sqlite3"), rdap_bootstrap=rd.bootstrap, tld="si", min_interval=0.0,
                 backoff_base=0.001, max_retries=1, timeout=5.0, target=target, seed=1)
    db = Database(cfg.db_path)
    evs = []
    eng = build_engine(cfg, db, Brief(text="short AI names, classical feel", themes=("ai_tech",), style=("classical",)), evs.append, None)
    print(type(eng).__name__)
    t0 = time.time()
    res = eng.run()
    print("reason", res.stop_reason, "rows", len(res.rows), "secs", round(time.time() - t0, 1), "rdap_calls", len(rd.calls), "dns_q", len(dns.queries))
    print({k: res.counters.get(k) for k in ("generated", "judged", "judge_pass", "dns_checked", "rdap_checked", "available", "shown")})
    for r in res.rows[:10]:
        print(r.get("domain"), r.get("score"), r.get("recipe") or r.get("pos"), "|", (r.get("definition") or "")[:70])
    print("errors", res.errors[:3])
