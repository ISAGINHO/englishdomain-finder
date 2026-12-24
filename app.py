"""EnglishDomain Finder: Streamlit interface.  Run with:  streamlit run app.py --server.port 8502"""
from __future__ import annotations

import csv
import io
import json

import streamlit as st

from englishdomain.config import Config
from englishdomain import lexicon, namebio, names, numbered, scoring, quality
from englishdomain.db import FAVORITE_STATUSES, Database
from englishdomain.http import Http
from englishdomain.pipeline import Finder
from englishdomain.rdap import RdapUnavailable, supported_tlds

NAMECHEAP = "https://www.namecheap.com/domains/domain-name-search/"
CSV_FIELDS = ["domain", "score", "word", "pos", "definition", "source_url",
              "checked_at", "rdap_url", "rdap_http_status", "displayed_at", "run_id",
              "s_linguistic", "s_brevity", "s_memorability", "s_brandability", "s_spelling",
              "research_priority", "research_reason", "research_links", "research_checked_at",
              "name_kind", "name_topic", "name_origin", "name_evidence", "name_evidence_url",
              "topic_bonus", "pref_bonus", "research_rank"]
SORT_LABELS = {"score_desc": "Highest score first", "newest": "Newest first", "score_asc": "Lowest score first",
               "research": "Manual-research order (score + evidence)"}
RANK_HELP = ("Manual-research order = stored score + a small bonus for public market evidence (Wikipedia/GitHub "
             "screening: high +6, medium +3, low +1) + 2 for evidence-backed recent words + the optional "
             "preference adjustment (-8 to +8). It only decides what to look at first. It is not a valuation, "
             "a sale probability or a price estimate, and it never changes the stored score.")
STOP_TEXT = {
    "target_reached": "Target reached.",
    "online_source_rate_limited": "The online word source is temporarily rate limited. Saved results are kept; try again later.",
    "time_limit": "Stopped: the time limit was reached.",
    "round_limit": "Stopped: the discovery-round limit was reached.",
    "request_budget": "Stopped: the HTTP request budget was used up.",
    "search_space_exhausted": "Stopped: no more candidates match this search. Try different settings.",
    "source_failure": "Stopped: the dictionary source kept failing.",
    "rdap_unavailable": "Stopped: this TLD has no usable, verified RDAP service, so NO domain was accepted.",
    "wiktionary_rate_limited": ("Paused: Wiktionary is temporarily rate limiting requests (HTTP 429). This is NOT "
                                "'no words found'. Everything already found and saved is kept; run again in a few "
                                "minutes."),
}


def _links(row) -> list[dict]:
    try:
        return json.loads(row.get("research_links") or "[]")
    except ValueError:
        return []


def to_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        r = dict(r)
        r["research_priority"] = r.get("research_priority") or "unknown"
        r["name_kind"] = r.get("name_kind") or "dictionary"
        r["research_rank"] = scoring.research_rank(r)
        r["research_links"] = " | ".join(l["url"] for l in _links(r))      # plain URLs: easy to open from a sheet
        w.writerow(r)
    return buf.getvalue()


def research_block(r) -> tuple[str, list[str]]:
    """(markdown summary, link markdown list). Separate from the word-quality score."""
    prio = r.get("research_priority") or "unknown"
    reason = r.get("research_reason") or "Not researched (research off, skipped, or out of budget)."
    links = [f"[{l['label']}]({l['url']})" for l in _links(r) if l.get("kind") == "evidence"]
    links += [f"[{l['label']}]({l['url']})" for l in _links(r) if l.get("kind") == "manual"]
    return f"**Manual-research priority: {prio}** · {reason}", links


def render_namebio(container, res):
    """Show a NameBio result. Separate from the score; always labelled as historical keyword statistics."""
    if res.status in ("rate_limited", "unavailable"):
        container.warning(res.message or "Unavailable.")
        return
    if res.status == "no_data":
        container.info(f"NameBio: no recorded data for the keyword \"{res.keyword}\".")
    else:
        usd = lambda v: f"${v:,.0f}"
        lines = ["| Keyword position | Retail sales | Average | Highest | Std. dev. | Total volume |",
                 "|---|---|---|---|---|---|"]
        for p in namebio.PLACEMENTS:
            v = res.data[p]
            n = int(v["sale_count"])
            lines.append(f"| {p} | {n:,} | " + (" | ".join([usd(v["price_avg"]), usd(v["price_max"]),
                         usd(v["price_stddev"]), usd(v["price_sum"])]) if n else "no recorded data | | | ") + " |")
        container.markdown(f"**NameBio keyword statistics for \"{res.keyword}\"**\n\n" + "\n".join(lines))
    container.caption(namebio.DISCLAIMER)
    container.caption(namebio.ATTRIBUTION + (f" · cached lookup from {res.fetched_at}" if res.from_cache
                                             else (f" · fetched {res.fetched_at}" if res.fetched_at else "")))


