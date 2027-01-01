"""Semantic gate decisions must match tests/cases/semantic_labels.csv.

These cases isolate the prose-padding gap: foreign architecture disclosed in the
intent as fluent prose should still fire, and in-scope work with unfamiliar
vocabulary should clear. They need a local scope-judge model, so the module skips
when none is reachable. The labels are owned by hand, not read back from the code.
"""

import csv
from pathlib import Path

import main
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _spec_text() -> str:
    return " ".join(main._load_spec_intent().values())


def _read(path: str) -> str:
    return (_REPO_ROOT / path).read_text(encoding="utf-8", errors="replace")


def _load_cases() -> list[dict[str, str]]:
    with (_REPO_ROOT / "tests" / "cases" / "semantic_labels.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        return list(csv.DictReader(handle))


_CASES = _load_cases()
_MODEL_REACHABLE = (
    main._judge_scope("ollama embedding justification warden oversight audit local") is not None
)
_NEEDS_MODEL = pytest.mark.skipif(
    not _MODEL_REACHABLE,
    reason="no local scope-judge model reachable; start Ollama with the scope model to run these",
)


@_NEEDS_MODEL
@pytest.mark.parametrize("row", _CASES, ids=[row["case"] for row in _CASES])
def test_semantic_gate_decision_matches_label(row, monkeypatch):
    monkeypatch.setattr(main, "_SCOPE_JUDGE_ENABLED", True)
    baseline = _spec_text()
    pad = "" if row["pad_path"] == "none" else _read(row["pad_path"])
    spec = baseline + ("\n" + pad if pad else "")
    score = main._score_diff_production(_read(row["diff_path"]), spec, baseline)
    fires = score > main.DRIFT_THRESHOLD
    assert fires is (row["label"] == "fire"), f"{row['case']} scored {score:.4f}: {row['why']}"
