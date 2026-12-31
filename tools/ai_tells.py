"""Flag the habits that make Python code look AI-generated.

Ruff covers style and correctness; this covers what LLMs leave behind, plus
the commit and project signals that show a human engineered the work.

Modes (combine freely):
    ai_tells.py FILES_OR_DIRS...      code checks on .py and .ipynb
    ai_tells.py --commit-msg FILE     commit message checks (commit-msg hook)
    ai_tells.py --project ROOT        project-level checks (tests, docs, pins)

Silence one line with `# noqa: AIT0NN` when a pattern is intentional.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

EMOJI = re.compile(
    "[\U0001f300-\U0001faff\u2600-\u27bf\u2b50\u2b55\U0001f000-\U0001f2ff\ufe0f]"
)
TYPOGRAPHIC = re.compile("[\u2014\u2013\u2192\u2190\u2022\u201c\u201d\u2018\u2019\u2026]")
BANNER = re.compile(r"^#\s*([=\-*#~_]{4,}|.*\b(step|cell|section|part|phase)\s*\d+\b)", re.I)
NUMBERED = re.compile(r"^#\s*\d{1,2}[.)]\s+\w")
MARKDOWN_IN_COMMENT = re.compile(r"\*\*[^*]+\*\*|^#{2,}\s*\w")
SHOUTING = re.compile(r"^#\s*(IMPORTANT|NOTE|CRITICAL|WARNING|ATTENTION|NB)\b\s*[:!]")
CHATTY = re.compile(
    r"\b(let'?s|now we|here we|here is|here's|below is|the following|note that|simply|"
    r"feel free|don'?t forget|make sure to|as you can see|go ahead|we will( now)?|"
    r"this will|in this (section|step|cell)|first,? we|next,? we|finally,? we)\b",
    re.I,
)
BUZZWORDS = re.compile(
    r"\b(leverag\w*|utiliz\w*|seamless\w*|robust\w*|comprehensive\w*|powerful|elegant\w*|"
    r"cutting[- ]edge|state[- ]of[- ]the[- ]art|delv\w*|streamlin\w*|harness\w*|"
    r"effortless\w*|meticulous\w*|showcas\w*|empower\w*|unlock\w*|game[- ]chang\w*|"
    r"best practices?|production[- ]ready|world[- ]class|supercharg\w*|blazing\w*)\b",
    re.I,
)
DEMO_HEDGE = re.compile(
    r"\b(for demonstration( purposes)?|for demo purposes|in a real (app|application|"
    r"system|scenario|world)|in production,? you (would|should)|simulat\w+|mock data|"
    r"dummy (data|values?)|placeholder (data|logic|implementation)|for (the sake of )?simplicity)\b",
    re.I,
)
PLACEHOLDER = re.compile(
    r"(replace (this |it )?with your|your[ _-]?(actual[ _-]?)?(api[ _-]?key|project[ _-]?id|"
    r"key|token|bucket)|\bYOUR_[A-Z_]+|<your[^>]*>|insert[ ]your)",  # noqa: AIT005
    re.I,
)
CHANGE_MARKER = re.compile(r"(\u2190|<-{1,2}\s|\b(fixed|updated|changed|added|new|modified)\s*[:!])", re.I)
ELISION = re.compile(
    r"(rest of (the )?(code|file|function)|existing code|unchanged|same as before|"
    r"your code here|\.\.\.\s*(code|rest))",
    re.I,
)
STUB_TODO = re.compile(r"\bTODO\b\s*:?\s*(implement|add|fill|complete|write)\b", re.I)
SECRET = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z\-]{20,}|"
    r"ghp_[0-9A-Za-z]{20,}|\b[a-z]+-[a-z]+-\d{6}\b)"
)
NARRATING_VERBS = re.compile(
    r"^#\s*(import|define|create|initiali[sz]e|loop( over| through)?|iterate|print|return|"
    r"call|set|get|load|save|check if|add|append|calculate|compute|convert|update|increment)\b",
    re.I,
)
DOC_OPENER = re.compile(r"^(this|the) (function|method|class|module|script)\b|^a (function|helper|class) (that|to|which)\b", re.I)
SUCCESS_CHATTER = re.compile(r"\b(successfully|completed successfully|all set|all done|done!|ready!|great!|awesome)", re.I)
HEADER_STRING = re.compile(r"^\s*([=\-*#~]{3,}).*\w.*\1\s*$|^\s*[=\-*#~]{3,}\s*\w")
TYPE_SUFFIX = re.compile(r"_(list|dict|str|string|int|float|obj|object|array|tuple|set)$")
NOQA = re.compile(r"#\s*noqa:\s*([A-Z0-9, ]+)")

GENERIC_NAMES = {
    "result", "results", "data", "output", "outputs", "temp", "tmp", "res", "ret", "helper",
    "helpers", "foo", "bar", "baz", "obj", "val", "value", "values", "stuff", "thing", "things",
    "info", "my_list", "my_dict", "my_var", "my_func", "do_stuff", "do_something", "func",
    "process", "process_data", "handle", "handle_data", "handler", "manager", "util", "utils",
    "main_function", "new_list", "final_result", "final_output", "input_data", "output_data",
    "response_data", "processed_data", "the_data",
}
LONG_NAME = 32
VAGUE_COMMIT = re.compile(
    r"^(update[sd]?|fix(e[sd])?|changes?|wip|misc|stuff|minor|cleanup|clean up|refactor(ed)?|"
    r"tweaks?|edits?|add files via upload|final( version)?|done|test(ing)?|commit|save|"
    r"more changes|small fix|bug ?fix|improvements?|update [\w./-]+)\.?$",
    re.I,
)
BIG_COMMIT_LINES = 400
COMMENT_DENSITY = 0.5
MIN_CODE_LINES_FOR_DENSITY = 8


@dataclass
class Finding:
    """One flagged location."""

    where: str
    line: int
    code: str
    message: str


def _suppressed(source_line: str, code: str) -> bool:
    match = NOQA.search(source_line)
    return bool(match and code in match.group(1))


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z_]{3,}", text)}


def _string_parts(node: ast.AST) -> list[str]:
    """Literal text inside a str constant or f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
    return []


