# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for serialization: dump(), dump_file()."""

from __future__ import annotations

import _thread  # noqa: TC003  # get_type_hints reads _StateLock's annotation at runtime
import array
import datetime
import enum
import json
import math
import re
import sys
import threading
import warnings
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import InitVar, field
from dataclasses import dataclass as _dc
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal, NewType, NotRequired, Optional, TypedDict, Union
from unittest import mock
from uuid import UUID

import pytest

import confarg
from confarg._serialize import _serialize_leaf, _serialize_untyped
from confarg._types import TagPolicy, _StrToken, _UnionSeqToken
from confarg.exceptions import ConfargError, ConfargWarning
from confarg.typedload._construct import construct
from tests._generics import Box
from tests.conftest import (
    AppConfig,
    CacheConfig,
    CircleShape,
    Color,
    DbConfig,
    DeepNested,
    Empty,
    Flat,
    IntColor,
    PgConfig,
    RectangleShape,
    RedisConfig,
    Release,
    ServerTcp,
    SquareShape,
    WithAliasedVariants,
    WithCollections,
    WithDefaults,
    WithInlineVariants,
    WithNestedList,
    WithUnionAmbiguous,
    WithUnionAmbiguousThree,
    WithUnionDisjointDefaults,
    WithUnionOverlap,
    make_target,
)


class _Paint(enum.Enum):
    """An Enum sharing a member value with Color, so the two tie on rank."""

    RED = "red"


# Module-level instances used in TestDumpLeafTypes parametrize
_DL_WithEnum = make_target("color", Color, default=Color.RED)
_DL_WithIntEnum = make_target("color", IntColor, default=IntColor.RED)
_DL_WithPath = make_target("location", Path, default=Path())
_DL_WithDecimal = make_target("price", Decimal, default=Decimal(0))
_DL_WithUuid = make_target("id", UUID, default=UUID(int=0))
_DL_WithLiteral = make_target("mode", Literal["fast", "slow"], default="fast")
_DL_WithNone = make_target("nothing", type(None), default=None)


# ---------------------------------------------------------------------------
# Basic dump
# ---------------------------------------------------------------------------


class TestDumpBasic:
    """Basic dump of flat and nested dataclasses."""

    def test_flat(self) -> None:
        """Flat dataclass serializes all fields."""
        obj = Flat(name="alice", count=3, rate=1.5, verbose=True)
        result = confarg.dump(obj)
        assert result == {"name": "alice", "count": 3, "rate": 1.5, "verbose": True}

    def test_defaults(self) -> None:
        """Dataclass with defaults serializes all fields including defaults."""
        obj = WithDefaults()
        result = confarg.dump(obj)
        assert result == {"name": "default", "count": 0, "rate": 1.0, "verbose": False}

    def test_empty(self) -> None:
        """Empty dataclass serializes to empty dict."""
        obj = Empty()
        result = confarg.dump(obj)
        assert result == {}

    def test_nested(self) -> None:
        """Nested dataclass serializes recursively."""
        obj = AppConfig(
            db=DbConfig(host="localhost", port=5432, name="mydb"),
            cache=CacheConfig(enabled=True, ttl=300),
            debug=False,
        )
        result = confarg.dump(obj)
        assert result == {
            "db": {"host": "localhost", "port": 5432, "name": "mydb"},
            "cache": {"enabled": True, "ttl": 300},
            "debug": False,
        }

    def test_deep_nested(self) -> None:
        """Three levels of nesting."""
        obj = DeepNested(
            app=AppConfig(
                db=DbConfig(host="h", port=1, name="n"),
                cache=CacheConfig(),
                debug=True,
            ),
            version="2.0",
        )
        result = confarg.dump(obj)
        assert result == {
            "app": {
                "db": {"host": "h", "port": 1, "name": "n"},
                "cache": {"enabled": True, "ttl": 300},
                "debug": True,
            },
            "version": "2.0",
        }


# ---------------------------------------------------------------------------
# Leaf types
# ---------------------------------------------------------------------------


class TestDumpLeafTypes:
    """Leaf value serialization."""

    @pytest.mark.parametrize(
        ("obj", "field", "expected"),
        [
            (Flat(name="x", count=42, rate=0.0, verbose=False), "count", 42),
            (Flat(name="x", count=0, rate=math.pi, verbose=False), "rate", math.pi),
            (Flat(name="x", count=0, rate=0.0, verbose=True), "verbose", True),
            (Flat(name="hello", count=0, rate=0.0, verbose=False), "name", "hello"),
            (_DL_WithEnum(color=Color.GREEN), "color", "green"),
            (_DL_WithIntEnum(color=IntColor.BLUE), "color", 3),
            (_DL_WithPath(location=Path("/tmp/foo")), "location", "/tmp/foo"),
            (_DL_WithDecimal(price=Decimal("1.10")), "price", "1.10"),
            (_DL_WithUuid(id=UUID(int=1)), "id", "00000000-0000-0000-0000-000000000001"),
            (_DL_WithLiteral(mode="slow"), "mode", "slow"),
            (_DL_WithNone(), "nothing", None),
        ],
        ids=["int", "float", "bool", "str", "enum", "int-enum", "path", "decimal", "uuid", "literal", "none"],
    )
    def test_leaf_passthrough(self, obj, field, expected) -> None:
        """Test that leaf fields are serialized to their native Python values."""
        assert confarg.dump(obj)[field] == expected

    @pytest.mark.parametrize(
        ("rate", "check"),
        [
            (float("inf"), math.isinf),
            (float("nan"), math.isnan),
        ],
        ids=["inf", "nan"],
    )
    def test_float_special(self, rate: float, check) -> None:
        """Test that special float values (inf, nan) are preserved during serialization."""
        result = confarg.dump(Flat(name="x", count=0, rate=rate, verbose=False))
        assert check(result["rate"])

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    @pytest.mark.parametrize("price", ["1.1", "1.10", "1E+2", "-0", "NaN", "Infinity"])
    def test_a_decimal_round_trips_through_a_file(self, tmp_path: Path, suffix: str, price: str) -> None:
        """A decimal is written as its text, which reads back as the same decimal, digits and exponent kept."""
        path = tmp_path / f"out{suffix}"
        confarg.dump_file(_DL_WithDecimal(price=Decimal(price)), path)
        assert str(confarg.load(_DL_WithDecimal, argv=[], env={}, files=[path]).price) == price


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------


class TestDumpCollections:
    """Collection serialization."""

    def test_list(self) -> None:
        """Test that a list field serializes to a list."""
        WithList = make_target("items", list[int], default_factory=list)
        obj = WithList(items=[1, 2, 3])
        result = confarg.dump(obj)
        assert result["items"] == [1, 2, 3]

    def test_set_sorted(self) -> None:
        """Set serializes to a sorted list."""
        WithSet = make_target("tags", set[str], default_factory=set)
        obj = WithSet(tags={"c", "a", "b"})
        result = confarg.dump(obj)
        assert result["tags"] == ["a", "b", "c"]

    def test_frozenset_sorted(self) -> None:
        """Frozenset serializes to a sorted list."""
        WithFrozenSet = make_target("tags", frozenset[str], default_factory=frozenset)
        obj = WithFrozenSet(tags=frozenset({"z", "m", "a"}))
        result = confarg.dump(obj)
        assert result["tags"] == ["a", "m", "z"]

    def test_tuple_to_list(self) -> None:
        """Tuple serializes to a list."""
        WithTuple = make_target("pair", tuple[str, int], default=("", 0))
        obj = WithTuple(pair=("hello", 42))
        result = confarg.dump(obj)
        assert result["pair"] == ["hello", 42]

    def test_dict(self) -> None:
        """Test that a dict field serializes to a dict."""
        WithDict = make_target("metadata", dict[str, int], default_factory=dict)
        obj = WithDict(metadata={"a": 1, "b": 2})
        result = confarg.dump(obj)
        assert result["metadata"] == {"a": 1, "b": 2}

    def test_list_of_dataclasses(self) -> None:
        """List of dataclasses serializes each element."""
        obj = WithNestedList(
            servers=[
                DbConfig(host="a", port=1, name="db1"),
                DbConfig(host="b", port=2, name="db2"),
            ],
        )
        result = confarg.dump(obj)
        assert result["servers"] == [
            {"host": "a", "port": 1, "name": "db1"},
            {"host": "b", "port": 2, "name": "db2"},
        ]

    def test_empty_collections(self) -> None:
        """Test that empty collection fields serialize to empty containers."""
        obj = WithCollections()
        result = confarg.dump(obj)
        assert result == {"names": [], "counts": [], "tags": [], "mapping": {}}


# ---------------------------------------------------------------------------
# Optional
# ---------------------------------------------------------------------------


class TestDumpOptional:
    """Optional field serialization."""

    def test_none_included(self) -> None:
        """Test that an Optional field with None value serializes as None."""
        WithOptional = make_target("value", int | None, default=None)
        obj = WithOptional(value=None)
        result = confarg.dump(obj)
        assert result["value"] is None

    def test_present_value(self) -> None:
        """Test that an Optional field with a value serializes correctly."""
        WithOptional = make_target("value", int | None, default=None)
        obj = WithOptional(value=42)
        result = confarg.dump(obj)
        assert result["value"] == 42

    def test_optional_str_none(self) -> None:
        """Test that an Optional[str] field with None value serializes as None."""
        WithOptionalStr = make_target("value", str | None, default=None)
        obj = WithOptionalStr(value=None)
        result = confarg.dump(obj)
        assert result["value"] is None

    def test_optional_str_present(self) -> None:
        """Test that an Optional[str] field with a present value serializes correctly."""
        WithOptionalStr = make_target("value", str | None, default=None)
        obj = WithOptionalStr(value="hello")
        result = confarg.dump(obj)
        assert result["value"] == "hello"


# ---------------------------------------------------------------------------
# Union tag_policy="always"
# ---------------------------------------------------------------------------


class TestDumpUnionTagAlways:
    """Union serialization with tag_policy='always'."""

    def test_tag_always_present_on_dc_union(self) -> None:
        """Dataclass union values always get a class tag."""
        obj = WithUnionAmbiguous(shape=CircleShape(x=1, y=2, radius=5))
        result = confarg.dump(obj, tag_policy="always")
        assert result["shape"]["class"] == "tests.conftest.CircleShape"

    def test_tag_always_square(self) -> None:
        """Test that a SquareShape value always gets a class tag."""
        obj = WithUnionAmbiguous(shape=SquareShape(x=0, y=0, radius=3))
        result = confarg.dump(obj, tag_policy="always")
        assert result["shape"]["class"] == "tests.conftest.SquareShape"

    def test_tag_always_not_on_leaf_union(self) -> None:
        """Leaf union values do not get a class tag."""
        WithUnionThree = make_target("value", Union[int, float, str], default=0)
        obj = WithUnionThree(value=42)
        result = confarg.dump(obj, tag_policy="always")
        assert result["value"] == 42
        assert not isinstance(result["value"], dict)


# ---------------------------------------------------------------------------
# Union tag_policy="auto"
# ---------------------------------------------------------------------------


class TestDumpUnionTagAuto:
    """Union serialization with tag_policy='auto' (default)."""

    def test_ambiguous_gets_tag(self) -> None:
        """CircleShape/SquareShape are structurally identical -> tag needed."""
        obj = WithUnionAmbiguous(shape=CircleShape(x=1, y=2, radius=5))
        result = confarg.dump(obj)
        assert result["shape"]["class"] == "tests.conftest.CircleShape"

    def test_ambiguous_square_gets_tag(self) -> None:
        """Test that an ambiguous SquareShape gets a class tag under auto policy."""
        obj = WithUnionAmbiguous(shape=SquareShape(x=0, y=0, radius=3))
        result = confarg.dump(obj)
        assert result["shape"]["class"] == "tests.conftest.SquareShape"

    def test_unambiguous_no_tag(self) -> None:
        """PgConfig/RedisConfig have disjoint fields -> no tag needed."""
        obj = WithUnionDisjointDefaults(backend=PgConfig(host="h", port=5432, sslmode="require"))
        result = confarg.dump(obj)
        assert "class" not in result["backend"]
        assert result["backend"]["sslmode"] == "require"

    def test_unambiguous_redis_no_tag(self) -> None:
        """Test that an unambiguous RedisConfig value gets no class tag."""
        obj = WithUnionDisjointDefaults(backend=RedisConfig(host="h", port=6379, db=1))
        result = confarg.dump(obj)
        assert "class" not in result["backend"]
        assert result["backend"]["db"] == 1

    def test_overlapping_native_int_no_tag(self) -> None:
        """ServerTcp has int port -> native int disambiguates, no tag needed."""
        obj = WithUnionOverlap(server=ServerTcp(host="h", port=5432))
        result = confarg.dump(obj)
        assert "class" not in result["server"]

    def test_leaf_union_no_tag(self) -> None:
        """Leaf unions never get a tag."""
        WithUnionIntFloat = make_target("value", Union[int, float], default=0)
        obj = WithUnionIntFloat(value=math.pi)
        result = confarg.dump(obj)
        assert result["value"] == math.pi

    def test_three_way_rectangle_no_tag(self) -> None:
        """RectangleShape is structurally unique in the three-way union -> no tag."""
        obj = WithUnionAmbiguousThree(shape=RectangleShape(x=0, y=0, width=10, height=20))
        result = confarg.dump(obj)
        assert "class" not in result["shape"]

    def test_three_way_circle_gets_tag(self) -> None:
        """CircleShape is ambiguous with SquareShape in three-way -> tag needed."""
        obj = WithUnionAmbiguousThree(shape=CircleShape(x=1, y=2, radius=5))
        result = confarg.dump(obj)
        assert result["shape"]["class"] == "tests.conftest.CircleShape"

    def test_a_variant_that_demands_its_tag_leaves_the_other_untagged(self) -> None:
        """``{}`` is no value of a base with subclasses, so the empty variant beside it needs no tag (BUG-295)."""
        WithBaseOrEmpty = make_target("item", Union[_SubBase, Empty], default_factory=Empty)
        obj = WithBaseOrEmpty(item=Empty())
        result = confarg.dump(obj)
        assert result == {"item": {}}
        assert confarg.from_dict(WithBaseOrEmpty, result) == obj


# ---------------------------------------------------------------------------
# Leaf variants a sibling would steal back
# ---------------------------------------------------------------------------


