"""SmartEngine: the Brain's orchestrator (implements the contract's `Engine`)."""
from __future__ import annotations

import hashlib
import random
import threading
import time
from dataclasses import dataclass, field

from ..contracts import Brief
from . import checkpoint, collab, review
from .bandit import Bandit
from .director import Director
from .funnel import BatchFailure, Funnel, Item, is_unavailable_error
from .ladder import Ladder
from .llm import get_llm
from .mux import StreamPool, normalize_generators
from .settings import BrainSettings
from .state import BrainDB


@dataclass
class _LocalRunResult:                  # used only if englishdomain.pipeline cannot be imported
    run_id: int
    rows: list
    stop_reason: str
    errors: list = field(default_factory=list)
    counters: dict = field(default_factory=dict)


def _run_result(*a):
    try:
        from ..pipeline import RunResult
    except Exception:                   # noqa: BLE001
        RunResult = _LocalRunResult
    return RunResult(*a)


class SmartEngine:
    def __init__(self, cfg, db, brief: Brief, progress=None, llm=None, *, lexicon=None, mux_factory=None,
                 judge=None, checker=None, store=None, settings: BrainSettings | None = None):
        self.cfg, self.db, self.brief = cfg, db, brief
        self.progress = progress or (lambda ev: None)
        self.llm = get_llm(llm, cfg) if (llm is None or isinstance(llm, str)) else llm
        self.settings = settings or BrainSettings.from_env()
        self._inj = dict(lexicon=lexicon, mux_factory=mux_factory, judge=judge, checker=checker, store=store)
        self.tld = (brief.tld or getattr(cfg, "tld", "") or "si").strip().lower().lstrip(".")
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        seed = getattr(cfg, "seed", None)
        self.seed = str(seed) if seed is not None else str(random.SystemRandom().random())
        self.counters = {k: 0 for k in ("generated", "judged", "judge_pass", "cache_hits", "dns_checked",
                                        "rdap_checked", "available", "shown", "batches")}
        self.seen: set[str] = set()
        self.pending: dict[str, Item] = {}
        self.dry: dict[str, int] = {}
        self.rows: list[dict] = []
        self.found_buf: list[tuple] = []
        self.found = 0
        self.run_id = 0
        self.epoch = 0
        self.errors: list[str] = []
        self.notes: list[str] = []
        self.known_roots: set[str] = set()
        self.extra_themes: list[str] = []
        self._dropped: set[str] = set()
        self._ready = False
        lo, hi = self._initial_window()
        self.eff_lo, self.eff_hi = lo, hi
        self.bdb = None
        self.bandit = Bandit(random.Random(self.seed + ":bandit"), self.settings.decay, self.settings.explore)
        self.ladder = Ladder(self)
        self.funnel = Funnel(self)
        self.pool = None
        self.director = None

    # ---- public API ---------------------------------------------------------------------------------
    def stop(self) -> None:
        self.stop_event.set()

    def arm_table(self) -> list[dict]:
        return self.bandit.table()

    def run(self):
        self._setup()
        cfg, db = self.cfg, self.db
        self.run_id = db.start_run(cfg.target, self.tld)
        try:
            reason = self._hunt()
        except BaseException as ex:      # Ctrl-C / Streamlit Stop / crash: keep records honest, then propagate
            checkpoint.save(self, True)
            db.finish_run(self.run_id, found=self.found, stop_reason="interrupted", notes="\n".join(self.errors[:30]))
            self.emit(type="error", msg=f"Run interrupted: {ex!r}. Progress was saved; running again resumes.")
            raise
        checkpoint.save(self, True)
        rows = db.displayed(self.run_id)
        by_kind: dict[str, int] = {}
        for r in rows:
            by_kind[r.get("name_kind") or "legacy"] = by_kind.get(r.get("name_kind") or "legacy", 0) + 1
        expl = self._explanation() if reason == "exhausted" else ""
        if expl:
            self.notes.append(expl)
            self.bdb.add_note(self.run_id, expl, "exhausted")
        c = dict(self.counters, found_by_kind=by_kind, notes=list(self.notes), explanation=expl,
                 ladder_level=self.ladder.level, llm_calls=self.director.calls, arms=self.arm_table()[:50])
        db.finish_run(self.run_id, found=len(rows), rdap_checks=self.counters["rdap_checked"],
                      http_requests=self.counters["rdap_checked"], stop_reason=reason,
                      notes=(expl + "\n" if expl else "") + "\n".join(self.errors[:30]))
        self.emit(type="done", found=len(rows), msg=reason)
        return _run_result(self.run_id, rows, reason, list(self.errors), c)

    # ---- hooks used by the ladder / funnel --------------------------------------------------------------
    def emit(self, **ev) -> None:
        try:
            self.progress(ev)
        except Exception:                # noqa: BLE001 - a broken UI callback must not kill the hunt
            pass

    def note(self, msg: str, step: str = "") -> None:
        self.notes.append(msg)
        try:
            self.bdb.add_note(self.run_id, msg, step)
        except Exception:                # noqa: BLE001
            pass
        self.emit(type="note", msg=msg, step=step)

    def themes_in_play(self) -> list[str]:
        return list(dict.fromkeys([*self.brief.themes, *self.extra_themes]))

    def pull_range(self, arm) -> tuple[int, int]:
        lo, hi = max(arm.lo, self.eff_lo), min(arm.hi, self.eff_hi)
        return (lo, hi) if lo <= hi else (arm.lo, arm.hi)

    def bump_epoch(self) -> None:
        self.epoch += 1
        self.pool.reset(random.Random(f"{self.seed}:{self.epoch}"))

    def revive(self) -> None:
        for a in self.bandit.arms.values():
            a.exhausted = False
        self.dry.clear()
        self.pool.reset()

    def rebuild_arms(self) -> None:
        """Create any arm that the current recipes x themes x length buckets imply (existing arms keep evidence)."""
        recipes = [r for r in self.pool.recipes()
                   if not self.brief.families or self.pool.family(r) in self.brief.families or r in self.brief.families]
        themes = self.themes_in_play() or [""]
        b = self.brief
        for k in range(b.min_len // 2, b.max_len // 2 + 1):
            lo, hi = max(2 * k, b.min_len), min(2 * k + 1, b.max_len)
            if lo > hi or hi < self.eff_lo or lo > self.eff_hi:
                continue
            for r in recipes:
                for t in themes:
                    key = f"{r}|{t}|{lo}-{hi}"
                    self.bandit.add(r, t, lo, hi, self._saved_arms.get(key))

    # ---- setup -----------------------------------------------------------------------------------------------
    def _initial_window(self) -> tuple[int, int]:
        b, s = self.brief, self.settings
        lo, hi = max(b.min_len, s.sweet_lo), min(b.max_len, s.sweet_hi)
        if "short" in b.style:
            lo, hi = b.min_len, min(b.max_len, b.min_len + 2)
        return (lo, hi) if lo <= hi else (b.min_len, b.max_len)

    def _setup(self) -> None:
        if self._ready:
            return
        inj, db = self._inj, self.db
        self.bdb = BrainDB(db)
        self.lexicon = inj["lexicon"] or collab.load("lexicon", cfg=self.cfg, db=db)
        factory = inj["mux_factory"]
        gens = factory(self.brief) if callable(factory) else collab.load("mux", cfg=self.cfg, db=db, lexicon=self.lexicon,
                                                                         brief=self.brief)
        gens = normalize_generators(gens)
        if not gens:
            raise RuntimeError("module gen not installed (no generators available)")
        self.judge = inj["judge"] or collab.load("judge", cfg=self.cfg, db=db, lexicon=self.lexicon, llm=self.llm)
        self.checker = inj["checker"] or collab.load("checker", cfg=self.cfg, db=db, tld=self.tld)
        self.store = inj["store"] or collab.load_store(db)
        self.pool = StreamPool(gens, self.lexicon, random.Random(f"{self.seed}:{self.epoch}"), self.seen.__contains__)
        self.director = Director(self.llm, self.bdb, self.lexicon, self.settings, notify=lambda m: self.note(m, "llm"))
        self._saved_arms = {a["arm"]: a for a in self.bdb.load_arms(self.tld)}
        self.bandit.step = max([a["step"] for a in self._saved_arms.values()] or [0])   # keep decay consistent
        self._state_key = hashlib.sha1("|".join(map(str, (
            self.tld, self.brief.text, self.brief.themes, self.brief.keywords, self.brief.min_len, self.brief.max_len,
            self.brief.style, self.brief.avoid, self.brief.families, self.brief.quality_floor)
            + ((self.brief.duo_roots,) if getattr(self.brief, "duo_roots", ()) else ()))).encode()).hexdigest()[:16]
        checkpoint.resume(self)
        try:
            self.known_roots |= {m.text for m in self.lexicon.morphemes(tuple(self.brief.themes)) or []}
        except Exception:                # noqa: BLE001
            pass
        self.rebuild_arms()
        self._ready = True

    # ---- the hunt --------------------------------------------------------------------------------------------------------
    def _hunt(self) -> str:
        cfg, s = self.cfg, self.settings
        t0 = time.monotonic()
        if getattr(cfg, "rdap_preflight", True):
            self.emit(type="status", msg=f"Testing the .{self.tld} availability service...")
            try:
                self.checker.preflight(self.tld)
            except Exception as ex:      # noqa: BLE001 - an unproven checker means nothing may be called available
                self.errors.append(str(ex))
                self.emit(type="error", msg=str(ex))
                return "rdap_unavailable"
        review.learn_feedback(self)
        self.emit(type="status", msg=f"Hunting .{self.tld} names (target {cfg.target}), {len(self.bandit.arms)} strategies.")
        fails = unv = 0
        while True:
            if self.stop_event.is_set():
                return "user_stop"
            if self.found >= cfg.target:
                return "target_reached"
            if s.max_seconds and time.monotonic() - t0 >= s.max_seconds:
                return "time_limit"
            if s.max_checks and self.counters["rdap_checked"] + self.counters["dns_checked"] >= s.max_checks:
                return "request_budget"
            self.bandit.tick()
            arm = self.bandit.choose()
            if arm is None:
                if self.ladder.escalate("exhausted") == "stop":
                    return "exhausted"
                continue
            try:
                out = self.funnel.run_batch(arm)
            except BatchFailure as bf:
                fails += 1
                self._err(str(bf))
                if fails >= s.max_failures:
                    return "source_failure"
                continue
            except Exception as ex:      # noqa: BLE001
                if is_unavailable_error(ex):
                    self._err(str(ex))
                    return "rdap_unavailable"
                raise
            fails = 0
            unv = unv + 1 if (out.checks == 0 and out.unverified > 0) else 0
            if unv >= s.max_failures:
                self._err("Availability checks keep coming back unverified; stopping rather than guessing.")
                return "source_failure"
            if out.exhausted or self.dry.get(arm.key, 0) >= s.saturate_after:
                arm.exhausted = True
            self.counters["batches"] += 1
            self.ladder.add(out.successes, out.cost)
            if self.ladder.recovered():
                self.ladder.recover()
            elif self.ladder.low_yield():
                self.ladder.escalate("low_yield")
            if self.counters["batches"] % s.critique_every == 0:
                review.review(self)
            self._report(arm)
            checkpoint.save(self)

    def _err(self, msg: str) -> None:
        if msg not in self.errors:
            self.errors.append(msg)
        self.emit(type="error", msg=msg)

    def _report(self, arm) -> None:
        c = self.counters
        self.emit(type="funnel", **{k: c[k] for k in ("generated", "judged", "judge_pass", "dns_checked",
                                                        "rdap_checked", "available", "shown")})
        t = next((r for r in self.arm_table() if r["recipe"] == arm.recipe and r["theme"] == arm.theme
                  and r["lengths"] == f"{arm.lo}-{arm.hi}"), None)
        self.emit(type="arm", recipe=arm.recipe, pulls=arm.pulls, reward=t["reward"] if t else 0.0)

    def _explanation(self) -> str:
        tried = [n for n in self.notes if n.startswith("Ladder (")]
        return ("Stopped because nothing is left to try for this brief: every generator stream is exhausted after the "
                "full escalation ladder. " + " ".join(tried) + " Suggestions: widen the length range, choose another "
                "theme or wording, enable an AI helper for new roots, or lower the quality floor yourself (it is never "
                "lowered automatically).")
