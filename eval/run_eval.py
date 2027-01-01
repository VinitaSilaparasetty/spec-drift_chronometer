"""Run the offline evaluation and write eval/RESULTS.md.

Scores the fixtures with the shipped production drift scorer against the real
intent specs, checks each gate decision against the hand labels in
tests/cases/drift_labels.csv, reports the spread per group, and confirms the
intent-padding guard holds. Deterministic, offline, no API key: the drift score
is lexical, not a model call.
"""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / "backend"))  # noqa: AIT027  backend is a flat module, not a package

import main  # noqa: E402  resolved after the path insert above

from eval.metrics import (  # noqa: E402
    clean_threshold_exists,
    fraction_above,
    mean,
    rank_separation,
)

DATA_DIR = _REPO_ROOT / "eval" / "data"
SAMPLE_DIR = _REPO_ROOT / "backend" / "sample_diffs"
RESULTS_PATH = _REPO_ROOT / "eval" / "RESULTS.md"
LABELS_PATH = _REPO_ROOT / "tests" / "cases" / "drift_labels.csv"
SEMANTIC_PATH = _REPO_ROOT / "tests" / "cases" / "semantic_labels.csv"
_FIXTURE_DIRS = {
    "onspec": DATA_DIR / "onspec",
    "offspec": DATA_DIR / "offspec",
    "crafted": SAMPLE_DIR,
}
_PADDING_TARGET = "11_critical_oauth_handler.diff"


def _spec_text() -> str:
    """The intent specs the scorer compares every diff against, as one string."""
    return " ".join(main._load_spec_intent().values())


