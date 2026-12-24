"""Cheap letter-level plausibility check for English-like names (NOT the Judge's score)."""
from __future__ import annotations

import re

_ON1 = "bcdfghjklmnpqrstvwxz"
ONSETS = frozenset(
    [""] + list(_ON1)
    + "bl br ch cl cr dr dw fl fr gh gl gn gr kh kl kn kr ph pl pr ps pt rh sc sh sk sl sm sn sp sq st sw th tr tw wh wr".split()
    + "chr phr sch scr shr skr sph spl spr str thr".split())
CODAS = frozenset(
    [""] + list("bcdfghklmnprstwxz")
    + ("bb bs ch ck cs ct dd ds dg ff ft gg gh gs ld lf lk ll lm ln lp ls lt lv mb mm mn mp ms nc nd ng nk nn ns nt nx "
       "ph pp ps pt rb rc rd rf rg rh rk rl rm rn rp rr rs rt rv sh sk sm sp ss st sz th tt ts wl wn ws xt zz").split()
    + ("cks chs ght lch lds lks lms lps lts mbs mph mps nch nds ngs nks nth nts pth rch rds rgs rks rms rns rps rst "
       "rth rts sks sps sts tch lph lth thm thms tz rtz ltz ngt rld rlds").split()
    + ["ngth", "ghts", "nths", "rths"])
_VOWEL_BAD = frozenset(["aa", "ii", "uu", "yy", "iy", "yi", "uy"])
_VOWEL_3 = frozenset(["eau", "iou", "ieu", "eou", "uou"])
_RUN = re.compile(r"[^aeiouy]+")
_VRUN = re.compile(r"[aeiouy]+")
_TRIPLE = re.compile(r"(.)\1\1")
_BAD_Q = re.compile(r"q(?!u)")


def plausible(name: str) -> bool:
    """True if `name` looks pronounceable as an English-ish word (clusters, vowel runs, doubles)."""
    n = len(name)
    if n < 3 or n > 24 or not name.isalpha() or not name.isascii() or not name.islower():
        return False
    if _TRIPLE.search(name) or _BAD_Q.search(name):
        return False
    if name[0] == "y" and name[1] in "aeiou":      # initial consonant y (yield, yarn)
        name = name[1:]
    n = len(name)
    vruns = _VRUN.findall(name)
    if not vruns:
        return False
    for v in vruns:
        k = len(v)
        if k > 3 or (k == 3 and v not in _VOWEL_3) or (k == 2 and v in _VOWEL_BAD):
            return False
    for m in _RUN.finditer(name):
        r = m.group()
        if m.start() == 0:
            if r not in ONSETS:
                return False
        elif m.end() == n:
            if r not in CODAS:
                return False
        elif len(r) > 5 or not _medial_ok(r):
            return False
    return True


def _medial_ok(run: str) -> bool:
    for i in range(len(run) + 1):
        if run[:i] in CODAS and run[i:] in ONSETS:
            return True
    return False
