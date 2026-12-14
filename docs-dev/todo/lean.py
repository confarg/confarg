# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Check that the documentation keeps to three of its writing rules a pattern can test.

A ticket ID names work a reader of the code or of the user docs cannot look up, bold shouts
where a sentence's order should carry the weight, and a version-control command ties the
documentation to one tool. The script fails on:

    a ticket ID          in src/, docs/, examples/, README.md, docs-dev/architecture/ outside design-decisions/
    bold                 in the Markdown of the same places, outside code spans and fenced blocks
    a VCS command        in any Markdown file, and in the Python of src/, tests/, examples/, docs-dev/

A ticket ID is ``BUG-``, ``FEAT-``, ``REF-`` or ``Q-`` then digits. A VCS command is ``git`` or
``jj`` then one of their subcommands, wherever it is written, code spans included.

pre-commit passes it the files of a commit; run alone, it sweeps the tree::

    uv run python docs-dev/todo/lean.py [FILE ...]

It exits non-zero and lists every line that breaks a rule. It writes nothing.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: The places swept when no file is given; the agent-facing files are not among them.
SWEPT = ("README.md", "src", "docs", "examples", "tests", "docs-dev")
#: Where neither a ticket ID nor bold is written.
_LEAN = re.compile(r"^(src/|docs/|examples/|README\.md$|docs-dev/architecture/(?!design-decisions/))")
#: Where a VCS command is looked for in Python.
_PYTHON = re.compile(r"^(src|tests|examples|docs-dev)/.*\.py$")
_TICKET = re.compile(r"\b(?:BUG|FEAT|REF|Q)-\d+\b")
_VCS = re.compile(
    r"\b(?:git|jj)\s+(?:abandon|absorb|add|blame|bookmark|branch|checkout|clone|commit|config|describe|diff|edit"
    r"|evolog|fetch|file|grep|init|log|ls-files|merge|new|op|pull|push|rebase|reset|restore|rev-parse|show"
    r"|split|squash|st|stash|status|tag|workspace|worktree)\b",
)
# `x` and ``a`b`` are each one span: the closing run of backticks is as long as the opening one.
_SPAN = re.compile(r"(`+).+?\1")
_BOLD = re.compile(r"\*\*(?=\S).+?(?<=\S)\*\*")
# Any indent: a fenced block sits four spaces deep inside an admonition or a content tab.
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


def _bold_lines(text: str) -> list[int]:
    """Number the lines of a Markdown text holding bold outside a code span or a fenced block.

    A fence closes as CommonMark closes it: on a run of its own character at least as long as the
    opening run, with nothing after it.
    """
    found, opening = [], ""
    for number, line in enumerate(text.splitlines(), 1):
        fence = _FENCE.match(line)
        if opening:
            if (
                fence
                and fence.group(1)[0] == opening[0]
                and len(fence.group(1)) >= len(opening)
                and not fence.group(2).strip()
            ):
                opening = ""
            continue
        if fence and not (fence.group(1)[0] == "`" and "`" in fence.group(2)):
            opening = fence.group(1)
            continue
        if _BOLD.search(_SPAN.sub("", line)):
            found.append(number)
    return found


def check(relative: str, text: str) -> list[str]:
    """List the rules a file, named by its path from the root, breaks, one line each."""
    errors = []
    lines = list(enumerate(text.splitlines(), 1))
    markdown = relative.endswith(".md")
    if _LEAN.match(relative):
        errors += [f"{relative}:{number}: cites {ticket}" for number, line in lines for ticket in _TICKET.findall(line)]
        if markdown:
            errors += [f"{relative}:{number}: bold" for number in _bold_lines(text)]
    if markdown or _PYTHON.match(relative):
        errors += [
            f"{relative}:{number}: gives the VCS command `{command.group(0)}`"
            for number, line in lines
            for command in _VCS.finditer(line)
        ]
    return errors


def _files(argv: list[str]) -> list[Path]:
    """The files given, or every file of the swept places; a cache or a hidden folder is skipped in either."""
    if argv:
        return [Path(name).resolve() for name in argv]
    found = []
    for place in SWEPT:
        path = ROOT / place
        found += [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    return found


def main(argv: list[str]) -> int:
    """List every line that breaks a rule, and fail if there is one."""
    errors, swept = [], 0
    for path in _files(argv):
        relative = path.relative_to(ROOT).as_posix()
        if any(part.startswith(".") or part == "__pycache__" for part in path.relative_to(ROOT).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        swept += 1
        errors += check(relative, text)
    for error in errors:
        print(f"error: {error}")
    if not errors:
        print(f"{swept} file(s) swept, no ticket ID, bold or VCS command where none belongs")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
