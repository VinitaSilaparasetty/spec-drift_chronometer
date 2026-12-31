"""Fix the AI tells that need no judgment, in place, in .py files.

Fixes: typographic characters (AIT018), divider comment lines (AIT003),
numbered step comments (AIT016), print/log dividers (AIT010) and
"=== Title ===" output headers (AIT031). Everything else stays for you to
fix by hand: run tools/ai_tells.py afterwards to see what is left.

Usage:  python tools/fix_tells.py src tests            (fix)
        python tools/fix_tells.py --check src           (only list what would change)
Exit code 1 when a file was (or would be) changed, like ruff --fix in pre-commit.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import sys
import tokenize
from pathlib import Path

# Built with chr() so this file itself stays plain ASCII.
EM_DASH, EN_DASH = chr(0x2014), chr(0x2013)
PLAIN = {
    chr(0x2192): "->",
    chr(0x2190): "<-",
    chr(0x2022): "-",
    chr(0x2026): "...",
}
DOUBLE_QUOTES = (chr(0x201C), chr(0x201D))
SINGLE_QUOTES = (chr(0x2018), chr(0x2019))

DIVIDER_COMMENT = re.compile(r"^#\s*[=\-*#~_]{4,}\s*$")
NUMBERED_COMMENT = re.compile(r"^(#\s*)\d{1,2}[.)]\s+(?=\w)")
STEP_LABEL = re.compile(r"^(#\s*)(?:step|cell|section|part|phase)\s*\d+\s*[:.)-]?\s+(?=\w)", re.I)
# Python 3.12+ splits f-strings into parts; older versions keep them as one STRING token.
FSTRING_TEXT = getattr(tokenize, "FSTRING_MIDDLE", None)
HEADER_TEXT = re.compile(r"^(\s*)([=\-*#~]{3,})\s*(.*?\w.*?)\s*\2?(\s*)$")
OUTPUT_CALLS = {"print"}
OUTPUT_METHODS = {"debug", "info", "warning", "error", "critical", "exception"}
SKIP_DIRS = {".venv", "venv", ".git", "mutants", "__pycache__"}


def _plain_dashes(text: str) -> str:
    # A dash between digits is a range (1-4); anywhere else it separates two clauses.
    text = re.sub(rf"(?<=\d){EN_DASH}(?=\d)", "-", text)
    text = re.sub(rf"\s*[{EM_DASH}{EN_DASH}]\s*", " - ", text)
    for fancy, plain in PLAIN.items():
        text = text.replace(fancy, plain)
    return text


def _plain_comment(comment: str) -> str:
    text = _plain_dashes(comment)
    for quote in DOUBLE_QUOTES:
        text = text.replace(quote, '"')
    for quote in SINGLE_QUOTES:
        text = text.replace(quote, "'")
    return STEP_LABEL.sub(r"\1", NUMBERED_COMMENT.sub(r"\1", text))


def _ascii_literal(token: str) -> str | None:
    """ASCII version of a string literal, or None when it can't be done safely."""
    prefix = re.match(r"[A-Za-z]*", token).group(0)
    body = token[len(prefix) :]
    delimiter = body[:3] if body[:3] in {'"""', "'''"} else body[:1]
    inner = body[len(delimiter) : len(body) - len(delimiter)]
    raw = "r" in prefix.lower()
    for quotes, plain in ((DOUBLE_QUOTES, '"'), (SINGLE_QUOTES, "'")):
        if not any(q in inner for q in quotes):
            continue
        clash = plain in delimiter and len(delimiter) == 1
        if clash and raw:
            return None  # a raw string can't escape its own quote
        replacement = "\\" + plain if clash else plain
        for quote in quotes:
            inner = inner.replace(quote, replacement)
    return prefix + delimiter + _plain_dashes(inner) + delimiter


def _output_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    callee = node.func
    if isinstance(callee, ast.Name):
        return callee.id in OUTPUT_CALLS
    return isinstance(callee, ast.Attribute) and callee.attr in OUTPUT_METHODS


def _divider_lines(tree: ast.AST) -> set[int]:
    """Lines holding only a print/log call whose whole message is a divider."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Expr) and _output_call(node.value)):
            continue
        call = node.value
        if not call.args or node.lineno != node.end_lineno:
            continue
        first = call.args[0]
        if isinstance(first, ast.BinOp) and isinstance(first.op, ast.Mult):
            first = first.left
        if (
            isinstance(first, ast.Constant)
            and isinstance(first.value, str)
            and first.value.strip()
            and set(first.value.strip()) <= set("=-*#~_")
        ):
            lines.add(node.lineno)
    return lines


def _header_strings(tree: ast.AST) -> set[tuple[int, int]]:
    """Start positions of output-call string arguments shaped like '=== Title ==='."""
    spots: set[tuple[int, int]] = set()
    for node in ast.walk(tree):
        if _output_call(node) and node.args:
            first = node.args[0]
            is_text = isinstance(first, ast.Constant) and isinstance(first.value, str)
            if is_text and HEADER_TEXT.match(first.value):
                spots.add((first.lineno, first.col_offset))
    return spots


def _strip_header(token: str) -> str:
    prefix = re.match(r"[A-Za-z]*", token).group(0)
    body = token[len(prefix) :]
    delimiter = body[:3] if body[:3] in {'"""', "'''"} else body[:1]
    inner = body[len(delimiter) : len(body) - len(delimiter)]
    return prefix + delimiter + HEADER_TEXT.sub(r"\1\3\4", inner) + delimiter