def _is_output_call(node: ast.Call) -> bool:
    callee = node.func
    if isinstance(callee, ast.Name):
        return callee.id == "print"
    if isinstance(callee, ast.Attribute):
        return callee.attr in {"info", "debug", "warning", "error", "critical", "success", "write"}
    return False


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _check_name(name: str, line: int, kind: str, add) -> None:
    if name in GENERIC_NAMES:
        add(line, "AIT008", f"generic {kind} name '{name}'")
    if len(name) > LONG_NAME and not name.startswith("test_"):
        add(line, "AIT023", f"{kind} name longer than {LONG_NAME} characters: '{name}'")
    if TYPE_SUFFIX.search(name) and not name.startswith(("as_", "to_", "from_", "parse_")):
        add(line, "AIT024", f"{kind} name ends in its type: '{name}'")


def _line_checks(lines: list[str], add) -> None:
    for number, text in enumerate(lines, start=1):
        if EMOJI.search(text):
            add(number, "AIT001", "emoji in code or output")
        if PLACEHOLDER.search(text):
            add(number, "AIT005", "leftover placeholder text")
        if SECRET.search(text):
            add(number, "AIT011", "hard-coded key or project ID: read it from the environment")
        if TYPOGRAPHIC.search(text):
            add(number, "AIT018", "typographic character (em dash, arrow, curly quote, bullet, ellipsis)")


