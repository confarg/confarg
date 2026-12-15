# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Tests for ``docs-dev/todo/footprint.py``, the count of a tree's code lines."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "docs-dev" / "todo" / "footprint.py"


def _load_script() -> ModuleType:
    """Import the script by path: ``docs-dev`` is not a legal package name."""
    spec = importlib.util.spec_from_file_location("todo_footprint", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def footprint() -> ModuleType:
    """The script, imported once for the module."""
    return _load_script()


SOURCE = '''"""Module docstring,
on two lines."""

import os  # a trailing comment

# a comment line


def f(x):
    """Function docstring."""
    return (
        x + 1
    )
'''


def test_counts_each_kind_of_line(footprint: ModuleType) -> None:
    """Docstrings, comment lines and blank lines are counted apart from code."""
    counts = footprint.measure(SOURCE)
    assert counts.physical == 13
    assert counts.doc == 3
    assert counts.comment == 1
    assert counts.blank == 4
    # import, def, and the three lines of the return statement
    assert counts.code == 5


def test_a_string_that_is_not_a_docstring_is_code(footprint: ModuleType) -> None:
    """Only the string a module, class or function opens with is a docstring."""
    counts = footprint.measure('x = 1\n"""not a docstring"""\n')
    assert counts.code == 2
    assert counts.doc == 0


def test_the_table_totals_every_module(
    footprint: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The last row adds up every module under the directory."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "b.py").write_text("y = 2\nz = 3\n", encoding="utf-8")
    assert footprint.main([str(tmp_path)]) == 0
    total = capsys.readouterr().out.splitlines()[-1].split()
    assert total == ["TOTAL", "3", "3", "0", "0", "0"]