class TestDumpStolenLeaf:
    """A leaf value another union variant would steal back dumps with its ``__cast__``."""

    def test_enum_variant_would_steal_the_string(self) -> None:
        """A str beside an Enum that accepts it dumps cast, so it reads back as a str."""
        WithColorOrStr = make_target("value", Union[Color, str], default="red")
        obj = WithColorOrStr(value="red")
        result = confarg.dump(obj)
        assert result["value"] == {"__cast__": "str", "__value__": "red"}
        assert confarg.build(WithColorOrStr, result) == obj

    def test_registered_leaf_variant_would_steal_the_string(self) -> None:
        """A str beside a Path variant dumps cast: Path would take the bare scalar."""
        WithPathOrStr = make_target("value", Union[Path, str], default="")
        obj = WithPathOrStr(value="subdir")
        result = confarg.dump(obj)
        assert result["value"] == {"__cast__": "str", "__value__": "subdir"}
        assert confarg.build(WithPathOrStr, result) == obj

    def test_enum_variant_would_steal_the_int(self) -> None:
        """An int beside an IntEnum that accepts it dumps cast."""
        WithIntColorOrInt = make_target("value", Union[IntColor, int], default=0)
        obj = WithIntColorOrInt(value=1)
        result = confarg.dump(obj)
        assert result["value"] == {"__cast__": "int", "__value__": 1}
        built = confarg.build(WithIntColorOrInt, result)
        assert type(built.value) is int

    def test_value_that_reads_back_stays_bare(self) -> None:
        """The Enum member itself is not stolen from, so it keeps the bare form."""
        WithColorOrStr = make_target("value", Union[Color, str], default="red")
        obj = WithColorOrStr(value=Color.RED)
        result = confarg.dump(obj)
        assert result["value"] == "red"
        assert confarg.build(WithColorOrStr, result) == obj

    def test_unstealable_leaf_union_stays_bare(self) -> None:
        """A union no variant can steal from dumps bare scalars as before."""
        WithIntOrFloat = make_target("value", Union[int, float], default=0)
        result = confarg.dump(WithIntOrFloat(value=math.pi))
        assert result["value"] == pytest.approx(math.pi)

    @pytest.mark.parametrize("tp", [Union[int, float], Union[float, int]])
    @pytest.mark.parametrize("suffix", [".json", ".yaml", ".toml"])
    def test_int_and_float_read_back_bare_through_a_file(self, tmp_path: Path, tp: Any, suffix: str) -> None:
        """A whole number is the int and anything else the float, so neither needs a cast (BUG-154)."""
        WithIntOrFloat = make_target("value", tp, default=0)
        for value in (1, 1.0):
            path = tmp_path / f"out{suffix}"
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                assert confarg.dump(WithIntOrFloat(value=value)) == {"value": value}
                confarg.dump_file(WithIntOrFloat(value=value), path)
            assert repr(confarg.load(WithIntOrFloat, argv=[], env={}, files=[path]).value) == repr(value)

    def test_inexpressible_cast_warns_and_dumps_bare(self) -> None:
        """No __cast__ can name an unregistered Enum another Enum of its rank takes, so dump warns."""
        WithColorOrPaint = make_target("value", Union[Color, _Paint], default=Color.RED)
        obj = WithColorOrPaint(value=_Paint.RED)
        with pytest.warns(ConfargWarning, match="value"):
            result = confarg.dump(obj)
        assert result["value"] == "red"

    def test_an_enum_before_str_reads_back_whatever_the_declaration_order(self) -> None:
        """`str | Color` reads a file's member value back as the member, as a token (BUG-230)."""
        WithStrOrColor = make_target("value", Union[str, Color], default="plain")
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert confarg.dump(WithStrOrColor(value=Color.RED)) == {"value": "red"}
            assert confarg.dump(WithStrOrColor(value="red")) == {"value": {"__cast__": "str", "__value__": "red"}}

    def test_a_str_naming_a_class_dumps_with_its_cast(self, tmp_path: Path) -> None:
        """`str | type` holding a path as text keeps it text through a file (BUG-230)."""
        WithStrOrType = make_target("value", Union[str, type], default="plain")
        for value in (int, "builtins.int"):
            path = tmp_path / "out.yaml"
            confarg.dump_file(WithStrOrType(value=value), path)
            assert confarg.load(WithStrOrType, argv=[], env={}, files=[path]).value == value

    def test_tag_policy_always_does_not_cast_an_unstolen_leaf(self) -> None:
        """'always' is a class-tag policy: a leaf that reads back stays bare under it too."""
        WithColorOrStr = make_target("value", Union[Color, str], default="red")
        result = confarg.dump(WithColorOrStr(value=Color.RED), tag_policy="always")
        assert result["value"] == "red"

    def test_stolen_leaf_round_trips_through_a_file(self, tmp_path: Path) -> None:
        """dump_file writes the cast form and load reads the same object back."""
        WithColorOrStr = make_target("value", Union[Color, str], default="red")
        obj = WithColorOrStr(value="red")
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        assert confarg.load(WithColorOrStr, argv=[], env={}, files=[path]) == obj


# ---------------------------------------------------------------------------
# A union with an Any variant (BUG-117)
# ---------------------------------------------------------------------------


@_dc
class _AnyPeer:
    a: int = 0


class TestDumpUnionWithAny:
    """``Any`` holds every value, so ``dump()`` picks it last and writes it as a bare ``Any`` field does."""

    def test_the_ticket_reproduction(self) -> None:
        """``list[int] | Any`` holding 3 dumps the 3 and builds back, not a TypeError."""
        WithListOrAny = make_target("x", Union[list[int], Any], default=None)
        obj = WithListOrAny(x=3)
        assert confarg.dump(obj) == {"x": 3}
        assert confarg.build(WithListOrAny, confarg.dump(obj)) == obj

    @pytest.mark.parametrize("tp", [Optional[Any], Union[int, Any], Union[Any, int]])
    def test_a_value_only_any_holds_dumps_as_itself(self, tp: Any) -> None:
        """A str nothing else holds dumps bare and builds back."""
        Target = make_target("x", tp, default=None)
        obj = Target(x="abc")
        assert confarg.dump(obj) == {"x": "abc"}
        assert confarg.build(Target, confarg.dump(obj)) == obj

    @pytest.mark.parametrize("tp", [Union[_AnyPeer, Any], Union[Any, _AnyPeer]])
    def test_a_struct_dumps_as_its_variant(self, tp: Any) -> None:
        """A struct held beside Any dumps its fields, whichever side Any is written on."""
        Target = make_target("x", tp, default=None)
        obj = Target(x=_AnyPeer(a=1))
        assert confarg.dump(obj) == {"x": {"a": 1}}
        assert confarg.build(Target, confarg.dump(obj)) == obj

    @pytest.mark.parametrize("tp", [Union[Path, Any], Union[Any, Path]])
    def test_a_str_the_typed_variant_would_steal_dumps_cast(self, tp: Any) -> None:
        """A str that Path would take back dumps with its cast, and reads back as the str."""
        Target = make_target("x", tp, default=None)
        obj = Target(x="a")
        assert confarg.dump(obj) == {"x": {"__cast__": "str", "__value__": "a"}}
        assert confarg.build(Target, confarg.dump(obj)) == obj

    def test_a_dict_a_struct_variant_would_take_warns(self) -> None:
        """No __cast__ names a dict, so a dict the struct would take back is written bare, with a warning."""
        Target = make_target("x", Union[_AnyPeer, Any], default=None)
        with pytest.warns(ConfargWarning, match="'x'"):
            result = confarg.dump(Target(x={"a": 1}))
        assert result == {"x": {"a": 1}}


@_dc
class _AnyHeld:
    a: int = 0


@_dc
class _AnyHeldAny:
    p: Any = None


@_dc
class _AnyHeldClassfn:
    """A struct whose field is spelled like the ``classfn`` opener, which no object spec holds beside its own."""

    classfn: int = 1
    a: int = 2


class _AnyScaler:
    """A plain callable class with no ``__eq__``: it reads back as an object holding the same state."""

    def __init__(self, factor: int) -> None:
        self.factor = factor

    def __call__(self, x: int) -> int:
        return x * self.factor


class _AnyHidden:
    """Keeps its argument under another name, so no spec can rebuild it."""

    def __init__(self, factor: int) -> None:
        self._factor = factor


def _any_double(x: int) -> int:
    return 2 * x


_MOD = __name__


class TestDumpAny:
    """An object an ``Any`` field holds dumps by its runtime type, as the spec that rebuilds it (FEAT-42)."""

    def test_the_ticket_reproduction(self) -> None:
        """A struct default dumps as its class spec, a Path as its text with a warning."""
        Target = make_target("y", Any, default_factory=lambda: _AnyHeld(1))
        assert confarg.dump(Target()) == {"y": {"class": f"{_MOD}._AnyHeld", "a": 1}}
        assert confarg.build(Target, confarg.dump(Target())) == Target()

    def test_a_value_that_reads_back_as_another_type_warns(self) -> None:
        """A Path reads back as a str under Any, so it is written as its text, with a warning naming the field."""
        Target = make_target("x", Any, default_factory=lambda: [Path("p")])
        with pytest.warns(ConfargWarning, match=r"'x\[0\]'"):
            assert confarg.dump(Target()) == {"x": ["p"]}

    def test_a_plain_value_dumps_without_a_warning(self, recwarn: pytest.WarningsRecorder) -> None:
        """An int, a str, a list and a dict of them read back as themselves."""
        Target = make_target("x", Any, default=None)
        obj = Target(x={"a": [1, "b", 2.5, True, None]})
        assert confarg.dump(obj) == {"x": {"a": [1, "b", 2.5, True, None]}}
        assert not [w for w in recwarn if issubclass(w.category, ConfargWarning)]

    def test_an_object_nested_in_containers_dumps_as_its_spec(self) -> None:
        """Specs are written at every depth."""
        Target = make_target("x", Any, default=None)
        obj = Target(x={"k": [_AnyHeld(2)]})
        assert confarg.dump(obj) == {"x": {"k": [{"class": f"{_MOD}._AnyHeld", "a": 2}]}}
        assert confarg.build(Target, confarg.dump(obj)) == obj

    def test_a_function_dumps_as_a_bind_spec(self) -> None:
        """A bare path would read back as text, so a function is written under bind:."""
        Target = make_target("x", Any, default=None)
        dumped = confarg.dump(Target(x=_any_double))
        assert dumped == {"x": {"bind": f"{_MOD}._any_double"}}
        assert confarg.build(Target, dumped).x is _any_double

    def test_a_partial_dumps_as_a_bind_spec_with_its_arguments(self) -> None:
        """A partial is written as a Callable field writes it."""
        import functools  # noqa: PLC0415  # used by this test only

        Target = make_target("x", Any, default=None)
        dumped = confarg.dump(Target(x=functools.partial(_any_double, x=3)))
        assert dumped == {"x": {"bind": f"{_MOD}._any_double", "args": {"x": 3}}}
        assert confarg.build(Target, dumped).x() == 6

    def test_an_object_with_no_eq_reads_back_by_its_state(self) -> None:
        """A plain class with no __eq__ is kept: it reads back as an object holding the same state."""
        Target = make_target("x", Any, default=None)
        dumped = confarg.dump(Target(x=_AnyScaler(3)))
        assert dumped == {"x": {"class": f"{_MOD}._AnyScaler", "factor": 3}}
        assert confarg.build(Target, dumped).x(2) == 6

    def test_an_object_no_spec_rebuilds_is_written_untyped_with_a_warning(self) -> None:
        """An object whose state cannot be read is written as it is, with a warning saying why."""
        Target = make_target("x", Any, default=None)
        held = _AnyHidden(3)
        with pytest.warns(ConfargWarning, match="'x'"):
            assert confarg.dump(Target(x=held)) == {"x": held}

    def test_a_failed_spec_warns_once(self) -> None:
        """A UUID is no spec: one warning names the value, none its would-be fields."""
        Target = make_target("x", Any, default=None)
        with pytest.warns(ConfargWarning) as record:
            confarg.dump(Target(x=UUID(int=1)))
        assert [str(w.message).split("'")[1] for w in record] == ["x"]

    def test_a_kept_spec_still_says_what_its_fields_warn(self) -> None:
        """A struct whose Any field holds a Path is kept, and the Path still warns."""
        Target = make_target("x", Any, default=None)
        with pytest.warns(ConfargWarning, match=r"'x\.p'"):
            dumped = confarg.dump(Target(x=_AnyHeldAny(p=Path("q"))))
        assert dumped == {"x": {"class": f"{_MOD}._AnyHeldAny", "p": "q"}}

    def test_a_struct_with_a_field_spelled_like_an_opener_warns_naming_it(self) -> None:
        """No spec holds a field spelled like an object opener beside its own, so the warning names the field."""
        Target = make_target("x", Any, default=None)
        reason = r"has a field named 'classfn', which a 'class:' spec cannot hold beside its opener"
        with pytest.warns(ConfargWarning, match=reason):
            confarg.dump(Target(x=_AnyHeldClassfn()))

    def test_a_dict_holding_an_opener_warns(self) -> None:
        """A dict holding a class key reads back as a spec, not as the dict, so it warns."""
        Target = make_target("x", Any, default=None)
        with pytest.warns(ConfargWarning, match="'x'"):
            assert confarg.dump(Target(x={"class": "not.a.Class"})) == {"x": {"class": "not.a.Class"}}

    @pytest.mark.parametrize("tp", [Union[int, Any], Union[_AnyPeer, Any]])
    def test_an_object_beside_a_typed_variant_dumps_as_its_spec(self, tp: Any) -> None:
        """Beside int or another struct, an object only Any holds is written as its class spec."""
        Target = make_target("x", tp, default=None)
        obj = Target(x=_AnyHeld(4))
        assert confarg.dump(obj) == {"x": {"class": f"{_MOD}._AnyHeld", "a": 4}}
        assert confarg.build(Target, confarg.dump(obj)) == obj

    @pytest.mark.parametrize(
        "held",
        [object(), threading.RLock(), threading.Lock(), 1j, b"ab", bytearray(b"ab"), array.array("i", [1])],
        ids=["object", "rlock", "lock", "complex", "bytes", "bytearray", "array"],
    )
    def test_a_value_no_leaf_reads_is_written_untyped_with_a_warning(self, held: Any) -> None:
        """A value of a type construction does not build is written as is, warning as its field refuses it (BUG-268)."""
        Target = make_target("x", Any, default=None)
        with pytest.warns(ConfargWarning, match=r"Value at 'x' will not read back .*register_leaf_type"):
            assert confarg.dump(Target(x=held))["x"] is held

    def test_a_list_of_any_dumps_each_element_as_its_spec(self) -> None:
        """list[Any] elements are Any nodes."""
        Target = make_target("x", list[Any], default_factory=list)
        obj = Target(x=[_AnyHeld(1), 2])
        assert confarg.dump(obj) == {"x": [{"class": f"{_MOD}._AnyHeld", "a": 1}, 2]}
        assert confarg.build(Target, confarg.dump(obj)) == obj


# ---------------------------------------------------------------------------
# Subscripted and Literal union variants
# ---------------------------------------------------------------------------