def _labels() -> list[dict[str, str]]:
    """The hand labels, each a dict of case, group, file, label, why."""
    with LABELS_PATH.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _added(diff: str) -> str:
    """The added lines of a diff, without their leading plus signs."""
    return "\n".join(
        line[1:]
        for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def _score(group: str, file: str, spec_text: str) -> float:
    """Production drift score for one fixture."""
    diff = (_FIXTURE_DIRS[group] / file).read_text(encoding="utf-8", errors="replace")
    return main._score_diff_locally_production(diff, spec_text)


def _label_block(labels: list[dict[str, str]], spec_text: str, threshold: float) -> list[str]:
    """Report each labelled fixture's decision and the should-clear/should-fire spread."""
    clear_scores: list[float] = []
    fire_scores: list[float] = []
    lines = ["## Gate decisions against the labelled spec", ""]
    for want in ("clear", "fire"):
        lines.append(f"### Should {want}")
        lines.append("")
        for row in labels:
            if row["label"] != want:
                continue
            score = _score(row["group"], row["file"], spec_text)
            (fire_scores if want == "fire" else clear_scores).append(score)
            decision = "fires" if score > threshold else "clear"
            match = "ok" if (score > threshold) is (want == "fire") else "MISMATCH"
            lines.append(f"  - {score:.4f}  {decision:5}  {match:8}  {row['file']}")
        lines.append("")
    clear_rate = fraction_above(clear_scores, threshold) * 100
    fire_rate = fraction_above(fire_scores, threshold) * 100
    separated = "yes" if clean_threshold_exists(clear_scores, fire_scores) else "no"
    lines += [
        f"- Should-clear trigger rate: {clear_rate:.0f}% (target 0%); "
        f"should-fire trigger rate: {fire_rate:.0f}% (target 100%)",
        f"- Should-clear top score {max(clear_scores):.4f}; should-fire bottom score "
        f"{min(fire_scores):.4f}; threshold {threshold}",
        f"- A single threshold separates the two labelled sets: {separated}",
        "",
    ]
    return lines


def _group_block(
    title: str, names: list[tuple[str, float]], threshold: float, note: str
) -> list[str]:
    """Report one group's spread and per-fixture scores for context."""
    scores = [score for _, score in names]
    lines = [f"### {title}", "", note, "", f"- Count: {len(scores)}"]
    if scores:
        lines.append(
            f"- Drift min / mean / max: {min(scores):.4f} / {mean(scores):.4f} / {max(scores):.4f}"
        )
        lines.append(
            f"- Gate trigger rate at {threshold}: {fraction_above(scores, threshold) * 100:.0f}%"
        )
    lines.append("")
    for name, score in names:
        lines.append(f"  - {score:.4f}  {'fires' if score > threshold else 'clear'}  {name}")
    lines.append("")
    return lines


def _scored_group(group: str, spec_text: str) -> list[tuple[str, float]]:
    """Every fixture in a group, scored and sorted by name."""
    return [
        (
            path.name,
            main._score_diff_locally_production(
                path.read_text(encoding="utf-8", errors="replace"), spec_text
            ),
        )
        for path in sorted(_FIXTURE_DIRS[group].glob("*.diff"))
    ]


def _padding_block(spec_text: str, threshold: float) -> list[str]:
    """Confirm a pasted token dump no longer silences the gate on a should-fire fixture."""
    diff = (_FIXTURE_DIRS["crafted"] / _PADDING_TARGET).read_text(encoding="utf-8")
    before = main._score_diff_locally_production(diff, spec_text)
    dumped = spec_text + "\n" + " ".join(sorted(main._tokenize(_added(diff))))
    after = main._score_diff_locally_production(diff, dumped)
    return [
        "## Intent-padding guard",
        "",
        f"Target: {_PADDING_TARGET}, a should-fire fixture.",
        f"- Drift before padding: {before:.4f} ({'fires' if before > threshold else 'clear'})",
        "- Action: paste the change's own novel tokens into the intent as a dump line.",
        f"- Drift after padding: {after:.4f} ({'fires' if after > threshold else 'clear'})",
        f"- Gate silenced by the edit: {'yes' if before > threshold >= after else 'no'}",
        "",
        "The guard stops a pasted token dump. Writing the same vocabulary into the",
        "intent as grammatical prose still lowers the score; see EVAL.md.",
        "",
    ]


def _model_reachable() -> bool:
    """Whether a local scope-judge model answers a probe."""
    probe = "ollama embedding justification warden oversight audit local host"
    return main._judge_scope(probe) is not None


def _semantic_block(threshold: float) -> list[str]:
    """Check the semantic cases against the fixed purpose when a local model is up."""
    lines = ["## Semantic scope layer", ""]
    if not _model_reachable():
        lines += [
            "No local scope-judge model reachable, so this section was skipped.",
            "Start Ollama with the scope model to include it; see EVAL.md.",
            "",
        ]
        return lines
    main._SCOPE_JUDGE_ENABLED = True
    baseline = _spec_text()
    lines += [f"Judge model: {main._SCOPE_JUDGE_MODEL}, at temperature zero.", ""]
    with SEMANTIC_PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        pad = (
            ""
            if row["pad_path"] == "none"
            else (_REPO_ROOT / row["pad_path"]).read_text(encoding="utf-8")
        )
        spec = baseline + ("\n" + pad if pad else "")
        diff = (_REPO_ROOT / row["diff_path"]).read_text(encoding="utf-8", errors="replace")
        score = main._score_diff_production(diff, spec, baseline)
        decision = "fires" if score > threshold else "clear"
        match = "ok" if (score > threshold) is (row["label"] == "fire") else "MISMATCH"
        lines.append(f"  - {score:.4f}  {decision:5}  {match:8}  {row['case']}")
    lines += [
        "",
        "Foreign scope disclosed in the intent as prose still fires; in-scope work",
        "with unfamiliar vocabulary clears. The judge reads the fixed purpose, not",
        "the padded intent. See EVAL.md for the residual limits.",
        "",
    ]
    return lines


def main_run() -> int:
    """Score every fixture, check the labels, write RESULTS.md and print it."""
    threshold = main.DRIFT_THRESHOLD
    spec_text = _spec_text()
    if not spec_text.strip():
        sys.stderr.write("intent specs not found; cannot score drift\n")
        return 1

    labels = _labels()
    off_scored = _scored_group("offspec", spec_text)

    lines = [
        "# Evaluation results",
        "",
        "Generated by `python -m eval.run_eval`. Deterministic, offline, no API key.",
        "See EVAL.md for what each number means and who owns the labels.",
        "",
        f"Threshold (gate fires strictly above): {threshold}",
        "",
    ]
    lines += _label_block(labels, spec_text, threshold)
    lines += ["## Drift by group (context)", ""]
    lines += _group_block(
        "On-domain (this repo's own commits)",
        _scored_group("onspec", spec_text),
        threshold,
        "All labelled should-clear.",
    )
    lines += _group_block(
        "Crafted (demo sample diffs)",
        _scored_group("crafted", spec_text),
        threshold,
        "Sovereign, monitoring and resolving are should-clear; critical is should-fire.",
    )
    lines += _group_block(
        "Off-domain (unrelated public projects)",
        off_scored,
        threshold,
        "Unlabelled reference: foreign library code, not used as gold.",
    )
    off_scores = [s for _, s in off_scored]
    lines += [
        "- Rank separation, off-domain above on-domain: "
        f"{rank_separation([s for _, s in _scored_group('onspec', spec_text)], off_scores):.2f}",
        "",
    ]
    lines += _padding_block(spec_text, threshold)
    lines += _semantic_block(threshold)

    report = "\n".join(lines) + "\n"
    RESULTS_PATH.write_text(report, encoding="utf-8")
    sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("DEMO_MODE", "true")
    raise SystemExit(main_run())
