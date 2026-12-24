"""Lazy, exact-width digit generation; no dictionary or network access."""
from __future__ import annotations

from math import gcd

MODES = {"letters": "Letters only", "mixed": "Letters + numbers", "numeric": "Numbers only"}
POSITIONS = {"suffix": "After the name (logic24)", "prefix": "Before the name (24logic)",
             "either": "Before or after the name"}


def validate(cfg):
    if cfg.number_mode not in MODES:
        raise ValueError("Number mode must be letters, mixed, or numeric")
    if cfg.number_position not in POSITIONS:
        raise ValueError("Number position must be suffix, prefix, or either")
    if not 1 <= cfg.digit_count <= 63:
        raise ValueError("Number of digits must be between 1 and 63")
    if cfg.number_mode == "mixed" and cfg.max_len + cfg.digit_count > 63:
        raise ValueError("Maximum letters plus number of digits must not exceed 63")


def digit_strings(rng, count, leading_zeros=False):
    """Visit every permitted string once in random order, using constant memory.

    An affine permutation avoids allocating/shuffling up to 10**63 strings.
    Zero is a valid one-digit name even with leading zeros disabled.
    """
    if not 1 <= count <= 63:
        raise ValueError("Number of digits must be between 1 and 63")
    lower = 0 if leading_zeros or count == 1 else 10 ** (count - 1)
    size = 10 ** count - lower
    offset = rng.randrange(size)
    step = rng.randrange(1, size)
    while gcd(step, size) != 1:
        step = rng.randrange(1, size)
    for index in range(size):
        yield str(lower + (offset + index * step) % size).zfill(count)


def variants(word, rng, count, position="suffix", leading_zeros=False):
    if position not in POSITIONS:
        raise ValueError("Invalid number position")
    if len(word) + count > 63:
        raise ValueError("Domain name exceeds 63 characters")
    for digits in digit_strings(rng, count, leading_zeros):
        if position in ("suffix", "either"):
            yield word + digits
        if position in ("prefix", "either"):
            yield digits + word
