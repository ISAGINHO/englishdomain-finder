"""Hunt checkpoint / resume (brain_arms + brain_state). A stopped, interrupted or crashed run resumes cheaply."""
from __future__ import annotations

import random

from ..contracts import Candidate, Judgement
from .funnel import Item


def resume(e) -> None:
    st = e.bdb.get_state(e._state_key)
    if not st:
        return
    b = e.brief
    e.epoch = int(st.get("epoch", 0)) + 1
    e.eff_lo = max(b.min_len, min(int(st.get("eff_lo", e.eff_lo)), e.eff_lo))
    e.eff_hi = min(b.max_len, max(int(st.get("eff_hi", e.eff_hi)), e.eff_hi))
    e.extra_themes = [t for t in st.get("extra_themes", []) if isinstance(t, str)]
    e.known_roots = set(st.get("known_roots", []))
    items = [d for d in st.get("backlog", []) if isinstance(d, dict) and "c" in d and "j" in d]
    try:
        ok = set(e.store.unseen([d["c"].get("name", "") for d in items], e.tld))
    except Exception:                    # noqa: BLE001
        ok = set()
    for d in items:
        try:
            c = Candidate(**{**d["c"], "parts": tuple(d["c"].get("parts", ())), "themes": tuple(d["c"].get("themes", ()))})
            if c.name in ok:
                e.pending[c.name] = Item(c, Judgement(c.name, **d["j"]), d.get("arm", ""), d.get("theme", ""))
                e.seen.add(c.name)
        except (TypeError, KeyError):
            continue
    e.pool.reset(random.Random(f"{e.seed}:{e.epoch}"))
    e.note(f"Resumed an earlier hunt for this brief: {len(e.pending)} judged names were waiting, "
           f"length window {e.eff_lo}-{e.eff_hi}, {len(e.extra_themes)} extra themes.", "resume")


def save(e, force: bool = False) -> None:
    try:
        buf, e.found_buf = e.found_buf, []
        e.bdb.record_found_many(buf)
        e.bdb.save_arms(e.tld, [a.row() for a in e.bandit.arms.values() if a.step == e.bandit.step])
        if force or e.counters["batches"] % 5 == 0:
            top = sorted(e.pending.values(), key=lambda i: -i.j.score)[:e.settings.backlog_max]
            backlog = [{"c": {"name": i.cand.name, "recipe": i.cand.recipe, "family": i.cand.family,
                              "parts": list(i.cand.parts), "rationale": i.cand.rationale, "themes": list(i.cand.themes)},
                        "j": {"score": i.j.score, "verdict": i.j.verdict, "parts": i.j.parts,
                              "reasons": list(i.j.reasons)[:4], "flags": list(i.j.flags)},
                        "arm": i.arm, "theme": i.theme} for i in top]
            e.bdb.set_state(e._state_key, {"epoch": e.epoch, "eff_lo": e.eff_lo, "eff_hi": e.eff_hi,
                                           "extra_themes": e.extra_themes, "backlog": backlog,
                                           "known_roots": sorted(e.known_roots)[:4000]})
    except Exception as ex:              # noqa: BLE001 - a checkpoint failure must not stop the hunt
        e.errors.append(f"checkpoint failed: {ex}")
