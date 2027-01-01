# AI-tells checker: all codes

Run: `python tools/ai_tells.py src notebooks --project .`
Silence one intentional line: add `# noqa: AIT0NN` at its end.

## Comments
| Code | Flags | Fix |
|---|---|---|
| AIT002 | Comment says *what* the code does | Say *why*, or delete it |
| AIT003 | Banners and step labels (`# ===`, `Step 1`, `Cell 3`) | Use functions and module names for structure |
| AIT004 | Chatty, tutorial wording ("Let's", "Now we", "Here is", "Note that", "Simply") | Plain statement of the reason |
| AIT006 | Chat change markers ("← new", "Fixed:", "Updated:") | Delete; Git records changes |
| AIT012 | Elision markers ("rest of code unchanged", "your code here") | The code is incomplete: finish it |
| AIT013 | Marketing buzzwords (leverage, robust, seamless, comprehensive, delve, cutting-edge...) | Concrete words |
| AIT014 | Shouting labels (IMPORTANT:, NOTE:, CRITICAL:) | Just say it |
| AIT015 | Demo hedges ("for demonstration", "in a real app", "simulate", "mock data") | Build it for real, or state what's simplified and why |
| AIT016 | Numbered step comments (`# 1.`, `# 2)`) | Split into named functions |
| AIT017 | Markdown in comments (`**bold**`, `## heading`) | Plain text |
| AIT019 | More than 1 comment line per 2 code lines | Cut narration |

## Docstrings
| Code | Flags | Fix |
|---|---|---|
| AIT007 | Docstring repeats the function name, or is longer than the function | One specific line |
| AIT020 | Opens with "This function / This method / A helper that" | Start with what it returns or does |
| AIT021 | Args entry that only repeats the name ("x: The x.") | Say what it means, units, constraints |
| AIT022 | Boilerplate "Returns: None" | Delete |

## Names
| Code | Flags | Fix |
|---|---|---|
| AIT008 | Generic names (data, result, helper, process_data, utils...) | Domain names |
| AIT023 | Names longer than 32 characters | Shorter, precise |
| AIT024 | Type suffixes (chunk_list, config_dict) | Plural or domain name (chunks, config) |

## Structure and errors
| Code | Flags | Fix |
|---|---|---|
| AIT009 | `except Exception` that only prints or passes | Catch the specific error you can handle |
| AIT025 | Function that only passes its arguments through | Call the target directly |
| AIT026 | Empty stubs and "TODO: implement" | Finish or remove |
| AIT027 | `sys.path.append` hacks | Install the package (`uv pip install -e .`) |
| AIT028 | All warnings silenced | Fix or filter the specific warning |
| AIT029 | Re-raising a generic Exception without `from` | `raise SpecificError(...) from err` |

## Output, text and config
| Code | Flags | Fix |
|---|---|---|
| AIT001 | Emoji anywhere in code or output | Remove |
| AIT005 | Placeholders ("replace with your key", YOUR_API_KEY) | Read from environment |
| AIT010 | Decorative dividers (`print("=" * 60)`) | Remove; use logging |
| AIT011 | Hard-coded keys or project IDs | `.env` + `os.environ` |
| AIT018 | Typographic characters (em dash, →, curly quotes, •, …) | Plain ASCII |
| AIT030 | Success chatter ("Successfully...", "Done!") | Log facts (counts, timings) or nothing |
| AIT031 | Decorative header strings ("=== Results ===") | Remove |
| AIT032 | Environment variables set in code | Put them in `.env` |

## Notebooks
| Code | Flags | Fix |
|---|---|---|
| AIT033 | Emoji in markdown cells | Remove |
| AIT034 | Presenter/tutorial/marketing prose ("talking track", "in this notebook we will", "let's") | Short, factual markdown; move narrative to the article |
| AIT035 | `if __name__ == "__main__"` in a notebook | Remove; that belongs in scripts |
| AIT036 | Cells run out of order | Restart and run all before committing |

## Commits (commit-msg hook)
| Code | Flags | Fix |
|---|---|---|
| AIT040 | Vague subject (fix, update, changes, wip, "Add files via upload") | Say what changed and why |
| AIT041 | Subject under 12 characters | Be specific |
| AIT042 | Emoji, buzzwords, "This commit..." | Plain imperative subject |
| AIT044 | Expected answers (`tests/cases/`) changed in the same commit as `src/` | Commit them separately (`AI_TELLS_CASES_CHANGED=1` if deliberate) |
| AIT043 | More than 400 changed lines in one commit | Split into steps (`AI_TELLS_ALLOW_BIG=1` for deliberate cases) |

## Tests (files named test_*.py or in tests/)
| Code | Flags | Fix |
|---|---|---|
| AIT060 | Test with no assert | Assert a concrete expected value |
| AIT061 | `assert True` or another constant | Assert something that can fail |
| AIT062 | Expected value computed by the code under test | Use a known answer from your case table |
| AIT063 | skip/xfail without a reason | Give the reason, or fix the test |
| AIT064 | Test swallows exceptions | Let failures fail; use `pytest.raises` for expected errors |
| AIT065 | Test only checks type or existence | Check the actual value |
| AIT066 | `pytest.approx` tolerance of 10% or more | Tighten it to what the maths justifies |

## Project (pre-push hook)
| Code | Flags | Fix |
|---|---|---|
| AIT050 | No tests | Add `tests/test_*.py` |
| AIT051 | No README.md | Write one, in your voice |
| AIT052 | No DESIGN.md or DECISIONS.md | Record your design and decisions |
| AIT053 | `.env` not git-ignored, or no `.env.example` | Ignore `.env`; commit `.env.example` |
| AIT054 | Dependencies not pinned | `uv lock` or `==` pins |
| AIT055 | README reads like AI marketing | Plain, specific language |
| AIT056 | README has no Why / Design / Trade-offs / Limitations section | Add one: this is where your thinking shows |

## Also enforced by Ruff and mypy (see pyproject.toml)
Unused imports and variables, PEP 8 layout and naming, import order, commented-out code (ERA), blind except (BLE),
security issues (S), print in library code (T20), complexity (C90, PLR), magic numbers (PLR2004), docstring format (D),
modern syntax (UP), likely bugs (B), needless complexity (SIM), missing type hints (ANN, mypy).
