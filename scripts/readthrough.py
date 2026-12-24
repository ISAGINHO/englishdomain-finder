"""Quality read-through: 100 offline names for 'short AI names, classical feel' with scores and rationales."""
import os, random, sys, tempfile
sys.path[:0] = [os.getcwd()]
os.environ["EDF_LEX_USE_NETWORK"] = "0"
from englishdomain.config import Config
from englishdomain.contracts import Brief, GenContext
from englishdomain.db import Database
from englishdomain.gen import make_generators
from englishdomain.judge import get_judge
from englishdomain.lex import get_lexicon

db = Database(os.path.join(tempfile.mkdtemp(), "r.sqlite3"))
lex, judge = get_lexicon(Config(), db), get_judge(Config(), lexicon=None, llm=None, db=db)
brief = Brief(text="short AI names, classical feel", themes=("ai_tech",), style=("classical",), min_len=5, max_len=7)
seen, out = set(), []
for g in make_generators():
    it = g.stream(GenContext(brief, lex, random.Random(3), seen.__contains__))
    for _, c in zip(range(60), it):
        if c.name not in seen:
            seen.add(c.name); out.append(c)
js = judge.judge_many(out, brief)
rows = sorted(zip(js, out), key=lambda t: -t[0].score)
acc = [r for r in rows if r[0].score >= brief.quality_floor]
print("generated", len(rows), "above floor", len(acc))
pick = acc[:100]
fam = {}
for j, c in pick: fam[c.recipe] = fam.get(c.recipe, 0) + 1
print("recipes in top100:", fam)
for j, c in pick[:100]:
    print(f"{c.name:<9}{j.score:5.1f} {c.recipe:<18}{c.rationale[:78]}")
