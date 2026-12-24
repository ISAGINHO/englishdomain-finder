"""Smart hunt display parts: funnel, Brain feed, arm leaderboard, result cards, diagnostics."""
from __future__ import annotations

import streamlit as st

from .helpers import (FAMILY_COLORS, FLAG_COLORS, FUNNEL_STAGES, VERDICT_COLORS, db_overview, normalize_row,
                      packages_status, smart_csv)

FEEDBACK_BUTTONS = (("like", "👍 like"), ("dislike", "👎 dislike"), ("star", "⭐ star"))
METHOD_TEXT = {"rdap": "RDAP (authoritative)", "dns": "DNS pre-check", "cache": "cached earlier check",
               "demo": "demo only, not checked"}


def badge(label: str, color: str = "gray") -> str:
    """Inline coloured badge markdown (Streamlit :color-badge[...] directive)."""
    safe = str(label).replace("_", " ").replace("[", "(").replace("]", ")")
    return f":{color}-badge[{safe}]"


def render_funnel(funnel: dict) -> None:
    top = max([funnel.get(k, 0) for k, _ in FUNNEL_STAGES] + [1])
    rows = [{"Stage": label, "Count": funnel.get(k, 0), "Share of generated": funnel.get(k, 0) / top}
            for k, label in FUNNEL_STAGES]
    st.dataframe(rows, hide_index=True, width="stretch", column_config={
        "Share of generated": st.column_config.ProgressColumn("Share of the largest stage", min_value=0, max_value=1,
                                                              format="percent")})


def render_feed(feed: list, limit: int = 12) -> None:
    st.markdown("**What the Brain is doing**")
    if not feed:
        st.caption("Waiting for the first step...")
    for line in reversed(feed[-limit:]):
        st.caption("• " + line)


def render_arms(rows: list) -> None:
    st.markdown("**Strategy leaderboard** (which recipes produce good, available names)")
    if not rows:
        st.caption("No strategy has been tried yet.")
        return
    st.dataframe(rows, hide_index=True, width="stretch", column_config={
        "recipe": "Recipe", "pulls": "Pulls", "yield": st.column_config.NumberColumn("Yield", format="%.3f"),
        "trend": "Trend"})


def render_checker(stats: dict | None) -> None:
    if stats:
        st.caption("Availability checker: " + " · ".join(f"{k.replace('_', ' ')} {v}" for k, v in stats.items()))


def _reason_md(text) -> str:
    t = str(text)
    if t.startswith("+ "):
        return f":green[{t[2:]}]"
    if t.startswith("- "):
        return f":red[{t[2:]}]"
    return t


def _on_feedback(cb, domain: str, signal: str) -> None:
    """Button callback: runs exactly once per click, before the rerun."""
    st.session_state.setdefault("sm_fb", {})[domain] = signal
    cb(domain, signal)


def render_card(r: dict, rank: int, key: str, feedback_cb, actions=None) -> None:
    r = normalize_row(r)
    with st.container(border=True):
        c1, c2, c3 = st.columns([1, 2, 5])
        c1.metric(f"#{rank}", f"{r['score']:.1f}")
        c2.code(r["domain"], language=None)
        if r["checked_at"]:
            c2.caption(f"checked {r['checked_at']}")
        tags = []
        if r["verdict"]:
            tags.append(badge(r["verdict"], VERDICT_COLORS.get(r["verdict"], "gray")))
        if r["family"]:
            tags.append(badge(r["family"], FAMILY_COLORS.get(r["family"], "gray")))
        if r["recipe"]:
            tags.append(badge(r["recipe"], "gray"))
        tags += [badge(f, FLAG_COLORS.get(f, "gray")) for f in r["flags"]]
        if tags:
            c3.markdown(" ".join(tags))
        if r["rationale"]:
            c3.markdown(f"**{r['name']}**: {r['rationale']}")
        for reason in r["reasons"]:
            c3.markdown("- " + _reason_md(reason))
        if r["parts"]:
            c3.caption(" · ".join(f"{k.replace('_', ' ')} {v:g}" if isinstance(v, (int, float)) else f"{k} {v}"
                                  for k, v in r["parts"].items()))
        method = METHOD_TEXT.get(r["method"], r["method"])
        c3.caption(f"Checked with: {method or 'unknown'}" + (f" · HTTP {r['http_status']}" if r["http_status"] else "")
                   + " · \"available\" only ever means apparently unregistered.")
        if r["url"].startswith("http"):
            c3.markdown(f"[RDAP record]({r['url']})")
        chosen = st.session_state.get("sm_fb", {}).get(r["domain"])
        cols = c3.columns(3)
        for col, (sig, label) in zip(cols, FEEDBACK_BUTTONS):
            col.button(label + (" ✓" if chosen == sig else ""), key=f"fb_{sig}_{key}_{rank}_{r['domain']}",
                       on_click=_on_feedback, args=(feedback_cb, r["domain"], sig), width="stretch")
        if actions:
            actions(c3, r["domain"])


def render_smart_results(rows: list, key_prefix: str, feedback_cb, actions=None) -> None:
    if not rows:
        st.info("No names to show yet.")
        return
    seen: set = set()
    rows = [r for r in rows if not (normalize_row(r)["domain"] in seen or seen.add(normalize_row(r)["domain"]))]
    st.code("\n".join(normalize_row(r)["domain"] for r in rows), language=None)
    st.download_button("Download these results (CSV)", smart_csv(rows), f"englishdomain_smart_{key_prefix}.csv",
                       "text/csv", key=f"dl_{key_prefix}")
    for i, r in enumerate(rows, 1):
        render_card(r, i, key_prefix, feedback_cb, actions)


def render_diagnostics(db, llm_test=None, rdap_selftest=None) -> None:
    with st.expander("Diagnostics"):
        st.markdown("**Optional packages** (each has a fallback; none is required)")
        st.dataframe([{"package": p["package"], "installed": "yes" if p["installed"] else "no",
                       "version": p["version"] or "-"} for p in packages_status()], hide_index=True, width="stretch")
        st.markdown("**RDAP / DNS self-test**")
        st.caption(rdap_selftest or "Not exposed by the engine yet. The hunt runs its own RDAP preflight and refuses "
                                    "to accept anything if it fails.")
        st.markdown("**AI helper test**")
        st.caption(llm_test[1] if llm_test else "Not tested. Use 'Test connection' in the sidebar.")
        info = db_overview(db)
        st.markdown(f"**Database** `{info['path']}` · {info['size_kb']} KB")
        if info.get("tables"):
            st.dataframe([{"table": k, "rows": v} for k, v in info["tables"].items()], hide_index=True, width="stretch")
        if info.get("error"):
            st.caption(info["error"])
