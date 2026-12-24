"""Search pipeline: discover -> verify in dictionary -> score -> RDAP check -> persist (never repeating)."""
from __future__ import annotations

import random
import string
import threading
import time
from urllib.parse import urlparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import lexicon, names, numbered
from .db import Database, now_iso
from .online_roots import OnlineRoots
from .http import BudgetExceeded, Http, HttpError
from .research import Researcher
from .rdap import AVAILABLE, REGISTERED, UNVERIFIED, RdapChecker, RdapUnavailable, normalize_tld
from .scoring import score_generated, score_word, score_numbered
from .wiktionary import (SourceError, WiktionarySource, normalize_title, page_kind, parse_english_entry,
                         recent_evidence)

LEMMAS = 'incategory:"English lemmas"'
STRATEGIES = ["concept", "prefix", "topic"]
EMERGING_STRATEGIES = ["emerging_cat", "emerging_search"]
# Wiktionary categories that may list recent coinages. Unverified: missing ones just return nothing, and a
# word is only ever called "emerging" after its own entry shows evidence (see wiktionary.recent_evidence).
EMERGING_CATEGORIES = ["Category:English neologisms", "Category:English internet slang"]


class WiktionaryRateLimited(Exception):
    """Wiktionary answered HTTP 429 and the polite waits/retries did not clear it. Temporary, not 'no words'."""

    def __init__(self, err: HttpError):
        super().__init__(str(err))
        self.err = err


@dataclass
class _State:                                   # loop bookkeeping shared by all kinds in one run
    t0: float
    rounds: int = 0
    iters: int = 0
    fails: int = 0


@dataclass(frozen=True)
class Task:
    strategy: str
    source: str
    query: str
    offset: str


@dataclass
class RunResult:
    run_id: int
    rows: list[dict]
    stop_reason: str
    errors: list[str] = field(default_factory=list)
    counters: dict = field(default_factory=dict)


class Planner:
    """Yields discovery tasks that were never executed before (the DB is the memory), rotating
    between strategies and, inside a strategy, between semantic categories / random prefixes.
    With a topic, that topic's seeds are queried first (the general queries still follow: no niche lock-in).
    kind="emerging" plans queries aimed at recently coined words instead."""

    def __init__(self, cfg, db: Database, rng: random.Random, kind: str = "dictionary", topic: str = "any"):
        self.cfg, self.db, self.rng = cfg, db, rng
        self.kind, self.topic = kind, names.topic_key(topic)
        self.strategies = EMERGING_STRATEGIES if kind == "emerging" else STRATEGIES
        self.deferred: set[Task] = set()          # failed this run: don't hammer them again
        self._queues = {s: self._build(s) for s in self.strategies}
        self._turn = rng.randrange(len(self.strategies))

    def _topic_tasks(self) -> list[Task]:
        seeds = lexicon.TOPICS[self.topic]["seeds"]
        tasks = []
        for page in range(self.cfg.pages_per_query):
            terms = list(seeds)
            self.rng.shuffle(terms)
            tasks += [Task("concept", "wiktionary", f"{LEMMAS} {t}", str(page * 50)) for t in terms]
        return tasks

    def _build(self, strategy: str) -> list[Task]:
        rng, cfg = self.rng, self.cfg
        if strategy == "emerging_cat":
            return [Task("emerging_cat", "wiktionary", c, "*") for c in EMERGING_CATEGORIES]
        if strategy == "emerging_search":
            tasks = [Task("emerging_search", "wiktionary", f"{LEMMAS} neologism", str(p * 50)) for p in range(3)]
            years = list(range(max(1990, cfg.recent_since_year), 2027))
            rng.shuffle(years)
            tasks += [Task("emerging_search", "wiktionary", f'{LEMMAS} "coined in {y}"', "0") for y in years]
            for seed in lexicon.TOPICS[self.topic]["seeds"]:
                tasks.append(Task("emerging_search", "wiktionary", f"{LEMMAS} neologism {seed}", "0"))
            rng.shuffle(tasks)
            return tasks
        if strategy == "concept":
            seeds = {**lexicon.CATEGORIES, **lexicon.DISCOVERY_CATEGORIES}
            per_cat = {c: [(t, p) for p in range(cfg.pages_per_query) for t in terms]
                       for c, terms in seeds.items()}
            for lst in per_cat.values():
                rng.shuffle(lst)
                lst.sort(key=lambda tp: tp[1])        # shallow result pages first, random within a page
            tasks, cats = [], list(per_cat)
            while any(per_cat.values()):              # round-robin over semantic categories
                rng.shuffle(cats)
                for c in cats:
                    if per_cat[c]:
                        term, page = per_cat[c].pop(0)
                        tasks.append(Task("concept", "wiktionary", f"{LEMMAS} {term}", str(page * 50)))
            return (self._topic_tasks() if self.topic != "any" else []) + tasks
        if strategy == "prefix":
            letters = [ch for ch in string.ascii_lowercase if ch not in "kwyj"]
            combos = [(a + b, off) for a in letters for b in letters for off in (0, 50, 100)]
            rng.shuffle(combos)
            return [Task("prefix", "wiktionary", f"{LEMMAS} intitle:{p}*", str(o)) for p, o in combos]
        cats = list(lexicon.TOPIC_CATEGORIES)
        rng.shuffle(cats)
        return [Task("topic", "wiktionary", c, "*") for c in cats]

    def next_task(self) -> Task | None:
        n = len(self.strategies)
        for i in range(n):
            # a chosen topic keeps the fixed order (its seeds first); otherwise strategies rotate as before
            strat = self.strategies[i if self.topic != "any" and self.kind != "emerging"
                                    else (self._turn + i) % n]
            q = self._queues[strat]
            while q:
                task = q.pop(0)
                if task in self.deferred or self.db.query_done(task.source, task.query, task.offset):
                    continue
                self._turn = (self._turn + i + 1) % n
                return task
        return None


