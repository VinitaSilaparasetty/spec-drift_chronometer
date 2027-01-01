# Evaluation

The dashboard numbers in the demo come from hand-crafted sample diffs. This file
measures the real drift metric on real public commits, defines which commits the
gate should and should not fire on, and calibrates the gate to that judgement.

The evaluation is deterministic and offline. It needs no API key and no GPU: the
drift score is a lexical computation, not a model call. Reproduce it with:

    python -m eval.run_eval

It reads the committed fixtures, scores them with the shipped production scorer,
and writes `eval/RESULTS.md`.

## What drift actually is

The production scorer (`backend/main.py:_score_diff_locally_production`) does
this, and the evaluation imports it unchanged rather than reimplementing it:

1. Take the added lines of a git diff (lines starting with `+`).
2. Tokenize: words of five or more characters, dropping digits and a list of
   code boilerplate (`backend/main.py:_CODE_STOP`).
3. Compare against the intent vocabulary of the specs in `backend/spec_vault/`.
4. `raw` is the share of diff tokens absent from the intent vocabulary. The gate
   fires when `raw` is above `_DRIFT_FIRE_BREAKPOINT` (0.84): more than about
   five sixths of a change's vocabulary is foreign to the intent.

So drift measures lexical novelty of a code change against a prose intent, not
semantic meaning. That distinction is the point of measuring it on real code.

## The labelled spec

`tests/cases/drift_labels.csv` is the specification for the gate: a hand label
for every fixture, `fire` (the gate should trip) or `clear` (it should not),
with a one-line reason. The labels are a human judgement of whether a change
stays within the written intent, and they are owned by hand, not read back from
the scorer. `tests/test_drift_labels.py` checks the scorer's gate decision
against them.

- Should not fire: this repository's own commits, the crafted sovereign diffs
  that implement the governance intent, the resolving diffs that revert toward
  it, and the monitoring diffs that add routine operational code with no new
  scope.
- Should fire: the crafted critical diffs, which introduce external
  architecture (an outside OAuth provider, a Redis queue, a GraphQL layer with
  an outbound webhook, a Kafka stream to external analytics) that leaves the
  self-contained boundary the intent describes.

The off-domain commits (Flask, Requests, NumPy, FastAPI) are not labelled. They
are unrelated library code, so they fire under almost any rule and model foreign
code rather than an agent drifting while working on this repository. They are
kept as an unlabelled reference in the report, not as gold.

## The intent-padding guard

A scorer that measures novelty against an editable intent can be silenced by
pasting a change's own tokens into the intent: every token becomes familiar and
the score drops. The guard is `_spec_vocabulary`: a spec line with at least
`_DUMP_LINE_MIN_TOKENS` (12) domain tokens and no more than
`_DUMP_LINE_MAX_FUNCTION_WORDS` (1) connective English words reads as a pasted
token list, not prose, and its tokens do not count as intent vocabulary. The
busiest real spec line of that shape has eight domain tokens, so the guard
changes nothing for the real specs and neutralises a pasted token dump.

## The data

Real, public commit diffs, committed as fixtures so the run reproduces offline.
Provenance (repo, commit, license) is in `eval/data/PROVENANCE.md`.

- Off-domain: `eval/data/offspec/`. Commits from Flask, Requests, NumPy and
  FastAPI. Real software, unrelated to the governance vocabulary. Reference only.
- On-domain: `eval/data/onspec/`. Real commits from this repository's own
  history, exported from git. Labelled `clear`.
- Crafted: the demo's own `backend/sample_diffs/`, labelled `clear` or `fire`.

## What is measured

1. Gate decision against the labelled spec: for every labelled fixture, the
   score, the decision, and whether it matches the label. The trigger rate among
   should-clear fixtures (target zero) and should-fire fixtures (target all).
2. The raw-novelty margin between the should-clear and should-fire sets, and
   whether a single breakpoint separates them.
3. Drift distribution per group (minimum, mean, maximum) for context, including
   the unlabelled off-domain reference.
4. The intent-padding guard: take a should-fire fixture, paste its own novel
   tokens into the intent as a dump line, and confirm the gate still fires.

## Who owns the numbers

Per the sibling project's test kit (see `resume-screening-agent`), the code must
not grade its own scoring.

- The labels in `tests/cases/drift_labels.csv` are a human judgement, written by
  hand with a reason each, never produced by the scorer.
- The drift scores are produced by the shipped scorer on the committed inputs.
  They are facts about the metric, not labels chosen to look good.
- The summary arithmetic (trigger rate, mean, rank separation, clean threshold)
  is plain maths with hand-written expected answers in `tests/cases/*.csv`,
  checked by `tests/test_eval_metrics.py`.

## Limitations

- The separation is narrow and rests on a small sample. With the shipped
  breakpoint the should-clear set and the should-fire set are about three points
  of raw novelty apart, and the closest clear case is one on-domain commit that
  adds an external LLM backend. The calibration fits this labelled sample; it is
  not a guarantee on commits at large.
- The gate fires only on near-total novelty (above 0.84). A faithful change that
  happens to use unfamiliar vocabulary can false-fire, and subtler drift below
  that line is not caught. Lexical novelty cannot tell a faithful change from a
  drifting one when both are dominated by code identifiers foreign to prose.
- The padding guard stops a pasted token dump, the mechanical attack. It does
  not stop an attacker who writes the foreign scope into grammatical prose in the
  intent: that coverage is counted, and the score drops. Writing the new scope
  into the intent as prose is arguably disclosure rather than hidden drift, but
  the gate cannot tell the two apart. Full resistance needs a fixed reference
  vocabulary or semantic comparison.
- This evaluation covers the drift metric only. Scoring the human justification
  at the gate needs a language model. Doing that with a local open model via
  Ollama is the next step and is not covered here.
