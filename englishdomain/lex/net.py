"""Optional network sources: Datamuse neighbours and Wiktionary affix harvesting. Everything fails soft."""
from __future__ import annotations

import json
import re

_AZ = re.compile(r"[a-z]+")


def _get_json(http, url: str, params: dict):
    resp = http.get(url, params, use_cache=True, accept="application/json")
    if getattr(resp, "status", 200) != 200:
        raise RuntimeError(f"status {resp.status}")
    return json.loads(resp.body)


def datamuse_words(http, settings, store, word: str, rel: str) -> list:
    """Words from Datamuse for `word`; rel is 'ml' (means like) or 'rel_trg' (triggers). [] on any failure."""
    key = f"dm:{rel}:{word}"
    hit = store.cache_get(key, settings.cache_ttl_days)
    if hit is not None:
        return hit
    if http is None or not settings.use_network:
        return []
    try:
        data = _get_json(http, settings.datamuse_url, {rel: word, "max": settings.datamuse_max})
        words = [d["word"].lower() for d in data if isinstance(d, dict) and _AZ.fullmatch(str(d.get("word", "")).lower())]
    except Exception:
        return []
    store.cache_put(key, words)
    return words


def _affix_text(title: str):
    """'neo-' -> ('prefix','neo'); '-ology' -> ('suffix','ology'); 'techno-' etc. Returns None if unusable."""
    t = title.strip().lower()
    if t.startswith("-") and not t.endswith("-"):
        kind, core = "suffix", t[1:]
    elif t.endswith("-") and not t.startswith("-"):
        kind, core = "prefix", t[:-1]
    else:
        return None
    return (kind, core) if _AZ.fullmatch(core) and 2 <= len(core) <= 8 else None


def harvest_affixes(http, settings, lex, limit: int = 40) -> dict:
    """Learn affixes from Wiktionary categories; returns {"learned": n, "checked": m, "notes": [...]}."""
    out = {"learned": 0, "checked": 0, "notes": []}
    if http is None or not settings.use_network:
        out["notes"].append("harvest skipped: no network client")
        return out
    cats = (("Category:English prefixes", "prefix"), ("Category:English suffixes", "suffix"),
            ("Category:English combining forms", "combining"))
    found: dict = {}
    for cat, default_kind in cats:
        try:
            data = _get_json(http, settings.wiktionary_url, {
                "action": "query", "list": "categorymembers", "cmtitle": cat, "cmlimit": 500,
                "cmnamespace": 0, "format": "json"})
            for m in data.get("query", {}).get("categorymembers", []):
                a = _affix_text(m.get("title", ""))
                if a:
                    kind = "combining" if default_kind == "combining" and a[0] == "prefix" else a[0]
                    found.setdefault((kind, a[1]), a[0])
        except Exception as e:
            out["notes"].append(f"{cat}: {type(e).__name__}")
    items = [(k, c, raw) for (k, c), raw in found.items() if not lex.has(c, k)]
    sizes: dict = {}
    for i in range(0, len(items), 40):
        chunk = items[i:i + 40]
        titles = {}
        for kind, core, raw in chunk:
            cat = f"Category:English words {'suffixed' if raw == 'suffix' else 'prefixed'} with " \
                  f"{'-' + core if raw == 'suffix' else core + '-'}"
            titles[cat] = (kind, core)
        try:
            data = _get_json(http, settings.wiktionary_url, {
                "action": "query", "prop": "categoryinfo", "titles": "|".join(titles), "format": "json"})
            for page in data.get("query", {}).get("pages", {}).values():
                kc = titles.get(page.get("title", ""))
                if kc:
                    sizes[kc] = int(page.get("categoryinfo", {}).get("pages", 0))
        except Exception as e:
            out["notes"].append(f"categoryinfo: {type(e).__name__}")
    out["checked"] = len(items)
    from ..contracts import Morpheme
    good = sorted(((n, kc) for kc, n in sizes.items() if n >= settings.min_affix_words), reverse=True)[:limit]
    new = [Morpheme(text=core, kind=kind, meaning=f"{kind} (Wiktionary: {n} English words)", origin="other",
                    themes=(), freq=0.0, source="wiktionary") for n, (kind, core) in good]
    before = lex.count()
    lex.learn(new)
    out["learned"] = lex.count() - before
    return out
