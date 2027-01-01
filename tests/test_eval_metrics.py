"""Check the evaluation arithmetic against the hand-written case tables.

The expected values come from tests/cases/*.csv, worked out by hand. This test
only types them up, so a bug in metrics.py cannot hide behind a test that shares
its assumptions.
"""

import pytest
from cases_loader import as_floats, case_ids, load_cases

from eval.metrics import clean_threshold_exists, fraction_above, mean, rank_separation

MEAN_CASES = load_cases("mean")
FRACTION_CASES = load_cases("fraction_above")
SEPARATION_CASES = load_cases("rank_separation")
THRESHOLD_CASES = load_cases("clean_threshold")


@pytest.mark.parametrize("row", MEAN_CASES, ids=case_ids(MEAN_CASES))
def test_mean(row):
    assert mean(as_floats(row["values"])) == pytest.approx(float(row["expected"])), row["why"]


@pytest.mark.parametrize("row", FRACTION_CASES, ids=case_ids(FRACTION_CASES))
def test_fraction_above(row):
    share = fraction_above(as_floats(row["values"]), float(row["threshold"]))
    assert share == pytest.approx(float(row["expected"])), row["why"]


@pytest.mark.parametrize("row", SEPARATION_CASES, ids=case_ids(SEPARATION_CASES))
def test_rank_separation(row):
    separation = rank_separation(as_floats(row["lower"]), as_floats(row["higher"]))
    assert separation == pytest.approx(float(row["expected"])), row["why"]


@pytest.mark.parametrize("row", THRESHOLD_CASES, ids=case_ids(THRESHOLD_CASES))
def test_clean_threshold_exists(row):
    separated = clean_threshold_exists(as_floats(row["lower"]), as_floats(row["higher"]))
    assert separated is (row["expected"] == "true"), row["why"]
