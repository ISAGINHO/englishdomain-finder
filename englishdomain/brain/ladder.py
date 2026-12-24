"""Escalation ladder: the cure for "it always stops". The quality floor is never touched; the search is widened.

Order (a)-(e), each announced with a `note` event even when it has nothing to do (then it says "skipped"):
 (a) switch recipe weights   (b) widen length +-1 inside the brief's range   (c) pull extra roots
 (d) broaden to neighbouring themes   (e) ask the LLM for new roots.   (f) only then stop with "exhausted".
"""
from __future__ import annotations

from collections import deque

NEIGHBORS = {
    "ai_tech": ("science_math", "mind_knowledge"), "science_math": ("ai_tech", "nature_energy"),
    "mind_knowledge": ("ai_tech", "creative_media"), "business_finance": ("ai_tech", "mind_knowledge"),
    "creative_media": ("mind_knowledge", "business_finance"), "nature_energy": ("science_math", "creative_media"),
}
STEP_IDS = ("a", "b", "c", "d", "e")


class Ladder:
    def __init__(self, engine):
        self.e = engine
        self.level = 0                       # steps (a..e) already applied since the last recovery
        self.window: deque = deque(maxlen=400)   # (successes, cost) per batch
        self.mult = 1.0                      # window multiplier (grows when a pass found nothing to widen)
        self.quiet = False                   # the "nothing left" note was already given

    # ---- yield window -------------------------------------------------------------------
    def add(self, successes: float, cost: float) -> None:
        self.window.append((successes, cost))

    def recent(self) -> tuple[float, float]:
        """(successes, cost) over the most recent batches covering at least the window's cost (or all we have)."""
        need = self.e.settings.window_cost * self.mult
        s = c = 0.0
        for su, co in reversed(self.window):
            s, c = s + su, c + co
            if c >= need:
                break
        return s, c

    def low_yield(self) -> bool:
        s, c = self.recent()
        need = self.e.settings.window_cost * self.mult
        return c >= need and (s / c) < self.e.settings.yield_threshold

    def recovered(self) -> bool:
        s, c = self.recent()
        need = self.e.settings.window_cost * self.mult
        return self.level > 0 and c >= need / 2 and c > 0 and (s / c) >= self.e.settings.yield_threshold

    def recover(self) -> None:
        self.e.note("Yield recovered: the widened search is paying off again.", "ok")
        self.level, self.mult, self.quiet = 0, 1.0, False

    # ---- escalation ---------------------------------------------------------------------
    def escalate(self, reason: str) -> str:
        """reason: 'low_yield' | 'exhausted'. Returns 'continue' or 'stop' (stop only for 'exhausted' after (a)-(e))."""
        e = self.e
        self.window.clear()                  # new regime: measure the effect of what we change from scratch
        if self.level == 0:
            e.note("Yield is low" if reason == "low_yield" else "Every generator stream is exhausted for the "
                   "current settings", "start")
        fns = (self._a_weights, self._b_length, self._c_roots, self._d_themes, self._e_llm)
        while self.level < len(fns):
            idx = self.level
            self.level += 1
            try:
                changed, msg = fns[idx]()
            except Exception as ex:          # noqa: BLE001 - a failing step must never kill the run
                changed, msg = False, f"failed ({ex})"
            e.note(f"Ladder ({STEP_IDS[idx]}): {msg if changed else 'skipped, ' + msg}", STEP_IDS[idx])
            if changed:
                e.revive()
                return "continue"
        if reason == "exhausted":
            return "stop"
        self.mult = min(self.mult * 2, 8.0)  # alive but poor: keep going, re-test less often, never lower the floor
        if not self.quiet:
            self.quiet = True
            e.note("Nothing left to widen automatically. The search continues at the current yield; your quality "
                   "floor is never lowered automatically.", "f")
        return "continue"

    # ---- steps ------------------------------------------------------------------------------
    def _a_weights(self):
        e = self.e
        evidence = sum(1 for a in e.bandit.arms.values() if a.checks > 0)
        parked = sum(1 for a in e.bandit.arms.values() if a.exhausted)
        if not evidence and not parked:
            return False, "no recipe evidence to re-weight yet."
        e.bandit.soften(0.3)
        e.bump_epoch()
        return True, f"softened old evidence on {evidence} arms and gave {parked} parked arms a fresh stream."

    def _b_length(self):
        e, b = self.e, self.e.brief
        lo, hi = max(b.min_len, e.eff_lo - 1), min(b.max_len, e.eff_hi + 1)
        if (lo, hi) == (e.eff_lo, e.eff_hi):
            return False, f"length window {e.eff_lo}-{e.eff_hi} already covers your range {b.min_len}-{b.max_len}."
        old = (e.eff_lo, e.eff_hi)
        e.eff_lo, e.eff_hi = lo, hi
        e.rebuild_arms()
        return True, f"widened name length from {old[0]}-{old[1]} to {lo}-{hi}."

    def _c_roots(self):
        e, lex = self.e, self.e.lexicon
        texts = [t for t in dict.fromkeys([e.brief.text, *e.brief.keywords, *e.themes_in_play()]) if t]
        novel, seen = [], set(e.known_roots)
        for t in texts[:8]:
            try:
                for m in lex.expand_theme(t, limit=60) or []:
                    if m.text not in seen:
                        seen.add(m.text)
                        novel.append(m)
            except Exception:                # noqa: BLE001
                continue
        harvest = getattr(lex, "harvest", None)
        if callable(harvest):
            try:
                got = harvest(e.brief.text or " ".join(e.themes_in_play()))
                novel += [m for m in (got if isinstance(got, (list, tuple)) else []) if getattr(m, "text", "") not in seen]
            except Exception:                # noqa: BLE001
                pass
        if not novel:
            return False, "the lexicon has no new roots for this brief."
        try:
            lex.learn(novel)
        except Exception:                    # noqa: BLE001
            pass
        e.known_roots.update(m.text for m in novel)
        return True, f"pulled {len(novel)} extra roots from the lexicon."

    def _d_themes(self):
        e = self.e
        cur = set(e.themes_in_play())
        add = [n for t in list(cur) for n in NEIGHBORS.get(t, ()) if n not in cur]
        add = list(dict.fromkeys(add))[:3]
        if not add:
            return False, "no neighbouring themes to add."
        e.extra_themes.extend(t for t in add if t not in e.extra_themes)
        e.rebuild_arms()
        return True, f"broadened to neighbouring themes: {', '.join(add)}."

    def _e_llm(self):
        e = self.e
        if not e.director.usable:
            return False, "no AI helper is available (or its call budget is used up)."
        found = []
        for theme in (e.themes_in_play() or [e.brief.text[:40] or "general"])[:3]:
            found += e.director.propose_roots(theme, e.known_roots)
        found = [m for m in found if m.text not in e.known_roots]
        if not found:
            return False, "the AI helper had no valid new roots."
        e.known_roots.update(m.text for m in found)
        return True, f"the AI helper proposed {len(found)} new roots (validated, never trusted as dictionary fact)."
