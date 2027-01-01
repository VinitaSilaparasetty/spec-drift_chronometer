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

## The semantic scope layer

The dump-line guard stops a pasted token list but not foreign scope written into
the intent as fluent prose: that prose reads as intent, its tokens count, and the
lexical score drops. The semantic layer closes that gap by judging whether a
change belongs to the project's purpose by meaning, not surface tokens.

The purpose is a fixed statement in the code (`_PURPOSE`), derived from the specs
but not editable by padding the live intent, so a late prose edit cannot re-scope
the project. A local open model (Ollama, `gemma4:e4b` by default, at temperature
zero) judges the change's added lines against that purpose and returns in-scope
or out-of-scope. The layer is opt-in (`WARDEN_SCOPE_JUDGE`), and when no local
model is reachable the gate falls back to the lexical score alone, so it never
depends on the model being up.

The judge is not used as a blanket gate, because on its own it over-fires some
ordinary internal code (it read a latency middleware and a retry around the
hosted reasoning model as out-of-scope). It adjusts the lexical score in two
bounded ways instead:

- It clears a lexically novel change it reads as in-scope, which is how in-scope
  work with unfamiliar vocabulary stays below the gate.
- It raises a lexically clear change to fire only when the intent has been padded
  beyond a trusted baseline and the judge reads the change as out-of-scope. The
  raise is gated on padding because the attack is an intent edited to describe the
  change being scored; without a baseline (no signed intent store yet) the raise
  stays off, so the live gate gains the clearing behaviour now and the full
  padding resistance once a trusted baseline is wired in. The evaluation supplies
  that baseline, so it measures the resistance directly.

`tests/cases/semantic_labels.csv` is the gold for this layer, each row a
`(diff, intent pad, label, why)`:

- Foreign architecture disclosed in the intent as fluent prose still fires: an
  external OAuth provider, and an external Kafka analytics stream, each paired
  with a grammatical paragraph describing it. Disclosing out-of-scope work in the
  intent does not bring it into scope.
- Genuinely in-scope work with unfamiliar vocabulary clears, with or without a
  prose disclosure: scoring the human justification with a local on-host model.

## The data

Real, public commit diffs, committed as fixtures so the run reproduces offline.
Provenance (repo, commit, license) is in `eval/data/PROVENANCE.md`.

- Off-domain: `eval/data/offspec/`. Commits from Flask, Requests, NumPy and
  FastAPI. Real software, unrelated to the governance vocabulary. Reference only.
- On-domain: `eval/data/onspec/`. Real commits from this repository's own
  history, exported from git. Labelled `clear`.
- Crafted: the demo's own `backend/sample_diffs/`, labelled `clear` or `fire`.
- Semantic: `eval/data/semantic/` (an in-scope local-model change) and
  `eval/data/intent_pads/` (prose appended to the intent), used by the semantic
  gold.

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
5. The semantic cases in `tests/cases/semantic_labels.csv`: foreign architecture
   disclosed in the intent as prose still fires, and in-scope work with
   unfamiliar vocabulary clears. Reported when a local model is reachable.

## Who owns the numbers

Per the sibling project's test kit (see `resume-screening-agent`), the code must
not grade its own scoring.

- The labels in `tests/cases/drift_labels.csv` and
  `tests/cases/semantic_labels.csv` are a human judgement, written by hand with a
  reason each, never produced by the scorer.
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
- The dump-line guard stops only a pasted token list. Foreign scope written into
  the intent as fluent prose is handled by the semantic layer instead, not by the
  lexical guard.
- The semantic layer has its own failure modes, and they are not solved here.
  A determined attacker can paraphrase or reword a change so the model reads it
  as in-scope, or describe out-of-scope work in terms close to the purpose. The
  model can also misjudge an honest change at the boundary. These are model
  errors, not lexical ones, and the gold only samples a few.
- The semantic decision is only as reproducible as the local model. A different
  model, quantisation or runtime can change a verdict even at temperature zero,
  so the recorded model name and digest pin an audit only against that same
  build. The judge runs at temperature zero to be as stable as the runtime
  allows, but bit-for-bit reproducibility is not guaranteed across environments.
- The scope judge reuses the model plumbing that the justification gate needs,
  but scoring the human justification itself with a local model is still separate
  work and is not covered here.
