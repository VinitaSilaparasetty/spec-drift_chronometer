# My code rules

Two lists: what good code looks like, and what makes code look AI-generated.
Each rule says how it's checked: **[Ruff]**, **[mypy]**, **[ai_tells]** (my own checker) or **[me]** (only a human review can catch it).

Official references:
- Python: PEP 8 (style), PEP 257 (docstrings), PEP 484 (type hints) at peps.python.org
- Google Python Style Guide: google.github.io/styleguide/pyguide.html
- Google code review practices: google.github.io/eng-practices/review
- Git commit messages: git-scm.com, "Contributing to a Project" (subject ~50 chars, imperative, blank line, body explains motivation)
- Ruff rule reference: docs.astral.sh/ruff/rules
- AI rules files: docs.continue.dev/customize/rules
- Evidence on AI and quality: DORA 2025 State of AI-assisted Software Development (dora.dev); METR developer productivity studies (metr.org)

Sources: rules marked *(official)* come from PEP 8, PEP 257 and PEP 484 (Python's own standards) or the Google Python Style Guide. The rest is widely shared practitioner opinion: blogs, code-review guides and developer discussions.

---

## Part 1: Good code

### Comments and docstrings
1. **Comments explain why, not what.** The code says what. A comment says why this approach, what constraint forced it, or what would break if it changed. **[ai_tells, me]**
   - Bad: `# Loop over the chunks`
   - Good: `# Recall@k needs every relevant chunk, not just the retrieved ones, so count from the full corpus`
2. **No commented-out code.** Git keeps history. **[Ruff ERA]**
3. **Docstrings on public functions, short and specific** *(official, PEP 257)*: one line saying what it returns or does; add Args/Returns only when not obvious. **[Ruff D]**
4. **No docstrings that just repeat the function name** ("Calculate precision." on `calculate_precision`). **[ai_tells]**

### Names
5. **Names from the problem domain**: `policy_chunks`, `grounded_answer`, not `data`, `result`, `temp`, `helper`, `my_list`. **[ai_tells, me]**
6. **PEP 8 naming** *(official)*: `snake_case` functions and variables, `CapWords` classes, `UPPER_CASE` constants. **[Ruff N]**

### Structure
7. **Small functions that do one thing.** If you need "and" to describe it, split it. **[Ruff C901, PLR0915, me]**
8. **Logic in modules, not notebooks.** Notebooks import and demonstrate. **[me]**
9. **No duplicated blocks**: three similar blocks become one function. **[me]**
10. **Constants for magic numbers**, with a name that says what they mean (`GROUNDEDNESS_THRESHOLD = 0.75`). **[Ruff PLR2004]**

### Errors
11. **Catch specific exceptions only, and only where you can do something.** No `except Exception: pass`, no try/except wrapped around everything. **[Ruff BLE, S110, ai_tells]**
12. **Fail loudly on bad input** with a clear message, not silent defaults. **[me]**

### Types and tests
13. **Type hints on function signatures** *(official, PEP 484)*. **[mypy, Ruff ANN]**
14. **Tests for the logic that matters**, in `tests/`, run by pytest. **[me]**

### Output and config
15. **`logging`, not `print`, in library code.** `print` is fine in a notebook demo. **[Ruff T20 in src/]**
16. **No secrets, project IDs or paths in code**: read them from environment variables (`.env`). **[ai_tells, Ruff S105]**
17. **Imports at the top, sorted, no unused ones** *(official, PEP 8)*. **[Ruff I, F401]**

---

## Part 2: What makes code look AI-generated ("AI slop")

The checker flags 55 patterns in nine groups. The full list, with a fix for each, is in **CODES.md**.

- **Comments:** narrating the code, banners, chatty tutorial voice, chat leftovers, elisions, buzzwords, shouting labels, demo hedges, numbered steps, markdown, too many comments.
- **Docstrings:** repeating the name, "This function...", Args that repeat names, "Returns: None", longer than the code.
- **Names:** generic, over-long, type suffixes.
- **Structure and errors:** blind excepts, pass-through wrappers, empty stubs, sys.path hacks, silenced warnings, lost exception causes.
- **Output, text and config:** emoji, placeholders, dividers, success chatter, typographic characters, hard-coded keys, env vars set in code.
- **Tests:** tests that can't fail, `assert True`, comparing the code with itself, type-only checks, silent skips, swallowed failures, loose tolerances, and expected answers changed alongside the code. See TESTING.md.
- **Notebooks:** emoji and presenter prose in markdown, `__main__` blocks, cells run out of order.
- **Your process (where your work shows):** vague or huge commits; missing tests, design notes, decisions log, `.env.example`, pinned dependencies, or a README section explaining why, trade-offs and limitations.

Still needs your own review **[me]**: whether functions do one thing, duplicated logic, whether the design makes sense, and whether every line is something you can explain.

## Part 3: How to prompt so the output is good from the start

Tell the model the **why and how**, not just the what:
- **Why:** the purpose and constraints ("this runs in a 5-minute demo; reviewers must see grounded vs ungrounded side by side").
- **How:** your rules ("follow CODE_RULES.md: comments only for why, no emoji, logging not print, specific exceptions, type hints, domain names").
- **One piece at a time:** one function or module per request.
- Then run the checks; fix what they flag; do your own edit pass.
