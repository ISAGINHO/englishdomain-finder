"""Quality read-through through the REAL Smart engine: 100 shown names for 'short AI names, classical feel'."""
import os, sys, tempfile
sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "scripts")]
import bench
from englishdomain.db import Database
with bench.Mock() as m:
    db = Database(os.path.join(tempfile.mkdtemp(), "rt.sqlite3"))
    res, st = bench.smart_run(m, db, 100, seed=11)
print(res.stop_reason, st)
rows = sorted(res.rows, key=lambda r: -(r.get("score") or 0))
fam = {}
for r in rows: fam[r.get("recipe") or r.get("pos")] = fam.get(r.get("recipe") or r.get("pos"), 0) + 1
print(fam)
for r in rows:
    print(f"{r['domain'].split('.')[0]:<10}{r.get('score') or 0:5.1f} {str(r.get('pos') or ''):<10}{(r.get('definition') or '')[:80]}")
