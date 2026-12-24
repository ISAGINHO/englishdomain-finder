"""duo.root: the user's own root word joined with a real, related dictionary word (both orders). Duo mode only."""
from __future__ import annotations

import re
from collections import deque

from ..lex.negative import is_negative
from .base import BaseGenerator, Draw, DONE

_AZ = re.compile(r"[a-z]+")
_INFLECTED = ("s", "ed", "ing")
_MIN_TIER1 = 30                                    # every root gets at least this many partners in tier 1
_MIN_SEG_ROOT = 3                                  # the segmenter only knows units of 3+ letters


def _partner_ok(root: str, w) -> bool:
    return (isinstance(w, str) and _AZ.fullmatch(w) is not None and 3 <= len(w) <= 8 and w != root
            and root not in w and w not in root and not w.endswith(_INFLECTED) and not is_negative(w))


def _uniq(words, root):
    seen, out = set(), []
    for w in words:
        if w not in seen and _partner_ok(root, w):
            seen.add(w)
            out.append(w)
    return out


def _both_orders(root, partners):
    for p in partners:
        yield root, p, root + p
        yield root, p, p + root


def _round_robin(per_root):
    """Interleave several lists so every root gets a fair share early."""
    out, i = [], 0
    while True:
        row = [lst[i] for lst in per_root if i < len(lst)]
        if not row:
            return out
        out.extend(row)
        i += 1


class DuoRoot(BaseGenerator):
    id, family = "duo.root", "compound"

    def tiers(self, ctx, P, st):
        roots = [r for r in (ctx.brief.duo_roots or ()) if isinstance(r, str) and r]
        if not roots:
            return []
        lo, hi = int(ctx.brief.min_len), int(ctx.brief.max_len)
        lex, rng = ctx.lexicon, ctx.rng
        near, theme = [], []
        theme_words = [m.text for m in P.get(("word",))]
        for root in roots:
            n1 = _uniq(lex.neighbors(root, themes=tuple(ctx.brief.themes or ()), limit=80) or [], root)
            used = set(n1)
            t2 = [w for w in _uniq(theme_words, root) if w not in used]
            rng.shuffle(t2)
            if len(n1) < _MIN_TIER1:                                  # few/no neighbours (rare or offline): borrow
                n1, t2 = n1 + t2[:_MIN_TIER1 - len(n1)], t2[_MIN_TIER1 - len(n1):]   # theme words so the root is not starved
            near.append(list(_both_orders(root, n1)))
            theme.append(list(_both_orders(root, t2)))

        def make_draw(queue):
            def draw():
                while queue:
                    root, partner, name = queue.popleft()
                    if not lo <= len(name) <= hi:
                        continue                                  # never let length misses burn the tier's patience
                    if len(root) >= _MIN_SEG_ROOT and root not in (lex.segment(name) or []):
                        continue                                  # (2-letter roots can never be a segment unit: skip the check)
                    return Draw(name, (root, partner) if name.startswith(root) else (partner, root),
                                lambda r=root, p=partner: f"{r} + {p}: your root word joined with a related real word.")
                return DONE
            return draw

        return [make_draw(deque(_round_robin(near))), make_draw(deque(_round_robin(theme)))]
