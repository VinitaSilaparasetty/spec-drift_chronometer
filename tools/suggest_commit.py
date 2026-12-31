"""Draft a commit message from the staged diff with a local Ollama model.

Runs as a prepare-commit-msg hook: when you commit without -m, the editor
opens with a suggested subject already filled in. Nothing leaves the laptop:
it only talks to Ollama on 127.0.0.1. If Ollama isn't running, it does nothing.

Manual use:  python tools/suggest_commit.py   (prints a suggestion)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
MODE_FILE = Path(__file__).resolve().parent.parent / ".ai-mode"


def _commit_model() -> str:
    """COMMIT_MODEL wins; otherwise the model tools/ai_mode.py recorded; otherwise the small local one."""
    if os.environ.get("COMMIT_MODEL"):
        return os.environ["COMMIT_MODEL"]
    if MODE_FILE.exists():
        return json.loads(MODE_FILE.read_text(encoding="utf-8")).get("commit_model", "qwen2.5-coder:3b")
    return "qwen2.5-coder:3b"


MODEL = _commit_model()
MAX_DIFF_CHARS = 12_000
TIMEOUT_SECONDS = 90
MAX_SUBJECT = 72  # git-scm.com: aim for ~50, 72 is the hard stop

PROMPT = """You write git commit subjects for a Python project.
Rules:
- One line, imperative mood ("Add", "Fix", "Count"), about 50 characters, never over 72.
- Say what changed in domain terms, specific enough to tell commits apart.
- No emoji, no buzzwords (leverage, robust, seamless, enhance, comprehensive),
  no "This commit", no trailing period, no quotes, no prefix like "feat:".
Reply with the subject line only.

Files changed:
{stat}

Diff:
{diff}
"""

BODY_HINT = (
    "\n# Why did you make this change? Write it on line 3 (a reviewer can't see it in the diff).\n"
    "# Suggested by {model} from the staged diff. Edit freely; lines starting with # are ignored.\n"
)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def staged_changes() -> tuple[str, str]:
    """Return the staged file summary and the staged diff, trimmed for a small model."""
    stat = _git("diff", "--cached", "--stat")
    diff = _git("diff", "--cached", "--unified=2", "--", ".", ":(exclude)*.lock", ":(exclude)*.ipynb")
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n[diff truncated]"
    return stat, diff


def ask_model(prompt: str) -> str | None:
    """Send the prompt to the local Ollama server; None if it isn't reachable."""
    payload = json.dumps({
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 60},
    }).encode()
    request = urllib.request.Request(OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read()).get("response", "")
    except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
        return None


def clean_subject(raw: str) -> str:
    """Keep the first usable line and strip what small models tend to add."""
    lines = [ln.strip() for ln in raw.strip().splitlines() if ln.strip() and not ln.strip().startswith("```")]
    subject = lines[0] if lines else ""
    subject = re.sub(r"^(subject|commit( message)?)\s*:\s*", "", subject, flags=re.I)
    subject = re.sub(r"^(feat|fix|chore|docs|refactor|test|style)(\([^)]*\))?!?:\s*", "", subject, flags=re.I)
    subject = subject.strip("\"'` ").rstrip(".")
    if len(subject) > MAX_SUBJECT:
        subject = subject[:MAX_SUBJECT].rsplit(" ", 1)[0]
    return subject[:1].upper() + subject[1:]


def suggest() -> str | None:
    """Return a suggested subject for the staged changes, or None."""
    stat, diff = staged_changes()
    if not diff.strip():
        return None
    raw = ask_model(PROMPT.format(stat=stat, diff=diff))
    return clean_subject(raw) if raw else None


def main(argv: list[str]) -> int:
    """Hook entry point (args: message file, source) or manual mode (no args)."""
    if not argv:
        subject = suggest()
        print(subject or "No suggestion: nothing staged, or Ollama isn't running.")
        return 0

    message_file = Path(argv[0])
    source = argv[1] if len(argv) > 1 else os.environ.get("PRE_COMMIT_COMMIT_MSG_SOURCE", "")
    # -m, merges, squashes and amends already have a message: leave them alone.
    if source:
        return 0
    subject = suggest()
    if subject:
        existing = message_file.read_text(encoding="utf-8") if message_file.exists() else ""
        message_file.write_text(subject + "\n" + BODY_HINT.format(model=MODEL) + existing, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