class TestDumpSubscriptedUnionVariant:
    """A union variant ``isinstance`` refuses — a parameterized generic, a Literal — still dumps."""

    def test_list_variant_dumps_as_a_list(self) -> None:
        """``list[str] | str`` holding a list dumps the list, not a TypeError."""
        WithListOrStr = make_target("tags", Union[list[str], str], default_factory=list)
        obj = WithListOrStr(tags=["a", "b"])
        assert confarg.dump(obj) == {"tags": ["a", "b"]}
        assert confarg.build(WithListOrStr, confarg.dump(obj)) == obj

    def test_scalar_beside_a_list_variant_dumps_as_a_scalar(self) -> None:
        """The str side of ``list[str] | str`` is unaffected by the list variant."""
        WithListOrStr = make_target("tags", Union[list[str], str], default_factory=list)
        obj = WithListOrStr(tags="a")
        assert confarg.dump(obj) == {"tags": "a"}
        assert confarg.build(WithListOrStr, confarg.dump(obj)) == obj

    def test_set_variant_dumps_as_a_sorted_list(self) -> None:
        """``set[str] | str`` holding a set dumps the deterministic list form."""
        WithSetOrStr = make_target("tags", Union[set[str], str], default_factory=set)
        obj = WithSetOrStr(tags={"b", "a"})
        assert confarg.dump(obj) == {"tags": ["a", "b"]}
        assert confarg.build(WithSetOrStr, confarg.dump(obj)) == obj

    def test_frozenset_variant_dumps_as_a_sorted_list(self) -> None:
        """A frozenset variant is told apart from the set and list ones by its own shape."""
        WithFrozenOrStr = make_target("tags", Union[frozenset[str], str], default_factory=frozenset)
        obj = WithFrozenOrStr(tags=frozenset({"b", "a"}))
        assert confarg.dump(obj) == {"tags": ["a", "b"]}
        assert confarg.build(WithFrozenOrStr, confarg.dump(obj)) == obj

    def test_variable_length_tuple_variant_dumps_as_a_list(self) -> None:
        """``tuple[int, ...]`` takes any arity, unlike the fixed-length spelling."""
        WithVarTupleOrStr = make_target("nums", Union[tuple[int, ...], str], default="")
        obj = WithVarTupleOrStr(nums=(1, 2, 3))
        assert confarg.dump(obj) == {"nums": [1, 2, 3]}
        assert confarg.build(WithVarTupleOrStr, confarg.dump(obj)) == obj

    def test_dict_variant_dumps_as_a_dict(self) -> None:
        """``dict[str, int] | str`` holding a mapping dumps the mapping."""
        WithDictOrStr = make_target("opts", Union[dict[str, int], str], default="")
        obj = WithDictOrStr(opts={"a": 1})
        assert confarg.dump(obj) == {"opts": {"a": 1}}
        assert confarg.build(WithDictOrStr, confarg.dump(obj)) == obj

    def test_tuple_variant_dumps_as_a_list(self) -> None:
        """A fixed-length tuple variant dumps as the list a file spells it with."""
        WithTupleOrStr = make_target("pair", Union[tuple[int, int], str], default="")
        obj = WithTupleOrStr(pair=(1, 2))
        assert confarg.dump(obj) == {"pair": [1, 2]}
        assert confarg.build(WithTupleOrStr, confarg.dump(obj)) == obj

    def test_literal_variant_dumps_as_a_scalar(self) -> None:
        """A Literal member is a plain scalar, so it serializes as one."""
        WithLiteralOrStr = make_target("speed", Union[Literal["fast", "slow"], str], default="fast")
        obj = WithLiteralOrStr(speed="fast")
        assert confarg.dump(obj) == {"speed": "fast"}
        assert confarg.build(WithLiteralOrStr, confarg.dump(obj)) == obj

    def test_value_outside_the_literal_dumps_as_the_other_variant(self) -> None:
        """A value no Literal member holds belongs to the sibling variant."""
        WithLiteralOrStr = make_target("speed", Union[Literal["fast", "slow"], str], default="fast")
        obj = WithLiteralOrStr(speed="other")
        assert confarg.dump(obj) == {"speed": "other"}
        assert confarg.build(WithLiteralOrStr, confarg.dump(obj)) == obj

    def test_enum_literal_variant_dumps_as_its_value(self) -> None:
        """A Literal over Enum members dumps the member's value, like a bare Enum does.

        The value reads back as the member: a native string carrying the Enum
        value builds the Literal-over-Enum (BUG-32), so no warning and no
        ``__cast__`` is needed.
        """
        WithEnumLiteralOrInt = make_target("color", Union[Literal[Color.RED], int], default=0)
        obj = WithEnumLiteralOrInt(color=Color.RED)
        result = confarg.dump(obj)
        assert result == {"color": "red"}
        assert confarg.build(WithEnumLiteralOrInt, result) == obj

    def test_bool_is_not_a_member_of_an_int_literal(self) -> None:
        """``Literal[1] | bool`` holding True is the bool variant: True is not the member 1."""
        WithIntLiteralOrBool = make_target("flag", Union[Literal[1], bool], default=1)
        obj = WithIntLiteralOrBool(flag=True)
        assert confarg.dump(obj) == {"flag": True}
        assert confarg.build(WithIntLiteralOrBool, confarg.dump(obj)) == obj

    @pytest.mark.parametrize(
        ("tp", "value"),
        [
            pytest.param(Literal[1.0, 2.5], 2.5, id="leaf"),  # ty: ignore[invalid-type-form]  # a float member, on purpose
            pytest.param(Union[Literal[1.0], str], "a", id="union"),  # ty: ignore[invalid-type-form]  # on purpose
        ],
    )
    def test_a_forbidden_literal_member_is_refused(self, tp: object, value: object) -> None:
        """The annotation is invalid whatever the value, so no dump is written that could not load back."""
        Target = make_target("x", tp, default=value)
        with pytest.raises(ConfargError, match=re.escape("member 1.0 is of type float")):
            confarg.dump(Target(x=value))

    def test_a_bytes_literal_member_is_refused(self) -> None:
        """A bytes member's value is refused as a bytes field's is; a readable member still dumps."""
        WithBytesMember = make_target("x", Literal[b"ab", "cd"], default="cd")
        with pytest.raises(ConfargError, match=re.escape("Cannot serialize b'ab' at 'x'")):
            confarg.dump(WithBytesMember(x=b"ab"))
        assert confarg.dump(WithBytesMember(x="cd")) == {"x": "cd"}

    def test_list_variant_beside_a_struct_variant(self) -> None:
        """A struct variant still wins its own instances when a generic sits beside it."""
        WithListOrCfg = make_target("item", Union[list[str], CacheConfig], default_factory=list)
        obj = WithListOrCfg(item=CacheConfig())
        assert confarg.dump(obj)["item"] == confarg.dump(CacheConfig())


# ---------------------------------------------------------------------------
# Subclass serialization
# ---------------------------------------------------------------------------


@_dc
class _SubBase:
    pass


@_dc
class _SubChild(_SubBase):
    value: float


@_dc
class _SubWrapper:
    item: _SubBase


class _SubOuter:
    """Holder whose nested subclass is only reachable through its own qualified name."""

    @_dc
    class Nested(_SubBase):
        value: float = 0.0


class TestDumpSubclass:
    """Serialization of dataclass subclasses held via a base-class field."""

    def test_nested_class_tag_is_the_qualified_name(self) -> None:
        """A class nested inside a class is tagged with the path that imports it back."""
        obj = _SubWrapper(item=_SubOuter.Nested(value=1.0))
        result = confarg.dump(obj)
        assert result["item"]["class"] == "tests.test_serialize._SubOuter.Nested"

    def test_nested_class_tag_round_trips(self) -> None:
        """The tag dump() writes for a nested class is one from_dict() can read back."""
        obj = _SubWrapper(item=_SubOuter.Nested(value=2.5))
        loaded = confarg.from_dict(_SubWrapper, confarg.dump(obj))
        assert isinstance(loaded.item, _SubOuter.Nested)
        assert loaded.item.value == pytest.approx(2.5)

    def test_a_class_tag_naming_a_class_defined_in_a_function_cannot_be_dumped(self) -> None:
        """A tag whose path holds ``<locals>`` is refused at dump(), not on read-back (BUG-193).

        Both writers of a tag: the subclass a struct field holds, and the variant of a union.
        """

        @_dc
        class Local(_SubBase):
            value: float

        @_dc
        class Left:
            x: int

        @_dc
        class Right:
            x: int

        with pytest.raises(ConfargError, match=r"does not import back as it"):
            confarg.dump(_SubWrapper(item=Local(value=1.0)))
        with pytest.raises(ConfargError, match=r"does not import back as it"):
            confarg.dump(make_target("v", Left | Right)(v=Right(x=1)))

    def test_subclass_fields_and_tag_emitted(self) -> None:
        """When a field typed Foo holds a Bar(Foo) instance, Bar's fields and a type tag are serialized."""
        obj = _SubWrapper(item=_SubChild(value=1.0))
        result = confarg.dump(obj)
        assert result["item"]["value"] == pytest.approx(1.0)
        assert result["item"]["class"] == "tests.test_serialize._SubChild"

    def test_subclass_round_trip(self, tmp_path: Path) -> None:
        """dump_yaml then load round-trips a subclass instance correctly."""
        obj = _SubWrapper(item=_SubChild(value=2.5))
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        loaded = confarg.load(_SubWrapper, argv=[], env={}, files=[path])
        assert isinstance(loaded.item, _SubChild)
        assert loaded.item.value == pytest.approx(2.5)

    @pytest.mark.parametrize("tag_policy", ["auto", "always"])
    def test_a_union_tags_a_subclass_instance_with_its_own_class(self, tag_policy: TagPolicy) -> None:
        """A union's tag names the class its struct variant's instance is written as, not the variant's (BUG-301)."""
        Holder = make_target("item", _SubBase | _Foreign)
        result = confarg.dump(Holder(item=_SubChild(value=1.0)), tag_policy=tag_policy)
        assert result["item"] == {"value": 1.0, "class": "tests.test_serialize._SubChild"}
        assert confarg.from_dict(Holder, result).item == _SubChild(value=1.0)

    def test_an_instance_of_a_struct_with_subclasses_is_tagged_with_its_class(self) -> None:
        """A struct with subclasses demands its tag, so its own instance is tagged too, not written as ``{}``."""
        result = confarg.dump(_SubWrapper(item=_SubBase()))
        assert result["item"] == {"class": "tests.test_serialize._SubBase"}
        assert type(confarg.from_dict(_SubWrapper, result).item) is _SubBase

    def test_a_union_tags_a_variant_its_fields_select_another_variant_for(self) -> None:
        """A variant that demands its tag is tagged, where its fields alone read back as another variant."""
        Holder = make_target("item", Empty | _SubBase)
        result = confarg.dump(Holder(item=_SubBase()))
        assert result["item"] == {"class": "tests.test_serialize._SubBase"}
        assert type(confarg.from_dict(Holder, result).item) is _SubBase


# ---------------------------------------------------------------------------
# A value its declared type does not hold
# ---------------------------------------------------------------------------


@_dc
class _Foreign:
    b: int


class _Opaque:
    """A class no spec rebuilds: it keeps its argument under another name."""

    def __init__(self, a: int = 0) -> None:
        self._a = a


class TestDumpForeignValue:
    """A value its declared type does not hold is written as an ``Any`` field holds it, with a warning (BUG-267)."""

    @pytest.mark.parametrize(
        ("field_type", "held", "written"),
        [
            pytest.param(_SubBase, _Foreign(b=1), {"class": f"{_MOD}._Foreign", "b": 1}, id="struct-other-struct"),
            pytest.param(
                Optional[_SubBase],
                _Foreign(b=1),
                {"class": f"{_MOD}._Foreign", "b": 1},
                id="optional-struct",
            ),
            pytest.param(_SubBase, 3, 3, id="struct-int"),
            pytest.param(int, "abc", "abc", id="int-str"),
            pytest.param(Path, 3, 3, id="path-int"),
            pytest.param(Literal["a", "b"], "c", "c", id="literal-non-member"),
            pytest.param(int, None, None, id="int-none"),
            pytest.param(_SubBase, None, None, id="struct-none"),
            pytest.param(list[int], (1, 2), [1, 2], id="list-tuple"),
            pytest.param(tuple[int, int], (1, 2, 3), [1, 2, 3], id="fixed-tuple-overrun"),
        ],
    )
    def test_it_is_written_by_its_runtime_type_and_warns(self, field_type: Any, held: Any, written: Any) -> None:
        """The warning names the field and the declared type; the value is written as an ``Any`` node writes it."""
        Target = make_target("x", field_type, default=None)
        with pytest.warns(ConfargWarning, match=r"Value at 'x' will not read back: .* is no value of"):
            assert confarg.dump(Target(x=held)) == {"x": written}

    @pytest.mark.parametrize(
        ("field_type", "spelled"),
        [
            pytest.param(_SubBase, "_SubBase", id="class"),
            pytest.param(Optional[_SubBase], "_SubBase | None", id="optional"),
            pytest.param(int | _SubBase, "int | _SubBase", id="union"),
        ],
    )
    def test_the_warning_spells_the_declared_type(self, field_type: Any, spelled: str) -> None:
        """A class by its name, a union by its variants, the same on every Python (REF-97)."""
        Target = make_target("x", field_type, default=None)
        with pytest.warns(ConfargWarning, match=re.escape(f"is no value of {spelled}, the type it is declared as")):
            confarg.dump(Target(x=_Foreign(b=1)))

    def test_a_value_no_spec_spells_is_written_untyped(self) -> None:
        """An object an ``Any`` node could not rebuild is still written, with the warning."""
        Target = make_target("x", _SubBase, default=None)
        with pytest.warns(ConfargWarning, match=r"Value at 'x' will not read back"):
            dumped = confarg.dump(Target(x=_Opaque(2)))
        assert isinstance(dumped["x"], _Opaque)

    @pytest.mark.parametrize(
        ("field_type", "held", "written"),
        [
            pytest.param(float, 1, 1.0, id="float-int"),
            pytest.param(_SubBase, _SubChild(value=1.0), {"value": 1.0, "class": f"{_MOD}._SubChild"}, id="subclass"),
            pytest.param(Sequence[int], (1, 2), [1, 2], id="sequence-tuple"),
            pytest.param(Optional[Sequence[int]], (1, 2), [1, 2], id="optional-sequence-tuple"),
            pytest.param(AbstractSet[int], frozenset({2, 1}), [1, 2], id="abstract-set-frozenset"),
            pytest.param(Mapping[str, int], MappingProxyType({"a": 1}), {"a": 1}, id="mapping-proxy"),
            pytest.param(Optional[int], None, None, id="optional-none"),
            pytest.param(Any, _Foreign(b=1), {"class": f"{_MOD}._Foreign", "b": 1}, id="any"),
        ],
    )
    def test_a_value_the_type_checkers_accept_does_not_warn(
        self,
        field_type: Any,
        held: Any,
        written: Any,
        recwarn: pytest.WarningsRecorder,
    ) -> None:
        """What a type checker accepts is held: the numeric tower, a subclass, an abstract collection."""
        Target = make_target("x", field_type, default=None)
        assert confarg.dump(Target(x=held)) == {"x": written}
        assert not [w for w in recwarn if issubclass(w.category, ConfargWarning)]

    def test_a_stored_star_args_is_the_tuple_python_hands_over(self, recwarn: pytest.WarningsRecorder) -> None:
        """A plain class keeping its ``*items`` as given holds a tuple, its state though a list as a member."""

        class Stored:
            def __init__(self, *items: str) -> None:
                self.items = items

        assert confarg.dump(Stored("a", "b")) == {"items": ["a", "b"]}
        assert not [w for w in recwarn if issubclass(w.category, ConfargWarning)]


# ---------------------------------------------------------------------------
# dump_toml
# ---------------------------------------------------------------------------


class TestDumpToml:
    """TOML dump and roundtrip."""

    def test_roundtrip(self, tmp_path: Path) -> None:
        """dump_toml then load produces same data."""
        obj = AppConfig(
            db=DbConfig(host="localhost", port=5432, name="mydb"),
            cache=CacheConfig(enabled=True, ttl=600),
            debug=True,
        )
        path = tmp_path / "out.toml"
        confarg.dump_file(obj, path)
        loaded = confarg.load(AppConfig, argv=[], env={}, files=[path])
        assert loaded.db.host == "localhost"
        assert loaded.db.port == 5432
        assert loaded.cache.ttl == 600
        assert loaded.debug is True

    def test_inf_nan_roundtrip(self, tmp_path: Path) -> None:
        """TOML supports inf/nan natively."""
        obj = Flat(name="x", count=0, rate=float("inf"), verbose=False)
        path = tmp_path / "out.toml"
        confarg.dump_file(obj, path)
        loaded = confarg.load(Flat, argv=[], env={}, files=[path])
        assert loaded.rate == float("inf")

    def test_missing_tomli_w(self, tmp_path: Path) -> None:
        """Raises InvalidConfigFileError when tomli_w is not installed."""
        obj = Empty()
        path = tmp_path / "out.toml"
        with (
            mock.patch.dict(sys.modules, {"tomli_w": None}),
            pytest.raises(confarg.exceptions.InvalidConfigFileError, match="tomli_w"),
        ):
            confarg.dump_file(obj, path)


# ---------------------------------------------------------------------------
# dump_yaml
# ---------------------------------------------------------------------------


class TestDumpYaml:
    """YAML dump and roundtrip."""

    def test_roundtrip(self, tmp_path: Path) -> None:
        """dump_yaml then load produces same data."""
        obj = AppConfig(
            db=DbConfig(host="localhost", port=5432, name="mydb"),
            cache=CacheConfig(enabled=True, ttl=600),
            debug=True,
        )
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        loaded = confarg.load(AppConfig, argv=[], env={}, files=[path])
        assert loaded.db.host == "localhost"
        assert loaded.db.port == 5432
        assert loaded.cache.ttl == 600
        assert loaded.debug is True

    def test_inf_nan_roundtrip(self, tmp_path: Path) -> None:
        """YAML supports inf/nan natively."""
        obj = Flat(name="x", count=0, rate=float("inf"), verbose=False)
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        loaded = confarg.load(Flat, argv=[], env={}, files=[path])
        assert loaded.rate == float("inf")

    def test_missing_pyyaml(self, tmp_path: Path) -> None:
        """Raises InvalidConfigFileError when PyYAML is not installed."""
        obj = Empty()
        path = tmp_path / "out.yaml"
        with (
            mock.patch.dict(sys.modules, {"yaml": None}),
            pytest.raises(confarg.exceptions.InvalidConfigFileError, match="PyYAML"),
        ):
            confarg.dump_file(obj, path)

    def test_raw_dict_tuple_is_written_as_a_list(self, tmp_path: Path) -> None:
        """A raw dict's tuple is written as a plain list, never the `!!python/tuple` tag.

        SafeDumper's spelling; the default Dumper would emit a tag the reader's
        `yaml.safe_load` refuses.
        """
        path = tmp_path / "out.yaml"
        confarg.dump_file({"items": (1, 2)}, path)
        assert path.read_bytes() == b"items:\n- 1\n- 2\n"

    def test_non_ascii_is_written_as_utf_8(self, tmp_path: Path) -> None:
        r"""Non-ASCII text reaches the file as raw UTF-8 bytes, not `\x` escapes."""
        path = tmp_path / "out.yaml"
        confarg.dump_file({"name": "naïve"}, path)
        assert path.read_bytes() == b"name: " + "naïve".encode() + b"\n"
        target = make_target("name", str, default="")
        assert confarg.load(target, argv=[], env={}, files=[path]).name == "naïve"