def _comment_checks(source: str, lines: list[str], add) -> None:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return
    comment_lines = 0
    for tok in tokens:
        if tok.type != tokenize.COMMENT or NOQA.match(tok.string):
            continue
        line = tok.start[0]
        comment = tok.string
        own_line = lines[line - 1].lstrip().startswith("#")
        comment_lines += own_line
        if comment.startswith("#!") or "type:" in comment or "pragma" in comment:
            continue
        if BANNER.search(comment):
            add(line, "AIT003", "section banner or step label")
        if CHATTY.search(comment):
            add(line, "AIT004", "chatty, tutorial-style comment")
        if CHANGE_MARKER.search(comment):
            add(line, "AIT006", "leftover change marker from a chat session")
        if ELISION.search(comment):
            add(line, "AIT012", "elision marker ('rest of code unchanged'): code is incomplete")
        if BUZZWORDS.search(comment):
            add(line, "AIT013", "marketing buzzword in a comment")
        if SHOUTING.search(comment):
            add(line, "AIT014", "shouting label (IMPORTANT:, NOTE:): just say it")
        if DEMO_HEDGE.search(comment):
            add(line, "AIT015", "demo/simulation hedge: build it for real or say what's simplified and why")
        if NUMBERED.search(comment):
            add(line, "AIT016", "numbered step comment: split into named functions instead")
        if MARKDOWN_IN_COMMENT.search(comment):
            add(line, "AIT017", "markdown formatting in a code comment")
        if STUB_TODO.search(comment):
            add(line, "AIT026", "unfinished TODO stub")
        next_code = lines[line] if own_line and line < len(lines) else lines[line - 1].split("#")[0]
        words = _words(comment)
        if words and len(words) <= 6:
            overlap = len(words & _words(next_code)) / len(words)
            if overlap >= 0.5 or NARRATING_VERBS.match(comment):
                add(line, "AIT002", "comment says what the code does: explain why, or delete it")

    code_lines = sum(1 for ln in lines if ln.strip() and not ln.lstrip().startswith("#"))
    if code_lines >= MIN_CODE_LINES_FOR_DENSITY and comment_lines / code_lines > COMMENT_DENSITY:
        add(1, "AIT019", f"{comment_lines} comment lines for {code_lines} code lines: too much narration")


def _docstring_checks(node: ast.AST, add) -> None:
    doc = ast.get_docstring(node)
    if not doc:
        return
    line = getattr(node, "lineno", 1)
    first = doc.strip().splitlines()[0]
    if DOC_OPENER.search(first):
        add(line, "AIT020", "docstring opens with 'This function...': start with what it returns or does")
    if BUZZWORDS.search(doc):
        add(line, "AIT013", "marketing buzzword in a docstring")
    if CHATTY.search(doc):
        add(line, "AIT004", "chatty, tutorial-style docstring")
    if DEMO_HEDGE.search(doc):
        add(line, "AIT015", "demo/simulation hedge in a docstring")
    if re.search(r"Returns?:\s*\n\s*None\.?\s*(\n|$)", doc):
        add(line, "AIT022", "boilerplate 'Returns: None'")
    for arg_line in re.findall(r"^[ \t]*(\w+)[ \t]*(?:\([^)]*\))?:[ \t]*(.+)$", doc, re.M):
        name, desc = arg_line
        desc_words = _words(desc) - {"the", "and", "for", "given", "input", "value"}
        if name.lower() not in {"args", "returns", "raises", "yields", "example", "examples", "note"} and (
            not desc_words or desc_words <= set(name.lower().split("_"))
        ):
            add(line, "AIT021", f"docstring entry for '{name}' only repeats its name")
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        body = node.body[1:]
        if len(doc.strip().splitlines()) > 3 and len(body) <= 2:
            add(line, "AIT007", "docstring is longer than the function")
        elif len(doc.strip().splitlines()) == 1:
            first_words = _words(first) - {"the", "and", "for", "function", "this"}
            if first_words and first_words <= set(node.name.lower().split("_")):
                add(line, "AIT007", "docstring only repeats the function name")


