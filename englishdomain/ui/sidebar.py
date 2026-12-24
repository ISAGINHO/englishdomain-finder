"""Smart hunt sidebar: collects the brief and run options into a SmartForm. Streamlit only, no engine logic."""
from __future__ import annotations

import os
import random
from dataclasses import dataclass, field

import streamlit as st

from ..contracts import THEMES, Brief
from . import llm_clients
from .helpers import FAMILIES, STYLES, THEME_LABELS, build_brief

LLM_HINT = "AI is optional; the system works without it."


@dataclass
class SmartForm:
    brief: Brief = field(default_factory=Brief)
    target: int = 20
    time_limit: float | None = None          # seconds; None = no limit
    seed: int = 0
    provider: str = "none"
    llm_url: str = ""
    llm_model: str = ""
    llm_key: str = ""                        # session memory / env only; never persisted
    valid: bool = True
    problems: list = field(default_factory=list)

    def secrets(self) -> tuple:
        return tuple(k for k in (self.llm_key, llm_clients.env_key(self.provider)) if k)

    def make_llm(self, timeout: float = 20.0):
        return llm_clients.make_llm(self.provider, self.llm_url, self.llm_model, self.llm_key, timeout)


def apply_brief_to_state(brief: Brief, target: int | None = None) -> None:
    """Prefill the sidebar widgets from a stored Brief (used by 'Resume last hunt'; call from a callback)."""
    ss = st.session_state
    ss["sm_brief"] = brief.text
    ss["sm_themes"] = [t for t in brief.themes if t in THEMES]
    ss["sm_free_themes"] = ", ".join(t.replace("_", " ") for t in brief.themes if t not in THEMES)
    ss["sm_styles"] = [s for s in brief.style if s in STYLES]
    ss["sm_len"] = (brief.min_len, brief.max_len)
    ss["sm_avoid"] = ", ".join(brief.avoid)
    ss["sm_duo_roots"] = ", ".join(getattr(brief, "duo_roots", ()))
    ss["sm_quality"] = int(brief.quality_floor)
    ss["sm_tld"] = brief.tld
    if target:
        ss["sm_target"] = int(target)


def _chips(label: str, options, key: str, fmt=str):
    """Chip-style multi select (st.pills); a plain multiselect on Streamlit builds without pills."""
    if hasattr(st, "pills"):
        return list(st.pills(label, list(options), selection_mode="multi", format_func=fmt, key=key) or [])
    return st.multiselect(label, list(options), format_func=fmt, key=key)


def smart_sidebar(base, tlds: list, tld_err: str | None, ui_settings) -> SmartForm:
    """Render the Smart hunt controls inside the current sidebar and return the chosen values."""
    ss = st.session_state
    if tld_err or not tlds:
        tlds = [base.tld]
    for k, v in (("sm_len", (4, 9)), ("sm_quality", 60), ("sm_target", int(base.target)), ("sm_minutes", 30),
                 ("sm_seed", 0), ("sm_use_limit", False)):
        ss.setdefault(k, v)                      # defaults via session_state, so Resume can prefill safely
    if ss.get("sm_tld") not in tlds:
        ss["sm_tld"] = base.tld if base.tld in tlds else tlds[0]
    st.header("Smart hunt")
    text = st.text_area("Describe the names you want…", key="sm_brief", height=90,
                        placeholder="e.g. short AI names that sound classical")
    themes = _chips("Themes", THEMES, "sm_themes", lambda t: THEME_LABELS.get(t, t))
    free = st.text_input("Other themes (comma separated)", key="sm_free_themes", placeholder="deep sea, poetry")
    styles = _chips("Style", STYLES, "sm_styles")
    lo, hi = st.slider("Name length (letters)", 3, 15, key="sm_len")
    if tld_err:
        st.warning(f"Could not load the IANA RDAP list ({tld_err}). Only .{base.tld} is offered, and nothing is "
                   "accepted unless its RDAP service can be verified.")
    tld = st.selectbox("TLD (IANA-advertised RDAP only)", tlds, key="sm_tld", format_func=lambda t: "." + t)
    quality = st.slider("Quality floor", 0, 100, key="sm_quality")
    st.caption("Names scoring below this are never shown. The floor is never lowered automatically.")
    target = st.number_input("Domains to find", 1, 500, key="sm_target")
    use_limit = st.checkbox("Set a time limit (default: none, runs until the target)", key="sm_use_limit")
    minutes = st.number_input("Time limit (minutes)", 1, 600, key="sm_minutes", disabled=not use_limit)
    avoid = st.text_input("Avoid words (comma separated)", key="sm_avoid", placeholder="war, death")
    with st.expander("Generator families (optional)"):
        families = _chips("Prefer", FAMILIES, "sm_families")
        st.caption("Leave empty to let the Brain choose by measured yield.")
    with st.expander("Duo mode (optional)"):
        duo = st.text_input("Duo mode: your root words (comma separated, optional)", key="sm_duo_roots",
                            placeholder="deep, nova")
        st.caption("Only your root + a real word are used; other recipes are switched off.")
    with st.expander("AI helper (optional)"):
        st.caption(LLM_HINT)
        provider = st.selectbox("Provider", list(llm_clients.PROVIDERS), format_func=llm_clients.LABELS.get,
                                key="sm_provider")
        url = model = key = ""
        if provider != "none":
            d_url, d_model = llm_clients.DEFAULTS[provider]
            url = st.text_input("URL", d_url, key=f"sm_url_{provider}")
            model = st.text_input("Model", d_model, key=f"sm_model_{provider}")
            if provider != "ollama":
                key = st.text_input("API key (kept in memory for this session only)", type="password",
                                    key=f"sm_key_{provider}")
                if not key and llm_clients.env_key(provider):
                    st.caption("Using the key from your environment variables.")
                st.caption("Keys are never written to disk or the database.")
        form_llm = llm_clients.make_llm(provider, url, model, key, ui_settings.llm_timeout)
        if st.button("Test connection", key="sm_test_btn"):
            with st.spinner("Testing..."):
                ss["sm_llm_test"] = llm_clients.test_connection(form_llm)
        if ss.get("sm_llm_test"):
            ok, msg = ss["sm_llm_test"]
            (st.success if ok else st.error)(msg)
    with st.expander("Advanced"):
        seed = st.number_input("Seed (0 = random)", 0, 2**31 - 1, key="sm_seed",
                               help="Same seed + same brief = same candidate stream.")
    st.caption(f"Database: `{base.db_path}`")
    form = SmartForm(brief=build_brief(text, themes, free, styles, lo, hi, tld, avoid, quality, families, duo_roots=duo),
                     target=int(target), time_limit=float(minutes) * 60 if use_limit else None,
                     seed=int(seed) or random.SystemRandom().randrange(1, 2**31), provider=provider,
                     llm_url=url, llm_model=model, llm_key=key)
    if not (form.brief.text or form.brief.themes or form.brief.style):
        st.caption("No brief yet: the Brain will explore all themes. A short description gives better names.")
    return form