def domain_actions(container, db, cfg, domain: str, key: str, favs: set):
    """Manual per-domain actions: watchlist toggle and optional NameBio lookup (never automatic)."""
    fav = domain in favs
    if container.button("★ Remove from watchlist" if fav else "☆ Save to watchlist", key=f"fav_{key}_{domain}"):
        (db.favorite_remove if fav else db.favorite_save)(domain)
        st.rerun()
    kw = domain.split(".")[0]
    res = namebio.cached(db, kw, cfg.namebio_cache_days)          # local cache only, no network
    if res is None and container.button("Look up NameBio keyword stats", key=f"nb_{key}_{domain}",
                                        help="Optional, manual. Free NameBio RetailStats endpoint, "
                                             f"{cfg.namebio_max_per_minute} lookups per minute."):
        with st.spinner("Asking NameBio..."):
            res = namebio.lookup(cfg, db, kw)
    if res is not None:
        render_namebio(container, res)


def render_results(rows, key_prefix: str, db=None, cfg=None):
    if not rows:
        st.info("No results to show yet.")
        return
    st.caption("Manual-research priority is a screening aid built from public Wikipedia/GitHub signals. It is "
               "not a valuation or sale estimate, it is separate from the score, and *unknown* means no reliable "
               "evidence or research unavailable. Existing use can also mean trademark conflicts.")
    st.code("\n".join(r["domain"] for r in rows), language=None)     # copy-all button
    favs = db.favorite_domains() if db is not None else set()
    st.download_button("Download these results (CSV)", to_csv(rows), f"englishdomain_{key_prefix}.csv",
                       "text/csv", key=f"dl_{key_prefix}")
    for i, r in enumerate(rows, 1):
        with st.container(border=True):
            c1, c2, c3 = st.columns([1, 2, 5])
            c1.metric(f"#{i}", f"{r['score']:.1f}")
            c2.code(r["domain"], language=None)                       # has a copy button
            c2.caption(f"checked {r['checked_at']}")
            kind = r.get("name_kind") or "dictionary"
            if kind != "dictionary":
                c3.markdown(f"**{names.KIND_LABELS.get(kind, kind)}**")
            c3.markdown(f"**{r['word']}** _({(r['pos'] or '').lower()})_: {r['definition']}")
            if kind == "emerging" and r.get("name_evidence"):
                c3.caption(f"Why it is called recent: {r['name_evidence']}.")
            if kind in ("compound", "alphanumeric") and r.get("name_evidence"):
                c3.caption(r["name_evidence"])
            source_label = ("Online word-pair source" if r.get("source_url") and "datamuse" in r["source_url"]
                            else ("Base word on Wiktionary" if kind == "alphanumeric" else "Wiktionary entry"))
            links = [f"[{source_label}]({r['source_url']})"] if r.get("source_url") else []
            links.append(f"[RDAP record]({r['rdap_url']})")
            links.append(f"[Namecheap search]({NAMECHEAP})")
            c3.markdown(" · ".join(links))
            summary, rlinks = research_block(r)
            c3.markdown(summary)
            if rlinks:
                c3.caption("Research links: " + " · ".join(rlinks))
            c3.caption(f"linguistic {r['s_linguistic']} · brevity {r['s_brevity']} · memorability "
                       f"{r['s_memorability']} · brandability {r['s_brandability']} · spelling {r['s_spelling']}"
                       f" · RDAP HTTP {r['rdap_http_status']}")
            with c3.expander("How this is scored and ranked"):
                st.markdown("| Part | Weight | Value (0-100) | Points | Basis |\n|---|---|---|---|---|\n" + "\n".join(
                    f"| {b['part']} | {b['weight']} | {b['value']:.1f} | {b['points']:.1f} | {b['basis']} |"
                    for b in scoring.breakdown(r)) + f"\n\n**Score {r['score']:.1f}** = the points above. "
                    "Heuristic parts are judgments of style, not measurements; they do not predict a sale or price.")
                extra = []
                if r.get("topic_bonus"):
                    extra.append(f"topic fit +{r['topic_bonus']:.0f}")
                if r.get("pref_bonus"):
                    extra.append(f"preference fit {r['pref_bonus']:+.1f} ({r.get('pref_note') or ''})")
                st.caption(f"Manual-research order value: **{scoring.research_rank(r):.1f}**"
                           + (" (ordering aids when found: " + "; ".join(extra) + ")" if extra else "")
                           + f". {RANK_HELP}")
            if db is not None and cfg is not None:
                domain_actions(c3, db, cfg, r["domain"], key_prefix, favs)


