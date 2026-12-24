"""Golden set + metrics. Run: python -m englishdomain.judge.golden
GOOD = names a human would be happy to register as a brand; BAD = junk collocations, negative or accidental
words, unpronounceable strings, obscure chemistry. Written by hand; note the judge was tuned against it."""
from __future__ import annotations

GOOD = """nexora cognix lumera verito sophion aurelio mentora novira veltra kalonis zenara orivia lumina vireo
cogito mindora thinkra axiora lexora vantora cerebra cognora sophara mnemora theora noema noetic praxis kairos
ethos mentis animus algora tensora quantora synthia orbita lumio vestria alnera corvino tavora melira sonoro
kelvora ravina dorixa elvira nuvola zolara perion lavora minera talora vorena silvio brivo
nimbus lucent clarity zephyr cobalt ember harbor meadow summit anchor beacon cascade horizon lantern origami
velvet sparrow falcon maple quartz saffron meridian aurora vector kernel cipher lattice
sparkly brightly mindful sunpeak brainwave starlight moonbeam sunflower bluebird stonebridge lightwave
clearpath openmind wisegrove goldleaf silverfox greenleaf brightmind quickwit sharpmind newdawn rivermind
eloquent cadence lyric sonnet verse prism spectra lumen solace elara norah sorina luminary
curio intellex cogent sagely logica mnemonic phenom atlas""".replace("?", "").split()

JUNK = """weakpulse heavyloss fetalloss sexualact secondwar hijackwar installwindows aminomethane dichloride
secondfloor thirdparty nextstep downloadfiles readbooks checkemail viewpage usedcars freeshipping bestprice
topsellers newarrivals dailyupdates onlineshop mypage yourhome thesecond anothertime weeklynews openwindows
lowpulse sadnesslab painpoint killswitch badluck lostsoul deadlock deathbyte warzone cancerlab painclinic
crimescene bloodbank tumorlab fatalerror hatespeech cruelworld poisonivy gravedigger corpsecare ruinedlife
failedtest brokenheart toxicwaste""".split()

OTHER = """xqzvtrk brkltn zzzzyx tlonik pfftkrs qwrtyp vbnmxz kjhgfd bcdfgh rtyplk gnrkvt
hjklmn xcvbnm sdfghj trkpsvn zxcvbn wqxzkj ptkhnbr ghstvrk mnbvcxz fgtrdsw qqxjzt vvkwzx aeiouea iiuuaaoo
expertsexchange whorepresents therapistfinder penisland pissoff shitakestore analsearch sexlessmind cumulatedsex
tetrahedral trinitrotoluene methylamine polyethylene dimethylsulfoxide phosphorylation hydrochloride
tetrachloride isopropanol nitrobenzene bicarbonate sulphuric acetylsalicylic deoxyribose ethylbenzene""".split()

JUNK += """secondhandloss heavyburden weakmind lazydays sickday tiredeyes lonelyhearts angrybirdsx darkcrypto
smellyshoes uglyduckling dirtylaundry rottenapples cheatcodes liarsclub fakenews scamalert fraudwatch
installplugins sendmessages buyitems paybills seenotes getlinks""".split()
BAD = JUNK + OTHER


def roc_auc(pos: list, neg: list) -> float:
    """Probability a random good name outscores a random bad one (ties count half)."""
    wins = 0.0
    for p in pos:
        for n in neg:
            wins += 1.0 if p > n else (0.5 if p == n else 0.0)
    return wins / (len(pos) * len(neg)) if pos and neg else 0.0


def evaluate(judge=None, floor: float = 60.0) -> dict:
    """Judge GOOD and BAD; return AUC, acceptance rates, worst misses and flag counts."""
    from . import get_judge
    from ..contracts import Brief, Candidate
    judge = judge or get_judge()
    brief = Brief(quality_floor=floor)
    mk = lambda ns: [Candidate(name=n, recipe="golden", family="legacy") for n in ns]
    jg, jb = judge.judge_many(mk(GOOD), brief), judge.judge_many(mk(BAD), brief)
    flags: dict = {}
    for j in jg + jb:
        for f in j.flags:
            flags[f] = flags.get(f, 0) + 1
    return {
        "auc": roc_auc([j.score for j in jg], [j.score for j in jb]),
        "good_ok": sum(j.verdict != "reject" for j in jg) / len(jg),
        "bad_rejected": sum(j.verdict == "reject" for j in jb) / len(jb),
        "worst_good": sorted(((j.score, j.name, j.verdict) for j in jg))[:10],
        "worst_bad": sorted(((-j.score, j.name, j.verdict) for j in jb))[:10],
        "flags": flags, "n_good": len(jg), "n_bad": len(jb),
    }


def main() -> None:
    r = evaluate()
    print("golden set: %d good, %d bad" % (r["n_good"], r["n_bad"]))
    print("ROC-AUC %.3f | good accepted/maybe %.1f%% | bad rejected %.1f%%"
          % (r["auc"], 100 * r["good_ok"], 100 * r["bad_rejected"]))
    print("10 worst good (score, name, verdict):")
    for s, n, v in r["worst_good"]:
        print("   %5.1f %-16s %s" % (s, n, v))
    print("10 worst bad (score, name, verdict):")
    for s, n, v in r["worst_bad"]:
        print("   %5.1f %-16s %s" % (-s, n, v))
    print("flag counts:", dict(sorted(r["flags"].items(), key=lambda kv: -kv[1])))


if __name__ == "__main__":
    main()
