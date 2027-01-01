"""Hand-written case tables for the drift scorer, loaded from tests/cases/.

The expected values are worked out by hand from the scoring spec (the zone
formula in _map_drift_score and the tokenisation rule), never by running the
code. See tools/TESTING.md for why the code does not grade its own homework.
"""

import main
import pytest
from cases_loader import as_list, case_ids, load_cases

_MAP_CASES = load_cases("map_drift_score")
_TOKENIZE_CASES = load_cases("tokenize")


@pytest.mark.parametrize("row", _MAP_CASES, ids=case_ids(_MAP_CASES))
def test_map_drift_score_matches_hand_computed(row):
    assert main._map_drift_score(float(row["raw"])) == float(row["expected"])


@pytest.mark.parametrize("row", _TOKENIZE_CASES, ids=case_ids(_TOKENIZE_CASES))
def test_tokenize_matches_hand_listed_tokens(row):
    assert main._tokenize(row["text"]) == set(as_list(row["expected"]))
