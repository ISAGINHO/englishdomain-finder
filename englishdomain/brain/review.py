"""Learning from the user (likes/dislikes -> bounded priors) and periodic self-review (human notes)."""
from __future__ import annotations


def learn_feedback(e) -> None:
    try:
        fb = e.store.feedback() or []
    except Exception:                # noqa: BLE001
        return
    liked = {r["domain"] for r in fb if r.get("signal") in ("like", "star", "bought") and r.get("domain")}
    disliked = {r["domain"] for r in fb if r.get("signal") == "dislike" and r.get("domain")} - liked
    if not liked and not disliked:
        return
    lab = lambda ds: sorted({d.split(".")[0] for d in ds})  # noqa: E731
    try:
        e.judge.learn(lab(liked), lab(disliked))
    except Exception as ex:          # noqa: BLE001
        e.note(f"The judge could not learn from your feedback ({ex}).", "learn")
    info = e.bdb.found_info(sorted(liked | disliked))
    tally: dict[tuple, list] = {}
    for d, i in info.items():
        t = tally.setdefault((i.get("recipe") or "", i.get("theme") or ""), [0, 0])
        t[0 if d in liked else 1] += 1
    for (r, th), (up, down) in tally.items():
        if r:
            e.bandit.set_prior(r, th, 0.75 * up, 0.75 * down)
    e.note(f"Learning from your feedback: {len(liked)} liked, {len(disliked)} disliked names nudge the "
              f"strategy priors (bounded; the quality floor is unchanged).", "learn")


def review(e) -> None:
    """Periodic self-review: human notes plus bounded prior adjustments (LLM critique if available)."""
    table = e.arm_table()
    by: dict[str, list] = {}
    for r in table:
        x = by.setdefault(r["recipe"], [0.0, 0.0])
        x[0] += r["checks"]
        x[1] += r["successes"]
    for rec, (ch, su) in by.items():
        if ch >= 100 and su == 0 and rec not in e._dropped:
            e._dropped.add(rec)
            e.note(f"Recipe {rec} dropped: 0 of {int(ch)} checks available.", "review")
    crit = e.director.critique({"arms": table[:60]})
    for rec in crit.get("push", []):
        cur = e.bandit.priors.get((rec, ""), [0.0, 0.0])
        e.bandit.set_prior(rec, "", cur[0] + 0.5, cur[1])
        ch, su = by.get(rec, [0, 0])
        e.note(f"Recipe {rec} favoured: {su:.0f} of {ch:.0f} recent checks available.", "review")
    for rec in crit.get("drop", []):
        cur = e.bandit.priors.get((rec, ""), [0.0, 0.0])
        e.bandit.set_prior(rec, "", cur[0], cur[1] + 1.0)
    for th in crit.get("push_themes", []):
        cur = e.bandit.priors.get(("", th), [0.0, 0.0])
        e.bandit.set_prior("", th, cur[0] + 0.5, cur[1])
    for th in crit.get("drop_themes", []):
        cur = e.bandit.priors.get(("", th), [0.0, 0.0])
        e.bandit.set_prior("", th, cur[0], cur[1] + 1.0)
