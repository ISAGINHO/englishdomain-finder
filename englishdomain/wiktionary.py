"""English Wiktionary (MediaWiki API): discover English lemmas and verify them from real entries."""
from __future__ import annotations

import json
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass

from .http import Http


class SourceError(Exception):
    """A dictionary source answered with something unusable (distinct from a network failure)."""


# --------------------------------------------------------------------------- titles
def normalize_title(title: str) -> str | None:
    """Return the title if it is a plain lowercase a-z word usable as a domain label, else None.
    No folding: "café" is not turned into "cafe", and capitalised titles (proper nouns) are excluded."""
    return title if title and re.fullmatch(r"[a-z]+", title) else None


# --------------------------------------------------------------------------- wikitext
_ENGLISH = re.compile(r"(?m)^==\s*English\s*==\s*$")
_L2 = re.compile(r"(?m)^==[^=].*?==\s*$")
_HEADER = re.compile(r"^={3,5}\s*(.+?)\s*={3,5}\s*$")
_SENSE = re.compile(r"^#(?![#:*])\s*(.*)$")
ALLOWED_POS = {"Noun", "Verb", "Adjective", "Adverb"}
REJECT_LABELS = {"offensive", "vulgar", "derogatory", "slur", "ethnic slur", "pejorative", "abbreviation",
                 "initialism", "acronym", "misspelling", "nonstandard", "proscribed", "obsolete"}
_GRAM = (r"(?:first|second|third|1st|2nd|3rd|person|singular|plural|present|perfect|pluperfect|future|"
         r"imperfect|active|passive|indicative|subjunctive|imperative|infinitive|participle|genitive|"
         r"dative|accusative|ablative|vocative|nominative|locative|masculine|feminine|neuter|comparative|"
         r"superlative|supine|gerund|gerundive|dual|inflection|form|forms|spelling|variant|misspelling|"
         r"contraction|alternative|obsolete|archaic|nonstandard|and|or|simple|tense|third-person|abbreviation|"
         r"initialism|acronym|clipping|ellipsis|dated|rare|dialect|eye|pronunciation|us|uk|british|american|standard)")
NON_LEMMA = re.compile(rf"^(?:{_GRAM}\b[\s,/-]*)+of\b", re.I)


def english_section(wikitext: str) -> str | None:
    m = _ENGLISH.search(wikitext)
    if not m:
        return None
    rest = wikitext[m.end():]
    n = _L2.search(rest)
    return rest[:n.start()] if n else rest


def _template_text(m: re.Match, labels: list[str]) -> str:
    parts = m.group(1).split("|")
    name = parts[0].strip().lower()
    pos_args = [p.strip() for p in parts[1:] if "=" not in p]
    if name in ("lb", "label", "lbl") and len(pos_args) >= 2:
        labels.extend(a.lower() for a in pos_args[1:] if a)
        return ""
    if name in ("l", "m", "link", "mention", "w", "vern", "ll", "l-self", "m-self") and len(pos_args) >= 2:
        return pos_args[2] if len(pos_args) > 2 and pos_args[2] else pos_args[1]
    if name in ("non-gloss definition", "non-gloss", "n-g", "ng", "gloss", "gl") and pos_args:
        return pos_args[0]
    return ""


def clean_gloss(text: str) -> tuple[str, list[str]]:
    """Reduce a wikitext definition line to plain English; also return its usage labels."""
    labels: list[str] = []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>]*?/>|<ref[^>]*?>.*?</ref>", "", text, flags=re.S)
    prev = None
    while prev != text:                                   # resolve innermost templates first
        prev = text
        text = re.sub(r"\{\{([^{}]*)\}\}", lambda m: _template_text(m, labels), text)
    text = re.sub(r"\[\[(?:Category|File|Image):[^\]]*\]\]", "", text, flags=re.I)
    text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"'{2,}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;:")
    return text, labels


@dataclass
class Entry:
    word: str
    pos: str
    definition: str
    labels: list[str]


def parse_english_entry(title: str, wikitext: str | None):
    """Return (Entry, None) when the page holds a genuine English common-word lemma, else (None, reason)."""
    if wikitext is None:
        return None, "page_missing"
    sec = english_section(wikitext)
    if sec is None:
        return None, "no_english_section"
    pos, senses, seen_allowed_pos, only_inflected = None, [], False, True
    for line in sec.splitlines():
        h = _HEADER.match(line)
        if h:
            pos = h.group(1)
            continue
        s = _SENSE.match(line)
        if not s or pos not in ALLOWED_POS:
            continue
        seen_allowed_pos = True
        gloss, labels = clean_gloss(s.group(1))
        if not gloss or len(gloss) < 3:
            continue
        if NON_LEMMA.match(gloss):
            continue
        only_inflected = False
        if set(labels) & REJECT_LABELS:
            continue
        senses.append((pos, gloss, labels))
    if not seen_allowed_pos:
        return None, "not_a_common_word_lemma"
    if only_inflected and not senses:
        return None, "inflected_form_only"
    if not senses:
        return None, "unsuitable_labels_only"
    labels = sorted({lab for _, _, ls in senses[:3] for lab in ls})
    definition = "; ".join(g for _, g, _ in senses[:3])
    return Entry(title, senses[0][0], definition[:400], labels), None


