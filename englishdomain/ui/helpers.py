"""Pure helpers (no Streamlit): brief building, row normalising, CSV, secrets redaction, diagnostics."""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import os
import re
from importlib import metadata

from ..contracts import THEMES, Brief

STYLES = ("classical", "techy", "soft", "hard", "playful", "serious", "short", "invented")
THEME_LABELS = {"ai_tech": "AI & tech", "science_math": "Science & math", "mind_knowledge": "Mind & knowledge",
                "business_finance": "Business & finance", "creative_media": "Creative & media",
                "nature_energy": "Nature & energy"}
FAMILIES = ("blend", "compound", "classical", "affix", "clip", "respell", "markov", "dictionary", "legacy")
FAMILY_COLORS = {"blend": "violet", "compound": "blue", "classical": "orange", "affix": "green", "clip": "yellow",
                 "respell": "red", "markov": "gray", "dictionary": "primary", "legacy": "gray"}
VERDICT_COLORS = {"accept": "green", "maybe": "orange", "reject": "red"}
FLAG_COLORS = {"offensive_substring": "red", "trademark_like": "red", "hidden_word": "orange", "awkward": "orange"}
FUNNEL_STAGES = (("generated", "Generated"), ("judged", "Judged"), ("judge_pass", "Passed the judge"),
                 ("dns_checked", "DNS-checked"), ("rdap_checked", "RDAP-checked"), ("available", "Apparently available"),
                 ("shown", "Shown"))
STOP_TEXT = {
    "target_reached": "Target reached.",
    "user_stop": "Stopped by you. Everything found so far is kept; use Resume to continue.",
    "time_limit": "Stopped: the time limit you set was reached.",
    "request_budget": "Stopped: the request budget was used up.",
    "rdap_unavailable": "Stopped: this TLD has no usable, verified RDAP service, so NO domain was accepted.",
    "source_failure": "Stopped: an online source kept failing. Saved results are kept.",
    "interrupted": "Interrupted. Saved results are kept; use Resume to continue.",
    "exhausted": "Stopped: truly nothing is left for this brief. Try a broader brief or other themes.",
    "crashed": "The hunt crashed (see the error above). Saved results are kept.",
}
OPTIONAL_PACKAGES = ("wordfreq", "pyphen", "pronouncing", "dnspython", "vaderSentiment", "nltk")
_MODULES = {"dnspython": "dns"}
_SIGNALS = ("like", "dislike", "star")


def split_words(text: str) -> tuple:
    """'a, b  c' -> ('a','b','c'): lowercase, unique, order kept."""
    out: list[str] = []
    for w in re.split(r"[,;\s]+", (text or "").lower()):
        w = w.strip()
        if w and w not in out:
            out.append(w)
    return tuple(out)


def build_brief(text="", themes=(), free_themes="", styles=(), min_len=4, max_len=9, tld="si", avoid="",
                quality_floor=60.0, families=(), duo_roots=()) -> Brief:
    """Assemble a Brief from sidebar values. Free-text themes become extra theme keys; swaps bad lengths."""
    lo, hi = sorted((max(1, int(min_len)), max(1, int(max_len))))
    if isinstance(duo_roots, str):
        duo_roots = re.split(r"[,;\s]+", duo_roots)
    roots = []
    for w in duo_roots or ():
        w = str(w).strip().lower()
        if re.fullmatch(r"[a-z]{2,12}", w) and w not in roots:
            roots.append(w)
    roots = tuple(roots[:10])
    if roots:
        hi = max(hi, 14)                            # root + partner needs room
    extra = tuple(re.sub(r"[^a-z0-9_]+", "_", t.lower()).strip("_") for t in re.split(r"[,;]", free_themes or "") if t.strip())
    return Brief(text=(text or "").strip(), themes=tuple(themes) + tuple(t for t in extra if t and t not in themes),
                 keywords=(), min_len=lo, max_len=hi, tld=(tld or "si").lower().lstrip("."), style=tuple(styles),
                 avoid=split_words(avoid), families=tuple(families), quality_floor=float(quality_floor), duo_roots=roots)