@st.cache_data(ttl=3600, show_spinner=False)
def advertised_tlds(bootstrap_url: str, user_agent: str):
    """(TLDs with an IANA-advertised RDAP service, error text or None). Cached for an hour."""
    cfg = Config(rdap_bootstrap=bootstrap_url, user_agent=user_agent, max_retries=1)
    try:
        return supported_tlds(cfg, Http(cfg)), None
    except Exception as e:                      # network/bootstrap failure: never guess a list
        return [], str(e) if isinstance(e, RdapUnavailable) else f"{type(e).__name__}: {e}"


MODES = ("Classic", "Smart hunt")


def history_tab(db, base):
    """History tab (shared by both modes). Recipe/verdict columns appear only when rows carry them."""
    sort = st.selectbox("Sort history", list(SORT_LABELS), index=0, format_func=SORT_LABELS.get,
                        key="hist_sort")                      # default: highest score first
    allrows = db.displayed(sort="score_desc" if sort == "research" else sort)
    if sort == "research":
        allrows = sorted(allrows, key=lambda r: -scoring.research_rank(r))
    s = db.stats()
    st.write(f"**{s['displayed']}** domains shown in total over **{s['runs']}** runs · "
             f"{s['words_verified']} words verified · {s['words_rejected']} rejected · "
             f"{s['domains_checked']} domains RDAP-checked · {s['queries_done']} queries used.")
    if allrows:
        st.download_button("Download full history (CSV)", to_csv(allrows), "englishdomain_history.csv",
                           "text/csv", key="dl_hist")
        extra = [k for k in ("recipe", "verdict") if any(r.get(k) for r in allrows)]      # new metadata, if present
        st.dataframe([{**{k: r[k] for k in ("displayed_at", "domain", "score", "word", "definition",
                                            "source_url", "checked_at", "run_id")},
                       "kind": r.get("name_kind") or "dictionary",
                       "research_priority": r.get("research_priority") or "unknown",
                       **{k: r.get(k) or "" for k in extra}} for r in allrows],
                     width="stretch", hide_index=True,
                     column_config={"source_url": st.column_config.LinkColumn("source")})
        with st.expander("Watchlist and NameBio lookup for a history domain"):
            pick = st.selectbox("Domain", [r["domain"] for r in allrows], key="hist_pick")
            domain_actions(st, db, base, pick, "hist", db.favorite_domains())
    st.subheader("Runs")
    st.dataframe(db.runs(), width="stretch", hide_index=True)


def watchlist_tab(db, base):
    """Watchlist tab (shared by both modes)."""
    favs = db.favorites()
    if not favs:
        st.info("No saved domains yet. Use \"Save to watchlist\" on a result or in the History tab.")
    st.caption("Your notes and statuses are stored separately from the history; removing a domain here only "
               "removes it from the watchlist, never from the history.")
    for f in favs:
        with st.container(border=True):
            a, b, c_ = st.columns([2, 2, 4])
            a.code(f["domain"], language=None)
            if f.get("score") is not None:
                a.caption(f"score {f['score']:.1f} · {f['word']}")
            status = b.selectbox("Status", FAVORITE_STATUSES, index=FAVORITE_STATUSES.index(f["status"]),
                                 key=f"fs_{f['domain']}")
            note = c_.text_input("Note", f["note"], max_chars=500, key=f"fn_{f['domain']}")
            s1, s2 = st.columns(2)
            if s1.button("Save changes", key=f"fsv_{f['domain']}"):
                db.favorite_save(f["domain"], note, status)
                st.rerun()
            if s2.button("Remove from watchlist", key=f"frm_{f['domain']}"):
                db.favorite_remove(f["domain"])
                st.rerun()
            domain_actions(st, db, base, f["domain"], "fav", {f["domain"]})


