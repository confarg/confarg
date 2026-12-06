# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for _naming.py -- what a node names, and the keys that gives it.

The channels' agreement is a contract test (tests/cli/test_backend_contract.py); here, that the
listing of a node's keys reads the very naming its typing reads (REF-106).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from confarg import _defaults, _naming
from confarg._naming import Named, named_child, named_member_names
from tests.conftest import raiser

if TYPE_CHECKING:
    from confarg._merge import MergeDict


@dataclass
class _Base:
    """A struct whose subclass a tag may name."""

    a: int = 0


@dataclass
class _Sub(_Base):
    """A subclass the tag names, with a field of its own."""

    camelCase: int = 0  # a member the environment spells by its capitals


@dataclass
class _SubSub(_Sub):
    """A subclass of the class the tag names, with a field of its own."""

    deeper: int = 0


@dataclass
class _Unrelated:
    """A struct that is no subclass of ``_Base``."""

    other: int = 0


_SUB = f"{__name__}._Sub"
_UNRELATED = f"{__name__}._Unrelated"


class TestNamedMemberNamesListsWhatNamedChildTypes:
    """``named_member_names`` lists exactly the members ``named_child`` types, from one reading of the node."""

    def test_a_tag_naming_a_subclass_lists_its_members(self) -> None:
        """The subclass the tag names is what both read."""
        node: MergeDict = {"class": _SUB}
        assert named_child(_Base, "camelCase", node) is int
        assert "camelCase" in named_member_names(_Base, node)

    def test_a_member_only_a_subclass_of_the_named_class_declares_is_none(self) -> None:
        """The named class is the one built, so its subclasses' members are neither typed nor listed (BUG-360)."""
        node: MergeDict = {"class": _SUB}
        assert named_child(_Base, "deeper", node) is Named.REFUSED
        assert "deeper" not in named_member_names(_Base, node)

    def test_a_tag_naming_no_subclass_lists_nothing(self) -> None:
        """``named_child`` types nothing by a class the field cannot hold, so nothing is listed by it either."""
        node: MergeDict = {"class": _UNRELATED}
        assert named_child(_Base, "other", node) is Named.NOTHING
        assert named_member_names(_Base, node) == []

    def test_a_call_beside_the_class_key_is_no_typed_call(self) -> None:
        """``call:`` beside the class key is one of the named class's fields: the class key names the class."""
        node: MergeDict = {"call": "builtins.dict", "class": _SUB}
        assert named_child(_Base, "camelCase", node) is int
        assert "camelCase" in named_member_names(_Base, node)


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
class TestAnOpenerReaderLetsAnExhaustedStackThrough:
    """A ``RecursionError`` or a ``MemoryError`` passes through a reader of what an opener names, as out of a tag's.

    Swallowed, it read as a spec naming nothing, where the class key's reader lets it out
    (BUG-358).
    """

    def test_a_classfn_owner(self, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]) -> None:
        """The owner of the method a ``classfn:`` spec names, whose fields the spec holds."""
        monkeypatch.setattr(_naming, "_instance_method_owner", raiser(error))
        with pytest.raises(error):
            _naming._object_class(_defaults.CLASSFN_KEY, "wave.Wave_read.getnframes")

    def test_the_arguments_of_a_target(self, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]) -> None:
        """The parameters of the target a ``call:`` or ``bind:`` spec names, which type its ``args``."""
        monkeypatch.setattr(_naming, "_import_dotted", raiser(error))
        with pytest.raises(error):
            _naming.arguments_of("wave.open")
