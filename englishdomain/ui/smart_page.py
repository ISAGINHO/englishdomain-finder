"""The Smart hunt page: sidebar form, Start/Stop/Resume, live dashboard (polling fragment), result cards."""
from __future__ import annotations

import importlib.util
import os

import streamlit as st

from . import components as comp
from . import store
from .engine_factory import DEMO_BANNER, build_engine, build_feedback_cb, is_demo
from .helpers import STOP_TEXT, redact
from .runner import HuntRunner
from .settings import UiSettings
from .sidebar import apply_brief_to_state, smart_sidebar


def smart_modules_present() -> bool:
    """True when the real Smart engine can be built (every module importable and the demo not forced)."""
    if os.environ.get("EDF_UI_FORCE_DEMO", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    try:
        return all(importlib.util.find_spec(f"englishdomain.{m}") is not None
                   for m in ("brain", "lex", "gen", "judge", "avail"))
    except Exception:
        return False


def _launch(base, db, form, ui, seed_offset: int = 0) -> None:
    """Build the engine through the seam and start it in a background thread. Never raises into the page."""
    base.target, base.tld, base.seed = form.target, form.brief.tld, form.seed + seed_offset
    base.min_len, base.max_len = form.brief.min_len, form.brief.max_len
    base.smart_time_limit = form.time_limit            # None = no limit (read by the Smart engine)
    base.ui_fake_delay = ui.fake_delay
    secrets, llm = form.secrets(), form.make_llm(ui.llm_timeout)
    brief, seed, target = form.brief, base.seed, form.target

    def finish(r: HuntRunner) -> None:                 # runs in the worker thread; DB writes only
        store.save_hunt(db, brief, target, seed, r.stop_reason() or "interrupted", r.rows())

    try:
        runner = HuntRunner.create(lambda emit: build_engine(base, db, brief, emit, llm), target=target,
                                   settings=ui, secrets=secrets, on_finish=finish)
    except Exception as e:                             # engine construction failed: show it, don't blank the page
        st.session_state["sm_launch_error"] = redact(f"{type(e).__name__}: {e}", secrets)
        return
    st.session_state.pop("sm_launch_error", None)
    st.session_state.update(smart_runner=runner, smart_secrets=secrets, sm_fb={})
    runner.start()


def _live(runner: HuntRunner) -> None:
    runner.drain()
    found = len(runner.found)
    st.progress(min(1.0, found / max(1, runner.target)), text=f"{found}/{runner.target} names found")
    left, right = st.columns([3, 2])
    with left:
        comp.render_funnel(runner.funnel)
        comp.render_arms(runner.arm_rows())
        comp.render_checker(runner.checker_stats())
    with right:
        comp.render_feed(runner.feed)
    if runner.finished and not getattr(runner, "reported", False):
        runner.reported = True
        st.rerun()                                     # full rerun: shows the final result cards


def _outcome(runner: HuntRunner) -> None:
    for e in runner.errors:
        st.error(e)
    reason, rows = runner.stop_reason(), runner.rows() or runner.found
    msg = f"{STOP_TEXT.get(reason, reason or 'Finished.')} Found {len(rows)} of {runner.target}."
    (st.success if reason == "target_reached" else st.error if reason == "crashed" else st.warning)(msg)


def render(base, db, tlds, tld_err, actions_factory=None, history_tab=None, watch_tab=None) -> None:
    """Draw the whole Smart hunt mode. `actions_factory(db)` -> callable(container, domain) (watchlist/NameBio);
    history_tab()/watch_tab() draw the shared History and Watchlist tabs."""
    ui, ss = UiSettings.from_env(), st.session_state
    store.ensure(db)
    with st.sidebar:
        form = smart_sidebar(base, tlds, tld_err, ui)
    if not smart_modules_present():
        st.warning(DEMO_BANNER + ". Results below are demo data and are NOT checked against any registry.")
    runner: HuntRunner | None = ss.get("smart_runner")
    if runner:
        runner.drain()
    running = bool(runner and runner.running)
    last = store.last_hunt(db)

    def resume() -> None:                              # on_click: prefill the form, then start on the next run
        apply_brief_to_state(last["brief"], last["target"])
        ss["sm_resume"] = True

    c1, c2, c3 = st.columns([1, 1, 2])
    start = c1.button("▶ Start hunt", type="primary", disabled=running, key="sm_start")
    c2.button("■ Stop", disabled=not running, key="sm_stop", on_click=lambda: runner and runner.stop())
    c3.button("↻ Resume last hunt", disabled=running or last is None, key="sm_resume_btn", on_click=resume,
              help="Starts a new hunt with the brief of your last one. Names already shown are never repeated.")
    if ss.pop("sm_resume", False) and not running and last:
        _launch(base, db, form, ui, seed_offset=1)
        st.rerun()
    elif start and not running:
        _launch(base, db, form, ui)
        st.rerun()
    if ss.get("sm_launch_error"):
        st.error("Could not start the hunt: " + ss["sm_launch_error"])

    tab_run, tab_hist, tab_fav = st.tabs(["Smart hunt", "History", "Watchlist"])
    with tab_run:
        runner = ss.get("smart_runner")
        if runner is None:
            if last:
                st.caption(f"Last hunt: {last['found']} names, {STOP_TEXT.get(last['stop_reason'], last['stop_reason'])}")
                _show_rows(last["rows"], "last", db, actions_factory, None)
            else:
                st.info("Describe the names you want in the sidebar and press Start. Everything is checked live; "
                        "AI is optional and the Smart hunt works without it.")
        else:
            if is_demo(runner.engine):
                st.caption("Demo engine in use.")
            st.fragment(_live, run_every=ui.poll_seconds if runner.running else None)(runner)
            if runner.finished:
                _outcome(runner)
                _show_rows(runner.rows() or runner.found, f"h{id(runner)}", db, actions_factory, runner.engine)
    with tab_hist:
        history_tab and history_tab()
    with tab_fav:
        watch_tab and watch_tab()
    comp.render_diagnostics(db, ss.get("sm_llm_test"))


def _show_rows(rows, key, db, actions_factory, engine) -> None:
    cb = build_feedback_cb(db, engine)
    comp.render_smart_results(rows, key, cb, actions_factory(db) if actions_factory else None)
