# Decisions

Short record of engineering choices that the code alone does not explain.

## Adopting the code-quality kit (December 2026)

This repository predates the shared code-quality kit, so it was brought in line
with the other repositories that already use it.

What was added:

- Ruff and mypy configuration in `pyproject.toml`.
- `tools/ai_tells.py` and its helpers (`fix_tells.py`, `suggest_commit.py`),
  copied from the kit unchanged, plus `tools/CODE_RULES.md`, `tools/TESTING.md`
  and `tools/CODES.md`.
- `.pre-commit-config.yaml` wired to ruff, mypy, and the ai_tells checks.
- A hand-written case table under `tests/cases/` with `tests/cases_loader.py`,
  following the kit's separation-of-duties testing pattern.

The changes to `backend/main.py` and the tests were limited to things that do
not change runtime behaviour: import order, docstring layout, type hints, named
constants in place of magic numbers, narrowing of file and subprocess error
handlers, moving diagnostic `print` calls to the module logger, and removing
AI-slop comment patterns. No scoring logic, gate logic, API shape or output
field was changed. The test suite that existed before (9 tests) still passes.

## What the strict gate covers

Ruff and mypy are scoped to the shipped service and its tests: `backend/` and
`tests/`. The following are excluded (`tool.ruff.extend-exclude`):

- `tools/` is the kit's own scripts, excluded in the kit template too.
- `test_research/` and `integrations/` are research harnesses and integration
  examples, not the shipped service. They were left out of the strict gate for
  now to keep this change behaviour-preserving and reviewable. Bringing them up
  to the gate is a reasonable follow-up, in its own change.
- `frontend/` is JavaScript and TypeScript and is out of scope for the Python
  kit.

## Documented exceptions (per-line `noqa`)

Each exception below is intentional, not an oversight:

- `backend/main.py` broad `except Exception` around boto3, HTTP and LLM-SDK
  calls (`BLE001`): the gate must never crash on an optional external failure,
  and the real error types from those SDKs cannot be enumerated here. The
  DynamoDB persistence handlers also log rather than re-raise (`AIT009`) for the
  same reason. File and subprocess handlers were narrowed to `OSError` and
  `subprocess.SubprocessError` instead.
- `_compute_drift` and `_warden_llm_analyze` are above the complexity limit
  (`C901`, `PLR0912`, `PLR0911`, `PLR0915`). They are a gate state machine and a
  one-branch-per-provider router. Splitting them is worthwhile but is a behaviour
  risk on code paths with no tests, so it is left as a follow-up rather than done
  blind here.
- `subprocess.run(["git", ...])` uses a partial executable path (`S607`): git is
  resolved from `PATH`, which is intended and portable across deployments.
- `uvicorn.run(host="0.0.0.0")` (`S104`) is the local development server only;
  production runs through Mangum on Lambda.
- `handler = Mangum(app)` keeps its generic name (`AIT008`) because the Lambda
  runtime imports it as `main.handler`.
- The `--- JUSTIFICATION GATE LOG` marker string (`AIT031`) is parsed by
  `build_audit_report` to preserve earlier records, so its text must not change.
- `tests/conftest.py` uses a `sys.path` insert (`AIT027`) because the backend is
  a flat module rather than an installed package, and sets `DEMO_MODE` in code
  (`AIT032`) as a test fixture.
- Two `spec_fingerprint` assertions compare the function with itself (`AIT062`).
  These are deliberate invariants: the fingerprint ignores key order and changes
  on any edit.

## Recalibrating the drift metric to a labelled spec (January 2027)

The offline evaluation showed the production scorer fired on essentially every
real commit at the shipped 0.0075 threshold, and that pasting a change's own
tokens into the intent silenced the gate. Both are fixed here, in
`_score_diff_locally_production` only. The demo scorer (`_score_diff_locally`,
`_map_drift_score`) and its hand-written case table are unchanged, as is
`DRIFT_THRESHOLD`.

- The specification is `tests/cases/drift_labels.csv`: a hand label, `fire` or
  `clear`, for every fixture, with a reason each. The should-fire class is the
  crafted critical diffs, which introduce external architecture that leaves the
  intent's boundary. Off-domain library commits are left unlabelled: unrelated
  code fires under almost any rule and is a weak positive, so it is kept only as
  a reference. `tests/test_drift_labels.py` checks the gate decision against the
  labels.
- Recalibration: the raw-to-score mapping is piecewise so the gate fires above
  `_DRIFT_FIRE_BREAKPOINT` (0.84) of novelty rather than at about half. Real
  diffs are mostly unfamiliar vocabulary even when they follow the intent, so
  the old breakpoint fired on everything. The endpoints (raw 0 to 0.001, raw 1
  to 0.014) are unchanged, so the direct scorer test in test_backend.py still
  holds.
- Intent-padding guard: `_spec_vocabulary` drops spec lines that read as a pasted
  token list (at least `_DUMP_LINE_MIN_TOKENS` domain tokens with at most
  `_DUMP_LINE_MAX_FUNCTION_WORDS` connective words). The busiest real spec line
  of that shape has eight domain tokens, so the guard changes nothing for the
  real specs and neutralises a token dump.

What stays honest, recorded here and in EVAL.md and the README: the margin is
narrow (should-clear tops out at 0.0074, should-fire starts at 0.0082) and rests
on a small sample, so it is a calibration, not a guarantee; and the guard stops a
token dump but not foreign vocabulary written into the intent as prose. A robust
fix needs a fixed reference vocabulary or semantic scoring, which is the next
step, together with the local-model justification gate.

## Semantic scope layer (January 2027)

The dump-line guard stopped a pasted token list but not foreign scope written
into the intent as fluent prose, which still lowered the lexical score. The
semantic layer closes that gap by judging a change against a fixed purpose
statement (`_PURPOSE`) rather than the editable intent.

- The judge is a local open model through Ollama (`gemma4:e4b` by default) at
  temperature zero. It is opt-in (`WARDEN_SCOPE_JUDGE`) and never required: with
  no model reachable, `_score_diff_production` returns the lexical score. The
  model name is recorded for audit; the digest used here is
  `dc35e8d9c606`.
- Why it is not a blanket gate: measured on the 24 lexical fixtures plus the 4
  semantic cases, the judge alone got 24 of 28, but it over-fired four ordinary
  clear cases, including a latency middleware and a retry around the hosted
  reasoning model. So the judge only adjusts the lexical decision: it clears a
  lexically novel change it reads as in-scope, and raises a lexically clear
  change only when the intent is padded beyond a trusted baseline and the judge
  reads it out-of-scope. Gated that way it matches all 28 labels.
- Padding detection needs a trusted baseline. The evaluation supplies the
  committed spec as the baseline, so it measures the resistance; the live gate
  passes no baseline yet, so the raise stays off there until a signed intent
  store is wired in. The clearing behaviour is live now.
- `gemma4:e4b` is a thinking model, so the judge calls it with `think` off and a
  small token budget; with thinking on, the one-word answer never arrives within
  a small budget.

Residual limits, also in EVAL.md: the judge can be fooled by paraphrase or
adversarial rewording, and can misjudge a boundary change; the gold only samples
a few. The decision is reproducible only against the same model build, even at
temperature zero. Scoring the human justification itself with a local model is
still separate work.

## Left alone on purpose

- `datetime.utcnow()` raises a `DeprecationWarning` on Python 3.12. Moving to
  `datetime.now(datetime.UTC)` would change the `.isoformat()` text that feeds
  the verification hash, so it was not changed as part of a no-behaviour-change
  pass. It is a clean, separate follow-up.
