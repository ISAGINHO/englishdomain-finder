"""Optional AI Director: parse_brief, propose_roots, critique.

LLM output is only ever *data to validate*: never a fact about availability, dictionary meaning or trademarks.
Each task falls back to a deterministic heuristic when the LLM is null, failing, or out of budget
(EDF_BRAIN_LLM_CALLS per run; answers are cached by prompt hash in brain_llm_cache and cost nothing).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace

from ..contracts import THEMES, Brief, LLMError, Morpheme

VULGAR = ("fuck", "shit", "cunt", "dick", "cock", "pussy", "bitch", "whore", "slut", "nazi", "rape", "nigg",
          "fag", "porn", "anal", "piss", "tits", "twat", "bastard", "kill", "sex")
THEME_WORDS = {
    "ai_tech": ("ai", "tech", "software", "data", "cyber", "digital", "machine", "robot", "cloud", "code", "algorithm"),
    "science_math": ("science", "math", "physics", "quantum", "chemistry", "biology", "geometry", "logic", "lab"),
    "mind_knowledge": ("mind", "knowledge", "wisdom", "learn", "think", "brain", "memory", "philosophy", "education"),
    "business_finance": ("business", "finance", "money", "bank", "trade", "invest", "market", "capital", "startup"),
    "creative_media": ("creative", "media", "art", "design", "music", "story", "film", "studio", "brand"),
    "nature_energy": ("nature", "energy", "solar", "green", "earth", "forest", "ocean", "climate", "power"),
}
STYLE_WORDS = {
    "classical": ("classical", "latin", "greek", "ancient"), "techy": ("techy", "tech", "futuristic", "modern"),
    "soft": ("soft", "gentle", "smooth", "calm"), "hard": ("hard", "strong", "sharp", "bold"),
    "playful": ("playful", "fun", "friendly", "quirky"), "serious": ("serious", "professional", "corporate"),
    "short": ("short", "brief", "tiny", "compact"), "invented": ("invented", "made-up", "coined", "brandable"),
}
KINDS = ("word", "root", "prefix", "suffix", "combining")
ORIGINS = ("english", "greek", "latin", "germanic", "romance", "other")


def parse_json(text: str):
    """Defensive JSON extraction: strips fences/prose, tries the first {...} or [...] block; None on failure."""
    if not isinstance(text, str):
        return None
    t = re.sub(r"```(?:json)?", "", text).strip()
    for cand in (t, *re.findall(r"\{.*\}|\[.*\]", t, flags=re.S)):
        try:
            return json.loads(cand)
        except (ValueError, TypeError):
            continue
    return None


def is_vulgar(text: str) -> bool:
    t = text.lower()
    return any(v in t for v in VULGAR)


class Director:
    def __init__(self, llm, brain_db, lexicon=None, settings=None, notify=None):
        from .settings import BrainSettings
        self.llm, self.bdb, self.lexicon = llm, brain_db, lexicon
        self.settings = settings or BrainSettings.from_env()
        self.budget = self.settings.llm_calls
        self.calls = 0
        self.notify = notify or (lambda msg: None)

    @property
    def usable(self) -> bool:
        return bool(getattr(self.llm, "available", False)) and self.calls < self.budget

    def _ask(self, task: str, prompt: str, system: str):
        """Return parsed JSON from cache or the LLM; None when unavailable/failing/unparseable."""
        h = hashlib.sha1((task + "\x00" + system + "\x00" + prompt).encode("utf-8")).hexdigest()
        try:
            cached = self.bdb.cache_get(h)
        except Exception:                              # noqa: BLE001
            cached = None
        if cached is not None:
            return parse_json(cached)
        if not self.usable:
            return None
        self.calls += 1
        try:
            raw = self.llm.complete(prompt, system=system, max_tokens=900, json_mode=True)
        except LLMError as e:
            self.notify(f"LLM unavailable for {task} ({e}); using built-in heuristics.")
            return None
        except Exception as e:                         # noqa: BLE001
            self.notify(f"LLM error for {task} ({e}); using built-in heuristics.")
            return None
        data = parse_json(raw)
        if data is None:
            self.notify(f"LLM answer for {task} was not valid JSON; using built-in heuristics.")
            return None
        try:
            self.bdb.cache_put(h, task, raw)
        except Exception:                              # noqa: BLE001
            pass
        return data

    # ---- 1. parse_brief --------------------------------------------------------------
    def parse_brief(self, text: str, base: Brief | None = None) -> Brief:
        base = base or Brief()
        text = (text or "").strip()
        heur = self._heuristic_brief(text, base)
        sys_p = "You turn a domain-name wish into strict JSON. No prose."
        prompt = (f"Wish: {text!r}\nAllowed themes: {list(THEMES)} (or short free-text theme keys).\n"
                  'Return {"themes":[...],"keywords":[...],"style":[subset of ' + str(list(STYLE_WORDS)) + '],'
                  '"min_len":int,"max_len":int,"avoid":[...]}')
        data = self._ask("parse_brief", prompt, sys_p) if text else None
        if not isinstance(data, dict):
            return heur
        try:
            themes = tuple(t for t in (_slug(x) for x in data.get("themes", [])[:6]) if t) or heur.themes
            style = tuple(s for s in data.get("style", []) if s in STYLE_WORDS) or heur.style
            kw = tuple(k for k in (_slug(x) for x in data.get("keywords", [])[:10]) if k) or heur.keywords
            avoid = tuple(sorted(set(heur.avoid) | {a for a in (_slug(x) for x in data.get("avoid", [])[:10]) if a}))
            lo, hi = int(data.get("min_len", heur.min_len)), int(data.get("max_len", heur.max_len))
            lo, hi = max(2, min(lo, 20)), max(2, min(hi, 20))
            if lo > hi:
                lo, hi = hi, lo
            return replace(heur, themes=themes, style=style, keywords=kw, avoid=avoid, min_len=lo, max_len=hi)
        except (TypeError, ValueError, AttributeError):
            return heur

    def _heuristic_brief(self, text: str, base: Brief) -> Brief:
        low = text.lower()
        words = re.findall(r"[a-z]+", low)
        themes = [t for t, keys in THEME_WORDS.items() if any(k in words or any(w.startswith(k) for w in words if len(k) > 3)
                                                              for k in keys)]
        style = [s for s, keys in STYLE_WORDS.items() if any(k in words for k in keys)]
        avoid = {w for m in re.findall(r"(?:avoid|without|no|not)\s+([a-z]+)", low) for w in [m] if len(w) > 2}
        lo, hi = base.min_len, base.max_len
        if m := re.search(r"between\s+(\d+)\s+(?:and|to|-)\s+(\d+)", low) or re.search(r"(\d+)\s*-\s*(\d+)\s+letters", low):
            lo, hi = int(m.group(1)), int(m.group(2))
        elif m := re.search(r"(?:under|below|max(?:imum)?|up to|at most)\s+(\d+)", low):
            hi = int(m.group(1))
        elif m := re.search(r"(\d+)\s+letters?", low):
            lo = hi = int(m.group(1))
        elif "short" in style:
            hi = min(hi, 6)
        lo, hi = max(2, min(lo, 20)), max(2, min(hi, 20))
        if lo > hi:
            lo, hi = hi, lo
        stop = {"the", "and", "for", "with", "that", "names", "name", "domain", "domains", "sound", "like", "short",
                "long", "avoid", "without", "not", "letters", "between", "under", "some", "good"}
        keywords = tuple(dict.fromkeys(w for w in words if len(w) > 3 and w not in stop and w not in avoid))[:8]
        themes_t = tuple(themes)
        if not themes_t and text and self.lexicon is not None:      # free-text theme created via the lexicon
            try:
                ms = self.lexicon.expand_theme(text, limit=40)
                if ms:
                    self.lexicon.learn(list(ms))
                    themes_t = (_slug(text)[:40],) if _slug(text) else ()
            except Exception:                                       # noqa: BLE001
                pass
        return replace(base, text=text or base.text, themes=themes_t or tuple(base.themes), keywords=keywords or base.keywords,
                       style=tuple(style) or base.style, avoid=tuple(sorted(avoid | set(base.avoid))), min_len=lo, max_len=hi)

    # ---- 2. propose_roots ------------------------------------------------------------
    def propose_roots(self, theme: str, have=()) -> list[Morpheme]:
        have_set = {str(h).lower() for h in have}
        prompt = (f"Theme: {theme!r}. Propose up to 15 NEW English words, Greek/Latin roots or combining forms "
                  f"(2-8 letters, a-z only) useful for building brand names. Already known: {sorted(have_set)[:60]}.\n"
                  'Return {"roots":[{"text":str,"kind":"word|root|prefix|suffix|combining","meaning":str,'
                  '"origin":"english|greek|latin|germanic|romance|other"}]}')
        data = self._ask("propose_roots", prompt, "You are a careful etymologist. Strict JSON only.")
        items = data.get("roots") if isinstance(data, dict) else data if isinstance(data, list) else None
        out: list[Morpheme] = []
        for it in (items or [])[:30]:
            m = self._validate_root(it, have_set | {x.text for x in out}, theme)
            if m:
                out.append(m)
        if out and self.lexicon is not None:
            try:
                self.lexicon.learn(out)
            except Exception as e:                                  # noqa: BLE001
                self.notify(f"Could not store new roots ({e}).")
        return out

    def _validate_root(self, it, have: set, theme: str) -> Morpheme | None:
        if not isinstance(it, dict):
            return None
        text = str(it.get("text", "")).strip().lower()
        kind = str(it.get("kind", "root")).lower()
        meaning = re.sub(r"\s+", " ", str(it.get("meaning", ""))).strip()[:60]
        origin = str(it.get("origin", "other")).lower()
        if not re.fullmatch(r"[a-z]{2,8}", text) or text in have or is_vulgar(text) or is_vulgar(meaning):
            return None
        kind = kind if kind in KINDS else "root"
        origin = origin if origin in ORIGINS else "other"
        known = False
        if self.lexicon is not None:
            try:
                known = bool(self.lexicon.is_word(text)) or bool(self.lexicon.segment(text))
            except Exception:                                       # noqa: BLE001
                known = False
        # soft path: a classical combining form whose gloss is made of real words (kept, but labelled source="llm")
        if not known and not (kind != "word" and origin in ("greek", "latin") and meaning and self.lexicon is not None
                              and all(self._safe_is_word(w) for w in re.findall(r"[a-z]+", meaning.lower()) if len(w) > 2)):
            return None
        return Morpheme(text, kind, meaning, origin, (theme,) if theme else (), 0.0, "llm")

    def _safe_is_word(self, w: str) -> bool:
        try:
            return bool(self.lexicon.is_word(w))
        except Exception:                                           # noqa: BLE001
            return False

    # ---- 3. critique -----------------------------------------------------------------
    def critique(self, summary: dict) -> dict:
        """summary: {"arms":[{recipe,theme,checks,successes,yield,state}...]}. Returns {push,drop,push_themes,drop_themes}
        (lists of recipe ids / theme keys, restricted to those present in the summary)."""
        recipes = {a["recipe"] for a in summary.get("arms", [])}
        themes = {a["theme"] for a in summary.get("arms", []) if a.get("theme")}
        heur = self._heuristic_critique(summary)
        arms = [{k: a[k] for k in ("recipe", "theme", "checks", "successes", "yield") if k in a}
                for a in summary.get("arms", [])[:40]]
        prompt = ('Arms of a domain-name search (recipe, theme, checks, successes, yield):\n' + json.dumps(arms) +
                  '\nReturn {"push":[recipe ids],"drop":[recipe ids],"push_themes":[...],"drop_themes":[...]} '
                  "using only recipe ids and themes listed above.")
        data = self._ask("critique", prompt, "You tune a search strategy. Strict JSON only.")
        if not isinstance(data, dict):
            return heur
        pick = lambda key, allowed: [x for x in data.get(key, []) if isinstance(x, str) and x in allowed][:5]  # noqa: E731
        res = {"push": pick("push", recipes), "drop": pick("drop", recipes),
               "push_themes": pick("push_themes", themes), "drop_themes": pick("drop_themes", themes)}
        return res if any(res.values()) else heur

    @staticmethod
    def _heuristic_critique(summary: dict) -> dict:
        by: dict[str, list] = {}
        for a in summary.get("arms", []):
            r = by.setdefault(a["recipe"], [0.0, 0.0])
            r[0] += a.get("checks", 0)
            r[1] += a.get("successes", 0)
        push = [r for r, (c, s) in sorted(by.items(), key=lambda kv: -(kv[1][1] / kv[1][0] if kv[1][0] else 0))
                if c >= 20 and s > 0][:2]
        drop = [r for r, (c, s) in by.items() if c >= 100 and s == 0]
        return {"push": push, "drop": drop, "push_themes": [], "drop_themes": []}


def _slug(x) -> str:
    return re.sub(r"[^a-z0-9_ ]+", "", str(x).lower()).strip().replace(" ", "_")[:40]