# ---------------------------------------------------------------------------
# dump_json
# ---------------------------------------------------------------------------


class TestDumpJson:
    """JSON dump: the bytes it writes."""

    def test_indent_is_two_spaces(self, tmp_path: Path) -> None:
        """A member one level down is indented by exactly the declared two spaces."""
        path = tmp_path / "out.json"
        confarg.dump_file({"db": {"host": "h"}}, path)
        assert path.read_bytes() == b'{\n  "db": {\n    "host": "h"\n  }\n}'

    def test_non_ascii_is_written_as_utf_8(self, tmp_path: Path) -> None:
        r"""Non-ASCII text reaches the file as raw UTF-8 bytes, not `\u` escapes."""
        path = tmp_path / "out.json"
        confarg.dump_file({"name": "naïve"}, path)
        assert path.read_bytes() == b'{\n  "name": "' + "naïve".encode() + b'"\n}'
        target = make_target("name", str, default="")
        assert confarg.load(target, argv=[], env={}, files=[path]).name == "naïve"


# ---------------------------------------------------------------------------
# Roundtrip: load -> dump -> load
# ---------------------------------------------------------------------------


class TestDumpRoundTrip:
    """Load -> dump -> load produces the same result."""

    def test_flat_roundtrip(self, tmp_path: Path) -> None:
        """Test that a flat dataclass round-trips through load → dump → load."""
        path_in = tmp_path / "in.toml"
        path_in.write_text('name = "alice"\ncount = 3\nrate = 1.5\nverbose = true\n')
        obj = confarg.load(Flat, argv=[], env={}, files=[path_in])
        path_out = tmp_path / "out.toml"
        confarg.dump_file(obj, path_out)
        obj2 = confarg.load(Flat, argv=[], env={}, files=[path_out])
        assert obj == obj2

    def test_nested_roundtrip(self, tmp_path: Path) -> None:
        """Test that a nested dataclass round-trips through load → dump → load."""
        obj = AppConfig(
            db=DbConfig(host="h", port=1, name="n"),
            cache=CacheConfig(enabled=False, ttl=0),
            debug=True,
        )
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        obj2 = confarg.load(AppConfig, argv=[], env={}, files=[path])
        assert obj == obj2

    def test_collections_roundtrip(self, tmp_path: Path) -> None:
        """Test that a dict field round-trips through load → dump → load."""
        WithDict = make_target("metadata", dict[str, int], default_factory=dict)
        obj = WithDict(metadata={"a": 1, "b": 2})
        path = tmp_path / "out.toml"
        confarg.dump_file(obj, path)
        obj2 = confarg.load(WithDict, argv=[], env={}, files=[path])
        assert obj == obj2

    def test_enum_roundtrip(self, tmp_path: Path) -> None:
        """Test that an Enum field round-trips through load → dump → load."""
        WithEnum = make_target("color", Color, default=Color.RED)
        obj = WithEnum(color=Color.BLUE)
        path = tmp_path / "out.toml"
        confarg.dump_file(obj, path)
        obj2 = confarg.load(WithEnum, argv=[], env={}, files=[path])
        assert obj == obj2

    def test_union_with_tag_roundtrip(self, tmp_path: Path) -> None:
        """Ambiguous union roundtrips via tag."""
        obj = WithUnionAmbiguous(shape=SquareShape(x=0, y=0, radius=3))
        path = tmp_path / "out.toml"
        confarg.dump_file(obj, path)
        obj2 = confarg.load(WithUnionAmbiguous, argv=[], env={}, files=[path])
        assert isinstance(obj2.shape, SquareShape)
        assert obj2.shape.radius == pytest.approx(3.0)


# ---------------------------------------------------------------------------
# Text spelling an expression
# ---------------------------------------------------------------------------


@_dc
class _ExprInner:
    a: str = ""


@_dc
class _ExprText:
    """Every value position a string can take, beside an ``x`` an unescaped ``${x}`` would read."""

    x: int = 7
    f: str = ""
    tags: list[str] = field(default_factory=list)
    anything: Any = None
    either: int | str = 0
    inner: _ExprInner | None = None
    where: Path = Path()
    keyed: dict[str, int] = field(default_factory=dict)


def _expr_echo(text: str) -> str:
    return text


class TestDumpEscapesExpressionText:
    """``dump()`` writes text spelling ``${...}`` escaped, so a reload reads the text back (BUG-318).

    Resolution rewrites every string value and never a key, so every string value is
    escaped and every key is written as it stands.
    """

    @pytest.mark.parametrize(
        ("obj", "written"),
        [
            pytest.param(_ExprText(f="${x}"), {"f": "$${x}"}, id="str-field"),
            pytest.param(_ExprText(f="at ${x} and ${x}"), {"f": "at $${x} and $${x}"}, id="interpolation"),
            pytest.param(_ExprText(tags=["${x}"]), {"tags": ["$${x}"]}, id="list-item"),
            pytest.param(_ExprText(anything="${x}"), {"anything": "$${x}"}, id="any-text"),
            pytest.param(_ExprText(anything={"k": ["${x}"]}), {"anything": {"k": ["$${x}"]}}, id="any-dict"),
            pytest.param(_ExprText(either="${x}"), {"either": "$${x}"}, id="union-member"),
            pytest.param(_ExprText(inner=_ExprInner(a="${x}")), {"inner": {"a": "$${x}"}}, id="nested-struct"),
            pytest.param(_ExprText(where=Path("${x}/data")), {"where": "$${x}/data"}, id="registered-leaf-text"),
            pytest.param(_ExprText(f="$${x}"), {"f": "$$${x}"}, id="already-an-escape"),
        ],
    )
    def test_text_is_written_escaped_and_builds_back(self, obj: _ExprText, written: dict[str, Any]) -> None:
        """Each string value is written escaped, and ``build()`` and ``from_dict()`` read the object back."""
        dumped = confarg.dump(obj)
        assert {k: dumped[k] for k in written} == written
        assert confarg.build(_ExprText, dumped) == obj
        assert confarg.from_dict(_ExprText, dumped) == obj  # BUG-326

    @pytest.mark.parametrize("text", ["${", "${}", "$", "a $ b", "${x"])
    def test_text_spelling_no_expression_is_written_as_it_stands(self, text: str) -> None:
        """A ``${`` that is no expression stays no expression, so it is written unchanged."""
        dumped = confarg.dump(_ExprText(f=text))
        assert dumped["f"] == text
        assert confarg.build(_ExprText, dumped).f == text

    def test_a_key_is_written_as_it_stands(self) -> None:
        """Resolution never reads a key, so a key spelling ``${...}`` is written as it is."""
        obj = _ExprText(keyed={"${x}": 1})
        dumped = confarg.dump(obj)
        assert dumped["keyed"] == {"${x}": 1}
        assert confarg.build(_ExprText, dumped) == obj

    def test_a_partials_argument_is_written_escaped(self) -> None:
        """A partial's keyword is a string value of the dump, which the reload resolves like any other."""
        import functools  # noqa: PLC0415  # used by this test only

        dumped = confarg.dump(_ExprText(anything=functools.partial(_expr_echo, text="${x}")))
        assert dumped["anything"] == {"bind": f"{_MOD}._expr_echo", "args": {"text": "$${x}"}}
        assert confarg.build(_ExprText, dumped).anything() == "${x}"

    def test_dump_file_round_trips(self, tmp_path: Path) -> None:
        """The file ``dump_file()`` writes of an object loads back as it, its text unevaluated."""
        obj = _ExprText(f="${x}", tags=["${x}"], anything={"k": "${x}"})
        path = tmp_path / "out.yaml"
        confarg.dump_file(obj, path)
        assert confarg.load(_ExprText, argv=[], env={}, files=[path]) == obj

    def test_a_raw_dict_keeps_its_expressions(self, tmp_path: Path) -> None:
        """A merged dict is written as it stands: its ``${...}`` are the configuration's own."""
        path = tmp_path / "out.yaml"
        confarg.dump_file({"f": "at ${x}"}, path)
        assert confarg.load(_ExprText, argv=[], env={}, files=[path]).f == "at 7"


# ---------------------------------------------------------------------------
# Raw merged dicts: coerced leaves
# ---------------------------------------------------------------------------


class TestDumpRawDictCoercedLeaves:
    """dump_file(raw_dict) writes a ``Path`` or an ``Enum`` member a dict holds as the scalar a file carries.

    ``merge()`` holds such a leaf as it was written (BUG-246), but a caller's own dict may
    hold the object. The dict path applies the same leaf rules as ``dump()``.
    """

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_path_leaf(self, tmp_path: Path, suffix: str) -> None:
        """A Path dumps as its forward-slash form, in every format."""
        WithPath = make_target("out", Path, default=Path("default.txt"))
        path = tmp_path / f"out{suffix}"
        confarg.dump_file({"out": Path("sub/x.txt")}, path)
        assert confarg.merge(WithPath, argv=[], env={}, files=[path]) == {"out": "sub/x.txt"}

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_enum_leaf(self, tmp_path: Path, suffix: str) -> None:
        """An Enum dumps as its value, in every format."""
        WithEnum = make_target("color", Color, default=Color.RED)
        path = tmp_path / f"out{suffix}"
        confarg.dump_file({"color": Color.BLUE}, path)
        assert confarg.merge(WithEnum, argv=[], env={}, files=[path]) == {"color": "blue"}

    def test_coerced_leaf_inside_containers(self, tmp_path: Path) -> None:
        """Object leaves are converted wherever they sit, not only at the top level."""
        WithPaths = make_target("outs", list[Path], default_factory=list)
        path = tmp_path / "out.yaml"
        confarg.dump_file({"outs": [Path("a.txt"), Path("b.txt")]}, path)
        assert confarg.merge(WithPaths, argv=[], env={}, files=[path]) == {"outs": ["a.txt", "b.txt"]}

    @pytest.mark.parametrize(
        ("target", "argv", "env"),
        [
            (make_target("out", Path, default=Path("default.txt")), ["--out", "sub/x.txt"], {}),
            (make_target("color", Color, default=Color.RED), [], {"APP__COLOR": "blue"}),
        ],
        ids=["cli-path", "env-enum"],
    )
    def test_a_merged_dict_round_trips(self, tmp_path: Path, target: Any, argv: list[str], env: dict[str, str]) -> None:
        """A token stays as written, so the merged dict reads back from its dump unchanged (BUG-246)."""
        raw = confarg.merge(target, argv=argv, env=env, env_prefix="APP")
        path = tmp_path / "out.yaml"
        confarg.dump_file(raw, path)
        assert confarg.merge(target, argv=[], env={}, files=[path]) == raw


class TestDumpRawDictTokens:
    """No token type reaches a writer: every one of them is unwrapped to a plain ``str``.

    A lone CLI token for a scalar+sequence union is a ``_UnionSeqToken``, a *subclass*
    of ``_StrToken``, so the unwrap has to recognise the whole token hierarchy and not
    just its root — see docs-dev/architecture/invariants.md#tokens-mean-untyped-text.
    """

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_union_seq_token_dumps_as_plain_str(self, tmp_path: Path, suffix: str) -> None:
        """``--input hello`` for ``bool | list[str]`` dumps as a string, in every format."""
        WithScalarOrList = make_target("input", Union[bool, list[str]], default=False)
        raw = confarg.merge(WithScalarOrList, argv=["--input", "hello"], env={})
        assert type(raw["input"]) is _UnionSeqToken

        path = tmp_path / f"out{suffix}"
        confarg.dump_file(raw, path)
        assert confarg.merge(WithScalarOrList, argv=[], env={}, files=[path]) == {"input": "hello"}

    def test_token_subclass_leaves_as_exactly_str(self) -> None:
        """The unwrap flattens the subclass, not only the base.

        JSON and TOML write a ``str`` subclass without complaint, so the format
        round trip above cannot see the leak on its own; the leaf serializer can.
        """
        assert type(_serialize_leaf(str, _UnionSeqToken("hello"))) is str
        assert type(_serialize_leaf(str, _StrToken("hello"))) is str

    def test_a_registered_str_subclass_reaches_its_serializer(self, leaf_registry: None) -> None:
        """Only confarg's own tokens are unwrapped as tokens; a caller's registered ``str`` subclass is not.

        ``_StrToken`` is private, so nothing a user writes inherits from it, and the
        registry loop below the unwrap stays reachable for a registered ``str`` leaf. An
        unregistered subclass is written as the plain ``str`` it is
        (docs-dev/architecture/design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor).
        """

        class _Tagged(str):
            __slots__ = ()

        confarg.register_leaf_type(_Tagged, _Tagged, serialize=lambda t: f"tag:{t}")
        assert _serialize_leaf(str, _Tagged("hello")) == "tag:hello"


@_dc
class _CastInner:
    count: Union[int, str] = 0


@_dc
class _CastOuter:
    inner: _CastInner = field(default_factory=_CastInner)


class TestDumpRawDictForceCasts:
    """dump_file(raw_dict) writes a force-cast back in its file spelling.

    A ``.int``/``.str``/... suffix on the CLI stores the ``{__cast__, __value__}`` dict a
    config file uses for the same purpose (BUG-327), so the cast survives the round trip
    instead of being flattened to a bare scalar an earlier union variant could steal back.
    """

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_scalar_cast_dumps_as_the_file_spelling(self, tmp_path: Path, suffix: str) -> None:
        """``--count.int 5`` is written as ``{__cast__: int, __value__: "5"}``, in every format."""
        WithUnion = make_target("count", Union[int, str], default=0)
        raw = confarg.merge(WithUnion, argv=["--count.int", "5"], env={})
        assert raw["count"] == {"__cast__": "int", "__value__": "5"}

        path = tmp_path / f"out{suffix}"
        confarg.dump_file(raw, path)
        reloaded = confarg.merge(WithUnion, argv=[], env={}, files=[path])
        assert reloaded == {"count": {"__cast__": "int", "__value__": "5"}}
        assert confarg.build(WithUnion, raw) == confarg.build(WithUnion, reloaded)
        assert confarg.build(WithUnion, raw).count == 5

    def test_cast_value_is_a_plain_str(self) -> None:
        """The pinned token is unwrapped: no token type reaches a writer.

        ``__value__`` holds a ``_StrToken``, which the writers accept as a ``str``
        subclass without complaint, so only the serializer can see the leak.
        See docs-dev/architecture/invariants.md#tokens-mean-untyped-text.
        """
        out = _serialize_untyped({"count": {"__cast__": "int", "__value__": _StrToken("5")}})
        assert type(out["count"]["__value__"]) is str

    def test_cast_inside_a_nested_struct(self, tmp_path: Path) -> None:
        """A pin is emitted wherever it sits, not only at the top level."""
        raw = confarg.merge(_CastOuter, argv=["--inner.count.int", "5"], env={})
        assert raw == {"inner": {"count": {"__cast__": "int", "__value__": "5"}}}

        path = tmp_path / "out.yaml"
        confarg.dump_file(raw, path)
        assert confarg.merge(_CastOuter, argv=[], env={}, files=[path]) == {
            "inner": {"count": {"__cast__": "int", "__value__": "5"}},
        }

    def test_file_spelling_re_dumps_unchanged(self, tmp_path: Path) -> None:
        """A cast that came from a file is already in its file spelling: dumping is idempotent."""
        WithUnion = make_target("count", Union[int, str], default=0)
        path = tmp_path / "in.json"
        path.write_text('{"count": {"__cast__": "int", "__value__": "5"}}', encoding="utf-8")
        raw = confarg.merge(WithUnion, argv=[], env={}, files=[path])

        out = tmp_path / "out.json"
        confarg.dump_file(raw, out)
        assert confarg.merge(WithUnion, argv=[], env={}, files=[out]) == raw

    def test_the_cast_still_wins_over_an_earlier_variant(self, tmp_path: Path) -> None:
        """Flattening the pin to its bare value would lose the round trip.

        ``Color | str`` reads a plain ``"red"`` back as ``Color.RED`` by declaration
        order, so writing the coerced value is only safe while the pin separates
        scalars. ``_serialize_untyped`` is type-blind and cannot tell the two apart,
        so it keeps the pin in every case.
        """
        WithColorOrStr = make_target("v", Union[Color, str], default=Color.RED)
        raw = confarg.merge(WithColorOrStr, argv=["--v.str", "red"], env={})
        assert confarg.build(WithColorOrStr, {"v": "red"}).v is Color.RED

        path = tmp_path / "out.yaml"
        confarg.dump_file(raw, path)
        reloaded = confarg.merge(WithColorOrStr, argv=[], env={}, files=[path])
        assert confarg.build(WithColorOrStr, raw) == confarg.build(WithColorOrStr, reloaded)
        assert confarg.build(WithColorOrStr, reloaded).v == "red"


