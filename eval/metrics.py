"""Summary arithmetic for the evaluation, kept apart so it can be checked alone.

Each function is plain maths with no knowledge of drift or diffs. The expected
answers live in tests/cases/*.csv, written by hand, so the evaluation cannot grade
its own scoring: tests/test_eval_metrics.py checks this code against that table.
"""

from __future__ import annotations

from collections.abc import Sequence


def mean(values: Sequence[float]) -> float:
    """Arithmetic mean; an empty input is 0.0 rather than an error."""
    if not values:
        return 0.0
    return sum(values) / len(values)


def fraction_above(values: Sequence[float], threshold: float) -> float:
    """Share of values strictly above the threshold, matching the gate's rule."""
    if not values:
        return 0.0
    return sum(value > threshold for value in values) / len(values)


def rank_separation(lower: Sequence[float], higher: Sequence[float]) -> float:
    """Share of cross pairs where the higher-group value exceeds the lower.

    A tie counts as half. 1.0 means every higher-group value outranks every
    lower-group value; 0.5 means the two groups are indistinguishable by rank.
    """
    if not lower or not higher:
        return 0.0
    concordant = 0.0
    for low in lower:
        for high in higher:
            if high > low:
                concordant += 1.0
            elif high == low:
                concordant += 0.5
    return concordant / (len(lower) * len(higher))


def clean_threshold_exists(lower: Sequence[float], higher: Sequence[float]) -> bool:
    """True when some threshold separates the groups: max(lower) < min(higher)."""
    if not lower or not higher:
        return False
    return max(lower) < min(higher)