def _collect_edits(
    tokens: list[tokenize.TokenInfo],
    lines: list[str],
    headers: set[tuple[int, int]],
    drop: set[int],
) -> list[tuple[int, int, int, str]]:
    """Edits as (row, start_col, end_col or -1 for multi-line, new_text); adds lines to drop."""
    edits: list[tuple[int, int, int, str]] = []
    for tok in tokens:
        (row, col), (end_row, end_col) = tok.start, tok.end
        is_comment = tok.type == tokenize.COMMENT
        if is_comment and lines[row - 1][:col].strip() == "" and DIVIDER_COMMENT.match(tok.string):
            drop.add(row)
            continue
        new = _replacement(tok, lines, headers)
        if new is not None and new != tok.string:
            edits.append((row, col, end_col if row == end_row else -1, new))
    return edits


def _replacement(
    tok: tokenize.TokenInfo, lines: list[str], headers: set[tuple[int, int]]
) -> str | None:
    (row, col), (end_row, end_col) = tok.start, tok.end
    if tok.type == tokenize.COMMENT:
        return _plain_comment(tok.string)
    if tok.type == tokenize.STRING:
        new = _ascii_literal(tok.string) or tok.string
        return _strip_header(new) if (row, col) in headers else new
    # Only dashes and arrows in f-string text: a quote there could end the f-string early,
    # and "{{" escapes shift positions, so those parts are left alone.
    if tok.type == FSTRING_TEXT and row == end_row and lines[row - 1][col:end_col] == tok.string:
        return _plain_dashes(tok.string)
    return None


def _apply_edits(
    lines: list[str], edits: list[tuple[int, int, int, str]], tokens: list[tokenize.TokenInfo]
) -> list[str]:
    # Right to left, so earlier columns on the same line stay valid.
    for row, col, end_col, new in sorted(edits, reverse=True):
        if end_col == -1:
            start = sum(len(line) for line in lines[: row - 1]) + col
            joined = "".join(lines)
            old_len = len(_token_at(tokens, row, col))
            lines = (joined[:start] + new + joined[start + old_len :]).splitlines(keepends=True)
        else:
            line = lines[row - 1]
            lines[row - 1] = line[:col] + new + line[end_col:]
    return lines


def fix_source(source: str) -> str:
    """Return source with the mechanical AI tells fixed; unchanged if it doesn't parse."""
    try:
        tree = ast.parse(source)
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (SyntaxError, tokenize.TokenError):
        return source
    lines = source.splitlines(keepends=True)
    drop = _divider_lines(tree)
    edits = _collect_edits(tokens, lines, _header_strings(tree), drop)
    lines = _apply_edits(lines, edits, tokens)
    fixed = "".join(line for number, line in enumerate(lines, 1) if number not in drop)
    fixed = re.sub(r"\n{4,}", "\n\n\n", fixed)
    try:
        ast.parse(fixed)
    except SyntaxError:
        return source  # never hand back code that no longer runs
    return fixed


def _token_at(tokens: list[tokenize.TokenInfo], row: int, col: int) -> str:
    return next(t.string for t in tokens if t.start == (row, col))


def _python_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += [p for p in sorted(path.rglob("*.py")) if not SKIP_DIRS & set(p.parts)]
        elif path.suffix == ".py":
            files.append(path)
    return files


def main(argv: list[str] | None = None) -> int:
    """Fix (or with --check, list) files; exit 1 if any file changes."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path, default=[Path("src"), Path("tests")])
    parser.add_argument("--check", action="store_true", help="don't write, only list")
    args = parser.parse_args(argv)

    changed = 0
    for path in _python_files(args.paths):
        source = path.read_text(encoding="utf-8")
        fixed = fix_source(source)
        if fixed != source:
            changed += 1
            if not args.check:
                path.write_text(fixed, encoding="utf-8", newline="")
            print(f"{'would fix' if args.check else 'fixed'}: {path}")
    if changed:
        print(f"{changed} file(s). Run tools/ai_tells.py for what is left to fix by hand.")
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