# ---------------------------------------------------------------------------
# Registered leaf types
# ---------------------------------------------------------------------------


class _Version:
    """A registered leaf type whose ``str()`` is *not* its wire form."""

    def __init__(self, major: int, minor: int) -> None:
        self.major = major
        self.minor = minor

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Version) and (self.major, self.minor) == (other.major, other.minor)

    def __hash__(self) -> int:
        return hash((self.major, self.minor))

    def __str__(self) -> str:
        return f"<Version {self.major}.{self.minor}>"


def _coerce_version(value: object) -> _Version:
    major, minor = str(value).split(".")
    return _Version(int(major), int(minor))


_UUID_TEXT = "12345678-1234-5678-1234-567812345678"


@pytest.mark.usefixtures("leaf_registry")
class TestDumpRegisteredLeafTypes:
    """A type registered with register_leaf_type is a leaf on the way out too.

    Registration makes a type a leaf on the way in even when it looks like a
    struct; serialization must mirror that, or ``dump()`` emits the type's
    fields and ``dump_file()`` hands the writers an object they cannot
    represent.
    """

    def test_dump_instance(self) -> None:
        """dump() emits the scalar form, not the type's attributes."""
        WithUuid = make_target("id", UUID, default=UUID(int=0))
        assert confarg.dump(WithUuid(id=UUID(_UUID_TEXT))) == {"id": _UUID_TEXT}

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_dump_file_from_raw_dict(self, tmp_path: Path, suffix: str) -> None:
        """A registered leaf a dict holds is written as a scalar, in every format."""
        WithUuid = make_target("id", UUID, default=UUID(int=0))
        raw = {"id": UUID(_UUID_TEXT)}

        path = tmp_path / f"out{suffix}"
        confarg.dump_file(raw, path)
        reloaded = confarg.merge(WithUuid, argv=[], env={}, files=[path])
        assert reloaded == {"id": _UUID_TEXT}
        assert confarg.build(WithUuid, raw) == confarg.build(WithUuid, reloaded)

    def test_dump_file_from_instance(self, tmp_path: Path) -> None:
        """The typed path round-trips through a file as well."""
        WithUuid = make_target("id", UUID, default=UUID(int=0))
        path = tmp_path / "out.yaml"
        confarg.dump_file(WithUuid(id=UUID(_UUID_TEXT)), path)
        assert confarg.load(WithUuid, argv=[], env={}, files=[path]) == WithUuid(id=UUID(_UUID_TEXT))

    def test_inside_containers(self, tmp_path: Path) -> None:
        """Registered leaves are converted wherever they sit, not only at the top level."""
        WithUuids = make_target("ids", list[UUID], default_factory=list)
        raw = confarg.merge(WithUuids, argv=["--ids", _UUID_TEXT], env={})

        path = tmp_path / "out.yaml"
        confarg.dump_file(raw, path)
        assert confarg.merge(WithUuids, argv=[], env={}, files=[path]) == {"ids": [_UUID_TEXT]}

    def test_as_dict_value_and_key(self) -> None:
        """A registered leaf serializes as a dict value and as a dict key."""
        WithMap = make_target("ids", dict[UUID, UUID], default_factory=dict)
        dumped = confarg.dump(WithMap(ids={UUID(_UUID_TEXT): UUID(int=0)}))
        assert dumped == {"ids": {_UUID_TEXT: str(UUID(int=0))}}

    def test_optional(self) -> None:
        """A registered leaf in a union is serialized through its variant."""
        WithOptional = make_target("id", Union[UUID, None], default=None)
        assert confarg.dump(WithOptional(id=UUID(_UUID_TEXT))) == {"id": _UUID_TEXT}
        assert confarg.dump(WithOptional(id=None)) == {"id": None}

    def test_serialize_hook_is_used(self, tmp_path: Path) -> None:
        """An explicit serialize= callable replaces the str() default, on both paths."""
        confarg.register_leaf_type(_Version, _coerce_version, serialize=lambda v: f"{v.major}.{v.minor}")
        WithVersion = make_target("v", _Version, default=_Version(0, 0))

        assert confarg.dump(WithVersion(v=_Version(1, 2))) == {"v": "1.2"}

        path = tmp_path / "out.yaml"
        confarg.dump_file(confarg.merge(WithVersion, argv=["--v", "1.2"], env={}), path)
        assert confarg.merge(WithVersion, argv=[], env={}, files=[path]) == {"v": "1.2"}

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_serialize_hook_may_return_a_non_string(self, tmp_path: Path, suffix: str) -> None:
        """A serializer returning a native scalar keeps that type in the file."""
        confarg.register_leaf_type(_Version, lambda v: _Version(int(v), 0), serialize=lambda v: v.major)
        WithVersion = make_target("v", _Version, default=_Version(0, 0))

        path = tmp_path / f"out{suffix}"
        confarg.dump_file(WithVersion(v=_Version(7, 0)), path)
        assert confarg.merge(WithVersion, argv=[], env={}, files=[path]) == {"v": 7}

    def test_serialize_defaults_to_str(self) -> None:
        """Omitting serialize= falls back to str(), warts and all."""
        confarg.register_leaf_type(_Version, lambda v: _coerce_version(str(v).strip("<Version >")))
        WithVersion = make_target("v", _Version, default=_Version(0, 0))
        assert confarg.dump(WithVersion(v=_Version(1, 2))) == {"v": "<Version 1.2>"}

    def test_struct_union_is_not_tagged(self) -> None:
        """A registered leaf is not a second struct variant, so no tag is emitted.

        ``UUID`` is a struct by introspection and its ``__init__`` takes a
        ``version``, so ``_needs_tag`` used to see two candidates for a
        ``Release | UUID`` field and tag a union with only one struct in it.
        """
        WithRelease = make_target("v", Union[Release, UUID], default_factory=Release)
        assert confarg.dump(WithRelease(v=Release(version=2))) == {"v": {"version": 2}}

    def test_struct_union_round_trips_untagged(self) -> None:
        """Both variants survive dump() -> build() with no tag in between."""
        WithRelease = make_target("v", Union[Release, UUID], default_factory=Release)
        for value in (Release(version=2), UUID(_UUID_TEXT)):
            instance = WithRelease(v=value)
            assert confarg.build(WithRelease, confarg.dump(instance)) == instance

    def test_struct_union_still_tagged_when_policy_is_always(self) -> None:
        """tag_policy="always" is unaffected: the one struct variant is still tagged."""
        WithRelease = make_target("v", Union[Release, UUID], default_factory=Release)
        dumped = confarg.dump(WithRelease(v=Release(version=2)), tag_policy="always")
        assert dumped == {"v": {"version": 2, "class": "tests.conftest.Release"}}


# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------


class TestDumpErrors:
    """Error handling for dump()."""

    def test_not_a_dataclass(self) -> None:
        """Test that passing a non-dataclass to dump raises TypeError."""
        with pytest.raises(TypeError, match="instance"):
            confarg.dump("not a dataclass")

    def test_dataclass_class_not_instance(self) -> None:
        """Test that passing a dataclass class (not instance) to dump raises TypeError."""
        with pytest.raises(TypeError, match="instance"):
            confarg.dump(Flat)


# ---------------------------------------------------------------------------
# Line endings
# ---------------------------------------------------------------------------


class TestDumpLineEndings:
    """dump_file writes LF-only files on every platform."""

    @pytest.mark.parametrize("suffix", [".toml", ".yaml", ".json"])
    def test_no_carriage_returns(self, tmp_path: Path, suffix: str) -> None:
        """Dumped config files never contain CR, so output is byte-identical across platforms."""
        obj = AppConfig(
            db=DbConfig(host="localhost", port=5432, name="mydb"),
            cache=CacheConfig(enabled=True, ttl=600),
            debug=True,
        )
        path = tmp_path / f"out{suffix}"
        confarg.dump_file(obj, path)
        assert b"\r" not in path.read_bytes()


@_dc
class _FinalInner:
    x: int = 1


@_dc
class _WithFinalStruct:
    inner: Final[_FinalInner] = field(default_factory=_FinalInner)


class TestFinalRoundTrip:
    """A ``Final[Struct]`` field builds from and dumps to a dict, as the bare struct does."""

    def test_builds_from_dict(self) -> None:
        """The struct inside ``Final`` is built from its fields."""
        assert confarg.from_dict(_WithFinalStruct, {"inner": {"x": 5}}) == _WithFinalStruct(_FinalInner(5))

    def test_dumps_to_dict(self) -> None:
        """The struct inside ``Final`` is dumped field by field, not passed through."""
        assert confarg.dump(_WithFinalStruct(_FinalInner(5))) == {"inner": {"x": 5}}


@_dc
class _WithReservedKeys:
    d: dict[str, int] = field(default_factory=dict)
    nested: dict[str, dict[str, int]] = field(default_factory=dict)
    anything: Any = None


class TestDumpRefusesAReservedDataKey:
    """A data key named like a reserved key would be read back as the file's own, so ``dump()`` refuses it (BUG-241)."""

    @pytest.mark.parametrize("key", sorted(confarg._defaults.RESERVED_KEYS))
    def test_a_dict_fields_key(self, key: str) -> None:
        """The refusal names the key's path, as argv and the environment refuse the key on theirs."""
        with pytest.raises(ConfargError, match=re.escape(f"Cannot dump the key {key!r} at 'd.{key}'")):
            confarg.dump(_WithReservedKeys(d={key: 1}))

    @pytest.mark.parametrize(
        ("cfg", "path"),
        [
            pytest.param(_WithReservedKeys(nested={"x": {"__include__": 1}}), "nested.x.__include__", id="nested-dict"),
            pytest.param(_WithReservedKeys(anything={"__cast__": "int"}), "anything.__cast__", id="any"),
            pytest.param(_WithReservedKeys(anything=[{"__root__": 1}]), "anything[0].__root__", id="any-in-a-list"),
        ],
    )
    def test_at_any_depth(self, cfg: _WithReservedKeys, path: str) -> None:
        """Below a dict, inside an ``Any``, in a list: wherever a file would read the key."""
        with pytest.raises(ConfargError, match=re.escape(f"at '{path}'")):
            confarg.dump(cfg)

    def test_dump_file_of_an_instance_refuses_it(self, tmp_path: Path) -> None:
        """``dump_file`` writes an instance as ``dump()`` serializes it."""
        with pytest.raises(ConfargError, match="Cannot dump the key '__append__'"):
            confarg.dump_file(_WithReservedKeys(d={"__append__": 1}), tmp_path / "out.yaml")

    def test_dump_file_of_a_raw_dict_writes_the_key_as_the_op(self, tmp_path: Path) -> None:
        """A raw dict is a document: its ``__append__`` is the op, as a file reads it."""
        out = tmp_path / "out.yaml"
        confarg.dump_file({"nested": {"x": {"__append__": [1]}}}, out)
        assert confarg.merge(_WithReservedKeys, argv=[], env={}, files=[out]) == {
            "nested": {"x": {confarg.ListOp.APPEND: [1]}},
        }


@_dc
class _StateDerived:
    n: int = 1
    derived: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        self.derived = self.n * 10


@_dc
class _StateNeverSet:
    n: int = 1
    late: int = field(init=False)


@_dc
class _StateResting:
    """An ``init=False`` field whose plain default Python keeps on the class, never assigned."""

    period: float = 1.0
    last: float = field(init=False, default=0.0)


class _StateRestingElsewhere(_StateResting):
    """Not a dataclass itself: overrides the class attribute its parent's field reads."""

    last = 5.0


@_dc
class _StateSeeded:
    n: int = 1
    seed: InitVar[int] = 0

    def __post_init__(self, seed: int) -> None:
        self.n += seed


@_dc(init=False)
class _StateHandInit:
    a: int
    b: int = 2

    def __init__(self, total: int) -> None:
        self.a = total - 2
        self.b = 2


class _StatePlain:
    def __init__(self, host: str = "h", port: int = 1) -> None:
        self.host = host
        self.port = port
        self.conn = None


class _StateShadowed:
    """A class attribute spelled like the parameter the instance does not keep."""

    seed = 0

    def __init__(self, n: int = 1, seed: int = 0) -> None:
        self.n = n + seed


class _StateProperty:
    def __init__(self, total: int = 7) -> None:
        self.a = total - 2

    @property
    def total(self) -> int:
        return self.a + 2


class _StateSlots:
    __slots__ = ("x",)

    def __init__(self, x: int = 0) -> None:
        self.x = x


class _StateDynamic:
    """Answers for its parameter through ``__getattr__``, with no static attribute."""

    def __init__(self, x: int = 0) -> None:
        self._values = {"x": x}

    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__["_values"][name]
        except KeyError:
            raise AttributeError(name) from None


class _StateNoInit:
    """No ``__init__`` of its own."""


class _StateNewOnly:
    x: int

    def __new__(cls, x: int = 0) -> _StateNewOnly:
        obj = super().__new__(cls)
        obj.x = x
        return obj


@_dc
class _StateHolder:
    v: Any = None
    shadowed: _StateShadowed | None = None
    prop: _StateProperty | None = None
    slots: _StateSlots | None = None
    dynamic: _StateDynamic | None = None
    nothing: _StateNoInit | None = None
    new: _StateNewOnly | None = None


class TestDumpWritesWhatTheObjectHolds:
    """``dump(obj)`` is forensic: a dataclass writes its fields, a plain class its parameters as held."""

    def test_an_init_false_field_is_written(self) -> None:
        """A computed field is state the object holds, so it is written though no channel sets it."""
        assert confarg.dump(_StateDerived(n=2)) == {"n": 2, "derived": 20}

    def test_an_init_false_field_never_set_is_refused(self) -> None:
        """A field the instance does not hold cannot be written, and the refusal says so."""
        with pytest.raises(ConfargError, match=r"field 'late' of _StateNeverSet is not set on the instance"):
            confarg.dump(_StateNeverSet())

    @pytest.mark.parametrize(
        ("resting", "last"),
        [
            pytest.param(_StateResting(), 0.0, id="declared-default"),
            pytest.param(_StateRestingElsewhere(), 5.0, id="subclass-override"),
        ],
    )
    def test_an_init_false_field_reading_a_class_attribute_is_written(
        self,
        resting: _StateResting,
        last: float,
    ) -> None:
        """A class attribute a dataclass field reads is the field's value, as ``asdict()`` writes it."""
        assert "last" not in vars(resting)
        written = confarg.dump(resting)
        assert (written["period"], written["last"]) == (1.0, last)

    def test_an_init_var_is_not_written(self) -> None:
        """An ``InitVar`` is no state: its effect is in the fields."""
        assert confarg.dump(_StateSeeded(seed=5)) == {"n": 6}

    def test_a_handwritten_init_dataclass_writes_its_fields(self) -> None:
        """A dataclass's state is its fields, whatever its ``__init__`` takes."""
        assert confarg.dump(_StateHandInit(7)) == {"a": 5, "b": 2}

    def test_a_plain_class_root_is_dumped(self) -> None:
        """A plain-class root dumps by the rule a plain-class field follows."""
        assert confarg.dump(_StatePlain("a", 2)) == {"host": "a", "port": 2}

    def test_a_class_attribute_is_not_held(self) -> None:
        """A parameter that only the class attribute spells is refused, not written as the class's value."""
        with pytest.raises(ConfargError, match=r"only the class attribute _StateShadowed\.seed is set"):
            confarg.dump(_StateHolder(shadowed=_StateShadowed(seed=5)))

    @pytest.mark.parametrize(
        ("holder", "expected"),
        [
            pytest.param(_StateHolder(prop=_StateProperty(9)), {"prop": {"total": 9}}, id="property"),
            pytest.param(_StateHolder(slots=_StateSlots(3)), {"slots": {"x": 3}}, id="slot"),
            pytest.param(_StateHolder(dynamic=_StateDynamic(5)), {"dynamic": {"x": 5}}, id="getattr"),
            pytest.param(_StateHolder(nothing=_StateNoInit()), {"nothing": {}}, id="takes-nothing"),
            pytest.param(_StateHolder(new=_StateNewOnly(4)), {"new": {"x": 4}}, id="new-parameters"),
        ],
    )
    def test_what_a_plain_class_holds_is_written(self, holder: _StateHolder, expected: dict[str, Any]) -> None:
        """A property, a slot, ``__getattr__``, ``__new__``'s parameters and a class taking nothing all dump."""
        written = {k: v for k, v in confarg.dump(holder).items() if v is not None}
        assert written == expected


