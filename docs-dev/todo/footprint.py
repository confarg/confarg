# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Count the code lines of a Python tree, apart from its docstrings, comments and blank lines.

A code line holds at least one token that is neither a comment nor part of a docstring. A
docstring is the string a module, class or function opens with; a comment line is one whose only
token is a comment. The four counts can overlap (a line of code that ends with a comment is a code
line), so they need not add up to the physical count.

Run it on a directory, ``src/confarg`` when none is given::

    uv run python docs-dev/todo/footprint.py [DIR]

It prints one row per module, largest first, then the total. It writes nothing.
"""

from __future__ import annotations

import ast
import io
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SKIPPED = frozenset({tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER})
_DOCUMENTED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Footprint:
    """The line counts of one source text."""

    physical: int
    code: int
    doc: int
    comment: int
    blank: int

    def __add__(self, other: Footprint) -> Footprint:
        """Return the counts of both texts together."""
        return Footprint(
            self.physical + other.physical,
            self.code + other.code,
            self.doc + other.doc,
            self.comment + other.comment,
            self.blank + other.blank,
        )


def _docstring_lines(tree: ast.Module) -> set[int]:
    """Return the line numbers a docstring of *tree* spans."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _DOCUMENTED) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines


def measure(text: str) -> Footprint:
    """Return the line counts of the Python source *text*."""
    doc = _docstring_lines(ast.parse(text))
    comment: set[int] = set()
    code: set[int] = set()
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            comment.add(token.start[0])
        elif token.type not in _SKIPPED:
            code.update(line for line in range(token.start[0], token.end[0] + 1) if line not in doc)
    lines = text.splitlines()
    return Footprint(
        physical=len(lines),
        code=len(code),
        doc=len(doc),
        comment=len(comment - code - doc),
        blank=sum(1 for line in lines if not line.strip()),
    )


def footprints(directory: Path) -> dict[str, Footprint]:
    """Return the counts of every module under *directory*, by its path relative to it."""
    return {
        path.relative_to(directory).as_posix(): measure(path.read_text(encoding="utf-8"))
        for path in sorted(directory.rglob("*.py"))
    }


def main(argv: list[str]) -> int:
    """Print the table for the directory *argv* names, or for ``src/confarg``."""
    directory = Path(argv[0]) if argv else ROOT / "src" / "confarg"
    rows = footprints(directory)
    width = max((len(name) for name in rows), default=5) + 2
    columns = ("physical", "code", "doc", "comment", "blank")
    print("module".ljust(width) + "".join(column.rjust(10) for column in columns))
    total = Footprint(0, 0, 0, 0, 0)
    for name, counts in sorted(rows.items(), key=lambda row: -row[1].physical):
        print(name.ljust(width) + "".join(str(getattr(counts, column)).rjust(10) for column in columns))
        total += counts
    print("TOTAL".ljust(width) + "".join(str(getattr(total, column)).rjust(10) for column in columns))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