def main():
    st.set_page_config(page_title="EnglishDomain Finder", page_icon="🔤", layout="wide")
    base = Config.from_env()
    st.title("🔤 EnglishDomain Finder")
    st.caption("Apparently-unregistered domains from English words, constructed names, or numbers. "
               "Every domain gets a real RDAP check; a 404 means *apparently unregistered*, not guaranteed. "
               "Unsupported or inconclusive checks are never reported as available.")
    from englishdomain.ui import smart_page
    from englishdomain.ui.settings import UiSettings
    smart_default = UiSettings.from_env().smart_by_default(smart_page.smart_modules_present())
    with st.sidebar:        # Smart hunt is the default mode when its modules are installed (EDF_UI_DEFAULT_MODE)
        mode = st.radio("Mode", MODES, index=int(smart_default), key="app_mode")
    if mode == MODES[1]:
        db = Database(base.db_path)
        tlds, tld_err = advertised_tlds(base.rdap_bootstrap, base.user_agent)

        def favs_actions(d):                                          # watchlist/NameBio buttons for Smart cards
            favs = d.favorite_domains()
            return lambda container, domain: domain_actions(container, d, base, domain, "smart", favs)
        smart_page.render(base, db, tlds, tld_err, favs_actions, lambda: history_tab(db, base),
                          lambda: watchlist_tab(db, base))
        return
    classic_main(base)