@_dc
class _StateComplex:
    z: complex = 1j


@_dc
class _StateLock:
    lock: _thread.LockType = field(default_factory=threading.Lock)


@_dc
class _StatePattern:
    pattern: re.Pattern[str] = field(default_factory=lambda: re.compile("a"))


class TestDumpRefusesAnUnsupportedLeaf:
    """``dump()`` refuses a value typed by a leaf construction does not build, as construction refuses it."""

    def test_a_complex_field_is_refused(self) -> None:
        """``complex`` is no leaf type confarg reads, so it is refused, naming the remedy (BUG-280)."""
        with pytest.raises(ConfargError) as exc_info:
            confarg.dump(_StateComplex())
        assert str(exc_info.value) == (
            "Cannot serialize complex at 'z': complex is no leaf type confarg reads, so the value would not"
            " load back. confarg.register_leaf_type(complex, ...) makes it one."
        )

    def test_a_lock_field_is_refused(self) -> None:
        """A lock holds state no attribute reaches, so it is refused, not written as a fresh lock's ``{}`` (BUG-268)."""
        held = _StateLock()
        held.lock.acquire()
        with pytest.raises(ConfargError, match=r"Cannot serialize lock at 'lock'.*register_leaf_type"):
            confarg.dump(held)

    def test_a_pattern_field_is_refused(self) -> None:
        """A compiled pattern takes nothing and holds C storage, so it is refused as a lock is (BUG-268).

        The remedy registers the class, whose registration reads every parameterization of it.
        """
        match = r"Cannot serialize Pattern\[str\] at 'pattern'.*register_leaf_type\(Pattern, \.\.\.\)"
        with pytest.raises(ConfargError, match=match):
            confarg.dump(_StatePattern())

    def test_construction_refuses_the_same_type(self) -> None:
        """The refusal is construction's: no value reads as a complex, only an instance is taken (BUG-293)."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Unsupported leaf type"):
            confarg.build(_StateComplex, {"z": "2j"})

    @pytest.mark.usefixtures("leaf_registry")
    def test_a_registered_complex_is_written(self) -> None:
        """Registered, the same field is written by its serializer."""
        confarg.register_leaf_type(complex, complex)
        assert confarg.dump(_StateComplex()) == {"z": "1j"}


# ---------------------------------------------------------------------------
# The date and time types, and the types a writer holds natively (FEAT-51)
# ---------------------------------------------------------------------------

_PLUS_2 = datetime.timezone(datetime.timedelta(hours=2))


@_dc
class _Schedule:
    when: datetime.date = datetime.date(2021, 2, 3)
    at: datetime.datetime = datetime.datetime(2021, 2, 3, 10, 20, 30, tzinfo=_PLUS_2)
    t: datetime.time = datetime.time(10, 20, 30, 500)
    span: datetime.timedelta = datetime.timedelta(days=-1, seconds=1)
    tz: datetime.timezone = datetime.UTC


_SCHEDULE_TEXT = {
    "when": "2021-02-03",
    "at": "2021-02-03T10:20:30+02:00",
    "t": "10:20:30.000500",
    "span": "-PT23H59M59S",
    "tz": "+00:00",
}


class TestDateAndTimeDump:
    """Each date and time type dumps as the ISO 8601 text its coercion reads back."""

    def test_written_as_iso_text(self) -> None:
        """A date, a datetime and a time as ``isoformat()``, a duration and an offset in ISO form."""
        assert confarg.dump(_Schedule()) == _SCHEDULE_TEXT

    def test_reads_back(self) -> None:
        """The dump builds the instance it came from."""
        assert confarg.build(_Schedule, confarg.dump(_Schedule())) == _Schedule()

    def test_a_datetime_is_written_by_its_own_type(self) -> None:
        """A datetime held where a date is declared keeps its time: it is a datetime, not the date it subclasses."""
        held = _Schedule(when=datetime.datetime(2021, 2, 3, 10))
        with pytest.warns(ConfargWarning, match="will not read back as datetime: date refuses it"):
            assert confarg.dump(held)["when"] == "2021-02-03T10:00:00"


class TestNativeTypes:
    """``native_types`` keeps the values of the registered leaf types it names as their objects."""

    def test_dump_writes_text_by_default(self) -> None:
        """The default dump is ready for any writer, JSON's included."""
        assert all(isinstance(v, str) for v in confarg.dump(_Schedule()).values())

    def test_named_types_are_kept(self) -> None:
        """``YAML_NATIVE_TYPES`` keeps a date and a datetime, and every other type stays text."""
        dumped = confarg.dump(_Schedule(), native_types=confarg.YAML_NATIVE_TYPES)
        assert dumped == {**_SCHEDULE_TEXT, "when": _Schedule().when, "at": _Schedule().at}

    def test_a_value_matches_by_its_own_type(self) -> None:
        """``(date,)`` keeps a date and still writes a datetime as text."""
        held = _Schedule(when=datetime.datetime(2021, 2, 3, 10))
        with pytest.warns(ConfargWarning, match="will not read back as datetime: date refuses it"):
            dumped = confarg.dump(held, native_types=(datetime.date,))
        assert dumped["when"] == "2021-02-03T10:00:00"
        assert confarg.dump(_Schedule(), native_types=(datetime.date,))["when"] == datetime.date(2021, 2, 3)

    @pytest.mark.parametrize("tp", [int, _Schedule, Optional[datetime.date]], ids=["int", "struct", "optional"])
    def test_a_type_no_registry_names_is_refused(self, tp: Any) -> None:
        """Nothing but a registered leaf is serialized to a form it could be kept from."""
        with pytest.raises(TypeError, match=r"native_types names .* which is no registered leaf type"):
            confarg.dump(_Schedule(), native_types=(tp,))

    def test_the_format_constants(self) -> None:
        """YAML and TOML hold a date and a datetime, JSON nothing; no writer holds every time."""
        assert (datetime.date, datetime.datetime) == confarg.YAML_NATIVE_TYPES
        assert (datetime.date, datetime.datetime) == confarg.TOML_NATIVE_TYPES
        assert confarg.JSON_NATIVE_TYPES == ()

    @pytest.mark.parametrize(
        ("name", "when_line"),
        [("c.yaml", "when: 2021-02-03"), ("c.toml", "when = 2021-02-03"), ("c.json", '"when": "2021-02-03"')],
    )
    def test_dump_file_writes_its_format_s_native_dates(self, tmp_path: Path, name: str, when_line: str) -> None:
        """YAML and TOML write their own dates, JSON a string, and each file reads back."""
        path = tmp_path / name
        confarg.dump_file(_Schedule(), path)
        assert when_line in path.read_text(encoding="utf-8")
        assert confarg.load(_Schedule, argv=[], env={}, files=[path]) == _Schedule()

    def test_dump_file_takes_a_set_of_its_own(self, tmp_path: Path) -> None:
        """``native_types=()`` writes every date as text, quoted in YAML."""
        path = tmp_path / "c.yaml"
        confarg.dump_file(_Schedule(), path, native_types=())
        assert "when: '2021-02-03'" in path.read_text(encoding="utf-8")

    def test_a_raw_dict_keeps_a_yaml_date_native(self, tmp_path: Path) -> None:
        """``merge()``'s dict of a YAML file writes its date back as a date, as it did before dates were leaves."""
        source = tmp_path / "in.yaml"
        source.write_text("when: 2021-02-03\n", encoding="utf-8")
        out = tmp_path / "out.yaml"
        confarg.dump_file(confarg.merge(_Schedule, argv=[], env={}, files=[source]), out)
        assert out.read_text(encoding="utf-8") == "when: 2021-02-03\n"

    def test_a_raw_dict_writes_text_to_json(self, tmp_path: Path) -> None:
        """The same dict written to JSON holds the date's text, which JSON's writer accepts."""
        source = tmp_path / "in.yaml"
        source.write_text("when: 2021-02-03\n", encoding="utf-8")
        out = tmp_path / "out.json"
        confarg.dump_file(confarg.merge(_Schedule, argv=[], env={}, files=[source]), out)
        assert '"when": "2021-02-03"' in out.read_text(encoding="utf-8")

    @pytest.mark.parametrize("name", ["c.yaml", "c.toml"])
    def test_a_sub_minute_offset_is_written_as_text(self, tmp_path: Path, name: str) -> None:
        """No writer reads back an offset with seconds, Paris' mean time before 1911, so that datetime stays text."""
        lmt = datetime.timezone(datetime.timedelta(minutes=9, seconds=21))
        held = _Schedule(at=datetime.datetime(1890, 1, 1, tzinfo=lmt))
        assert confarg.dump(held, native_types=confarg.YAML_NATIVE_TYPES)["at"] == "1890-01-01T00:00:00+00:09:21"
        path = tmp_path / name
        confarg.dump_file(held, path)
        assert confarg.load(_Schedule, argv=[], env={}, files=[path]) == held


_DumpedUserId = NewType("_DumpedUserId", int)
_DumpedTags = NewType("_DumpedTags", list[str])


@_dc
class _WithDumpedNewTypes:
    u: _DumpedUserId = _DumpedUserId(0)
    t: _DumpedTags = field(default_factory=lambda: _DumpedTags([]))


class TestANewTypeDumpsAsItsSupertype:
    """A ``NewType`` field dumps as its supertype's value, which builds it back."""

    def test_round_trip(self) -> None:
        """The dump holds the int and the list, and reads back as the object it came from."""
        obj = _WithDumpedNewTypes(u=_DumpedUserId(3), t=_DumpedTags(["z"]))
        assert confarg.dump(obj) == {"u": 3, "t": ["z"]}
        assert confarg.build(_WithDumpedNewTypes, confarg.dump(obj)) == obj


class TestAnAliasedUnionVariantDumps:
    """A union holding an aliased union dumps as the union written inline (BUG-278)."""

    @pytest.mark.parametrize(
        "values",
        [
            pytest.param({"num": 2.5, "maybe": None}, id="leaves"),
            pytest.param({"service": CacheConfig(ttl=600)}, id="struct-variant"),
        ],
    )
    def test_the_dump_is_the_inline_unions(self, values: dict[str, Any]) -> None:
        """No warning that the value will not read back, and no tag the inline union's dump leaves out."""
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            dumped = confarg.dump(WithAliasedVariants(**values))
        assert dumped == confarg.dump(WithInlineVariants(**values))
        assert confarg.build(WithAliasedVariants, dumped) == WithAliasedVariants(**values)


@_dc
class _UnreadKeys:
    pair: dict[tuple[int, int], int] = field(default_factory=dict)
    maybe: dict[int | tuple[int, int], int] = field(default_factory=dict)


class TestDumpRefusesAKeyTypeConstructionRefuses:
    """``dump()`` refuses a dict whose key type construction refuses, as it refuses such a value."""

    @pytest.mark.parametrize(
        ("name", "key", "spelled"),
        [
            pytest.param("pair", (1, 2), r"tuple\[int, int\]", id="tuple"),
            pytest.param("maybe", 1, r"int \| tuple\[int, int\]", id="union-with-a-variant-no-key-is"),
        ],
    )
    def test_refused_naming_the_key_type(self, name: str, key: Any, spelled: str) -> None:
        """Each key type ``_coerce_leaf`` refuses is refused, naming the dict's path."""
        with pytest.raises(ConfargError, match=rf"Cannot serialize {spelled} keys at '{name}'"):
            confarg.dump(_UnreadKeys(**{name: {key: 5}}))

    @pytest.mark.parametrize("name", ["pair", "maybe"])
    def test_construction_refuses_the_same_key_type(self, name: str) -> None:
        """The refusal is construction's: such a dict does not build either."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Unsupported leaf type"):
            confarg.build(_UnreadKeys, {name: {"1": 5}})


@_dc
class _ClassKeyed:
    kind: dict[type[Exception], int] = field(default_factory=dict)
    t: type = int


def _local_class() -> type[Exception]:
    class Inner(Exception):
        pass

    return Inner


class TestAClassKeyDumps:
    """A ``type[X]`` key is written as a ``type[X]`` value is: by the path that imports back as it (FEAT-73)."""

    def test_a_key_is_written_by_its_path_and_reads_back(self, tmp_path) -> None:
        """The path names the module that publishes the class, which the file loads back."""
        held = _ClassKeyed(kind={json.JSONDecodeError: 1, ValueError: 2})
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            assert confarg.dump(held) == {
                "kind": {"json.JSONDecodeError": 1, "builtins.ValueError": 2},
                "t": "builtins.int",
            }
            path = tmp_path / "held.yaml"
            confarg.dump_file(held, path)
        assert confarg.load(_ClassKeyed, files=[path], argv=[], env={}) == held

    def test_a_key_that_does_not_import_back_is_refused_as_a_key(self) -> None:
        """A class defined in a function has no path: the refusal names the dict it keys."""
        with pytest.raises(ConfargError, match=r"Cannot serialize class .*Inner'> as a key of the dict at 'kind': "):
            confarg.dump(_ClassKeyed(kind={_local_class(): 1}))

    def test_a_value_that_does_not_import_back_is_refused_at_its_field(self) -> None:
        """A ``type[X]`` value's refusal names its field, as every other refusal of ``dump()`` does."""
        with pytest.raises(ConfargError, match=r"Cannot serialize class .*Inner'> at 't': "):
            confarg.dump(_ClassKeyed(t=_local_class()))


@_dc
class _UnionKeyedState:
    u: dict[int | str, int] = field(default_factory=dict)
    n: dict[int | None, int] = field(default_factory=dict)


class TestAUnionKeyDumps:
    """A dict keyed by a union dumps each key as its variant writes it (BUG-261)."""

    def test_keys_that_read_back(self, tmp_path) -> None:
        """A key each variant reads back as itself is written as it is, and the file loads back."""
        held = _UnionKeyedState(u={1: 5, "a": 6}, n={None: 7, 2: 8})
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            assert confarg.dump(held) == {"u": {1: 5, "a": 6}, "n": {None: 7, 2: 8}}
            path = tmp_path / "held.yaml"
            confarg.dump_file(held, path)
        assert confarg.load(_UnionKeyedState, files=[path], argv=[], env={}) == held

    def test_a_key_another_variant_takes_warns(self) -> None:
        """The text ``'1'`` reads back as the int: the dump writes it, and warns, as for a value no cast pins."""
        with pytest.warns(ConfargWarning) as record:
            assert confarg.dump(_UnionKeyedState(u={"1": 5})) == {"u": {"1": 5}, "n": {}}
        assert [str(w.message) for w in record] == [
            "Key '1' at 'u' will not read back as str: int | str reads its text as 1.",
        ]


class _KeyStr(str):
    __slots__ = ()


class _KeyInt(int):
    __slots__ = ()


