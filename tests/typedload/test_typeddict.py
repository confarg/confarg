# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""A TypedDict reads as a struct whose members are its keys, built as a plain dict (FEAT-45).

The module postpones its annotations, so every ``NotRequired`` below is read off the resolved
hints, which ``__optional_keys__`` misses.

Dev Notes:
    docs-dev/architecture/design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-typeddict-is-a-struct-of-its-keys
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NotRequired, TypedDict

import pytest

import confarg
from confarg._import import dotted_name
from confarg.exceptions import ConfargError, TypeCoercionError


class _Limits(TypedDict):
    cpu: int
    mem: NotRequired[str]


@dataclass
class _Inner:
    x: int = 1


class _Holder(TypedDict):
    inner: NotRequired[_Inner]


class _Loose(TypedDict, total=False):
    a: int


_Odd = TypedDict("_Odd", {"Content-Type": str})  # a key no class syntax spells


class _Twin(TypedDict):
    cpu: int


@dataclass
class _Base:
    n: int = 0


@dataclass
class _Derived(_Base):
    m: int = 0


@dataclass
class _Job:
    limits: _Limits = field(default_factory=lambda: _Limits(cpu=1))
    holder: _Holder | None = None
    loose: _Loose = field(default_factory=_Loose)
    twins: _Limits | _Twin | None = None
    v: _Base | _Limits | None = None


class TestReading:
    """What a TypedDict field builds."""

    def test_an_absent_optional_key_is_not_built_from_nothing(self) -> None:
        """A ``NotRequired`` key whose type builds from nothing stays absent: no default fills it."""
        assert confarg.from_dict(_Job, {"holder": {}}).holder == {}
        assert confarg.from_dict(_Job, {"holder": {"inner": {}}}).holder == {"inner": _Inner()}

    def test_a_missing_typeddict_of_optional_keys_is_built_empty(self) -> None:
        """A TypedDict whose keys are all optional builds from nothing, as an all-defaulted struct does."""
        assert confarg.load(_Job, argv=[], env={}).loose == {}

    def test_a_token_is_coerced_by_its_key(self) -> None:
        """A key's value is checked against its annotation."""
        with pytest.raises(TypeCoercionError, match=re.escape("at 'limits.cpu'")):
            confarg.from_dict(_Job, {"limits": {"cpu": "many"}})

    def test_two_typeddicts_are_told_apart_by_their_keys_and_by_the_class_key(self) -> None:
        """A union of two TypedDicts reads the keys; where both take them, the class key decides."""
        assert confarg.from_dict(_Job, {"twins": {"cpu": 1, "mem": "x"}}).twins == {"cpu": 1, "mem": "x"}
        with pytest.raises(confarg.exceptions.AmbiguousUnionError):
            confarg.from_dict(_Job, {"twins": {"cpu": 1}})
        tagged = {"twins": {"class": dotted_name(_Twin), "cpu": 1}}
        assert confarg.from_dict(_Job, tagged).twins == {"cpu": 1}

    def test_a_class_key_naming_a_subclass_beside_a_typeddict_selects_it(self) -> None:
        """A class key naming a dataclass's subclass, beside a TypedDict variant, builds the subclass."""
        cfg = confarg.from_dict(_Job, {"v": {"class": dotted_name(_Derived), "m": 2}})
        assert cfg.v == _Derived(m=2)

    def test_a_key_that_is_no_python_name_refuses_the_typeddict(self) -> None:
        """Every key a struct member cannot be is refused, by name."""
        with pytest.raises(ConfargError, match=re.escape("declares the key 'Content-Type'")):
            confarg.from_dict(_Odd, {})