def _function_checks(node: ast.FunctionDef | ast.AsyncFunctionDef, add) -> None:
    _check_name(node.name, node.lineno, "function", add)
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if arg.arg not in {"self", "cls"}:
            _check_name(arg.arg, arg.lineno, "parameter", add)

    decorators = {_dotted(d.func if isinstance(d, ast.Call) else d).split(".")[-1] for d in node.decorator_list}
    body = node.body[1:] if ast.get_docstring(node) else node.body
    abstract = decorators & {"abstractmethod", "overload"}
    if body and not abstract and all(
        isinstance(s, ast.Pass)
        or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis)
        or (isinstance(s, ast.Raise) and "NotImplementedError" in ast.dump(s))
        for s in body
    ):
        add(node.lineno, "AIT026", f"'{node.name}' is an empty stub")

    params = [a.arg for a in node.args.args if a.arg not in {"self", "cls"}]
    if (
        not node.decorator_list
        and len(body) == 1
        and isinstance(body[0], ast.Return)
        and isinstance(body[0].value, ast.Call)
        and not body[0].value.keywords
        and [_dotted(a) for a in body[0].value.args] == params
        and params
    ):
        add(node.lineno, "AIT025", f"'{node.name}' only passes its arguments through: call the target directly")


def _ast_checks(tree: ast.AST, add) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _function_checks(node, add)
            _docstring_checks(node, add)
        elif isinstance(node, (ast.ClassDef, ast.Module)):
            _docstring_checks(node, add)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    _check_name(target.id, node.lineno, "variable", add)
                if (
                    isinstance(target, ast.Subscript)
                    and _dotted(target.value) == "os.environ"
                    and isinstance(node.value, ast.Constant)
                ):
                    add(node.lineno, "AIT032", "environment variable set in code: put it in .env")
        elif isinstance(node, ast.ExceptHandler):
            broad = node.type is None or _dotted(node.type) in {"Exception", "BaseException"}
            only_reports = all(
                isinstance(s, ast.Pass)
                or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and _is_output_call(s.value))
                for s in node.body
            )
            if broad and only_reports:
                add(node.lineno, "AIT009", "broad except that only prints or passes: catch a specific error")
            for s in node.body:
                if isinstance(s, ast.Raise) and s.cause is None and isinstance(s.exc, ast.Call):
                    if _dotted(s.exc.func) in {"Exception", "RuntimeError"}:
                        add(s.lineno, "AIT029", "re-raises a generic exception without 'from': the original error is lost")
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in {"sys.path.append", "sys.path.insert"}:
                add(node.lineno, "AIT027", "sys.path hack: install the package (uv/pip -e .) instead")
            if name in {"warnings.filterwarnings", "warnings.simplefilter"} and any(
                isinstance(a, ast.Constant) and a.value == "ignore" for a in node.args
            ):
                add(node.lineno, "AIT028", "all warnings silenced: fix or filter the specific warning")
            if _is_output_call(node) and node.args:
                first = node.args[0]
                if (
                    isinstance(first, ast.BinOp)
                    and isinstance(first.op, ast.Mult)
                    and isinstance(first.left, ast.Constant)
                    and isinstance(first.left.value, str)
                    and set(first.left.value) <= set("=-*#~_")
                ):
                    add(node.lineno, "AIT010", "decorative print divider")
                for text in _string_parts(first):
                    if len(text.strip()) >= 4 and set(text.strip()) <= set("=-*#~_"):
                        add(node.lineno, "AIT010", "decorative print divider")
                    elif HEADER_STRING.search(text):
                        add(node.lineno, "AIT031", "decorative header in output text")
                    if SUCCESS_CHATTER.search(text):
                        add(node.lineno, "AIT030", "success chatter in output ('Successfully...', 'Done!')")


WEAK_ONLY_CHECKS = {"isinstance", "callable", "hasattr", "len"}


def _is_test_file(where: str) -> bool:
    name = Path(where.split("[")[0]).name
    return name.startswith("test_") or name.endswith("_test.py") or "tests" in Path(where).parts


def _asserts_in(test_fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.Assert]:
    return [n for n in ast.walk(test_fn) if isinstance(n, ast.Assert)]


