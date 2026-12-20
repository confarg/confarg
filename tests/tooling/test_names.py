# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Tests for ``docs-dev/todo/names.py``, the check of the code's names a note spells."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "docs-dev" / "todo" / "names.py"


def _load_script() -> ModuleType:
    """Import the check by path: ``docs-dev`` is not a legal package name."""
    spec = importlib.util.spec_from_file_location("todo_names", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


names = _load_script()
NOTE = names.NOTES[0]

_MODULE = """
from typing import TYPE_CHECKING

from confarg._other import imported_here

if TYPE_CHECKING:
    from confarg._other import checked_here

_TABLE = {}


def _decide(x):
    from confarg._other import imported_in_a_function

    def _inner():
        pass
    return x


class MergeAt:
    limit: int

    def __init__(self):
        self.held = 1

    def key_identity(self):
        local_to_a_method = 1


class Derived(MergeAt):
    pass


Fallback = None


class Fallback:
    member = 1


MAX_COPIED = 100

for _LOOPED in range(2):
    pass

match MAX_COPIED:
    case 100:
        _MATCHED = 1


def load():
    _local_only = 1
    some_object._attribute_only = 1
"""


def _write(path: Path, text: str) -> None:
    """Write UTF-8 with LF endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def tree(tmp_path):
    """A throwaway repository with a package of four modules, one of them in a subpackage."""
    package = tmp_path / "src" / "confarg"
    _write(package / "__init__.py", "version = 1\n")
    _write(package / "_merge.py", _MODULE)
    _write(package / "_other.py", "def imported_here():\n    pass\n\n\nchecked_here = 1\n")
    _write(package / "_relative.py", "from ._other import imported_here as again\nfrom . import _merge\n")
    _write(package / "cli" / "__init__.py", "from confarg.cli._build import shaped\n")
    _write(package / "cli" / "_build.py", "def shaped():\n    pass\n")
    _write(package / "cli" / "argparse.py", "import argparse\n\n\ndef _register():\n    pass\n")
    _write(package / "cli" / "click.py", "def _command():\n    import click\n")
    _write(package / "exceptions.py", "class ConfigError(Exception):\n    pass\n")
    _write(package / "_json.py", "def loads():\n    pass\n")
    return tmp_path


def _errors(tree: Path, text: str) -> list[str]:
    """Write the swept note under ``tree`` and return what the check reports."""
    _write(tree / "docs-dev" / "architecture" / NOTE, text)
    return names.sweep(tree)


@pytest.mark.parametrize(
    "span",
    [
        "_merge._decide",
        "_merge",
        "_merge._TABLE",
        "_merge.MergeAt",
        "_merge.MergeAt.key_identity",
        "MergeAt.key_identity",
        "MergeAt.limit",
        "MergeAt.held",
        "_merge.imported_here",
        "_merge.checked_here",
        "cli._build.shaped",
        "cli/_build.shaped",
        "cli.shaped",
        "_relative.again",
        "_relative._merge.MergeAt.limit",
        "_decide",
        "_inner",
        "_build",
        "_build.shaped",
        "confarg._merge",
        "confarg.cli._build.shaped",
        "confarg.version",
        "_merge.MergeAt.key_identity()",
        "load()",
        "MAX_COPIED",
        "_LOOPED",
        "_merge._MATCHED",
        "Derived.held",
        "_merge.Derived.key_identity",
        "_merge.Fallback.member",
    ],
)
def test_a_name_the_code_defines_resolves(tree, span):
    """A module, a name it defines or imports, a class member and a bare private name all resolve."""
    assert _errors(tree, f"| q | `{span}` |\n") == []


@pytest.mark.parametrize(
    "span",
    [
        "_merge._gone",
        "_merge.MergeAt.gone",
        "MergeAt.gone",
        "cli._build._gone",
        "_merge._decide.deeper",
        "_merge.imported_in_a_function",
        "MergeAt.local_to_a_method",
        "_gone",
        "cli.shaped.gone",
        "_merge.imported_here.gone",
        "_relative._merge.gone",
        "_merge.TYPE_CHECKING.gone",
        "_build._gone",
        "confarg._gone",
        "_gone()",
        "gone()",
        "MAX_GONE",
        "Derived.gone",
        "_local_only",
        "_attribute_only",
        "exceptions.gone",
        "cli.argparse._gone",
        "_json._gone",
    ],
)
def test_a_name_the_code_does_not_define_is_reported(tree, span):
    """A name no module defines is an error that names the note, the line and the span."""
    assert _errors(tree, f"# Invariants\n\n| q | `{span}` |\n") == [
        f"docs-dev/architecture/invariants.md:3: names `{span}`, which src/confarg does not define",
    ]


@pytest.mark.parametrize(
    "span",
    [
        "__root__",
        "__init__",
        "Any",
        "len()",
        "read_key",
        "PT1H30M",
        "str.splitlines",
        "ast.unparse",
        "_defaults.py",
        "${a.b}",
        "--x.y",
        "items[0]",
    ],
)
def test_a_span_that_names_nothing_of_the_code_is_skipped(tree, span):
    """A key, a Python name, a file name or a spelling is no name of the code, and is not checked."""
    assert _errors(tree, f"| q | `{span}` |\n") == []


@pytest.mark.parametrize("span", ["argparse.ArgumentParser", "click.Context", "argparse._gone"])
def test_a_module_spelled_as_a_foreign_one_is_skipped(tree, span):
    """``argparse`` spells ``cli.argparse`` and the standard library's module alike: neither is checked.

    A one-segment spelling is foreign when it names a module of the standard library or one
    ``src/confarg`` imports, a lazy import included (``click``).
    """
    assert _errors(tree, f"| q | `{span}` |\n") == []


def test_a_fenced_block_is_not_read(tree):
    """A fence shows code, not names the note claims exist."""
    assert _errors(tree, "```python\n`_gone`\n```\n") == []


@pytest.mark.parametrize(
    ("opening", "inner"),
    [("````", "```"), ("~~~", "```"), ("```", "``` python")],
)
def test_a_fence_closes_on_its_own_run_only(tree, opening, inner):
    """A shorter run, a run of the other character or a run followed by text does not close a fence."""
    text = f"{opening}\n{inner}\n`_gone`\n{opening}\n\n| q | `_gone` |\n"
    assert _errors(tree, text) == [
        "docs-dev/architecture/invariants.md:6: names `_gone`, which src/confarg does not define",
    ]


def test_the_repository_passes():
    """Every name the swept notes spell exists in ``src/confarg``."""
    assert names.sweep(REPO) == []
