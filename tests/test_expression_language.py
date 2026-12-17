# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""The tables of what an expression may contain, in the language reference, computed through ``confarg.load``.

Each row is the value a field holding ``${<example>}`` builds to, beside the keys the tables
compute with, so the safe subset is pinned at the public surface, not only at the evaluator.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest

import confarg
from confarg.exceptions import UnsafeExpressionError

if TYPE_CHECKING:
    from pathlib import Path


@dataclass
class Scope:
    """The keys the tables compute with, and the value under test."""

    s: str = "  Hello, World "
    n: float = -2.5
    k: int = 3
    names: tuple[str, ...] = ("a", "b")
    value: Any = None


def _computed(tmp_path: Path, expression: str) -> Any:
    """Return what ``value: ${<expression>}`` builds to over :class:`Scope`'s defaults."""
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"value": f"${{{expression}}}"}))
    return confarg.load(Scope, files=[path], argv=[]).value


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("abs(n)", 2.5),
        ("min(k, 5)", 3),
        ("max(k, 5)", 5),
        ("round(2.567, 1)", 2.6),
        ("ceil(n)", -2),
        ("floor(n)", -3),
        ("str(k)", "3"),
        ("int(n)", -2),
        ("float(k)", 3.0),
        ("bool(k)", True),
        ("len(names)", 2),
        ("s.upper()", "  HELLO, WORLD "),
        ("s.strip()", "Hello, World"),
        ("s.split(',')", ["  Hello", " World "]),
        ("s.replace('l', 'L')", "  HeLLo, WorLd "),
        ("s.startswith('  H')", True),
        ("s.endswith('x')", False),
        ("','.join(names)", "a,b"),
        ("None", None),
        ("k / 2", 1.5),
        ("k // 2", 1),
        ("k ** 2", 9),
        ("-k", -3),
        ("not k", False),
        ("k >= 3", True),
        ("k < 1 or k > 2", True),
        ("k > 1 and k < 2", False),
        ("k if k > 2 else 0", 3),
        ("k if k > 5 else 0", 0),
        ("names[-1]", "b"),
        ("s[0]", " "),
    ],
)
def test_an_allowed_expression_computes_its_documented_value(tmp_path: Path, expression: str, expected: Any) -> None:
    """Each example of the tables computes the value they give."""
    assert _computed(tmp_path, expression) == expected


@pytest.mark.parametrize("expression", ["n.upper()", "max(k, key=1)", "[1, 2]", "names[0:1]"])
def test_a_refused_expression_is_unsafe(tmp_path: Path, expression: str) -> None:
    """A method on no string, a keyword argument, a literal and a slice are refused."""
    with pytest.raises(UnsafeExpressionError):
        _computed(tmp_path, expression)