def _uses_pytest_raises(test_fn: ast.AST) -> bool:
    return any(
        isinstance(n, ast.withitem) and _dotted(getattr(n.context_expr, "func", n.context_expr)).endswith("raises")
        for n in ast.walk(test_fn)
    )


def _is_weak_assert(test: ast.expr) -> bool:
    """True when an assertion only checks existence or type, not a value."""
    if isinstance(test, ast.Call) and _dotted(test.func) in WEAK_ONLY_CHECKS:
        return True
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        right = test.comparators[0]
        if isinstance(test.ops[0], ast.IsNot) and isinstance(right, ast.Constant) and right.value is None:
            return True
        if (
            isinstance(test.ops[0], (ast.Gt, ast.GtE))
            and isinstance(test.left, ast.Call)
            and _dotted(test.left.func) == "len"
            and isinstance(right, ast.Constant)
            and right.value in (0, 1)
        ):
            return True
    return isinstance(test, ast.Name)


def _test_checks(tree: ast.AST, add) -> None:
    """Flag tests that can't fail or don't check a real value."""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test"):
            continue
        asserts = _asserts_in(node)
        if not asserts and not _uses_pytest_raises(node):
            add(node.lineno, "AIT060", f"'{node.name}' has no assert: it can't fail")
            continue
        for a in asserts:
            if isinstance(a.test, ast.Constant) and a.test.value:
                add(a.lineno, "AIT061", "assert on a constant: always passes")
            if (
                isinstance(a.test, ast.Compare)
                and len(a.test.comparators) == 1
                and isinstance(a.test.left, ast.Call)
                and isinstance(a.test.comparators[0], ast.Call)
                and _dotted(a.test.left.func) == _dotted(a.test.comparators[0].func)
            ):
                add(a.lineno, "AIT062", "expected value comes from the code under test: use a known answer")
        if asserts and all(_is_weak_assert(a.test) for a in asserts):
            add(node.lineno, "AIT065", f"'{node.name}' only checks type/existence, never a value")
        for deco in node.decorator_list:
            target = deco.func if isinstance(deco, ast.Call) else deco
            if _dotted(target).endswith((".skip", ".xfail")) and not (
                isinstance(deco, ast.Call) and (deco.args or deco.keywords)
            ):
                add(node.lineno, "AIT063", "skip/xfail without a reason")
        for handler in (n for n in ast.walk(node) if isinstance(n, ast.ExceptHandler)):
            if all(isinstance(s, ast.Pass) for s in handler.body):
                add(handler.lineno, "AIT064", "test swallows exceptions: failures are hidden")
        for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
            if _dotted(call.func) in {"pytest.approx"} and any(
                kw.arg in {"rel", "abs"} and isinstance(kw.value, ast.Constant) and kw.value.value >= 0.1
                for kw in call.keywords
            ):
                add(call.lineno, "AIT066", "tolerance of 10% or more: the test barely checks the value")


def check_source(source: str, where: str, *, notebook: bool = False) -> list[Finding]:
    """Return every AI tell found in one block of Python source."""
    lines = source.splitlines()
    findings: list[Finding] = []

    def add(line: int, code: str, message: str) -> None:
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        if not _suppressed(text, code):
            findings.append(Finding(where, line, code, message))

    _line_checks(lines, add)
    _comment_checks(source, lines, add)
    if notebook and re.search(r"__name__\s*==\s*['\"]__main__['\"]", source):
        line = next(i for i, ln in enumerate(lines, 1) if "__main__" in ln)
        add(line, "AIT035", "'if __name__ == \"__main__\"' inside a notebook cell")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return findings
    _ast_checks(tree, add)
    if _is_test_file(where):
        _test_checks(tree, add)
    return findings


NOTEBOOK_PROSE = re.compile(
    r"\b(talking track|cheat ?sheet|presenter notes?|speaker notes?|in this notebook,? we|"
    r"let'?s|we will (now )?|as you can see|congratulations|you have successfully|"
    r"wrapping up|without further ado|buckle up|dive (in|into))\b",
    re.I,
)


