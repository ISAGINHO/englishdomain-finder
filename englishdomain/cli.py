"""CLI: python -m englishdomain.cli [--target 20] [--tld si] [--json]. Same engine and database as the web app.
Smart hunt: python -m englishdomain.cli smart --brief "short classical AI names" --target 20 --json"""
from __future__ import annotations

import argparse
import json
import sys

from .config import Config
from .db import Database
from .pipeline import Finder
from .numbered import validate


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "smart":                 # new: python -m englishdomain.cli smart --brief "..."
        from .ui.cli_smart import main as smart_main
        return smart_main(argv[1:])
    ap = argparse.ArgumentParser(description="Find new apparently-unregistered domains from English words")
    ap.add_argument("--target", type=int, help="how many new domains to find (default 20)")
    ap.add_argument("--tld", help="TLD to check via RDAP (default si; must be advertised by IANA)")
    ap.add_argument("--json", action="store_true", help="print results as JSON")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-research", action="store_true", help="skip the market-signal screening step")
    ap.add_argument("--kinds", help="advanced search: comma list of dictionary,emerging,invented,roots "
                                    "(roots = meaningful whole-word combinations; default dictionary)")
    ap.add_argument("--topic", help="advanced search topic: any, ai_tech, science_math, mind_knowledge, "
                                    "business_finance, creative_media, nature_energy (default any)")
    ap.add_argument("--use-preferences", action="store_true",
                    help="order candidates using your watchlist (needs 3+ saved names)")
    ap.add_argument("--root-words", help="optional comma-separated English base words; blank discovers online")
    ap.add_argument("--root-min-frequency", type=float, help="familiarity floor for online roots; default 3.0")
    ap.add_argument("--min-word-frequency", type=float, help="dictionary frequency floor; default 3.5, 0 includes rare words")
    ap.add_argument("--number-mode", choices=("letters", "mixed", "numeric"))
    ap.add_argument("--digit-count", type=int, help="exact number of digits before the TLD (1-63)")
    ap.add_argument("--number-position", choices=("suffix", "prefix", "either"))
    ap.add_argument("--allow-leading-zeros", action="store_true")
    args = ap.parse_args(argv)
    cfg = Config.from_env()
    if args.target:
        cfg.target = args.target
    if args.tld:
        cfg.tld = args.tld
    if args.no_research:
        cfg.research_enabled = False
    if args.kinds:
        cfg.kinds = args.kinds
    if args.topic:
        cfg.topic = args.topic
    if args.use_preferences:
        cfg.use_preferences = True
    for field in ("number_mode", "digit_count", "number_position", "min_word_frequency", "root_words", "root_min_frequency"):
        value = getattr(args, field)
        if value is not None:
            setattr(cfg, field, value)
    if args.allow_leading_zeros:
        cfg.allow_leading_zeros = True
    try:
        validate(cfg)
        from .online_roots import parse_roots
        parse_roots(cfg.root_words)
    except ValueError as error:
        ap.error(str(error))
    db = Database(cfg.db_path)

    def progress(ev):
        if not args.quiet and ev.get("type") in ("status", "error"):
            print(f"[{ev['type']}] {ev.get('msg')}", file=sys.stderr)
        elif not args.quiet and ev.get("type") == "found":
            print(f"[found] {ev['domain']} (score {ev['score']})", file=sys.stderr)

    res = Finder(cfg, db, progress=progress).run()
    if args.json:
        print(json.dumps({"run_id": res.run_id, "stop_reason": res.stop_reason, "errors": res.errors,
                          "counters": res.counters, "results": res.rows}, indent=2, default=str))
    else:
        print(f"Run {res.run_id}: {len(res.rows)}/{cfg.target} new domains (stopped: {res.stop_reason})")
        for r in res.rows:
            kind = r.get("name_kind") or "dictionary"
            print(f"{r['score']:5.1f}  {r['domain']:<16} [{r.get('research_priority') or 'unknown':<7}] "
                  f"{('(' + kind + ') ') if kind != 'dictionary' else ''}{r['definition'][:60]}")
        for n in res.counters.get("notes", []):
            print("note:", n, file=sys.stderr)
        for e in res.errors[:10]:
            print("problem:", e, file=sys.stderr)
    return 0 if res.rows or res.stop_reason == "target_reached" else 2


if __name__ == "__main__":
    raise SystemExit(main())
