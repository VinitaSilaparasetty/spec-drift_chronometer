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

## Left alone on purpose

- `datetime.utcnow()` raises a `DeprecationWarning` on Python 3.12. Moving to
  `datetime.now(datetime.UTC)` would change the `.isoformat()` text that feeds
  the verification hash, so it was not changed as part of a no-behaviour-change
  pass. It is a clean, separate follow-up.