def check_notebook(path: Path) -> list[Finding]:
    """Check code cells, markdown cells and run order of one notebook."""
    notebook = json.loads(path.read_text(encoding="utf-8"))
    findings: list[Finding] = []
    counts: list[tuple[int, int]] = []
    for index, cell in enumerate(notebook.get("cells", []), start=1):
        where = f"{path}[cell {index}]"
        text = cell.get("source", "")
        text = "".join(text) if isinstance(text, list) else text
        if cell.get("cell_type") == "markdown":
            for number, line in enumerate(text.splitlines(), start=1):
                if EMOJI.search(line):
                    findings.append(Finding(where, number, "AIT033", "emoji in a markdown cell"))
                if NOTEBOOK_PROSE.search(line) or BUZZWORDS.search(line):
                    findings.append(Finding(where, number, "AIT034", "presenter/tutorial or marketing prose in a markdown cell"))
            continue
        if cell.get("cell_type") != "code":
            continue
        if cell.get("execution_count"):
            counts.append((index, cell["execution_count"]))
        # Shell and magic lines aren't Python; blank them so line numbers stay true.
        cleaned = "\n".join("" if ln.lstrip().startswith(("!", "%")) else ln for ln in text.splitlines())
        findings += check_source(cleaned, where, notebook=True)
    for (_, before), (index, after) in zip(counts, counts[1:]):
        if after <= before:
            findings.append(Finding(f"{path}[cell {index}]", 1, "AIT036", "cells were run out of order: restart and run all before committing"))
            break
    return findings


