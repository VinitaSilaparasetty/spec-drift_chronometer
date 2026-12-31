# Evaluation

The dashboard numbers in the demo come from hand-crafted sample diffs. This file
measures the real drift metric on real public commits, so the project is judged
on how it behaves on code it did not write, not on diffs made to look good.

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
3. Compare against the tokens of the intent specs in `backend/spec_vault/`.
4. `raw` is the share of diff tokens absent from the spec. The score is
   `0.001 + raw * 0.013`, so it lands in `[0.001, 0.014]`.
5. The gate fires when the score is strictly above `DRIFT_THRESHOLD` (0.0075),
   which is `raw` of about 0.5: more than half the diff vocabulary is foreign to
   the spec.

So drift measures lexical novelty of a code change against a prose intent, not
semantic meaning. That distinction is the point of measuring it on real code.

## The data

Real, public commit diffs, committed as fixtures so the run reproduces offline.
Provenance (repo, commit, license) is in `eval/data/PROVENANCE.md`.

- Off-domain: `eval/data/offspec/`. Commits from Flask, Requests, NumPy and
  FastAPI. Real software, but unrelated to the AI-governance vocabulary of the
  intent specs.
- On-domain: `eval/data/onspec/`. Real commits from this repository's own
  history, exported from git. These are the project's own code, so if anything
  should score low against the project's own intent, it is these.
- Crafted: the demo's own `backend/sample_diffs/`, scored for contrast with the
  two real sets.

## What is measured

1. Drift distribution per group (minimum, mean, maximum) and the gate trigger
   rate at the shipped threshold. This says how often the gate would fire on real
   commits.
2. Rank separation between on-domain and off-domain: the share of cross pairs
   where the off-domain commit scores higher. 1.0 would mean the metric always
   ranks foreign code above the project's own.
3. Whether any single threshold cleanly separates the two real groups
   (`max(on-domain) < min(off-domain)`). If the groups overlap, no threshold
   does, and that is reported plainly.
4. The demo-versus-real gap: the crafted sample diffs scored beside the real
   ones, to show what kind of diff actually scores below the threshold.
5. The intent-padding failure mode, quantified. Take one off-domain commit that
   fires the gate, append its novel tokens to the intent text, and re-score. The
   README reports that padding an intent file silences detection; this puts a
   before-and-after number on it.

## Who owns the numbers

Per the sibling project's test kit (see `resume-screening-agent`), the code must
not grade its own scoring.

- The drift scores are produced by the shipped scorer on real public inputs. They
  are facts about the metric, not labels I chose.
- The summary arithmetic I added (trigger rate, mean, rank separation, clean
  threshold) is plain maths with hand-written expected answers in
  `tests/cases/*.csv`, checked by `tests/test_eval_metrics.py`. The expected
  values were worked out by hand, not read back from the code.

## Limitations

- The sample is small and fixed. The numbers describe these commits, not software
  at large. They are evidence about the metric's behaviour, not a benchmark.
- The off-domain projects are still Python web and numerical libraries, so some
  vocabulary (request, response, array) overlaps a web service. They are foreign
  to the governance intent, not random prose.
- This evaluation covers the drift metric only. Scoring the human justification at
  the gate needs a language model. Doing that with a local open model via Ollama,
  and measuring the documented keyword-bypass failure with real scores, is the
  next step and is not covered here.
