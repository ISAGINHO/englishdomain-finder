"""`python -m englishdomain.cli smart ...`: the Smart hunt from the terminal.
Exit codes: 0 target reached, 2 stopped early, 1 error. API keys come from environment variables only."""
from __future__ import annotations

import argparse
import json
import random
import sys

from ..config import Config
from ..db import Database
from . import llm_clients
from .engine_factory import DEMO_BANNER, build_engine, is_demo
from .helpers import FUNNEL_STAGES, STYLES, build_brief, normalize_row, redact, split_words
from .settings import UiSettings


class _Parser(argparse.ArgumentParser):
    def error(self, message):                      # bad arguments are an error (1), not argparse's default 2
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(1)


def parser() -> argparse.ArgumentParser:
    ap = _Parser(prog="englishdomain.cli smart", description="Smart hunt: brief-driven name generation, judging and "
                 "live availability checks. AI is optional.")
    ap.add_argument("--brief", default="", help='what you want, e.g. "short classical AI names"')
    ap.add_argument("--target", type=int, default=20)
    ap.add_argument("--tld", default=None)
    ap.add_argument("--quality", type=float, default=60.0, help="quality floor 0-100 (never lowered automatically)")
    ap.add_argument("--llm", choices=llm_clients.PROVIDERS, default="none",
                    help="optional AI helper; keys only from EDF_LLM_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY")
    ap.add_argument("--llm-url", default="")
    ap.add_argument("--llm-model", default="")
    ap.add_argument("--themes", default="", help="comma list, e.g. ai_tech,mind_knowledge")
    ap.add_argument("--style", default="", help="comma list of: " + ",".join(STYLES))
    ap.add_argument("--min-len", type=int, default=4)
    ap.add_argument("--max-len", type=int, default=9)
    ap.add_argument("--avoid", default="", help="comma list of words to avoid")
    ap.add_argument("--duo-roots", default="", help="comma list of root words: names = root + a real word (duo mode)")
    ap.add_argument("--time-limit", type=float, default=None, help="seconds (default: none)")
    ap.add_argument("--seed", type=int, default=0, help="0 = random")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--quiet", action="store_true")
    return ap


def main(argv=None, build=build_engine) -> int:
    args = parser().parse_args(argv)
    if args.target < 1 or args.min_len > args.max_len or not 0 <= args.quality <= 100:
        print("error: need target >= 1, min-len <= max-len and quality between 0 and 100", file=sys.stderr)
        return 1
    cfg = Config.from_env()
    cfg.target = args.target
    if args.tld:
        cfg.tld = args.tld.lower().lstrip(".")
    cfg.seed = args.seed or random.SystemRandom().randrange(1, 2**31)
    cfg.smart_time_limit = args.time_limit
    cfg.ui_fake_delay = 0.0
    brief = build_brief(args.brief, split_words(args.themes), "", split_words(args.style), args.min_len, args.max_len,
                        cfg.tld, args.avoid, args.quality, duo_roots=args.duo_roots)
    if brief.duo_roots:
        print(f"Duo mode: {', '.join(brief.duo_roots)} + real words", file=sys.stderr)
    llm = llm_clients.make_llm(args.llm, args.llm_url, args.llm_model, "", UiSettings.from_env().llm_timeout)
    secrets = (llm_clients.env_key(args.llm),)
    funnel = {k: 0 for k, _ in FUNNEL_STAGES}
    arms: dict[str, dict] = {}

    def progress(ev: dict) -> None:
        t = ev.get("type")
        if t == "funnel":
            funnel.update({k: ev[k] for k, _ in FUNNEL_STAGES if k in ev})
        elif t == "arm":
            arms[str(ev.get("recipe"))] = {"pulls": ev.get("pulls"), "reward": ev.get("reward")}
        if args.quiet:
            return
        if t in ("status", "note", "error"):
            print(f"[{t}] {redact(ev.get('msg', ''), secrets)}", file=sys.stderr)
        elif t == "found":
            print(f"[found] {ev.get('domain')} (score {ev.get('score')}, {ev.get('recipe')})", file=sys.stderr)

    try:
        db = Database(cfg.db_path)
        engine = build(cfg, db, brief, progress, llm)
        if is_demo(engine):
            print(DEMO_BANNER, file=sys.stderr)
        try:
            res = engine.run()
        except KeyboardInterrupt:
            engine.stop()
            print("Interrupted.", file=sys.stderr)
            return 2
    except Exception as e:
        print(f"error: {redact(f'{type(e).__name__}: {e}', secrets)}", file=sys.stderr)
        return 1
    rows = [normalize_row(r) for r in res.rows]
    table = getattr(engine, "arm_table", None)
    if callable(table):
        try:
            arms = {str(r.get("recipe")): {"pulls": r.get("pulls"), "reward": r.get("yield", r.get("reward"))} for r in table()}
        except Exception:
            pass
    if args.json:
        print(json.dumps({"run_id": res.run_id, "stop_reason": res.stop_reason, "target": cfg.target, "found": len(rows),
                          "demo": is_demo(engine), "funnel": funnel, "arms": arms, "errors": res.errors,
                          "results": rows}, indent=2, default=str))
    else:
        print(f"Smart hunt: {len(rows)}/{cfg.target} names (stopped: {res.stop_reason})")
        print("Funnel: " + " > ".join(f"{label} {funnel[k]}" for k, label in FUNNEL_STAGES))
        for r in rows:
            print(f"{r['score']:5.1f}  {r['domain']:<20} {r['verdict']:<7} {r['recipe']:<20} {r['rationale'][:60]}")
        for e in res.errors[:10]:
            print("problem:", e, file=sys.stderr)
    if res.stop_reason == "target_reached":
        return 0
    return 1 if res.stop_reason in ("crashed", "error") else 2