def _staged_line_count() -> int | None:
    try:
        out = subprocess.run(
            ["git", "diff", "--cached", "--numstat"], capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    total = 0
    for row in out.splitlines():
        added, deleted, name = (row.split("\t") + ["", ""])[:3]
        if name.endswith(".lock"):
            continue  # written by the package manager, not by you
        total += int(added) if added.isdigit() else 0
        total += int(deleted) if deleted.isdigit() else 0
    return total


def _has_head() -> bool:
    try:
        subprocess.run(["git", "rev-parse", "--verify", "HEAD"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def check_commit_message(path: Path) -> list[Finding]:
    """Check a commit message file, as written by git for the commit-msg hook."""
    where = f"commit message ({path.name})"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    subject = next((ln.strip() for ln in lines if ln.strip()), "")
    findings: list[Finding] = []
    first_commit = not _has_head()
    if VAGUE_COMMIT.match(subject) and not (first_commit and re.match(r"(?i)initial commit", subject)):
        findings.append(Finding(where, 1, "AIT040", f"vague subject '{subject}': say what changed and why"))
    if len(subject) < 12 and not first_commit:
        findings.append(Finding(where, 1, "AIT041", "subject under 12 characters"))
    whole = "\n".join(lines)
    if EMOJI.search(whole) or BUZZWORDS.search(whole) or re.search(r"(?i)\bthis (commit|pr)\b", whole):
        findings.append(Finding(where, 1, "AIT042", "emoji, buzzwords or 'This commit...' in the message"))
    try:
        staged_files = subprocess.run(
            ["git", "diff", "--cached", "--name-only"], capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        staged_files = []
    cases_changed = [f for f in staged_files if f.startswith("tests/cases/")]
    code_changed = [f for f in staged_files if f.startswith("src/")]
    if cases_changed and code_changed and not os.environ.get("AI_TELLS_CASES_CHANGED"):
        findings.append(Finding(
            where, 1, "AIT044",
            "expected answers (tests/cases/) changed in the same commit as src/: commit them separately, "
            "or set AI_TELLS_CASES_CHANGED=1 if you changed them on purpose",
        ))
    staged = _staged_line_count()
    if staged and staged > BIG_COMMIT_LINES and not os.environ.get("AI_TELLS_ALLOW_BIG"):
        findings.append(Finding(
            where, 1, "AIT043",
            f"{staged} lines in one commit: split it into smaller steps "
            "(or set AI_TELLS_ALLOW_BIG=1 for a deliberate big change)",
        ))
    return findings


def check_project(root: Path) -> list[Finding]:
    """Check that the repo shows the engineering around the code."""
    where = f"project ({root.resolve().name})"
    findings: list[Finding] = []
    skip = {".venv", "venv", ".git", "node_modules", "__pycache__"}
    files = [p for p in root.rglob("*") if p.is_file() and not skip & set(p.parts)]
    names = {p.name for p in files}

    if not any(re.match(r"test_.*\.py$|.*_test\.py$", n) for n in names):
        findings.append(Finding(where, 1, "AIT050", "no tests (tests/test_*.py)"))
    readme = root / "README.md"
    if not readme.exists():
        findings.append(Finding(where, 1, "AIT051", "no README.md"))
    else:
        text = readme.read_text(encoding="utf-8", errors="replace")
        if len(EMOJI.findall(text)) >= 3 or len(BUZZWORDS.findall(text)) >= 3:
            findings.append(Finding(str(readme), 1, "AIT055", "README reads like AI marketing (emoji headings, buzzwords)"))
        if not re.search(r"(?im)^#+\s*(why|design|decisions?|how it works|trade-?offs|limitations)", text):
            findings.append(Finding(str(readme), 1, "AIT056", "README has no why/design/trade-offs/limitations section"))
    if not {"DESIGN.md", "DECISIONS.md"} & names:
        findings.append(Finding(where, 1, "AIT052", "no DESIGN.md or DECISIONS.md"))
    gitignore = root / ".gitignore"
    ignored = gitignore.read_text(encoding="utf-8", errors="replace") if gitignore.exists() else ""
    if (root / ".env").exists() and ".env" not in ignored:
        findings.append(Finding(where, 1, "AIT053", ".env exists but isn't in .gitignore: secrets could be committed"))
    uses_env = any(
        p.suffix in {".py", ".ipynb"} and re.search(r"os\.(environ|getenv)", p.read_text(encoding="utf-8", errors="replace"))
        for p in files
    )
    if uses_env and ".env.example" not in names:
        findings.append(Finding(where, 1, "AIT053", "code reads environment variables but there's no .env.example"))
    pinned = {"uv.lock", "poetry.lock", "pdm.lock"} & names or any(
        n.startswith("requirements") and n.endswith(".txt")
        and "==" in (next(p for p in files if p.name == n)).read_text(encoding="utf-8", errors="replace")
        for n in names
    )
    if not pinned:
        findings.append(Finding(where, 1, "AIT054", "dependencies not pinned (no lock file or == versions)"))
    return findings


def check_path(path: Path) -> list[Finding]:
    """Check one .py or .ipynb file."""
    if path.suffix == ".ipynb":
        return check_notebook(path)
    return check_source(path.read_text(encoding="utf-8"), str(path))


def main(argv: list[str] | None = None) -> int:
    """Run the requested checks; exit 1 if anything is flagged."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--commit-msg", type=Path)
    parser.add_argument("--project", type=Path)
    args = parser.parse_args(argv)

    findings: list[Finding] = []
    for target in args.paths:
        if target.is_dir():
            for p in sorted(target.rglob("*")):
                if p.suffix in {".py", ".ipynb"} and not {".venv", "venv", ".git"} & set(p.parts):
                    findings += check_path(p)
        elif target.suffix in {".py", ".ipynb"}:
            findings += check_path(target)
    if args.commit_msg:
        findings += check_commit_message(args.commit_msg)
    if args.project:
        findings += check_project(args.project)

    findings.sort(key=lambda f: (f.where, f.line, f.code))
    for f in findings:
        print(f"{f.where}:{f.line}: {f.code} {f.message}")
    if findings:
        print(f"\n{len(findings)} issue(s). Rules and fixes: CODE_RULES.md")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