class Finder:
    def __init__(self, cfg, db: Database, http: Http | None = None, progress=None):
        numbered.validate(cfg)
        self.cfg, self.db = cfg, db
        self.http = http or Http(cfg, db)
        self.wikt = WiktionarySource(cfg, self.http)
        self.rdap = RdapChecker(cfg, self.http)
        self.progress = progress or (lambda event: None)
        self.errors: list[str] = []
        self.notes: list[str] = []
        self.rng = random.Random(cfg.seed)
        self.kinds = ["numeric"] if cfg.number_mode == "numeric" else names.parse_kinds(cfg.kinds)
        self.topic = names.topic_key(cfg.topic)
        self.prefs = names.Preferences()
        self.c = {"words_verified": 0, "rdap_checks": 0, "tasks": 0, "titles_seen": 0, "words_rejected": 0}
        self.last_verify_complete = True
        self._wikt_blocked = threading.Event()        # set once Wiktionary has been paused for this run
        self._gen_rejected: set[str] = set()          # generated names that turned out to be real words
        self._ui_thread = None                        # the thread running run(); only it may update the UI
        self.http.on_rate_limit = self._on_rate_limit
        self._digit_streams = {}
        self._digit_bases = {}
        self._digit_scan_pending = False
        self._online_roots = None
        self._online_digit_streams = {}

    # ------------------------------------------------------------------ helpers
    def _emit(self, **ev):
        self.progress(ev)

    def _err(self, msg: str):
        if msg not in self.errors:
            self.errors.append(msg)
        self._emit(type="error", msg=msg)

    def _on_rate_limit(self, host: str, secs: float):
        is_online = host == urlparse(self.cfg.datamuse_api).netloc and host != urlparse(self.cfg.wiktionary_api).netloc
        if is_online:
            self.c['online_word_429'] = self.c.get('online_word_429', 0) + 1
        source = 'Online word source' if is_online else 'Wiktionary'
        if threading.current_thread() is self._ui_thread:     # worker threads just wait; totals are reported at the end
            self._emit(type="status",
                       msg=f"{source} asked us to slow down (HTTP 429): waiting {secs:.0f} s, then retrying...")

    @staticmethod
    def _is_rate_limit(e) -> bool:
        return isinstance(e, HttpError) and e.kind == "rate_limited"

    def _rate_limit_message(self, e: HttpError) -> str:
        asked = (f" It asked for a pause of about {e.retry_after:.0f} s." if e.retry_after is not None else "")
        wait = e.retry_after if e.retry_after is not None else self.cfg.wiktionary_429_default_wait
        return ("Wiktionary is temporarily rate limiting requests (HTTP 429)." + asked +
                " This is a temporary pause, not 'no words found'. Words, domains and progress already saved "
                f"are kept; wait at least {wait:.0f} s before starting another search. The incomplete query "
                "will be retried then.")

    # ------------------------------------------------------------------ discovery
    def _discover(self, task: Task, sink: list) -> tuple[list[str], bool]:
        """Returns (titles, complete). Category pages read before a failure stay in `sink`."""
        if task.strategy in ("topic", "emerging_cat"):
            return self.wikt.category_members(task.query, sink=sink), True
        return self.wikt.search(task.query, int(task.offset)), True

    def _verify(self, titles: list[str], via: str = "", want_traits: bool = False) -> int:
        """Look titles up in the dictionary; store verdicts. Returns the number newly verified.
        Sets self.last_verify_complete (False if any batch failed). Raises WiktionaryRateLimited AFTER saving
        everything that did succeed; a rate limit is never recorded as a rejection of the word."""
        mapping: dict[str, str] = {}
        for t in titles:
            w = normalize_title(t)
            if w and self.cfg.min_len <= len(w) <= self.cfg.max_len:
                mapping.setdefault(w, t)
        known = self.db.known_words(mapping)
        fresh = [w for w in mapping if w not in known]
        trait_only: list[str] = []
        if want_traits:                               # known verified words never inspected for recency
            vknown = self.db.known_words([w for w in mapping if w in known], status="verified")
            checked = self.db.traits_checked(vknown)
            trait_only = [w for w in vknown if w not in checked]
        self.c["titles_seen"] += len(mapping)
        if via and mapping:                           # provenance: normalised words, duplicates ignored by the DB
            self.db.save_word_sources(list(mapping), self.wikt.name, via)
        self.last_verify_complete = True
        todo = fresh + trait_only
        if not todo:
            return 0
        trait_set = set(trait_only)
        batches = [todo[i:i + 20] for i in range(0, len(todo), 20)]
        blocked = threading.Event()                   # stops sibling batches once one hit a rate limit

        def fetch(batch):
            if blocked.is_set():
                return batch, None, None
            try:
                return batch, self.wikt.fetch_wikitext([mapping[w] for w in batch]), None
            except (HttpError, SourceError) as e:
                if self._is_rate_limit(e):
                    blocked.set()
                return batch, None, e

        verified, rate_err = 0, None
        # Wiktionary is serialized and rate-limited; a single worker also prevents
        # already-queued batches from sending more requests after a 429.
        with ThreadPoolExecutor(max_workers=1) as ex:
            for batch, texts, err in ex.map(fetch, batches):
                if texts is None:
                    self.last_verify_complete = False
                    if err is not None and self._is_rate_limit(err):
                        rate_err = rate_err or err
                    elif err is not None:
                        self._err(f"dictionary lookup failed: {err}")
                    continue                          # batch left unrecorded: it is looked up again later
                for w in batch:
                    url = self.wikt.page_url(mapping[w])
                    text = texts.get(mapping[w])
                    if w in trait_set:
                        self.db.save_trait(w, recent_evidence(text, self.cfg.recent_since_year), url)
                        continue
                    entry, reason = parse_english_entry(w, text)
                    if entry is None:
                        self.db.save_word(w, "rejected", reason=reason)
                        self.c["words_rejected"] += 1
                        continue
                    sc = score_word(w, entry.definition, entry.labels)
                    self.db.save_word(w, "verified", pos=entry.pos, definition=entry.definition,
                                      labels=",".join(entry.labels), source_name=self.wikt.name,
                                      source_url=url, score=sc.total)
                    self.db.save_trait(w, recent_evidence(text, self.cfg.recent_since_year), url)
                    verified += 1
        self.c["words_verified"] += verified
        if rate_err is not None:
            raise WiktionaryRateLimited(rate_err)
        return verified

    # ------------------------------------------------------------------ availability
    def _pool(self, kind: str = "dictionary", need: int | None = None) -> list[dict]:
        if self.cfg.number_mode == "mixed":
            return self._numbered_pool(kind, need)
        cfg = self.cfg
        adaptive = self.topic != "any" or self.prefs.active
        limit = 1000 if adaptive else 200             # ordering aids need a wider candidate window
        recent = kind == "emerging"
        pool = self.db.pending_words(cfg.min_score, cfg.tld, limit=limit, min_len=cfg.min_len,
                                     max_len=cfg.max_len, recent_only=recent,
                                     min_word_frequency=0.0 if recent else cfg.min_word_frequency) \
            + self.db.recheckable_words(cfg.min_score, cfg.tld, cfg.retry_unverified_after_hours,
                                        cfg.recheck_registered_after_days, limit=limit, min_len=cfg.min_len,
                                        max_len=cfg.max_len, recent_only=recent,
                                     min_word_frequency=0.0 if recent else cfg.min_word_frequency)
        shown = self.db.displayed_domains()
        pool = [w for w in pool if f"{w['word']}.{cfg.tld}" not in shown]
        traits = self.db.get_traits([w["word"] for w in pool]) if recent else {}
        for w in pool:
            w["_kind"] = kind
            w["_tb"] = names.topic_bonus(w["definition"] or "", self.topic)
            w["_pb"], w["_pnote"] = names.preference_fit(self.prefs, w["word"], kind, w["definition"] or "")
            w["_rank"] = w["score"] + w["_tb"] + w["_pb"]     # == score when no topic/preferences (original order)
            t = traits.get(w["word"])
            if t and t.get("recent_kind"):
                w["_evidence"], w["_evidence_url"] = t["evidence"], t["source_url"]
        pool.sort(key=lambda w: (-w["_rank"], w["word"]))
        return pool

    def _check_and_show(self, pool: list[dict], run_id: int, need: int, kind: str = "dictionary") -> int:
        """Genuinely RDAP-check the best candidates; persist and return how many were newly displayed."""
        cfg, shown_now = self.cfg, 0
        chunk = pool[:max(cfg.workers, min(need + cfg.workers, cfg.workers * 3))]
        domains = [f"{w['word']}.{cfg.tld}" for w in chunk]
        with ThreadPoolExecutor(max_workers=cfg.workers) as ex:
            results = list(ex.map(self.rdap.check, domains))
        for w, res in zip(chunk, results):
            self.c["rdap_checks"] += 1
            if res.state in (REGISTERED, UNVERIFIED):
                self.db.save_candidate(res.domain, w["word"], res.state, res.http_status, res.detail)
                if res.state == UNVERIFIED:
                    self._err(f"{res.domain}: could not be verified ({res.detail}); excluded")
                continue
            if shown_now >= need:
                continue          # checked but not needed now: left pending, will be re-checked genuinely later
            labels = [x for x in (w["labels"] or "").split(",") if x]
            sc = w.get("_scores") or score_word(w["word"], w["definition"], labels)
            row = {
                "domain": res.domain, "word": w["word"], "pos": w["pos"], "definition": w["definition"],
                "source_url": w["source_url"],
                "score": sc.total, "s_linguistic": sc.linguistic, "s_brevity": sc.brevity,
                "s_memorability": sc.memorability, "s_brandability": sc.brandability,
                "s_spelling": sc.spelling, "rdap_url": res.url, "rdap_http_status": res.http_status,
                "checked_at": res.checked_at, "displayed_at": now_iso(), "run_id": run_id,
            }
            if self.db.insert_displayed(row):          # the UNIQUE constraints are the final arbiter
                self.db.save_candidate(res.domain, w["word"], AVAILABLE, res.http_status, res.detail)
                self.db.save_meta(res.domain, w.get("_kind", kind), self.topic, w.get("_origin"), w.get("_evidence"),
                                  w.get("_evidence_url"), w.get("_tb", 0.0), w.get("_pb", 0.0), w.get("_pnote"))
                shown_now += 1
                self._emit(type="found", domain=res.domain, score=sc.total)
        return shown_now

    # ------------------------------------------------------------------ numeric and numbered dictionary names
    def _numbered_pool(self, kind: str, need: int | None = None) -> list[dict]:
        cfg = self.cfg
        capacity = max(cfg.workers, min((need or cfg.target) + cfg.workers, cfg.workers * 3))
        streams = self._digit_streams.setdefault(kind, deque())
        known = self._digit_bases.setdefault(kind, set())
        if kind == "numeric":
            if "numeric" not in known:
                streams.append((None, numbered.digit_strings(self.rng, cfg.digit_count, cfg.allow_leading_zeros)))
                known.add("numeric")
        else:
            for word in self.db.number_base_words(cfg.min_len, cfg.max_len, kind == "emerging",
                                                  0.0 if kind == "emerging" else cfg.min_word_frequency):
                if word["word"] not in known:
                    streams.append((word, numbered.variants(word["word"], self.rng, cfg.digit_count,
                                                            cfg.number_position, cfg.allow_leading_zeros)))
                    known.add(word["word"])
        shown, out, now = self.db.displayed_domains(), [], time.time()
        # Bound CPU/SQLite work as well as HTTP work; resume the streams next iteration.
        for _ in range(600):
            if not streams or len(out) >= capacity:
                break
            base, stream = streams.popleft()
            try:
                name = next(stream)
            except StopIteration:
                continue
            streams.append((base, stream))
            domain = f"{name}.{cfg.tld}"
            state = self.db.candidate_states([domain]).get(domain)
            if domain in shown:
                continue
            if state:
                age = now - state[1]
                retry = ((state[0] == UNVERIFIED and age >= cfg.retry_unverified_after_hours * 3600)
                         or (state[0] == REGISTERED and age >= cfg.recheck_registered_after_days * 86400))
                if not retry:
                    continue
            sc = score_numbered(name)
            if sc.total < cfg.min_score:
                continue
            result_kind = "numeric" if base is None else "alphanumeric"
            origin = (f"Numbers-only name with exactly {cfg.digit_count} digits."
                      if base is None else
                      f"Constructed from '{base['word']}' + {cfg.digit_count} digits. "
                      f"Base {kind} word: {base['definition']}. The full name is not a dictionary word.")
            gloss = (base["definition"] or "") if base else ""
            tb = names.topic_bonus(gloss, self.topic) if base else 0.0
            pb, pn = names.preference_fit(self.prefs, name, result_kind, gloss)
            out.append({"word": name, "pos": "numeric name" if base is None else "alphanumeric name",
                        "definition": origin, "source_url": base["source_url"] if base else None,
                        "labels": "", "score": sc.total, "_scores": sc, "_kind": result_kind,
                        "_origin": origin, "_tb": tb, "_pb": pb, "_pnote": pn,
                        "_rank": sc.total + tb + pb})
        self._digit_scan_pending = bool(streams)
        out.sort(key=lambda w: (-w["_rank"], w["word"]))
        return out

    def _fill_numbers(self, need: int, run_id: int, st: _State) -> tuple[int, str]:
        found = 0
        while found < need:
            st.iters += 1
            lim = self._limit(st)
            if lim:
                return found, lim
            pool = self._numbered_pool("numeric", need - found)
            if pool:
                self._emit(type="status", found=found, msg="Checking numbers-only domains via RDAP...")
                found += self._check_and_show(pool, run_id, need - found, "numeric")
            elif not self._digit_scan_pending:
                return found, "search_space_exhausted"
        return found, "target_reached"

    # ------------------------------------------------------------------ online English roots / word pairs
    def _online_source(self):
        if self._online_roots is None:
            self._online_roots = OnlineRoots(self.cfg, self.db, self.http, self.rng)
        return self._online_roots

    def _online_pool(self):
        cfg, out, seen = self.cfg, [], set()
        pairs = self._online_source().pairs()
        shown = self.db.displayed_domains()
        now = time.time()

        def eligible(name):
            domain = f'{name}.{cfg.tld}'
            if domain in shown:
                return False
            state = self.db.candidate_states([domain]).get(domain)
            if not state:
                return True
            age = now - state[1]
            return ((state[0] == UNVERIFIED and age >= cfg.retry_unverified_after_hours * 3600)
                    or (state[0] == REGISTERED and age >= cfg.recheck_registered_after_days * 86400))

        for pair in pairs:
            base = pair['word']
            if base in seen:
                continue
            seen.add(base)
            name = base
            if cfg.number_mode == 'mixed':
                state = self._online_digit_streams.setdefault(base, {
                    'stream': numbered.variants(base, self.rng, cfg.digit_count,
                                                 cfg.number_position, cfg.allow_leading_zeros),
                    'pending': None, 'done': False})
                name = None
                for _ in range(50):
                    if state['done']:
                        break
                    if state['pending'] is None:
                        state['pending'] = next(state['stream'], None)
                        state['done'] = state['pending'] is None
                    if state['done']:
                        break
                    if eligible(state['pending']):
                        name = state['pending']
                        break
                    state['pending'] = None
                if name is None:
                    continue
            elif not eligible(name):
                continue
            kind = 'alphanumeric' if cfg.number_mode == 'mixed' else 'compound'
            sc = score_numbered(name) if cfg.number_mode == 'mixed' else score_generated(name, kind, pair['gloss'])
            if sc.total < cfg.min_score:
                continue
            origin = pair['origin']
            if cfg.number_mode == 'mixed':
                origin = f"{name}: {base} + {cfg.digit_count} digits. " + origin
            tb = names.topic_bonus(pair['gloss'], self.topic)
            pb, pn = names.preference_fit(self.prefs, name, kind, pair['gloss'])
            out.append({'word': name, 'pos': 'online word combination' if kind == 'compound' else 'alphanumeric name',
                        'definition': origin, 'source_url': pair['source_url'], 'labels': '', 'score': sc.total,
                        '_scores': sc, '_kind': kind, '_origin': origin, '_evidence': pair['evidence'],
                        '_evidence_url': pair['source_url'], '_tb': tb, '_pb': pb, '_pnote': pn,
                        '_rank': sc.total + tb + pb})
        out.sort(key=lambda w: (-w['_rank'], w['word']))
        return out

    def _fill_online_roots(self, need, run_id, st):
        found = 0
        while found < need:
            st.iters += 1
            limit = self._limit(st)
            if limit:
                return found, limit
            pool = self._online_pool()
            if pool:
                self._emit(type='status', found=found, msg=f'Checking {len(pool)} online word combinations via RDAP...')
                found += self._check_and_show(pool, run_id, need - found, 'compound')
                continue
            st.rounds += 1
            self._emit(type='status', found=found, msg='Expanding roots and dictionary word pairs from Datamuse...')
            try:
                if not self._online_source().step():
                    return found, 'search_space_exhausted'
                self.c['online_word_queries'] = self.c.get('online_word_queries', 0) + 1
                self._emit(type='status', found=found, msg=self._online_source().last_job)
            except (SourceError, HttpError) as error:
                self._err(f'Online root/word source unavailable: {error}. Saved results are kept; no fixed-list fallback.')
                return found, 'online_source_rate_limited' if self._is_rate_limit(error) else 'source_failure'
        return found, 'target_reached'

    # ------------------------------------------------------------------ invented names
    def _generated_pool(self, kind: str) -> list[dict]:
        cfg = self.cfg
        if kind == "roots":
            return self._online_pool()
        gen = names.generate_invented
        out: list[dict] = []
        shown = self.db.displayed_domains()
        for _ in range(4):
            ideas = [i for i in gen(self.rng, self.topic, cfg.min_len, cfg.max_len, 10000 if kind == "roots" else 150)
                     if i.name not in self._gen_rejected]
            if cfg.number_mode == "mixed":
                for idea in ideas:
                    base_name = idea.name
                    position = self.rng.choice(("prefix", "suffix")) if cfg.number_position == "either" else cfg.number_position
                    idea.name = next(numbered.variants(base_name, self.rng, cfg.digit_count,
                                                       position, cfg.allow_leading_zeros))
                    idea.origin = f"Constructed from '{base_name}' + {cfg.digit_count} digits. " + idea.origin
            domains = [f"{i.name}.{cfg.tld}" for i in ideas]
            states = self.db.candidate_states(domains)
            real = self.db.known_words([i.name for i in ideas]) if kind == "invented" else set()     # strings already seen as dictionary pages
            now = time.time()
            for i in ideas:
                dom = f"{i.name}.{cfg.tld}"
                st = states.get(dom)
                if dom in shown or (kind == "invented" and i.name in real):
                    continue
                if st and not (st[0] == "unverified" and now - st[1] > cfg.retry_unverified_after_hours * 3600):
                    continue
                if any(o["word"] == i.name for o in out):
                    continue
                sc = score_numbered(i.name) if cfg.number_mode == "mixed" else score_generated(i.name, i.kind, i.gloss)
                if sc.total < cfg.min_score:
                    continue
                tb = names.topic_bonus(i.gloss, self.topic) if i.gloss else 0.0
                pb, pn = names.preference_fit(self.prefs, i.name, i.kind, i.gloss)
                out.append({"word": i.name, "pos": "alphanumeric name" if cfg.number_mode == "mixed" else ("invented name" if kind == "invented" else "word combination"),
                            "definition": i.origin, "source_url": None, "labels": "", "score": sc.total,
                            "_scores": sc, "_kind": "alphanumeric" if cfg.number_mode == "mixed" else i.kind, "_origin": i.origin, "_tb": tb, "_pb": pb,
                            "_pnote": pn, "_rank": sc.total + tb + pb})
            if len(out) >= 40:
                break
        out.sort(key=lambda w: (-w["_rank"], w["word"]))
        return out

    def _screen_generated(self, names_: list[str]) -> dict[str, str]:
        """Optional honesty check: does Wiktionary already have a page for this string? Never raises, never
        stops the run: if Wiktionary is rate limited the names are simply labelled as unchecked."""
        out = {n: "unknown" for n in names_}
        if self._wikt_blocked.is_set() or not names_:
            return out
        try:
            texts = self.wikt.fetch_wikitext(names_[:20])
        except HttpError as e:
            if self._is_rate_limit(e):
                self._wikt_blocked.set()
                self._err(self._rate_limit_message(e) + " Generated names were not checked against Wiktionary.")
            return out
        except SourceError:
            return out
        return {n: page_kind(texts.get(n)) for n in names_}

    def _fill_generated(self, kind: str, need: int, run_id: int, st: _State) -> tuple[int, str]:
        cfg, found = self.cfg, 0
        while found < need:
            st.iters += 1
            lim = self._limit(st)
            if lim:
                return found, lim
            pool = self._generated_pool(kind)
            if not pool:
                return found, "search_space_exhausted"
            chunk = pool[:max(cfg.workers, min(need - found + cfg.workers, cfg.workers * 3))]
            self._emit(type="status", found=found, msg=f"Checking {len(chunk)} {kind} names ...")
            if cfg.number_mode == "mixed":
                found += self._check_and_show(chunk, run_id, need - found, "alphanumeric")
                continue
            if kind == "roots":
                # A meaningful compound may also be a real word. It is still a
                # combination, so no invented-name rejection is appropriate.
                found += self._check_and_show(chunk, run_id, need - found, "compound")
                continue
            verdicts = self._screen_generated([w["word"] for w in chunk])
            keep = []
            for w in chunk:
                v = verdicts.get(w["word"], "unknown")
                if v == "english" or (kind == "invented" and v == "other"):
                    self._gen_rejected.add(w["word"])         # a real word after all: not offered as invented
                    self.c["generated_skipped_real_words"] = self.c.get("generated_skipped_real_words", 0) + 1
                    continue
                if v == "unknown":
                    w["definition"] += " (Not checked against Wiktionary at this time.)"
                    w["_origin"] = w["definition"]
                keep.append(w)
            if keep:
                found += self._check_and_show(keep, run_id, need - found, kind)
        return found, "target_reached"

    # ------------------------------------------------------------------ dictionary / emerging words
    def _limit(self, st: _State) -> str | None:
        cfg = self.cfg
        if time.monotonic() - st.t0 > cfg.max_seconds:
            return "time_limit"
        if st.rounds >= cfg.max_rounds or st.iters > cfg.max_rounds * 6:
            return "round_limit"
        return None

    def _fill_words(self, kind: str, need: int, run_id: int, planner: Planner, st: _State) -> tuple[int, str]:
        cfg, db, found = self.cfg, self.db, 0
        while found < need:
            st.iters += 1
            lim = self._limit(st)
            if lim:
                return found, lim
            pool = self._pool(kind, need - found)
            if pool:
                self._emit(type="status", found=found, msg=f"Checking {len(pool)} verified words via RDAP...")
                found += self._check_and_show(pool, run_id, need - found, kind)
                continue
            if cfg.number_mode == "mixed" and self._digit_scan_pending:
                continue
            if self._wikt_blocked.is_set():          # saved words were used above; discovery is paused
                return found, "wiktionary_rate_limited"
            task = planner.next_task()
            if task is None:
                return found, "search_space_exhausted"
            st.rounds += 1
            self.c["tasks"] += 1
            self._emit(type="status", found=found, round=st.rounds,
                       msg=f"Discovering ({task.strategy}): {task.query} @ {task.offset}")
            sink: list[str] = []
            try:
                titles, complete = self._discover(task, sink)
            except (HttpError, SourceError) as e:
                planner.deferred.add(task)            # not marked done: it is read again in a later run
                if sink and not self._is_rate_limit(e):
                    # Keep results from completed category pages when a later page
                    # fails for a non-rate-limit reason. On HTTP 429, make no new
                    # Wiktionary request; this unfinished task remains open for a later run.
                    try:
                        self._verify(sink, via=f"{task.strategy}:{task.query}@{task.offset}",
                                     want_traits=(kind == "emerging"))
                    except WiktionaryRateLimited as partial_err:
                        e = partial_err.err
                if self._is_rate_limit(e):
                    self._err(self._rate_limit_message(e))
                    # The HTTP client has already made its polite retries. Once
                    # it still receives 429, send no further Wiktionary requests
                    # in this run, regardless of the Retry-After duration.
                    self._wikt_blocked.set()
                    return found, "wiktionary_rate_limited"
                st.fails += 1
                self._err(f"discovery failed ({task.strategy}): {e}")
                if st.fails >= cfg.max_consecutive_source_failures:
                    return found, "source_failure"
                continue
            st.fails = 0
            if not titles:
                self._emit(type="status", found=found, msg=f"No entries for {task.query} (empty/unknown)")
            try:
                self._verify(titles, via=f"{task.strategy}:{task.query}@{task.offset}",
                             want_traits=(kind == "emerging"))
            except WiktionaryRateLimited as e:
                planner.deferred.add(task)            # unverified titles are found again next time
                self._err(self._rate_limit_message(e.err))
                self._wikt_blocked.set()
                return found, "wiktionary_rate_limited"
            if complete and self.last_verify_complete:
                db.mark_query(task.source, task.strategy, task.query, task.offset, len(titles))
            else:
                planner.deferred.add(task)            # something failed: leave it open for the next run
        return found, "target_reached"

    # ------------------------------------------------------------------ market-signal screening
    def _research(self, run_id: int):
        """Optional, best-effort screening of this run's words. Failures only mean 'unknown'; they never
        change which domains are shown, the scores, or the run's stop reason."""
        if not self.cfg.research_enabled:
            return
        try:
            words = [r["word"] for r in self.db.displayed(run_id) if r.get("name_kind") != "numeric"]
            if not words:
                return
            self._emit(type="status", found=len(words), msg="Screening market signals (Wikipedia, GitHub)...")
            res = Researcher(self.cfg, self.db)
            got = res.research_words(words)
            self.c["research_words"] = len(got)
            self.c["research_requests"] = res.http.requests_made
            unknown = [w for w, s in got.items() if s.priority == "unknown"]
            if unknown and len(unknown) == len(got) and any(s.status != "ok" for s in got.values()):
                self._err("market-signal research unavailable or rate-limited; priorities marked unknown")
        except Exception as e:                      # noqa: BLE001 - screening must never break a run
            self._err(f"market-signal research skipped: {e}")

    # ------------------------------------------------------------------ main loop
    def _quotas(self) -> dict[str, int]:
        n, target = len(self.kinds), self.cfg.target
        return {k: target // n + (1 if i < target % n else 0) for i, k in enumerate(self.kinds)}

    def run(self) -> RunResult:
        cfg, db = self.cfg, self.db
        try:
            cfg.tld = normalize_tld(cfg.tld)
        except RdapUnavailable as e:                 # invalid TLD: record the run, accept nothing
            run_id = db.start_run(cfg.target, str(cfg.tld))
            self._err(str(e))
            db.finish_run(run_id, found=0, stop_reason="rdap_unavailable", notes=str(e))
            self._emit(type="done", found=0, msg="rdap_unavailable")
            return RunResult(run_id, [], "rdap_unavailable", list(self.errors), dict(self.c))
        run_id = db.start_run(cfg.target, cfg.tld)
        self._ui_thread = threading.current_thread()
        st = _State(t0=time.monotonic())
        planners: dict[str, Planner] = {}
        results: dict[str, str] = {}
        found = 0
        if cfg.use_preferences:
            self.prefs = names.build_preferences(db)
            self.notes.append(self.prefs.summary())
        try:
            if cfg.rdap_preflight:
                self._emit(type="status", msg=f"Testing the .{cfg.tld} RDAP service...", found=0)
                base = self.rdap.preflight()
                self._emit(type="status", msg=f"RDAP service OK: {base}", found=0)
            quotas = self._quotas()
            for pass_no in (1, 2):
                if found >= cfg.target:
                    break
                if pass_no == 1:
                    todo = [(k, q) for k, q in quotas.items() if q > 0]
                else:                                # leftover quota goes to kinds that met their own share
                    todo = [(k, cfg.target - found) for k in self.kinds if results.get(k) == "target_reached"]
                for kind, need in todo:
                    need = min(need, cfg.target - found)
                    if need <= 0:
                        break
                    if kind == "numeric":
                        got, stop = self._fill_numbers(need, run_id, st)
                    elif kind == "roots":
                        got, stop = self._fill_online_roots(need, run_id, st)
                    elif kind == "invented":
                        got, stop = self._fill_generated(kind, need, run_id, st)
                    else:
                        planner = planners.setdefault(kind, Planner(cfg, db, self.rng, kind, self.topic))
                        got, stop = self._fill_words(kind, need, run_id, planner, st)
                    found += got
                    results[kind] = stop
                    if stop in ("time_limit", "round_limit"):
                        break
                if any(results.get(k) in ("time_limit", "round_limit") for k in self.kinds):
                    break
            if found >= cfg.target:
                stop = "target_reached"
            else:
                stops = [results.get(k, "search_space_exhausted") for k in self.kinds]
                order = ["time_limit", "round_limit", "wiktionary_rate_limited", "source_failure",
                         "online_source_rate_limited", "search_space_exhausted"]
                stop = next((o for o in order if o in stops), "search_space_exhausted")
        except RdapUnavailable as e:
            stop = "rdap_unavailable"
            self._err(str(e))
        except BudgetExceeded as e:
            stop = "request_budget"
            self._err(str(e))
        except BaseException:                       # interrupted (Ctrl-C, Streamlit "Stop"): keep records honest
            db.finish_run(run_id, found=len(db.displayed(run_id)), stop_reason="interrupted",
                          http_requests=self.http.requests_made, notes="\n".join(self.errors[:30]))
            raise
        self.c["http_requests"] = self.http.requests_made
        self.c["wiktionary_429"] = self.http.rate_limit_events - self.c.get('online_word_429', 0)
        self.c["rate_limit_wait_s"] = round(self.http.rate_limit_wait, 1)
        try:
            self._research(run_id)
        except BaseException:                       # interrupted while researching: keep the run record honest
            db.finish_run(run_id, found=len(db.displayed(run_id)), stop_reason="interrupted",
                          http_requests=self.http.requests_made, notes="\n".join(self.errors[:30]))
            raise
        rows = db.displayed(run_id)
        by_kind: dict[str, int] = {}
        for r in rows:
            k = r.get("name_kind") or "dictionary"
            by_kind[k] = by_kind.get(k, 0) + 1
        self.c["found_by_kind"] = by_kind
        if "dictionary" in self.kinds and cfg.min_word_frequency > 0:
            self.notes.append("Dictionary results use the selected familiarity filter, including cached words. "
                              "The filter is never relaxed to fill the target. Choose broader vocabulary to include rare terms.")
        if "roots" in self.kinds and results.get("roots") == "search_space_exhausted":
            self.notes.append("No more source-backed combinations are available for these settings. "
                              "Try other roots, a wider length range, or another topic. No fixed-list fallback is used.")
        if "roots" in self.kinds:
            self.notes.append("Online English base words and dictionary definitions: Datamuse (WordNet/Wiktionary). "
                              "Pairs require adjective/noun usage or a frequent word sequence. Usage evidence helps, "
                              "but the combined meaning still needs your judgment.")
        if "emerging" in self.kinds and not by_kind.get("emerging"):
            self.notes.append("No recent/emerging words were found: they are listed only when the word's own "
                              "Wiktionary entry shows a 'neologism' label or a dated etymology.")
        self.c["notes"] = list(self.notes)
        db.finish_run(run_id, found=len(rows), words_verified=self.c["words_verified"],
                      rdap_checks=self.c["rdap_checks"], http_requests=self.http.requests_made,
                      stop_reason=stop, notes="\n".join(self.errors[:30]))
        self._emit(type="done", found=len(rows), msg=stop)
        return RunResult(run_id, rows, stop, list(self.errors), dict(self.c))
