"""Offline vocabulary familiarity, separate from dictionary proof and domain scores."""
from functools import lru_cache

FAMILIARITY_LEVELS = {
    3.5: "Familiar words (recommended)",
    3.0: "Broader vocabulary",
    0.0: "All verified words (includes rare terms)",
}
RARE_LABELS = {"rare", "uncommon", "archaic", "dated", "obsolete", "dialectal", "dialect",
               "nonstandard", "offensive", "derogatory", "vulgar", "slur"}


@lru_cache(maxsize=50000)
def frequency(word: str) -> float:
    # A required dependency; never silently disable filtering if it is missing.
    from wordfreq import zipf_frequency
    return zipf_frequency(word, "en")


def familiar(word: str, labels: str | None, minimum: float) -> bool:
    if minimum <= 0:
        return True
    tags = {s.strip().lower() for s in (labels or "").split(",")}
    return not tags.intersection(RARE_LABELS) and frequency(word) >= minimum
