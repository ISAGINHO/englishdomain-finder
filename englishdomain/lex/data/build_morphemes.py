"""Rebuild morphemes.json from morphemes.src (run: python -m englishdomain.lex.data.build_morphemes)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..negative import is_negative

THEME_KEYS = {"ai": "ai_tech", "sc": "science_math", "mk": "mind_knowledge",
              "bf": "business_finance", "cm": "creative_media", "ne": "nature_energy"}


def build(src: Path, out: Path) -> int:
    kind = origin = ""
    seen: set = set()
    rows: list = []
    for line in src.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            _, kind, origin = line.split()
            continue
        f = (line.split("|") + [""] * 5)[:5]
        text, meaning, themes, brand, link = (x.strip() for x in f)
        if not re.fullmatch(r"[a-z]{1,10}", text) or (text, kind) in seen:
            continue
        if is_negative(text) or (brand and float(brand) <= 0.0):
            continue
        seen.add((text, kind))
        row = {"text": text, "kind": kind, "meaning": meaning, "origin": origin,
               "themes": [THEME_KEYS[t] for t in themes.split() if t in THEME_KEYS],
               "brand": float(brand) if brand else 0.5}
        if link:
            row["link"] = link
        rows.append(row)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    return len(rows)


if __name__ == "__main__":
    here = Path(__file__).parent
    print(build(here / "morphemes.src", here / "morphemes.json"), "entries")
