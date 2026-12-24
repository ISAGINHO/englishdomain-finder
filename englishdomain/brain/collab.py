"""Lazy loaders for the collaborators owned by other subsystems (imported only when actually needed)."""
from __future__ import annotations

import importlib
import inspect

_NAMES = {
    "lexicon": ("englishdomain.lex", ("get_lexicon", "open_lexicon", "make_lexicon", "Lexicon", "SqliteLexicon")),
    "mux": ("englishdomain.gen", ("get_generators", "all_generators", "generators", "build_generators",
                                  "default_generators", "make_mux", "GENERATORS")),
    "judge": ("englishdomain.judge", ("get_judge", "make_judge", "build_judge", "DefaultJudge", "Judge")),
    "checker": ("englishdomain.avail", ("get_checker", "make_checker", "build_checker", "Checker", "AvailabilityChecker")),
}
_STORE_MODULES = (("englishdomain.avail", ("get_store", "make_store", "Store", "DbStore")),
                  ("englishdomain.ui", ("get_store", "make_store", "Store", "DbStore")))


def _flex_call(fn, **avail):
    """Call fn with only the keyword arguments its signature names (cfg, db, brief, lexicon, rng, llm, tld)."""
    if not callable(fn):
        return fn
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn()
    if any(p.kind is p.VAR_KEYWORD for p in params.values()):
        return fn(**avail)
    return fn(**{k: v for k, v in avail.items() if k in params})


def load(role: str, **avail):
    """Import the real package for `role` and build the collaborator, or raise RuntimeError("module X not installed")."""
    modname, attrs = _NAMES[role]
    try:
        mod = importlib.import_module(modname)
    except ImportError as e:
        raise RuntimeError(f"module {modname.split('.')[-1]} not installed ({e})") from None
    for a in attrs:
        if hasattr(mod, a):
            return _flex_call(getattr(mod, a), **avail)
    raise RuntimeError(f"module {modname.split('.')[-1]} not installed (no factory found; pass the collaborator explicitly)")


def load_store(db):
    """Another subsystem's Store when one exists, else the Brain's own DbStore (same contract)."""
    for modname, attrs in _STORE_MODULES:
        try:
            mod = importlib.import_module(modname)
        except Exception:                                # noqa: BLE001 - optional module, may fail on import
            continue
        for a in attrs:
            if hasattr(mod, a):
                try:
                    return _flex_call(getattr(mod, a), db=db)
                except Exception:                        # noqa: BLE001
                    break
    from .state import DbStore
    return DbStore(db)