def _dumped(tp: Any, value: Any) -> tuple[dict[str, Any], list[str]]:
    """Return ``dump()`` of a field ``f`` of type *tp* holding *value*, and the warnings it gave."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        dumped = confarg.dump(make_target("f", tp)(f=value))
    return dumped, [str(w.message) for w in caught]


_DATE = datetime.date(2020, 1, 1)


class TestADictKeyThatDoesNotReadBackWarns:
    """Each key is asked whether its key type holds it and reads its text back as an equal value (BUG-314)."""

    @pytest.mark.parametrize(
        ("key_type", "key", "reason"),
        [
            pytest.param(int, "1", "as str: int reads its text as 1.", id="digits-of-an-int"),
            pytest.param(int, "x", "as str: int refuses its text.", id="refused"),
            pytest.param(str, 1, "as int: str reads its text as '1'.", id="int-in-str"),
            pytest.param(float, "1.5", "as str: float reads its text as 1.5.", id="digits-of-a-float"),
            pytest.param(bool, "true", "as str: bool reads its text as True.", id="word-of-a-bool"),
            pytest.param(bool, 1, "as int: bool reads its text as True.", id="equal-but-not-held"),
            pytest.param(IntColor, 1, "as int: IntColor reads its text as IntColor.RED.", id="value-of-an-int-enum"),
            pytest.param(Color, "red", "as str: Color reads its text as Color.RED.", id="value-of-an-enum"),
            pytest.param(Literal["a"], "c", "as str: Literal['a'] refuses its text.", id="outside-a-literal"),
            pytest.param(int | str, "1", "as str: int | str reads its text as 1.", id="union"),
        ],
    )
    def test_warns(self, key_type: Any, key: Any, reason: str) -> None:
        """The key is written as it stands, and the warning says what it reads back as."""
        spelled = key if isinstance(key, str) else json.dumps(key)
        assert _dumped(dict[key_type, str], {key: "v"}) == (
            {"f": {key: "v"}},
            [f"Key {spelled!r} at 'f' will not read back {reason}"],
        )

    def test_a_held_key_its_key_type_refuses_warns(self) -> None:
        """A bool is an int to a type checker, but no key of a ``dict[int, V]`` reads as one."""
        assert _dumped(dict[int, str], {True: "v"}) == (
            {"f": {True: "v"}},
            ["Key 'true' at 'f' will not read back as bool: int refuses its text."],
        )

    def test_a_datetime_its_date_key_type_refuses_warns(self) -> None:
        """A datetime is a date to a type checker, but its text reads as no date."""
        key = datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC)
        _, said = _dumped(dict[datetime.date, str], {key: "v"})
        assert said == [
            f"Key {key.isoformat()!r} at 'f' will not read back as datetime: date refuses its text.",
        ]

    @pytest.mark.parametrize(
        ("key_type", "key"),
        [
            pytest.param(int, 1, id="int"),
            pytest.param(str, "1", id="text"),
            pytest.param(str, _KeyStr("a"), id="str-subclass"),
            pytest.param(int | str, _KeyStr("a"), id="str-subclass-in-a-union"),
            pytest.param(int, _KeyInt(1), id="int-subclass"),
            pytest.param(int, IntColor.RED, id="int-enum-in-int"),
            pytest.param(float, 1, id="int-in-float"),
            pytest.param(float | str, 1, id="int-in-a-float-union"),
            pytest.param(float, math.inf, id="infinity"),
            pytest.param(float, math.nan, id="nan"),
            pytest.param(bool, True, id="bool"),
            pytest.param(Color, Color.RED, id="enum"),
            pytest.param(IntColor, IntColor.RED, id="int-enum"),
            pytest.param(Path, Path("a/b"), id="path"),
            pytest.param(datetime.date, _DATE, id="date"),
            pytest.param(Literal[1], 1, id="literal"),
            pytest.param(int | None, None, id="none"),
            pytest.param(Any, "a", id="text-under-any"),
        ],
    )
    def test_a_key_that_reads_back_is_silent(self, key_type: Any, key: Any) -> None:
        """A subclass and a widened int are held and read back equal, as the same values in a field are."""
        _, said = _dumped(dict[key_type, str], {key: "v"})
        assert said == []

    @pytest.mark.parametrize(
        ("field_type", "key", "reason"),
        [
            pytest.param(dict, 1, "as int: Any reads its text as '1'.", id="int-in-a-bare-dict"),
            pytest.param(dict, None, "as None: Any reads its text as 'null'.", id="none-in-a-bare-dict"),
            pytest.param(dict[Any, str], 1, "as int: Any reads its text as '1'.", id="int-under-an-any-key"),
            pytest.param(Any, 1, "as int: Any reads its text as '1'.", id="int-in-an-any-field"),
            pytest.param(Any, True, "as bool: Any reads its text as 'true'.", id="bool-in-an-any-field"),
            pytest.param(dict, Color.RED, "as Color: Any reads its text as 'red'.", id="enum-in-a-bare-dict"),
        ],
    )
    def test_a_key_with_no_key_type_warns_too(self, field_type: Any, key: Any, reason: str) -> None:
        """A file writes every key as its text, so an ``Any`` key that is no text does not come back."""
        text = "red" if isinstance(key, Color) else json.dumps(key)
        _, said = _dumped(field_type, {key: "v"})
        assert said == [f"Key {text!r} at 'f' will not read back {reason}"]

    def test_a_dict_foreign_to_its_field_warns_once(self) -> None:
        """The foreign warning already says the dict will not read back: its keys add nothing."""
        _, said = _dumped(int, {1: "v"})
        assert len(said) == 1
        assert said[0].startswith("Value at 'f' will not read back: its dict is no value of int")

    def test_a_native_date_key_is_silent_in_a_file(self, tmp_path) -> None:
        """A date a YAML writer holds natively reads back as the date."""
        target = make_target("f", dict[datetime.date, str])
        path = tmp_path / "held.yaml"
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            confarg.dump_file(target(f={_DATE: "v"}), path)
        assert confarg.load(target, files=[path], argv=[], env={}).f == {_DATE: "v"}


class TestTwoKeysWrittenAsOneAreRefused:
    """Two keys of one dict written alike are refused: the written dict cannot hold both (BUG-314)."""

    @pytest.mark.parametrize(
        ("field_type", "keys"),
        [
            pytest.param(dict[Path, int], (Path("a"), "a"), id="path-and-text"),
            pytest.param(dict[Color, int], (Color.RED, "red"), id="enum-and-text"),
            pytest.param(dict, (Color.RED, "red"), id="bare-dict"),
            pytest.param(Any, (Path("a"), "a"), id="any-field"),
        ],
    )
    def test_refused_naming_both(self, field_type: Any, keys: tuple[Any, Any]) -> None:
        """The refusal names both keys, in the dict's order, and what they are written as."""
        first, second = keys
        written = "a" if isinstance(first, Path) else "red"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConfargWarning)
            with pytest.raises(ConfargError) as refused:
                confarg.dump(make_target("f", field_type)(f={first: 1, second: 2}))
        assert (
            str(refused.value)
            == f"Cannot serialize the keys {first!r} and {second!r} at 'f': both are written {written!r}."
        )

    def test_keys_a_python_dict_tells_apart_are_kept(self) -> None:
        """``1`` and ``'1'`` are two written keys: ``dump()`` holds both, and only a file refuses them."""
        dumped, _ = _dumped(dict[int, str], {1: "a", "1": "b"})
        assert dumped == {"f": {1: "a", "1": "b"}}

    def test_a_dict_foreign_to_its_field_is_written_as_it_is(self) -> None:
        """A dict no type holds is written untyped when no spec spells it, so its keys stay apart."""
        dumped, said = _dumped(int, {Path("a"): 1, "a": 2})
        assert dumped == {"f": {Path("a"): 1, "a": 2}}
        assert len(said) == 1


class TestAUnionPicksTheVariantHoldingTheWholeValue:
    """Among the variants of one value's class, the first holding it whole writes it (BUG-307)."""

    @pytest.mark.parametrize(
        ("union", "value"),
        [
            pytest.param(list[int] | list[str], ["a"], id="list"),
            pytest.param(set[int] | set[str], {"a"}, id="set"),
            pytest.param(frozenset[int] | frozenset[str], frozenset({"a"}), id="frozenset"),
            pytest.param(dict[str, int] | dict[str, str], {"k": "v"}, id="dict-value"),
            pytest.param(dict[int, str] | dict[str, str], {"k": "v"}, id="dict-key"),
            pytest.param(tuple[int, ...] | tuple[str, ...], ("a",), id="variadic-tuple"),
            pytest.param(tuple[int, int] | tuple[str, str], ("a", "b"), id="fixed-tuple"),
            pytest.param(list[list[int]] | list[list[str]], [["a"]], id="nested"),
            pytest.param(list[int | None] | list[str], ["a"], id="item-union"),
            pytest.param(list[int] | list[float], [1.5], id="float-after-int"),
            pytest.param(Sequence[int] | Sequence[str], ["a"], id="abstract"),
            pytest.param(list[Box[int]] | list[Box[str]], [Box("a")], id="list-of-generic"),
            pytest.param(Box[list[int]] | Box[list[str]], Box(["a"]), id="generic-of-list"),
            pytest.param(list[int] | Any, ["a"], id="any-after-a-list"),
            pytest.param(list[int] | list[str] | Any, [1.5], id="any-after-two-lists"),
        ],
    )
    def test_silent_and_reads_back(self, union: Any, value: Any) -> None:
        """No warning, and the dump reads back equal."""
        target = make_target("f", union)
        dumped, said = _dumped(union, value)
        assert said == []
        assert confarg.build(target, dumped).f == value

    def test_a_widened_holder_of_the_whole_value_beats_an_exact_one(self) -> None:
        """The tuple is exactly a ``tuple[int, ...]``, but only ``Sequence[str]`` holds its item."""
        assert _dumped(tuple[int, ...] | Sequence[str], ("a",)) == ({"f": ["a"]}, [])

    def test_a_typed_variant_holding_it_whole_beats_any(self) -> None:
        """``Any`` is asked last, so a list of ints is still written by the ``list[int]``."""
        assert _dumped(list[int] | Any, [1]) == ({"f": [1]}, [])

    def test_an_exact_scalar_still_beats_a_widened_one(self) -> None:
        """``float | int`` writes ``1`` as the int it is."""
        assert _dumped(float | int, 1) == ({"f": 1}, [])

    def test_widening_counts_as_holding_an_item(self) -> None:
        """``list[float]`` holds ``[1]`` whole, and is first."""
        assert _dumped(list[float] | list[int], [1]) == ({"f": [1.0]}, [])

    def test_a_value_no_variant_holds_is_written_by_the_first_and_warns(self) -> None:
        """Nothing holds the mixed list whole, so the first variant writes it, naming the item."""
        dumped, said = _dumped(list[int] | list[str], [1, "a"])
        assert dumped == {"f": [1, "a"]}
        assert said[0].startswith("Value at 'f[1]' will not read back: its str is no value of int")

    def test_an_empty_collection_is_the_first_variants(self) -> None:
        """Every variant holds an empty list."""
        assert _dumped(list[int] | list[str], []) == ({"f": []}, [])

    def test_a_one_shot_iterator_is_not_consumed_by_the_pick(self) -> None:
        """A generator is walked only to be written, so every item reaches the dump."""
        assert _dumped(Iterable[int] | Iterable[str], (i for i in [1, 2])) == ({"f": [1, 2]}, [])

    def test_a_value_containing_itself_is_refused_as_such(self) -> None:
        """The walk stops at a value it is inside, and the dump refuses the cycle."""
        cyclic: list[Any] = []
        cyclic.append(cyclic)
        with pytest.raises(ConfargError, match="a value that contains itself"):
            confarg.dump(make_target("f", _Lists)(f=cyclic))

    def test_a_value_past_the_depth_bound_is_refused_as_such(self) -> None:
        """The walk stops at the bound, so the dump's own refusal is what a deep value meets."""
        deep: list[Any] = []
        for _ in range(1000):
            deep = [deep]
        with pytest.raises(ConfargError, match="nest"):
            confarg.dump(make_target("f", _Lists)(f=deep))

    def test_a_plain_field_still_names_the_item(self) -> None:
        """Outside a union the check stays by class, so the warning stays at the item."""
        _, said = _dumped(list[int], ["a"])
        assert said[0].startswith("Value at 'f[0]' will not read back")

    @pytest.mark.parametrize(
        ("union", "value"),
        [
            pytest.param(Box[list[int]] | Box[list[str]], Box(["a"]), id="generic-of-list"),
            pytest.param(Box[list[int]] | Any, Box(["a"]), id="generic-beside-any"),
        ],
    )
    def test_construction_still_takes_a_built_instance(self, union: Any, value: Any) -> None:
        """The pick that writes a value also reads a built one: the instance comes back itself."""
        assert construct(union, value) is value


type _Lists = list[_Lists] | list[int] | None


class TestAWidenedValueInAUnionReadsBackAsItsVariantReadsIt:
    """A value a variant holds only widened must read back as that variant reads the dump (drive-by of BUG-307)."""

    @pytest.mark.parametrize(
        ("union", "value", "written"),
        [
            pytest.param(float | str, 1, 1.0, id="int-in-float-beside-str"),
            pytest.param(float | bool, 1, 1.0, id="int-in-float-beside-bool"),
            pytest.param(Sequence[str] | int, ("a",), ["a"], id="tuple-in-sequence"),
            pytest.param(Sequence[int] | Sequence[str], ("a",), ["a"], id="tuple-in-two-sequences"),
            pytest.param(AbstractSet[str] | int, frozenset({"a"}), ["a"], id="frozenset-in-set"),
            pytest.param(Mapping[str, int] | int, MappingProxyType({"a": 1}), {"a": 1}, id="proxy-in-mapping"),
        ],
    )
    def test_silent(self, union: Any, value: Any, written: Any) -> None:
        """No other variant takes the dump, so nothing warns that one does."""
        assert _dumped(union, value) == ({"f": written}, [])


@_dc
class _Mark:
    x: int = 0


@_dc
class _SubMark(_Mark):
    y: int = 0


@_dc
class _SameMark(_Mark):
    pass


@_dc
class _RegisteredSubMark(_Mark):
    y: int = 0


