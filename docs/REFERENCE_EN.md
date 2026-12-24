# EnglishDomain Finder: Technical Reference

EnglishDomain Finder finds **apparently unregistered domains** built from **authentic English words** (taken from
English Wiktionary) and from generated name ideas. It runs locally with Python, Streamlit and SQLite and needs no
paid services. The default top-level domain is `.si`; `.com` and any other TLD is offered **only if the IANA RDAP
bootstrap file lists a usable RDAP service for it**. Settings use the prefix `EDF_` and the database is
`data/englishdomain.sqlite3`.

For the system design and the reasoning behind it, see [ARCHITEKTUR.md](ARCHITEKTUR.md) (German).

## Contents

1. [Search modes](#search-modes)
2. [Availability checks](#availability-checks)
3. [Scoring and ranking](#scoring-and-ranking)
4. [Optional research aids](#optional-research-aids)
5. [Watchlist, history and export](#watchlist-history-and-export)
6. [Network behaviour and rate limits](#network-behaviour-and-rate-limits)
7. [Data storage and migrations](#data-storage-and-migrations)
8. [Configuration](#configuration)
9. [Installation and usage](#installation-and-usage)
10. [Tests](#tests)
11. [Limitations](#limitations)

## Search modes

The sidebar starts with a **Mode** switch: *Smart hunt* (brief-driven, default when its modules are installed) and
*Classic* (dictionary search with optional advanced settings). `EDF_UI_DEFAULT_MODE=smart` or `classic` forces one.

### Classic mode: dictionary search

Words are English lemmas from Wiktionary (English section only). Rejected and remembered: inflected forms
("plural of ...", "past tense of ..."), proper nouns, multi-word or non-a-z titles, and senses labelled
offensive, vulgar, slur, abbreviation, initialism, misspelling, nonstandard or obsolete.

**Vocabulary filter.** *Familiar words* (default) requires a wordfreq Zipf frequency of at least 3.5 and excludes
entries labelled rare, uncommon, archaic, dated, dialectal or unsuitable. *Broader vocabulary* uses 3.0, and
*All verified words* disables the filter. Frequency is a proxy for familiarity, not a guarantee of meaning or brand
quality. The wordfreq data describes usage through about 2021 and is used offline. Setting:
`EDF_MIN_WORD_FREQUENCY=3.5` or `--min-word-frequency 3.5` (0 = all verified words).

**Name length.** Sidebar minimum and maximum letters (`EDF_MIN_LEN` / `EDF_MAX_LEN`, default 3 to 9); only the part
before the TLD counts. Words verified earlier that fall outside the range are skipped, not deleted. Queries that
were already completed are not repeated.

### Advanced search (optional, off by default)

With *Use advanced search* enabled, one or several **kinds of names** can be chosen. The target number is shared
between the kinds; leftovers go to kinds that already reached their share.

* **Dictionary word:** verified English lemmas, filtered for familiarity.
* **Recent / emerging word:** listed only when the word's own Wiktionary entry shows evidence, either a
  "neologism" label or an etymology that dates its coinage to `EDF_RECENT_SINCE_YEAR` (default 2005) or later. The
  evidence sentence is stored and shown. Without evidence a word is not offered as emerging.
* **Invented name:** pronounceable names from syllable patterns and brand-style endings, some loosely related to a
  topic word. They are labelled "Invented name (not a dictionary word)" and dropped if Wiktionary already has a
  page for them. If Wiktionary cannot be asked, the result card says so.
* **Meaningful word combinations (online roots):** pairs of complete English base words, such as *smart + data*,
  found through the [Datamuse API](https://www.datamuse.com/api/) with definitions from WordNet/Wiktionary data.
  Optional **root words** constrain the pairs; without them the tool explores the online vocabulary. Each result
  shows the meanings, the pairing evidence and a source link. Corpus association helps judge compatibility but does
  not guarantee a good brand. Source outages or rate limits are reported and never replaced by invented results.
  Settings: `EDF_ROOT_WORDS=smart,data` / `--root-words smart,data`, `EDF_ROOT_MIN_FREQUENCY` (default 3.0),
  `EDF_DATAMUSE_API` (for testing).

**Topic** is *any* (default) or, for example, *AI and technology*, *science and mathematics*, *mind and knowledge*,
*business and finance*, *creative and media*, *nature and energy*. For dictionary discovery it is a preference
(its seeds are queried first, ordering bonus of at most +8). For word combinations it guides the online discovery.

**Adapt order to my watchlist.** From three saved names on, the tool learns typical length, ending sound, syllable
count, kind and frequent definition words, and nudges the order by at most +/-8. It only changes which candidates
are checked first.

**Numbers in domains.** *Letters only* (default), *Letters + numbers* (e.g. `logic24.com`, `24logic.com`, with exact
digit count and placement before, after or either) or *Numbers only* (e.g. `1234.com`). Leading zeros are optional
(`007`; off by default). Digits are stored as strings. Allowed are 1 to 63 digits, and in mixed mode letters plus
digits may not exceed 63. Numbered names receive no dictionary credit; their score explanation describes the
numeric style heuristics. Numeric candidates are visited without repeats within a run.

CLI examples: `--number-mode numeric --digit-count 4 --tld com` or
`--number-mode mixed --digit-count 2 --number-position either --allow-leading-zeros`
(environment: `EDF_NUMBER_MODE`, `EDF_DIGIT_COUNT`, `EDF_NUMBER_POSITION`, `EDF_ALLOW_LEADING_ZEROS`).
Kinds and topics on the CLI: `--kinds dictionary,invented --topic ai_tech --use-preferences`.

### Smart hunt

The user describes the wanted names ("short AI names that sound classical"), picks themes, style tags, a length
range, a TLD and a **quality floor**, and starts the hunt.

1. The brief (text, themes, style, length, words to avoid) becomes a `Brief` object shared by all parts.
2. Many *generators* build candidates from real word parts: blends, compounds, Greek/Latin roots, affixes, clipping,
   respelling, pronounceable invented names and dictionary words.
3. The *Brain* chooses the next generator by **measured yield** (good, available names per attempt) using a
   multi-armed bandit. Weak strategies are tried less often but never dropped for good.
4. The *Judge* scores every candidate (pronounceability, spelling, memorability, hidden words, risky substrings)
   and explains the result in plain sentences.
5. Only candidates at or above the quality floor continue. The floor is never lowered automatically.
6. A cheap DNS pre-check removes names that clearly resolve; everything else gets a real RDAP check.
7. A name is shown only if RDAP answers "not found" (apparently unregistered). Names are never shown twice.
8. Like / dislike / star feedback on a result card is stored and can steer later hunts.
9. A hunt stops at the target, on **Stop**, at an optional time limit, when a request budget is used up, or when
   RDAP is unusable for the TLD. "Exhausted" is reported only when nothing is left.
10. **Resume last hunt** starts a new hunt with the previous brief; already shown names are not repeated.

The live dashboard shows the funnel `generated -> judged -> passed the judge -> DNS-checked -> RDAP-checked ->
apparently available -> shown`, the recent decisions of the Brain and a strategy leaderboard (pulls, yield, trend).
The hunt runs in a background thread, so the page stays responsive and **Stop** works at any time.

**Optional AI helper.** A local model (Ollama), an OpenAI-compatible server or Anthropic may suggest themes, word
parts and wording. It never decides availability, never overrides the Judge, and its output is checked like any other
candidate. Without AI the hunt works fully. API keys are read from environment variables or typed into the sidebar,
kept in memory for the session only and never written to disk, database, logs or CSV files. The CLI reads keys only
from `EDF_LLM_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.

If the Smart modules are not installed, the page shows the banner "Demo engine: the Smart modules are not installed"
and runs a clearly labelled demo whose names are never checked against a registry (`EDF_UI_FORCE_DEMO=1` forces
the demo engine for UI tests).

CLI (exit code 0 = target reached, 2 = stopped early, 1 = error):

```bash
python -m englishdomain.cli smart --brief "short classical AI names" --target 20 --tld si --quality 60 --llm none --json
```

More options: `--themes ai_tech,mind_knowledge`, `--style classical,short`, `--min-len`, `--max-len`, `--avoid`,
`--time-limit SECONDS`, `--seed N`, `--llm ollama|openai|anthropic` with `--llm-url` / `--llm-model`, `--quiet`.
The **Diagnostics** expander lists installed optional packages (wordfreq, pyphen, pronouncing, dnspython,
vaderSentiment, nltk), the AI connection test and database table sizes.

## Availability checks

`available` only ever means **apparently unregistered**. HTTP 404 from RDAP is evidence, not a guarantee. The
following are never reported as available:

* a TLD that is missing in the IANA bootstrap file, listed without a URL, an IDN (`xn--`) or invalid;
* a service that fails its self-test (a known registered control name must return 200 and a random unused name
  must return 404). Controls are built in for `.si`, `.com`, `.net` and `.org`; for other TLDs the tool tries
  `nic|google|example|domain|registry.<tld>`. If none is registered, the run stops (`rdap_unavailable`) and accepts
  nothing. Own controls: `EDF_RDAP_CONTROL_REGISTERED=name1.tld,name2.tld`;
* timeouts, HTTP 429 or 5xx after retries, unusual status codes, or a 404 with an unexpected `errorCode`
  (these stay *unverified*).

If the IANA list cannot be downloaded, the selector falls back to the configured TLD (with a warning); the run still
refuses to accept anything it cannot verify. Registries may reserve names that RDAP does not show, so a name must be
confirmed at a registrar and checked for trademark conflicts before it is relied on.

## Scoring and ranking

The score runs from 0 to 100: linguistic 30, brevity 20, memorability 20, brandability 20, spelling 10.

* **Linguistic** = 70 % entry register (dated, rare or informal entries score lower) + 30 % relevance of the
  definition to AI, technology, logic, mathematics, science, knowledge or innovation. Relevance is a bonus, not a filter.
* The other four parts are letter-pattern heuristics.
* Invented names and word combinations have no dictionary evidence for the full name, so their linguistic part is a
  fixed lower credit (35 or 50, before a small relevance bonus).

Every result has a "How this is scored and ranked" panel with each part, its weight, value and points (they add
up to the score) and its basis: *evidence* (Wiktionary labels and definition relevance) or *heuristic* (letter patterns).

**Manual-research order** (an extra sort in the Latest run and History tabs and the `research_rank` CSV column) =
score + market-evidence bonus (high +6, medium +3, low +1) + 2 for evidence-backed recent words + the optional
preference adjustment. It only says what to look at first. It is not a valuation or price estimate.

## Optional research aids

**Market-signal screening.** After a run, the shown words receive a manual-research priority (`high`, `medium`,
`low` or `unknown`), a one-line reason and source links. It is a screening aid, separate from the 0-100 score.

* Sources, without credentials: the Wikipedia search API (number of technology-related article titles containing
  the word; titles and links only) and the GitHub REST API (most-starred repository with exactly that name).
  Unauthenticated GitHub search allows 10 requests per minute, so calls are spaced 6.5 s apart. `EDF_GITHUB_TOKEN`
  is optional and only raises that limit.
* Rules: no evidence from a source that answered means `unknown` (never `low`); `high` needs both sources and strong
  evidence; partial research never reports `high`. Failures, rate limits or an exhausted research budget
  (`EDF_RESEARCH_MAX_REQUESTS`, `EDF_RESEARCH_MAX_SECONDS`) leave `unknown` and do not affect the run.
* Results are cached per word (`EDF_RESEARCH_TTL_DAYS`, default 30; failures are retried after 6 h). Switch off with the
  sidebar checkbox, `EDF_RESEARCH_ENABLED=0` or `--no-research`.
* Existing use of a word can also mean a trademark or brand conflict, not only demand.

**NameBio keyword lookup (manual).** A button under each result (and in History and Watchlist) calls NameBio's free
RetailStats endpoint (`POST https://api.namebio.com/retailstats`, no account or key). It is never called during
discovery and never changes saved results. It shows recorded retail sale counts and price statistics per keyword
position (exact, start, end, middle); these are historical statistics, not a valuation. NameBio documents 4 requests
per minute, which the tool enforces across sessions, sending one request at a time and never retrying a 429.
Successful lookups are cached for 30 days (`EDF_NAMEBIO_CACHE_DAYS`). Attribution: NameBio.com.

## Watchlist, history and export

* **Watchlist:** save a domain from a result card or the History tab; edit a short note and a status (researching,
  purchased, listed, sold) in the Watchlist tab.
* **History:** everything ever shown, sortable by highest score (default), newest or lowest score, with CSV export.
* A domain is never shown twice. The same word may appear once per TLD (`logic.si` and `logic.com`).

## Network behaviour and rate limits

All HTTP requests share one client with a polite interval per host, retries with exponential backoff and jitter, a
request budget and a response cache.

* **Wiktionary:** requests are strictly sequential, about one second apart (`EDF_WIKTIONARY_INTERVAL`). On HTTP 429
  the tool honours `Retry-After` (seconds or date), otherwise it waits at least 5 s
  (`EDF_WIKTIONARY_429_DEFAULT_WAIT`). A `Retry-After` above `EDF_WIKTIONARY_429_MAX_WAIT` (120 s) is not slept
  through: discovery pauses with the stop reason `wiktionary_rate_limited` and a clear message ("temporary, not 'no
  words found'"). A rate limit is never saved as a rejected word or an empty query, and a query counts as done only
  after all its words were looked up. Words, domains and progress already saved are kept, and verified words waiting
  in the database are still checked via RDAP before discovery pauses.
* **RDAP and DNS:** adaptive rate per server (increase after clean answers, halve on 429 or timeouts), circuit breaker
  after 30 consecutive failures, bounded concurrency.
* Optional checks (market research, NameBio, Wiktionary screening of generated names) fail independently and never
  stop domain discovery.

## Data storage and migrations

All data lives in a local SQLite database. Schema changes are **additive**: tables and rows that already exist are
never altered. Before an existing database is migrated, a full consistent copy is written next to it as
`<db>.pre-<version>-<UTC timestamp>.bak` and the row counts of the main tables are compared. If they differ, the
migration is aborted before anything changes. Migrations add, among others, `favorites`, `namebio_cache`,
`namebio_requests`, `displayed_meta`, `word_traits`, `online_roots`, `online_word_pairs`, `online_root_queries` and the
`avail_*` tables of the availability checker; older results are backfilled so that they count as already seen.

## Configuration

Via the sidebar or `EDF_<NAME>` environment variables (see `englishdomain/config.py`), for example `EDF_TLD=com`,
`EDF_MAX_SECONDS=600`, `EDF_MIN_SCORE=45`, `EDF_WORKERS=2`, `EDF_DB_PATH=/path/to.sqlite3`.
Request limits: time limit, HTTP request budget, discovery-round cap, bounded concurrency, polite per-host interval,
retries with backoff.

## Installation and usage

Requirements: Python 3.10 or newer; an internet connection for real Wiktionary, Datamuse and RDAP queries.

Linux / macOS:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # or requirements-minimal.txt
streamlit run app.py --server.port 8502  # http://localhost:8502
python -m englishdomain.cli --target 3 --tld si                       # small live check (--json available)
python -m englishdomain.cli smart --brief "short classical AI names" --target 3   # Smart hunt
```

Windows (PowerShell):

```powershell
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py --server.port 8502
```

After the virtual environment exists, `Start-EnglishDomain.cmd` starts the app and opens the browser.

Optional packages (pyphen, pronouncing, dnspython, vaderSentiment, nltk) each have a tested fallback. For a local AI
helper, install Ollama, run `ollama pull llama3.2` and choose *AI helper -> Ollama (local)* in the sidebar.

## Tests

```bash
python -m unittest discover -s tests       # offline, uses local mock servers
python scripts/bench.py                    # acceptance benchmark against local mock RDAP/DNS (about 15 minutes)
```

The tests start local mock services for Wiktionary, RDAP, DNS and Datamuse and cover normal answers as well as error
cases (HTTP 429, timeouts, unexpected answers), CLI restarts, UI controls, word combinations, minimum score,
vocabulary filtering, caching, numbered names, history and duplicate prevention. The benchmark runs several sessions
with abort and resume, quality and smoke sections against a simulated registry world.

## Limitations

* Tests and benchmark use simulated servers; latency and rate limits of the real services are not reproduced.
* The offline tests do not prove that a particular domain is available today.
* Real dictionary words get high scores but are in practice almost always registered already.
* The end of a result list can contain many similar prefixes; a repetition penalty across all shown names is planned.
* Word frequency, scores and research priorities are aids for manual review, not a valuation or a promise of any kind.
