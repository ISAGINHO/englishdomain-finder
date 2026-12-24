"""The ONE place where the UI/CLI builds an engine: the real SmartEngine wired with real collaborators.
Falls back to FakeEngine (visibly: see is_demo) only if a Smart module cannot be imported or EDF_UI_FORCE_DEMO=1."""
from __future__ import annotations

import os
from dataclasses import replace

from ..contracts import Brief
from .fake_engine import FakeEngine
from .store import record_feedback

DEMO_BANNER = "Demo engine: the Smart modules are not installed"


def _force_demo() -> bool:
    return os.environ.get("EDF_UI_FORCE_DEMO", "").strip().lower() in ("1", "true", "yes", "on")


def _demo(cfg, db, brief, progress, llm):
    return FakeEngine(cfg, db, brief, progress, llm, delay=getattr(cfg, "ui_fake_delay", 0.02))


def build_engine(cfg, db, brief: Brief, progress, llm):
    """Return an object with run()/stop()/arm_table()/checker_stats() and a `.store` for feedback."""
    if _force_demo():
        return _demo(cfg, db, brief, progress, llm)
    try:                                                       # lazy on purpose: every module is optional
        from ..avail import get_checker, get_store            # noqa: PLC0415
        from ..brain import SmartEngine                       # noqa: PLC0415
        from ..brain.settings import BrainSettings            # noqa: PLC0415
        from ..gen import make_generators                     # noqa: PLC0415
        from ..http import Http                               # noqa: PLC0415
        from ..integration import shared_filter               # noqa: PLC0415
        from ..judge import get_judge                         # noqa: PLC0415
        from ..lex import get_lexicon                         # noqa: PLC0415
    except ImportError:
        return _demo(cfg, db, brief, progress, llm)

    def _mux_factory(b):
        if getattr(b, "duo_roots", ()):                        # duo mode: only the user's root + a real word
            from ..gen.duo import DuoRoot                      # noqa: PLC0415
            return shared_filter([DuoRoot()])
        return shared_filter(make_generators())

    http = Http(cfg, db)
    lexicon = get_lexicon(cfg, db, http)
    settings = BrainSettings.from_env()
    limit = getattr(cfg, "smart_time_limit", None)             # UI/CLI "time limit" -> Brain max_seconds
    if limit:
        settings = replace(settings, max_seconds=float(limit))
    engine = _Wired(cfg, db, brief, progress, llm, lexicon=lexicon, mux_factory=_mux_factory,
                    judge=get_judge(cfg, lexicon=lexicon, llm=llm, db=db), checker=get_checker(cfg, http, db),
                    store=get_store(db), settings=settings)
    return engine


try:
    from ..brain import SmartEngine as _Base
except ImportError:                                            # pragma: no cover - brain absent
    _Base = object


class _Wired(_Base):                                           # type: ignore[misc, valid-type]
    """SmartEngine + the two things the UI reads that the Brain does not expose by name."""

    def __init__(self, *a, store=None, **kw):
        super().__init__(*a, store=store, **kw)
        self.store = store                                      # feedback buttons use it before run() starts

    def checker_stats(self) -> dict:
        fn = getattr(getattr(self, "checker", None), "stats", None)
        return fn() if callable(fn) else {}


def is_demo(engine) -> bool:
    return bool(getattr(engine, "is_demo", False))


def build_feedback_cb(db, engine=None):
    """feedback_cb(domain, signal): uses the engine's Store when it has one, else the local ui_feedback table."""
    def cb(domain: str, signal: str, note: str = "") -> None:
        store = getattr(engine, "store", None) or engine
        add = getattr(store, "add_feedback", None)
        if callable(add):
            try:
                add(domain, signal, note)
                return
            except Exception:
                pass                                         # fall through to the local record
        record_feedback(db, domain, signal, note)
    return cb