def redact(text, secrets=()) -> str:
    """Remove every known secret (and common key shapes) from a message before it is shown or logged."""
    out = str(text)
    for s in secrets:
        if s and len(s) >= 4:
            out = out.replace(s, "***")
    return re.sub(r"\b(sk-[A-Za-z0-9_\-]{8,}|sk-ant-[A-Za-z0-9_\-]{8,})", "***", out)


def normalize_row(r: dict) -> dict:
    """Fill every field a Smart result card needs; tolerate older/partial rows (never raises)."""
    r = dict(r or {})
    domain = str(r.get("domain") or "")
    parts = r.get("parts")
    if not isinstance(parts, dict):
        parts = {}
    if not parts:                                   # older Classic rows carry s_* sub-scores
        parts = {k[2:]: r[k] for k in ("s_linguistic", "s_brevity", "s_memorability", "s_brandability",
                                       "s_spelling") if r.get(k) is not None}
    flags, reasons = r.get("flags") or [], r.get("reasons") or []
    if isinstance(flags, str):
        flags = [f for f in flags.split("|") if f]
    if isinstance(reasons, str):
        reasons = [x for x in reasons.split("|") if x]
    try:
        score = float(r.get("score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    return {**r, "domain": domain, "name": r.get("name") or domain.split(".")[0], "score": score,
            "verdict": r.get("verdict") or "", "recipe": r.get("recipe") or "", "family": r.get("family") or "",
            "rationale": r.get("rationale") or "", "reasons": list(reasons), "flags": list(flags), "parts": parts,
            "method": r.get("method") or ("rdap" if r.get("rdap_http_status") or r.get("rdap_url") else ""),
            "http_status": r.get("http_status", r.get("rdap_http_status")), "checked_at": r.get("checked_at") or "",
            "url": r.get("url") or r.get("rdap_url") or ""}


SMART_CSV_FIELDS = ["domain", "score", "verdict", "recipe", "family", "rationale", "reasons", "flags", "parts",
                    "method", "http_status", "checked_at", "url"]


def smart_csv(rows) -> str:
    """CSV of Smart results. Contains search results only, never settings or keys."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=SMART_CSV_FIELDS, extrasaction="ignore")
    w.writeheader()
    for r in map(normalize_row, rows):
        r["reasons"] = " | ".join(map(str, r["reasons"]))
        r["flags"] = " | ".join(map(str, r["flags"]))
        r["parts"] = json.dumps(r["parts"], sort_keys=True)
        w.writerow(r)
    return buf.getvalue()


def trend(history: list) -> str:
    """▲ / ▼ / • from a list of an arm's successive rewards (last vs the mean of the earlier ones)."""
    if len(history) < 3:
        return "•"
    prev = sum(history[:-1]) / len(history[:-1])
    d = history[-1] - prev
    return "▲" if d > 0.02 else ("▼" if d < -0.02 else "•")


def packages_status() -> list[dict]:
    """Installed optional packages: [{package, installed, version}] (never imports them)."""
    out = []
    for p in OPTIONAL_PACKAGES:
        found = importlib.util.find_spec(_MODULES.get(p, p)) is not None
        try:
            ver = metadata.version(p) if found else ""
        except metadata.PackageNotFoundError:
            ver = ""
        out.append({"package": p, "installed": found, "version": ver})
    return out


def db_overview(db) -> dict:
    """DB file size and row counts of every table (never raises)."""
    info: dict = {"path": getattr(db, "path", ""), "size_kb": 0.0, "tables": {}}
    try:
        info["size_kb"] = round(os.path.getsize(db.path) / 1024, 1)
        with db.conn() as c:
            names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            for n in names:
                info["tables"][n] = c.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def valid_signal(signal: str) -> bool:
    return signal in _SIGNALS