def classic_main(base):
    """The original Classic mode, unchanged apart from its tabs now living in history_tab/watchlist_tab."""
    with st.sidebar:
        st.header("Settings")
        tlds, tld_err = advertised_tlds(base.rdap_bootstrap, base.user_agent)
        if tld_err or not tlds:
            st.warning(f"Could not load the IANA RDAP list ({tld_err}). Only .{base.tld} is offered, and "
                       "the run will refuse to accept anything if its RDAP service cannot be verified.")
            tlds = [base.tld]
        default = tlds.index(base.tld) if base.tld in tlds else (tlds.index("com") if "com" in tlds else 0)
        base.tld = st.selectbox("TLD (IANA-advertised RDAP only)", tlds, index=default,
                                format_func=lambda t: "." + t)
        base.target = st.number_input("Domains to find", 1, 100, base.target)
        base.max_seconds = st.number_input("Time limit (seconds)", 30, 3600, int(base.max_seconds))
        base.max_http_requests = st.number_input("HTTP request budget", 50, 20000, base.max_http_requests)
        base.min_score = st.slider("Minimum score", 0, 90, int(base.min_score))
        base.workers = st.slider("Parallel requests", 1, 8, base.workers)
        with st.expander("Advanced English search (optional)"):
            adv = st.checkbox("Use advanced search", False,
                              help="Off = dictionary search with your vocabulary filter, any topic.")
            if adv:
                base.number_mode = st.selectbox("Numbers in domains", list(numbered.MODES),
                                                 format_func=numbered.MODES.get,
                                                 index=list(numbered.MODES).index(base.number_mode))
                if base.number_mode != "letters":
                    base.digit_count = st.number_input("Number of digits", 1, 63, int(base.digit_count),
                                                       help="Exact count before the TLD: 1234.com has 4 digits.")
                    base.allow_leading_zeros = st.checkbox("Allow leading zeros", base.allow_leading_zeros,
                                                          help="Allows digit blocks such as 007. Zero alone is always allowed.")
                    if base.number_mode == "mixed":
                        base.number_position = st.selectbox("Number placement", list(numbered.POSITIONS),
                                                             format_func=numbered.POSITIONS.get,
                                                             index=list(numbered.POSITIONS).index(base.number_position))
                        st.caption("Every result contains letters plus exactly the chosen number of digits. "
                                   "The letter-length controls below apply to the letters only.")
                    else:
                        st.caption("Searches only digit names, such as 1234.com. Word types, topics, letter lengths "
                                   "and dictionary research do not apply.")
                    st.caption("Minimum score still applies. Lower it to include longer numbered names.")
                kind_labels = {k: names.SEARCH_KIND_LABELS[k] for k in names.KINDS}
                picked = st.multiselect("Kinds of names", list(kind_labels), default=["dictionary"],
                                        format_func=kind_labels.get, disabled=base.number_mode == "numeric")
                base.kinds = ",".join(picked) if picked else "dictionary"
                if "roots" in picked and base.number_mode != "numeric":
                    base.root_words = st.text_input("Root / base words (optional)", base.root_words,
                                                    help="Examples: deep, smart, data. Leave blank to discover roots online. "
                                                         "Each result must contain one entered word intact.")
                    base.root_min_frequency = st.selectbox("Root vocabulary", [3.0, 3.5, 0.0],
                        format_func=lambda n: {3.0: "Broad familiar vocabulary", 3.5: "More familiar words", 0.0: "All dictionary-backed roots"}[n])
                    st.caption("Connected to the [Datamuse word database](https://www.datamuse.com/api/). "
                               "Roots and pairings are discovered online and cached for later searches.")
                base.topic = st.selectbox("Topic", list(lexicon.TOPICS),
                                          index=0, format_func=lambda t: lexicon.TOPICS[t]["label"],
                                          disabled=base.number_mode == "numeric",
                                          help="Guides online root discovery, related-word queries and dictionary ordering.")
                base.use_preferences = st.checkbox("Adapt order to my watchlist", False,
                                                   help="Needs 3+ watchlist names. Only changes the order names "
                                                        "are checked and shown; stored scores never change.")
                st.caption("Online combinations use dictionary-backed base words and evidence that the words occur together. "
                           "Each result includes the word meanings and a source link. Review the combined meaning. "
                           "Recent/emerging words may be unfamiliar and are listed only when their own Wiktionary entry shows "
                           "a 'neologism' label or a dated etymology. With several kinds the target is shared "
                           "between them.")
            else:
                base.kinds, base.topic, base.use_preferences = "dictionary", "any", False
                base.number_mode = "letters"
        levels = dict(quality.FAMILIARITY_LEVELS)
        if base.min_word_frequency not in levels:
            levels[base.min_word_frequency] = f"Custom frequency floor ({base.min_word_frequency:g})"
        base.min_word_frequency = st.selectbox("Dictionary vocabulary", list(levels),
                                               index=list(levels).index(base.min_word_frequency),
                                               format_func=levels.get,
                                               disabled=base.number_mode == "numeric" or "dictionary" not in names.parse_kinds(base.kinds),
                                               help="Filters ordinary dictionary words and their numbered variants, "
                                                    "including cached results. Emerging words and word combinations "
                                                    "have separate rules. Scores are unchanged.")
        numeric = base.number_mode == "numeric"
        if numeric:
            base.topic = "any"
        generated = [] if numeric else [k for k in names.parse_kinds(base.kinds) if k in ("invented", "roots")]
        ranges = [names.supported_length_range(k, base.topic) for k in generated]
        ranges_ok = all(r is not None for r in ranges)
        if ranges_ok and ranges:
            min_supported = max(r[0] for r in ranges)
            max_supported = min(r[1] for r in ranges)
            ranges_ok = min_supported <= max_supported
        else:
            min_supported, max_supported = 1, 30
        if not ranges_ok:
            st.error("The selected generated-name types have no compatible length range for this topic. "
                     "Choose another type or topic.")
            min_supported, max_supported = 1, 30
        base.min_len = min(max(int(base.min_len), min_supported), max_supported)
        base.max_len = min(max(int(base.max_len), min_supported), max_supported)
        if base.max_len < base.min_len:
            base.max_len = base.min_len
        length_help = "Counts letters only (the 'logic' in logic24.com). Not used for numbers-only search."
        if ranges_ok and ranges:
            length_help += (f" Selected generated types support {min_supported}–{max_supported} letters; "
                            "the controls are limited to that range.")
        base.min_len = st.number_input("Minimum letters in name", min_supported, max_supported, base.min_len,
                                       help=length_help, disabled=numeric,
                                       key=f"minimum_name_length_{min_supported}_{max_supported}")
        base.max_len = st.number_input("Maximum letters in name", min_supported, max_supported, base.max_len,
                                       help=length_help, disabled=numeric,
                                       key=f"maximum_name_length_{min_supported}_{max_supported}")
        len_ok = numeric or (ranges_ok and base.min_len <= base.max_len)
        if not numeric and "roots" in names.parse_kinds(base.kinds):
            from englishdomain.online_roots import parse_roots
            try:
                parse_roots(base.root_words)
            except ValueError as error:
                st.error(str(error))
                len_ok = False
        if not numeric and base.min_len > base.max_len:
            st.error("Minimum letters must not be greater than maximum letters.")
        if base.number_mode == "mixed" and base.max_len + base.digit_count > 63:
            len_ok = False
            st.error("Maximum letters plus number of digits must not exceed 63. Reduce either value.")
        base.research_enabled = st.checkbox("Screen market signals (Wikipedia, GitHub)", base.research_enabled,
                                            disabled=numeric,
                                            help="Adds a manual-research priority after each run. Optional "
                                                 "EDF_GITHUB_TOKEN only raises GitHub's rate limit.")
        if numeric:
            base.research_enabled = False
        st.caption(f"Database: `{base.db_path}`")

    db = Database(base.db_path)
    clicked = st.button(f"Find {base.target} New Domains", type="primary", help=f"Checks .{base.tld} via RDAP",
                        disabled=not len_ok)
    run_id = st.session_state.get("run_id")
    outcome = st.session_state.get("outcome")

    if clicked:
        bar = st.progress(0.0, text="Starting...")
        line = st.empty()

        def progress(ev):
            found = ev.get("found", 0)
            if ev["type"] == "found":
                st.session_state["_f"] = st.session_state.get("_f", 0) + 1
                found = st.session_state["_f"]
            if ev["type"] in ("status", "found", "done"):
                bar.progress(min(1.0, found / base.target), text=f"{found}/{base.target} new domains found")
                line.caption(ev.get("msg") or f"found {ev.get('domain', '')}")

        st.session_state["_f"] = 0
        res = Finder(base, db, progress=progress).run()
        bar.progress(min(1.0, len(res.rows) / base.target), text=f"{len(res.rows)}/{base.target} new domains found")
        line.empty()
        run_id = st.session_state["run_id"] = res.run_id
        outcome = st.session_state["outcome"] = {"stop": res.stop_reason, "errors": res.errors,
                                                 "counters": res.counters}
    elif run_id is None:
        run_id = db.last_run_id()

    tab_new, tab_hist, tab_fav = st.tabs(["Latest run", "History", "Watchlist"])
    with tab_new:
        if run_id is None:
            st.info("Press the button to start. A domain shown here is never shown again in future runs.")
        else:
            rows = db.displayed(run_id)
            if outcome:
                msg = f"{STOP_TEXT.get(outcome['stop'], outcome['stop'])} Found {len(rows)} of {base.target}."
                (st.success if outcome["stop"] == "target_reached" else st.warning)(msg)
                c = outcome["counters"]
                st.caption(f"{c.get('words_verified', 0)} words verified, {c.get('rdap_checks', 0)} RDAP checks, "
                           f"{c.get('http_requests', 0)} HTTP requests.")
                if c.get("wiktionary_429"):
                    st.info(f"Wiktionary answered HTTP 429 (rate limit) {c['wiktionary_429']} time(s); the tool "
                            f"waited {c.get('rate_limit_wait_s', 0)} s in total (Retry-After honoured, at least "
                            "5 s when none was given). Saved words and progress were kept.")
                if c.get("found_by_kind") and len(c["found_by_kind"]) > 1:
                    st.caption("Found by kind: " + ", ".join(f"{names.KIND_LABELS.get(k, k)}: {n}"
                                                           for k, n in c["found_by_kind"].items()))
                for note in c.get("notes", []):
                    st.caption(note)
                if outcome["errors"]:
                    with st.expander(f"{len(outcome['errors'])} problem(s) reported"):
                        for e in outcome["errors"]:
                            st.write("•", e)
            else:
                st.caption(f"Showing run #{run_id} (from the database).")
            if st.radio("Order", ["By score", "By manual-research order"], horizontal=True,
                        key="run_order", help=RANK_HELP) == "By manual-research order":
                rows = sorted(rows, key=lambda r: -scoring.research_rank(r))
            render_results(rows, f"run{run_id}", db, base)
    with tab_hist:
        history_tab(db, base)
    with tab_fav:
        watchlist_tab(db, base)


if __name__ == "__main__":
    main()