# --------------------------------------------------------------------------- recent / emerging evidence
# A word is only called "emerging" when its own Wiktionary entry says so: a "neologism" label, or an
# etymology that dates its coinage / first attestation / popularisation to a recent year. No guessing.
_NEO_LABEL = re.compile(r"\{\{\s*(?:lb|label|lbl)\s*\|\s*en\s*\|[^{}]*?\bneologism\b", re.I)
_YEAR_CTX = re.compile(r"(?i)\b(coined|first\s+(?:attested|used|recorded|appeared)|attested|introduced|"
                       r"popularli?[sz]ed|invented|originated|emerged|since)\b[^.\n]{0,60}?\b((?:19|20)\d\d)\b")


def _etymology_text(sec: str) -> str:
    out, inside = [], False
    for line in sec.splitlines():
        h = _HEADER.match(line)
        if h:
            inside = h.group(1).lower().startswith("etymology")
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def recent_evidence(wikitext: str | None, since_year: int = 2005) -> dict | None:
    """Evidence from the entry itself that the word is recent/emerging, else None.
    Returns {"kind": "etymology"|"label", "year": int|None, "evidence": str}."""
    if not wikitext:
        return None
    sec = english_section(wikitext)
    if sec is None:
        return None
    for m in _YEAR_CTX.finditer(clean_gloss(_etymology_text(sec))[0]):
        year = int(m.group(2))
        if since_year <= year <= 2100:
            return {"kind": "etymology", "year": year,
                    "evidence": f"Wiktionary etymology says {m.group(1).lower()} {year}"}
    if _NEO_LABEL.search(sec):
        return {"kind": "label", "year": None,
                "evidence": "Wiktionary labels a sense of this word 'neologism' (no date given)"}
    return None


def page_kind(wikitext: str | None) -> str:
    """'english' (has an English section), 'other' (page exists, other languages only), 'absent'."""
    if wikitext is None:
        return "absent"
    return "english" if english_section(wikitext) is not None else "other"


# --------------------------------------------------------------------------- API access
class WiktionarySource:
    name = "Wiktionary"

    def __init__(self, cfg, http: Http):
        self.cfg, self.http = cfg, http
        # Polite use of the Wiktionary API: strictly one request at a time, about one second apart, and
        # a 429 is honoured (Retry-After, else at least cfg.wiktionary_429_default_wait seconds).
        host = urllib.parse.urlparse(cfg.wiktionary_api).netloc
        http.serialize_host(host)
        http.host_interval[host] = max(0.0, cfg.wiktionary_interval)
        http.host_rate_policy[host] = (cfg.wiktionary_429_default_wait, cfg.wiktionary_429_max_wait)

    def page_url(self, word: str) -> str:
        return self.cfg.wiktionary_wiki + urllib.parse.quote(word) + "#English"

    def _api(self, params: dict, use_cache=False) -> dict:
        r = self.http.get(self.cfg.wiktionary_api,
                          {**params, "format": "json", "formatversion": "2"}, use_cache=use_cache,
                          accept="application/json")
        if r.status != 200:
            raise SourceError(f"Wiktionary API returned HTTP {r.status}")
        try:
            data = json.loads(r.body)
        except ValueError as e:
            raise SourceError(f"Wiktionary API returned invalid JSON: {e}") from e
        if isinstance(data, dict) and "error" in data:
            raise SourceError(f"Wiktionary API error: {data['error'].get('info', data['error'])}")
        return data

    def search(self, query: str, offset: int = 0, limit: int = 50) -> list[str]:
        data = self._api({"action": "query", "list": "search", "srsearch": query, "srnamespace": "0",
                          "srlimit": str(limit), "sroffset": str(offset), "srprop": ""})
        return [h["title"] for h in data.get("query", {}).get("search", []) if "title" in h]

    def category_members(self, category: str, max_pages: int = 3, sink: list | None = None) -> list[str]:
        """`sink`, when given, receives each page's titles as they arrive. The caller can verify these
        partial results after a non-rate-limit error; on HTTP 429 it leaves the query incomplete and retries
        it in a later run instead of sending more requests immediately."""
        titles, cont = [], None
        for _ in range(max_pages):
            params = {"action": "query", "list": "categorymembers", "cmtitle": category,
                      "cmlimit": "500", "cmtype": "page", "cmnamespace": "0"}
            if cont:
                params["cmcontinue"] = cont
            data = self._api(params)
            page = [m["title"] for m in data.get("query", {}).get("categorymembers", []) if "title" in m]
            titles += page
            if sink is not None:
                sink.extend(page)
            cont = data.get("continue", {}).get("cmcontinue")
            if not cont:
                break
        return titles

    def fetch_wikitext(self, titles: list[str]) -> dict[str, str | None]:
        """One request for up to 20 pages. Maps each requested title to wikitext, or None if missing."""
        data = self._api({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                          "titles": "|".join(titles)}, use_cache=True)
        out: dict[str, str | None] = {t: None for t in titles}
        for p in data.get("query", {}).get("pages", []):
            if p.get("missing") or "revisions" not in p:
                continue
            try:
                out[p["title"]] = p["revisions"][0]["slots"]["main"]["content"]
            except (KeyError, IndexError):
                pass
        return out
