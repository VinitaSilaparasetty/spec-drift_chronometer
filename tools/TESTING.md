# Testing so the AI can't grade its own homework

The problem: if the same AI writes the code and the tests, the tests encode the AI's own assumptions and pass by construction.
The fix is separation of duties: **I decide what correct means. The AI only types it up. Independent tools check the tests.**

---

## Layer 1: I write the expected answers (the specification)

Each function that matters gets a case table in `tests/cases/<name>.csv`, written by me **before** the code:

| case | inputs... | expected | why |
|---|---|---|---|
| short_list | c1 / c1,c2 / k=2 | 0.5 | a list shorter than k counts the gap as a miss |

Rules for my expected answers:
- Work them out **by hand, on paper or in a spreadsheet**, or take them from an **official source** (a paper's worked example, official docs, the regulation text). Never from running the code, never from the AI.
- Cover: the normal case, edges (empty, zero, one item, exactly k), wrong input, and every decision I've made (write the decision in `why`).
- The `why` column is my reasoning, visible in every failure message.

The AI turns the table into pytest code with `load_cases()` (see `testing-template/`). It may not invent expected values.

## Layer 2: the AI can't touch the answers

- **AI rule** (`.continue/rules/my-code-style.md`): never edit `tests/cases/`, never change an expected value, never weaken an assertion to make a test pass. If a case fails, report it.
- **Commit lock (AIT044):** a commit that changes `tests/cases/` *and* `src/` together is blocked. Expected answers change in their own commit, deliberately (`AI_TELLS_CASES_CHANGED=1` to override on purpose).
- **Order in Git:** commit the case table first, the code second. The history shows the spec came before the implementation.

## Layer 3: tools that check the tests themselves

| Tool | What it proves | Free |
|---|---|---|
| **ai_tells.py (AIT060-066)** | No assert-free tests, no `assert True`, no comparing the code with itself, no type-only checks, no silent skips, no swallowed failures, no 10%+ tolerances | yes |
| **pytest-cov** (`pytest --cov=src`) | Which lines no test ever runs | yes |
| **mutmut** (mutation testing) | Plants small bugs in the code and checks a test fails each time. Surviving bugs = weak tests | yes |
| **Hypothesis** (property-based testing) | I state rules that must always hold (precision is between 0 and 1; adding a relevant chunk never lowers recall); it generates hundreds of inputs to try to break them | yes |

Properties are my best defence against AI blind spots: they come from my understanding of the maths, not from examples the AI could have guessed.

## Layer 4: a second opinion, not a second author

If I ask an AI to review tests, use a **different model** from the one that wrote the code (e.g. Gemma 4 reviews what Qwen wrote) and ask it only to find missing cases, never to write expected values. It adds ideas; I decide.

---

## The daily routine

1. Write the case table (and properties) for the next function. Commit: "Add expected precision@k cases".
2. Ask the AI to write the function until `pytest` passes. It may not edit the table.
3. `pytest --cov=src`: add cases for untested lines.
4. Before publishing: Ctrl+Shift+Q then T (task "Mutation test"). Add cases for any surviving mutants. Runs on Windows itself with mutmut 3.10 or later; no WSL or virtual machine needed. Import your code as `from <package> import ...`, never `from src.<package>`: mutmut refuses that.

Proven in this kit: with a planted bug (dividing by list length instead of k), the hand-written `short_list` case failed immediately, while 4 other cases still passed. That is exactly the bug an AI-written test would likely have shared.

## Official references
- pytest: docs.pytest.org (parametrize, approx)
- pytest-cov: pytest-cov.readthedocs.io
- mutmut: mutmut.readthedocs.io
- Hypothesis: hypothesis.readthedocs.io