class _OpaqueMark(_Mark):
    """Keeps nothing under the names of its parameters, so no tag spells it."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(args[0])


class _NoEqMark:
    def __init__(self, v: int) -> None:
        self.v = v


class _SubNoEqMark(_NoEqMark):
    pass


class _LossyMark:
    """A registered leaf whose serializer drops the decimals."""

    def __init__(self, v: float) -> None:
        self.v = v

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _LossyMark) and other.v == self.v

    def __hash__(self) -> int:
        return hash(self.v)


class _SubDay(datetime.date):
    pass


class _SubPath(Path):
    pass


class _PickyMark:
    """A registered leaf whose constructor takes one spelling, and which holds both, one of them unwritable."""

    def __init__(self, a: Any = None, b: Any = None) -> None:
        if (a is None) == (b is None):
            msg = "one of a or b"
            raise TypeError(msg)
        self.a = a or b.decode()
        self.b = b or a.encode()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _PickyMark) and other.a == self.a

    def __hash__(self) -> int:
        return hash(self.a)


class _SubPickyMark(_PickyMark):
    pass


class _Text(str):
    __slots__ = ()


class _Int(int):
    __slots__ = ()


class _Float(float):
    __slots__ = ()


class _RegisteredText(str):
    __slots__ = ()


class _Boom:
    """A registered leaf whose reader raises what no reader is expected to, and no tag spells."""

    def __init__(self, *args: Any) -> None:
        pass


class _EqRaises:
    """A registered leaf that cannot be compared, read back by its state."""

    def __init__(self, v: str) -> None:
        self.v = v

    def __eq__(self, other: object) -> bool:
        msg = "no compare"
        raise LookupError(msg)

    def __hash__(self) -> int:
        return 1


def _boom(value: object) -> _Boom:
    msg = "boom"
    raise RuntimeError(msg)


def _read_registered_sub_mark(value: object) -> _RegisteredSubMark:
    x, y = str(value).split(":")
    return _RegisteredSubMark(int(x), int(y))


@pytest.fixture
def _marks(leaf_registry: None) -> None:
    confarg.register_leaf_type(_Mark, lambda v: _Mark(int(v)), serialize=lambda m: str(m.x))
    confarg.register_leaf_type(_RegisteredSubMark, _read_registered_sub_mark, serialize=lambda m: f"{m.x}:{m.y}")
    confarg.register_leaf_type(_NoEqMark, lambda v: _NoEqMark(int(v)), serialize=lambda m: str(m.v))
    confarg.register_leaf_type(_LossyMark, lambda v: _LossyMark(float(v)), serialize=lambda m: round(m.v))
    confarg.register_leaf_type(
        _RegisteredText,
        lambda v: _RegisteredText(str(v).removeprefix("r:")),
        serialize=lambda t: f"r:{str.__str__(t)}",
    )
    confarg.register_leaf_type(_PickyMark, _PickyMark, serialize=lambda m: m.a)
    confarg.register_leaf_type(_Boom, _boom, serialize=lambda _: "x")
    confarg.register_leaf_type(_EqRaises, _EqRaises, serialize=lambda e: e.v)


def _class_tag(cls: type, **fields: Any) -> dict[str, Any]:
    """Return the dict whose class key names *cls*, beside *fields*."""
    return {"class": f"{cls.__module__}.{cls.__qualname__}", **fields}


_BIG = 10**400


@pytest.mark.usefixtures("_marks")
class TestARegisteredLeafsSubclassDumpsItsTag:
    """An unregistered subclass of a registered leaf is written by its tag when the tag reads back (BUG-309)."""

    @pytest.mark.parametrize(
        "tp",
        [
            pytest.param(_Mark, id="leaf"),
            pytest.param(_Mark | None, id="optional"),
            pytest.param(_Mark | int, id="union"),
            pytest.param(Any, id="any"),
        ],
    )
    def test_its_own_fields_are_kept(self, tp: Any) -> None:
        """The tag reads back as the subclass where the parent's form would drop its fields."""
        value = _SubMark(3, 4)
        dumped, said = _dumped(tp, value)
        assert (dumped, said) == ({"f": _class_tag(_SubMark, x=3, y=4)}, [])
        assert confarg.build(make_target("f", tp), dumped).f == value

    def test_one_with_no_state_of_its_own_is_tagged_too(self) -> None:
        """The class is what the parent's form would lose."""
        assert _dumped(_Mark, _SameMark(3)) == ({"f": _class_tag(_SameMark, x=3)}, [])

    def test_one_with_no_eq_is_the_same_when_it_dumps_back_as_the_same_tag(self) -> None:
        """The rebuilt object compares equal to nothing but itself, and holds the same state."""
        assert _dumped(_NoEqMark, _SubNoEqMark(3)) == ({"f": _class_tag(_SubNoEqMark, v=3)}, [])

    def test_a_list_item_and_a_dict_value_are_tagged(self) -> None:
        """The answer is the leaf's, wherever it sits."""
        assert _dumped(list[_Mark], [_SubMark(3, 4)]) == ({"f": [_class_tag(_SubMark, x=3, y=4)]}, [])
        assert _dumped(dict[str, _Mark], {"a": _SubMark(3, 4)}) == ({"f": {"a": _class_tag(_SubMark, x=3, y=4)}}, [])

    def test_it_loads_back_from_a_file(self, tmp_path: Path) -> None:
        """A tag is plain data every writer holds."""
        target = make_target("f", _Mark)
        path = tmp_path / "out.yaml"
        confarg.dump_file(target(f=_SubMark(3, 4)), path)
        assert confarg.load(target, files=[path], argv=[], env={}).f == _SubMark(3, 4)

    def test_one_no_tag_spells_is_written_as_its_parent_with_a_warning(self) -> None:
        """No tag reads back, so the parent's form is what is left, and it loses the class."""
        assert _dumped(_Mark, _OpaqueMark(3)) == (
            {"f": "3"},
            ["Value at 'f' will not read back as _OpaqueMark: _Mark reads it as _Mark(x=3)."],
        )

    def test_a_class_with_no_dotted_path_is_written_as_its_parent_with_a_warning(self) -> None:
        """A class defined in a function has no path a tag could name."""

        @_dc
        class Local(_Mark):
            y: int = 0

        assert _dumped(_Mark, Local(3, 4)) == (
            {"f": "3"},
            ["Value at 'f' will not read back as Local: _Mark reads it as _Mark(x=3)."],
        )

    @pytest.mark.parametrize(
        ("tp", "value", "written"),
        [
            pytest.param(datetime.date, _SubDay(2020, 1, 1), "2020-01-01", id="date"),
            pytest.param(Path, _SubPath("a"), "a", id="path"),
            pytest.param(_PickyMark, _SubPickyMark("a"), "a", id="tag-refused"),
            pytest.param(_PickyMark | None, _SubPickyMark("a"), "a", id="optional-tag-refused"),
        ],
    )
    def test_one_that_reads_back_equal_as_its_parent_is_silent(self, tp: Any, value: Any, written: Any) -> None:
        """No tag spells it, and nothing the program compares is lost; the tag tried leaves no warning of its own."""
        assert _dumped(tp, value) == ({"f": written}, [])


@pytest.mark.usefixtures("_marks")
class TestARegisteredValueIsTaggedWhenItsFormDoesNotReadBack:
    """A registered struct whose written form does not read back is written by the tag that does."""

    @pytest.mark.parametrize(
        "tp",
        [pytest.param(_Mark, id="leaf"), pytest.param(_Mark | int, id="union"), pytest.param(Any, id="any")],
    )
    def test_a_registered_subclass_in_its_parents_position(self, tp: Any) -> None:
        """The parent refuses the subclass's own form."""
        assert _dumped(tp, _RegisteredSubMark(3, 4)) == ({"f": _class_tag(_RegisteredSubMark, x=3, y=4)}, [])

    def test_a_registered_leaf_an_any_node_holds(self) -> None:
        """An ``Any`` node reads its form as text."""
        assert _dumped(Any, _Mark(3)) == ({"f": _class_tag(_Mark, x=3)}, [])

    def test_a_form_that_reads_back_is_kept(self) -> None:
        """The tag is only for what the form cannot carry."""
        assert _dumped(_Mark, _Mark(3)) == ({"f": "3"}, [])
        assert _dumped(_RegisteredSubMark, _RegisteredSubMark(3, 4)) == ({"f": "3:4"}, [])

    def test_a_serializer_that_loses_state(self) -> None:
        """Its form reads back as another value, and its tag holds the state."""
        assert _dumped(_LossyMark, _LossyMark(2.6)) == ({"f": _class_tag(_LossyMark, v=2.6)}, [])

    def test_a_value_foreign_to_its_field_is_written_as_an_any_node_holds_it(self) -> None:
        """A foreign value still says it does not read back."""
        dumped, said = _dumped(int, _Mark(3))
        assert dumped == {"f": _class_tag(_Mark, x=3)}
        assert len(said) == 1
        assert said[0].startswith("Value at 'f' will not read back: its _Mark is no value of int")


@pytest.mark.usefixtures("_marks")
class TestALeafThatDoesNotReadBackWarns:
    """Every leaf is asked whether it reads back, as a key is (BUG-317)."""

    @pytest.mark.parametrize(
        ("tp", "value", "written", "reason"),
        [
            pytest.param(int, True, True, "as bool: int refuses it.", id="bool-in-int"),
            pytest.param(float, True, True, "as bool: float refuses it.", id="bool-in-float"),
            pytest.param(int | None, True, True, "as bool: int refuses it.", id="bool-in-an-optional-int"),
            pytest.param(
                str,
                _RegisteredText("a"),
                "r:a",
                "as _RegisteredText: str reads it as 'r:a'.",
                id="registered-str",
            ),
            pytest.param(
                float,
                2**53 + 1,
                float(2**53 + 1),
                "as int: float reads it as 9007199254740992.0.",
                id="rounded",
            ),
            pytest.param(float, _BIG, _BIG, "as int: float reads it as inf.", id="too-large-for-a-float"),
            pytest.param(float | str, _BIG, _BIG, "as int: float reads it as inf.", id="too-large-in-a-union"),
        ],
    )
    def test_warns(self, tp: Any, value: Any, written: Any, reason: str) -> None:
        """The value is written as it stands, and the warning says what comes back."""
        assert _dumped(tp, value) == ({"f": written}, [f"Value at 'f' will not read back {reason}"])

    def test_a_datetime_in_a_date_field_warns(self) -> None:
        """A type checker reads a datetime as a date; construction refuses its text."""
        value = datetime.datetime(2020, 1, 1, 5, tzinfo=datetime.UTC)
        assert _dumped(datetime.date, value) == (
            {"f": value.isoformat()},
            ["Value at 'f' will not read back as datetime: date refuses it."],
        )

    def test_a_native_datetime_in_a_date_field_warns(self) -> None:
        """The object a writer holds is what construction is asked to read."""
        value = datetime.datetime(2020, 1, 1, 5, tzinfo=datetime.UTC)
        target = make_target("f", datetime.date)
        with pytest.warns(ConfargWarning, match="will not read back as datetime: date refuses it"):
            assert confarg.dump(target(f=value), native_types=(datetime.datetime,)) == {"f": value}

    @pytest.mark.parametrize(
        ("tp", "value", "where"),
        [
            pytest.param(list[int], [True], "f[0]", id="list-item"),
            pytest.param(tuple[int, int], (1, True), "f[1]", id="tuple-position"),
        ],
    )
    def test_the_warning_names_where_the_leaf_is(self, tp: Any, value: Any, where: str) -> None:
        """A leaf is asked at its own position."""
        _, said = _dumped(tp, value)
        assert said == [f"Value at '{where}' will not read back as bool: int refuses it."]

    def test_a_dict_value_is_asked_too(self) -> None:
        """A value of a dict is a leaf like any other."""
        dumped, said = _dumped(dict[str, int], {"a": True})
        assert dumped == {"f": {"a": True}}
        assert len(said) == 1
        assert "will not read back as bool: int refuses it." in said[0]

    @pytest.mark.parametrize(
        ("tp", "value"),
        [
            pytest.param(float, 1, id="int-in-float"),
            pytest.param(str, _Text("a"), id="str-subclass"),
            pytest.param(int, _Int(1), id="int-subclass"),
            pytest.param(float, _Float(1.5), id="float-subclass"),
            pytest.param(int, IntColor.RED, id="int-enum-in-int"),
            pytest.param(float, math.nan, id="nan"),
            pytest.param(float, _Float("nan"), id="nan-of-a-float-subclass"),
            pytest.param(float, math.inf, id="infinity"),
            pytest.param(Decimal, Decimal("NaN"), id="decimal-nan"),
            pytest.param(Decimal, Decimal("sNaN"), id="decimal-signaling-nan"),
            pytest.param(Decimal, Decimal("1.5"), id="decimal"),
            pytest.param(Path, Path("a/b"), id="path"),
            pytest.param(datetime.date, _DATE, id="date"),
            pytest.param(bool, True, id="bool"),
            pytest.param(Color, Color.RED, id="enum"),
            pytest.param(Literal[1], 1, id="literal"),
            pytest.param(int | None, 1, id="optional"),
        ],
    )
    def test_one_that_reads_back_is_silent(self, tp: Any, value: Any) -> None:
        """A value reads back when construction reads it as an equal value; the class need not match."""
        _, said = _dumped(tp, value)
        assert said == []

    def test_a_native_date_is_silent(self) -> None:
        """Construction reads the date object a writer holds."""
        target = make_target("f", datetime.date)
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            assert confarg.dump(target(f=_DATE), native_types=(datetime.date,)) == {"f": _DATE}

    def test_a_value_with_no_eq_reads_back_by_what_it_dumps_as(self) -> None:
        """It compares equal to nothing but itself, and the rebuilt one dumps back as the same form."""
        assert _dumped(_NoEqMark, _NoEqMark(3)) == ({"f": "3"}, [])


@pytest.mark.usefixtures("_marks")
class TestAFailingReadBackLeavesTheDumpWhole:
    """A reader or an ``__eq__`` may raise anything: the dump finishes, and reports what it could not read."""

    def test_a_reader_that_raises_warns_with_its_cause(self) -> None:
        """A value is written, and the exception named."""
        assert _dumped(_Boom, _Boom()) == (
            {"f": "x"},
            ["Value at 'f' will not read back as _Boom: _Boom refuses it (RuntimeError: boom)."],
        )

    def test_a_reader_that_raises_in_a_union_warns_once(self) -> None:
        """Only the leaf says so: no other variant took the value."""
        assert _dumped(_Boom | int, _Boom()) == (
            {"f": "x"},
            ["Value at 'f' will not read back as _Boom: _Boom refuses it (RuntimeError: boom)."],
        )

    def test_a_reader_that_raises_on_a_key_warns_with_its_cause(self) -> None:
        """A key is asked by the same rule."""
        key = _Boom()
        assert _dumped(dict[_Boom, int], {key: 1}) == (
            {"f": {"x": 1}},
            ["Key 'x' at 'f' will not read back as _Boom: _Boom refuses its text (RuntimeError: boom)."],
        )

    def test_an_eq_that_raises_decides_nothing(self) -> None:
        """The same class dumping back as the same form is the same value."""
        assert _dumped(_EqRaises, _EqRaises("a")) == ({"f": "a"}, [])

    def test_a_signaling_nan_in_a_union_is_silent(self) -> None:
        """``Decimal('sNaN') == x`` raises, and construction reads it fine."""
        assert _dumped(Decimal | int, Decimal("sNaN")) == ({"f": "sNaN"}, [])


@pytest.mark.usefixtures("_marks")
class TestAUnionVariantReadsBackByEqualValue:
    """A union asks that the value comes back equal and that its variant holds it, not that the class matches."""

    @pytest.mark.parametrize(
        ("tp", "value", "written"),
        [
            pytest.param(int | str, IntColor.RED, 1, id="int-enum"),
            pytest.param(str | int, _Text("a"), "a", id="str-subclass"),
            pytest.param(datetime.date | int, _SubDay(2020, 1, 1), "2020-01-01", id="date-subclass"),
            pytest.param(Path | int, _SubPath("a"), "a", id="path-subclass"),
        ],
    )
    def test_a_subclass_its_variant_reads_back_equal_is_silent(self, tp: Any, value: Any, written: Any) -> None:
        """No other variant takes it, so nothing is cast or warned of."""
        assert _dumped(tp, value) == ({"f": written}, [])

    def test_a_bool_its_int_variant_refuses_warns_once(self) -> None:
        """The refusal is the leaf's own: no other variant took it."""
        said = ["Value at 'f' will not read back as bool: int refuses it."]
        assert _dumped(int | str, value=True) == ({"f": True}, said)

    def test_a_datetime_its_date_variant_refuses_warns_once(self) -> None:
        """The refusal is the leaf's own: no other variant took it."""
        value = datetime.datetime(2020, 1, 1, 5, tzinfo=datetime.UTC)
        assert _dumped(datetime.date | int, value) == (
            {"f": value.isoformat()},
            ["Value at 'f' will not read back as datetime: date refuses it."],
        )

    def test_another_variants_equal_value_is_still_cast(self) -> None:
        """``Decimal`` steals the float and compares equal to it, but what comes back is no float."""
        dumped, said = _dumped(Decimal | float, 1.5)
        assert dumped == {"f": {"__cast__": "float", "__value__": 1.5}}
        assert said == []


class _DumpLimits(TypedDict):
    """A TypedDict with a required key and a ``NotRequired`` one."""

    cpu: int
    mem: NotRequired[str]


class _DumpTwin(TypedDict):
    """A TypedDict holding every value ``_DumpLimits`` holds with no ``mem``."""

    cpu: int


class _DumpTree(TypedDict):
    """A TypedDict holding itself."""

    child: NotRequired[_DumpTree]


@_dc
class _WithDumpTypedDicts:
    """TypedDict fields, alone, in a union of two, and recursive."""

    limits: _DumpLimits = field(default_factory=lambda: _DumpLimits(cpu=1))
    twins: _DumpLimits | _DumpTwin | None = None
    tree: _DumpTree | None = None


class TestATypedDictDumpsTheKeysItHolds:
    """What ``dump()`` writes of a TypedDict value (FEAT-45)."""

    def test_an_absent_key_is_left_out_and_reads_back(self) -> None:
        """The dump writes the keys the value holds, which build the value again.

        A dict carries no class, so a union whose variants both hold it is written with the
        class key of the first, which builds an equal dict.
        """
        twin = f"{__name__}._DumpTwin"
        cfg = confarg.from_dict(_WithDumpTypedDicts, {"limits": {"cpu": 2}, "twins": {"class": twin, "cpu": 1}})
        dumped = confarg.dump(cfg)
        assert dumped["limits"] == {"cpu": 2}
        assert dumped["twins"] == {"class": f"{__name__}._DumpLimits", "cpu": 1}
        assert confarg.from_dict(_WithDumpTypedDicts, dumped) == cfg

    @pytest.mark.parametrize(
        "limits",
        [{"cpu": 1, "gpu": 2}, {"mem": "x"}, {"cpu": "1"}],
        ids=["extra", "missing", "type"],
    )
    def test_a_dict_that_is_no_value_of_it_warns(self, limits: dict[str, object]) -> None:
        """A dict holding an undeclared key, lacking a required one or holding a wrong type would not read back."""
        with pytest.warns(ConfargWarning, match="will not read back"):
            confarg.dump(_WithDumpTypedDicts(limits=limits))  # ty: ignore[invalid-argument-type]  # no _DumpLimits

    def test_a_dict_holding_itself_ends_the_walk(self) -> None:
        """A self-containing dict under a recursive TypedDict is refused, not recursed into without end."""
        loop: dict[str, object] = {}
        loop["child"] = loop
        with pytest.raises(ConfargError):
            confarg.dump(_WithDumpTypedDicts(tree=loop))  # ty: ignore[invalid-argument-type]  # no _DumpTree
