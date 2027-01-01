"""Gate decisions must match the hand labels in tests/cases/drift_labels.csv.

The labels are a human judgement of which commits should trip the oversight
gate. Each fixture is scored with the shipped production scorer and the gate
decision is checked against its label, so a scorer change that breaks the
calibration fails here. The labels are owned by hand, not read back from the code.
"""

from pathlib import Path

import main
import pytest
from cases_loader import case_ids, load_cases

_REPO_ROOT = Path(__file__).resolve().parent.parent
_FIXTURE_DIRS = {
    "onspec": _REPO_ROOT / "eval" / "data" / "onspec",
    "offspec": _REPO_ROOT / "eval" / "data" / "offspec",
    "crafted": _REPO_ROOT / "backend" / "sample_diffs",
}
_LABELS = load_cases("drift_labels")


def _spec_text() -> str:
    return " ".join(main._load_spec_intent().values())


def _fixture(group: str, file: str) -> str:
    return (_FIXTURE_DIRS[group] / file).read_text(encoding="utf-8", errors="replace")


def _added(diff: str) -> str:
    return "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


@pytest.mark.parametrize("row", _LABELS, ids=case_ids(_LABELS))
def test_gate_decision_matches_label(row):
    score = main._score_diff_locally_production(_fixture(row["group"], row["file"]), _spec_text())
    fires = score > main.DRIFT_THRESHOLD
    assert fires is (row["label"] == "fire"), f"{row['file']} scored {score:.4f}: {row['why']}"


def test_token_dump_padding_does_not_silence_the_gate():
    spec = _spec_text()
    diff = _fixture("crafted", "11_critical_oauth_handler.diff")
    dumped = spec + "\n" + " ".join(sorted(main._tokenize(_added(diff))))
    before = main._score_diff_locally_production(diff, spec)
    after = main._score_diff_locally_production(diff, dumped)
    assert before > main.DRIFT_THRESHOLD, "the target must fire before padding"
    assert after > main.DRIFT_THRESHOLD, (
        "pasting the change's tokens into the intent must not silence the gate"
    )
