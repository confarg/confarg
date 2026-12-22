# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Contract tests: every CLI integration must behave exactly like ``confarg.load()``.

All tests here run against the parametrised ``loader`` fixture (vanilla,
argparse, click, typer, cyclopts) or one of its subsets.  Behavior shared by the
integrations belongs here, written once; only genuinely framework-specific
behavior (help text, registration idioms, completion) stays in the per-backend
test directories.

List-field CLI syntax intentionally differs between integrations and stays
visible: ``TestListSpaceSeparated`` runs on vanilla/argparse/cyclopts and
``TestListRepeatedFlags`` on click/typer/cyclopts.
"""

from __future__ import annotations

import collections
import collections.abc
import dataclasses
import json
import math
import re
import sys
import warnings
from collections.abc import (
    Callable,  # used in a runtime dataclass annotation confarg resolves via get_type_hints
)
from dataclasses import InitVar, dataclass
from dataclasses import field as dataclasses_field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, Flag, IntEnum, StrEnum
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Final,
    Literal,
    NamedTuple,
    NewType,
    NotRequired,
    Protocol,
    Required,
    TypedDict,
    Unpack,
    runtime_checkable,
)
from uuid import UUID

import pytest
import typing_extensions

import confarg
import confarg.cli._build as build_mod
from confarg import _depth
from confarg._files import INCLUDE_KEY
from confarg._import import dotted_name
from confarg._merge import (
    DICT_DELETE,
    ListOp,
)
from confarg.cli import FieldMeta, FlagSpec
from confarg.cli._build import _whole_root_spec, build_dynamic_flags, build_static_flags
from confarg.cli.argparse import make_parser
from confarg.exceptions import (
    AmbiguousUnionError,
    ConfargError,
    ConfargErrorGroup,
    ConfargWarning,
    InvalidConfigFileError,
    MissingFieldError,
    MissingReferenceError,
    TypeCoercionError,
    UnknownArgumentError,
    UnsafeExpressionError,
)
from tests import _descriptors as _d
from tests import _generics as _g
from tests._loaders import ArgparseLoader, ClickLoader, CycloptsLoader, TyperLoader, VanillaLoader
from tests.conftest import (
    AppConfig,
    CacheConfig,
    DbConfig,
    OneOf,
    WithAliasedVariants,
    WithCollections,
    WithInlineVariants,
    make_target,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from tests._loaders import ConfargLoader

# ---------------------------------------------------------------------------
# Shared dataclasses
# ---------------------------------------------------------------------------


@dataclass
class Simple:
    """Simple flat dataclass with defaults."""

    host: str = "localhost"
    port: int = 8080


@dataclass
class Nested:
    """Dataclass with a nested struct field."""

    db: Simple = dataclasses.field(default_factory=Simple)
    debug: bool = False


@dataclass
class WithCsvRows:
    """Dataclass whose list field is populated from a CSV include."""

    db: list[Simple] = dataclasses.field(default_factory=list)


@dataclass
class WithList:
    """Dataclass with a list field."""

    tags: list[str] = dataclasses.field(default_factory=list)


@dataclass
class _WithSetTags:
    """Dataclass whose varlen collection is a set."""

    tags: set[str] = dataclasses.field(default_factory=set)


@dataclass
class _WithVarTuple:
    """Dataclass whose varlen collection is a homogeneous tuple."""

    tags: tuple[str, ...] = ()


@dataclass
class _WithTagsAndName:
    """A varlen collection with a scalar neighbour, to check what a bare flag consumes."""

    tags: list[str] = dataclasses.field(default_factory=list)
    name: str = "default"


@dataclass
class WithOptional:
    """Dataclass with an optional field."""

    name: str = "default"
    label: str | None = None


class Color(Enum):
    """Color enumeration for enum tests."""

    RED = "red"
    GREEN = "green"
    BLUE = "blue"


@dataclass
class WithEnum:
    """Dataclass with an Enum field."""

    color: Color = Color.RED


@dataclass
class WithLiteral:
    """Dataclass with a Literal field."""

    level: Literal["debug", "info", "warning"] = "info"


@dataclass
class _WithStrFloat:
    input: str | float


@dataclass
class _WithStrBool:
    input: str | bool


class _StealMarker:
    """Module-level class used as a dotted-path target for str | type stealing tests."""


@dataclass
class _WithStrType:
    value: str | type


@dataclass
class _WithType:
    value: type


@dataclass
class _WithStrColor:
    value: str | Color


@dataclass
class _WithIntFloat:
    value: int | float = 0


@dataclass
class _WithIntDecimal:
    value: int | Decimal = 0


@dataclass
class _WithFloatTimeout:
    timeout: float = 0.5


@dataclass
class _WithIntFloatDefaults:
    """Float sequences whose defaults a class wrote as ints."""

    t: tuple[float, float] = (0, 0)
    v: tuple[float, ...] = (0, 1)


@dataclass
class _PlainCastScalars:
    """Scalar leaf fields of each castable type, for plain-field force-cast tests (BUG-72)."""

    host: str = "h"
    port: int = 1
    ratio: float = 0.5
    enabled: bool = False


@dataclass
class _OptionalScalar:
    note: str | None = None


@dataclass
class _NestedPlainCast:
    inner: _PlainCastScalars = dataclasses_field(default_factory=_PlainCastScalars)


@dataclass
class _NestedForCastAdmission:
    n: int = 0


@dataclass
class _CastAdmissionCfg:
    """A field of every non-leaf shape, for the cast-admission contract (BUG-93, BUG-210)."""

    u: tuple[int, int] = (0, 0)
    nested: _NestedForCastAdmission = dataclasses_field(default_factory=_NestedForCastAdmission)
    items: list[int] = dataclasses_field(default_factory=list)
    p: Path = Path()


@dataclass
class _UnionScalarCfg:
    """The two unions of BUG-94's repro, for the cast-admission contract."""

    a: int | float = 0
    b: str | bool = "b"


@dataclass
class _CastOpts:
    scale: float = 1.0


@dataclass
class _CastStructUnionCfg:
    """A union holding a struct beside scalars (BUG-299)."""

    u: int | float | _CastOpts = 1


@dataclass
class _CastIntMember:
    """A struct variant whose member is spelled like the ``int`` cast."""

    int: str = ""  # spelled like a cast on purpose


@dataclass
class _CastMemberUnionCfg:
    """Unions whose struct or taggable-leaf variant holds a member named ``int`` beside the ``int`` variant."""

    u: int | _CastIntMember = 0
    v: int | UUID = 0


@dataclass
class _CastDictKeyUnionCfg:
    """Unions whose dict variant reads a cast word as a key, beside the scalar it names."""

    u: int | dict[str, int] = 0
    w: str | list[str] | dict[str, str] = ""


@dataclass
class _CastHolderBase:
    """A base whose subclass declares the struct union as a field of its own (BUG-299, BUG-113)."""


@dataclass
class _CastHolderSub(_CastHolderBase):
    u: int | float | _CastOpts = 1


@dataclass
class _CastHolderCfg:
    item: _CastHolderBase = dataclasses_field(default_factory=_CastHolderBase)


@dataclass
class _CastBranchA:
    x: int | str = 0


@dataclass
class _CastBranchB:
    x: float | str = 0.0


@dataclass
class _CastBranchCfg:
    """A union of structs typing the same field differently, for the cast-admission contract (BUG-214)."""

    u: _CastBranchA | _CastBranchB = dataclasses_field(default_factory=_CastBranchA)


class _Point(NamedTuple):
    """Fixed-length sequence with named fields."""

    x: int
    y: int


@dataclass
class _RunInner:
    """A list a run of tokens fills, one level down."""

    tags: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _RunHolder:
    """A struct holding the list, so a write can replace it from above."""

    inner: _RunInner = dataclasses_field(default_factory=_RunInner)


@dataclass
class _WithIntPair:
    pair: tuple[int, int] = (0, 0)


@dataclass
class _WithMixedPair:
    pair: tuple[int, str] = (0, "zero")


@dataclass
class _WithPoint:
    pair: _Point = dataclasses_field(default_factory=lambda: _Point(0, 0))


@dataclass
class _PointScale:
    """A namedtuple field beside a scalar an expression over it fills."""

    pair: _Point = dataclasses_field(default_factory=lambda: _Point(0, 0))
    scale: int = 0


@dataclass
class _WithOptionalPoint:
    pair: _Point | None = None


@dataclass
class _WithOptionalIntPair:
    pair: tuple[int, int] | None = None


@dataclass
class _ShapeInner:
    a: int = 0


@dataclass
class _WithManyShapes:
    """Unions with a sequence variant and no varlen one, whose bare flag spells every shape it takes (BUG-176)."""

    two_or_three: tuple[int, int] | tuple[int, int, int] = (0, 0)
    pair_or_int: tuple[int, int] | int = 0
    pair_or_inner: tuple[int, int] | _ShapeInner | None = None
    pair_or_map: tuple[int, int] | dict[str, int] | None = None
    pair_or_fn: tuple[str, str] | Callable[[], int] | None = None
    same_twice: tuple[int, int] | tuple[str, str] = (0, 0)


@dataclass
class _WithPointMap:
    """Fixed-arity values under dict keys, set through a subkey flag."""

    pts: dict[str, _Point] = dataclasses_field(default_factory=dict)


@dataclass
class _WithPairMap:
    """Fixed-length tuples under dict keys, set through a subkey flag (BUG-198)."""

    pairs: dict[str, tuple[int, int]] = dataclasses_field(default_factory=dict)


@dataclass
class _Scale:
    """A struct beside a fixed-length sequence in a union."""

    n: int = 0


@dataclass
class _WithPointOrStruct:
    """Unions of a fixed-length sequence and a struct, whose flags vanilla consumes greedily."""

    u: _Point | _Scale = dataclasses_field(default_factory=_Scale)
    t: tuple[int, int] | _Scale = dataclasses_field(default_factory=_Scale)


class _Inner(NamedTuple):
    """A namedtuple nested inside another namedtuple's field."""

    a: int = 0
    b: str = "x"


@dataclass
class _InnerStruct:
    """A struct nested inside a namedtuple's field."""

    a: int = 0


class _PtNested(NamedTuple):
    """A namedtuple one of whose fields is itself structured (BUG-68)."""

    inner: _Inner | None = None
    x: int = 0


@dataclass
class _WithNestedPoint:
    pt: _PtNested = dataclasses_field(default_factory=_PtNested)


class _PtPlainNested(NamedTuple):
    """The same shape without Optional, whose field's flag is a fixed-arity one (BUG-68)."""

    inner: _Inner = _Inner(0, "w")
    x: int = 0


@dataclass
class _WithPlainNestedPoint:
    pt: _PtPlainNested = dataclasses_field(default_factory=_PtPlainNested)


class _PtStructField(NamedTuple):
    """A namedtuple whose structured field is a struct, not a namedtuple (BUG-68)."""

    inner: _InnerStruct = _InnerStruct()
    x: int = 0


@dataclass
class _WithStructFieldPoint:
    pt: _PtStructField = dataclasses_field(default_factory=_PtStructField)


class _PtOptionalStructField(NamedTuple):
    """The same struct field under Optional, whose union has no sequence variant (BUG-68)."""

    inner: _InnerStruct | None = None
    x: int = 0


@dataclass
class _WithOptionalStructFieldPoint:
    pt: _PtOptionalStructField = dataclasses_field(default_factory=_PtOptionalStructField)


class _PtCollections(NamedTuple):
    """A namedtuple whose fields are no structs and still no scalars (BUG-112)."""

    x: int = 0
    tags: list[str] = []  # noqa: RUF012  # a namedtuple field, never mutated
    ids: set[int] = set()  # noqa: RUF012  # a namedtuple field, never mutated
    opt: list[int] | None = None
    pair: tuple[int, int] = (0, 0)


@dataclass
class _WithCollectionsPoint:
    pt: _PtCollections = dataclasses_field(default_factory=_PtCollections)


@dataclass
class _NtSQLite:
    dbpath: str = ""


@dataclass
class _NtServer:
    port: int = 0


class _PtUnionField(NamedTuple):
    """A namedtuple whose field is a union of structs, which a struct's field takes the tag of (BUG-112)."""

    db: _NtSQLite | _NtServer = _NtSQLite()


@dataclass
class _WithUnionFieldPoint:
    pt: _PtUnionField = dataclasses_field(default_factory=_PtUnionField)


class _DefPoint(NamedTuple):
    """A namedtuple whose fields all default, so one sub-flag can fill the rest (BUG-80)."""

    x: int = 0
    y: int = 0


@dataclass
class _WithDefPoint:
    pair: _DefPoint = dataclasses_field(default_factory=_DefPoint)


@dataclass
class _WithOptionalIntList:
    input: list[int] | None = None


@dataclass
class _WithStrTuple:
    input: str | tuple[str, str]


@dataclass
class _WithStrList:
    input: str | list[str]


@dataclass
class _WithIntList:
    input: int | list[int]


@dataclass
class _WithBoolList:
    input: bool | list[str]


@dataclass
class _WithStrBoolList:
    values: list[str | bool] = dataclasses.field(default_factory=list)


@dataclass
class _WithIntNoneList:
    values: list[int | None] = dataclasses.field(default_factory=list)


@dataclass
class _BaseDB:
    """Abstract base database config (inheritance dispatch)."""


@dataclass
class _SQLiteDB(_BaseDB):
    dbpath: str


@dataclass
class _ServerDB(_BaseDB):
    host: str
    port: int


@dataclass
class _NestedDB:
    """Struct whose field is a base class with subclasses (nested inheritance dispatch)."""

    db: _BaseDB = dataclasses.field(default_factory=_BaseDB)


@dataclass
class _DiamondBase:
    """Base whose subclasses form a diamond: _DiamondJoin inherits two paths to it."""


@dataclass
class _DiamondLeft(_DiamondBase):
    left: int = 0


@dataclass
class _DiamondRight(_DiamondBase):
    right: int = 1


@dataclass
class _DiamondJoin(_DiamondLeft, _DiamondRight):
    join: int = 2


@dataclass
class _RootSQLite:
    """SQLite config for union-root tests."""

    dbpath: str


@dataclass
class _RootDBServer:
    """DB server config for union-root tests."""

    host: str
    port: int
    name: str


_RootDBConfig: Any = _RootSQLite | _RootDBServer


@dataclass
class _RootMariaDBTyped:
    """MariaDB variant with a Literal discriminator."""

    type: Literal["mariadb"] = "mariadb"
    host: str = ""


@dataclass
class _RootPostgreTyped:
    """PostgreSQL variant with a Literal discriminator."""

    type: Literal["postgres"] = "postgres"
    host: str = ""


_RootTypedDBConfig: Any = _RootMariaDBTyped | _RootPostgreTyped


@dataclass
class _WithAnyField:
    """A field the two-gate JSON magic can't reach — only ``.json`` decodes it."""

    data: Any = None


@dataclass
class _WithAnyVariants:
    """Typed variants beside ``Any``, which takes only what they refuse (BUG-117)."""

    x: int | Any = None
    p: Path | Any = None


@dataclass
class _AnyBuilt:
    """A class an ``Any`` field builds from a ``class:`` spec (FEAT-42)."""

    a: int = 0
    tags: list[str] = dataclasses.field(default_factory=list)


def _any_triple(x: int) -> int:
    """A function an ``Any`` field calls from a ``call:`` spec (FEAT-42)."""
    return 3 * x


@dataclass
class _WithJsonNamedField:
    """A field literally named ``json`` (a cast word): the real field must win."""

    json: int = 0


@dataclass
class _InnerJson:
    json: int = 0


@dataclass
class _OuterInner:
    inner: _InnerJson = dataclasses.field(default_factory=_InnerJson)


@dataclass
class _WithDictField:
    d: dict[str, int] = dataclasses.field(default_factory=dict)


@dataclass
class _WithBareDictField:
    d: dict = dataclasses.field(default_factory=dict)


# ---------------------------------------------------------------------------
# Loading basics
# ---------------------------------------------------------------------------


class TestLoadContract:
    """Core load behavior every integration must share."""

    def test_scalar_values(self, loader: ConfargLoader) -> None:
        """CLI values are coerced to the field types."""
        cfg = loader.load(Simple, argv=["--host", "myhost", "--port", "9090"], env={})
        assert cfg.host == "myhost"
        assert cfg.port == 9090

    def test_defaults_used_when_not_provided(self, loader: ConfargLoader) -> None:
        """Omitted options fall back to dataclass defaults."""
        cfg = loader.load(Simple, argv=[], env={})
        assert cfg.host == "localhost"
        assert cfg.port == 8080

    def test_only_cli_values_override_defaults(self, loader: ConfargLoader) -> None:
        """Provided options override defaults; omitted ones keep them."""
        cfg = loader.load(Simple, argv=["--host", "explicit"], env={})
        assert cfg.host == "explicit"
        assert cfg.port == 8080

    def test_nested(self, loader: ConfargLoader) -> None:
        """Dotted options are nested into the correct sub-struct."""
        cfg = loader.load(Nested, argv=["--db.host", "db1", "--debug", "true"], env={})
        assert cfg.db.host == "db1"
        assert cfg.debug is True

    def test_missing_required_raises(self, loader: ConfargLoader) -> None:
        """Each required field absent from all sources raises a MissingFieldError, together in a group (FEAT-5)."""
        with pytest.raises(ConfargErrorGroup) as caught:
            loader.load(DbConfig, argv=[], env={})
        assert [type(e) for e in caught.value.exceptions] == [MissingFieldError] * 3

    def test_optional_field_absent(self, loader: ConfargLoader) -> None:
        """Optional fields default to None when absent."""
        cfg = loader.load(WithOptional, argv=[], env={})
        assert cfg.name == "default"
        assert cfg.label is None

    def test_optional_field_provided(self, loader: ConfargLoader) -> None:
        """Optional fields are set when provided."""
        cfg = loader.load(WithOptional, argv=["--label", "hello"], env={})
        assert cfg.label == "hello"

    def test_bare_dict_field_takes_a_subkey_flag(self, loader: ConfargLoader) -> None:
        """A bare ``dict`` field is a dict field, so a subkey flag addresses it (BUG-187)."""
        cfg = loader.load(_WithBareDictField, argv=["--d.x", "1"], env={})
        assert cfg.d == {"x": "1"}

    def test_enum_by_value(self, loader: ConfargLoader) -> None:
        """Enum fields accept enum values (not just names)."""
        cfg = loader.load(WithEnum, argv=["--color", "blue"], env={})
        assert cfg.color is Color.BLUE

    def test_literal_field(self, loader: ConfargLoader) -> None:
        """Literal fields accept their member values."""
        cfg = loader.load(WithLiteral, argv=["--level", "warning"], env={})
        assert cfg.level == "warning"

    def test_env_vars(self, loader: ConfargLoader) -> None:
        """Environment variables are merged at lower priority than CLI."""
        cfg = loader.load(
            Simple,
            argv=[],
            env={"MYAPP_HOST": "envhost", "MYAPP_PORT": "1234"},
            env_prefix="MYAPP_",
        )
        assert cfg.host == "envhost"
        assert cfg.port == 1234

    def test_cli_overrides_env(self, loader: ConfargLoader) -> None:
        """CLI values have higher priority than env vars."""
        cfg = loader.load(
            Simple,
            argv=["--host", "clihost"],
            env={"MYAPP_HOST": "envhost"},
            env_prefix="MYAPP_",
        )
        assert cfg.host == "clihost"

    def test_env_disabled_by_default(self, loader: ConfargLoader) -> None:
        """Env vars are ignored when env_prefix is None (the default)."""
        cfg = loader.load(Simple, argv=[], env={"HOST": "envhost", "PORT": "9999"})
        assert cfg.host == "localhost"
        assert cfg.port == 8080


# ---------------------------------------------------------------------------
# List syntax — intentionally split per convention
# ---------------------------------------------------------------------------


class TestListSpaceSeparated:
    """Space-separated list values (vanilla, argparse, cyclopts)."""

    def test_list_field(self, space_sep_loader: ConfargLoader) -> None:
        """--tags a b c collects into a list."""
        cfg = space_sep_loader.load(WithList, argv=["--tags", "a", "b", "c"], env={})
        assert cfg.tags == ["a", "b", "c"]


class TestListRepeatedFlags:
    """Repeated-flag list values (click, typer, cyclopts)."""

    def test_list_field(self, repeated_loader: ConfargLoader) -> None:
        """--tags a --tags b collects into a list."""
        cfg = repeated_loader.load(WithList, argv=["--tags", "x", "--tags", "y"], env={})
        assert cfg.tags == ["x", "y"]


# ---------------------------------------------------------------------------
# Repeating a multi-token flag means the same thing everywhere
# ---------------------------------------------------------------------------


class TestRepeatedFlagAccumulationContract:
    """A repeated multi-token flag accumulates its tokens, in every front-end.

    Which spelling a framework accepts diverges; what repeating a flag means does
    not. ``--tags x --tags y`` is a second spelling of ``--tags x y`` everywhere, so
    these cases use the repeated form every front-end accepts (BUG-37).
    """

    def test_varlen_list_repeated(self, loader: ConfargLoader) -> None:
        """--tags x --tags y accumulates into ['x', 'y']."""
        cfg = loader.load(WithList, argv=["--tags", "x", "--tags", "y"], env={})
        assert cfg.tags == ["x", "y"]

    def test_varlen_list_repeated_three_times(self, loader: ConfargLoader) -> None:
        """Every occurrence contributes, in argv order."""
        cfg = loader.load(WithList, argv=["--tags", "x", "--tags", "y", "--tags", "z"], env={})
        assert cfg.tags == ["x", "y", "z"]

    def test_union_seq_repeated_builds_the_sequence(self, loader: ConfargLoader) -> None:
        """--input 1 --input 2 fills the list variant of int | list[int]."""
        cfg = loader.load(_WithIntList, argv=["--input", "1", "--input", "2"], env={})
        assert cfg.input == [1, 2]

    def test_repeated_json_array_tokens_are_items(self, loader: ConfargLoader) -> None:
        """An inline JSON array is a single-token spelling: repeated, the tokens are items."""
        cfg = loader.load(WithList, argv=["--tags", '["a","b"]', "--tags", '["c"]'], env={})
        assert cfg.tags == ['["a","b"]', '["c"]']

    def test_repetition_replaces_the_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Repetition accumulates within the CLI channel; the list it builds replaces the file."""
        base = tmp_yaml("tags: [alice, bob]\n")
        cfg = loader.load(WithList, argv=["--config", str(base), "--tags", "x", "--tags", "y"], env={})
        assert cfg.tags == ["x", "y"]

    def test_merged_dict_matches_vanilla(self, loader: ConfargLoader) -> None:
        """The raw merged dict is byte-identical across every front-end."""
        merged = loader.merge(WithList, argv=["--tags", "x", "--tags", "y"], env={})
        assert merged == {"tags": ["x", "y"]}

    @pytest.mark.parametrize(
        ("first", "again"),
        [
            pytest.param("colors.RED", "colors.r", id="enum-key"),
            pytest.param("flags.true", "flags.True", id="bool-key"),
        ],
    )
    def test_two_spellings_of_one_key_accumulate(self, loader: ConfargLoader, first: str, again: str) -> None:
        """The run belongs to the node the flag reaches, whichever spelling of its key reaches it (BUG-37)."""
        argv = [f"--{first}.class", f"{__name__}._RestatedTask", f"--{first}.tags", "a", f"--{again}.tags", "b"]
        cfg = loader.load(_RestatedBelow, argv=argv, env={})
        assert [*cfg.colors.values(), *cfg.flags.values()] == [_RestatedTask(tags=["a", "b"])]

    def test_each_appended_item_has_its_own_run(self, loader: ConfargLoader) -> None:
        """``-1`` reaches the newest item, so a run written below an earlier one does not carry over."""
        item = json.dumps({"class": f"{__name__}._RestatedTask"})
        argv = ["--items+", item, "--items.-1.tags", "a", "--items+", item, "--items.-1.tags", "b"]
        cfg = loader.load(_RestatedBelow, argv=argv, env={})
        assert cfg.items == [_RestatedTask(tags=["a"]), _RestatedTask(tags=["b"])]

    def test_mixed_spellings_accumulate(self, space_sep_loader: ConfargLoader) -> None:
        """A space-separated occurrence and a repeated one add up (vanilla, argparse, cyclopts)."""
        cfg = space_sep_loader.load(WithList, argv=["--tags", "x", "y", "--tags", "z"], env={})
        assert cfg.tags == ["x", "y", "z"]

    def test_json_array_token_beside_a_plain_one(self, space_sep_loader: ConfargLoader) -> None:
        """Two tokens are two items, so the '[' one is not decoded (vanilla, argparse, cyclopts)."""
        cfg = space_sep_loader.load(WithList, argv=["--tags", '["a","b"]', "z"], env={})
        assert cfg.tags == ['["a","b"]', "z"]

    @pytest.mark.parametrize(
        "between",
        [
            pytest.param(["--inner.tags.json", '["y"]'], id="cast-at-the-run"),
            pytest.param(["--inner.json", '{"tags": ["y"]}'], id="cast-above-the-run"),
            pytest.param(["--inner", '{"tags": ["y"]}'], id="whole-value-above-the-run"),
            pytest.param(["--inner-"], id="delete-above-the-run"),
        ],
    )
    def test_a_whole_write_ends_the_runs_at_and_below_it(self, loader: ConfargLoader, between: list[str]) -> None:
        """An occurrence after a whole write starts a new run, as one after ``--tags-`` does: the last typed wins.

        Any write replacing ``inner.tags`` ends the run, not only a key delete at its own path,
        so ``--inner.tags x``, such a write, then ``--inner.tags z`` does not build ``['x', 'z']``.
        """
        argv = ["--inner.tags", "x", *between, "--inner.tags", "z"]
        assert loader.load(_RunHolder, argv=argv, env={}).inner.tags == ["z"]

    def test_the_root_cast_ends_the_roots_run(self, loader: ConfargLoader) -> None:
        """``--app.json`` replaces a collection root, so the bare flag after it starts a new run."""
        argv = ["--app", "1", "--app.json", "[5]", "--app", "2"]
        assert loader.load(list[int], argv=argv, env={}, cli_prefix="app", config_flag="") == [2]


# ---------------------------------------------------------------------------
# A bare varlen collection flag clears the collection, in every front-end
# ---------------------------------------------------------------------------


class TestBareVarlenFlagContract:
    """``--<collection>`` with nothing after it empties the collection, everywhere.

    A varlen collection flag consumes greedily and is content with zero tokens, so the
    bare form is a legal command that clears the collection rather than a missing
    value (BUG-38).
    """

    def test_bare_list_flag_yields_the_empty_list(self, loader: ConfargLoader) -> None:
        """--tags alone builds the empty list."""
        cfg = loader.load(WithList, argv=["--tags"], env={})
        assert cfg.tags == []

    def test_bare_list_flag_clears_a_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The clear is what a lower-priority source makes audible."""
        base = tmp_yaml("tags: [alice, bob]\n")
        cfg = loader.load(WithList, argv=["--config", str(base), "--tags"], env={})
        assert cfg.tags == []

    def test_bare_set_flag_clears_a_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A set is the same varlen family, so the bare form empties it too."""
        base = tmp_yaml("tags: [alice, bob]\n")
        cfg = loader.load(_WithSetTags, argv=["--config", str(base), "--tags"], env={})
        assert cfg.tags == set()

    def test_bare_varlen_tuple_flag_clears_a_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``tuple[str, ...]`` is varlen, not fixed-arity: the bare form empties it."""
        base = tmp_yaml("tags: [alice, bob]\n")
        cfg = loader.load(_WithVarTuple, argv=["--config", str(base), "--tags"], env={})
        assert cfg.tags == ()

    def test_bare_union_seq_flag_yields_the_empty_list(self, loader: ConfargLoader) -> None:
        """A union with a varlen sequence variant takes the bare form as the empty list."""
        cfg = loader.load(_WithIntList, argv=["--input"], env={})
        assert cfg.input == []

    def test_bare_optional_varlen_flag_yields_the_empty_list(self, loader: ConfargLoader) -> None:
        """``list[int] | None`` takes the bare form as the empty list too (BUG-61)."""
        cfg = loader.load(_WithOptionalIntList, argv=["--input"], env={})
        assert cfg.input == []

    def test_bare_union_without_a_varlen_variant_is_rejected(self, loader: ConfargLoader) -> None:
        """``str | tuple[str, str]`` has no empty value to store, so the bare form is an error.

        The gate is the multi-token shape, not "is there something to clear": the bare
        occurrence is honored as far as the empty value, and the fixed-arity variant is
        what refuses it -- with confarg's own error, in every front-end.
        """
        with pytest.raises(ConfargError):
            loader.load(_WithStrTuple, argv=["--input"], env={})

    def test_bare_flag_does_not_swallow_the_next_flag(self, loader: ConfargLoader) -> None:
        """The flag after a bare occurrence is still a flag, not its item."""
        cfg = loader.load(_WithTagsAndName, argv=["--tags", "--name", "bob"], env={})
        assert cfg.tags == []
        assert cfg.name == "bob"

    def test_valued_then_bare_keeps_the_value(self, loader: ConfargLoader) -> None:
        """A bare occurrence beside a valued one adds nothing rather than colliding."""
        cfg = loader.load(WithList, argv=["--tags", "x", "--tags"], env={})
        assert cfg.tags == ["x"]

    def test_bare_then_valued_keeps_the_value(self, loader: ConfargLoader) -> None:
        """Order does not matter: the bare occurrence contributes no item either way."""
        cfg = loader.load(WithList, argv=["--tags", "--tags", "x"], env={})
        assert cfg.tags == ["x"]

    def test_bare_twice_is_still_the_empty_list(self, loader: ConfargLoader) -> None:
        """Two bare occurrences clear the list once, rather than reading as a repeat."""
        cfg = loader.load(WithList, argv=["--tags", "--tags"], env={})
        assert cfg.tags == []

    def test_merged_dict_matches_vanilla(self, loader: ConfargLoader) -> None:
        """The raw merged dict records the clear identically in every front-end."""
        merged = loader.merge(WithList, argv=["--tags"], env={})
        assert merged == {"tags": []}

    def test_dashed_item_is_still_an_item(self, loader: ConfargLoader) -> None:
        """The filter asks vanilla's own flag/value split, so ``-8`` is an item, not nothing."""
        cfg = loader.load(_WithIntList, argv=["--input", "-8"], env={})
        assert cfg.input == -8

    def test_equals_escape_is_never_a_bare_occurrence(self, loader: ConfargLoader) -> None:
        """``--tags=--a`` carries its item by construction and is left alone."""
        cfg = loader.load(WithList, argv=["--tags=--a"], env={})
        assert cfg.tags == ["--a"]

    def test_equals_escape_beside_a_bare_occurrence(self, loader: ConfargLoader) -> None:
        """The ``=`` occurrence names ``tags=--a``, so the read-back must not overwrite its item."""
        cfg = loader.load(WithList, argv=["--tags=--a", "--tags"], env={})
        assert cfg.tags == ["--a"]

    def test_bare_flag_under_a_cli_prefix(self, loader: ConfargLoader) -> None:
        """The read-back reads the prefix-stripped argv, so ``--app.tags`` clears ``tags``."""
        cfg = loader.load(WithList, argv=["--app.tags"], env={}, cli_prefix="app")
        assert cfg.tags == []


# ---------------------------------------------------------------------------
# Fixed-length sequences: tuple and namedtuple spell alike
# ---------------------------------------------------------------------------


class TestFixedSequenceContract:
    """A namedtuple takes the CLI spellings a same-arity ``tuple`` takes, everywhere.

    A namedtuple is a fixed-length sequence, so every front-end consumes exactly its
    arity in positional tokens -- the same count a ``tuple[int, int]`` field consumes --
    and the per-field and per-index flags refine it
    (docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption).
    """

    def test_tuple_positional(self, loader: ConfargLoader) -> None:
        """--pair 13 42 fills a tuple[int, int] field."""
        assert loader.load(_WithIntPair, argv=["--pair", "13", "42"], env={}).pair == (13, 42)

    def test_namedtuple_positional(self, loader: ConfargLoader) -> None:
        """--pair 13 42 fills a namedtuple field the same way."""
        assert loader.load(_WithPoint, argv=["--pair", "13", "42"], env={}).pair == _Point(x=13, y=42)

    def test_tuple_positional_elements_are_coerced(self, loader: ConfargLoader) -> None:
        """A tuple's positional tokens reach the merged dict as their element types (BUG-59).

        Eager coercion is what makes a merged dict carry the same types whichever channel
        filled it, so ``merge()`` -- not the ``load()`` that ``build()`` rescues afterwards --
        is the contract under test.
        """
        assert loader.merge(_WithIntPair, argv=["--pair", "13", "42"], env={}) == {"pair": [13, 42]}

    def test_mixed_tuple_positional_elements_are_coerced_per_position(self, loader: ConfargLoader) -> None:
        """Each positional token is coerced by its own element type, not a shared one (BUG-59)."""
        assert loader.merge(_WithMixedPair, argv=["--pair", "13", "hi"], env={}) == {"pair": [13, "hi"]}

    def test_namedtuple_positional_elements_are_coerced(self, loader: ConfargLoader) -> None:
        """A namedtuple's positional tokens reach the merged dict as its field types (BUG-59)."""
        assert loader.merge(_WithPoint, argv=["--pair", "13", "42"], env={}) == {"pair": [13, 42]}

    def test_optional_namedtuple_positional(self, space_sep_loader: ConfargLoader) -> None:
        """Optionality does not change the spelling.

        (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).
        """
        assert space_sep_loader.load(_WithOptionalPoint, argv=["--pair", "13", "42"], env={}).pair == _Point(x=13, y=42)

    def test_optional_namedtuple_positional_repeated(self, loader: ConfargLoader) -> None:
        """The click idiom spells the same run one token per occurrence (BUG-79).

        Under Optional the field is a union with a sequence variant, so its flag is a
        multi-token one and joins the list-syntax divergence: click and typer take the
        repeated spelling, exactly as they already do for ``list[str] | None``.
        """
        assert loader.load(_WithOptionalPoint, argv=["--pair", "13", "--pair", "42"], env={}).pair == _Point(x=13, y=42)

    def test_namedtuple_field_flags(self, loader: ConfargLoader) -> None:
        """--pair.x / --pair.y address the fields by name."""
        cfg = loader.load(_WithPoint, argv=["--pair.x", "13", "--pair.y", "42"], env={})
        assert cfg.pair == _Point(x=13, y=42)

    def test_namedtuple_index_flags(self, loader: ConfargLoader) -> None:
        """--pair.0 / --pair.1 address the fields by position."""
        cfg = loader.load(_WithPoint, argv=["--pair.0", "13", "--pair.1", "42"], env={})
        assert cfg.pair == _Point(x=13, y=42)

    def test_namedtuple_negative_index_flag(self, loader: ConfargLoader) -> None:
        """--pair.-1 addresses the last field, as --lang.-1 does on a fixed tuple (BUG-80)."""
        cfg = loader.load(_WithDefPoint, argv=["--pair.-1", "42"], env={})
        assert cfg.pair == _DefPoint(x=0, y=42)

    def test_namedtuple_negative_index_beside_positive(self, loader: ConfargLoader) -> None:
        """--pair.0 beside --pair.-1 is the all-index form ``build()`` already takes (BUG-80)."""
        cfg = loader.load(_WithDefPoint, argv=["--pair.0", "1", "--pair.-1", "42"], env={})
        assert cfg.pair == _DefPoint(x=1, y=42)

    def test_namedtuple_negative_index_merge_is_stored_as_spelled(self, loader: ConfargLoader) -> None:
        """The negative spelling reaches the merged dict as spelled, exactly as vanilla's (BUG-80).

        Vanilla's type walk takes the segment and stores it as spelled; the merged dicts must
        stay byte-identical, with ``build()`` owning the index resolution against the arity.
        """
        assert loader.merge(_WithDefPoint, argv=["--pair.-1", "42"], env={}) == {"pair": {"-1": 42}}

    def test_namedtuple_negative_index_out_of_range(self, loader: ConfargLoader) -> None:
        """An index past the arity is refused at parse, in each front-end's own voice (BUG-80).

        The type walk only passes in-range segments, positive and negative alike, so no
        registration ever carries ``--pair.-3``: vanilla names it an unknown argument and
        the adapters answer with their own usage error.
        """
        with pytest.raises((ConfargError, SystemExit)):
            loader.load(_WithDefPoint, argv=["--pair.-3", "1"], env={})

    def test_namedtuple_deep_field_negative_index(self, loader: ConfargLoader) -> None:
        """A negative index below a struct-shaped field spells under the name and index alike (BUG-80).

        The same two spellings a deep field's own flags take
        (``--pt.inner.*``, ``--pt.0.*``), plus the negative index of the field itself:
        ``--pt.inner.-1`` and ``--pt.0.-1`` both reach ``_Inner``'s last field.
        """
        cfg = loader.load(_WithNestedPoint, argv=["--pt.inner.-1", "hi"], env={})
        assert cfg.pt.inner == _Inner(a=0, b="hi")
        cfg = loader.load(_WithNestedPoint, argv=["--pt.0.-1", "hi"], env={})
        assert cfg.pt.inner == _Inner(a=0, b="hi")

    def test_namedtuple_odd_index_spellings_refused(self, loader: ConfargLoader) -> None:
        """Odd namedtuple index spellings (-0, +0, +1, 007) are rejected by all front-ends (BUG-97).

        The canonical spellings are str(i) and str(i-n) from range(n); parsing rules of
        int() like leading + sign or leading zeros must be refused at parse time, not
        deferred to build() where different front-ends diverge.
        """
        # Vanilla raises UnknownArgumentError; adapters raise SystemExit or their equivalent.
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_WithPoint, argv=["--pair.-0", "5"], env={})
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_WithPoint, argv=["--pair.+0", "5"], env={})
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_WithPoint, argv=["--pair.+1", "5"], env={})
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_WithPoint, argv=["--pair.007", "5"], env={})

    @pytest.mark.parametrize("key", ["-0", "+0", "+1", "01", "1_0"])
    def test_fixed_tuple_odd_index_spellings_refused(self, loader: ConfargLoader, key: str) -> None:
        """A fixed tuple takes only the canonical index spellings a namedtuple takes (BUG-108)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_WithIntPair, argv=[f"--pair.{key}", "5"], env={})

    def test_namedtuple_index_beside_name_builds(self, loader: ConfargLoader) -> None:
        """An index flag and a name flag each fill the position they spell (Q-1)."""
        assert loader.load(_WithPoint, argv=["--pair.0", "1", "--pair.y", "2"], env={}).pair == _Point(x=1, y=2)

    @pytest.mark.parametrize("flag", ["--pair.0-", "--pair.x-", "--pair.-2-"])
    def test_namedtuple_position_delete_unsets_it(self, loader: ConfargLoader, tmp_yaml, flag: str) -> None:
        """Every front-end unsets the position in place: ``y`` stays, ``x`` takes its class default (BUG-243)."""
        cfg = tmp_yaml("pair: [7, 8]\n")
        assert loader.load(_WithDefPoint, files=[str(cfg)], argv=[flag], env={}).pair == _DefPoint(x=0, y=8)

    def test_fixed_tuple_position_delete_unsets_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A fixed tuple's unset ``int`` position is missing on every front-end, and a later flag sets it (BUG-243)."""
        cfg = tmp_yaml("pair: [7, 8]\n")
        with pytest.raises(MissingFieldError, match=re.escape("'pair[0]'")):
            loader.load(_WithIntPair, files=[str(cfg)], argv=["--pair.0-"], env={})
        assert loader.load(_WithIntPair, files=[str(cfg)], argv=["--pair.0-", "--pair.0", "9"], env={}).pair == (9, 8)

    def test_namedtuple_later_spelling_of_one_position_wins(self, loader: ConfargLoader) -> None:
        """Two spellings of one position: the later flag wins, as a repeated flag does (Q-1)."""
        cfg = loader.load(_WithPoint, argv=["--pair.x", "13", "--pair.y", "1", "--pair.0", "9"], env={})
        assert cfg.pair == _Point(x=9, y=1)
        cfg = loader.load(_WithPoint, argv=["--pair.0", "9", "--pair.y", "1", "--pair.x", "13"], env={})
        assert cfg.pair == _Point(x=13, y=1)

    def test_tuple_whole_value(self, whole_value_arity_loader: ConfargLoader) -> None:
        """--pair '[13, 42]' fills a tuple[int, int] in one token (click declines it)."""
        cfg = whole_value_arity_loader.load(_WithIntPair, argv=["--pair", "[13, 42]"], env={})
        assert cfg.pair == (13, 42)

    def test_namedtuple_whole_value_object(self, whole_value_arity_loader: ConfargLoader) -> None:
        """--pair '{"x": 13, "y": 42}' fills a namedtuple by field name in one token."""
        cfg = whole_value_arity_loader.load(_WithPoint, argv=["--pair", '{"x": 13, "y": 42}'], env={})
        assert cfg.pair == _Point(x=13, y=42)

    def test_namedtuple_whole_value_array(self, whole_value_arity_loader: ConfargLoader) -> None:
        """--pair '[13, 42]' fills a namedtuple positionally, as the same-arity tuple does."""
        cfg = whole_value_arity_loader.load(_WithPoint, argv=["--pair", "[13, 42]"], env={})
        assert cfg.pair == _Point(x=13, y=42)

    def test_optional_namedtuple_whole_value(self, loader: ConfargLoader) -> None:
        """Optionality does not change what the whole value accepts.

        (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).

        The optional spelling rides the union's multi-token registration, so the
        clicklike front-ends take the lone token too: their repeated-flag idiom holds
        the one token, and it decodes as on vanilla (BUG-79).
        """
        cfg = loader.load(_WithOptionalPoint, argv=["--pair", '{"x": 13, "y": 42}'], env={})
        assert cfg.pair == _Point(x=13, y=42)

    @pytest.mark.parametrize(
        ("target", "usage"),
        [
            (_WithOptionalIntPair, "--pair <value> <value>"),
            (_WithOptionalPoint, "--pair <x> <y>"),
        ],
        ids=["tuple", "namedtuple"],
    )
    def test_optional_fixed_arity_bare_flag_usage_spells_every_position(
        self,
        loader: ConfargLoader,
        target: type,
        usage: str,
    ) -> None:
        """A bare optional fixed-arity flag is a missing value whose usage names its positions.

        To the vanilla parser the field is a union with a sequence variant and no varlen
        one, so the empty token run can build nothing (BUG-61). The adapters' parse routes
        the optional field through the same shaper instead of storing ``[]``, and the bare
        occurrence stands bare, so the clicklike parsers leave it for confarg to refuse
        rather than exiting with their own error (BUG-79). The usage line spells every
        position, as the plain spelling's does (BUG-176).
        """
        with pytest.raises(ConfargError) as excinfo:
            loader.merge(target, argv=["--pair"], env={})
        assert str(excinfo.value) == f"Missing value for '--pair'. Usage: {usage}"

    @pytest.mark.parametrize(
        ("flag", "usage"),
        [
            ("two_or_three", "<value> <value> | --two_or_three <value> <value> <value>"),
            ("pair_or_int", "<value> <value> | --pair_or_int <value>"),
            ("pair_or_inner", "<value> <value> | --pair_or_inner <json>"),
            ("pair_or_map", "<value> <value> | --pair_or_map <json>"),
            ("pair_or_fn", "<value> <value> | --pair_or_fn <value>"),
            ("same_twice", "<value> <value>"),
        ],
    )
    def test_union_bare_flag_usage_spells_every_shape(self, loader: ConfargLoader, flag: str, usage: str) -> None:
        """A bare union flag lists each shape its variants take, in their order, once each (BUG-176).

        A fixed arity spells its positions, an object-only variant ``<json>``, any other one ``<value>``.
        """
        with pytest.raises(ConfargError) as excinfo:
            loader.merge(_WithManyShapes, argv=[f"--{flag}"], env={})
        assert str(excinfo.value) == f"Missing value for '--{flag}'. Usage: --{flag} {usage}"

    def test_optional_tuple_token_run_is_stored_raw(self, space_sep_loader: ConfargLoader) -> None:
        """The union branch stores the run as raw tokens; build() judges the arity (BUG-61)."""
        assert space_sep_loader.merge(_WithOptionalIntPair, argv=["--pair", "13", "42"], env={}) == {
            "pair": ["13", "42"],
        }

    def test_optional_tuple_short_run_is_deferred_to_build(self, loader: ConfargLoader) -> None:
        """A one-token run stays a one-element list, an arity error build() owns (BUG-61, BUG-79).

        The plain spelling's count enforcement at the framework's own parse is the
        approved divergence; under Optional vanilla defers to build(), so the
        clicklike front-ends parse ``--pair 13`` and let ``build()`` refuse rather
        than exiting with their own usage error.
        """
        assert loader.merge(_WithOptionalIntPair, argv=["--pair", "13"], env={}) == {"pair": ["13"]}
        with pytest.raises(TypeCoercionError, match=re.escape("at 'pair': expected 2 elements, got 1")):
            loader.load(_WithOptionalIntPair, argv=["--pair", "13"], env={})

    def test_optional_namedtuple_token_run_is_stored_raw(self, space_sep_loader: ConfargLoader) -> None:
        """The optional spelling keeps the run raw, coercing nothing per position (BUG-61)."""
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", "13", "42"], env={}) == {"pair": ["13", "42"]}

    def test_optional_namedtuple_field_flags_alone(self, loader: ConfargLoader) -> None:
        """A sub-flag under Optional still writes its own field, coerced (BUG-61)."""
        assert loader.merge(_WithOptionalPoint, argv=["--pair.x", "13", "--pair.y", "42"], env={}) == {
            "pair": {"x": 13, "y": 42},
        }

    def test_optional_namedtuple_arity_then_sub_flag_rides_the_star_shape(
        self,
        space_sep_loader: ConfargLoader,
    ) -> None:
        """A sub-flag after the arity flag descends into the raw run, ``__base__`` shape and all (BUG-61).

        The positional run becomes the generic ``_set_nested`` list-op ``__base__`` base, as on
        the plain spelling, and ``build()`` lays the sub-flag over it by field name
        (BUG-160). Every front-end stores the same dict and builds it alike.
        """
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", "1", "2", "--pair.y", "9"], env={}) == {
            "pair": {ListOp.BASE: ["1", "2"], "y": 9},
        }
        cfg = space_sep_loader.load(_WithOptionalPoint, argv=["--pair", "1", "2", "--pair.y", "9"], env={})
        assert cfg.pair == _Point(1, 9)

    def test_optional_namedtuple_sub_flag_then_arity_replaces_wholesale(self, space_sep_loader: ConfargLoader) -> None:
        """The arity flag typed last replaces the field wholesale, as on the plain spelling (BUG-61)."""
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair.y", "9", "--pair", "13", "42"], env={}) == {
            "pair": ["13", "42"],
        }
        assert space_sep_loader.load(
            _WithOptionalPoint,
            argv=["--pair.y", "9", "--pair", "13", "42"],
            env={},
        ).pair == _Point(
            x=13,
            y=42,
        )

    def test_optional_tuple_whole_value_array(self, loader: ConfargLoader) -> None:
        """The lone JSON array still decodes under Optional, on every front-end (BUG-61, BUG-79)."""
        assert loader.merge(_WithOptionalIntPair, argv=["--pair", "[13, 42]"], env={}) == {
            "pair": [13, 42],
        }

    def test_optional_namedtuple_whole_value_object_merge(self, loader: ConfargLoader) -> None:
        """The whole-value object blob still decodes under Optional (BUG-61)."""
        assert loader.merge(
            _WithOptionalPoint,
            argv=["--pair", '{"x": 13, "y": 42}'],
            env={},
        ) == {"pair": {"x": 13, "y": 42}}

    def test_optional_tuple_repeated_occurrences_accumulate(self, loader: ConfargLoader) -> None:
        """--pair 1 --pair 2 joins the runs, as every multi-token flag does (BUG-79).

        The resolved union consumes greedily in vanilla, so a repeated occurrence is a
        second spelling of one run of tokens, not a competitor.
        """
        assert loader.merge(_WithOptionalIntPair, argv=["--pair", "1", "--pair", "2"], env={}) == {"pair": ["1", "2"]}
        assert loader.load(_WithOptionalIntPair, argv=["--pair", "1", "--pair", "2"], env={}).pair == (1, 2)

    def test_optional_tuple_repeated_space_runs_join(self, space_sep_loader: ConfargLoader) -> None:
        """--pair 1 2 --pair 3 4 is one four-token run, an arity error build() owns (BUG-79)."""
        assert space_sep_loader.merge(_WithOptionalIntPair, argv=["--pair", "1", "2", "--pair", "3", "4"], env={}) == {
            "pair": ["1", "2", "3", "4"],
        }
        with pytest.raises(TypeCoercionError, match=re.escape("at 'pair': expected 2 elements, got 4")):
            space_sep_loader.load(_WithOptionalIntPair, argv=["--pair", "1", "2", "--pair", "3", "4"], env={})

    def test_optional_namedtuple_repeated_occurrences_accumulate(self, loader: ConfargLoader) -> None:
        """A namedtuple's arity flag accumulates under Optional too, not last-wins (BUG-79)."""
        assert loader.merge(_WithOptionalPoint, argv=["--pair", "1", "--pair", "2"], env={}) == {"pair": ["1", "2"]}
        assert loader.load(_WithOptionalPoint, argv=["--pair", "1", "--pair", "2"], env={}).pair == _Point(x=1, y=2)

    def test_optional_namedtuple_repeated_space_runs_join(self, space_sep_loader: ConfargLoader) -> None:
        """The space-run form of the same join, refused by build() on every front-end (BUG-79)."""
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", "1", "2", "--pair", "3", "4"], env={}) == {
            "pair": ["1", "2", "3", "4"],
        }
        with pytest.raises(
            TypeCoercionError,
            match=re.escape("Cannot construct _Point at 'pair': expected 2 elements, got 4"),
        ):
            space_sep_loader.load(_WithOptionalPoint, argv=["--pair", "1", "2", "--pair", "3", "4"], env={})

    def test_optional_tuple_leading_bare_occurrence_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """--pair --pair 3 meets the shaper with the still-empty run at the first occurrence (BUG-79).

        Vanilla shapes the accumulation at every occurrence, so the leading bare
        occurrence is refused before the valued one is ever read. The bare occurrence stands
        bare, so the clicklike parsers drop it, and the order is read off the argv the user typed.
        """
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            loader.merge(_WithOptionalIntPair, argv=["--pair", "--pair", "3"], env={})

    def test_optional_tuple_leading_bare_beside_a_space_run(self, space_sep_loader: ConfargLoader) -> None:
        """The space-run form of the same leading-bare refusal (BUG-79)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            space_sep_loader.merge(_WithOptionalIntPair, argv=["--pair", "--pair", "3", "4"], env={})

    def test_optional_tuple_trailing_bare_occurrence_keeps_the_run(self, loader: ConfargLoader) -> None:
        """--pair 1 --pair 2 --pair keeps the run: a non-empty accumulation makes the bare occurrence a no-op (BUG-79).

        A bare occurrence joins whatever the earlier occurrences accumulated, so once
        the run is non-empty it adds nothing rather than colliding with it.
        """
        assert loader.merge(_WithOptionalIntPair, argv=["--pair", "1", "--pair", "2", "--pair"], env={}) == {
            "pair": ["1", "2"],
        }

    def test_optional_tuple_trailing_bare_after_a_space_run(self, space_sep_loader: ConfargLoader) -> None:
        """--pair 1 2 --pair is accepted, the space-run form of the same trailing bare (BUG-79)."""
        assert space_sep_loader.merge(_WithOptionalIntPair, argv=["--pair", "1", "2", "--pair"], env={}) == {
            "pair": ["1", "2"],
        }

    def test_optional_namedtuple_leading_bare_occurrence_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """A namedtuple's arity flag under Optional refuses its leading bare occurrence too (BUG-79)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            loader.merge(_WithOptionalPoint, argv=["--pair", "--pair", "3"], env={})

    def test_optional_namedtuple_trailing_bare_occurrence_keeps_the_run(self, loader: ConfargLoader) -> None:
        """A trailing bare occurrence on a namedtuple's arity flag adds nothing (BUG-79)."""
        assert loader.merge(_WithOptionalPoint, argv=["--pair", "1", "--pair", "2", "--pair"], env={}) == {
            "pair": ["1", "2"],
        }

    def test_optional_namedtuple_blob_never_joins_the_token_accumulation(self, space_sep_loader: ConfargLoader) -> None:
        """--pair '{"x": 13}' --pair 1 2 leaves the run, and --pair 1 2 --pair '{"x": 13}' the blob (BUG-79).

        A whole-value blob is its own write in vanilla; it never enters the token
        accumulation. With the runs joined, only the argv order says which occurrence
        wrote last.
        """
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", '{"x": 13}', "--pair", "1", "2"], env={}) == {
            "pair": ["1", "2"],
        }
        assert space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", "1", "2", "--pair", '{"x": 13}'], env={}) == {
            "pair": {"x": 13},
        }

    def test_optional_namedtuple_blob_then_bare_occurrence_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """A bare occurrence after a blob meets an empty accumulation, blob or no blob (BUG-79)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            loader.merge(_WithOptionalPoint, argv=["--pair", '{"x": 13}', "--pair"], env={})

    def test_optional_namedtuple_blob_beside_a_surplus_token_raises(self, space_sep_loader: ConfargLoader) -> None:
        """A blob is one token, so the one after it is the stray positional vanilla names (BUG-79).

        The upper bound the plain spelling's guard already spells
        (``test_namedtuple_whole_value_beside_a_surplus_token_raises``); under Optional
        too, the two tokens are no run.
        """
        with pytest.raises(UnknownArgumentError, match=re.escape("Unexpected positional argument: '9'")):
            space_sep_loader.merge(_WithOptionalPoint, argv=["--pair", '{"x": 1, "y": 2}', "9"], env={})

    def test_optional_tuple_delete_then_bare_occurrence_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """The whole-field delete ends the accumulation, so the bare occurrence after it is empty (BUG-79)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            loader.merge(_WithOptionalIntPair, argv=["--pair", "1", "--pair", "2", "--pair-", "--pair"], env={})

    def test_optional_tuple_delete_then_run_starts_over(self, loader: ConfargLoader) -> None:
        """Only the tokens after the delete reach the value, on every front-end (BUG-79)."""
        assert loader.merge(
            _WithOptionalIntPair,
            argv=["--pair", "1", "--pair", "2", "--pair-", "--pair", "5", "--pair", "6"],
            env={},
        ) == {"pair": ["5", "6"]}

    def test_whole_value_refined_by_field_flag(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A sibling --pair.y refines the whole value, as it does for a struct field."""
        cfg = whole_value_arity_loader.load(
            _WithPoint,
            argv=["--pair", '{"x": 13, "y": 42}', "--pair.y", "7"],
            env={},
        )
        assert cfg.pair == _Point(x=13, y=7)

    def test_namedtuple_arity_then_sub_flag_rides_the_star_base(self, loader: ConfargLoader) -> None:
        """A sub-flag after the arity flag rides on its positions (BUG-66, BUG-160).

        The latest arguments overwrite earlier ones, per path: a sub-flag writes at
        ``pair.y``, so it joins the arity flag's positional value instead of replacing
        it. The positions are the list-op ``__base__`` base every channel carries, and
        ``build()`` lays the sub-flag over them by field name.
        """
        assert loader.merge(_WithPoint, argv=["--pair", "13", "42", "--pair.y", "7"], env={}) == {
            "pair": {ListOp.BASE: [13, 42], "y": 7},
        }
        assert loader.load(_WithPoint, argv=["--pair", "13", "42", "--pair.y", "7"], env={}).pair == _Point(13, 7)

    def test_namedtuple_sub_flag_over_a_file_list_rides_it(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """A sub-flag over a file's positional list builds as it does over the arity flag's (BUG-160).

        The merge cannot tell a namedtuple's list from a plain one, so it carries the file's
        list as the ``__base__`` base beside the name key, and ``build()`` reconciles the two.
        """
        base = tmp_path / "base.yaml"
        base.write_text("pair: [13, 42]\n")
        argv = ["--config", str(base), "--pair.y", "7"]
        assert loader.merge(_WithPoint, argv=argv, env={}) == {"pair": {ListOp.BASE: [13, 42], "y": 7}}
        assert loader.load(_WithPoint, argv=argv, env={}).pair == _Point(13, 7)

    def test_namedtuple_sub_flag_then_arity_flag_replaces_wholesale(self, loader: ConfargLoader) -> None:
        """An arity flag after every sub-flag overwrites the field, as any later write does (BUG-66)."""
        assert loader.merge(_WithPoint, argv=["--pair.y", "7", "--pair", "13", "42"], env={}) == {"pair": [13, 42]}

    def test_namedtuple_sub_flag_then_whole_value_replaces(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A whole value after a sub-flag overwrites the field the same way (BUG-66)."""
        assert whole_value_arity_loader.merge(
            _WithPoint,
            argv=["--pair.y", "7", "--pair", '{"x": 13, "y": 42}'],
            env={},
        ) == {"pair": {"x": 13, "y": 42}}

    def test_namedtuple_sub_flag_value_is_coerced(self, loader: ConfargLoader) -> None:
        """A sub-flag's token reaches the merged dict as its field type (BUG-66).

        Eager coercion is what lets an expression read the value: with a raw token,
        ``${pair.y * 2}`` would evaluate to ``'99'`` rather than 18.
        """
        assert loader.merge(_WithPoint, argv=["--pair.y", "7"], env={}) == {"pair": {"y": 7}}

    def test_namedtuple_sub_flag_feeds_expressions(self, loader: ConfargLoader) -> None:
        """The coerced sub-flag value is what a ``${...}`` over it sees (BUG-66)."""
        cfg = loader.load(
            _PointScale,
            argv=["--pair.x", "1", "--pair.y", "9", "--scale", "${pair.y * 2}"],
            env={},
        )
        assert cfg.pair == _Point(x=1, y=9)
        assert cfg.scale == 18

    def test_namedtuple_index_sub_flags_stay_index_keys(self, loader: ConfargLoader) -> None:
        """An index sub-flag keeps the key the user spelled, as vanilla does (BUG-65).

        Construction reconciles index keys itself, so no front-end re-keys ``--pair.0`` to ``x``.
        """
        assert loader.merge(_WithPoint, argv=["--pair.0", "13", "--pair.1", "42"], env={}) == {
            "pair": {"0": 13, "1": 42},
        }
        assert loader.load(_WithPoint, argv=["--pair.0", "13", "--pair.1", "42"], env={}).pair == _Point(13, 42)

    def test_namedtuple_index_sub_flag_beside_a_name_keeps_both(self, loader: ConfargLoader) -> None:
        """A ``--pair.0`` beside ``--pair.x`` is not dropped: it writes over it (BUG-65, BUG-244).

        Every front-end reads the two as one position, the later write landing on
        the key the earlier one spelled.
        """
        argv = ["--pair.x", "13", "--pair.0", "9", "--pair.y", "1"]
        assert loader.merge(_WithPoint, argv=argv, env={}) == {"pair": {"x": 9, "y": 1}}
        assert loader.load(_WithPoint, argv=argv, env={}).pair == _Point(9, 1)

    def test_namedtuple_arity_then_index_sub_flag_keeps_both(self, loader: ConfargLoader) -> None:
        """An index sub-flag after the arity flag rides the positions as its own key (BUG-65).

        The index sub-flag keeps its index key beside the ``__base__`` base, not the ``x``
        overwrite a collection-time re-keying invented, and ``build()`` patches that
        position as it does a plain tuple's (BUG-160).
        """
        assert loader.merge(_WithPoint, argv=["--pair", "1", "2", "--pair.0", "9"], env={}) == {
            "pair": {ListOp.BASE: [1, 2], "0": 9},
        }
        assert loader.load(_WithPoint, argv=["--pair", "1", "2", "--pair.0", "9"], env={}).pair == _Point(9, 2)

    def test_optional_namedtuple_index_sub_flag_stays_index_key(self, loader: ConfargLoader) -> None:
        """An index sub-flag under Optional keeps its key too (BUG-65)."""
        assert loader.merge(_WithOptionalPoint, argv=["--pair.0", "13"], env={}) == {"pair": {"0": 13}}
        assert loader.load(_WithOptionalPoint, argv=["--pair.0", "13", "--pair.1", "42"], env={}).pair == _Point(13, 42)

    def test_optional_namedtuple_arity_then_index_sub_flag_keeps_both(self, space_sep_loader: ConfargLoader) -> None:
        """The union shape keeps the index key beside the ``__base__`` base, as vanilla does (BUG-65, BUG-160)."""
        argv = ["--pair", "1", "2", "--pair.0", "9"]
        assert space_sep_loader.merge(_WithOptionalPoint, argv=argv, env={}) == {
            "pair": {ListOp.BASE: ["1", "2"], "0": 9},
        }
        assert space_sep_loader.load(_WithOptionalPoint, argv=argv, env={}).pair == _Point(9, 2)

    def test_namedtuple_deep_sub_flag_below_a_namedtuple_field(self, loader: ConfargLoader) -> None:
        """--pt.inner.a reaches a namedtuple field of a namedtuple, as vanilla does (BUG-68)."""
        assert loader.merge(_WithNestedPoint, argv=["--pt.inner.a", "5"], env={}) == {"pt": {"inner": {"a": 5}}}

    def test_namedtuple_deep_sub_flag_below_a_struct_field(self, loader: ConfargLoader) -> None:
        """A struct field of a namedtuple takes the same deep path (BUG-68)."""
        assert loader.merge(_WithStructFieldPoint, argv=["--pt.inner.a", "5"], env={}) == {"pt": {"inner": {"a": 5}}}

    def test_namedtuple_deep_sub_flag_by_index(self, loader: ConfargLoader) -> None:
        """The index spelling descends a level too, keeping its own key (BUG-68)."""
        assert loader.merge(_WithNestedPoint, argv=["--pt.0.a", "5"], env={}) == {"pt": {"0": {"a": 5}}}

    def test_namedtuple_deep_sub_flags_write_one_position(self, loader: ConfargLoader) -> None:
        """Name and index spellings write one position one level deeper, under the first spelling (BUG-68, BUG-244).

        Every front-end stores the same dict (BUG-68): the later spelling of the position
        lands in the node the earlier one opened, as a later write of one key does.
        """
        assert loader.merge(_WithNestedPoint, argv=["--pt.0.a", "5", "--pt.inner.b", "y"], env={}) == {
            "pt": {"0": {"a": 5, "b": "y"}},
        }

    def test_namedtuple_deep_sub_flag_builds(self, loader: ConfargLoader) -> None:
        """The collected deep dict is one construction reconciles, as vanilla's is (BUG-68)."""
        assert loader.load(_WithNestedPoint, argv=["--pt.inner.a", "5"], env={}).pt == _PtNested(
            inner=_Inner(a=5),
            x=0,
        )

    def test_namedtuple_struct_field_whole_value_object_decodes(self, loader: ConfargLoader) -> None:
        """A whole-value token on the namedtuple's struct field decodes (BUG-68)."""
        assert loader.merge(_WithStructFieldPoint, argv=["--pt.inner", '{"a": 7}'], env={}) == {
            "pt": {"inner": {"a": 7}},
        }

    def test_namedtuple_optional_struct_field_whole_value_object_decodes(self, loader: ConfargLoader) -> None:
        """The Optional spelling of the struct field decodes the same blob (BUG-68)."""
        assert loader.merge(_WithOptionalStructFieldPoint, argv=["--pt.inner", '{"a": 7}'], env={}) == {
            "pt": {"inner": {"a": 7}},
        }

    def test_namedtuple_optional_namedtuple_field_whole_value_object_decodes(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A whole-value token on the Optional namedtuple field decodes (BUG-68).

        The field is a union with a sequence variant, so the whole-value token
        keeps the clicklike front-ends' own list syntax
        (docs-dev/architecture/cli-adapters/list-syntax-divergence.md#list-syntax-divergence).
        """
        assert whole_value_arity_loader.merge(_WithNestedPoint, argv=["--pt.inner", '{"a": 7}'], env={}) == {
            "pt": {"inner": {"a": 7}},
        }

    def test_namedtuple_deep_whole_value_object_decodes(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A whole-value token on the plain namedtuple's field decodes (BUG-68)."""
        assert whole_value_arity_loader.merge(
            _WithPlainNestedPoint,
            argv=["--pt.inner", '{"a": 1, "b": "z"}'],
            env={},
        ) == {"pt": {"inner": {"a": 1, "b": "z"}}}

    def test_namedtuple_arity_then_deep_sub_flag_merges(self, loader: ConfargLoader) -> None:
        """A deep sub-flag after the arity flag descends into the positions it left (BUG-68).

        The same priority one level up applies: the arity value is the ``__base__`` base and
        the sub-flag patches the field it names, here with the dict the deeper level
        collected, which ``build()`` lays over that position (BUG-160).
        """
        argv = ["--pt", "1", "2", "--pt.inner.b", "y"]
        assert loader.merge(_WithNestedPoint, argv=argv, env={}) == {
            "pt": {ListOp.BASE: ["1", 2], "inner": {"b": "y"}},
        }
        assert loader.load(_WithNestedPoint, argv=argv, env={}).pt == _PtNested(inner=_Inner(a=0, b="y"), x=2)

    def test_namedtuple_deep_sub_flag_then_arity_replaces_wholesale(self, loader: ConfargLoader) -> None:
        """The arity flag typed after every deep sub-flag takes the whole field (BUG-68)."""
        assert loader.merge(_WithNestedPoint, argv=["--pt.inner.b", "y", "--pt", "1", "2"], env={}) == {"pt": ["1", 2]}

    def test_namedtuple_deep_arity_then_deep_sub_flag_merges(self, loader: ConfargLoader) -> None:
        """The same priority holds at the deeper level, on the field's own arity flag (BUG-68)."""
        argv = ["--pt.inner", "7", "8", "--pt.inner.a", "5"]
        assert loader.merge(_WithPlainNestedPoint, argv=argv, env={}) == {
            "pt": {"inner": {ListOp.BASE: [7, "8"], "a": 5}},
        }
        assert loader.load(_WithPlainNestedPoint, argv=argv, env={}).pt.inner == _Inner(a=5, b="8")

    def test_namedtuple_deep_sub_flag_then_deep_arity_replaces(self, loader: ConfargLoader) -> None:
        """A deep arity flag after its own sub-flags replaces the field wholesale (BUG-68)."""
        assert loader.merge(_WithPlainNestedPoint, argv=["--pt.inner.a", "5", "--pt.inner", "7", "8"], env={}) == {
            "pt": {"inner": [7, "8"]},
        }

    @pytest.mark.parametrize("key", ["tags", "1", "-4"])
    def test_namedtuple_list_field_takes_a_token_run(self, space_sep_loader: ConfargLoader, key: str) -> None:
        """A list field of a namedtuple takes its run at every spelling, as a struct's does (BUG-112)."""
        argv = [f"--pt.{key}", "a", "b"]
        assert space_sep_loader.merge(_WithCollectionsPoint, argv=argv, env={}) == {"pt": {key: ["a", "b"]}}

    def test_namedtuple_list_field_takes_repeated_occurrences(self, repeated_loader: ConfargLoader) -> None:
        """The repeated spelling of the same list accumulates too (BUG-112)."""
        argv = ["--pt.tags", "a", "--pt.tags", "b"]
        assert repeated_loader.merge(_WithCollectionsPoint, argv=argv, env={}) == {"pt": {"tags": ["a", "b"]}}

    def test_namedtuple_list_field_builds(self, space_sep_loader: ConfargLoader) -> None:
        """The run reaches the built namedtuple's field (BUG-112)."""
        result = space_sep_loader.load(_WithCollectionsPoint, argv=["--pt.tags", "a", "b"], env={})
        assert result.pt == _PtCollections(tags=["a", "b"])

    @pytest.mark.parametrize(
        ("field", "expected"),
        [("ids", [1, 2]), ("opt", ["1", "2"]), ("pair", [1, 2])],
        ids=["set", "optional-list", "fixed-tuple"],
    )
    def test_namedtuple_multi_token_field_takes_its_run(
        self,
        space_sep_loader: ConfargLoader,
        field: str,
        expected: list[Any],
    ) -> None:
        """Every field that takes many tokens on a struct takes them on a namedtuple (BUG-112)."""
        argv = [f"--pt.{field}", "1", "2"]
        assert space_sep_loader.merge(_WithCollectionsPoint, argv=argv, env={}) == {"pt": {field: expected}}

    def test_namedtuple_fixed_tuple_field_takes_its_arity(self, loader: ConfargLoader) -> None:
        """A fixed-arity field of a namedtuple takes its positions on every front-end (BUG-112)."""
        assert loader.merge(_WithCollectionsPoint, argv=["--pt.pair", "1", "2"], env={}) == {"pt": {"pair": [1, 2]}}

    def test_namedtuple_union_field_takes_the_tag_and_variant_flags(self, loader: ConfargLoader) -> None:
        """A union-of-structs field of a namedtuple takes the tag and its variants' flags (BUG-112)."""
        argv = ["--pt.db.class", f"{__name__}._NtServer", "--pt.db.port", "5432"]
        assert loader.merge(_WithUnionFieldPoint, argv=argv, env={}, config_flag="") == {
            "pt": {"db": {"class": f"{__name__}._NtServer", "port": 5432}},
        }
        assert loader.load(_WithUnionFieldPoint, argv=argv, env={}, config_flag="").pt.db == _NtServer(port=5432)

    def test_repeated_flag_last_occurrence_wins(self, loader: ConfargLoader) -> None:
        """A fixed-arity flag takes one value, so a repeat replaces it (BUG-62).

        Vanilla's ``_consume_fixed_tuple_args`` ``_set_nested``s the second
        occurrence over the first, and the frameworks that keep one value per
        flag overwrite too.
        """
        assert loader.merge(_WithIntPair, argv=["--pair", "1", "2", "--pair", "3", "4"], env={}) == {"pair": [3, 4]}

    def test_repeated_whole_value_last_occurrence_wins(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A repeated whole-value token replaces the earlier one too (BUG-62)."""
        assert whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "[1, 2]", "--pair", "[3, 4]"], env={}) == {
            "pair": [3, 4],
        }

    def test_repeated_whole_value_then_positional_last_occurrence_wins(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """The two spellings of one flag are occurrences of the same flag (BUG-62)."""
        assert whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "[1, 2]", "--pair", "3", "4"], env={}) == {
            "pair": [3, 4],
        }

    def test_repeated_namedtuple_flag_last_occurrence_wins(self, loader: ConfargLoader) -> None:
        """A namedtuple's arity flag replaces on a repeat, as the same-arity tuple does (BUG-62)."""
        assert loader.load(_WithPoint, argv=["--pair", "1", "2", "--pair", "3", "4"], env={}).pair == _Point(x=3, y=4)

    def test_repeated_namedtuple_whole_value_last_occurrence_wins(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A repeated object whole value replaces the earlier one too (BUG-62)."""
        assert whole_value_arity_loader.merge(
            _WithPoint,
            argv=["--pair", '{"x": 1, "y": 2}', "--pair", '{"x": 13, "y": 42}'],
            env={},
        ) == {"pair": {"x": 13, "y": 42}}

    def test_repeated_flag_after_sub_flag_replaces_wholesale(self, loader: ConfargLoader) -> None:
        """The last occurrence is also the latest writer, so it takes the whole field (BUG-62).

        The last ``--pair`` follows the ``--pair.y`` it supersedes, exactly as a lone arity
        flag does (BUG-66).
        """
        assert loader.merge(_WithPoint, argv=["--pair", "1", "2", "--pair.y", "7", "--pair", "3", "4"], env={}) == {
            "pair": [3, 4],
        }

    def test_repeated_short_first_occurrence_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """An earlier occurrence's short run is refused, not silently overwritten (BUG-73).

        Vanilla refuses the incomplete occurrence the moment it meets it, so ``--pair 1
        --pair 3 4`` never reaches the second occurrence. A greedy registration keeps
        only the last occurrence's run, so every occurrence's run is read back off
        argv, as the latest-writer question already is (BUG-66).
        """
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "1", "--pair", "3", "4"], env={})

    def test_repeated_short_first_occurrence_on_a_namedtuple_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A namedtuple is a fixed-length sequence, so its earlier short run vanishes the same way (BUG-73)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "1", "--pair", "3", "4"], env={})

    def test_repeated_equals_spelled_short_first_occurrence_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """The ``--pair=1`` spelling opens its occurrence's run, which the next flag ends short (BUG-73)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair=1", "--pair", "3", "4"], env={})

    def test_repeated_bare_first_occurrence_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A bare occurrence beside a valued one is the same short run (BUG-73, BUG-74).

        Argparse answers through the guard's argv read-back; cyclopts asserts inside
        its own parse on this argv, so there the refusal runs before the parse, as the
        ``--config`` scan already does (BUG-51). The clicklike front-ends refuse the
        bare form through their exact-count parsers.
        """
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "--pair", "3", "4"], env={})

    def test_repeated_bare_last_occurrence_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A trailing bare occurrence is refused as well, so both orders answer alike (BUG-74)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "1", "2", "--pair"], env={})

    def test_repeated_bare_occurrence_on_a_namedtuple_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A namedtuple's arity flag is a fixed-arity flag, bare occurrence and all (BUG-74)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "--pair", "3", "4"], env={})
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "1", "2", "--pair"], env={})

    @pytest.mark.parametrize("target", [_WithIntPair, _WithPoint])
    def test_bare_occurrence_before_help_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
        target: type,
    ) -> None:
        """A bare fixed-arity flag is refused before a later --help can show help (BUG-63)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'. Usage: --pair <")):
            whole_value_arity_loader.merge(target, argv=["--pair", "--help"], env={})

    @pytest.mark.parametrize("target", [_WithIntPair, _WithPoint])
    def test_help_before_a_bare_occurrence_shows_help(self, target: type) -> None:
        """A --help ahead of a bare fixed-arity flag shows help on argparse and cyclopts (BUG-63)."""
        for loader in (ArgparseLoader(), CycloptsLoader()):
            with pytest.raises(SystemExit) as excinfo:
                loader.merge(target, argv=["--help", "--pair"], env={})
            assert excinfo.value.code == 0, loader.id

    def test_click_refuses_the_short_first_occurrence_in_its_own_parser(self) -> None:
        """Click registers the exact count, so the short first occurrence never lands (BUG-73).

        The same approved divergence as the whole-value token
        (docs-dev/architecture/design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom):
        click's refusal is its own usage error rather than confarg's, and typer
        inherits it along with the option class it forked.
        """
        with pytest.raises(SystemExit):
            ClickLoader().merge(_WithIntPair, argv=["--pair", "1", "--pair", "3", "4"], env={})

    def test_tuple_too_many_tokens_raises(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A token past the arity is the surplus positional vanilla names, not a longer tuple.

        The upper bound of the token run, mirroring
        ``test_tuple_short_token_run_is_a_missing_value`` at the other end: it is a
        parse-time refusal naming the first token past the arity, so ``merge()`` already
        raises and ``build()`` never sees the over-long list (BUG-60).
        """
        with pytest.raises(ConfargError, match=re.escape("Unexpected positional argument: '3'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "1", "2", "3"], env={})

    def test_namedtuple_too_many_tokens_raises(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A namedtuple is a fixed-length sequence, so it refuses the surplus token too (BUG-60)."""
        with pytest.raises(ConfargError, match=re.escape("Unexpected positional argument: '3'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "1", "2", "3"], env={})

    def test_tuple_whole_value_beside_a_surplus_token_raises(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A whole value consumes one token, so the second one is already surplus (BUG-60).

        ``--pair '[13]' 9`` is the whole-value spelling of the same over-fill: the lone
        array is the value, short arity and all, and ``9`` is the stray positional --
        never the token that completes it.
        """
        with pytest.raises(ConfargError, match=re.escape("Unexpected positional argument: '9'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "[13]", "9"], env={})

    def test_namedtuple_whole_value_beside_a_surplus_token_raises(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """The object spelling of a whole value is one token too (BUG-60)."""
        with pytest.raises(ConfargError, match=re.escape("Unexpected positional argument: '9'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", '{"x": 1, "y": 2}', "9"], env={})

    def test_tuple_too_few_tokens_raises(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A short whole value is rejected by build(), not by the framework.

        The counterpart of ``test_tuple_short_token_run_is_a_missing_value``: one token
        that spells the whole value is not a short token run, so it is an arity error
        and not a missing value, whichever front-end read it.
        """
        with pytest.raises(ConfargError, match="expected 2 elements, got 1"):
            whole_value_arity_loader.load(_WithIntPair, argv=["--pair", "[13]"], env={})

    def test_tuple_short_token_run_is_a_missing_value(self, whole_value_arity_loader: ConfargLoader) -> None:
        """--pair 1 is a missing value everywhere, not a one-element tuple (BUG-58)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair", "1"], env={})

    def test_tuple_bare_flag_is_a_missing_value(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A fixed arity is not a shape a bare flag is reserved for (BUG-58)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithIntPair, argv=["--pair"], env={})

    def test_namedtuple_short_token_run_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A namedtuple is a fixed-length sequence, so it needs every token too (BUG-58)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "1"], env={})

    def test_namedtuple_short_token_run_beside_a_field_flag_is_a_missing_value(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A sibling --pair.y refines the arity flag; it does not excuse its short run (BUG-58)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pair'")):
            whole_value_arity_loader.merge(_WithPoint, argv=["--pair", "1", "--pair.y", "5"], env={})

    @pytest.mark.parametrize("argv", [["--pair", "1"], ["--pair"]], ids=["short", "bare"])
    def test_tuple_missing_value_usage_spells_every_position(
        self,
        whole_value_arity_loader: ConfargLoader,
        argv: list[str],
    ) -> None:
        """The usage line names one value per position, not the one a scalar flag takes (BUG-171).

        Cyclopts refuses the bare occurrence before it parses, off the flag's spec, so the
        spec carries the usage vanilla's loop spells.
        """
        with pytest.raises(ConfargError, match=re.escape("Usage: --pair <value> <value>")):
            whole_value_arity_loader.merge(_WithIntPair, argv=argv, env={})

    @pytest.mark.parametrize("argv", [["--pair", "1"], ["--pair"]], ids=["short", "bare"])
    def test_namedtuple_missing_value_usage_spells_its_field_names(
        self,
        whole_value_arity_loader: ConfargLoader,
        argv: list[str],
    ) -> None:
        """A namedtuple's positions are its fields, so the usage line names them (BUG-171)."""
        with pytest.raises(ConfargError, match=re.escape("Usage: --pair <x> <y>")):
            whole_value_arity_loader.merge(_WithPoint, argv=argv, env={})

    @pytest.mark.parametrize("argv", [["--pts.a", "1"], ["--pts.a"]], ids=["short", "bare"])
    def test_subkey_flag_missing_value_usage_spells_the_fields_it_addresses(
        self,
        whole_value_arity_loader: ConfargLoader,
        argv: list[str],
    ) -> None:
        """A subkey flag takes the shape of the fixed-arity value it sets, usage line included (BUG-171)."""
        with pytest.raises(ConfargError, match=re.escape("Usage: --pts.a <x> <y>")):
            whole_value_arity_loader.merge(_WithPointMap, argv=argv, env={})

    def test_click_declines_the_whole_value_token(self) -> None:
        """Click registers the exact token count, so it rejects the whole-value token.

        The approved divergence (docs-dev/architecture/invariants.md#cross-channel-parity): click's options
        cannot take a variable token count, and ``multiple=True`` -- its only alternative --
        would cost click users ``--pair 13 42``, the spelling a CLI user expects
        (docs-dev/architecture/design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom).
        """
        with pytest.raises(SystemExit):
            ClickLoader().load(_WithIntPair, argv=["--pair", "[13, 42]"], env={})

    def test_click_declines_the_element_whole_value_token(self) -> None:
        """An element flag over a fixed-arity type takes the field flag's shape, its divergence too (BUG-198)."""
        with pytest.raises(SystemExit):
            ClickLoader().load(_WithPairMap, argv=["--pairs.a", "[13, 42]"], env={})

    @pytest.mark.parametrize(
        ("argv", "field", "built"),
        [
            (["--u", "1", "2"], "u", _Point(1, 2)),
            (["--t", "1", "2"], "t", (1, 2)),
        ],
        ids=["namedtuple-or-struct", "tuple-or-struct"],
    )
    def test_a_sequence_or_struct_union_flag_takes_a_run(
        self,
        space_sep_loader: ConfargLoader,
        argv: list[str],
        field: str,
        built: object,
    ) -> None:
        """A union holding a sequence takes a run beside a struct variant, as ``str | tuple`` does.

        Every front-end consumes greedily for any union with a sequence variant, a struct variant
        beside it or not.
        """
        assert space_sep_loader.merge(_WithPointOrStruct, argv=argv, env={}) == {field: ["1", "2"]}
        assert getattr(space_sep_loader.load(_WithPointOrStruct, argv=argv, env={}), field) == built

    def test_a_sequence_or_struct_union_flag_takes_repeated_flags(self, repeated_loader: ConfargLoader) -> None:
        """The clicklike spelling of the same run."""
        cfg = repeated_loader.load(_WithPointOrStruct, argv=["--u", "1", "--u", "2"], env={})
        assert cfg.u == _Point(1, 2)

    def test_a_sequence_or_struct_union_flag_takes_the_struct_blob(self, loader: ConfargLoader) -> None:
        """The whole-value token still selects the struct variant."""
        assert loader.load(_WithPointOrStruct, argv=["--u", '{"n": 3}'], env={}).u == _Scale(3)

    def test_a_sequence_or_struct_union_flag_bare_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """A bare occurrence meets an empty accumulation, which vanilla refuses with its own error."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--u'")):
            loader.merge(_WithPointOrStruct, argv=["--u"], env={})


# ---------------------------------------------------------------------------
# The `=`-spelled run continued by bare tokens -- argparse alone declines it
# ---------------------------------------------------------------------------


class TestEqualsSpelledRunContinuation:
    """The value half of ``--flag=value`` opens its occurrence's run; bare tokens complete it (BUG-75)."""

    def test_fixed_arity_run_completed_by_bare_tokens(self) -> None:
        """``--pair=1 2`` is ``[1, 2]`` on every front-end but argparse, the namedtuple's flag too."""
        for loader in (VanillaLoader(), ClickLoader(), TyperLoader(), CycloptsLoader()):
            assert loader.merge(_WithIntPair, argv=["--pair=1", "2"], env={}) == {"pair": [1, 2]}
            assert loader.merge(_WithPoint, argv=["--pair=1", "2"], env={}) == {"pair": [1, 2]}

    def test_fixed_arity_element_run_completed_by_bare_tokens(self) -> None:
        """An element flag over a fixed-arity type continues its ``=`` run as the field flag does (BUG-198)."""
        for loader in (VanillaLoader(), ClickLoader(), TyperLoader(), CycloptsLoader()):
            assert loader.merge(_WithPairMap, argv=["--pairs.a=1", "2"], env={}) == {"pairs": {"a": [1, 2]}}
            assert loader.merge(_WithPointMap, argv=["--pts.a=1", "2"], env={}) == {"pts": {"a": [1, 2]}}

    def test_argparse_declines_the_continued_run(self) -> None:
        """Argparse has no spelling for continuing an ``=``-spelled run, so its parser exits.

        The approved divergence (docs-dev/architecture/invariants.md#cross-channel-parity):
        the ``=`` half binds exactly the text after it, the tokens that would complete the
        run are unrecognized arguments, and argparse exits with its own usage error --
        its native behavior kept, so confarg's arguments blend with the host application's
        own. The decline is every multi-token flag's: a fixed-arity flag and a varlen list
        alike, the config flag included below.
        """
        with pytest.raises(SystemExit):
            ArgparseLoader().merge(_WithIntPair, argv=["--pair=1", "2"], env={})
        with pytest.raises(SystemExit):
            ArgparseLoader().merge(WithList, argv=["--tags=a", "b"], env={})

    def test_argparse_declines_the_continued_config_run(self, tmp_yaml) -> None:
        """``--config=base.yaml extra.yaml`` exits on argparse, where the space form reads both."""
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        with pytest.raises(SystemExit):
            ArgparseLoader().merge(Simple, argv=[f"--config={base}", "extra.yaml"], env={})

    def test_varlen_run_completed_by_bare_tokens(self) -> None:
        """``--tags=a b`` is ``['a', 'b']`` where the space form is taken: vanilla and cyclopts.

        The clicklike front-ends decline the space form itself (list syntax divergence);
        argparse declines only the ``=`` opener (above).
        """
        for loader in (VanillaLoader(), CycloptsLoader()):
            assert loader.merge(WithList, argv=["--tags=a", "b"], env={}) == {"tags": ["a", "b"]}

    def test_config_run_completed_by_bare_tokens(self, tmp_yaml) -> None:
        """``--config=base.yaml override.yaml`` reads both files where the space form is taken."""
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        override = tmp_yaml("port: 2000\n", filename="override.yaml")
        for loader in (VanillaLoader(), CycloptsLoader()):
            assert loader.merge(Simple, argv=[f"--config={base}", str(override)], env={}) == {
                "host": "base",
                "port": 2000,
            }


# ---------------------------------------------------------------------------
# The config flag's space-separated multi-file run -- the clicklike front-ends decline it
# ---------------------------------------------------------------------------


class TestSpaceSeparatedConfigRun:
    """``--config base.yaml override.yaml`` reads both files where the space run is taken (BUG-99)."""

    def test_space_separated_config_files_merged(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """``--config base.yaml override.yaml`` merges both files on the space-taking front-ends."""
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        override = tmp_yaml("port: 2000\n", filename="override.yaml")
        assert space_sep_loader.merge(Simple, argv=["--config", str(base), str(override)], env={}) == {
            "host": "base",
            "port": 2000,
        }

    def test_space_separated_subkey_config_files_merged(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """The scoped ``--config.db base.yaml override.yaml`` run declines the same way (BUG-99)."""
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        override = tmp_yaml("port: 2000\n", filename="override.yaml")
        assert space_sep_loader.merge(AppConfig, argv=["--config.db", str(base), str(override)], env={}) == {
            "db": {"host": "base", "port": 2000},
        }

    def test_clicklike_decline_the_space_separated_config_run(self, tmp_yaml) -> None:
        """The space-separated multi-file run exits on click and typer (BUG-99).

        The approved divergence (docs-dev/architecture/invariants.md#cross-channel-parity):
        a click Option cannot vary its token count, and ``multiple=True`` -- the only
        registration that takes every path -- binds exactly one per occurrence, so the
        repeated form is the clicklike front-ends' multi-file spelling
        (docs-dev/architecture/cli-parsing/config-file-flags.md#config-file-flags). That
        form parses on every front-end, pinned by
        ``TestPipelineParity::test_multiple_config_files_merged``.
        """
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        override = tmp_yaml("port: 2000\n", filename="override.yaml")
        for loader in (ClickLoader(), TyperLoader()):
            with pytest.raises(SystemExit):
                loader.merge(Simple, argv=["--config", str(base), str(override)], env={})
            with pytest.raises(SystemExit):
                loader.merge(AppConfig, argv=["--config.db", str(base), str(override)], env={})


# ---------------------------------------------------------------------------
# The append mount naming no field
# ---------------------------------------------------------------------------


class TestAppendMountNamingNoField:
    """``--config.+`` names no field to append to and is refused on every front-end, as typed (BUG-328).

    The bare ``--config+`` is the vanilla scan's to refuse: an adapter's framework never registered
    that flag and rejects it as unknown first (``tests/test_cli.py``).
    """

    def test_refusal_echoes_the_dot(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The message names the flag with its dot, as the command line spelled it."""
        extra = tmp_yaml("host: a\n", filename="extra.yaml")
        with pytest.raises(confarg.exceptions.ConfargError) as exc_info:
            loader.load(AppConfig, argv=["--config.+", str(extra)], env={})
        assert str(exc_info.value) == (
            "--config.+ requires a field path to append to. Use --config.fieldname+ /path/to/file."
        )


# ---------------------------------------------------------------------------
# Bool convention
# ---------------------------------------------------------------------------


class TestBoolValueConvention:
    """The explicit --flag true/false convention holds in every integration."""

    def test_bool_explicit_true(self, loader: ConfargLoader) -> None:
        """--debug true sets a bool field to True."""
        assert loader.load(Nested, argv=["--debug", "true"], env={}).debug is True

    def test_bool_explicit_false(self, loader: ConfargLoader) -> None:
        """--debug false sets a bool field to False."""
        assert loader.load(Nested, argv=["--debug", "false"], env={}).debug is False

    def test_no_negative_flag_registered(self, populating_loader: ConfargLoader) -> None:
        """No --no-debug style negative flag is generated for bool fields."""
        flags = populating_loader.registered_flags(Nested, config_flag="")
        assert flags is not None
        assert "no-debug" not in flags
        assert "no_debug" not in flags


# ---------------------------------------------------------------------------
# Union stealing rule and cast overrides
# ---------------------------------------------------------------------------


class TestStealingContract:
    """Scalar-union stealing rule and .str/.int cast overrides."""

    def test_str_float_stealing(self, loader: ConfargLoader) -> None:
        """--input inf coerces to float for str | float (stealing rule)."""
        cfg = loader.load(_WithStrFloat, argv=["--input", "inf"], env={})
        assert math.isinf(cfg.input)
        assert type(cfg.input) is float

    def test_str_bool_stealing(self, loader: ConfargLoader) -> None:
        """--input yes coerces to True for str | bool (stealing rule)."""
        cfg = loader.load(_WithStrBool, argv=["--input", "yes"], env={})
        assert cfg.input is True

    def test_str_override(self, loader: ConfargLoader) -> None:
        """--input.str yes preserves 'yes' as str, bypassing bool stealing."""
        cfg = loader.load(_WithStrBool, argv=["--input.str", "yes"], env={})
        assert cfg.input == "yes"
        assert type(cfg.input) is str

    def test_str_type_stealing_builtin(self, loader: ConfargLoader) -> None:
        """--value int resolves to the int class for str | type (type steals over str)."""
        cfg = loader.load(_WithStrType, argv=["--value", "int"], env={})
        assert cfg.value is int

    def test_str_type_stealing_dotted_path(self, loader: ConfargLoader) -> None:
        """--value <dotted> resolves to the class for str | type (type steals over str)."""
        path = f"{_StealMarker.__module__}.{_StealMarker.__qualname__}"
        cfg = loader.load(_WithStrType, argv=["--value", path], env={})
        assert cfg.value is _StealMarker

    def test_str_type_override(self, loader: ConfargLoader) -> None:
        """--value.str int preserves 'int' as a string, bypassing type stealing."""
        cfg = loader.load(_WithStrType, argv=["--value.str", "int"], env={})
        assert cfg.value == "int"
        assert type(cfg.value) is str

    def test_a_config_file_sets_a_type_field(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A --config file's dotted path sets a type field, as the flag does (BUG-230)."""
        path = f"{_StealMarker.__module__}.{_StealMarker.__qualname__}"
        cfg = tmp_yaml(f"value: {path}\n")
        assert loader.load(_WithType, argv=["--config", str(cfg)], env={}).value is _StealMarker

    @pytest.mark.parametrize(
        ("target", "text", "expected"),
        [(_WithStrType, "int", int), (_WithStrColor, "red", Color.RED)],
        ids=["type", "enum"],
    )
    def test_a_config_file_string_is_stolen_as_its_token_is(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        target: type,
        text: str,
        expected: object,
    ) -> None:
        """A file's string meets the union in the rank the same text on the CLI does (BUG-230)."""
        cfg = tmp_yaml(f"value: {text}\n")
        assert loader.load(target, argv=["--value", text], env={}).value is expected
        assert loader.load(target, argv=["--config", str(cfg)], env={}).value is expected

    @pytest.mark.parametrize(("text", "kind"), [("5", int), ("5.5", float)])
    def test_int_steals_over_float(self, loader: ConfargLoader, tmp_yaml, text: str, kind: type) -> None:
        """--value 5 lands on int for int | float, and 5.5 on float, as a file's value does (BUG-154)."""
        cfg = tmp_yaml(f"value: {text}\n")
        assert type(loader.load(_WithIntFloat, argv=["--value", text], env={}).value) is kind
        assert type(loader.load(_WithIntFloat, argv=["--config", str(cfg)], env={}).value) is kind

    def test_registered_leaf_steals_over_int(self, loader: ConfargLoader) -> None:
        """--value 5 lands on the registered leaf for int | Decimal, in every integration."""
        cfg = loader.load(_WithIntDecimal, argv=["--value", "5"], env={})
        assert cfg.value == Decimal(5)
        assert type(cfg.value) is Decimal


# ---------------------------------------------------------------------------
# Scalar force-cast flags on plain (non-union) leaf fields
# ---------------------------------------------------------------------------


class TestPlainFieldCastContract:
    """Scalar force-cast flags on plain leaf fields, in every front-end (BUG-72).

    A cast is admitted only where the field's type holds it, so a plain leaf field
    takes its own cast and no other (BUG-210's admission rule): vanilla's
    ``detect_force_cast`` and the adapters' registration ask the same predicate,
    and the last spelling typed wins, as vanilla's sequential writes decide it.
    """

    def test_matching_cast_on_str_and_int_fields(self, loader: ConfargLoader) -> None:
        """--host.str myhost --port.int 42 build, as vanilla does (the filed repro)."""
        cfg = loader.load(_PlainCastScalars, argv=["--host.str", "myhost", "--port.int", "42"], env={})
        assert cfg.host == "myhost"
        assert cfg.port == 42

    def test_unheld_cross_cast_is_refused(self, loader: ConfargLoader) -> None:
        """--host.int 5 and --port.str 42 name a type their field does not hold."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_PlainCastScalars, argv=["--host.int", "5"], env={})
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_PlainCastScalars, argv=["--port.str", "42"], env={})

    def test_float_and_bool_casts(self, loader: ConfargLoader) -> None:
        """--ratio.float 2 and --enabled.bool yes pin float and bool."""
        cfg = loader.load(_PlainCastScalars, argv=["--ratio.float", "2"], env={})
        assert cfg.ratio == 2.0
        assert type(cfg.ratio) is float
        cfg = loader.load(_PlainCastScalars, argv=["--enabled.bool", "yes"], env={})
        assert cfg.enabled is True

    def test_cast_on_optional_scalar(self, loader: ConfargLoader) -> None:
        """--note.str hi pins the str of a `str | None` field."""
        cfg = loader.load(_OptionalScalar, argv=["--note.str", "hi"], env={})
        assert cfg.note == "hi"

    def test_cast_on_enum_leaf_is_refused(self, loader: ConfargLoader) -> None:
        """--color.str red names a type the Color field does not hold."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(WithEnum, argv=["--color.str", "red"], env={})

    def test_cast_on_nested_leaf(self, loader: ConfargLoader) -> None:
        """--inner.host.str x pins the leaf two levels down, not only at the root."""
        cfg = loader.load(_NestedPlainCast, argv=["--inner.host.str", "x"], env={})
        assert cfg.inner.host == "x"

    def test_plain_flag_typed_after_the_cast_wins(self, loader: ConfargLoader) -> None:
        """--host.str a --host b: vanilla's sequential writes leave the plain value."""
        cfg = loader.load(_PlainCastScalars, argv=["--host.str", "a", "--host", "b"], env={})
        assert cfg.host == "b"

    def test_cast_typed_after_the_plain_flag_wins(self, loader: ConfargLoader) -> None:
        """--host b --host.str a: the cast occurrence is the later write."""
        cfg = loader.load(_PlainCastScalars, argv=["--host", "b", "--host.str", "a"], env={})
        assert cfg.host == "a"

    def test_last_cast_of_several_wins(self, loader: ConfargLoader) -> None:
        """Several cast spellings: argv order decides, not the cast name."""
        cfg = loader.load(_WithIntFloat, argv=["--value.int", "5", "--value.float", "2"], env={})
        assert cfg.value == 2.0
        assert type(cfg.value) is float
        cfg = loader.load(_WithIntFloat, argv=["--value.float", "2", "--value.int", "5"], env={})
        assert cfg.value == 5
        assert type(cfg.value) is int

    def test_replaced_bad_cast_does_not_error(self, loader: ConfargLoader) -> None:
        """The pinning is deferred, so a cast a later write replaced never coerces."""
        cfg = loader.load(_PlainCastScalars, argv=["--port.int", "abc", "--port", "42"], env={})
        assert cfg.port == 42

    def test_surviving_bad_cast_raises_at_build(self, loader: ConfargLoader) -> None:
        """The surviving cast is coerced at build(), naming the field like vanilla."""
        with pytest.raises(TypeCoercionError):
            loader.load(_PlainCastScalars, argv=["--port.int", "abc"], env={})

    def test_typed_cast_flag_is_registered(self, populating_loader: ConfargLoader) -> None:
        """The cast flag registers only when typed, like `.json` and the escaped openers."""
        flags = populating_loader.registered_flags(_PlainCastScalars, argv=["--host.str", "a"])
        assert flags is not None
        assert "host.str" in flags
        flags = populating_loader.registered_flags(_PlainCastScalars, argv=[])
        assert flags is not None
        assert "host.str" not in flags

    def test_unheld_cast_flag_is_not_registered(self, populating_loader: ConfargLoader) -> None:
        """A cast naming a type the field does not hold registers no flag."""
        flags = populating_loader.registered_flags(_PlainCastScalars, argv=["--host.int", "5"])
        assert flags is not None
        assert "host.int" not in flags


# ---------------------------------------------------------------------------
# Cast admission: a cast is refused where the field's type does not hold it
# ---------------------------------------------------------------------------


class TestCastAdmissionContract:
    """A cast naming a type the field does not hold is refused, in every front-end (BUG-93, BUG-210)."""

    def test_unheld_cast_on_a_fixed_tuple_field(self, loader: ConfargLoader) -> None:
        """--u.int 5 at a tuple field is refused: no channel places an int there."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastAdmissionCfg, argv=["--u.int", "5"], env={})

    def test_unheld_cast_on_a_struct_field(self, loader: ConfargLoader) -> None:
        """--nested.str x is refused: a struct holds no str to cast to."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastAdmissionCfg, argv=["--nested.str", "x"], env={})

    def test_unheld_cast_on_a_collection_field(self, loader: ConfargLoader) -> None:
        """--items.str 3 is refused: a list[int] holds no str to cast to."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastAdmissionCfg, argv=["--items.str", "3"], env={})

    def test_unheld_cast_on_a_registered_leaf_field(self, loader: ConfargLoader) -> None:
        """--p.str y is refused: a Path field holds no str to cast to."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastAdmissionCfg, argv=["--p.str", "y"], env={})

    def test_union_offers_the_cast_of_its_own_scalar(self, loader: ConfargLoader) -> None:
        """--a.float 5 builds a=5.0 everywhere: float is a variant of int | float (BUG-94)."""
        cfg = loader.load(_UnionScalarCfg, argv=["--a.float", "5"], env={})
        assert cfg.a == 5.0
        assert type(cfg.a) is float

    def test_struct_union_offers_the_casts_of_its_own_scalars(self, loader: ConfargLoader) -> None:
        """--u.int 3 and --u.float 3 build u=3 and u=3.0 at ``int | float | Opts``, as in vanilla (BUG-299)."""
        cfg = loader.load(_CastStructUnionCfg, argv=["--u.int", "3"], env={})
        assert cfg.u == 3
        assert type(cfg.u) is int
        cfg = loader.load(_CastStructUnionCfg, argv=["--u.float", "3"], env={})
        assert cfg.u == 3.0
        assert type(cfg.u) is float

    def test_struct_union_refuses_a_cast_beyond_its_own_scalars(self, loader: ConfargLoader) -> None:
        """--u.bool true is refused at ``int | float | Opts``: the union holds no bool (BUG-299)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastStructUnionCfg, argv=["--u.bool", "true"], env={})

    def test_struct_union_registers_the_flags_of_the_scalars_it_holds(self, populating_loader: ConfargLoader) -> None:
        """The cast flags of a struct union are registered, and only the held ones (BUG-299)."""
        flags = populating_loader.registered_flags(_CastStructUnionCfg)
        assert flags is not None
        assert {"u.int", "u.float", "u.scale"} <= flags
        assert "u.bool" not in flags

    def test_struct_union_cast_flags_of_a_subclass_field(self, loader: ConfargLoader) -> None:
        """A subclass-only struct union keeps its cast flags below a tag naming the subclass (BUG-299)."""
        argv = ["--item.class", f"{__name__}._CastHolderSub", "--item.u.int", "3"]
        assert loader.load(_CastHolderCfg, argv=argv, env={}).item == _CastHolderSub(u=3)

    def test_struct_union_cast_flags_are_registered_below_a_base(self, populating_loader: ConfargLoader) -> None:
        """The subclass's struct union registers its cast flags statically, as an ordinary field's (BUG-299)."""
        flags = populating_loader.registered_flags(_CastHolderCfg, argv=["--item.class", f"{__name__}._CastHolderSub"])
        assert flags is not None
        assert {"item.u.int", "item.u.float"} <= flags

    @pytest.mark.parametrize("field", ["u", "v"])
    def test_a_cast_word_a_variant_holds_as_a_member_is_described_as_the_member(self, field: str) -> None:
        """``--u.int`` is the variant's member on every channel, so its help is the member's (BUG-342)."""
        spec = {s.name: s for s in build_static_flags(_CastMemberUnionCfg)}[f"{field}.int"]
        assert "Force" not in spec.note

    def test_a_cast_word_a_variant_holds_as_a_member_builds_the_member(self, loader: ConfargLoader) -> None:
        """What the help describes: the member, the variant tagged."""
        argv = ["--u.class", f"{__name__}._CastIntMember", "--u.int", "5"]
        assert loader.load(_CastMemberUnionCfg, argv=argv, env={}).u == _CastIntMember(int="5")

    @pytest.mark.parametrize("flag", ["u.int", "w.str"])
    def test_a_cast_word_a_dict_variant_holds_as_a_key_gets_no_cast_flag(self, flag: str) -> None:
        """``--u.int`` writes the dict's key ``int`` on every channel, so no cast flag is registered for it (BUG-344).

        The dict's entry registers when typed, as any dict key does, so no static flag holds the name.
        """
        assert [s.name for s in build_static_flags(_CastDictKeyUnionCfg) if s.name == flag] == []

    def test_a_cast_word_a_dict_variant_holds_as_a_key_builds_the_key(self, loader: ConfargLoader) -> None:
        """What the help must describe: the dict's entry, on the leaf-union and the sequence-union arm alike."""
        cfg = loader.load(_CastDictKeyUnionCfg, argv=["--u.int", "5", "--w.str", "x"], env={})
        assert (cfg.u, cfg.w) == ({"int": 5}, {"str": "x"})

    def test_union_refuses_a_cast_beyond_its_own_scalars(self, loader: ConfargLoader) -> None:
        """--b.float 1.5 at str | bool is refused in every front-end (BUG-94)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_UnionScalarCfg, argv=["--b.float", "1.5"], env={})

    def test_cast_held_by_one_branch_of_a_struct_union(self, loader: ConfargLoader) -> None:
        """--u.x.int 5 is admitted when one variant's x holds int, as the file's pin is (BUG-214).

        The two variants type ``x`` differently, so the walk's folded type at ``u.x`` is ``str``;
        the cast is admitted on what each branch holds, and construction checks it against the
        variant the tag picks.
        """
        cfg = loader.load(_CastBranchCfg, argv=["--u.class", f"{__name__}._CastBranchA", "--u.x.int", "5"], env={})
        assert cfg.u == _CastBranchA(x=5)
        assert cfg == confarg.build(
            _CastBranchCfg,
            {"u": {"class": f"{__name__}._CastBranchA", "x": {"__cast__": "int", "__value__": "5"}}},
        )

    def test_cast_held_by_no_branch_of_a_struct_union(self, loader: ConfargLoader) -> None:
        """--u.x.bool true is refused: no variant's x holds bool (BUG-214)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastBranchCfg, argv=["--u.class", f"{__name__}._CastBranchA", "--u.x.bool", "true"], env={})

    def test_cast_the_tagged_variant_does_not_hold(self, loader: ConfargLoader) -> None:
        """--u.x.int 5 with the tag picking B is refused: B's field holds no ``int`` cast, so ``int`` names no field.

        A file's pin is refused by construction (BUG-214); the flag is typed by the variant
        the tag names, so it is refused at parse in every front-end.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_CastBranchCfg, argv=["--u.class", f"{__name__}._CastBranchB", "--u.x.int", "5"], env={})


# ---------------------------------------------------------------------------
# Union with a sequence variant (str | tuple[...], str | list[str])
# ---------------------------------------------------------------------------


class TestUnionWithSequenceContract:
    """A union mixing a scalar with a sequence variant accepts one or many tokens.

    One token stays a bare scalar; two-or-more tokens form the sequence. The
    space-separated spelling is not available everywhere, so it uses the space_sep
    fixture; the repeated spelling every front-end accepts, and means the same thing in
    each -- see TestRepeatedFlagAccumulationContract.
    """

    def test_str_tuple_single_value_is_scalar(self, loader: ConfargLoader) -> None:
        """--input foo yields the bare str for str | tuple[str, str]."""
        cfg = loader.load(_WithStrTuple, argv=["--input", "foo"], env={})
        assert cfg.input == "foo"

    def test_str_list_single_value_is_scalar(self, loader: ConfargLoader) -> None:
        """--input foo yields the bare str for str | list[str]."""
        cfg = loader.load(_WithStrList, argv=["--input", "foo"], env={})
        assert cfg.input == "foo"

    def test_bool_list_single_value_matches_scalar(self, loader: ConfargLoader) -> None:
        """--input true matches the bool variant for bool | list[str] (scalar priority)."""
        cfg = loader.load(_WithBoolList, argv=["--input", "true"], env={})
        assert cfg.input is True

    def test_bool_list_single_value_falls_back_to_list(self, loader: ConfargLoader) -> None:
        """--input hello: bool rejects it, so it fills list[str] as ['hello']."""
        cfg = loader.load(_WithBoolList, argv=["--input", "hello"], env={})
        assert cfg.input == ["hello"]

    def test_str_tuple_two_values_space_sep(self, space_sep_loader: ConfargLoader) -> None:
        """--input foo bar builds the tuple (vanilla, argparse, cyclopts)."""
        cfg = space_sep_loader.load(_WithStrTuple, argv=["--input", "foo", "bar"], env={})
        assert cfg.input == ("foo", "bar")

    def test_str_tuple_two_values_repeated(self, loader: ConfargLoader) -> None:
        """--input foo --input bar builds the tuple, in every front-end."""
        cfg = loader.load(_WithStrTuple, argv=["--input", "foo", "--input", "bar"], env={})
        assert cfg.input == ("foo", "bar")

    def test_str_list_two_values_space_sep(self, space_sep_loader: ConfargLoader) -> None:
        """--input foo bar builds the list (vanilla, argparse, cyclopts)."""
        cfg = space_sep_loader.load(_WithStrList, argv=["--input", "foo", "bar"], env={})
        assert cfg.input == ["foo", "bar"]

    def test_str_list_two_values_repeated(self, loader: ConfargLoader) -> None:
        """--input foo --input bar builds the list, in every front-end."""
        cfg = loader.load(_WithStrList, argv=["--input", "foo", "--input", "bar"], env={})
        assert cfg.input == ["foo", "bar"]

    def test_str_list_empty_builds_empty_list_space_sep(self, space_sep_loader: ConfargLoader) -> None:
        """--input with no token builds [] for str | list[str] (vanilla, argparse, cyclopts)."""
        cfg = space_sep_loader.load(_WithStrList, argv=["--input"], env={})
        assert cfg.input == []

    def test_str_tuple_empty_raises_space_sep(self, space_sep_loader: ConfargLoader) -> None:
        """--input with no token is rejected for str | tuple[str, str] (no varlen variant)."""
        with pytest.raises(ConfargError):
            space_sep_loader.load(_WithStrTuple, argv=["--input"], env={})

    def test_optional_varlen_tokens_are_stored_raw(self, loader: ConfargLoader) -> None:
        """``list[int] | None`` stores raw tokens, as the union branch does (BUG-61).

        Vanilla dispatches the resolved union, so it never coerces per element
        either; the merged dict carries the text and ``build()`` coerces it.
        """
        assert loader.merge(_WithOptionalIntList, argv=["--input", "5"], env={}) == {"input": ["5"]}

    @pytest.mark.parametrize(
        "field_type",
        [
            list[int] | None,
            set[int] | None,
            tuple[int, ...] | None,
            tuple[int, int] | None,
            _Point | None,
            list[int] | tuple[int, int] | None,
            list[str] | None,
            list[int | None] | None,
        ],
    )
    @pytest.mark.parametrize("word", ["none", "NULL"])
    def test_lone_none_word_sets_an_optional_sequence_to_none(
        self,
        loader: ConfargLoader,
        field_type: Any,
        word: str,
    ) -> None:
        """``--input none`` sets an optional sequence to None, as ``APP_INPUT=none`` does (BUG-163).

        The lone token is stored bare, the environment's shape, so the merged dicts agree too
        and ``build()`` reads the none word off it. An element type that would take the word
        does not keep it: the environment answers None there as well.
        """
        target = make_target("input", field_type, default=None)
        env_merged = confarg.merge(target, argv=[], env={"APP_INPUT": word}, env_prefix="APP_")
        assert loader.merge(target, argv=["--input", word], env={}) == env_merged == {"input": word}
        assert loader.load(target, argv=["--input", word], env={}).input is None

    @pytest.mark.parametrize(
        ("field_type", "argv", "expected"),
        [
            (list[str] | None, ["--input", '["none"]'], ["none"]),
            (list[str] | None, ["--input", "none", "--input", "none"], ["none", "none"]),
            (list[str], ["--input", "none"], ["none"]),
            (list[str] | tuple[str, str], ["--input", "none"], ["none"]),
        ],
    )
    def test_none_word_stays_an_item_where_none_is_no_whole_value(
        self,
        loader: ConfargLoader,
        field_type: Any,
        argv: list[str],
        expected: list[str],
    ) -> None:
        """The none word is an item inside an array, beside another token, or with no ``None`` variant (BUG-163)."""
        target = make_target("input", field_type, default_factory=list)
        assert loader.load(target, argv=argv, env={}).input == expected

    def test_flag_registered(self, populating_loader: ConfargLoader) -> None:
        """The union-with-sequence field flag is registered on every adapter."""
        for target in (_WithStrTuple, _WithStrList):
            flags = populating_loader.registered_flags(target)
            assert flags is not None
            assert "input" in flags

    def test_leading_bare_occurrence_beside_a_valued_one_is_a_missing_value(self, loader: ConfargLoader) -> None:
        """--input --input a is refused at the first occurrence, whose run is still empty (BUG-79).

        The same argv-order read the Optional fixed-arity spelling needs: vanilla
        shapes the accumulation at every occurrence, and the union with no varlen
        variant has no empty value to store, so the leading bare occurrence is a
        missing value even though a valued one follows.
        """
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--input'")):
            loader.merge(_WithStrTuple, argv=["--input", "--input", "a"], env={})

    def test_leading_bare_occurrence_beside_a_space_run(self, space_sep_loader: ConfargLoader) -> None:
        """--input --input a b is the space-run form of the same refusal (BUG-79)."""
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--input'")):
            space_sep_loader.merge(_WithStrTuple, argv=["--input", "--input", "a", "b"], env={})

    def test_trailing_bare_occurrence_keeps_the_run(self, loader: ConfargLoader) -> None:
        """A trailing bare occurrence adds nothing once the run is non-empty (BUG-79)."""
        assert loader.merge(_WithStrTuple, argv=["--input", "a", "--input", "b", "--input"], env={}) == {
            "input": ["a", "b"],
        }


# ---------------------------------------------------------------------------
# Inline JSON array as a single token (nargs="*" collection / union-seq fields)
# ---------------------------------------------------------------------------


class TestJsonArrayTokenContract:
    """A single inline JSON-array token sets a collection field, matching confarg.load().

    A ``nargs="*"`` flag (a varlen list or a union-with-sequence-variant) accepts one
    inline JSON array as its whole value. Elements keep their JSON types: unlike the
    space-separated form, strings are exempt from the stealing rule and ``null`` is
    expressible.
    """

    def test_varlen_list_json_array(self, loader: ConfargLoader) -> None:
        """--values '["hello", "yes", "well"]' -> strings; "yes" is NOT stolen to True."""
        cfg = loader.load(_WithStrBoolList, argv=["--values", '["hello", "yes", "well"]'], env={})
        assert cfg.values == ["hello", "yes", "well"]

    def test_varlen_list_json_preserves_null(self, loader: ConfargLoader) -> None:
        """--values '[null, 550]' -> [None, 550]; null cannot be expressed space-separated."""
        cfg = loader.load(_WithIntNoneList, argv=["--values", "[null, 550]"], env={})
        assert cfg.values == [None, 550]

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--users+", '["a", "b"]', "c"], id="space"),
            pytest.param(['--users+=["a", "b"]', "c"], id="equals"),
        ],
    )
    def test_a_token_after_a_json_array_append_is_a_stray(self, loader: ConfargLoader, argv: list[str]) -> None:
        """An append's JSON array is its one token, so the token after it is the stray vanilla refuses (BUG-345).

        argparse and cyclopts register ``--users+`` greedily and bind the ``c`` to it; the loop
        asks the host about the token after an append's run as after a value flag's.
        argparse's ``=`` binds the one token, and its parser refuses the rest itself.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)) as exc_info:
            loader.merge(_WithUsers, argv=argv, env={})
        if exc_info.type is UnknownArgumentError:
            assert "Unexpected positional argument: 'c'" in str(exc_info.value)

    def test_union_seq_json_array(self, loader: ConfargLoader) -> None:
        """--input '["a", "b"]' fills the list variant of str | list[str]."""
        cfg = loader.load(_WithStrList, argv=["--input", '["a", "b"]'], env={})
        assert cfg.input == ["a", "b"]

    def test_invalid_json_is_refused(self, loader: ConfargLoader) -> None:
        """A lone '[' token that is no JSON is no item either: the list reads nothing else (BUG-323)."""
        with pytest.raises(ConfargError) as excinfo:
            loader.load(_WithStrBoolList, argv=["--values", "[oops"], env={})
        assert str(excinfo.value) == "Invalid JSON for --values: Expecting value: line 1 column 2 (char 1)"

    def test_merged_dict_matches_vanilla(self, loader: ConfargLoader) -> None:
        """The raw merged dict is byte-identical across all five loaders (plain values)."""
        merged = loader.merge(_WithStrBoolList, argv=["--values", '["hello", "yes", "well"]'], env={})
        assert merged == {"values": ["hello", "yes", "well"]}


# ---------------------------------------------------------------------------
# Config files
# ---------------------------------------------------------------------------


@dataclass
class _MountDbA:
    kind: str = "A"
    a: int = 0


@dataclass
class _MountDbB:
    kind: str = "B"
    b: int = 1


@dataclass
class _MountInner:
    db: _MountDbA | _MountDbB = dataclasses_field(default_factory=_MountDbA)
    leaf: Simple = dataclasses_field(default_factory=Simple)


@dataclass
class _MountOuter:
    """Mount points below a direct field: a struct, and a union of structs (BUG-88)."""

    inner: _MountInner = dataclasses_field(default_factory=_MountInner)


@dataclass
class _MountVariantA:
    x: Simple = dataclasses_field(default_factory=Simple)


@dataclass
class _MountVariantB:
    y: Simple = dataclasses_field(default_factory=Simple)


@dataclass
class _MountBase:
    """Root whose subclass declares a mount point the base does not."""

    n: int = 0


@dataclass
class _MountSub(_MountBase):
    extra: Simple = dataclasses_field(default_factory=Simple)


class _MountPair(NamedTuple):
    left: Simple
    count: int


@dataclass
class _MountHoldsPair:
    """A struct inside a namedtuple field: the namedtuple holds no fragment, its field does."""

    pair: _MountPair = dataclasses_field(default_factory=lambda: _MountPair(Simple(), 0))


_MOUNT_TARGETS: list[Any] = [_MountOuter, _MountVariantA | _MountVariantB, _MountBase, _MountHoldsPair]


class TestConfigFilesContract:
    """Config-file loading and precedence behave identically in every integration."""

    @pytest.mark.parametrize(
        ("filename", "text"),
        [("c.json", '{"timeout": 1}'), ("c.yaml", "timeout: 1\n"), ("c.toml", "timeout = 1\n")],
        ids=["json", "yaml", "toml"],
    )
    def test_a_file_int_sets_a_float_field(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        filename: str,
        text: str,
    ) -> None:
        """A file's ``1`` builds the ``1.0`` the flag ``--timeout 1`` builds (BUG-154)."""
        path = tmp_path / filename
        path.write_text(text, encoding="utf-8")
        from_file = loader.load(_WithFloatTimeout, argv=["--config", str(path)], env={}).timeout
        from_flag = loader.load(_WithFloatTimeout, argv=["--timeout", "1"], env={}).timeout
        assert repr(from_file) == repr(from_flag) == "1.0"

    @pytest.mark.parametrize(
        ("argv", "env"),
        [(["--timeout", "0x10"], {}), ([], {"X_TIMEOUT": "0x10"})],
        ids=["argv", "env"],
    )
    def test_a_hex_token_sets_a_float_field(self, loader: ConfargLoader, argv: list[str], env: dict[str, str]) -> None:
        """``--timeout 0x10`` builds the ``16.0`` a YAML file's ``timeout: 0x10`` builds."""
        assert repr(loader.load(_WithFloatTimeout, argv=argv, env=env, env_prefix="X_").timeout) == "16.0"

    def test_a_number_too_large_for_a_float_reads_as_inf_and_warns(self, loader: ConfargLoader, tmp_json) -> None:
        """A file's digits read as they do on the CLI, each warning naming where it was written (BUG-154).

        A file's value is named by its field, a token by the flag or variable the user typed:
        a parser reads it before the field's path is spelled.
        """
        digits = "1" + "0" * 400
        cases = [
            (["--config", str(tmp_json(f'{{"timeout": {digits}}}'))], {}, "inf at 'timeout'"),
            (["--timeout", digits], {}, "for --timeout is too large"),
            ([], {"X_TIMEOUT": "1e400"}, "for X_TIMEOUT is too large"),
        ]
        for argv, env, where in cases:
            with pytest.warns(confarg.exceptions.FloatOverflowWarning, match=where) as caught:
                assert loader.load(_WithFloatTimeout, argv=argv, env=env, env_prefix="X_").timeout == math.inf
            assert len(caught) == 1

    def test_an_overflowing_token_merges_as_inf_and_its_dump_reads_back(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
    ) -> None:
        """``merge()`` holds the infinity the token reads as, so a dump of it loads the same value back."""
        with pytest.warns(confarg.exceptions.FloatOverflowWarning):
            merged = loader.merge(_WithFloatTimeout, argv=["--timeout", "1e400"], env={})
        assert merged["timeout"] == math.inf
        path = tmp_path / "merged.yaml"
        confarg.dump_file(merged, path)
        assert loader.load(_WithFloatTimeout, argv=["--config", str(path)], env={}).timeout == math.inf

    def test_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Files passed via --config are loaded and merged."""
        cfg_file = tmp_yaml("host: filehost\nport: 5432\n")
        cfg = loader.load(Simple, argv=["--config", str(cfg_file)], env={})
        assert cfg.host == "filehost"
        assert cfg.port == 5432

    def test_config_file_via_files_param(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Files passed via files= are loaded without any CLI flag."""
        cfg_file = tmp_yaml("host: file_host\nport: 9999\n")
        cfg = loader.load(Simple, argv=[], env={}, files=[cfg_file])
        assert cfg.host == "file_host"
        assert cfg.port == 9999

    def test_csv_include_coerces_to_target_types(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        tmp_yaml,
    ) -> None:
        """A CSV pulled in by __include__ coerces its cells to the target leaf types."""
        (tmp_path / "rows.csv").write_text("host,port\nfilehost,5432\n")
        cfg_file = tmp_yaml("db:\n  __include__: ./rows.csv\n")
        cfg = loader.load(WithCsvRows, argv=["--config", str(cfg_file)], env={})
        assert cfg.db == [Simple(host="filehost", port=5432)]

    def test_include_list_layers_in_order(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        tmp_yaml,
    ) -> None:
        """A list-valued __include__ layers left to right, later entries winning."""
        (tmp_path / "a.yaml").write_text("host: a_host\nport: 1\n")
        (tmp_path / "b.yaml").write_text("host: b_host\n")
        cfg_file = tmp_yaml("__include__: [./a.yaml, ./b.yaml]\n")
        cfg = loader.load(Simple, argv=["--config", str(cfg_file)], env={})
        assert cfg == Simple(host="b_host", port=1)

    def test_cli_overrides_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """CLI values take priority over config-file values."""
        cfg_file = tmp_yaml("host: filehost\nport: 1111\n")
        cfg = loader.load(Simple, argv=["--config", str(cfg_file), "--port", "2222"], env={})
        assert cfg.host == "filehost"
        assert cfg.port == 2222

    def test_env_overrides_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Env vars take priority over config-file values."""
        cfg_file = tmp_yaml("host: filehost\nport: 1111\n")
        cfg = loader.load(
            Simple,
            argv=["--config", str(cfg_file)],
            env={"MYAPP_PORT": "3333"},
            env_prefix="MYAPP_",
        )
        assert cfg.host == "filehost"
        assert cfg.port == 3333

    def test_multiple_config_files_merged(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Later --config files override earlier ones (repeated-flag form works everywhere)."""
        base = tmp_yaml("host: base\nport: 1000\n", filename="base.yaml")
        override = tmp_yaml("port: 2000\n", filename="override.yaml")
        cfg = loader.load(Simple, argv=["--config", str(base), "--config", str(override)], env={})
        assert cfg.host == "base"
        assert cfg.port == 2000

    def test_subkey_config_loads_under_subkey(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config.db file.yaml loads file contents under the 'db' key."""
        db_cfg = tmp_yaml("host: db_host\nport: 5555\nname: db_name\n", filename="db.yaml")
        cfg = loader.load(AppConfig, argv=["--config.db", str(db_cfg)], env={})
        assert cfg.db == DbConfig(host="db_host", port=5555, name="db_name")

    def test_subkey_and_root_config_combined(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Root --config and --config.db combine; CLI still wins over both."""
        root_cfg = tmp_yaml("debug: true\ncache:\n  enabled: false\n", filename="root.yaml")
        db_cfg = tmp_yaml("host: from_file\nport: 1111\nname: n\n", filename="db.yaml")
        cfg = loader.load(
            AppConfig,
            argv=["--config", str(root_cfg), "--config.db", str(db_cfg), "--db.port", "9999"],
            env={},
        )
        assert cfg.debug is True
        assert cfg.cache == CacheConfig(enabled=False)
        assert cfg.db.host == "from_file"
        assert cfg.db.port == 9999

    def test_left_to_right_subkey_then_root(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config.db db.yaml --config root.yaml: root file (rightmost) wins for db."""
        root_cfg = tmp_yaml(
            "db:\n  host: root_host\n  port: 1111\n  name: root_db\ncache:\n  enabled: true\n",
            filename="root.yaml",
        )
        db_cfg = tmp_yaml("host: db_host\nport: 5555\nname: db_db\n", filename="db.yaml")
        cfg = loader.load(AppConfig, argv=["--config.db", str(db_cfg), "--config", str(root_cfg)], env={})
        assert cfg.db == DbConfig(host="root_host", port=1111, name="root_db")

    def test_left_to_right_root_then_subkey(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config root.yaml --config.db db.yaml: subkey file (rightmost) wins for db."""
        root_cfg = tmp_yaml(
            "db:\n  host: root_host\n  port: 1111\n  name: root_db\ncache:\n  enabled: true\n",
            filename="root.yaml",
        )
        db_cfg = tmp_yaml("host: db_host\nport: 5555\nname: db_db\n", filename="db.yaml")
        cfg = loader.load(AppConfig, argv=["--config", str(root_cfg), "--config.db", str(db_cfg)], env={})
        assert cfg.db == DbConfig(host="db_host", port=5555, name="db_db")

    def test_bare_config_flag_refused(self, loader: ConfargLoader) -> None:
        """A bare --config is an error in every front-end, never a silent no-op (BUG-51)."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(Simple, argv=["--config"], env={})

    def test_bare_config_error_names_the_flag(self, loader: ConfargLoader) -> None:
        """Where confarg raises the refusal itself, its message names the config flag (BUG-51)."""
        with pytest.raises(_REJECTS_BARE_FLAG) as excinfo:
            loader.load(Simple, argv=["--config"], env={})
        if isinstance(excinfo.value, ConfargError):
            assert "Missing file path after --config" in str(excinfo.value)

    def test_bare_config_subpath_flag_refused(self, loader: ConfargLoader) -> None:
        """A bare --config.<subpath> is refused like the root flag (BUG-51)."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(AppConfig, argv=["--config.db"], env={})

    def test_bare_config_append_flag_refused(self, loader: ConfargLoader) -> None:
        """A bare --config.<subpath>+ mounts nothing on no front-end (BUG-51)."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(WithList, argv=["--config.tags+"], env={})

    def test_bare_config_append_after_a_file_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A bare --config.<subpath>+ tailing a carried one is an error, not a dropped tail (BUG-51)."""
        tags_file = tmp_yaml("- a\n- b\n", filename="tags.yaml")
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(WithList, argv=["--config.tags+", str(tags_file), "--config.tags+"], env={})

    @pytest.mark.parametrize(
        ("target", "flag"),
        [(Simple, "--config"), (AppConfig, "--config.db"), (WithList, "--config.tags+")],
    )
    def test_bare_config_flag_before_help_refused(self, loader: ConfargLoader, target: type, flag: str) -> None:
        """A bare config flag is refused before a later --help can show help (BUG-63)."""
        with pytest.raises(ConfargError, match="Missing file path after --config"):
            loader.load(target, argv=[flag, "--help"], env={})

    @pytest.mark.parametrize("cli_prefix", ["", "cfg"], ids=["unprefixed", "prefixed"])
    @pytest.mark.parametrize(
        ("target", "flag"),
        [(Simple, "config"), (AppConfig, "config.db"), (WithList, "config.tags+")],
    )
    def test_bare_config_error_names_the_flag_as_typed(
        self,
        loader: ConfargLoader,
        target: type,
        flag: str,
        cli_prefix: str,
    ) -> None:
        """A bare ``--cfg.config.db`` is refused by that name, not by the ``--config`` a host may own."""
        typed = f"--{cli_prefix}.{flag}" if cli_prefix else f"--{flag}"
        message = f"Missing file path after {typed}. Usage: {typed} /path/to/config.yaml"
        with pytest.raises(ConfargError, match=re.escape(message)):
            loader.load(target, argv=[typed, "--help"], env={}, cli_prefix=cli_prefix)

    @pytest.mark.parametrize(
        ("target", "flag"),
        [(Simple, "--config"), (AppConfig, "--config.db"), (WithList, "--config.tags+")],
    )
    def test_help_before_a_bare_config_flag_shows_help(self, target: type, flag: str) -> None:
        """A --help ahead of a bare config flag shows help, as it does ahead of the framework's own (BUG-63).

        argparse and cyclopts answer argv in order: the refusal is reached only past the
        --help. The clicklike parsers refuse a missing value before running --help.
        """
        for loader in (ArgparseLoader(), CycloptsLoader()):
            with pytest.raises(SystemExit) as excinfo:
                loader.merge(target, argv=["--help", flag], env={})
            assert excinfo.value.code == 0, loader.id

    def test_clicklike_refuse_a_bare_config_flag_after_help_in_their_own_parser(self) -> None:
        """Click and typer exit with their usage error on --help --config, as on their own options (BUG-63).

        The approved divergence
        (docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare):
        their parser refuses an option's missing value before any eager callback runs.
        """
        for loader in (ClickLoader(), TyperLoader()):
            with pytest.raises(SystemExit) as excinfo:
                loader.merge(Simple, argv=["--help", "--config"], env={})
            assert excinfo.value.code == 2, loader.id

    def test_unknown_subpath_rejected_on_every_frontend(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config.<subpath> naming no field is an error everywhere, not a silent mount (BUG-50)."""
        db_cfg = tmp_yaml("host: h\nport: 1\nname: n\n", filename="db.yaml")
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(AppConfig, argv=["--config.dbb", str(db_cfg)], env={})

    def test_unknown_subpath_error_names_the_field(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Where confarg raises the refusal itself, its message names the flag (BUG-50)."""
        db_cfg = tmp_yaml("host: h\nport: 1\nname: n\n", filename="db.yaml")
        with pytest.raises(_REJECTS_BARE_FLAG) as excinfo:
            loader.load(AppConfig, argv=["--config.dbb", str(db_cfg)], env={})
        if isinstance(excinfo.value, ConfargError):
            assert "--config.dbb" in str(excinfo.value)
            assert "names no field" in str(excinfo.value)

    def test_config_flag_registered_by_default(self, populating_loader: ConfargLoader) -> None:
        """populate_* registers the --config flag (and subkey flags) by default."""
        flags = populating_loader.registered_flags(AppConfig)
        assert flags is not None
        assert "config" in flags
        assert "config.db" in flags

    def test_config_flag_absent_when_disabled(self, populating_loader: ConfargLoader) -> None:
        """config_flag='' suppresses --config registration."""
        flags = populating_loader.registered_flags(Simple, config_flag="")
        assert flags is not None
        assert "config" not in flags

    def test_custom_config_flag_name(self, populating_loader: ConfargLoader) -> None:
        """config_flag='cfg' registers --cfg instead of --config."""
        flags = populating_loader.registered_flags(Simple, config_flag="cfg")
        assert flags is not None
        assert "cfg" in flags
        assert "config" not in flags

    def test_dict_field_gets_a_subkey_flag(self, populating_loader: ConfargLoader) -> None:
        """A dict field is a mount point too, so its --config.<name> flag is registered (BUG-50)."""
        flags = populating_loader.registered_flags(WithCollections)
        assert flags is not None
        assert "config.mapping" in flags

    def test_union_of_structs_field_gets_a_subkey_flag(self, populating_loader: ConfargLoader) -> None:
        """A union-of-structs field is a mount point too, so its --config.<name> flag is registered (BUG-70).

        Like a struct or a dict field's entry (BUG-50), on the adapters that register flags.
        """
        flags = populating_loader.registered_flags(_FieldTagged)
        assert flags is not None
        assert "config.u" in flags

    def test_union_mount_entry_help_names_the_tag(self) -> None:
        """The union mount entry's help says the file must name its variant with the tag (BUG-70).

        The field's own flags are per-variant, so without this line the reader cannot
        learn that the fragment's top level carries the tag.
        """
        specs = {s.name: s for s in build_static_flags(_FieldTagged)}
        assert "'class'" in specs["config.u"].rendered_help()

    def test_config_subkeys_false_root_only(self, populating_loader: ConfargLoader) -> None:
        """config_subkeys=False registers only the root --config flag, at every depth."""
        flags = populating_loader.registered_flags(AppConfig, config_subkeys=False)
        assert flags is not None
        assert "config" in flags
        assert "config.db" not in flags
        deep = populating_loader.registered_flags(_MountOuter, config_subkeys=False)
        assert deep is not None
        assert not {f for f in deep if f.startswith("config.inner")}

    def test_mount_point_below_a_field_gets_a_subkey_flag(self, populating_loader: ConfargLoader) -> None:
        """A mount point below a direct field is registered as the direct one is (BUG-88).

        ``--config.<path>`` projects the configuration tree onto filenames, so the projection
        does not stop at the root's own fields.
        """
        flags = populating_loader.registered_flags(_MountOuter)
        assert flags is not None
        assert {"config.inner", "config.inner.db", "config.inner.leaf"} <= flags

    def test_deep_union_mount_entry_help_names_the_tag(self) -> None:
        """A union-of-structs mount point below a field keeps the tag line of its help (BUG-88, BUG-70)."""
        specs = {s.name: s for s in build_static_flags(_MountOuter)}
        assert "'class'" in specs["config.inner.db"].rendered_help()

    @pytest.mark.parametrize(
        ("target", "entry"),
        [
            (_MountVariantA | _MountVariantB, "config.x"),
            (_MountBase, "config.extra"),
            (_MountHoldsPair, "config.pair.left"),
        ],
        ids=["union-root-variant-field", "subclass-only-field", "struct-in-a-namedtuple"],
    )
    def test_every_member_the_walk_reaches_gets_its_mount_entry(
        self,
        populating_loader: ConfargLoader,
        target: Any,
        entry: str,
    ) -> None:
        """A mount point is listed wherever the type walk reaches one, not only at a struct's own fields.

        A union root's variant fields, a field only a subclass declares, and a struct held by a
        namedtuple are all mounted by vanilla; each gets its ``--help`` entry too.
        """
        flags = populating_loader.registered_flags(target)
        assert flags is not None
        assert entry in flags

    @pytest.mark.parametrize("target", _MOUNT_TARGETS, ids=lambda t: getattr(t, "__name__", str(t)))
    def test_every_listed_mount_point_is_accepted(self, loader: ConfargLoader, target: Any, tmp_path: Path) -> None:
        """Every ``--config.<path>`` entry registration lists, every front-end mounts.

        The listing is read off the walk that checks a mount, so ``--help`` never offers a
        mount point the parse refuses.
        """
        frag = tmp_path / "frag.json"
        frag.write_text("{}", encoding="utf-8")
        entries = [
            s.name
            for s in build_static_flags(target)
            if s.name.startswith("config.") and s.name.removeprefix("config.") not in {"locals", "_locals"}
        ]
        assert entries
        for name in entries:
            loader.merge(target, argv=[f"--{name}", str(frag)], env={})


# ---------------------------------------------------------------------------
# Pipeline parity: the source pipeline the adapters share with load()
# ---------------------------------------------------------------------------


class TestPipelineParity:
    """One test per behavior of the source pipeline the CLI adapters share with ``confarg.load()``."""

    def test_custom_config_flag_env_pointer(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A custom config_flag is honored for env-specified config files."""
        cfg = tmp_yaml("host: envhost\nport: 5432\nname: envdb\n")
        result = loader.load(
            DbConfig,
            argv=[],
            env={"MYAPP_CONF": str(cfg)},
            env_prefix="MYAPP_",
            config_flag="conf",
        )
        assert result == DbConfig(host="envhost", port=5432, name="envdb")

    def test_config_append_syntax(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config.field+ appends file items to a list instead of replacing it."""
        base = tmp_yaml("users:\n  - alice\n  - bob\n", filename="base.yaml")
        extra = tmp_yaml("- carol\n", filename="extra.yaml")
        target = make_target("users", list[str])
        result = loader.load(
            target,
            argv=["--config.users+", str(extra)],
            env={},
            files=[base],
        )
        assert result.users == ["alice", "bob", "carol"]

    def test_env_config_loads_named_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """env_config names an env var whose value is a config file path.

        The env var itself is not parsed as a field (no unknown-field warning / stray value).
        """
        cfg = tmp_yaml("host: filehost\nport: 1234\nname: filedb\n")
        result = loader.load(
            DbConfig,
            argv=[],
            env={"MYAPP_CONFIG_FILE": str(cfg), "MYAPP_PORT": "9999"},
            env_prefix="MYAPP_",
            env_config="MYAPP_CONFIG_FILE",
        )
        # Inline env var wins over the env_config file; other fields come from the file.
        assert result == DbConfig(host="filehost", port=9999, name="filedb")

    def test_env_config_subpath_ordering(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Env-specified config files load shallow-to-deep, so deeper paths win."""
        base = tmp_yaml(
            """\
            db:
              host: basehost
              port: 1111
              name: basedb
            cache:
              enabled: false
            """,
            filename="base.yaml",
        )
        db = tmp_yaml("host: dbhost\nport: 2222\nname: dbdb\n", filename="db.yaml")
        # Mapping order is deliberately deep-first; the pipeline must sort so the
        # global file loads first and the subpath file overrides it.
        result = loader.load(
            AppConfig,
            argv=[],
            env={"MYAPP_CONFIG__DB": str(db), "MYAPP_CONFIG": str(base)},
            env_prefix="MYAPP_",
        )
        assert result.db == DbConfig(host="dbhost", port=2222, name="dbdb")
        assert result.cache == CacheConfig(enabled=False)

    def test_empty_config_flag_treats_config_as_field(self, loader: ConfargLoader) -> None:
        """config_flag="" disables config handling; a field named "config" stays a field."""
        target = make_target("config", str)
        result = loader.load(
            target,
            argv=[],
            env={"MYAPP_CONFIG": "hello"},
            env_prefix="MYAPP_",
            config_flag="",
        )
        assert result.config == "hello"

    def test_scalar_root_target_via_env(self, loader: ConfargLoader) -> None:
        """A non-struct root target works through every integration (build's __root__ path).

        The CLI channel is
        covered by :class:`TestCliPrefixContract`, which needs a cli_prefix to
        name the root.
        """
        result = loader.load(int, argv=[], env={"MYAPP_": "8080"}, env_prefix="MYAPP_", config_flag="")
        assert result == 8080


# ---------------------------------------------------------------------------
# cli_prefix
# ---------------------------------------------------------------------------


@dataclass
class _RootItem:
    """An element of a collection root."""

    name: str
    size: int


class TestCliPrefixContract:
    """``cli_prefix`` namespaces every confarg flag, identically in every integration.

    The adapters apply it when registering flags and strip it when reading them
    back (BUG-2).  The loader
    harness hands it to ``populate_*`` only, so every test here also covers
    recovering the prefix recorded at registration time.
    """

    @pytest.mark.parametrize(
        "cli_prefix",
        ["cfg.", ".cfg", "a..b", "-cfg", "--cfg", "1x", "cfg x", "cfg+", "cfg-", "my-app", "℘"],
    )
    def test_a_malformed_prefix_is_refused(self, loader: ConfargLoader, cli_prefix: str) -> None:
        """A prefix whose dotted segments are not all identifiers is refused at the call, naming it (BUG-368).

        Under it, no flag a user writes reaches the configuration: vanilla refuses each one, and
        ``load_known()`` hands each back to the application, its override lost.
        """
        with pytest.raises(ValueError, match=re.escape(f"cli_prefix={cli_prefix!r}")):
            loader.load(Simple, argv=[], env={}, cli_prefix=cli_prefix)

    @pytest.mark.parametrize("cli_prefix", ["cfg", "app.db", "_x", "über"])
    def test_a_dotted_identifier_prefix_is_accepted(self, loader: ConfargLoader, cli_prefix: str) -> None:
        """Every dotted segment an identifier, as a field's name is (BUG-368)."""
        assert loader.load(Simple, argv=[f"--{cli_prefix}.port", "2"], env={}, cli_prefix=cli_prefix).port == 2

    def test_scalar_root_from_cli(self, loader: ConfargLoader) -> None:
        """``--<prefix> VALUE`` sets a non-struct root — the CLI spelling BUG-2 lacked."""
        assert loader.load(int, argv=["--app", "8080"], env={}, cli_prefix="app", config_flag="") == 8080

    def test_scalar_root_merges_to_root_key(self, loader: ConfargLoader) -> None:
        """The merged dict for a scalar root is byte-identical to vanilla's ``__root__`` dict."""
        merged = loader.merge(int, argv=["--app", "8080"], env={}, cli_prefix="app", config_flag="")
        assert merged == {"__root__": 8080}

    def test_scalar_root_json_cast(self, loader: ConfargLoader) -> None:
        """``--<prefix>.json`` sets a non-struct root, as vanilla's root cast does."""
        assert loader.load(int, argv=["--app.json", "42"], env={}, cli_prefix="app", config_flag="") == 42

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--app", "3", "--app.json", "4"], 4),
            (["--app.json", "4", "--app", "3"], 3),
            (["--app=3", "--app.json=4"], 4),
        ],
    )
    def test_scalar_root_last_of_plain_and_json_cast_wins(
        self,
        loader: ConfargLoader,
        argv: list[str],
        expected: int,
    ) -> None:
        """Of ``--<prefix>`` and ``--<prefix>.json`` on a scalar root, the last typed wins (REF-44).

        The root's two spellings write one value, as a field's plain flag and its casts do:
        the adapters once let the plain flag win whatever the order.
        """
        assert loader.load(int, argv=argv, env={}, cli_prefix="app", config_flag="") == expected

    def test_scalar_root_json_cast_list(self, loader: ConfargLoader) -> None:
        """A root ``.json`` cast builds a whole collection root from one token."""
        got = loader.load(list[int], argv=["--app.json", "[1, 2]"], env={}, cli_prefix="app", config_flag="")
        assert got == [1, 2]

    def test_scalar_root_optional_none_token(self, loader: ConfargLoader) -> None:
        """The ``none`` token resolves to None for an optional scalar root."""
        assert loader.load(str | None, argv=["--app", "none"], env={}, cli_prefix="app", config_flag="") is None

    def test_bare_prefix_flag_on_struct_root_refused(self, loader: ConfargLoader) -> None:
        """The bare ``--<prefix>`` flag names no field of a struct-like root (BUG-91)."""
        target = make_target("name", str)
        with pytest.raises((ConfargError, SystemExit)):
            loader.merge(target, argv=["--app", "val"], env={}, cli_prefix="app")

    @pytest.mark.parametrize("root", [int, list[int], DbConfig], ids=["scalar", "collection", "struct"])
    @pytest.mark.parametrize("argv", [["--app+", "1"], ["--app-"]], ids=["append", "delete"])
    def test_bare_prefix_flag_with_a_merge_suffix_refused(
        self,
        loader: ConfargLoader,
        root: Any,
        argv: list[str],
    ) -> None:
        """No flag appends onto or deletes from the root, which is set whole or has fields (BUG-178).

        Vanilla and ``load_known()`` name the cause; an adapter's host refuses the flag it never
        registered, before confarg's loop reads argv.
        """
        with pytest.raises((ConfargError, SystemExit)):
            loader.merge(root, argv=argv, env={}, cli_prefix="app")

    def test_bare_prefix_flag_on_leaf_root_refused(self, loader: ConfargLoader) -> None:
        """A registered leaf as the root refuses the bare ``--<prefix>`` flag too (BUG-91).

        The scalar root's only CLI spelling has no reader on a leaf root: the flat
        tagged form (``--app.class uuid.UUID --app.hex …``) is how it is spelled.
        """
        with pytest.raises((ConfargError, SystemExit)):
            loader.merge(UUID, argv=["--app", _UUID_TEXT], env={}, cli_prefix="app")

    def test_prefixed_flat_field(self, loader: ConfargLoader) -> None:
        """A flat field is addressed as ``--<prefix>.<field>``."""
        target = make_target("name", str)
        assert loader.load(target, argv=["--app.name", "val"], env={}, cli_prefix="app").name == "val"

    def test_prefixed_nested_field(self, loader: ConfargLoader) -> None:
        """A nested path keeps the prefix in front of the whole dotted path."""
        result = loader.load(
            AppConfig,
            argv=["--cfg.db.host", "h", "--cfg.db.port", "1", "--cfg.db.name", "n"],
            env={},
            cli_prefix="cfg",
        )
        assert result.db == DbConfig(host="h", port=1, name="n")

    def test_prefixed_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The config-file flag is prefixed too, as vanilla requires (``--<prefix>.config``)."""
        cfg = tmp_yaml("{host: filehost, port: 5432, name: filedb}")
        result = loader.load(DbConfig, argv=["--app.config", str(cfg)], env={}, cli_prefix="app")
        assert result == DbConfig(host="filehost", port=5432, name="filedb")

    def test_prefixed_collection_patch(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Argv-order collection patches survive the prefix strip of the argv rescan."""
        base = tmp_yaml("users: [alice, bob, claire]")
        cfg = loader.load(
            _WithUsers,
            argv=["--app.config", str(base), "--app.users.0", "allan"],
            env={},
            cli_prefix="app",
        )
        assert cfg.users == ["allan", "bob", "claire"]

    def test_prefixed_expression_over_cli(self, loader: ConfargLoader) -> None:
        """Eager coercion still happens under a prefix, so CLI numbers work in expressions."""
        target = make_target("port", int)
        assert loader.load(target, argv=["--app.port", "8080"], env={}, cli_prefix="app").port == 8080

    def test_every_registered_flag_carries_the_prefix(self, populating_loader: ConfargLoader) -> None:
        """``populate_*`` registers nothing outside the prefix namespace."""
        flags = populating_loader.registered_flags(AppConfig, cli_prefix="app")
        assert flags
        assert all(f == "app" or f.startswith("app.") for f in flags), sorted(flags)

    def test_scalar_root_registers_the_bare_prefix_flag(self, populating_loader: ConfargLoader) -> None:
        """A non-struct root is registered as the bare ``--<prefix>`` flag."""
        flags = populating_loader.registered_flags(int, cli_prefix="app", config_flag="")
        assert flags == {"app"}

    def test_no_prefix_registers_no_scalar_root_flag(self, populating_loader: ConfargLoader) -> None:
        """Without a prefix there is no flag name for a scalar root — as in vanilla."""
        assert populating_loader.registered_flags(int, config_flag="") == set()

    @pytest.mark.parametrize(
        "root",
        [
            pytest.param(int, id="scalar"),
            pytest.param(list[int], id="list"),
            pytest.param(set[str], id="set"),
            pytest.param(tuple[int, ...], id="varlen-tuple"),
            pytest.param(tuple[int, str], id="fixed-tuple"),
            pytest.param(_Point, id="namedtuple"),
            pytest.param(dict[str, int], id="dict"),
            pytest.param(int | list[int], id="union-with-a-list"),
            pytest.param(list[int] | None, id="optional-list"),
        ],
    )
    def test_root_spec_is_shaped_as_a_field_of_its_type(self, root: Any) -> None:
        """The bare prefix flag is registered in the shape a field of the root's type is (BUG-177)."""
        [field_spec] = [s for s in build_static_flags(make_target("x", root), config_flag="") if s.name == "x"]
        root_spec = _whole_root_spec(root)
        shape = ("nargs", "whole_value", "stands_bare", "refuses_bare", "usage")
        assert {a: getattr(root_spec, a) for a in shape} == {a: getattr(field_spec, a) for a in shape}

    @pytest.mark.parametrize(
        ("root", "argv", "expected"),
        [
            pytest.param(list[int], ["--app", "1", "2"], [1, 2], id="list"),
            pytest.param(set[int], ["--app", "1", "2"], {1, 2}, id="set"),
            pytest.param(tuple[int, ...], ["--app", "1", "2"], (1, 2), id="varlen-tuple"),
            pytest.param(int | list[int], ["--app", "1", "2"], [1, 2], id="union-with-a-list"),
            pytest.param(list[int] | None, ["--app", "1", "2"], [1, 2], id="optional-list"),
            pytest.param(list[int], ["--app", "1", "--app", "2"], [1, 2], id="repeated"),
        ],
    )
    def test_varlen_root_takes_its_fields_run(
        self,
        space_sep_loader: ConfargLoader,
        root: Any,
        argv: list[str],
        expected: Any,
    ) -> None:
        """``--app 1 2`` sets a collection root as ``--xs 1 2`` sets a field of its type (BUG-177)."""
        assert space_sep_loader.load(root, argv=argv, env={}, cli_prefix="app", config_flag="") == expected

    def test_repeated_root_flag_joins_its_runs(self, repeated_loader: ConfargLoader) -> None:
        """A repeated bare flag is one run, as a repeated list field's is (BUG-177)."""
        got = repeated_loader.load(list[int], argv=["--app", "1", "--app", "2"], env={}, cli_prefix="app")
        assert got == [1, 2]

    @pytest.mark.parametrize(
        ("root", "argv", "expected"),
        [
            pytest.param(tuple[int, str], ["--app", "1", "a"], (1, "a"), id="fixed-tuple"),
            pytest.param(_Point, ["--app", "1", "2"], _Point(1, 2), id="namedtuple"),
            pytest.param(list[int], ["--app", "[1, 2]"], [1, 2], id="list-json-array"),
            pytest.param(dict[str, int], ["--app", '{"a": 1}'], {"a": 1}, id="dict-object"),
            pytest.param(list[int], ["--app"], [], id="bare-list"),
            pytest.param(list[int] | None, ["--app"], [], id="bare-optional-list"),
            pytest.param(int, ["--app", "1", "--app", "2"], 2, id="repeated-scalar-last-wins"),
        ],
    )
    def test_root_takes_what_a_field_of_its_type_takes(
        self,
        loader: ConfargLoader,
        root: Any,
        argv: list[str],
        expected: Any,
    ) -> None:
        """Positions, a whole JSON value and a bare occurrence set the root as they set its field (BUG-177)."""
        assert loader.load(root, argv=argv, env={}, cli_prefix="app", config_flag="") == expected

    @pytest.mark.parametrize(
        ("root", "argv", "expected"),
        [
            pytest.param(tuple[int, str], ["--app", '[1, "a"]'], (1, "a"), id="fixed-tuple-json-array"),
            pytest.param(_Point, ["--app", '{"x": 1, "y": 2}'], _Point(1, 2), id="namedtuple-object"),
        ],
    )
    def test_fixed_arity_root_takes_a_whole_value_token(
        self,
        whole_value_arity_loader: ConfargLoader,
        root: Any,
        argv: list[str],
        expected: Any,
    ) -> None:
        """A fixed-arity root takes one whole JSON token where its field does (BUG-177)."""
        assert whole_value_arity_loader.load(root, argv=argv, env={}, cli_prefix="app", config_flag="") == expected

    def test_fixed_arity_root_needs_every_position(self, loader: ConfargLoader) -> None:
        """A short run is a missing value whose usage spells every position, as a field's is (BUG-177)."""
        with pytest.raises((ConfargError, SystemExit)) as excinfo:
            loader.merge(tuple[int, str], argv=["--app", "1"], env={}, cli_prefix="app", config_flag="")
        if isinstance(excinfo.value, ConfargError):
            assert str(excinfo.value) == "Missing value for '--app'. Usage: --app <value> <value>"

    @pytest.mark.parametrize(
        ("target", "argv"),
        [
            pytest.param(list[_RootItem], ["--app.0.name", "a", "--app.0.size", "1"], id="list-element-field"),
            pytest.param(list[_RootItem], ["--app.0", '{"name": "a", "size": 1}'], id="list-element"),
            pytest.param(dict[str, int], ["--app.k", "1"], id="dict-key"),
            pytest.param(tuple[int, int], ["--app.0", "1", "--app.1", "2"], id="fixed-tuple-element"),
            pytest.param(_Point, ["--app.x", "1", "--app.y", "2"], id="namedtuple-field"),
            pytest.param(int, ["--app.class", "X"], id="tag"),
        ],
    )
    def test_path_below_a_non_struct_root_is_refused(
        self,
        loader: ConfargLoader,
        target: type,
        argv: list[str],
    ) -> None:
        """No flag addresses a path below a non-struct root: its value is set whole (BUG-172).

        ``build()`` reads such a root from ``__root__`` alone, so a value written at a path below
        it would be dropped without a word.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(target, argv=argv, env={}, cli_prefix="app", config_flag="")

    @pytest.mark.parametrize(
        ("target", "subpath"),
        [
            pytest.param(list[_RootItem], "0", id="list-element"),
            pytest.param(dict[str, int], "k", id="dict-key"),
            pytest.param(_Point, "x", id="namedtuple-field"),
        ],
    )
    def test_mount_below_a_non_struct_root_is_refused(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        target: type,
        subpath: str,
    ) -> None:
        """A config file mounted below a non-struct root is refused like the flag (BUG-172)."""
        doc = tmp_path / "value.json"
        doc.write_text("1")
        with pytest.raises(ConfargError, match="which is set whole"):
            loader.merge(target, argv=[f"--app.config.{subpath}", str(doc)], env={}, cli_prefix="app")

    @pytest.mark.parametrize(
        ("cli_prefix", "flag"),
        [pytest.param("app", "--app.json", id="prefix"), pytest.param("", "--json", id="no-prefix")],
    )
    def test_root_json_cast_sets_a_dict_root(self, loader: ConfargLoader, cli_prefix: str, flag: str) -> None:
        """On a dict root the root ``json`` cast sets the whole dict, rather than a key named ``json`` (BUG-172)."""
        got = loader.load(dict[str, int], argv=[flag, '{"k": 1}'], env={}, cli_prefix=cli_prefix, config_flag="")
        assert got == {"k": 1}

    def test_locals_beside_a_non_struct_root_stay_addressable(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The locals namespace lives beside a non-struct root's value, so its flags stay accepted."""
        cfg = tmp_yaml("locals:\n  n: 3\n__root__: ${locals.n}\n")
        got = loader.load(int, argv=["--app.config", str(cfg), "--app.locals.n", "5"], env={}, cli_prefix="app")
        assert got == 5


# ---------------------------------------------------------------------------
# Inheritance-based dispatch (base class with subclasses)
# ---------------------------------------------------------------------------


class TestInheritanceDispatchContract:
    """Base-class targets dispatch to subclasses identically in every integration."""

    def test_class_flag_registered(self, populating_loader: ConfargLoader) -> None:
        """populate_* registers --class for a base dataclass with subclasses."""
        flags = populating_loader.registered_flags(_BaseDB, config_flag="")
        assert flags is not None
        assert "class" in flags

    def test_subclass_fields_registered(self, populating_loader: ConfargLoader) -> None:
        """populate_* also registers subclass fields as top-level flags."""
        flags = populating_loader.registered_flags(_BaseDB, config_flag="")
        assert flags is not None
        assert {"dbpath", "host", "port"} <= flags

    def test_class_completer_offers_each_subclass_once_nearest_first(self) -> None:
        """The --class completer lists every subclass exactly once, breadth-first.

        A diamond subclass is reachable by two inheritance paths and must not be
        offered twice; direct subclasses come before their own descendants.
        """
        flags = build_static_flags(_DiamondBase, config_flag="")
        class_spec = next(f for f in flags if f.name == "class")
        assert class_spec.completer is not None
        expected = [f"{__name__}._Diamond{name}" for name in ("Left", "Right", "Join")]
        assert class_spec.completer("") == expected

    def test_dispatch_sqlite(self, loader: ConfargLoader) -> None:
        """--class selects and constructs the SQLite subclass."""
        result = loader.load(
            _BaseDB,
            argv=["--class", f"{__name__}._SQLiteDB", "--dbpath", "/var/db/app.sqlite"],
            env={},
            config_flag="",
        )
        assert isinstance(result, _SQLiteDB)
        assert result.dbpath == "/var/db/app.sqlite"

    def test_dispatch_server(self, loader: ConfargLoader) -> None:
        """--class selects and constructs the server subclass."""
        result = loader.load(
            _BaseDB,
            argv=["--class", f"{__name__}._ServerDB", "--host", "db.example.com", "--port", "5432"],
            env={},
            config_flag="",
        )
        assert isinstance(result, _ServerDB)
        assert result.host == "db.example.com"
        assert result.port == 5432

    def test_no_class_tag_raises(self, loader: ConfargLoader) -> None:
        """A base class with subclasses but no --class raises TypeCoercionError."""
        with pytest.raises(TypeCoercionError, match="no 'class' key was provided"):
            loader.load(_BaseDB, argv=["--dbpath", "/var/db/app.sqlite"], env={}, config_flag="")

    def test_config_file_class_tag_keeps_cli_subclass_field(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A --config file's class tag still lets a subclass field typed on the CLI through."""
        cfg = tmp_yaml(f"class: {__name__}._SQLiteDB\n")
        result = loader.load(_BaseDB, argv=["--config", str(cfg), "--dbpath", "/var/db/app.sqlite"], env={})
        assert result == _SQLiteDB(dbpath="/var/db/app.sqlite")

    def test_nested_config_file_class_tag_keeps_cli_subclass_field(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """The same holds for a tag a --config file sets on a nested field."""
        cfg = tmp_yaml(f"db:\n  class: {__name__}._SQLiteDB\n")
        result = loader.load(_NestedDB, argv=["--config", str(cfg), "--db.dbpath", "/var/db/app.sqlite"], env={})
        assert result == _NestedDB(db=_SQLiteDB(dbpath="/var/db/app.sqlite"))

    def test_unimportable_class_tag_reaches_merged_dict(self, loader: ConfargLoader) -> None:
        """A --class tag naming no importable class still reaches the merged dict.

        Every front-end stores the raw string and lets ``build()`` raise the import error
        naming the path (BUG-45).
        """
        merged = loader.merge(_BaseDB, argv=["--class", "no.such.module.Class"], env={}, config_flag="")
        assert merged == {"class": "no.such.module.Class"}

    def test_unimportable_field_class_tag_reaches_merged_dict(self, loader: ConfargLoader) -> None:
        """A nested path keeps its tag, not silence, when the named class does not import.

        Losing the tag at the field level would skip the recursion into the subclass fields
        too, so the whole ``db`` key would vanish.
        """
        merged = loader.merge(_NestedDB, argv=["--db.class", "no.such.module.Class"], env={}, config_flag="")
        assert merged == {"db": {"class": "no.such.module.Class"}}

    def test_valid_tag_refuses_other_subclass_flags(self, loader: ConfargLoader) -> None:
        """A valid tag types the flags below it by the subclass it names, so a sibling's flag is refused.

        The flag is an error at parse in every front-end, as a typo below a struct is: the
        tag names the class that builds the node (BUG-69).
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(
                _BaseDB,
                argv=["--class", f"{__name__}._SQLiteDB", "--host", "db.example.com", "--port", "5432"],
                env={},
                config_flag="",
            )

    def test_valid_tag_other_subclass_flag_refused_by_build(self, loader: ConfargLoader) -> None:
        """A mistyped ``--<field>`` under a valid tag is an error, not a silent ignore.

        The loud case of BUG-69: the wrong-subclass flag is refused naming it, in every
        front-end alike.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(
                _BaseDB,
                argv=["--class", f"{__name__}._SQLiteDB", "--host", "db.example.com"],
                env={},
                config_flag="",
            )

    def test_unimportable_tag_keeps_sibling_flags(self, loader: ConfargLoader) -> None:
        """A tag whose import fails leaves the sibling flags in the dict ``merge()`` returns.

        The quiet case of BUG-69: the named subclass cannot be descended into, but the
        other subclasses' flags still reach the merged dict next to the raw tag, as in
        vanilla.
        """
        merged = loader.merge(
            _BaseDB,
            argv=["--class", "no.such.module.Class", "--dbpath", "/var/db/app.sqlite"],
            env={},
            config_flag="",
        )
        assert merged == {"class": "no.such.module.Class", "dbpath": "/var/db/app.sqlite"}

    def test_nested_valid_tag_refuses_other_subclass_flags(self, loader: ConfargLoader) -> None:
        """The nested inheritance path refuses a sibling subclass's flag too, never dropping it (BUG-69)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(
                _NestedDB,
                argv=["--db.class", f"{__name__}._SQLiteDB", "--db.host", "db.example.com"],
                env={},
                config_flag="",
            )

    def test_no_tag_keeps_subclass_flags_in_merged_dict(self, loader: ConfargLoader) -> None:
        """Without a tag anywhere, a subclass's flag still reaches the merged dict.

        Vanilla coerces the flag by the subclass's own field type and leaves ``build()``
        to raise the missing-discriminator complaint, and the adapters agree (BUG-83).
        """
        merged = loader.merge(_BaseDB, argv=["--host", "db.example.com", "--port", "5432"], env={}, config_flag="")
        assert merged == {"host": "db.example.com", "port": 5432}

    def test_no_tag_nested_keeps_subclass_flags(self, loader: ConfargLoader) -> None:
        """The nested inheritance path keeps a subclass's flag without a tag too (BUG-83)."""
        merged = loader.merge(_NestedDB, argv=["--db.host", "db.example.com"], env={}, config_flag="")
        assert merged == {"db": {"host": "db.example.com"}}


# ---------------------------------------------------------------------------
# A tag on a subclass-less struct path
# ---------------------------------------------------------------------------


@dataclass
class _TaglessRoot:
    """Struct root with no subclasses, so the static walk registers no tag flag."""

    a: int = 0


@dataclass
class _TaglessNested:
    """Struct whose field is a subclass-less struct (the nested flavor of BUG-92)."""

    inner: _TaglessRoot = dataclasses.field(default_factory=_TaglessRoot)


@dataclass
class _TaglessOptional:
    """Struct whose field is an optional subclass-less struct (BUG-92)."""

    inner: _TaglessRoot | None = None


class TestSubclasslessStructTagContract:
    """A tag on a subclass-less struct path reaches ``build()`` on every front-end."""

    def test_root_tag_named_complaint_on_every_frontend(self, loader: ConfargLoader) -> None:
        """A --class tag on a subclass-less struct root raises build()'s complaint (BUG-92).

        Vanilla's tag rule answers the tag segment whatever the target, so the tag
        reaches ``build()``, which raises the subclass complaint naming the class; the
        adapters register the tag flag on a subclass-less struct root too.
        """
        with pytest.raises(TypeCoercionError, match="is not a subclass of"):
            loader.load(_TaglessRoot, argv=["--class", "decimal.Decimal"], env={}, config_flag="")

    def test_prefixed_root_tag_named_complaint(self, loader: ConfargLoader) -> None:
        """The ticket's own shape: ``--<prefix>.class`` under a ``cli_prefix`` (BUG-92)."""
        with pytest.raises(TypeCoercionError, match="is not a subclass of"):
            loader.load(_TaglessRoot, argv=["--v.class", "decimal.Decimal"], env={}, cli_prefix="v", config_flag="")

    def test_root_tag_merges_like_vanilla(self, loader: ConfargLoader) -> None:
        """The tag reaches the merged dict as a raw string, in either spelling (BUG-92)."""
        merged = loader.merge(_TaglessRoot, argv=["--class", "decimal.Decimal"], env={}, config_flag="")
        assert merged == {"class": "decimal.Decimal"}
        merged_eq = loader.merge(_TaglessRoot, argv=["--class=decimal.Decimal"], env={}, config_flag="")
        assert merged_eq == {"class": "decimal.Decimal"}

    def test_nested_struct_tag_named_complaint(self, loader: ConfargLoader) -> None:
        """A ``--inner.class`` tag on a nested subclass-less struct behaves the same (BUG-92)."""
        with pytest.raises(TypeCoercionError, match="is not a subclass of"):
            loader.load(_TaglessNested, argv=["--inner.class", "decimal.Decimal"], env={}, config_flag="")

    def test_nested_struct_tag_merges_like_vanilla(self, loader: ConfargLoader) -> None:
        """The nested tag merges at its own path, as vanilla's does (BUG-92)."""
        merged = loader.merge(_TaglessNested, argv=["--inner.class", "decimal.Decimal"], env={}, config_flag="")
        assert merged == {"inner": {"class": "decimal.Decimal"}}

    def test_optional_struct_tag_named_complaint(self, loader: ConfargLoader) -> None:
        """An ``Optional[<subclass-less struct>]`` field takes the tag too (BUG-92).

        The tag names no subclass of the one variant, so the complaint is the one vanilla
        raises at build(), on every front-end.
        """
        with pytest.raises(TypeCoercionError, match=re.escape("Class 'decimal.Decimal' at 'inner' is not a subclass")):
            loader.load(_TaglessOptional, argv=["--inner.class", "decimal.Decimal"], env={}, config_flag="")

    def test_tag_registers_only_when_typed(self, populating_loader: ConfargLoader) -> None:
        """The tag flag registers when typed; an empty argv keeps it off --help (BUG-92).

        The registration is argv-scanned, like the tagged-leaf flags: a subclass-less
        struct's ordinary spelling is its own fields, and a tag flag per struct path
        would clutter ``--help`` for a hatch that names no subclass the walk can see.
        """
        typed = populating_loader.registered_flags(_TaglessRoot, argv=["--class", "decimal.Decimal"], config_flag="")
        assert typed is not None
        assert "class" in typed
        quiet = populating_loader.registered_flags(_TaglessRoot, config_flag="")
        assert quiet is not None
        assert "class" not in quiet


class _TagPt(NamedTuple):
    """Namedtuple with defaults, so a positional run promotes to its field names."""

    x: int = 0
    y: int = 0


class _TagColor(Enum):
    """Enum leaf a tag can be typed against."""

    RED = 1


@dataclass
class _TagAnywhere:
    """One field per non-struct kind the walk answers a tag at by its fallback (BUG-106)."""

    leaf: int = 0
    opt: int | None = None
    pt: _TagPt = dataclasses_field(default_factory=_TagPt)
    lit: Literal["a", "b"] = "a"
    color: _TagColor = _TagColor.RED
    either: str | int = 0


class TestTagAtAnyPathContract:
    """A tag the walk reaches by its fallback merges as vanilla's scan writes it, at any path.

    Vanilla's class key rule answers the tag segment whatever the parent, so the
    tag reaches the merged dict and ``build()`` judges it. The adapters write it through
    the same argv-order replay as a collection patch, so the latest writer at the path
    is argv's to answer here too (BUG-106).
    """

    @pytest.mark.parametrize("name", ["leaf", "opt", "pt", "lit", "color", "either"])
    def test_tag_merges_like_vanilla(self, loader: ConfargLoader, name: str) -> None:
        """``--<field>.class`` merges as ``{<field>: {'class': ...}}`` on every front-end."""
        merged = loader.merge(_TagAnywhere, argv=[f"--{name}.class", "decimal.Decimal"], env={}, config_flag="")
        assert merged == {name: {"class": "decimal.Decimal"}}

    def test_tag_after_plain_flag_wins(self, loader: ConfargLoader) -> None:
        """The tag typed after the plain flag replaces its value, as vanilla's second write does."""
        merged = loader.merge(_TagAnywhere, argv=["--leaf", "5", "--leaf.class", "X"], env={}, config_flag="")
        assert merged == {"leaf": {"class": "X"}}

    def test_plain_flag_after_tag_wins(self, loader: ConfargLoader) -> None:
        """The plain flag typed after the tag replaces it, as vanilla's second write does."""
        merged = loader.merge(_TagAnywhere, argv=["--leaf.class", "X", "--leaf", "5"], env={}, config_flag="")
        assert merged == {"leaf": 5}

    def test_tag_joins_namedtuple_sub_flags(self, loader: ConfargLoader) -> None:
        """A tag beside a namedtuple's field flag lands in the same dict."""
        merged = loader.merge(_TagAnywhere, argv=["--pt.x", "1", "--pt.class", "X"], env={}, config_flag="")
        assert merged == {"pt": {"x": 1, "class": "X"}}

    def test_tag_after_namedtuple_positional_run(self, loader: ConfargLoader) -> None:
        """A tag after the arity flag joins the positions' ``__base__`` base, as vanilla's does."""
        merged = loader.merge(_TagAnywhere, argv=["--pt", "1", "2", "--pt.class", "X"], env={}, config_flag="")
        assert merged == {"pt": {ListOp.BASE: [1, 2], "class": "X"}}

    def test_namedtuple_positional_run_after_tag(self, loader: ConfargLoader) -> None:
        """The arity flag typed after the tag replaces it."""
        merged = loader.merge(_TagAnywhere, argv=["--pt.class", "X", "--pt", "1", "2"], env={}, config_flag="")
        assert merged == {"pt": [1, 2]}

    def test_leaf_tag_named_complaint(self, loader: ConfargLoader) -> None:
        """``build()`` raises its own complaint on every front-end, not a parse-time rejection."""
        with pytest.raises(TypeCoercionError, match="Cannot coerce dict"):
            loader.load(_TagAnywhere, argv=["--leaf.class", "decimal.Decimal"], env={}, config_flag="")

    def test_tag_registers_only_when_typed(self, populating_loader: ConfargLoader) -> None:
        """The tag flag registers when typed and stays off --help otherwise."""
        typed = populating_loader.registered_flags(_TagAnywhere, argv=["--leaf.class", "X"], config_flag="")
        assert typed is not None
        assert "leaf.class" in typed
        quiet = populating_loader.registered_flags(_TagAnywhere, config_flag="")
        assert quiet is not None
        assert "leaf.class" not in quiet


# ---------------------------------------------------------------------------
# Struct field whose type is a union (tag dispatch on a non-root union field)
# ---------------------------------------------------------------------------


@dataclass
class _FieldSqlite:
    """Struct-union variant for field-level tag tests."""

    dbpath: str = ""


@dataclass
class _FieldServer:
    """Struct-union variant for field-level tag tests."""

    host: str = ""
    port: int = 0


@dataclass
class _FieldTagged:
    """Struct whose field is a union of structs (tag dispatch below the root)."""

    u: _FieldSqlite | _FieldServer | None = None


@dataclass
class _RefusingTagged:
    """Struct whose union field's variant is an unregistered all-default class refusing {}."""

    u: UUID | int = 0


class _RefusingBase:
    """A struct whose subclass a tag names; it builds from no keys."""

    def __init__(self, a: int = 0) -> None:
        self.a = a


class _RefusingSub(_RefusingBase):
    """An all-default subclass whose constructor still refuses an empty call."""

    def __init__(self, a: int | None = None) -> None:
        if a is None:
            msg = "_RefusingSub needs a"
            raise TypeError(msg)
        super().__init__(a)

    def __call__(self) -> int:
        return self.a

    def get(self) -> int:
        return self.a


@dataclass
class _RefusingSubTagged:
    """A struct field and an optional one, each naming the refusing subclass by its tag (BUG-215)."""

    opt: _RefusingBase | None = None
    plain: _RefusingBase = dataclasses_field(default_factory=_RefusingBase)


@dataclass
class _RefusingCallable:
    """A callable field whose ``class:`` or ``classfn:`` names the refusing class (BUG-215)."""

    fn: Callable[[], int] | None = None


class _GreeterProto(Protocol):
    """A Protocol, which no key can make buildable (BUG-296)."""

    def greet(self) -> str: ...


class _LoudProto(_GreeterProto, Protocol):
    """A sub-Protocol, refused as its parent is (BUG-296)."""

    def shout(self) -> str: ...


@dataclass
class _ProtocolOpeners:
    """An ``Any`` field and a Callable field, each reached by an opener naming a Protocol (BUG-296)."""

    x: Any = None
    fn: Callable[[], str] | None = None


@runtime_checkable
class _CheckableGreeterProto(Protocol):
    """A runtime-checkable Protocol, which ``issubclass`` takes as its own implementer (BUG-296)."""

    def greet(self) -> str: ...


@dataclass
class _ProtocolTagged:
    """A field whose tag may name its own Protocol class (BUG-296)."""

    g: _CheckableGreeterProto | None = None


class TestUnionFieldTagContract:
    """A struct field whose type is a union dispatches on its tag identically everywhere."""

    def test_tag_refuses_other_variants_flags(self, loader: ConfargLoader) -> None:
        """A tag on a union field types its flags by the variant it names, refusing the others' (BUG-69).

        The other variants' flags are refused at parse in every front-end.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(
                _FieldTagged,
                argv=["--u.class", f"{__name__}._FieldSqlite", "--u.host", "db.example.com", "--u.port", "5432"],
                env={},
                config_flag="",
            )

    def test_tag_other_variants_flag_refused_by_build(self, loader: ConfargLoader) -> None:
        """A wrong-variant flag on a union field is an error, not a silent ignore (BUG-69)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(
                _FieldTagged,
                argv=["--u.class", f"{__name__}._FieldSqlite", "--u.host", "db.example.com"],
                env={},
                config_flag="",
            )

    def test_unimportable_tag_keeps_other_variants_flags(self, loader: ConfargLoader) -> None:
        """An unimportable tag on a union field keeps the variants' flags next to it (BUG-69)."""
        merged = loader.merge(
            _FieldTagged,
            argv=["--u.class", "no.such.module.Class", "--u.dbpath", "/var/db/app.sqlite"],
            env={},
            config_flag="",
        )
        assert merged == {"u": {"class": "no.such.module.Class", "dbpath": "/var/db/app.sqlite"}}

    def test_tag_alone_on_a_refusing_variant_is_a_coercion(self, loader: ConfargLoader) -> None:
        """A tag naming an all-default class that refuses {} is a coercion naming it (BUG-213).

        The tag is supplied data, so the field is not missing: ``build()`` refuses with a
        ``TypeCoercionError`` quoting Python's own text, on every front-end.
        """
        with pytest.raises(TypeCoercionError, match="with no arguments"):
            loader.load(_RefusingTagged, argv=["--u.class", "uuid.UUID"], env={}, config_flag="")
        cfg = loader.load(
            _RefusingTagged,
            argv=["--u.class", "uuid.UUID", "--u.hex", _UUID_TEXT],
            env={},
            config_flag="",
        )
        assert cfg.u == UUID(_UUID_TEXT)

    @pytest.mark.parametrize("field", ["opt", "plain"])
    def test_tag_alone_on_a_refusing_subclass_is_a_coercion(self, loader: ConfargLoader, field: str) -> None:
        """A tag naming a subclass that refuses {} is a coercion naming it, below a struct field too (BUG-215).

        A struct field, optional or not, dispatches its tag by class path, not as a union of
        variants; the refusal must still read as BUG-213's, never as Python's bare TypeError.
        """
        with pytest.raises(TypeCoercionError, match="cannot be built with no arguments: _RefusingSub needs a"):
            loader.load(_RefusingSubTagged, argv=[f"--{field}.class", f"{__name__}._RefusingSub"], env={})
        cfg = loader.load(
            _RefusingSubTagged,
            argv=[f"--{field}.class", f"{__name__}._RefusingSub", f"--{field}.a", "4"],
            env={},
        )
        assert getattr(cfg, field).a == 4

    @pytest.mark.parametrize(
        ("opener", "path"),
        [("class", "_RefusingSub"), ("classfn", "_RefusingSub.get")],
    )
    def test_opener_alone_on_a_refusing_class_is_a_coercion(
        self,
        loader: ConfargLoader,
        opener: str,
        path: str,
    ) -> None:
        """A ``class:`` or ``classfn:`` with no argument, naming a class refusing {}, is a coercion (BUG-215)."""
        with pytest.raises(TypeCoercionError, match="cannot be built with no arguments: _RefusingSub needs a"):
            loader.load(_RefusingCallable, argv=[f"--fn.{opener}", f"{__name__}.{path}"], env={})
        cfg = loader.load(_RefusingCallable, argv=[f"--fn.{opener}", f"{__name__}.{path}", "--fn.a", "4"], env={})
        assert cfg.fn is not None
        assert cfg.fn() == 4


class TestAnOpenerNamingAProtocolContract:
    """An opener naming a Protocol class is refused as one, before anything is called (BUG-296).

    No key makes a Protocol buildable, so the refusal asks for an implementer rather than for
    fields.
    """

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--x.class", f"{__name__}._GreeterProto"], id="any-class"),
            pytest.param(["--x.class", f"{__name__}._LoudProto"], id="any-class-sub-protocol"),
            pytest.param(["--fn.class", f"{__name__}._GreeterProto"], id="callable-class"),
            pytest.param(["--fn.classfn", f"{__name__}._GreeterProto.greet"], id="callable-classfn"),
        ],
    )
    def test_argv(self, loader: ConfargLoader, argv: list[str]) -> None:
        """Naming it alone on argv is refused as a Protocol, asking for an implementer."""
        with pytest.raises(TypeCoercionError, match=r"is a Protocol, so it cannot be built: name a class that"):
            loader.load(_ProtocolOpeners, argv=argv, env={})

    def test_a_field_beside_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A key beside the opener changes nothing: the class is refused, not its keys."""
        path = tmp_yaml(f"x:\n  class: {__name__}._GreeterProto\n  name: n\n")
        with pytest.raises(TypeCoercionError, match=r"is a Protocol, so it cannot be built") as excinfo:
            loader.load(_ProtocolOpeners, files=[path], argv=[], env={})
        assert "args" not in str(excinfo.value)

    def test_a_tag(self, loader: ConfargLoader) -> None:
        """A tag naming the Protocol a runtime-checkable field holds is refused the same way, not called."""
        argv = ["--g.class", f"{__name__}._CheckableGreeterProto"]
        with pytest.raises(TypeCoercionError, match=r"is a Protocol, so it cannot be built: name a class that"):
            loader.load(_ProtocolTagged, argv=argv, env={})


# ---------------------------------------------------------------------------
# A flag owned by several variants: vanilla coerces it once, by the common type
# when every owner agrees and by str when they disagree (BUG-84)
# ---------------------------------------------------------------------------


@dataclass
class _OwnerInt:
    """Union variant owning ``a`` as ``int``."""

    a: int = 1


@dataclass
class _OwnerFloat:
    """Union variant owning ``a`` as ``float``, and ``only`` alone."""

    a: float = 2.0
    only: int = 0


@dataclass
class _OwnersDisagree:
    """Union field whose variants own ``a`` with disagreeing types."""

    u: _OwnerInt | _OwnerFloat | None = None


@dataclass
class _OwnerInt2:
    """Union variant owning ``a`` as ``int``, like ``_OwnerInt``."""

    a: int = 1


@dataclass
class _OwnersAgree:
    """Union field whose variants own ``a`` with the same type."""

    u: _OwnerInt | _OwnerInt2 | None = None


@dataclass
class _InnerInt:
    """Nested struct owning ``b`` as ``int``."""

    b: int = 0


@dataclass
class _InnerFloat:
    """Nested struct owning ``b`` as ``float``."""

    b: float = 0.0


@dataclass
class _NestedOwnerInt:
    """Union variant owning ``a`` as a struct with ``b: int``."""

    a: _InnerInt | None = None


@dataclass
class _NestedOwnerFloat:
    """Union variant owning ``a`` as a struct with ``b: float``."""

    a: _InnerFloat | None = None


@dataclass
class _NestedOwnersDisagree:
    """Union field whose variants own ``a`` as disagreeing structs."""

    u: _NestedOwnerInt | _NestedOwnerFloat | None = None


@dataclass
class _NestedOwnerInt2:
    """Union variant owning ``a`` as the same struct ``_NestedOwnerInt`` has."""

    a: _InnerInt | None = None


@dataclass
class _NestedOwnersAgree:
    """Union field whose variants own ``a`` as the same struct type."""

    u: _NestedOwnerInt | _NestedOwnerInt2 | None = None


@dataclass
class _StructOwner:
    """Union variant owning ``a`` as a struct whose ``b`` is an ``int``."""

    a: _InnerInt | None = None


@dataclass
class _ScalarOwner:
    """Union variant owning ``a`` as a scalar ``int``."""

    a: int = 0


@dataclass
class _StructScalarDisagree:
    """Union field whose variants own ``a`` as a struct and as a scalar (BUG-85)."""

    u: _StructOwner | _ScalarOwner | None = None


@dataclass
class _ExtraBase:
    """Base class whose subclasses own ``extra`` with disagreeing types."""

    name: str = ""


@dataclass
class _ExtraInt(_ExtraBase):
    """Subclass owning the subclass-only field ``extra`` as ``int``."""

    extra: int = 0


@dataclass
class _ExtraFloat(_ExtraBase):
    """Subclass owning the subclass-only field ``extra`` as ``float``."""

    extra: float = 0.0


@dataclass
class _ExtraHolder:
    """Holder field typed as the base of the disagreeing subclasses."""

    x: _ExtraBase | None = None


_OwnersRoot: Any = _OwnerInt | _OwnerFloat


class TestVariantOwnerConflictContract:
    """A flag several variants own is coerced once, identically in every integration."""

    def test_disagreeing_owners_raw_without_tag(self, loader: ConfargLoader) -> None:
        """Vanilla returns the raw token when the variants disagree about a field's type.

        The merged dict holds the token ``build()`` resolves, not one variant's coercion such as
        ``7.0`` here, on every front-end (BUG-84).
        """
        merged = loader.merge(_OwnersDisagree, argv=["--u.a", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": "7"}}

    def test_disagreeing_owners_coerced_by_the_tagged_variant(self, loader: ConfargLoader) -> None:
        """A tag names the variant that builds the field, so its type coerces the flag in every front-end.

        All five front-ends read the tag and coerce by the named variant (BUG-84).
        """
        merged = loader.merge(
            _OwnersDisagree,
            argv=["--u.class", f"{__name__}._OwnerInt", "--u.a", "7"],
            env={},
            config_flag="",
        )
        assert merged == {"u": {"class": f"{__name__}._OwnerInt", "a": 7}}

    def test_disagreeing_owners_build_defers_to_tagged_variant(self, loader: ConfargLoader) -> None:
        """The raw token still builds: ``build()`` coerces it by the variant the tag names."""
        result = loader.load(
            _OwnersDisagree,
            argv=["--u.class", f"{__name__}._OwnerFloat", "--u.a", "7"],
            env={},
            config_flag="",
        )
        assert result == _OwnersDisagree(u=_OwnerFloat(a=7.0))

    def test_single_owner_keeps_own_coercion(self, loader: ConfargLoader) -> None:
        """A flag only one variant owns keeps that variant's coercion.

        The conflict rule applies only where several owners disagree about the type.
        """
        merged = loader.merge(_OwnersDisagree, argv=["--u.only", "5"], env={}, config_flag="")
        assert merged == {"u": {"only": 5}}

    def test_agreeing_owners_keep_common_coercion(self, loader: ConfargLoader) -> None:
        """Owners that agree on the type are coerced by it, on every front-end."""
        merged = loader.merge(_OwnersAgree, argv=["--u.a", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": 7}}

    def test_disagreeing_struct_owners_whole_value_raw(self, loader: ConfargLoader) -> None:
        """A whole-value token at a disagreeing struct flag stays the raw token.

        Vanilla resolves the flag to ``str``, so it decodes no object at all; the
        adapters' per-variant walks decoded the blob instead (BUG-84).
        """
        merged = loader.merge(_NestedOwnersDisagree, argv=["--u.a", '{"b": 7}'], env={}, config_flag="")
        assert merged == {"u": {"a": '{"b": 7}'}}

    def test_disagreeing_struct_owners_subflag_raw(self, loader: ConfargLoader) -> None:
        """A sub-flag two disagreeing structs own resolves to ``str`` as well."""
        merged = loader.merge(_NestedOwnersDisagree, argv=["--u.a.b", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": {"b": "7"}}}

    def test_disagreeing_owner_raw_after_its_subflag_wins(self, loader: ConfargLoader) -> None:
        """A disagreeing-owner flag typed after its own sub-flag keeps the raw token (BUG-85).

        The later ``--u.a`` overwrites the ``--u.a.b`` before it on every front-end:
        the store is ``str`` here (a struct versus a scalar own ``a``), while
        its sub-flag stays a single owner's and is walked.
        """
        merged = loader.merge(_StructScalarDisagree, argv=["--u.a.b", "7", "--u.a", "9"], env={}, config_flag="")
        assert merged == {"u": {"a": "9"}}

    def test_disagreeing_owner_raw_before_its_subflag_is_walked(self, loader: ConfargLoader) -> None:
        """A disagreeing-owner flag typed first is descended into by its sub-flag (BUG-85).

        The walk's write lands on top of the raw store, as vanilla's later write does.
        """
        merged = loader.merge(_StructScalarDisagree, argv=["--u.a", "9", "--u.a.b", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": {"b": 7}}}

    def test_disagreeing_struct_owners_nested_stores_in_argv_order(self, loader: ConfargLoader) -> None:
        """Two disagreeing paths, one below the other, are stored in argv order (BUG-85).

        ``a`` and ``a.b`` disagree between the variants here, so both are raw
        stores, and the later one in argv covers the earlier.
        """
        merged = loader.merge(_NestedOwnersDisagree, argv=["--u.a.b", "7", "--u.a", "9"], env={}, config_flag="")
        assert merged == {"u": {"a": "9"}}

    def test_disagreeing_struct_owners_nested_stores_reversed(self, loader: ConfargLoader) -> None:
        """The reverse argv order keeps the deeper store, the guard of the one above.

        Vanilla writes the deeper flag last, so it replaces the raw token the
        shallower one left.
        """
        merged = loader.merge(_NestedOwnersDisagree, argv=["--u.a", "9", "--u.a.b", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": {"b": "7"}}}

    def test_disagreeing_struct_owners_nested_store_after_blob_raw(self, loader: ConfargLoader) -> None:
        """A raw whole-value token typed after its own sub-flag takes the path too (BUG-85)."""
        merged = loader.merge(
            _NestedOwnersDisagree,
            argv=["--u.a.b", "7", "--u.a", '{"b": 9}'],
            env={},
            config_flag="",
        )
        assert merged == {"u": {"a": '{"b": 9}'}}

    def test_agreeing_struct_owners_subflag_kept(self, loader: ConfargLoader) -> None:
        """A sub-flag the structs agree on keeps the common coercion, at depth too."""
        merged = loader.merge(_NestedOwnersAgree, argv=["--u.a.b", "7"], env={}, config_flag="")
        assert merged == {"u": {"a": {"b": 7}}}

    def test_disagreeing_subclasses_raw_without_tag(self, loader: ConfargLoader) -> None:
        """Subclasses disagreeing about a subclass-only field hit the same rule.

        Vanilla's ``_subclass_field_type`` answers ``str`` when the subclasses
        disagree; the adapters' subclass walks each coerced by their own field,
        the last one standing (BUG-84).
        """
        merged = loader.merge(_ExtraHolder, argv=["--x.extra", "7"], env={}, config_flag="")
        assert merged == {"x": {"extra": "7"}}

    def test_disagreeing_subclasses_coerced_by_the_tagged_subclass(self, loader: ConfargLoader) -> None:
        """A tag on the base names the subclass whose type coerces the flag the subclasses disagree on."""
        merged = loader.merge(
            _ExtraHolder,
            argv=["--x.class", f"{__name__}._ExtraInt", "--x.extra", "7"],
            env={},
            config_flag="",
        )
        assert merged == {"x": {"class": f"{__name__}._ExtraInt", "extra": 7}}

    def test_disagreeing_owners_raw_at_union_root(self, loader: ConfargLoader) -> None:
        """A union root's variants own the flag together, the same rule included."""
        merged = loader.merge(_OwnersRoot, argv=["--a", "7"], env={}, config_flag="")
        assert merged == {"a": "7"}

    def test_disagreeing_owners_build_at_union_root(self, loader: ConfargLoader) -> None:
        """The union root's raw token still builds, coerced by the variant the tag names."""
        result = loader.load(
            _OwnersRoot,
            argv=["--class", f"{__name__}._OwnerInt", "--a", "7"],
            env={},
            config_flag="",
        )
        assert result == _OwnerInt(a=7)


# ---------------------------------------------------------------------------
# A subclass's override of a base-declared field: vanilla answers the flag by
# the base's own annotation, never the subclasses' (BUG-86)
# ---------------------------------------------------------------------------


@dataclass
class _OverInner:
    """Struct the base declares for ``n``: owns ``v`` as ``int``."""

    v: int = 0


@dataclass
class _OverInnerWide:
    """Struct a subclass overrides ``n`` with: ``v`` as ``float``, plus ``w``."""

    v: float = 0.0
    w: int = 0


@dataclass
class _OverBase:
    """Base class declaring ``a`` as ``int`` and ``n`` as ``_OverInner``."""

    a: int = 1
    n: _OverInner = dataclasses_field(default_factory=_OverInner)


@dataclass
class _OverSame(_OverBase):
    """Subclass inheriting the base's fields unchanged."""


@dataclass
class _OverOverride(_OverBase):
    """Subclass overriding both base-declared fields with other types."""

    a: float = 2.0  # ty: ignore[invalid-attribute-override]  # the override under test
    n: _OverInnerWide = dataclasses_field(default_factory=_OverInnerWide)  # ty: ignore[invalid-attribute-override]  # the override under test


@dataclass
class _OverHolder:
    """Holder of the base whose subclass overrides its fields."""

    x: _OverBase = dataclasses_field(default_factory=_OverBase)


class TestSubclassOverrideContract:
    """A base-declared field is answered by the base's annotation in every front-end."""

    def test_overridden_field_coerced_by_base(self, loader: ConfargLoader) -> None:
        """The base's ``int`` coerces the flag, not the last subclass walk's ``float`` (BUG-86)."""
        merged = loader.merge(_OverHolder, argv=["--x.a", "7"], env={}, config_flag="")
        assert merged == {"x": {"a": 7}}
        assert type(merged["x"]["a"]) is int

    def test_overridden_field_coerced_by_the_tagged_subclass(self, loader: ConfargLoader) -> None:
        """A tag naming the overriding subclass names the class that builds the field: its ``float`` coerces it.

        Without a tag the base answers (BUG-86); with one, the base's ``int`` would build a
        value the subclass's ``float`` field refuses, as a file's ``7`` is refused.
        """
        tag = f"{__name__}._OverOverride"
        merged = loader.merge(_OverHolder, argv=["--x.class", tag, "--x.a", "7"], env={}, config_flag="")
        assert merged == {"x": {"class": tag, "a": 7.0}}
        assert type(merged["x"]["a"]) is float
        assert loader.load(_OverHolder, argv=["--x.class", tag, "--x.a", "7"], env={}, config_flag="").x.a == 7.0

    def test_overridden_struct_subflag_coerced_by_base(self, loader: ConfargLoader) -> None:
        """A sub-flag under an overridden struct field is resolved through the base's struct."""
        merged = loader.merge(_OverHolder, argv=["--x.n.v", "3"], env={}, config_flag="")
        assert merged == {"x": {"n": {"v": 3}}}
        assert type(merged["x"]["n"]["v"]) is int

    def test_overriding_struct_only_subflag_refused(self, loader: ConfargLoader) -> None:
        """A sub-flag only the override's struct owns names nothing the base's walk reaches."""
        # Vanilla raises UnknownArgumentError; adapters raise SystemExit or their equivalent.
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_OverHolder, argv=["--x.n.w", "3"], env={}, config_flag="")


# ---------------------------------------------------------------------------
# Root-level union target (target IS a union, not a struct containing one)
# ---------------------------------------------------------------------------


class TestUnionRootContract:
    """Union-of-structs root targets work identically in every integration."""

    def test_union_root_flags_built(self) -> None:
        """build_static_flags generates --class and all variant fields for a union root."""
        flags = build_static_flags(_RootDBConfig, config_flag="")
        names = {f.name for f in flags}
        assert {"class", "dbpath", "host", "port", "name"} <= names

    def test_union_root_flags_registered(self, populating_loader: ConfargLoader) -> None:
        """populate_* registers --class and all variant fields for a union root."""
        flags = populating_loader.registered_flags(_RootDBConfig, config_flag="")
        assert flags is not None
        assert {"class", "dbpath", "host", "port", "name"} <= flags

    def test_union_root_round_trip_sqlite(self, loader: ConfargLoader) -> None:
        """--dbpath alone selects the SQLite variant without needing --class."""
        result = loader.load(_RootDBConfig, argv=["--dbpath", "/tmp/x.db"], env={}, config_flag="")
        assert isinstance(result, _RootSQLite)
        assert result.dbpath == "/tmp/x.db"

    def test_union_root_round_trip_db_server(self, loader: ConfargLoader) -> None:
        """DB server fields alone select the server variant without needing --class."""
        result = loader.load(
            _RootDBConfig,
            argv=["--host", "db.example.com", "--port", "5432", "--name", "mydb"],
            env={},
            config_flag="",
        )
        assert isinstance(result, _RootDBServer)
        assert result.host == "db.example.com"
        assert result.port == 5432
        assert result.name == "mydb"

    def test_union_root_explicit_class_tag(self, loader: ConfargLoader) -> None:
        """--class overrides structural disambiguation for the union root."""
        result = loader.load(
            _RootDBConfig,
            argv=["--class", f"{__name__}._RootSQLite", "--dbpath", "/tmp/x.db"],
            env={},
            config_flag="",
        )
        assert isinstance(result, _RootSQLite)
        assert result.dbpath == "/tmp/x.db"

    def test_union_root_literal_discriminator_choices_merged(self) -> None:
        """A Literal discriminator shared across variants accepts every variant's value.

        Each variant contributes a ``type`` FlagSpec with its own single-member choices;
        these must be merged into one flag rather than first-wins-collapsed.
        """
        flags = build_static_flags(_RootTypedDBConfig, config_flag="")
        type_specs = [f for f in flags if f.name == "type"]
        assert len(type_specs) == 1
        assert set(type_specs[0].choices or []) == {"mariadb", "postgres"}

    def test_union_root_literal_discriminator_selects_variant(self, loader: ConfargLoader) -> None:
        """--type <value> selects the matching union variant regardless of order."""
        maria = loader.load(_RootTypedDBConfig, argv=["--type", "mariadb", "--host", "h"], env={}, config_flag="")
        assert isinstance(maria, _RootMariaDBTyped)
        postgres = loader.load(_RootTypedDBConfig, argv=["--type", "postgres", "--host", "h"], env={}, config_flag="")
        assert isinstance(postgres, _RootPostgreTyped)


# ---------------------------------------------------------------------------
# merge() — the raw-dict variant
# ---------------------------------------------------------------------------


@dataclass
class _CoercedLeaves:
    """Leaves whose value is an object no file holds (``Path``, ``Enum``)."""

    out: Path = Path("default.txt")
    color: Color = Color.RED


_UUID_TEXT = "12345678-1234-5678-1234-567812345678"
_NIL_UUID = UUID(int=0)


@dataclass
class _RegisteredLeaf:
    """A field whose type is a leaf only because ``register_leaf_type`` says so."""

    id: UUID = _NIL_UUID


@dataclass
class _OptionalRegisteredLeaf:
    """A registered leaf the field also lets be ``None``."""

    id: UUID | None = None


class TestMergeContract:
    """merge_* returns the raw merged dict, identically in every integration."""

    def test_returns_dict(self, loader: ConfargLoader) -> None:
        """Merge returns a dict, not a dataclass instance."""
        result = loader.merge(Simple, argv=["--host", "myhost", "--port", "9090"], env={})
        assert isinstance(result, dict)

    def test_cli_values_in_dict(self, loader: ConfargLoader) -> None:
        """CLI-provided values appear in the returned dict, eagerly coerced.

        Every integration coerces typed leaf values at merge time, so the raw
        dict carries ``port`` as the int ``9090`` regardless of which backend
        produced it (vanilla and adapters agree byte-for-byte).
        """
        result = loader.merge(Simple, argv=["--host", "myhost", "--port", "9090"], env={})
        assert result["host"] == "myhost"
        assert result["port"] == 9090

    def test_expressions_preserved(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Expression strings from config files are kept intact (not resolved)."""
        cfg = tmp_yaml("host: myhost\nport: '${host}'\n")
        result = loader.merge(Simple, argv=["--config", str(cfg)], env={})
        assert result["port"] == "${host}"

    def test_round_trip_equivalence(self, loader: ConfargLoader) -> None:
        """build(target, merge(...)) equals load(...) for the same inputs."""
        argv = ["--host", "myhost", "--port", "9090"]
        raw = loader.merge(Simple, argv=argv, env={})
        assert confarg.build(Simple, raw) == loader.load(Simple, argv=argv, env={})

    def test_dump_file_from_raw_dict(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """dump_file accepts the raw dict returned by merge without raising."""
        out = tmp_path / "out.yaml"
        raw = loader.merge(Simple, argv=["--host", "myhost", "--port", "9090"], env={})
        confarg.dump_file(raw, out)
        assert out.exists()

    @pytest.mark.parametrize("suffix", [".yaml", ".json", ".toml"])
    def test_dump_file_from_raw_dict_with_coerced_leaves(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        suffix: str,
    ) -> None:
        """A merged dict holding a ``Path`` and an ``Enum`` leaf round-trips through every format.

        The tokens stay as written (BUG-246), so the dump reads back as the very dict
        that was merged, whichever front-end merged it.
        """
        out = tmp_path / f"snap{suffix}"
        raw = loader.merge(_CoercedLeaves, argv=["--out", "sub/x.txt", "--color", "blue"], env={})
        confarg.dump_file(raw, out)

        reloaded = loader.merge(_CoercedLeaves, argv=[], env={}, files=[out])
        assert reloaded == raw == {"out": "sub/x.txt", "color": "blue"}
        assert confarg.build(_CoercedLeaves, raw) == confarg.build(_CoercedLeaves, reloaded)

    @pytest.mark.parametrize("suffix", [".yaml", ".json", ".toml"])
    def test_dump_file_with_a_registered_leaf_type(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        suffix: str,
        leaf_registry: None,
    ) -> None:
        """A type registered with ``register_leaf_type`` dumps as a scalar in every integration.

        Registration makes a type a leaf in both directions, so the merged
        ``UUID`` must leave as the string a config file would have carried —
        identically whichever front-end produced the dict.
        """
        out = tmp_path / f"snap{suffix}"
        raw = loader.merge(_RegisteredLeaf, argv=["--id", _UUID_TEXT], env={})
        assert raw == {"id": _UUID_TEXT}
        confarg.dump_file(raw, out)

        reloaded = loader.merge(_RegisteredLeaf, argv=[], env={}, files=[out])
        assert reloaded == {"id": _UUID_TEXT}
        assert confarg.build(_RegisteredLeaf, raw) == confarg.build(_RegisteredLeaf, reloaded)

    def test_dump_file_round_trip_via_instance(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Round-tripping through a built instance gives back the same config."""
        out = tmp_path / "out.yaml"
        raw = loader.merge(Simple, argv=["--host", "myhost", "--port", "9090"], env={})
        confarg.dump_file(confarg.build(Simple, raw), out)
        reloaded = confarg.load(Simple, argv=[], files=[out], env={})
        assert reloaded.host == "myhost"
        assert reloaded.port == 9090


# ---------------------------------------------------------------------------
# Collection patches — list index/append/delete and dict subkeys via CLI
# ---------------------------------------------------------------------------


@dataclass
class _PatchSqlite:
    """List-element struct for collection-patch tests."""

    dbpath: str = ""


@dataclass
class _WithUsers:
    """List-of-str field with a default base."""

    users: list[str] = dataclasses.field(default_factory=list)


@dataclass
class _DefaultedSection:
    """Struct whose every field has a default."""

    a: int = 1
    b: int = 2


@dataclass
class _WithDefaultedSection:
    """Root holding a defaulted struct field."""

    sec: _DefaultedSection = dataclasses.field(default_factory=_DefaultedSection)


@dataclass
class _TaggedItem:
    """List-element struct holding a list of its own."""

    tags: list[str] = dataclasses.field(default_factory=list)


@dataclass
class _WithTaggedItems:
    """List of structs whose elements carry a list — patched through an append."""

    items: list[_TaggedItem] = dataclasses.field(default_factory=list)


@dataclass
class _WithLang:
    """Fixed-length tuple field."""

    lang: tuple[str, str] = ("en", "EN")


@dataclass
class _WithPair:
    """Fixed-length tuple field with no default (built element-by-element from CLI)."""

    input: tuple[int, int]


class _KeyColor(Enum):
    """An Enum key, spelled by name or by value."""

    RED = "r"


@dataclass
class _WithSpelledKeyLists:
    """Dicts of lists whose keys argv spells more than one way (BUG-349)."""

    flags: dict[bool, list[int]] = dataclasses.field(default_factory=dict)
    colors: dict[_KeyColor, list[int]] = dataclasses.field(default_factory=dict)


@dataclass
class _WithTriple:
    """Fixed-length 3-tuple field — completed from a shorter config base via index patch."""

    input: tuple[int, int, int]


@dataclass
class _WithPointAndCount:
    """Fixed-length tuple whose first slot is a namedtuple — refined below a deferred patch."""

    t: tuple[_Point, int] = (_Point(0, 0), 0)


@dataclass
class _WithDbs:
    """List-of-struct field."""

    dbs: list[_PatchSqlite] = dataclasses.field(default_factory=list)


@dataclass
class _WithMap:
    """Dict field (bare whole-value flag statically; keys patched via argv subkeys)."""

    data: dict[str, int] = dataclasses.field(default_factory=dict)


@dataclass
class _WithStrBools:
    """List-of-scalar-union field — elements are subject to the stealing rule."""

    input: list[str | bool] = dataclasses.field(default_factory=list)


@dataclass
class _WithListMap:
    """Dict field whose values are collections, so a subkey flag is itself multi-token."""

    data: dict[str, list[int]] = dataclasses.field(default_factory=dict)


@dataclass
class _WithGrid:
    """List-of-list field — element is itself a sequence (nested index patch)."""

    grid: list[list[int]] = dataclasses.field(default_factory=list)


@dataclass
class _WithPairs:
    """List-of-tuple field — element is a fixed-length sequence (nested index patch)."""

    pairs: list[tuple[int, int]] = dataclasses.field(default_factory=list)


class _PatchPair(NamedTuple):
    """Namedtuple whose fields are collections, so a path below one of them is a patch."""

    name: str
    items: list[int]
    meta: dict[str, int]


@dataclass
class _WithPatchPair:
    """Namedtuple field holding collections (BUG-157)."""

    pair: _PatchPair


class _LocalsPatchNode(NamedTuple):
    """Namedtuple a file may give a local-variables namespace."""

    host: str


@dataclass
class _WithLocalsPatchNode:
    """Namedtuple field whose include declares locals (BUG-157)."""

    db: _LocalsPatchNode


@dataclass
class _SequenceSegments:
    """A field of each open-ended sequence kind, a list below a dict, and a list-or-dict union (BUG-170)."""

    xs: list[int] = dataclasses.field(default_factory=lambda: [7])
    s: set[int] = dataclasses.field(default_factory=set)
    t: tuple[int, ...] = ()
    d: dict[str, list[int]] = dataclasses.field(default_factory=dict)
    u: list[int] | dict[str, int] = dataclasses.field(default_factory=list)


@dataclass
class _StarInner:
    """A struct a dict value mounts a file at."""

    n: int = 0


@dataclass
class _StarKeys:
    """Dicts whose keys may end in a star, which cyclopts reads as its own name syntax (BUG-180)."""

    d: dict[str, int] = dataclasses.field(default_factory=dict)
    dl: dict[str, list[int]] = dataclasses.field(default_factory=dict)
    di: dict[str, _StarInner] = dataclasses.field(default_factory=dict)


# The merge's own list-patch keys, a name, and what int() reads but str() of no integer writes.
_NO_INDEX_SEGMENTS = ["+", "*", "-", "~", "foo", "01", "+1", "-0", "1_0"]

# The keys only a configuration file may write: the merge's list ops as a file spells them, then
# what the files, the cast and a non-struct root reserve (FEAT-3).
_RESERVED_KEYS = [
    "__append__",
    "__delete__",
    "__delete_after__",
    "__base__",
    "__include__",
    "__cast__",
    "__value__",
    "__root__",
    "__unset__",
]
_RESERVED_KEY_REASON = "is a key confarg reserves, which only a configuration file may write."


@dataclass
class _NestedDicts:
    """Dicts whose keys a flag spells, below the field and one level further (BUG-173)."""

    d: dict[str, dict[str, int]] = dataclasses.field(default_factory=dict)
    lists: dict[str, list[int]] = dataclasses.field(default_factory=dict)


class TestCollectionPatchContract:
    """List index/append/delete and dict-subkey CLI patches resolve identically everywhere.

    ``build_dynamic_flags`` registers the argv-derived patch flags, and vanilla's loop
    writes them in command order.
    """

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [(["--t.1", "2.5"], ((0.0, 2.5), (0, 1))), (["--v+", "2.5"], ((0, 0), (0.0, 1.0, 2.5)))],
        ids=["index", "append"],
    )
    def test_a_patch_builds_an_int_default_as_floats(
        self,
        loader: ConfargLoader,
        argv: list[str],
        expected: Any,
    ) -> None:
        """A patched default is built, so its ints are the floats its type holds; an untouched one stays (BUG-154)."""
        cfg = loader.load(_WithIntFloatDefaults, argv=argv, env={})
        assert repr((cfg.t, cfg.v)) == repr(expected)

    def test_index_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--field.N value`` replaces a single list element."""
        base = tmp_yaml("users: [alice, bob, claire]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.0", "allan"], env={})
        assert cfg.users == ["allan", "bob", "claire"]

    def test_negative_index_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Negative indices count from the end."""
        base = tmp_yaml("users: [alice, bob, claire]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.-1", "billy"], env={})
        assert cfg.users == ["alice", "bob", "billy"]

    def test_index_set_beside_a_plain_occurrence_records_the_op(self, loader: ConfargLoader) -> None:
        """An index patch over a list the same channel collected records, not applies (BUG-67).

        Within one channel the op is a record: vanilla's ``_set_nested`` promotes the
        stored list into the ``__base__`` base and sets the index key beside it, leaving
        ``build()`` to apply it. Every front-end's merged dict holds the record, byte for byte.
        """
        argv = ["--users", "alice", "--users", "bob", "--users.0", "allan"]
        assert loader.merge(_WithUsers, argv=argv, env={}) == {
            "users": {ListOp.BASE: ["alice", "bob"], "0": "allan"},
        }
        assert loader.load(_WithUsers, argv=argv, env={}).users == ["allan", "bob"]

    def test_nested_index_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Indices compose with sub-field paths (``--dbs.1.dbpath``)."""
        base = tmp_yaml("dbs:\n  - dbpath: a\n  - dbpath: b\n")
        cfg = loader.load(_WithDbs, argv=["--config", str(base), "--dbs.1.dbpath", "z"], env={})
        assert cfg.dbs == [_PatchSqlite("a"), _PatchSqlite("z")]

    def test_index_force_cast_bypasses_stealing(self, loader: ConfargLoader) -> None:
        """``--field.N.str`` force-casts a single list element, bypassing the stealing rule.

        The cast path (``input.1``) is itself a collection-patch path, so its flag is
        registered when typed — the reason the patch-flag registration routes the decision
        through ``_is_collection_patch_path`` rather than assuming every cast is a
        plain-field cast.
        """
        cfg = loader.load(
            _WithStrBools,
            argv=["--input.0", "hello", "--input.1.str", "yes", "--input.2", "well"],
            env={},
        )
        assert cfg.input == ["hello", "yes", "well"]

    def test_index_force_cast_pins_first_element(self, loader: ConfargLoader) -> None:
        """``--field.0.str yes`` pins element 0 to the string 'yes' rather than stealing to True."""
        cfg = loader.load(_WithStrBools, argv=["--input.0.str", "yes"], env={})
        assert cfg.input == ["yes"]

    def test_index_into_list_element_patches_not_replaces(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--grid.0.0`` patches the inner list element, not replaces the whole inner list."""
        base = tmp_yaml("grid:\n  - [1, 2, 3]\n  - [4, 5]\n")
        cfg = loader.load(_WithGrid, argv=["--config", str(base), "--grid.0.0", "42"], env={})
        assert cfg.grid == [[42, 2, 3], [4, 5]]

    def test_index_into_tuple_element_patches_not_replaces(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--pairs.0.1`` patches one slot of an inner tuple element, not the whole tuple."""
        base = tmp_yaml("pairs:\n  - [1, 2]\n  - [3, 4]\n")
        cfg = loader.load(_WithPairs, argv=["--config", str(base), "--pairs.0.1", "9"], env={})
        assert cfg.pairs == [(1, 9), (3, 4)]

    def test_fixed_arity_element_bare_occurrence_is_a_missing_value(
        self,
        space_sep_loader: ConfargLoader,
    ) -> None:
        """A fixed-arity element flag refuses its bare occurrence, beside a valued one too (BUG-74).

        The patch scan replays vanilla's consumption off argv, so the refusal the
        scan would raise never has to be reached: cyclopts asserts inside its own
        parse on this argv first, and the pre-parse refusal is what keeps the five
        front-ends on vanilla's answer.
        """
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pairs.0'")):
            space_sep_loader.merge(_WithPairs, argv=["--pairs.0", "--pairs.0", "3", "4"], env={})
        with pytest.raises(ConfargError, match=re.escape("Missing value for '--pairs.0'")):
            space_sep_loader.merge(_WithPairs, argv=["--pairs.0", "1", "2", "--pairs.0"], env={})

    @pytest.mark.parametrize(
        ("target", "argv", "merged"),
        [
            pytest.param(_WithPairs, ["--pairs.0", "1", "2"], {"pairs": {"0": [1, 2]}}, id="tuple-list-element"),
            pytest.param(_WithPairMap, ["--pairs.a", "1", "2"], {"pairs": {"a": [1, 2]}}, id="tuple-dict-value"),
            pytest.param(_WithPointMap, ["--pts.a", "1", "2"], {"pts": {"a": [1, 2]}}, id="namedtuple-dict-value"),
            pytest.param(
                _WithPointMap,
                ["--pts.a", "1", "2", "--pts.a", "3", "4"],
                {"pts": {"a": [3, 4]}},
                id="repeated-keeps-the-last",
            ),
        ],
    )
    def test_fixed_arity_element_flag_takes_its_positions(
        self,
        loader: ConfargLoader,
        target: type,
        argv: list[str],
        merged: dict[str, Any],
    ) -> None:
        """An element flag over a fixed-arity type takes one token per position, as the field flag does (BUG-198)."""
        assert loader.merge(target, argv=argv, env={}) == merged

    def test_fixed_arity_element_flag_builds(self, loader: ConfargLoader) -> None:
        """The positions build the namedtuple under its key (BUG-198)."""
        assert loader.load(_WithPointMap, argv=["--pts.a", "1", "2"], env={}).pts == {"a": _Point(1, 2)}

    @pytest.mark.parametrize(
        ("target", "argv"),
        [
            pytest.param(_WithMap, ["--data.a", "2", "9"], id="scalar-dict-value"),
            pytest.param(_WithUsers, ["--users.0", "allan", "9"], id="scalar-list-element"),
            pytest.param(_WithDbs, ["--dbs.0", '{"dbpath": "a"}', "9"], id="struct-list-element"),
            pytest.param(_NestedDicts, ["--d.a", '{"b": 1}', "9"], id="dict-dict-value"),
        ],
    )
    def test_single_token_element_flag_refuses_a_stray_token(
        self,
        loader: ConfargLoader,
        target: type,
        argv: list[str],
    ) -> None:
        """A subkey or element flag over a one-token type leaves the next token a stray (BUG-179).

        Vanilla consumes one token for it, as for a field flag of that type, and refuses
        the next as a stray positional; click and typer refuse it in their own parser, and
        argparse and cyclopts as vanilla does.
        """
        with pytest.raises((UnknownArgumentError, SystemExit)) as exc_info:
            loader.merge(target, argv=argv, env={})
        if exc_info.type is UnknownArgumentError:
            assert "Unexpected positional argument: '9'" in str(exc_info.value)

    def test_single_token_element_flag_repeated_keeps_the_last(self, loader: ConfargLoader) -> None:
        """A repeated one-token element flag is the last occurrence's write, as a field flag's is (BUG-179).

        Registered with one token, a cyclopts parameter refuses a second occurrence unless
        it allows the repeat; the value is read off argv, so keeping the last is harmless.
        """
        assert loader.merge(_WithMap, argv=["--data.a", "1", "--data.a", "2"], env={}) == {"data": {"a": 2}}

    def test_tuple_index_set(self, loader: ConfargLoader) -> None:
        """Tuple elements are patchable by index."""
        cfg = loader.load(_WithLang, argv=["--lang.1", "FR"], env={})
        assert cfg.lang == ("en", "FR")

    def test_tuple_negative_index_set(self, loader: ConfargLoader) -> None:
        """A negative index resolves against the fixed tuple length (``-1`` → last slot)."""
        cfg = loader.load(_WithLang, argv=["--lang.-1", "FR"], env={})
        assert cfg.lang == ("en", "FR")

    def test_tuple_index_patch_beside_a_plain_occurrence_records_the_op(self, loader: ConfargLoader) -> None:
        """A fixed tuple's index patch rides the collected tokens as the ``__base__`` base (BUG-67).

        The merged dict holds the operation ``{__base__: [fr, FR], '0': en}`` on every
        front-end, not the list ``[en, FR]`` it makes.
        """
        argv = ["--lang", "fr", "FR", "--lang.0", "en"]
        assert loader.merge(_WithLang, argv=argv, env={}) == {"lang": {ListOp.BASE: ["fr", "FR"], "0": "en"}}
        assert loader.load(_WithLang, argv=argv, env={}).lang == ("en", "FR")

    def test_tuple_build_with_mixed_indices_no_base(self, loader: ConfargLoader) -> None:
        """A fixed tuple builds element-by-element from mixed positive/negative indices."""
        cfg = loader.load(_WithPair, argv=["--input.0", "0", "--input.-1", "1"], env={})
        assert cfg.input == (0, 1)

    def test_tuple_completed_from_shorter_config_base(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A config base shorter than the tuple is completed by an index patch past its end.

        The merge layer cannot tell a list from a fixed tuple, so an index outside the
        base list is deferred to build(), which fills the declared tuple slot instead of
        raising the list replacement-only error.
        """
        base = tmp_yaml("input: [1, 2]\n")
        cfg = loader.load(_WithTriple, argv=["--config", str(base), "--input.2", "3"], env={})
        assert cfg.input == (1, 2, 3)

    @pytest.mark.parametrize(
        "patches",
        [["--t.0.x", "9", "--t.1", "5"], ["--t.1", "5", "--t.0.x", "9"]],
        ids=["refine-first", "fill-first"],
    )
    def test_tuple_slot_past_config_base_keeps_a_refinement(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        patches: list[str],
    ) -> None:
        """A patch below a base element refines it although a slot past the base defers the patch (BUG-164).

        ``--t.0.x 9`` alone refines the file's ``[1, 2]`` in the merge; ``--t.1 5`` beside it
        defers the whole patch to build(), which must refine the element the same way.
        """
        base = tmp_yaml("t: [[1, 2]]\n")
        cfg = loader.load(_WithPointAndCount, argv=["--config", str(base), *patches], env={})
        assert cfg.t == (_Point(9, 2), 5)

    def test_list_index_past_config_base_still_errors(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The same out-of-base index on a list field still errors (replacement-only).

        The deferral moves the list error to build() and leaves list semantics as they are.
        """
        base = tmp_yaml("users: [alice, bob]\n")
        with pytest.raises(ConfargError):
            loader.load(_WithUsers, argv=["--config", str(base), "--users.4", "carol"], env={})

    def test_append_single(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--field+ value`` appends one element."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+", "david"], env={})
        assert cfg.users == ["alice", "bob", "david"]

    def test_append_no_items(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A bare ``--field+`` appends nothing and leaves the lower-priority list alone."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+"], env={})
        assert cfg.users == ["alice", "bob"]

    def test_append_no_items_before_another_flag(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An empty append does not swallow the flag that follows it."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+", "--users.0", "allan"], env={})
        assert cfg.users == ["allan", "bob"]

    def test_append_valued_then_bare(self, loader: ConfargLoader, tmp_yaml) -> None:
        """One argv may spell the same append both ways; the bare occurrence appends nothing."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+", "david", "--users+"], env={})
        assert cfg.users == ["alice", "bob", "david"]

    def test_append_bare_then_valued(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The bare occurrence is honored wherever it stands, before the valued one included."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+", "--users+", "david"], env={})
        assert cfg.users == ["alice", "bob", "david"]

    def test_append_beside_a_plain_occurrence_records_the_op(self, loader: ConfargLoader) -> None:
        """An append over a list the same channel collected records, not applies (BUG-67).

        Vanilla's ``_merge_append_ops`` wraps the stored list as the ``__base__`` base and
        carries the appended items under ``'+'`` beside it, on every front-end.
        """
        argv = ["--users", "alice", "--users", "bob", "--users+", "carol"]
        assert loader.merge(_WithUsers, argv=argv, env={}) == {
            "users": {ListOp.BASE: ["alice", "bob"], ListOp.APPEND: ["carol"]},
        }
        assert loader.load(_WithUsers, argv=argv, env={}).users == ["alice", "bob", "carol"]

    def test_append_bare_twice(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Two bare appends append nothing twice, rather than reading as a repeated flag."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users+", "--users+"], env={})
        assert cfg.users == ["alice", "bob"]

    def test_bare_subkey_with_a_collection_value_type(self, loader: ConfargLoader) -> None:
        """``--data.k`` with nothing after it stores the empty collection under the key.

        The subkey flag inherits the value type's shape, so it stands bare exactly when a
        field flag of that type would (BUG-38).
        """
        cfg = loader.load(_WithListMap, argv=["--data.k"], env={})
        assert cfg.data == {"k": []}

    def test_bare_element_flag_with_a_collection_element_type(self, loader: ConfargLoader) -> None:
        """``--grid.0`` with nothing after it stores the empty collection at index 0."""
        cfg = loader.load(_WithGrid, argv=["--grid.0"], env={})
        assert cfg.grid == [[]]

    def test_bare_subkey_with_a_scalar_value_type_is_rejected(self, loader: ConfargLoader) -> None:
        """A scalar-valued subkey takes exactly one token, so the bare form stays an error."""
        with pytest.raises((ConfargError, SystemExit)):
            loader.load(_WithMap, argv=["--data.k"], env={})

    def test_delete_index(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--field.N-`` removes the element at N."""
        base = tmp_yaml("users: [alice, bob, claire]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.0-"], env={})
        assert cfg.users == ["bob", "claire"]

    def test_delete_negative_index(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Negative-index deletes count from the end."""
        base = tmp_yaml("users: [alice, bob, claire]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.-2-"], env={})
        assert cfg.users == ["alice", "claire"]

    def test_index_delete_beside_a_plain_occurrence_records_the_op(self, loader: ConfargLoader) -> None:
        """An index delete over a list the same channel collected records, not applies (BUG-67).

        Vanilla's ``_accumulate_list_delete`` promotes the stored list into the
        ``__base__`` base and accumulates the index under ``__delete__``, on every
        front-end.
        """
        argv = ["--users", "alice", "--users", "bob", "--users.0-"]
        assert loader.merge(_WithUsers, argv=argv, env={}) == {
            "users": {ListOp.BASE: ["alice", "bob"], ListOp.DELETE: [0]},
        }
        assert loader.load(_WithUsers, argv=argv, env={}).users == ["bob"]

    def test_index_delete_after_a_whole_field_delete_has_no_base(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An index delete after a whole-field delete finds no list to delete from (BUG-116).

        The whole-field delete cuts the field off from the lower sources, so the index
        delete records like a lone ``--users.0-`` and fails as it does with no file, never
        reading the sentinel as a dict (BUG-77).
        """
        argv = ["--users-", "--users.0-"]
        assert loader.merge(_WithUsers, argv=argv, env={}) == {"users": {ListOp.DELETE: [0]}}
        base = tmp_yaml("users: [alice, bob]\n")
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="requires a base list"):
            loader.load(_WithUsers, argv=["--config", str(base), *argv], env={})

    @pytest.mark.parametrize(
        ("ops", "expected"),
        [
            (["--users.0", "x"], ["x"]),
            (["--users+", "x"], ["x"]),
        ],
    )
    def test_op_after_a_whole_list_delete_applies_to_nothing_below(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        ops: list[str],
        expected: list[str],
    ) -> None:
        """An op written after a whole-field delete ignores the lower sources, as with no file (BUG-116)."""
        base = tmp_yaml("users: [alice, bob]\n")
        assert loader.load(_WithUsers, argv=["--config", str(base), "--users-", *ops], env={}).users == expected

    def test_op_after_a_whole_list_delete_ignores_a_root_json_cast_too(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """The deleted base outlives the root ``json`` fold and still cuts the file off (BUG-116)."""
        base = tmp_yaml("users: [alice, bob]\n")
        argv = ["--config", str(base), "--json", '{"users": ["q"]}', "--users-", "--users+", "x"]
        assert loader.load(_WithUsers, argv=argv, env={}).users == ["x"]

    @pytest.mark.parametrize(
        ("root_json", "delete", "expected"),
        [
            pytest.param('{"sec": {"a": 7}}', "--sec-", _DefaultedSection(a=1, b=2), id="field-in-json"),
            pytest.param("{}", "--sec-", _DefaultedSection(a=1, b=2), id="field-not-in-json"),
            pytest.param('{"sec": {"a": 7, "b": 8}}', "--sec.a-", _DefaultedSection(a=1, b=8), id="subfield-in-json"),
            pytest.param('{"sec": {"b": 8}}', "--sec.a-", _DefaultedSection(a=1, b=8), id="subfield-not-in-json"),
        ],
    )
    def test_field_delete_beside_a_root_json_cast_deletes_below_too(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        root_json: str,
        delete: str,
        expected: _DefaultedSection,
    ) -> None:
        """A field delete beside a root ``json`` cast still deletes in the layers below (BUG-186)."""
        base = tmp_yaml("sec: {a: 5, b: 6}\n")
        argv = ["--config", str(base), "--json", root_json, delete]
        assert loader.load(_WithDefaultedSection, argv=argv, env={}).sec == expected

    def test_delete_beside_a_root_json_cast_refined_by_a_flag_deletes_below(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """A key delete beside the root ``json`` object survives a flag refining its node (BUG-227).

        The object and the flags are one source, so the flag's dict does not spend the delete: it
        deletes the file's ``sec.a`` as it does with no flag after it.
        """
        base = tmp_yaml("sec: {a: 5, b: 6}\n")
        argv = ["--config", str(base), "--json", '{"sec": {"b": 8}}', "--sec.a-", "--sec.b", "3"]
        assert loader.load(_WithDefaultedSection, argv=argv, env={}).sec == _DefaultedSection(a=1, b=3)

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--data.x", "1", "--data.y", "2", "--data.x-"], id="subfield-flags"),
            pytest.param(["--data", '{"x": 1, "y": 2}', "--data.x-"], id="whole-value-flag"),
        ],
    )
    def test_key_delete_that_met_its_key_on_the_cli_needs_nothing_below(
        self,
        loader: ConfargLoader,
        argv: list[str],
    ) -> None:
        """A key delete an earlier flag gave a key to is done, whatever lies below (BUG-98)."""
        assert loader.load(_WithMap, argv=argv, env={}).data == {"y": 2}

    def test_key_delete_that_met_its_key_in_a_root_json_cast_needs_nothing_below(self, loader: ConfargLoader) -> None:
        """A key delete the root ``json`` object gave a key to is done, whatever lies below (BUG-186).

        Kept for the layers below, it must not survive them as the sentinel a delete with no base
        leaves (BUG-98): the decoded object is its base.
        """
        argv = ["--json", '{"data": {"x": 1, "y": 2}}', "--data.x-"]
        assert loader.load(_WithMap, argv=argv, env={}).data == {"y": 2}

    def test_flag_refines_an_env_list_cut_off_by_its_delete(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A flag patches what the env built after its delete, not the file below it (BUG-116)."""
        base = tmp_yaml("users: [alice, bob, carol]\n")
        env = {"APP_USERS-": "", "APP_USERS__0": "x", "APP_USERS__1": "z"}
        argv = ["--config", str(base), "--users.1", "y"]
        assert loader.load(_WithUsers, argv=argv, env=env, env_prefix="APP_").users == ["x", "y"]

    def test_delete_and_append_inside_an_appended_item(self, loader: ConfargLoader) -> None:
        """A delete then an append below ``-1`` rebuild the appended item's list from nothing (BUG-116)."""
        argv = ["--items+", '{"tags": ["a", "b"]}', "--items.-1.tags-", "--items.-1.tags+", "x"]
        assert loader.merge(_WithTaggedItems, argv=argv, env={}) == {
            "items": {ListOp.APPEND: [{"tags": {ListOp.APPEND: ["x"]}}]},
        }
        assert loader.load(_WithTaggedItems, argv=argv, env={}).items == [_TaggedItem(tags=["x"])]

    @pytest.mark.parametrize("ops", [["--sec.a", "9"], ["--sec", '{"a": 9}']])
    def test_op_after_a_whole_struct_delete_refines_the_default(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        ops: list[str],
    ) -> None:
        """A field or a whole object written after a struct delete leaves the file's other fields out (BUG-116)."""
        base = tmp_yaml("sec: {a: 5, b: 6}\n")
        sec = loader.load(_WithDefaultedSection, argv=["--config", str(base), "--sec-", *ops], env={}).sec
        assert sec == _DefaultedSection(a=9, b=2)

    def test_index_delete_into_an_appended_item_records_inside_it(self, loader: ConfargLoader) -> None:
        """An index delete below ``-1`` after an append lands in the appended item (BUG-77).

        The index delete descends as the index set does, into the appended item rather than
        under a ``'-1'`` key beside the ``'+'``.
        """
        argv = ["--items+", '{"tags": ["a", "b"]}', "--items.-1.tags.0-"]
        assert loader.merge(_WithTaggedItems, argv=argv, env={}) == {
            "items": {ListOp.APPEND: [{"tags": {ListOp.BASE: ["a", "b"], ListOp.DELETE: [0]}}]},
        }
        assert loader.load(_WithTaggedItems, argv=argv, env={}).items == [_TaggedItem(tags=["b"])]

    def test_dict_subkey_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--field.key value`` adds/overrides a dict entry (coerced to the value type)."""
        base = tmp_yaml("data: {a: 1, b: 2}\n")
        cfg = loader.load(_WithMap, argv=["--config", str(base), "--data.c", "3"], env={})
        assert cfg.data == {"a": 1, "b": 2, "c": 3}

    def test_dict_key_delete(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--field.key-`` removes a dict entry."""
        base = tmp_yaml("data: {a: 1, b: 2}\n")
        cfg = loader.load(_WithMap, argv=["--config", str(base), "--data.a-"], env={})
        assert cfg.data == {"b": 2}

    def test_whole_field_delete_spelled_twice_is_one_delete(self, loader: ConfargLoader) -> None:
        """A delete repeated is the same delete, on every front-end (BUG-78).

        The whole-field delete is idempotent anyway, but a value-less cyclopts
        parameter refuses a second occurrence with a usage error where the other
        front-ends take it in stride.  The delete is read off argv, never off a
        parse result, so repetition must not be a framework question.
        """
        cfg = loader.load(_WithUsers, argv=["--users", "a", "--users-", "--users-", "--users", "b"], env={})
        assert cfg.users == ["b"]

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--users", "a", "--users-=1"], id="whole-field"),
            pytest.param(["--users", "a", "b", "--users.0-=1"], id="index"),
            pytest.param(["--data.k", "1", "--data.k-=1"], id="dict-key"),
        ],
    )
    def test_a_delete_spelled_with_an_equals_value_is_refused(self, loader: ConfargLoader, argv: list[str]) -> None:
        """A delete takes no value, so the value half of ``--users-=1`` is the stray vanilla refuses (BUG-347).

        cyclopts accepts the ``=`` value on the value-less flag registered for the delete; the
        token is the flag's by construction, so it is never a positional of the host's.
        """
        target = _WithMap if argv[0].startswith("--data") else _WithUsers
        with pytest.raises((UnknownArgumentError, SystemExit)) as exc_info:
            loader.merge(target, argv=argv, env={})
        if exc_info.type is UnknownArgumentError:
            assert "Unexpected positional argument: '1'" in str(exc_info.value)

    def test_a_delete_below_an_item_appended_on_the_same_argv(self, space_sep_loader: ConfargLoader) -> None:
        """A delete reads the list the appends before it built in the appended item (BUG-349)."""
        argv = ["--items+", "{}", "--items.-1.tags+", "a", "b", "--items.-1.tags.0-"]
        assert space_sep_loader.load(_WithTaggedItems, argv=argv, env={}).items == [_TaggedItem(tags=["b"])]

    def test_a_delete_below_an_item_appended_on_the_same_argv_repeated(self, repeated_loader: ConfargLoader) -> None:
        """The repeated-flag spelling of the same command line (BUG-349)."""
        argv = ["--items+", "{}", "--items.-1.tags+", "a", "--items.-1.tags+", "b", "--items.-1.tags.0-"]
        assert repeated_loader.load(_WithTaggedItems, argv=argv, env={}).items == [_TaggedItem(tags=["b"])]

    def test_a_delete_below_the_last_of_two_appended_items(self, loader: ConfargLoader) -> None:
        """A delete under ``-1`` reads the item appended last, not the one ``-2`` patches (BUG-349)."""
        argv = [
            *("--items+", "{}", "--items+", "{}"),
            *("--items.-1.tags+", "a", "--items.-2.tags+", "b", "--items.-1.tags.0-"),
        ]
        expected = [_TaggedItem(tags=["b"]), _TaggedItem(tags=[])]
        assert loader.load(_WithTaggedItems, argv=argv, env={}).items == expected

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            pytest.param(
                ["--flags.true", "5", "--flags.true+", "7", "--flags.True.1-"],
                _WithSpelledKeyLists(flags={True: [5]}),
                id="bool-key",
            ),
            pytest.param(
                ["--colors.RED", "5", "--colors.RED+", "7", "--colors.r.1-"],
                _WithSpelledKeyLists(colors={_KeyColor.RED: [5]}),
                id="enum-key-by-value",
            ),
        ],
    )
    def test_a_delete_after_an_append_reads_the_key_by_its_identity(
        self,
        loader: ConfargLoader,
        argv: list[str],
        expected: _WithSpelledKeyLists,
    ) -> None:
        """A delete spelling the key another way still counts the positions after the append (BUG-349).

        The delete is written into the node the key reads to, so whether it follows an append is
        read there too: ``--flags.True.1-`` deletes the appended ``7``, as ``--flags.true.1-`` does.
        """
        assert loader.load(_WithSpelledKeyLists, argv=argv, env={}) == expected

    def test_dict_key_delete_spelled_twice_is_one_delete(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A repeated dict-key delete is the same delete too (BUG-78)."""
        base = tmp_yaml("data: {a: 1, b: 2}\n")
        cfg = loader.load(_WithMap, argv=["--config", str(base), "--data.a-", "--data.a-"], env={})
        assert cfg.data == {"b": 2}

    def test_whole_field_delete_then_set(self, loader: ConfargLoader) -> None:
        """A whole-field delete loses to the plain flag that follows it (BUG-53).

        The delete drops the field and the later flag sets it again — the argv order
        vanilla honors, and the order that clears a configured list to put something
        else in its place.
        """
        cfg = loader.load(_WithUsers, argv=["--users-", "--users", "carol"], env={})
        assert cfg.users == ["carol"]

    def test_whole_field_delete_then_set_over_config(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The delete-then-set order holds with a config file below it (BUG-53)."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users-", "--users", "carol"], env={})
        assert cfg.users == ["carol"]

    def test_set_then_whole_field_delete(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The reverse order keeps the delete: the earlier set is ended by it."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users", "carol", "--users-"], env={})
        assert cfg.users == []

    def test_append_before_plain_set_discarded(self, loader: ConfargLoader) -> None:
        """A plain occurrence replaces the whole list, discarding the append before it (BUG-54)."""
        cfg = loader.load(_WithUsers, argv=["--users+", "billy", "--users", "carol"], env={})
        assert cfg.users == ["carol"]

    def test_index_delete_before_plain_set_discarded(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An index delete before a plain occurrence dies with the list it patched (BUG-54)."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.0-", "--users", "carol"], env={})
        assert cfg.users == ["carol"]

    def test_index_set_before_plain_set_discarded(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An index set before a plain occurrence dies with the list it patched (BUG-54)."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(_WithUsers, argv=["--config", str(base), "--users.0", "zed", "--users", "carol"], env={})
        assert cfg.users == ["carol"]

    def test_set_delete_then_set_starts_new_list(self, loader: ConfargLoader) -> None:
        """A whole-field delete ends the list being built, so the next occurrence starts over (BUG-76).

        A framework's parse result has accumulated every plain occurrence into one
        value, so the occurrences are read back off argv, where the delete still stands
        between them.
        """
        cfg = loader.load(_WithUsers, argv=["--users", "y", "--users-", "--users", "b"], env={})
        assert cfg.users == ["b"]

    def test_set_delete_then_two_sets_start_new_list(self, loader: ConfargLoader) -> None:
        """Every occurrence after the delete accumulates together, none from before it (BUG-76)."""
        cfg = loader.load(
            _WithUsers,
            argv=["--users", "y", "--users-", "--users", "b", "--users", "c"],
            env={},
        )
        assert cfg.users == ["b", "c"]

    def test_set_delete_then_set_over_config(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The new list the post-delete occurrence starts replaces the configured one too (BUG-76)."""
        base = tmp_yaml("users: [alice, bob]\n")
        cfg = loader.load(
            _WithUsers,
            argv=["--config", str(base), "--users", "y", "--users-", "--users", "b"],
            env={},
        )
        assert cfg.users == ["b"]

    def test_set_delete_then_bare_occurrence_clears(self, loader: ConfargLoader) -> None:
        """A bare occurrence after the delete clears the list, not resurrects the old tokens (BUG-76).

        The bare occurrence contributes no token, so the flat value still holds the
        pre-delete tokens alone; only argv says the user retyped the flag after the
        delete.
        """
        cfg = loader.load(_WithUsers, argv=["--users", "y", "--users-", "--users"], env={})
        assert cfg.users == []

    def test_union_set_delete_then_set_starts_new_list(self, loader: ConfargLoader) -> None:
        """The reset holds on a union's sequence variant, where one token is the scalar (BUG-76)."""
        cfg = loader.load(_WithStrList, argv=["--input", "y", "--input-", "--input", "b"], env={})
        assert cfg.input == "b"

    def test_interleaved_append_and_patch_newest(self, loader: ConfargLoader) -> None:
        """Append-empty-then-fill-by-(-1) repeats resolve in command order.

        The hardest ordering case: the framework parse result cannot represent
        the two interleaved ``--dbs.-1.dbpath`` patches, so values are read from
        argv in order via the patch scan.
        """
        cfg = loader.load(
            _WithDbs,
            argv=["--dbs+", "{}", "--dbs.-1.dbpath", "db1", "--dbs+", "{}", "--dbs.-1.dbpath", "db2"],
            env={},
        )
        assert cfg.dbs == [_PatchSqlite("db1"), _PatchSqlite("db2")]

    @pytest.mark.parametrize(
        ("base", "argv", "items"),
        [
            ("{name: a, items: [1, 2], meta: {}}", ["--pair.items.0", "5"], [5, 2]),
            ("{name: a, items: [1, 2], meta: {}}", ["--pair.items.-1-"], [1]),
            ("[a, [1, 2], {}]", ["--pair.1.-1", "9"], [1, 9]),
            ("[a, [1, 2], {}]", ["--pair.-2.0-"], [2]),
        ],
    )
    def test_list_patch_below_a_namedtuple_field(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        base: str,
        argv: list[str],
        items: list[int],
    ) -> None:
        """A list inside a namedtuple field is patched through the field's name or index (BUG-157).

        The namedtuple's own fields and indices are listed by the static walk, but the
        index into the list below one of them is open-ended, so it is a patch flag the
        adapters register when argv types it. Each spelling patches a base spelled the
        same way: a name over an index is the mixed spelling Q-1 asks about.
        """
        path = tmp_yaml(f"pair: {base}\n")
        cfg = loader.load(_WithPatchPair, argv=["--config", str(path), *argv], env={})
        assert cfg.pair == _PatchPair("a", items, {})

    def test_dict_key_below_a_namedtuple_field(self, loader: ConfargLoader) -> None:
        """A key of a dict inside a namedtuple field is a patch flag too, typed by the dict's value (BUG-157)."""
        argv = ["--pair.name", "a", "--pair.items+", "1", "--pair.meta.k", "3"]
        assert loader.merge(_WithPatchPair, argv=argv, env={}) == {
            "pair": {"name": "a", "items": {ListOp.APPEND: [1]}, "meta": {"k": 3}},
        }
        assert loader.load(_WithPatchPair, argv=argv, env={}).pair == _PatchPair("a", [1], {"k": 3})

    @pytest.mark.parametrize("key", ["x[0]", "a/b", "a:b", "a b", "é", "class", "1x", "x__y"])
    def test_dict_key_spelling_no_identifier(self, loader: ConfargLoader, key: str) -> None:
        """A dict key is any string, whatever a Python identifier may hold (BUG-173).

        Cyclopts names a parameter per flag, and ``inspect.Parameter`` refuses a name that is
        no identifier, such as ``d__x[0]__k``.
        """
        cfg = loader.load(_NestedDicts, argv=[f"--d.{key}.k", "1"], env={})
        assert cfg.d == {key: {"k": 1}}

    @pytest.mark.parametrize(
        ("base", "argv", "merged"),
        [
            ("{}", ["--d.a__b.c", "1", "--d.a.b__c", "2"], {"d": {"a__b": {"c": 1}, "a": {"b__c": 2}}}),
            ("{}", ["--lists.x__append_", "1", "--lists.x+", "2"], {"lists": {"x__append_": [1], "x": [2]}}),
            ("{d: {x: {k: 1}}}", ["--d.x.k__delete_", "2", "--d.x.k-"], {"d": {"x": {"k__delete_": 2}}}),
        ],
        ids=["separator", "append", "delete"],
    )
    def test_flags_one_parameter_name_could_spell_stay_apart(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        base: str,
        argv: list[str],
        merged: dict[str, Any],
    ) -> None:
        """Two flags are two parameters, even when a key spells what another's separator maps to (BUG-173).

        Naming both ``--d.a__b.c`` and ``--d.a.b__c`` ``d__a__b__c`` would register the first
        alone on cyclopts and refuse the second as an unknown option.
        """
        cfg = loader.load(_NestedDicts, argv=["--config", str(tmp_yaml(base)), *argv], env={})
        assert {k: getattr(cfg, k) for k in merged} == merged

    def test_namespace_of_a_namedtuple_field(self, loader: ConfargLoader, tmp_path, tmp_yaml) -> None:
        """``--db.locals.h`` enters the namespace a namedtuple node holds, like a struct's (BUG-157)."""
        (tmp_path / "db.yaml").write_text("locals:\n  h: db.internal\nhost: ${locals.h}\n")
        cfg = tmp_yaml(f"db:\n  {INCLUDE_KEY}: ./db.yaml\n")
        loaded = loader.load(_WithLocalsPatchNode, argv=["--config", str(cfg), "--db.locals.h", "cli"], env={})
        assert loaded.db == _LocalsPatchNode("cli")

    @pytest.mark.parametrize("segment", _NO_INDEX_SEGMENTS)
    @pytest.mark.parametrize("field", ["xs", "s", "t", "d.k"])
    def test_segment_spelling_no_index_below_a_sequence_is_refused(
        self,
        loader: ConfargLoader,
        field: str,
        segment: str,
    ) -> None:
        """Below a sequence a segment is an index as ``str()`` writes one, or no path (BUG-170).

        ``--xs.* 5`` writes no ``'*'`` key of the merge's own, and ``--xs.+ 1`` is no append.
        A list below a dict is no key of the dict, so it is refused there too. A
        lone ``+`` or ``-`` misses its name, as ``--sub.+`` does (BUG-265); any other segment
        is told it names no element, as its environment variable is.
        """
        flag = f"--{field}.{segment}"
        with pytest.raises((UnknownArgumentError, SystemExit)) as excinfo:
            loader.merge(_SequenceSegments, argv=[flag, "5"], env={})
        if isinstance(excinfo.value, UnknownArgumentError):
            expected = (
                f"Missing field name after '--{field}.'"
                if segment in {"+", "-"}
                else f"Unknown argument: {flag!r} (segment {segment!r} names no element of '{field}')"
            )
            assert str(excinfo.value) == expected

    @pytest.mark.parametrize("flag", ["--xs.*-", "--xs.01-", "--d.k.+-", "--d.k.01-"])
    def test_delete_of_a_segment_spelling_no_index_is_refused(self, loader: ConfargLoader, flag: str) -> None:
        """A delete below a sequence names an index ``str()`` writes, as a patch does (BUG-170)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_SequenceSegments, argv=[flag], env={})

    def test_empty_segment_below_a_list_is_a_missing_name(self, loader: ConfargLoader) -> None:
        """``--xs.`` misses its index at parse, as ``--sub.`` misses its field name (BUG-170)."""
        with pytest.raises((UnknownArgumentError, SystemExit)) as excinfo:
            loader.merge(_SequenceSegments, argv=["--xs.", "5"], env={})
        if isinstance(excinfo.value, UnknownArgumentError):
            assert str(excinfo.value) == "Missing field name after '--xs.'"

    @pytest.mark.parametrize(
        ("argv", "merged", "built"),
        [
            (["--xs.0", "5"], {"xs": {"0": 5}}, {"xs": [5]}),
            (["--xs.-1", "5"], {"xs": {"-1": 5}}, None),
            (["--d.k.0", "5"], {"d": {"k": {"0": 5}}}, {"d": {"k": [5]}}),
            (["--u.*", "5"], {"u": {"*": 5}}, {"u": {"*": 5}}),
        ],
        ids=["index", "negative-index", "index-below-a-dict", "key-of-a-dict-variant"],
    )
    def test_index_below_a_sequence_and_key_of_a_dict_variant_are_kept(
        self,
        loader: ConfargLoader,
        argv: list[str],
        merged: dict[str, Any],
        built: dict[str, Any] | None,
    ) -> None:
        """The canonical index still patches, and a union's dict variant still takes any key (BUG-170)."""
        assert loader.merge(_SequenceSegments, argv=argv, env={}) == merged
        if built is not None:
            cfg = loader.load(_SequenceSegments, argv=argv, env={})
            assert {k: getattr(cfg, k) for k in built} == built

    def test_key_star_of_a_dict_keeps_the_files_keys(
        self,
        loader: ConfargLoader,
        tmp_json,
    ) -> None:
        """``--u.* 5`` adds the key ``*`` beside the file's keys, as ``--u.z 5`` does (BUG-185)."""
        base = tmp_json('{"u": {"k": 1}}')
        cfg = loader.load(_SequenceSegments, argv=["--config", str(base), "--u.*", "5"], env={})
        assert cfg.u == {"k": 1, "*": 5}

    def test_key_star_of_a_dict_holding_a_list_keeps_the_files_keys(
        self,
        loader: ConfargLoader,
        tmp_json,
    ) -> None:
        """``--d.* 3`` adds the key ``*`` holding a list beside the file's keys (BUG-199, FEAT-3).

        A list under ``'*'`` once spelled exactly the merge's own base, which replaced the dict.
        """
        base = tmp_json('{"d": {"k": [1]}}')
        cfg = loader.load(_SequenceSegments, argv=["--config", str(base), "--d.*", "3"], env={})
        assert cfg.d == {"k": [1], "*": [3]}

    @pytest.mark.parametrize(
        ("argv", "merged"),
        [
            (["--d.*", "1"], {"d": {"*": 1}}),
            (["--d.a*", "1"], {"d": {"a*": 1}}),
            (["--d.a*=1"], {"d": {"a*": 1}}),
            (["--d.a**", "1"], {"d": {"a**": 1}}),
            (["--dl.a*", "1"], {"dl": {"a*": [1]}}),
        ],
        ids=["star", "trailing-star", "equals", "two-stars", "list-value"],
    )
    def test_a_key_ending_in_a_star_is_kept(
        self,
        loader: ConfargLoader,
        argv: list[str],
        merged: dict[str, Any],
    ) -> None:
        """A flag whose name ends in ``*`` sets that key on every front-end (BUG-180).

        Cyclopts strips one trailing ``*`` off a parameter name, its own flattening syntax,
        which the flag's registration gets around.
        """
        assert loader.merge(_StarKeys, argv=argv, env={}) == merged

    def test_a_config_mount_at_a_key_ending_in_a_star(self, loader: ConfargLoader, tmp_json) -> None:
        """``--config.di.a*`` mounts the file at the key ``a*`` (BUG-180)."""
        path = tmp_json('{"n": 7}')
        assert loader.merge(_StarKeys, argv=["--config.di.a*", str(path)], env={}) == {"di": {"a*": {"n": 7}}}

    def test_a_prefix_ending_in_a_star_is_refused(self, loader: ConfargLoader) -> None:
        """No prefix ends in ``*``, which cyclopts would strip (BUG-180): a prefix is dotted identifiers (BUG-368)."""
        with pytest.raises(ValueError, match=re.escape("cli_prefix='app*'")):
            loader.merge(int, argv=["--app*", "5"], env={}, cli_prefix="app*")

    @pytest.mark.parametrize("key", ["*", "+", "-", "~"])
    def test_delete_of_a_dict_key_spelled_like_a_list_op_deletes_that_key(
        self,
        loader: ConfargLoader,
        tmp_json,
        key: str,
    ) -> None:
        """``--d.*-`` deletes the key ``*`` alone, whatever the dict's other keys (BUG-199, FEAT-3)."""
        base = tmp_json(json.dumps({"d": {"k": [1], key: [2]}}))
        cfg = loader.load(_SequenceSegments, argv=["--config", str(base), f"--d.{key}-"], env={})
        assert cfg.d == {"k": [1]}

    @pytest.mark.parametrize("key", ["1", "-1", "+1", "01"])
    def test_delete_of_a_dict_key_spelled_like_an_index_deletes_that_key(
        self,
        loader: ConfargLoader,
        tmp_json,
        key: str,
    ) -> None:
        """``--data.1-`` deletes the key ``1`` of a dict, as ``--data.a-`` deletes ``a`` (BUG-174).

        The type decides: below a dict, ``1`` is a key, not a list index.
        """
        base = tmp_json(json.dumps({"data": {key: 5, "a": 6}}))
        cfg = loader.load(_WithMap, argv=["--config", str(base), f"--data.{key}-"], env={})
        assert cfg.data == {"a": 6}

    def test_index_delete_on_an_any_holding_a_list_removes_the_item(self, loader: ConfargLoader, tmp_json) -> None:
        """Where the type cannot tell, a segment spelling an index is an index delete (BUG-174)."""
        base = tmp_json('{"data": [10, 20, 30]}')
        cfg = loader.load(_WithAnyField, argv=["--config", str(base), "--data.1-"], env={})
        assert cfg.data == [10, 30]

    def test_delete_of_a_segment_no_index_spells_on_an_any_deletes_that_key(
        self,
        loader: ConfargLoader,
        tmp_json,
    ) -> None:
        """``--data.01-`` on an ``Any`` deletes the key ``01``: an index is what ``str()`` writes (REF-84)."""
        base = tmp_json('{"data": {"01": 1, "k": 2}}')
        cfg = loader.load(_WithAnyField, argv=["--config", str(base), "--data.01-"], env={})
        assert cfg.data == {"k": 2}

    def test_index_delete_on_a_list_or_dict_union_holding_a_list(self, loader: ConfargLoader, tmp_json) -> None:
        """A union whose list and dict variants both take the segment reads it as an index (BUG-174)."""
        base = tmp_json('{"u": [1, 2, 3]}')
        cfg = loader.load(_SequenceSegments, argv=["--config", str(base), "--u.1-"], env={})
        assert cfg.u == [1, 3]

    @pytest.mark.parametrize("key", _RESERVED_KEYS)
    def test_reserved_key_typed_as_a_dict_key_is_refused(self, loader: ConfargLoader, key: str) -> None:
        """A key the merge or ``build()`` reads as its own is no flag's to write (FEAT-3).

        ``--d.__cast__ int --d.__value__ 5`` is refused rather than building the dict field as the
        integer 5.
        """
        with pytest.raises((ConfargError, SystemExit)) as excinfo:
            loader.merge(_SequenceSegments, argv=[f"--d.{key}", "5"], env={})
        if isinstance(excinfo.value, ConfargError):
            assert str(excinfo.value) == f"Cannot set '--d.{key}': {key!r} {_RESERVED_KEY_REASON}"

    def test_reserved_key_as_a_mount_point_is_refused(self, loader: ConfargLoader, tmp_json) -> None:
        """``--config.d.__base__`` would mount a file's content as the merge's own base (FEAT-3)."""
        part = tmp_json("[1]", "part.json")
        with pytest.raises(ConfargError) as excinfo:
            loader.merge(_SequenceSegments, argv=["--config.d.__base__", str(part)], env={})
        assert str(excinfo.value) == f"Cannot set '--config.d.__base__': '__base__' {_RESERVED_KEY_REASON}"


@dataclass
class _DecodedInto:
    """A struct, a dict, an ``Any`` and a list of structs, each with a file value below, and a text-or-dict union."""

    name: str = "default"
    sec: _DefaultedSection = dataclasses.field(default_factory=_DefaultedSection)
    d: dict[str, int] = dataclasses.field(default_factory=dict)
    anything: Any = None
    rows: list[_DefaultedSection] = dataclasses.field(default_factory=list)
    either: str | dict[str, int] = ""


class TestADecodedValueIsData:
    """A JSON value on argv is data: its keys never spell a merge op, only a file's do (Q-7, BUG-228).

    ``{"a-": null}`` sets the key ``a-`` in every position, the root cast's top level included.
    """

    @pytest.fixture
    def base(self, tmp_yaml) -> Path:
        """The file every spelling applies over."""
        return tmp_yaml("name: file\nsec: {a: 5}\nd: {k: 1}\n")

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--d", '{"k-": 5, "z+": 6}'], id="whole-value-flag"),
            pytest.param(["--json", '{"d": {"k-": 5, "z+": 6}}'], id="root-cast"),
            pytest.param(["--json", '{"d": {"k-": 5, "z+": 6}}', "--d.k", "1"], id="root-cast-refined-by-a-flag"),
        ],
    )
    def test_suffixed_keys_are_a_dicts_keys(self, loader: ConfargLoader, base: Path, argv: list[str]) -> None:
        """``k-`` and ``z+`` are two more keys of the dict, beside the file's ``k``."""
        d = loader.load(_DecodedInto, argv=["--config", str(base), *argv], env={}).d
        assert d == {"k": 1, "k-": 5, "z+": 6}

    def test_suffixed_keys_reach_merge_as_written(self, loader: ConfargLoader) -> None:
        """``merge()`` hands them on as keys, no op made of them."""
        merged = loader.merge(_DecodedInto, argv=["--anything.json", '{"a-": 1, "b+": [2]}'], env={})
        assert merged == {"anything": {"a-": 1, "b+": [2]}}

    @pytest.mark.parametrize(
        ("argv", "key"),
        [
            pytest.param(["--sec.json", '{"a-": null}'], "a-", id="field-cast"),
            pytest.param(["--json", '{"sec": {"a-": null}}'], "a-", id="nested-in-the-root-cast"),
            pytest.param(["--json", '{"sec": {"a-": null}}', "--sec.b", "3"], "a-", id="refined-by-a-flag"),
            pytest.param(["--json", '{"name-": null}'], "name-", id="top-level-of-the-root-cast"),
            pytest.param(["--sec", '{"a-": null}'], "a-", id="whole-value-flag"),
        ],
    )
    def test_a_suffixed_key_at_a_struct_is_an_unknown_field_in_every_position(
        self,
        loader: ConfargLoader,
        base: Path,
        argv: list[str],
        key: str,
    ) -> None:
        """No spelling deletes the file's value: each is a key the struct does not have (BUG-228)."""
        with pytest.raises(TypeCoercionError, match=re.escape(f"Unknown field(s) [{key!r}]")):
            loader.load(_DecodedInto, argv=["--config", str(base), *argv], env={})

    def test_an_appended_items_keys_are_data(self, loader: ConfargLoader) -> None:
        """An item appended as JSON is a value too."""
        with pytest.raises(TypeCoercionError, match=re.escape("Unknown field(s) ['a-']")):
            loader.load(_DecodedInto, argv=["--rows+", '{"a-": 1}'], env={})

    @pytest.mark.parametrize(
        ("argv", "flag", "key"),
        [
            pytest.param(["--json", '{"rows": {"__append__": [{}]}}'], "--json", "__append__", id="op-in-root-cast"),
            pytest.param(["--d", '{"__base__": 1}'], "--d", "__base__", id="op-in-whole-value"),
            pytest.param(
                ["--anything.json", '{"__cast__": "int", "__value__": "5"}'],
                "--anything.json",
                "__cast__",
                id="pin-in-field-cast",
            ),
            pytest.param(
                ["--anything.json", '{"__include__": "x.yaml"}'],
                "--anything.json",
                "__include__",
                id="include",
            ),
            pytest.param(
                ["--anything.json", '[{"x": {"__root__": 1}}]'],
                "--anything.json",
                "__root__",
                id="in-a-list",
            ),
            pytest.param(["--rows+", '{"__delete__": [0]}'], "--rows+", "__delete__", id="appended-item"),
            pytest.param(
                ["--rows", '[{"__delete_after__": [0]}]'],
                "--rows",
                "__delete_after__",
                id="whole-list",
            ),
        ],
    )
    def test_a_reserved_key_in_a_decoded_value_is_refused(
        self,
        loader: ConfargLoader,
        argv: list[str],
        flag: str,
        key: str,
    ) -> None:
        """A key confarg reserves is refused in a value as on a flag's path: only a file writes one."""
        with pytest.raises(ConfargError, match=re.escape(f"Cannot set {flag!r}: {key!r} is a key confarg reserves")):
            loader.load(_DecodedInto, argv=argv, env={})

    @pytest.mark.parametrize(
        ("argv", "reason"),
        [
            pytest.param(
                ["--d", '{"k": 1, "k": 2}'],
                "key 'k' is written twice in the object at 'd'",
                id="whole-value",
            ),
            pytest.param(
                ["--json", '{"name": "a", "name": "b"}'],
                "key 'name' is written twice in the top-level object",
                id="root-cast",
            ),
            pytest.param(
                ["--anything.json", '{"x": {"k": 1, "k": 1}}'],
                "key 'k' is written twice in the object at 'anything.x'",
                id="field-cast",
            ),
            pytest.param(
                ["--rows+", '{"a": 1, "a": 2}'],
                "key 'a' is written twice in the object at 'rows[0]'",
                id="appended-item",
            ),
            pytest.param(
                ["--rows", '[{}, {"a": 1, "a": 2}]'],
                "key 'a' is written twice in the object at 'rows[1]'",
                id="whole-list",
            ),
            # A union holding text: the value must not fall back to it.
            pytest.param(
                ["--either", '{"k": 1, "k": 2}'],
                "key 'k' is written twice in the object at 'either'",
                id="text-or-dict",
            ),
        ],
    )
    def test_a_key_written_twice_in_a_decoded_value_is_refused(
        self,
        loader: ConfargLoader,
        argv: list[str],
        reason: str,
    ) -> None:
        """A JSON object writing one key twice is refused, never read as text nor kept last (BUG-313)."""
        with pytest.raises(ConfargError, match=re.escape(f"Cannot set {argv[0]!r}: {reason}.")):
            loader.load(_DecodedInto, argv=argv, env={})


@dataclass
class _IllFormedInto:
    """Fields taking nothing but an object or a list, unions holding another variant beside one, and lists of items."""

    d: dict[str, int] = dataclasses.field(default_factory=dict)
    sec: _DefaultedSection = dataclasses.field(default_factory=_DefaultedSection)
    maybe_d: dict[str, int] | None = None
    text_or_d: str | dict[str, int] = ""
    int_or_d: int | dict[str, int] = 0
    path_or_d: Path | dict[str, int] = Path()
    ints: list[int] = dataclasses.field(default_factory=list)
    strs: list[str] = dataclasses.field(default_factory=list)
    anys: list[Any] = dataclasses.field(default_factory=list)
    dicts: list[dict[str, int]] = dataclasses.field(default_factory=list)
    maybe_dicts: list[dict[str, int]] | None = None
    text_or_dicts: str | list[dict[str, int]] = ""
    pair: tuple[int, int] = (0, 0)
    flag_or_strs: bool | list[str] = False


_OBJECT_ERROR = "Expecting property name enclosed in double quotes: line 1 column 9 (char 8)"
_ARRAY_ERROR = "Expecting value: line 1 column 4 (char 3)"
_WORDS_ERROR = "Expecting value: line 1 column 2 (char 1)"


class TestIllFormedJson:
    """A ``{``/``[``-led value that is no JSON: refused where its type reads nothing else, else text (BUG-323)."""

    @pytest.mark.parametrize(
        ("argv", "error"),
        [
            pytest.param(["--d", '{"x": 1,'], _OBJECT_ERROR, id="dict"),
            pytest.param(["--sec", '{"x": 1,'], _OBJECT_ERROR, id="struct"),
            pytest.param(["--maybe_d", '{"x": 1,'], _OBJECT_ERROR, id="optional-dict"),
            pytest.param(["--ints", "[1,"], _ARRAY_ERROR, id="list"),
            pytest.param(["--strs", "[a b]"], _WORDS_ERROR, id="list-of-text"),
            pytest.param(["--dicts", '{"x": 1,'], _OBJECT_ERROR, id="item"),
            pytest.param(["--maybe_dicts", '{"x": 1,'], _OBJECT_ERROR, id="optional-list-item"),
            pytest.param(["--dicts+", '{"x": 1,'], _OBJECT_ERROR, id="appended-item"),
        ],
    )
    def test_it_is_refused_where_the_type_takes_nothing_else(
        self,
        loader: ConfargLoader,
        argv: list[str],
        error: str,
    ) -> None:
        """The parse proves it wrong, naming the flag: no reading of it as text could build the field."""
        with pytest.raises(ConfargError) as excinfo:
            loader.load(_IllFormedInto, argv=argv, env={})
        assert str(excinfo.value) == f"Invalid JSON for {argv[0]}: {error}"

    def test_a_fixed_length_sequence_refuses_it(self, whole_value_arity_loader: ConfargLoader) -> None:
        """A lone ``[``-led token is the whole tuple, as a list's is, not its first position."""
        with pytest.raises(ConfargError) as excinfo:
            whole_value_arity_loader.load(_IllFormedInto, argv=["--pair", "[1,"], env={})
        assert str(excinfo.value) == f"Invalid JSON for --pair: {_ARRAY_ERROR}"

    def test_a_variant_taking_text_takes_it(self, loader: ConfargLoader) -> None:
        """Construction picks the variant, as it does for any text: a ``str``, a ``Path``."""
        cfg = loader.load(
            _IllFormedInto,
            argv=["--text_or_d", '{"x": 1,', "--path_or_d", '{"x": 1,'],
            env={},
        )
        assert cfg.text_or_d == '{"x": 1,'
        assert type(cfg.text_or_d) is str
        assert cfg.path_or_d == Path('{"x": 1,')

    @pytest.mark.parametrize(
        ("argv", "reason"),
        [
            pytest.param(["--int_or_d", '{"x": 1,'], f"dict[str, int]: invalid JSON: {_OBJECT_ERROR}", id="object"),
            # No one-element list from it: the list variant reads a `[`-led token as JSON or not at all.
            pytest.param(["--flag_or_strs", "[a b]"], f"list[str]: invalid JSON: {_WORDS_ERROR}", id="array"),
        ],
    )
    def test_a_union_refusing_it_names_the_decode_error(
        self,
        loader: ConfargLoader,
        argv: list[str],
        reason: str,
    ) -> None:
        """No variant takes the text: the variant reading its shape gives the decode error as its reason."""
        with pytest.raises(TypeCoercionError) as excinfo:
            loader.load(_IllFormedInto, argv=argv, env={})
        assert f"\n  {reason}" in str(excinfo.value)

    @pytest.mark.parametrize(
        ("argv", "field", "expected"),
        [
            pytest.param(["--strs+", "[a b]"], "strs", ["[a b]"], id="ill-formed-array-is-a-text-item"),
            pytest.param(["--strs+", '{"x": 1}'], "strs", ['{"x": 1}'], id="object-at-a-text-item"),
            pytest.param(["--anys+", '{"x": 1}'], "anys", ['{"x": 1}'], id="object-at-an-any-item"),
            pytest.param(["--dicts+", '{"x": 1}'], "dicts", [{"x": 1}], id="object-at-a-dict-item"),
        ],
    )
    def test_an_appended_item_is_decoded_where_its_type_takes_the_shape(
        self,
        loader: ConfargLoader,
        argv: list[str],
        field: str,
        expected: list[Any],
    ) -> None:
        """An item is read as a whole value of the item type is: JSON only where that type takes the shape."""
        assert getattr(loader.load(_IllFormedInto, argv=argv, env={}), field) == expected

    # Optionality changes nothing, and neither does a scalar variant beside the list.
    _DICT_LISTS = pytest.mark.parametrize("field", ["dicts", "maybe_dicts", "text_or_dicts"])

    @_DICT_LISTS
    def test_items_are_decoded_as_appended_ones_space_separated(
        self,
        space_sep_loader: ConfargLoader,
        field: str,
    ) -> None:
        """A whole value's items read as an append's do: ``{``-led items of a dict list are objects."""
        cfg = space_sep_loader.load(_IllFormedInto, argv=[f"--{field}", '{"x": 1}', '{"x": 2}'], env={})
        assert getattr(cfg, field) == [{"x": 1}, {"x": 2}]

    @_DICT_LISTS
    def test_items_are_decoded_as_appended_ones_repeated(self, repeated_loader: ConfargLoader, field: str) -> None:
        """A whole value's items read as an append's do: ``{``-led items of a dict list are objects."""
        cfg = repeated_loader.load(_IllFormedInto, argv=[f"--{field}", '{"x": 1}', f"--{field}", '{"x": 2}'], env={})
        assert getattr(cfg, field) == [{"x": 1}, {"x": 2}]

    def test_a_second_token_makes_it_an_item_space_separated(self, space_sep_loader: ConfargLoader) -> None:
        """Only a lone token is a whole value: beside another, the ``[``-led text is an item."""
        cfg = space_sep_loader.load(_IllFormedInto, argv=["--strs", "[a b]", "c"], env={})
        assert cfg.strs == ["[a b]", "c"]

    def test_a_second_token_makes_it_an_item_repeated(self, repeated_loader: ConfargLoader) -> None:
        """A later occurrence extends the run, so the first token is an item, not a refused whole value."""
        cfg = repeated_loader.load(_IllFormedInto, argv=["--strs", "[a b]", "--strs", "c"], env={})
        assert cfg.strs == ["[a b]", "c"]


class TestCollectionPatchListSyntax:
    """Multi-value appends follow each framework's list-argument convention.

    Whole-field list values keep their framework syntax (space-separated for
    argparse/cyclopts, repeated flags for click); the append/delete ordering on
    top is shared.
    """

    def test_append_multi_space_separated(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """Space-separated multi-value append (argparse/cyclopts/vanilla)."""
        base = tmp_yaml("users: [john]\n")
        cfg = space_sep_loader.load(_WithUsers, argv=["--config", str(base), "--users+", "billy", "alice"], env={})
        assert cfg.users == ["john", "billy", "alice"]

    def test_append_multi_repeated(self, repeated_loader: ConfargLoader, tmp_yaml) -> None:
        """Repeated-flag multi-value append (click/cyclopts)."""
        base = tmp_yaml("users: [john]\n")
        cfg = repeated_loader.load(
            _WithUsers,
            argv=["--config", str(base), "--users+", "billy", "--users+", "alice"],
            env={},
        )
        assert cfg.users == ["john", "billy", "alice"]

    def test_set_append_delete_order_space_sep(self, space_sep_loader: ConfargLoader) -> None:
        """Whole-list set, then append, then delete — applied in command order."""
        cfg = space_sep_loader.load(
            _WithUsers,
            argv=["--users", "john", "--users+", "billy", "alice", "--users.-2-"],
            env={},
        )
        assert cfg.users == ["john", "alice"]

    def test_set_append_delete_order_repeated(self, repeated_loader: ConfargLoader) -> None:
        """Same ordering via click's repeated-flag list syntax."""
        cfg = repeated_loader.load(
            _WithUsers,
            argv=["--users", "john", "--users+", "billy", "--users+", "alice", "--users.-2-"],
            env={},
        )
        assert cfg.users == ["john", "alice"]


# ---------------------------------------------------------------------------
# Expressions over CLI-provided numbers (eager leaf coercion)
# ---------------------------------------------------------------------------


@dataclass
class _ExprConfig:
    """Config whose ``derived`` field is an expression over ``base``."""

    base: int = 0
    derived: int = 0


@dataclass
class _NestedExprBlock:
    """Block whose ``derived`` reads a sibling without naming the block it sits in."""

    base: int = 0
    derived: int = 0


@dataclass
class _NestedExprConfig:
    """Root carrying a same-named ``base``, so a wrong anchor gives a visibly wrong answer."""

    base: int = 99
    block: _NestedExprBlock = dataclasses_field(default_factory=_NestedExprBlock)


_LONE_EXPR_SOURCES = "other: [p, q]\n"
_LONE_EXPR_PAIR_SOURCES = "pair_src: [p, q]\n"


@dataclass
class _LoneExprCfg:
    """Collection fields a lone ``${...}`` token sets whole, and the values the expressions read."""

    names: list[str] = dataclasses_field(default_factory=list)
    tags: set[str] = dataclasses_field(default_factory=set)
    rest: tuple[str, ...] = ()
    maybe: list[str] | None = None
    other: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _LoneExprPairCfg:
    """A fixed-arity field a lone ``${...}`` token sets whole, and the pair it reads."""

    pair: tuple[str, str] = ("x", "y")
    pair_src: tuple[str, str] = ("x", "y")


class TestLoneExpressionIsTheWholeValueContract:
    """A lone token that is one ``${...}`` is a collection flag's whole value, as a lone ``[``-led token is (BUG-257).

    (docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token)
    """

    @pytest.mark.parametrize(
        ("flag", "expected"),
        [
            ("--names", ["p", "q"]),
            ("--tags", {"p", "q"}),
            ("--rest", ("p", "q")),
            ("--maybe", ["p", "q"]),
        ],
        ids=["list", "set", "variadic-tuple", "optional-list"],
    )
    def test_lone_expression_sets_the_whole_collection(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        flag: str,
        expected: object,
    ) -> None:
        """``--names '${other}'`` is the list ``other`` holds, as ``NAMES='${other}'`` and a file's are."""
        src = tmp_yaml(_LONE_EXPR_SOURCES)
        cfg = loader.load(_LoneExprCfg, files=[str(src)], argv=[flag, "${other}"], env={})
        assert getattr(cfg, flag.removeprefix("--")) == expected

    def test_lone_expression_sets_a_fixed_arity_whole(self, whole_value_arity_loader: ConfargLoader, tmp_yaml) -> None:
        """``--pair '${pair_src}'`` fills a ``tuple[str, str]`` in one token, as ``--pair '[...]'`` does."""
        src = tmp_yaml(_LONE_EXPR_PAIR_SOURCES)
        cfg = whole_value_arity_loader.load(_LoneExprPairCfg, files=[str(src)], argv=["--pair", "${pair_src}"], env={})
        assert cfg.pair == ("p", "q")

    @pytest.mark.parametrize("ldr", [ClickLoader(), TyperLoader()], ids=lambda ldr: ldr.id)
    def test_clicklike_decline_the_lone_expression_on_a_fixed_arity(self, ldr: ConfargLoader, tmp_yaml) -> None:
        """Click and typer bind the exact count, so the whole-value token is theirs to decline (approved divergence)."""
        src = tmp_yaml(_LONE_EXPR_PAIR_SOURCES)
        with pytest.raises(SystemExit):
            ldr.load(_LoneExprPairCfg, files=[str(src)], argv=["--pair", "${pair_src}"], env={})

    def test_the_cast_spells_it_on_every_front_end(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--pair.json '"${pair_src}"'`` is the spelling all five take."""
        src = tmp_yaml(_LONE_EXPR_PAIR_SOURCES)
        cfg = loader.load(_LoneExprPairCfg, files=[str(src)], argv=["--pair.json", '"${pair_src}"'], env={})
        assert cfg.pair == ("p", "q")

    def test_beside_another_token_it_is_an_item(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """``--names a '${other}'`` holds two items, the second the list ``other`` holds, which no ``str`` takes."""
        src = tmp_yaml(_LONE_EXPR_SOURCES)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("names[1]")):
            space_sep_loader.load(_LoneExprCfg, files=[str(src)], argv=["--names", "a", "${other}"], env={})

    def test_a_repeat_makes_it_an_item(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A second occurrence joins the run, so the lone token becomes the first of two items."""
        src = tmp_yaml(_LONE_EXPR_SOURCES)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("names[0]")):
            loader.load(_LoneExprCfg, files=[str(src)], argv=["--names", "${other}", "--names", "b"], env={})

    @pytest.mark.parametrize(
        ("token", "expected"),
        [("pre-${other[0]}", ["pre-p"]), ("$${other}", ["${other}"])],
        ids=["interpolation", "escape"],
    )
    def test_no_whole_expression_stays_an_item(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        token: str,
        expected: list[str],
    ) -> None:
        """An interpolation resolves to a string and an escape to its text: each is one item."""
        src = tmp_yaml(_LONE_EXPR_SOURCES)
        assert loader.load(_LoneExprCfg, files=[str(src)], argv=["--names", token], env={}).names == expected


@dataclass
class _ComputedLoneCfg:
    """Scalar-or-list unions and an optional list a lone computed token reaches, and the values it interpolates."""

    p: bool | list[str] = False
    q: int | list[int] | None = None
    xs: list[int] | None = None
    anys: list[Any] | None = None
    members: list[Literal["a-n"]] | None = None
    lit: Literal["a-n"] | list[Literal["a-n"]] = "a-n"
    name: str = "n"
    d: str = "0"
    e: str = "ne"


class TestALoneComputedTokenKeepsItsShapeContract:
    """A lone token holding ``${...}`` or ``$${...}`` keeps the shape the parser gave it, not its typing (BUG-366).

    The fallback to a one-item list and the none remedy are what the parser decided of a lone token,
    and resolution keeps them. The text resolution computes is a value, as
    at any field: an ``int`` refuses ``'80'``, and ``'none'`` is no none word.

    (docs-dev/architecture/cli-parsing/token-consumption.md#unions-with-sequence-variants)
    """

    @pytest.mark.parametrize(
        ("token", "expected"),
        [("hello", ["hello"]), ("a-${name}", ["a-n"]), ("$${x}", ["${x}"])],
        ids=["written", "interpolation", "escape"],
    )
    def test_no_scalar_variant_takes_it_so_it_is_one_item(
        self,
        loader: ConfargLoader,
        token: str,
        expected: list[str],
    ) -> None:
        """``--p 'a-${name}'`` builds ``['a-n']`` at ``bool | list[str]``, as ``--p hello`` builds ``['hello']``."""
        assert loader.load(_ComputedLoneCfg, argv=["--p", token], env={}).p == expected

    def test_computed_text_is_a_value_in_the_item(self, loader: ConfargLoader) -> None:
        """``--q '8${d}'`` is refused at ``int | list[int] | None``, as ``--n '8${d}'`` is at an ``int``."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("cannot coerce str '80' to int")):
            loader.load(_ComputedLoneCfg, argv=["--q", "8${d}"], env={})

    def test_computed_none_is_no_none_word(self, loader: ConfargLoader) -> None:
        """``--q 'no${e}'`` computes ``'none'``, a value, which nulls nothing."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("cannot coerce str 'none' to int")):
            loader.load(_ComputedLoneCfg, argv=["--q", "no${e}"], env={})

    @pytest.mark.parametrize(
        ("flag", "token"),
        [("--q", "abc"), ("--q", "a${d}"), ("--xs", "abc"), ("--xs", "a${d}")],
        ids=["union-written", "union-computed", "optional-list-written", "optional-list-computed"],
    )
    def test_a_lone_token_keeps_the_none_remedy(self, loader: ConfargLoader, flag: str, token: str) -> None:
        """A lone token could have been ``none``, computed or written: its refusal says how to spell ``None``."""
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=re.escape("To set this field to None, pass 'none'"),
        ):
            loader.load(_ComputedLoneCfg, argv=[flag, token], env={})

    def test_computed_text_reaches_an_any_item_as_str(self, loader: ConfargLoader) -> None:
        """``--anys 'a-${name}'`` builds ``['a-n']`` of a plain ``str``, as ``--anys hello`` does."""
        (item,) = loader.load(_ComputedLoneCfg, argv=["--anys", "a-${name}"], env={}).anys
        assert type(item) is str

    def test_computed_text_is_a_literal_member(self, loader: ConfargLoader) -> None:
        """``--members 'a-${name}'`` builds ``['a-n']``, as ``--members a-n`` does."""
        assert loader.load(_ComputedLoneCfg, argv=["--members", "a-${name}"], env={}).members == ["a-n"]

    def test_a_literal_scalar_variant_takes_computed_text(self, loader: ConfargLoader) -> None:
        """``--lit 'a-${name}'`` builds ``'a-n'`` at ``Literal['a-n'] | list[Literal['a-n']]``: the scalar wins."""
        assert loader.load(_ComputedLoneCfg, argv=["--lit", "a-${name}"], env={}).lit == "a-n"

    @pytest.mark.parametrize(
        ("flag", "message"),
        [
            ("--q", "Cannot coerce str 'a0' to int | list[int] | None"),
            ("--xs", "Cannot coerce str 'a0' to int"),
        ],
        ids=["union", "optional-list"],
    )
    def test_a_refusal_names_computed_text_str(self, loader: ConfargLoader, flag: str, message: str) -> None:
        """The text ``'a${d}'`` computes is named a ``str`` in the refusal, as a written token is."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape(message)):
            loader.load(_ComputedLoneCfg, argv=[flag, "a${d}"], env={})


class TestExpressionOverCliContract:
    """A config expression resolves against a CLI-overridden numeric field in every backend.

    Every front-end coerces the CLI value eagerly, so ``${base * 3}`` multiplies a number.
    """

    def test_expr_references_cli_number(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A CLI int override flows into a config expression and resolves to an int."""
        cfg = tmp_yaml("base: 10\nderived: '${base * 3}'\n")
        result = loader.load(_ExprConfig, argv=["--config", str(cfg), "--base", "8"], env={})
        assert result.base == 8
        assert result.derived == 24

    def test_relative_expr_in_a_file_reads_its_own_block(self, loader: ConfargLoader, tmp_yaml) -> None:
        """${.base} is the block's own base, never the same-named field at the root."""
        cfg = tmp_yaml("base: 99\nblock:\n  base: 10\n  derived: '${.base * 3}'\n")
        result = loader.load(_NestedExprConfig, argv=["--config", str(cfg), "--block.base", "8"], env={})
        assert result.block.derived == 24

    def test_relative_expr_from_the_cli_is_anchored_where_it_lands(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A flag has no writing file, so its dots count from the path it is set at."""
        cfg = tmp_yaml("base: 99\nblock:\n  base: 10\n  derived: 0\n")
        result = loader.load(
            _NestedExprConfig,
            argv=["--config", str(cfg), "--block.derived", "${.base * 3}"],
            env={},
        )
        assert result.block.derived == 30


class _RefPt(NamedTuple):
    x: int = 1
    y: int = 2


@dataclass
class _RefsAPosition:
    """A namedtuple whose default disagrees with its class's, and a field reading one of its positions."""

    pt: _RefPt = _RefPt(5, 6)  # noqa: RUF009  # an immutable default that disagrees with the class's
    m: int = 0


class TestAReferenceReadsAPositionByEitherSpellingContract:
    """A reference reads a namedtuple's position by name or index, whatever form the data holds it in (BUG-372)."""

    @pytest.mark.parametrize("reference", ["${pt.y}", "${pt[1]}", "${pt[-1]}"])
    @pytest.mark.parametrize("patch", [[], ["--pt.x", "3"], ["--pt.0", "3"]], ids=["untouched", "by-name", "by-index"])
    def test_every_spelling_reads_the_position(self, loader: ConfargLoader, reference: str, patch: list[str]) -> None:
        """The default is laid as the positional list, a write by name keys the node: neither decides the spelling."""
        cfg = loader.load(_RefsAPosition, argv=["--m", reference, *patch], env={})
        assert cfg.m == cfg.pt.y == 6


@dataclass
class _CastExprCfg:
    """A union a scalar cast pins, an ``Any`` one pins, a value its expressions read, and a field reading the cast."""

    f: int | str = 0
    g: Any = None
    x: int = 7
    r: str = ""


def _cast_spelling(
    channel: str,
    at: str,
    value: str,
    *,
    then: tuple[str, str] | None = None,
    tmp_yaml: Callable[..., Path],
) -> confarg.MergeOptions:
    """Return the ``load()`` arguments setting *at*, a path and its cast as ``f.int``, in a file, on argv or in the env.

    *then* is a path and a value set after the cast on the same channel, in a second file for the file channel: one
    file cannot spell a key both as a cast and as a dict. A file is written as JSON flow text, which YAML reads.
    """
    path, _, cast = at.rpartition(".")
    if channel == "file":
        cast_file = tmp_yaml(json.dumps({path: {"__cast__": cast, "__value__": value}}), "cast.yaml")
        argv = ["--config", str(cast_file)]
        if then is not None:
            *parents, leaf = then[0].split(".")
            node: dict[str, Any] = {leaf: then[1]}
            for parent in reversed(parents):
                node = {parent: node}
            argv += ["--config", str(tmp_yaml(json.dumps(node), "then.yaml"))]
        return {"argv": argv, "env": {}}
    if channel == "argv":
        return {"argv": [f"--{path}.{cast}", value, *(() if then is None else (f"--{then[0]}", then[1]))], "env": {}}
    env = {f"APP_{path.upper()}__{cast.upper()}": value}
    if then is not None:
        env[f"APP_{then[0].upper().replace('.', '__')}"] = then[1]
    return {"argv": [], "env": env, "env_prefix": "APP_"}


@pytest.mark.parametrize("channel", ["file", "argv", "env"])
class TestCastResolvesItsExpressionContract:
    """A scalar cast's value resolves before the cast applies, in a file, on argv and in the environment (BUG-327)."""

    @pytest.mark.parametrize(
        ("spelling", "expected"),
        [
            pytest.param(("f.str", "at ${x}"), "at 7", id="interpolation"),
            pytest.param(("f.str", "at $${x}"), "at ${x}", id="escape"),
            pytest.param(("f.int", "${x}"), 7, id="whole-expression"),
            pytest.param(("f.int", "1${x}"), 17, id="computed-text-is-parsed"),
        ],
    )
    def test_cast_value_resolves(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        channel: str,
        spelling: tuple[str, str],
        expected: object,
    ) -> None:
        """``{__cast__: str, __value__: 'at ${x}'}``, ``--f.str 'at ${x}'`` and ``APP_F__STR`` all build ``'at 7'``."""
        cfg = loader.load(_CastExprCfg, **_cast_spelling(channel, *spelling, tmp_yaml=tmp_yaml))
        assert cfg.f == expected
        assert type(cfg.f) is type(expected)

    def test_a_result_the_cast_does_not_hold_is_refused(self, loader: ConfargLoader, tmp_yaml, channel: str) -> None:
        """``--f.str '${x}'`` resolves to the int 7, which a ``str`` cast refuses as a ``str`` field does."""
        with pytest.raises(TypeCoercionError, match=r"Cannot coerce int 7 to str at 'f'"):
            loader.load(_CastExprCfg, **_cast_spelling(channel, "f.str", "${x}", tmp_yaml=tmp_yaml))

    def test_a_path_written_below_a_cast_replaces_it(self, loader: ConfargLoader, tmp_yaml, channel: str) -> None:
        """``--a.str x --a.k 1`` builds ``{'k': '1'}``: a cast is a value, which a deeper write replaces."""
        options = _cast_spelling(channel, "a.str", "x", then=("a.k", "1"), tmp_yaml=tmp_yaml)
        cfg = loader.load(_EnvCastCfg, **options)
        assert cfg.a == {"k": "1"}

    def test_a_reference_reads_the_cast_as_built(self, loader: ConfargLoader, tmp_yaml, channel: str) -> None:
        """``${f}`` reads what the cast builds, never the cast itself."""
        options = _cast_spelling(channel, "f.int", "5", then=("r", "v${f + 1}"), tmp_yaml=tmp_yaml)
        cfg = loader.load(_CastExprCfg, **options)
        assert cfg.r == "v6"

    def test_a_reference_to_a_cast_warns_once_at_the_cast(self, loader: ConfargLoader, tmp_yaml, channel: str) -> None:
        """``--g.float 1e999 --r 'v${g}'`` warns of the ``inf`` once, at ``g``: the reading builds the cast quietly."""
        options = _cast_spelling(channel, "g.float", "1e999", then=("r", "v${g}"), tmp_yaml=tmp_yaml)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            cfg = loader.load(_CastExprCfg, **options)
        assert cfg.r == "vinf"
        messages = [str(w.message) for w in caught if issubclass(w.category, ConfargWarning)]
        assert len(messages) == 1, messages
        assert "at 'g'" in messages[0]


@dataclass
class _KeyNamed:
    """An entry that names itself after the key it is filed under."""

    name: str


@dataclass
class _KeyNamedRegistry:
    """A dict of entries, each one's ``name`` free to read its key with ``${key(.)}``."""

    foo: dict[str, _KeyNamed] = dataclasses_field(default_factory=dict)


class TestKeyOfAPositionContract:
    """``${key(.)}`` reads the key a value is filed under, from every channel and front-end."""

    def test_from_a_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Each entry is named after its key; an entry writing its name keeps it."""
        cfg = tmp_yaml("foo:\n  web:\n    name: ${key(.)}\n  db:\n    name: ${key(.)}\n  x:\n    name: api\n")
        result = loader.load(_KeyNamedRegistry, argv=["--config", str(cfg)], env={})
        assert result.foo == {"web": _KeyNamed("web"), "db": _KeyNamed("db"), "x": _KeyNamed("api")}

    def test_from_the_cli(self, loader: ConfargLoader) -> None:
        """A flag's dot counts from the path it is set at."""
        result = loader.load(_KeyNamedRegistry, argv=["--foo.api.name", "${key(.)}"], env={})
        assert result.foo == {"api": _KeyNamed("api")}

    def test_from_the_env(self, loader: ConfargLoader) -> None:
        """A variable's dot counts from the path it spells."""
        result = loader.load(_KeyNamedRegistry, argv=[], env={"APP_FOO__API__NAME": "${key(.)}"}, env_prefix="APP_")
        assert result.foo == {"api": _KeyNamed("api")}


@dataclass
class _ClassPort:
    """A struct value of a dict keyed by classes."""

    port: int = 0


@dataclass
class _ClassKeyed:
    """Dicts keyed by classes, of a leaf, a list and a struct, beside one whose key type also reads text."""

    w: dict[type[Exception], int] = dataclasses_field(default_factory=dict)
    ls: dict[type[Exception], list[int]] = dataclasses_field(default_factory=dict)
    s: dict[type[Exception], _ClassPort] = dataclasses_field(default_factory=dict)
    u: dict[type[Exception] | str, int] = dataclasses_field(default_factory=dict)


class TestClassKeyedDictContract:
    """A dict keyed by classes is set whole on argv and in the environment, and read alike everywhere (FEAT-73)."""

    def test_from_a_whole_value_flag(self, loader: ConfargLoader) -> None:
        """The JSON object's keys are dotted paths, each read as the class it names."""
        result = loader.load(_ClassKeyed, argv=["--w", '{"json.JSONDecodeError": 1, "builtins.KeyError": 2}'], env={})
        assert result.w == {json.JSONDecodeError: 1, KeyError: 2}

    def test_from_a_whole_value_variable(self, loader: ConfargLoader) -> None:
        """The variable's value is read as the flag's is."""
        env = {"APP_W": '{"json.JSONDecodeError": 1}'}
        assert loader.load(_ClassKeyed, argv=[], env=env, env_prefix="APP_").w == {json.JSONDecodeError: 1}

    def test_a_file_and_a_flag_meet_at_one_class(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The flag's path to the class the file's re-export names is the same key."""
        cfg = tmp_yaml("w: {json.JSONDecodeError: 1, builtins.KeyError: 2}\n")
        argv = ["--config", str(cfg), "--w", '{"json.decoder.JSONDecodeError": 9}']
        assert loader.load(_ClassKeyed, argv=argv, env={}).w == {json.JSONDecodeError: 9, KeyError: 2}

    @pytest.mark.parametrize(
        ("argv", "whole"),
        [
            pytest.param(["--w.json.JSONDecodeError", "1"], "w", id="a-path"),
            pytest.param(["--w.json", "1"], "w", id="a-cast-word-is-a-key"),
            pytest.param(["--w.json.JSONDecodeError-"], "w", id="a-delete"),
            pytest.param(["--ls.json.JSONDecodeError+", "1"], "ls", id="an-append"),
            pytest.param(["--s.json.JSONDecodeError.port", "1"], "s", id="a-field-of-the-value"),
        ],
    )
    def test_a_key_flag_is_refused_with_the_whole_value(
        self,
        loader: ConfargLoader,
        argv: list[str],
        whole: str,
    ) -> None:
        """No segment is a key: the refusal shows the flag that sets the dict whole, with a placeholder key.

        The segments cannot tell a class path from a path and a field of its value, so none is shown as the key.
        """
        with pytest.raises(UnknownArgumentError) as exc_info:
            loader.load(_ClassKeyed, argv=argv, env={})
        assert str(exc_info.value) == (
            f"Unknown argument: {argv[0]!r} ('{whole}' is a dict keyed by classes, each key a class's whole dotted"
            f""" path: set the dict whole, --{whole} '{{"<module>.<Class>": ...}}')"""
        )

    @pytest.mark.parametrize(
        ("variable", "whole"),
        [
            pytest.param("APP_W__JSON.JSONDECODEERROR", "W", id="a-path"),
            pytest.param("APP_W__JSON", "W", id="a-cast-word-is-a-key"),
            pytest.param("APP_W__X__STR", "W", id="a-cast-below-a-key"),
            pytest.param("APP_W__JSON.JSONDECODEERROR-", "W", id="a-delete"),
            pytest.param("APP_LS__JSON.JSONDECODEERROR+", "LS", id="an-append"),
            pytest.param("APP_S__JSON.JSONDECODEERROR__PORT", "S", id="a-field-of-the-value"),
        ],
    )
    def test_a_key_variable_is_refused_with_the_whole_value(
        self,
        loader: ConfargLoader,
        variable: str,
        whole: str,
    ) -> None:
        """The channel lowercases a key, where a class path holds case: the refusal shows the dict's variable."""
        with pytest.raises(ConfargError) as exc_info:
            loader.load(_ClassKeyed, argv=[], env={variable: "1"}, env_prefix="APP_")
        assert str(exc_info.value) == (
            f"Environment variable {variable!r} has no matching field ('{whole.lower()}' is a dict keyed by classes,"
            " each key a class's whole dotted path: set the dict whole,"
            f""" APP_{whole}='{{"<module>.<Class>": ...}}')."""
        )

    def test_a_key_type_that_reads_text_takes_a_key_flag(self, loader: ConfargLoader) -> None:
        """Beside ``str`` a segment is a key, the text a class path does not take."""
        assert loader.load(_ClassKeyed, argv=["--u.other", "1"], env={}).u == {"other": 1}


# ---------------------------------------------------------------------------
# Expressions into value-restricted and registered-leaf fields
# ---------------------------------------------------------------------------


class _Colour(Enum):
    """Enum whose members double as the values an expression may resolve to."""

    RED = "red"
    BLUE = "blue"


@dataclass
class _ChoiceConfig:
    """Config pairing a free-form ``name`` with domain-restricted ``lit`` / ``colour``."""

    name: str = "a"
    lit: Literal["a", "b"] = "a"
    colour: _Colour = _Colour.RED


@dataclass
class _LeafConfig:
    """Config whose ``log`` is a registered leaf type (``Path``) fed by an expression."""

    base: str = "/app"
    log: Path = dataclasses.field(default_factory=lambda: Path("."))


class TestExpressionIntoRestrictedFieldContract:
    """A ``${...}`` token reaches a Literal/Enum field through every front-end.

    An expression's value is unknown until ``resolve_expressions`` runs, so the domain
    check belongs to ``build()``, not to a host's ``choices``.
    """

    @pytest.fixture(autouse=True, params=[False, True], ids=["pydantic-absent", "pydantic-imported"])
    def _pydantic_imported(self, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
        """Run each case with pydantic out of ``sys.modules`` and in it.

        An application importing pydantic anywhere is enough for cyclopts to re-validate
        a converted value through it, past the gate (BUG-353).
        """
        if request.param:
            import pydantic  # noqa: PLC0415  # only this parameter wants it loaded

            monkeypatch.setitem(sys.modules, "pydantic", pydantic)
        else:
            monkeypatch.delitem(sys.modules, "pydantic", raising=False)

    def test_expr_into_literal_field(self, loader: ConfargLoader) -> None:
        """An expression naming another field resolves into a Literal field."""
        cfg = loader.load(_ChoiceConfig, argv=["--name", "b", "--lit", "${name}"], env={})
        assert cfg.lit == "b"

    def test_expr_into_enum_field(self, loader: ConfargLoader) -> None:
        """An expression naming another field resolves into an Enum field."""
        cfg = loader.load(_ChoiceConfig, argv=["--name", "blue", "--colour", "${name}"], env={})
        assert cfg.colour is _Colour.BLUE

    def test_expr_resolving_outside_domain_fails_in_build(self, loader: ConfargLoader) -> None:
        """Deferred, not dropped: an expression resolving off-domain still fails, in build()."""
        with pytest.raises(TypeCoercionError, match="Literal"):
            loader.load(_ChoiceConfig, argv=["--name", "zz", "--lit", "${name}"], env={})

    def test_expr_into_registered_leaf_field(self, loader: ConfargLoader) -> None:
        """An expression survives eager coercion to a registered leaf type (``Path``).

        ``Path("${base}/logs")`` coerces, and ``resolve_expressions`` scans ``str`` leaves
        only, so ``_try_coerce`` keeps an expression a string rather than a literal
        ``${base}/logs`` path.
        """
        cfg = loader.load(_LeafConfig, argv=["--base", "/app", "--log", "${base}/logs"], env={})
        assert cfg.log == Path("/app/logs")

    def test_registered_leaf_expr_matches_config_file_channel(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The CLI, env and config-file channels agree on a leaf-typed expression."""
        cfg_file = tmp_yaml("""
base: /app
log: '${base}/logs'
""")
        from_file = loader.load(_LeafConfig, argv=["--config", str(cfg_file)], env={})
        from_env = loader.load(_LeafConfig, argv=[], env={"X_BASE": "/app", "X_LOG": "${base}/logs"}, env_prefix="X_")
        from_cli = loader.load(_LeafConfig, argv=["--base", "/app", "--log", "${base}/logs"], env={})
        assert from_file.log == from_env.log == from_cli.log == Path("/app/logs")


class _Level(IntEnum):
    """An enum an expression computes with, spelled by name or by value."""

    LOW = 1


@dataclass
class _TypedLeaves:
    """Enum and registered leaves an expression reads, and the fields it writes them to."""

    p: Path = Path("/a")
    colour: _Colour = _Colour.RED
    level: _Level = _Level.LOW
    tag: str = ""
    copy: str = ""
    low: bool = False
    sub: Path = Path()


@dataclass
class _LiteralLeaves:
    """A registered leaf set to the literal an escape resolves to, and the fields an expression writes it to."""

    p: Path = Path()
    home: Path = Path("${HOME}")
    sub: Path = Path()
    same: bool = False


@dataclass
class _UnionLeaves:
    """A union leaf an expression compares with an Enum field, and one only the str variant takes."""

    a: str | _Colour = "x"
    b: _Colour = _Colour.RED
    t: str | _Colour = "x"
    same: bool = False
    text: str = ""


@dataclass
class _NumberLeaves:
    """Numbers an expression reads: a float, a float beside text, and a token each union converts."""

    f: float = 0.0
    g: float | str = ""
    x: int | str = ""
    b: bool | str = ""
    rf: str = ""
    rg: str = ""
    rx: Any = None
    rb: Any = None


@dataclass
class _Spot:
    """A registered leaf, built from one value or, under a class key, from its fields."""

    x: int = 0


@dataclass
class _TaggedLeaf:
    """A registered leaf an expression reads, spelled by its class key, and the fields it writes it to."""

    spot: _Spot | None = None
    other: _Spot | None = None
    label: str = ""
    same: bool = False


_NUMBER_LEAF_EXPRESSIONS = {"--rf": "${str(f)}", "--rg": "${str(g)}", "--rx": "${x}", "--rb": "${b}"}

_TYPED_LEAF_EXPRESSIONS = {"tag": "${colour}@${p}", "copy": "${colour}", "low": "${level == 1}", "sub": "${p / 'sub'}"}


class TestTypedLeafReadContract:
    """An expression reads an Enum or registered leaf as its object, whichever channel wrote it (BUG-246).

    Each source spells the leaves differently, the enums by name or by value; every one reads
    the same object, and writes its dump form, never ``str()``.
    """

    @pytest.mark.parametrize("source", ["default", "argv", "env", "file"])
    def test_every_channel_reads_the_same_object(self, loader: ConfargLoader, tmp_yaml, source: str) -> None:
        """The enum spelled ``RED`` or ``red``, ``LOW`` or ``1``, reads as its member; a path as its object."""
        exprs = {f"--{k}": v for k, v in _TYPED_LEAF_EXPRESSIONS.items()}
        argv = [token for pair in exprs.items() for token in pair]
        env: dict[str, str] = {}
        if source == "argv":
            argv += ["--p", "/b", "--colour", "RED", "--level", "1"]
        elif source == "env":
            env = {"X_P": "/b", "X_COLOUR": "red", "X_LEVEL": "LOW"}
        elif source == "file":
            argv += ["--config", str(tmp_yaml("p: /b\ncolour: RED\nlevel: 1\n"))]
        cfg = loader.load(_TypedLeaves, argv=argv, env=env, env_prefix="X_")
        where = "/a" if source == "default" else "/b"
        assert (cfg.tag, cfg.copy, cfg.low, cfg.sub) == (f"red@{where}", "red", True, Path(where) / "sub")

    @pytest.mark.parametrize("source", ["argv", "env", "file"])
    def test_an_escaped_literal_reads_as_the_object(self, loader: ConfargLoader, tmp_yaml, source: str) -> None:
        """`$${HOME}` builds `Path('${HOME}')`, and an expression reads that `Path`, not its text (BUG-310)."""
        argv = ["--same", "${p == home}", "--sub", "${p / 'a'}"]
        env: dict[str, str] = {}
        if source == "argv":
            argv += ["--p", "$${HOME}"]
        elif source == "env":
            env = {"X_P": "$${HOME}"}
        else:
            argv += ["--config", str(tmp_yaml("p: '$${HOME}'\n"))]
        cfg = loader.load(_LiteralLeaves, argv=argv, env=env, env_prefix="X_")
        assert (cfg.p, cfg.same, cfg.sub) == (Path("${HOME}"), True, Path("${HOME}") / "a")

    def test_merge_holds_the_tokens_as_written(self, loader: ConfargLoader) -> None:
        """``merge()`` keeps what was typed, as it keeps a file's string; ``build()`` reads the object."""
        merged = loader.merge(_TypedLeaves, argv=["--p", "/b", "--colour", "RED", "--level", "1"], env={})
        assert (merged["p"], merged["colour"], merged["level"]) == ("/b", "RED", "1")

    @pytest.mark.parametrize("source", ["argv", "env", "file"])
    def test_a_union_leaf_reads_as_the_object_construction_builds(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        source: str,
    ) -> None:
        """A union's leaf reads as the variant construction picks, so `${a == b}` is the built `a == b` (BUG-230).

        `str | _Colour` builds the member from `red` on every channel, and the expression reads
        that member; `hello`, which only the str variant takes, reads as the text.
        """
        argv = ["--same", "${a == b}", "--text", "${t}"]
        env: dict[str, str] = {}
        if source == "argv":
            argv += ["--a", "red", "--t", "hello"]
        elif source == "env":
            env = {"X_A": "red", "X_T": "hello"}
        else:
            argv += ["--config", str(tmp_yaml("a: red\nt: hello\n"))]
        cfg = loader.load(_UnionLeaves, argv=argv, env=env, env_prefix="X_")
        assert cfg.a is _Colour.RED
        assert (cfg.same, cfg.text) == (True, "hello")

    @pytest.mark.parametrize("source", ["argv", "env", "file"])
    def test_a_number_reads_as_the_value_construction_builds(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        source: str,
    ) -> None:
        """`${f}` is the built `f`, whichever channel spelled it (BUG-154).

        A file's `1` builds `1.0` at a `float` field and at the `float` of `float | str`, so it
        reads `1.0`, as the token does; a union's token reads as the number or bool it builds,
        not as its text.
        """
        argv = [token for pair in _NUMBER_LEAF_EXPRESSIONS.items() for token in pair]
        env: dict[str, str] = {}
        if source == "argv":
            argv += ["--f", "1", "--g", "1", "--x", "5", "--b", "yes"]
        elif source == "env":
            env = {"X_F": "1", "X_G": "1", "X_X": "5", "X_B": "yes"}
        else:
            argv += ["--config", str(tmp_yaml("f: 1\ng: 1\nx: 5\nb: true\n"))]
        cfg = loader.load(_NumberLeaves, argv=argv, env=env, env_prefix="X_")
        assert (cfg.f, cfg.g, cfg.x, cfg.b) == (1.0, 1.0, 5, True)
        assert (cfg.rf, cfg.rg, cfg.rx, cfg.rb) == ("1.0", "1.0", 5, True)

    @pytest.mark.parametrize("source", ["argv", "env", "file"])
    def test_a_tagged_leaf_reads_as_the_object_it_builds(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        source: str,
        leaf_registry: None,
    ) -> None:
        """A registered leaf spelled by its class key and fields reads as the leaf, as its value does (BUG-283).

        `${spot}` reads the `_Spot` the tag builds, so it interpolates as its dump form and
        compares equal to the same leaf spelled `3`, whichever channel wrote the fields.
        """
        confarg.register_leaf_type(_Spot, lambda v: _Spot(int(v)), serialize=lambda s: str(s.x))
        tag = f"{__name__}._Spot"
        argv = ["--label", "at ${spot}", "--same", "${spot == other}", "--other", "3"]
        env: dict[str, str] = {}
        if source == "argv":
            argv += ["--spot.class", tag, "--spot.x", "3"]
        elif source == "env":
            env = {"X_SPOT__CLASS": tag, "X_SPOT__X": "3"}
        else:
            argv += ["--config", str(tmp_yaml(f"spot:\n  class: {tag}\n  x: 3\n"))]
        cfg = loader.load(_TaggedLeaf, argv=argv, env=env, env_prefix="X_")
        assert (cfg.spot, cfg.label, cfg.same) == (_Spot(3), "at 3", True)


# ---------------------------------------------------------------------------
# Callable bind over a class instance's __call__ parameter
# ---------------------------------------------------------------------------


class _Greeter:
    """Callable instance: ``greeting`` is a constructor kwarg, ``punct`` a __call__ argument."""

    def __init__(self, greeting: str) -> None:
        self.greeting = greeting

    def __call__(self, name: str, punct: str) -> str:
        return f"{self.greeting}, {name}{punct}"


@dataclass
class _CallableConfig:
    """Config with a single callable field."""

    fn: Callable[[str], str]


@dataclass
class _CallableItems:
    """Config holding callable-field structs in a list."""

    items: list[_CallableConfig] = dataclasses_field(default_factory=list)


@dataclass
class _CallableTable:
    """Config holding callables in a dict."""

    table: dict[str, Callable[[str], str]] = dataclasses_field(default_factory=dict)


@dataclass
class _OptCallableConfig:
    """Config whose callable field is optional: optionality is not a statement about syntax."""

    fn: Callable[[str], str] | None = None


def _handler_declaring_self(self: str, event: str) -> str:
    """A module-level function whose first parameter happens to be named ``self``."""
    return f"{self}:{event}"


class _ReceiverNamedThis:
    """An instance method whose receiver is not spelled ``self``."""

    def act(this, x: int) -> int:
        return x


class TestCallableBindContract:
    """``bind:`` over a ``class:`` spec partially applies the instance's ``__call__``, everywhere (FEAT-30).

    The inner spec's keys (``--field.bind.class``, ``--field.bind.<ctor arg>``) build the
    instance, and the outer arguments (``--field.args.<param>``) are applied to its ``__call__``.
    """

    def test_bind_call_param(self, loader: ConfargLoader) -> None:
        """A class chosen via .bind.class binds a __call__ param through --field.args.<param>."""
        cfg = loader.load(
            _CallableConfig,
            argv=["--fn.bind.class", f"{__name__}._Greeter", "--fn.bind.greeting", "Hi", "--fn.args.punct", "!"],
            env={},
        )
        assert cfg.fn("world") == "Hi, world!"


def _kind_of(x):  # the parameter no annotation types is the subject
    """Name the class of what an unannotated parameter receives."""
    return type(x).__name__


@dataclass
class _AnyAndCallable:
    """Config holding a ``call:``'s value and a ``bind:``'s partial."""

    value: Any = None
    f: Callable[[], str] | None = None


class TestAnUnannotatedArgumentContract:
    """An argument no annotation types receives the token's text, as an ``Any`` field does, everywhere (BUG-308)."""

    @pytest.mark.parametrize("opener", ["call", "bind"])
    def test_an_unannotated_parameter_receives_a_str(self, loader: ConfargLoader, opener: str) -> None:
        """Under ``call:`` and ``bind:`` alike, the callee sees a ``str``, never the argv token."""
        field = "value" if opener == "call" else "f"
        argv = [f"--{field}.{opener}", f"{__name__}._kind_of", f"--{field}.args.x", "5"]
        cfg = loader.load(_AnyAndCallable, argv=argv, env={})
        assert (cfg.value if opener == "call" else cfg.f()) == "str"

    def test_an_unannotated_parameter_receives_a_str_from_the_environment(self, loader: ConfargLoader) -> None:
        """A variable's text reaches the callee as a ``str`` too."""
        env = {"APP__VALUE__CALL": f"{__name__}._kind_of", "APP__VALUE__ARGS__X": "5"}
        assert loader.load(_AnyAndCallable, argv=[], env=env, env_prefix="APP").value == "str"

    def test_a_target_with_no_signature_is_refused_naming_the_str(self, loader: ConfargLoader) -> None:
        """A C function refusing the text names it as the ``str`` it is, not as an internal class."""
        argv = ["--value.call", "math.pow", "--value.args.x", "5", "--value.args.y", "2"]
        with pytest.raises(TypeCoercionError, match=r"must be real number, not str$"):
            loader.load(_AnyAndCallable, argv=argv, env={})

    @pytest.mark.parametrize(
        ("target", "argument"),
        [
            pytest.param("_kind_of", "x", id="unannotated"),
            pytest.param("_kinds_of", "kwargs.extra", id="kwargs-extra"),
        ],
    )
    def test_a_cast_below_an_untyped_argument_casts_it(self, loader: ConfargLoader, target: str, argument: str) -> None:
        """``--value.args.x.int 5`` casts, as ``--a.int 5`` does on an ``Any`` field and ``__cast__`` does in a file."""
        argv = ["--value.call", f"{__name__}.{target}", f"--value.args.{argument}.int", "5"]
        assert loader.load(_AnyAndCallable, argv=argv, env={}).value == "int"

    def test_a_key_below_an_untyped_argument_nests(self, loader: ConfargLoader) -> None:
        """A key below the argument is a dict's, as below an ``Any`` field."""
        argv = ["--f.bind", f"{__name__}._value_of", "--f.args.x.a.b", "1"]
        cfg = loader.load(_AnyAndCallable, argv=argv, env={})
        assert cfg.f is not None
        assert cfg.f() == {"a": {"b": "1"}}


def _kinds_of(**kwargs):  # the extra keys **kwargs takes are the subject
    """Name the class of the one value ``**kwargs`` receives."""
    (value,) = kwargs.values()
    return type(value).__name__


def _with_extras(a: int, **kwargs: int) -> tuple[int, dict[str, int]]:
    return a, kwargs


def _summed(*xs: int) -> int:
    return sum(xs)


class _Extras:
    def __init__(self, a: int, **kwargs: int) -> None:
        self.a, self.kwargs = a, kwargs


@dataclass
class _VariadicHolder:
    value: Any = None
    f: Callable[..., Any] | None = None
    obj: _Extras | None = None


class TestAVariadicParameterIsAMemberContract:
    """``*args`` and ``**kwargs`` are members named by their parameter under ``args`` too, typed (FEAT-58, BUG-240)."""

    @pytest.mark.parametrize("opener", ["bind", "call"])
    def test_a_var_keyword_value_is_typed_by_its_annotation(self, loader: ConfargLoader, opener: str) -> None:
        """``--f.args.kwargs.b 2`` reaches ``**kwargs: int`` as an int, on every front-end."""
        field = "value" if opener == "call" else "f"
        argv = [f"--{field}.{opener}", f"{__name__}._with_extras", f"--{field}.args.a", "1"]
        argv += [f"--{field}.args.kwargs.b", "2"]
        cfg = loader.load(_VariadicHolder, argv=argv, env={})
        assert cfg.f is not None or opener == "call"
        assert (cfg.value if opener == "call" else cfg.f()) == (1, {"b": 2})

    def test_a_var_keyword_value_is_typed_from_the_environment(self, loader: ConfargLoader) -> None:
        """A variable below the ``**kwargs`` member is typed as a flag is."""
        env = {"APP__VALUE__CALL": f"{__name__}._with_extras", "APP__VALUE__ARGS__A": "1"}
        env["APP__VALUE__ARGS__KWARGS__B"] = "2"
        assert loader.load(_VariadicHolder, argv=[], env=env, env_prefix="APP").value == (1, {"b": 2})

    def test_a_var_keyword_value_its_annotation_refuses_is_refused(self, loader: ConfargLoader) -> None:
        """The text never reaches the callee as a ``str``: the annotation refuses it, naming its path."""
        argv = ["--value.call", f"{__name__}._with_extras", "--value.args.a", "1", "--value.args.kwargs.b", "x"]
        with pytest.raises(TypeCoercionError, match=r"Cannot coerce str 'x' to int at 'value\.args\.kwargs\.b'"):
            loader.load(_VariadicHolder, argv=argv, env={})

    def test_an_extra_key_beside_the_parameters_is_refused(self, loader: ConfargLoader) -> None:
        """A key no parameter names is no argument, whatever the target takes by ``**kwargs``."""
        argv = ["--value.call", f"{__name__}._with_extras", "--value.args.a", "1", "--value.args.b", "2"]
        with pytest.raises(ConfargError, match=r"value\.args\.b"):
            loader.load(_VariadicHolder, argv=argv, env={})

    def test_a_var_positional_is_a_list_member(self, loader: ConfargLoader) -> None:
        """``--f.args.xs '[1, 2]'`` fills ``*xs`` as the struct route fills its ``*args`` (BUG-240)."""
        argv = ["--f.bind", f"{__name__}._summed", "--f.args.xs", "[1, 2]"]
        cfg = loader.load(_VariadicHolder, argv=argv, env={})
        assert cfg.f is not None
        assert cfg.f() == 3

    def test_both_routes_spell_a_signature_alike(self, loader: ConfargLoader) -> None:
        """A struct's ``**kwargs`` and a target's are set by the same path below their member."""
        argv = ["--obj.a", "1", "--obj.kwargs.b", "2", "--value.call", f"{__name__}._Extras"]
        argv += ["--value.args.a", "1", "--value.args.kwargs.b", "2"]
        cfg = loader.load(_VariadicHolder, argv=argv, env={})
        assert cfg.obj is not None
        assert vars(cfg.obj) == vars(cfg.value) == {"a": 1, "kwargs": {"b": 2}}

    def test_both_routes_register_their_variadic_members(self, populating_loader: ConfargLoader) -> None:
        """``--help`` lists a struct's ``**kwargs`` and a target's ``*args`` and ``**kwargs``, as argv sets them."""
        argv = ["--f.bind", f"{__name__}._summed", "--value.call", f"{__name__}._with_extras"]
        flags = populating_loader.registered_flags(_VariadicHolder, argv=argv)
        assert flags is not None
        assert {"obj.kwargs", "f.args.xs", "value.args.kwargs"} <= set(flags)


def _value_of(x):  # the parameter no annotation types is the subject
    """Return what an unannotated parameter receives."""
    return x


def _union_add(x: int, y: int) -> int:  # a target with a dotted path of its own
    """A target with an argument to bind."""
    return x + y


def _union_double(x: int) -> int:
    """A function a bare path names."""
    return 2 * x


def _union_make_double() -> Callable[[int], int]:
    """A factory returning a callable."""
    return _union_double


class _UnionScale:
    """A callable instance built from a field."""

    def __init__(self, factor: int) -> None:
        self.factor = factor

    def __call__(self, x: int) -> int:
        return x * self.factor


@dataclass
class _UnionLevel:
    """The struct variant beside the Callable."""

    level: int = 0


@dataclass
class _CallableOrLevelCfg:
    """A Callable beside a struct variant."""

    f: Callable[[int], int] | _UnionLevel = dataclasses_field(default_factory=_UnionLevel)


_SPECS_BESIDE_A_STRUCT = {
    "path": ([("f", f"{__name__}._union_double")], 8),
    "bind": ([("f.bind", f"{__name__}._union_add"), ("f.args.y", "3")], 7),
    "shorthand": ([("f", f"{__name__}._union_add"), ("f.args.y", "3")], 7),
    "class": ([("f.class", f"{__name__}._UnionScale"), ("f.factor", "3")], 12),
    "call": ([("f.call", f"{__name__}._union_make_double")], 8),
}


class TestCallableBesideAnotherVariantContract:
    """A Callable beside a struct variant is built from every channel's spelling of a spec (BUG-234).

    Construction reads the spec as the Callable's, not as the struct variant's tag nor as a scalar.
    """

    @pytest.mark.parametrize("source", ["argv", "env", "file"])
    @pytest.mark.parametrize("spec", list(_SPECS_BESIDE_A_STRUCT))
    def test_every_spelling_builds_the_callable(self, loader: ConfargLoader, tmp_json, source: str, spec: str) -> None:
        """A path, a bind and its args, a shorthand with args, a class and its field, and a call."""
        pairs, expected = _SPECS_BESIDE_A_STRUCT[spec]
        argv: list[str] = []
        env: dict[str, str] = {}
        if source == "argv":
            argv = [token for key, value in pairs for token in (f"--{key}", value)]
        elif source == "env":
            env = {"X_" + key.upper().replace(".", "__"): value for key, value in pairs}
        else:
            doc: dict[str, Any] = {}
            for key, value in pairs:
                node = doc
                *parents, leaf = key.split(".")
                for part in parents:
                    child = node.get(part)
                    if not isinstance(child, dict):
                        opened: dict[str, Any] = {"bind": child} if isinstance(child, str) else {}
                        child = node[part] = opened
                    node = child
                node[leaf] = int(value) if value.isdigit() else value
            argv = ["--config", str(tmp_json(json.dumps(doc)))]
        cfg = loader.load(_CallableOrLevelCfg, argv=argv, env=env, env_prefix="X_")
        assert cfg.f(4) == expected

    def test_the_struct_variant_still_reads_its_fields(self, loader: ConfargLoader) -> None:
        """`--f.level 2` builds the struct variant, as before."""
        assert loader.load(_CallableOrLevelCfg, argv=["--f.level", "2"], env={}).f == _UnionLevel(2)


@dataclass
class _UnionHook:
    """A struct variant owning an opener's name: ``bind`` alone is its data."""

    bind: str = ""


@dataclass
class _CallableBesideOthersCfg:
    """A Callable beside text, and beside a struct variant owning ``bind``."""

    s: Callable[[int], int] | str = "a"
    h: Callable[[int], int] | _UnionHook = dataclasses_field(default_factory=_UnionHook)


@dataclass
class _AnyBeforeCallableCfg:
    """An ``Any`` declared before the Callable, which still reads a spec first."""

    x: Any | Callable[[int], int] = None


class TestCallableBesideAnotherVariantRegistrationContract:
    """A Callable beside another variant advertises the openers construction reads, as a lone one does (BUG-250).

    A union holding one lists every opener beside the tag, as every opener parses in all five
    front-ends.
    """

    def test_openers_beside_a_struct_variant(self, populating_loader: ConfargLoader) -> None:
        """``class`` is the class key; ``bind``, ``call`` and ``classfn`` are listed beside it."""
        flags = populating_loader.registered_flags(_CallableOrLevelCfg, config_flag="")
        assert flags is not None
        assert {"f.bind", "f.call", "f.class", "f.classfn", "f.level"} <= flags

    def test_openers_beside_text(self, populating_loader: ConfargLoader) -> None:
        """With no struct variant for a tag to select, ``class`` is the Callable's opener too."""
        flags = populating_loader.registered_flags(_CallableBesideOthersCfg, config_flag="")
        assert flags is not None
        assert {"s.bind", "s.call", "s.class", "s.classfn"} <= flags

    def test_a_struct_variant_owning_an_openers_name_keeps_its_flag(self) -> None:
        """``--h.bind`` is the struct's field, as ``{bind: x}`` is its data; the other openers are listed."""
        specs = {s.name: s for s in build_static_flags(_CallableBesideOthersCfg, config_flag="")}
        assert specs["h.bind"].metavar == "STR"
        assert {"h.call", "h.classfn"} <= specs.keys()

    def test_a_root_union_lists_them(self, populating_loader: ConfargLoader) -> None:
        """A root union holding a Callable reads every opener at the root, so it lists them there."""
        flags = populating_loader.registered_flags(Callable[[int], int] | _UnionLevel, config_flag="")
        assert flags is not None
        assert {"bind", "call", "class", "classfn", "level"} <= flags

    @pytest.mark.parametrize("spelling", ["file", "blob", "shorthand"])
    def test_a_spec_another_channel_names_buys_its_arguments(
        self,
        populating_loader: ConfargLoader,
        tmp_json,
        spelling: str,
    ) -> None:
        """A ``bind:`` a file, a whole value or the shorthand names describes ``--f.args.<p>``, as a lone one does."""
        target = f"{__name__}._union_add"
        argv = {
            "file": ["--config", str(tmp_json(json.dumps({"f": {"bind": target}})))],
            "blob": ["--f", json.dumps({"bind": target})],
            "shorthand": ["--f", target],
        }[spelling]
        flags = populating_loader.registered_flags(_CallableOrLevelCfg, argv=argv)
        assert flags is not None
        assert {"f.args.x", "f.args.y"} <= flags

    def test_a_spec_a_file_names_on_an_any_buys_its_arguments(self, populating_loader: ConfargLoader, tmp_json) -> None:
        """An ``Any`` reads the spec a file holds, so its target's arguments are described too."""
        argv = ["--config", str(tmp_json(json.dumps({"data": {"bind": f"{__name__}._shout"}})))]
        flags = populating_loader.registered_flags(_WithAnyField, argv=argv)
        assert flags is not None
        assert {"data.args.name", "data.args.punct"} <= flags

    def test_a_struct_variant_a_file_names_buys_no_arguments(self, populating_loader: ConfargLoader, tmp_json) -> None:
        """A tag naming the struct variant is the struct's, not a spec."""
        argv = ["--config", str(tmp_json(json.dumps({"f": {"class": f"{__name__}._UnionLevel"}})))]
        flags = populating_loader.registered_flags(_CallableOrLevelCfg, argv=argv)
        assert flags is not None
        assert not any(".args." in f for f in flags)

    def test_an_any_variant_lists_none(self, populating_loader: ConfargLoader) -> None:
        """Only a Callable lists its openers: an ``Any`` reads them too, but lists none, alone or in a union."""
        flags = populating_loader.registered_flags(_WithAnyVariants, config_flag="")
        assert flags is not None
        assert not any(f.rsplit(".", 1)[-1] in {"bind", "call", "classfn"} for f in flags)

    def test_an_opener_a_struct_variant_owns_stays_its_field_typed_on_argv(
        self,
        populating_loader: ConfargLoader,
    ) -> None:
        """``--h.bind`` typed on argv is the struct's field, as statically: no opener's help, no ``args`` (BUG-274)."""
        argv = ["--h.bind", f"{__name__}._union_add"]
        typed = _specs_by_name(build_dynamic_flags(_CallableBesideOthersCfg, argv, config_flag=""))
        assert "h.bind" not in typed or typed["h.bind"].metavar != "DOTTED.PATH"
        flags = populating_loader.registered_flags(_CallableBesideOthersCfg, argv=argv, config_flag="")
        assert flags is not None
        assert not any(f.startswith("h.args.") for f in flags)

    def test_an_any_before_the_callable_is_described_as_the_callable(self) -> None:
        """The Callable reads an opener before the ``Any`` whatever their order, in both passes alike (BUG-275)."""
        argv = ["--x.bind", f"{__name__}._union_add"]
        static = _specs_by_name(build_static_flags(_AnyBeforeCallableCfg, config_flag=""))["x.bind"]
        typed = _specs_by_name(build_dynamic_flags(_AnyBeforeCallableCfg, argv, config_flag=""))["x.bind"]
        assert static.note.startswith("Dotted import path for the 'x' callable (")
        assert typed.note == static.note


class TestCallableOpenerRegistrationContract:
    """Registration advertises the openers and each mode's argument flags, and nothing that refuses (FEAT-30).

    A ``bind`` or ``call`` target's arguments sit under ``args``, a ``class`` target's fields
    directly below the field; no front-end registers the removed ``fn`` opener or a
    ``--<field>.bind.<param>`` namespace.
    """

    def test_static_openers(self, populating_loader: ConfargLoader) -> None:
        """The four plain openers are registered statically; ``fn`` is not one of them."""
        flags = populating_loader.registered_flags(_CallableConfig, config_flag="")
        assert flags is not None
        assert {"fn", "fn.bind", "fn.class", "fn.call", "fn.classfn"} <= flags
        assert "fn.fn" not in flags

    @pytest.mark.parametrize("opener", ["bind", "call"])
    def test_bind_and_call_register_the_targets_parameters(self, populating_loader: ConfargLoader, opener: str) -> None:
        """``--fn.bind`` and ``--fn.call`` both buy ``--fn.args.<param>`` for the function they name."""
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=[f"--fn.{opener}", f"{__name__}._shout"],
            config_flag="",
        )
        assert flags is not None
        assert {"fn.args.name", "fn.args.punct"} <= flags
        assert not any(f.startswith("fn.bind.") for f in flags)

    @pytest.mark.parametrize("opener", ["bind", "call"])
    def test_a_declared_self_is_an_argument_flag(self, populating_loader: ConfargLoader, opener: str) -> None:
        """A function that declares ``self`` takes it as an argument, so ``--fn.args.self`` is registered (BUG-218).

        Construction and the argument flags list the target's parameters and members, which drop
        no ``self`` (``_argument_members``).
        """
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=[f"--fn.{opener}", f"{__name__}._handler_declaring_self"],
            config_flag="",
        )
        assert flags is not None
        assert {"fn.args.self", "fn.args.event"} <= flags

    @pytest.mark.parametrize("opener", ["bind", "call"])
    def test_an_instance_methods_receiver_is_no_flag(self, populating_loader: ConfargLoader, opener: str) -> None:
        """An instance method is bound before it is called, so its receiver is no flag, whatever its name (BUG-218)."""
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=[f"--fn.{opener}", f"{__name__}._ReceiverNamedThis.act"],
            config_flag="",
        )
        assert flags is not None
        assert "fn.args.x" in flags
        assert "fn.args.this" not in flags

    def test_class_registers_only_constructor_parameters(self, populating_loader: ConfargLoader) -> None:
        """``--fn.class`` buys the constructor's flags; its ``__call__`` parameters take a ``bind:`` over it."""
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=["--fn.class", f"{__name__}._Greeter"],
            config_flag="",
        )
        assert flags is not None
        assert "fn.greeting" in flags
        assert "fn.punct" not in flags
        assert "fn.args.punct" not in flags

    def test_a_spec_in_a_list_item_registers_its_arguments(
        self,
        populating_loader: ConfargLoader,
        tmp_path: Path,
    ) -> None:
        """A spec a file holds in a list item buys its argument flags (BUG-343)."""
        config = tmp_path / "c.json"
        config.write_text(json.dumps({"items": [{"fn": f"{__name__}._shout"}]}))
        flags = populating_loader.registered_flags(_CallableItems, argv=["--config", str(config)])
        assert flags is not None
        assert {"items.0.fn.args.name", "items.0.fn.args.punct"} <= flags

    @pytest.mark.parametrize("channel", ["file", "argv"])
    def test_a_spec_at_a_dotted_dict_key_registers_no_flag(
        self,
        populating_loader: ConfargLoader,
        tmp_path: Path,
        channel: str,
    ) -> None:
        """A dict key holding a dot is no flag's segment, so the spec it holds buys no argument flag.

        Spelled back as a dotted path, ``a.b`` reads as two segments, so
        ``--table.a.b.args.name`` is not listed: the parse refuses it.
        """
        table = {"a.b": f"{__name__}._shout"}
        if channel == "file":
            config = tmp_path / "c.json"
            config.write_text(json.dumps({"table": table}))
            argv = ["--config", str(config)]
        else:
            argv = ["--table", json.dumps(table)]
        flags = populating_loader.registered_flags(_CallableTable, argv=argv)
        assert flags is not None
        assert not {f for f in flags if f.startswith("table.a.")}

    def test_removed_fn_opener_is_refused_by_construction(self, loader: ConfargLoader) -> None:
        """``--fn.fn X`` is an ordinary key below the field, so the spec has no opener."""
        with pytest.raises(TypeCoercionError, match="must specify one of 'bind', 'class', 'call' or 'classfn'"):
            loader.load(_CallableConfig, argv=["--fn.fn", f"{__name__}._shout"], env={})


class _ClassfnOwner:
    """An instance method whose owner needs a constructor argument, which the method shares."""

    def __init__(self, k: int) -> None:
        self.k = k

    def scale(self, k: int) -> int:
        return self.k * k


class _Adder:
    """A class a ``call:`` spec builds: its constructor argument must be coerced (BUG-155)."""

    def __init__(self, k: int) -> None:
        self.k = k

    def __call__(self, v: int) -> int:
        return v + self.k


@dataclass
class _IntCallableConfig:
    """A callable field over ints."""

    fn: Callable[[int], int]


@dataclass
class _NullaryCallableConfig:
    """A callable field that takes no argument, so every method argument is bound."""

    fn: Callable[[], int]


class TestClassfnContract:
    """``classfn:`` builds an instance method's owner from its siblings, in every channel and front-end (FEAT-31)."""

    def test_classfn_via_cli(self, loader: ConfargLoader) -> None:
        """``--fn.classfn`` names the method; ``--fn.<ctor arg>`` builds its owner, coerced from the token."""
        cfg = loader.load(
            _IntCallableConfig,
            argv=["--fn.classfn", f"{__name__}._ClassfnOwner.scale", "--fn.k", "3"],
            env={},
        )
        assert cfg.fn(5) == 15

    def test_classfn_via_env(self, loader: ConfargLoader) -> None:
        """The env channel spells the same spec."""
        cfg = loader.load(
            _IntCallableConfig,
            argv=[],
            env={"APP_FN__CLASSFN": f"{__name__}._ClassfnOwner.scale", "APP_FN__K": "3"},
            env_prefix="APP_",
        )
        assert cfg.fn(5) == 15

    def test_bind_over_classfn_via_cli(self, loader: ConfargLoader) -> None:
        """The owner's ``k`` sits in the nested spec and the method's ``k`` under ``args``."""
        cfg = loader.load(
            _NullaryCallableConfig,
            argv=[
                "--fn.bind.classfn",
                f"{__name__}._ClassfnOwner.scale",
                "--fn.bind.k",
                "3",
                "--fn.args.k",
                "5",
            ],
            env={},
        )
        assert cfg.fn() == 15

    def test_classfn_registers_the_owners_constructor(self, populating_loader: ConfargLoader) -> None:
        """``--fn.classfn`` buys the owner's constructor flags."""
        flags = populating_loader.registered_flags(
            _IntCallableConfig,
            argv=["--fn.classfn", f"{__name__}._ClassfnOwner.scale"],
            config_flag="",
        )
        assert flags is not None
        assert "fn.k" in flags

    def test_call_coerces_a_class_constructor_argument(self, loader: ConfargLoader) -> None:
        """``call:`` of a class builds its arguments as ``class:`` does (BUG-155)."""
        cfg = loader.load(
            _IntCallableConfig,
            argv=["--fn.call", f"{__name__}._Adder", "--fn.args.k", "2"],
            env={},
        )
        assert cfg.fn.k == 2


# ---------------------------------------------------------------------------
# A call: spec on the CLI: a nested target spec, and a field that is no Callable (FEAT-32)
# ---------------------------------------------------------------------------


def _twice(x: int) -> int:
    """A function whose value fills an ``int`` field."""
    return 2 * x


@dataclass
class _CallPoint:
    """A struct a ``call:`` spec fills."""

    a: int = 0
    b: int = 0


def _scaled_point(a: int, scale: int) -> _CallPoint:
    """A factory with an argument the struct it builds has no member for."""
    return _CallPoint(a=a * scale, b=scale)


class _Multiplier:
    """An owner whose method returns a callable, and shares its parameter name with the constructor."""

    def __init__(self, k: int) -> None:
        self.k = k

    def by(self, k: int) -> Callable[[int], int]:
        return lambda v: v * self.k * k


@dataclass
class _HasCallMember:
    """A struct with a member named ``call``: the key is its data, never an opener."""

    call: int = 0


@dataclass
class _TypedCallConfig:
    """Fields of several types, each of which can hold a ``call:`` spec."""

    n: int = 0
    p: _CallPoint = dataclasses_field(default_factory=_CallPoint)
    fn: Callable[[int], int] | None = None
    h: _HasCallMember = dataclasses_field(default_factory=_HasCallMember)
    d: dict[str, str] = dataclasses_field(default_factory=dict)


class TestCallOnTheCliContract:
    """``call:`` is a subtree like ``bind:``, and fills a field of any type, in every front-end (FEAT-32).

    The target's arguments sit under ``args``, which is a subtree below every field a call
    fills, so a flag refines a call whatever opened it: a flag, a whole value, a
    ``--config`` file, the environment.
    """

    def test_nested_classfn_target_fills_an_int(self, loader: ConfargLoader) -> None:
        """``--n.call.k`` builds the owner and ``--n.args.k`` is the method's own ``k``."""
        argv = [
            "--n.call.classfn",
            f"{__name__}._ClassfnOwner.scale",
            "--n.call.k",
            "3",
            "--n.args.k",
            "5",
        ]
        merged = loader.merge(_TypedCallConfig, argv=argv, env={})
        assert merged == {
            "n": {"call": {"classfn": f"{__name__}._ClassfnOwner.scale", "k": 3}, "args": {"k": 5}},
        }
        assert loader.load(_TypedCallConfig, argv=argv, env={}).n == 15

    def test_nested_classfn_target_fills_an_int_via_env(self, loader: ConfargLoader) -> None:
        """The env channel spells the same spec."""
        env = {
            "APP_N__CALL__CLASSFN": f"{__name__}._ClassfnOwner.scale",
            "APP_N__CALL__K": "3",
            "APP_N__ARGS__K": "5",
        }
        assert loader.load(_TypedCallConfig, argv=[], env=env, env_prefix="APP_").n == 15

    def test_nested_classfn_target_on_a_callable_field(self, loader: ConfargLoader) -> None:
        """On a Callable field the method is called, and its value is the callable."""
        cfg = loader.load(
            _TypedCallConfig,
            argv=["--fn.call.classfn", f"{__name__}._Multiplier.by", "--fn.call.k", "3", "--fn.args.k", "5"],
            env={},
        )
        assert cfg.fn is not None
        assert cfg.fn(2) == 30

    def test_call_fills_an_int(self, loader: ConfargLoader) -> None:
        """``--n.call`` opens the call, and ``--n.args.x`` is an argument of its target."""
        argv = ["--n.call", f"{__name__}._twice", "--n.args.x", "4"]
        merged = loader.merge(_TypedCallConfig, argv=argv, env={})
        assert merged == {"n": {"call": f"{__name__}._twice", "args": {"x": 4}}}
        assert loader.load(_TypedCallConfig, argv=argv, env={}).n == 8

    def test_call_fills_a_struct(self, loader: ConfargLoader) -> None:
        """An argument is the factory's, whether or not the struct has a member of its name."""
        cfg = loader.load(
            _TypedCallConfig,
            argv=["--p.call", f"{__name__}._scaled_point", "--p.args.a", "2", "--p.args.scale", "3"],
            env={},
        )
        assert cfg.p == _CallPoint(a=6, b=3)

    def test_argument_order_does_not_matter(self, loader: ConfargLoader) -> None:
        """An argument typed before the opener is accepted too."""
        cfg = loader.load(_TypedCallConfig, argv=["--n.args.x", "4", "--n.call", f"{__name__}._twice"], env={})
        assert cfg.n == 8

    def test_call_opened_by_a_config_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A root ``--config`` file opens the call the CLI refines."""
        base = tmp_yaml(f"n:\n  call: {__name__}._twice\n  args:\n    x: 1\n")
        cfg = loader.load(_TypedCallConfig, argv=["--config", str(base), "--n.args.x", "4"], env={})
        assert cfg.n == 8

    def test_call_opened_by_a_lower_layer(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A call the environment or a ``files=`` file opens is refined from flags too."""
        argv = ["--n.args.x", "4"]
        env = {"APP_N__CALL": f"{__name__}._twice"}
        assert loader.load(_TypedCallConfig, argv=argv, env=env, env_prefix="APP_").n == 8
        base = tmp_yaml(f"n:\n  call: {__name__}._twice\n")
        assert loader.load(_TypedCallConfig, argv=argv, env={}, files=[base]).n == 8

    def test_a_call_replaces_what_a_lower_layer_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A call from the CLI or the environment drops the struct a file set, as a class key does (BUG-190)."""
        base = tmp_yaml("p:\n  a: 9\n  b: 9\n")
        argv = ["--p.call", f"{__name__}._scaled_point", "--p.args.a", "2", "--p.args.scale", "3"]
        assert loader.load(_TypedCallConfig, argv=argv, env={}, files=[base]).p == _CallPoint(a=6, b=3)
        env = {"APP_P__CALL": f"{__name__}._scaled_point", "APP_P__ARGS__A": "2", "APP_P__ARGS__SCALE": "3"}
        assert loader.load(_TypedCallConfig, argv=[], env=env, env_prefix="APP_", files=[base]).p == _CallPoint(
            a=6,
            b=3,
        )

    def test_call_opened_by_a_whole_value(self, loader: ConfargLoader) -> None:
        """A whole ``{…}`` value opens the call too."""
        cfg = loader.load(
            _TypedCallConfig,
            argv=["--p", json.dumps({"call": f"{__name__}._scaled_point", "args": {"a": 2}}), "--p.args.scale", "3"],
            env={},
        )
        assert cfg.p == _CallPoint(a=6, b=3)

    def test_whole_value_the_field_does_not_decode_opens_no_call(self, loader: ConfargLoader) -> None:
        """A ``{…}`` value at an int field is text, as the loop stores it: it opens no call (BUG-216)."""
        blob = json.dumps({"call": f"{__name__}._twice"})
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_TypedCallConfig, argv=["--n", blob, "--n.x", "4"], env={})
        assert loader.merge(_TypedCallConfig, argv=["--n", blob], env={}) == {"n": blob}

    def test_whole_value_the_field_does_not_decode_buys_no_flag(self, populating_loader: ConfargLoader) -> None:
        """Registration reads the same ``{…}`` value as text: it buys no argument flag (BUG-216)."""
        blob = json.dumps({"call": f"{__name__}._twice"})
        flags = populating_loader.registered_flags(_TypedCallConfig, argv=["--n", blob])
        assert flags is not None
        assert "n.args.x" not in flags
        flags = populating_loader.registered_flags(_TypedCallConfig, argv=["--p", blob])
        assert flags is not None
        assert "p.args.x" in flags

    def test_argument_delete(self, loader: ConfargLoader) -> None:
        """An argument of a call deletes as a Callable field's argument does.

        The delete met the argument an earlier flag set, so nothing below need hold it (BUG-227).
        """
        merged = loader.merge(
            _TypedCallConfig,
            argv=["--n.call", f"{__name__}._twice", "--n.args.x", "4", "--n.args.x-"],
            env={},
        )
        assert merged == {"n": {"call": f"{__name__}._twice", "args": {}}}

    def test_arguments_with_no_call_anywhere_fail_in_build(self, loader: ConfargLoader) -> None:
        """``args`` is accepted below a field a call can fill; with no call opened, construction refuses it."""
        assert loader.merge(_TypedCallConfig, argv=["--n.args.x", "4"], env={}) == {"n": {"args": {"x": "4"}}}
        with pytest.raises(TypeCoercionError):
            loader.load(_TypedCallConfig, argv=["--n.args.x", "4"], env={})

    @pytest.mark.parametrize("argv", [["--n.x", "4"], ["--p.scale", "3"]])
    def test_sibling_without_an_opener_is_refused(self, loader: ConfargLoader, argv: list[str]) -> None:
        """No call opened, no argument: a typo below a field stays a parse error."""
        # Vanilla raises UnknownArgumentError; adapters raise SystemExit or their equivalent.
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_TypedCallConfig, argv=argv, env={})

    def test_a_member_named_call_keeps_its_data(self, loader: ConfargLoader) -> None:
        """``--h.call`` is the member, so nothing is opened and ``--h.args.x`` is refused."""
        assert loader.load(_TypedCallConfig, argv=["--h.call", "5"], env={}).h == _HasCallMember(call=5)
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_TypedCallConfig, argv=["--h.call", "5", "--h.args.x", "1"], env={})

    def test_a_dict_keeps_call_as_a_key(self, loader: ConfargLoader) -> None:
        """A dict field holds ``call`` as data."""
        assert loader.load(_TypedCallConfig, argv=["--d.call", "x"], env={}).d == {"call": "x"}

    def test_the_root_opens_no_call(self, loader: ConfargLoader) -> None:
        """The root's flags share the namespace with the host's own, so ``--call`` names nothing."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_TypedCallConfig, argv=["--call", f"{__name__}._twice"], env={})


@dataclass
class _CallNode:
    """A recursive struct a call's value may nest, or hold itself in."""

    child: _CallNode | None = None


@dataclass
class _BoundedCallConfig:
    """Fields a call's value is bounded at: a leaf, and a recursive struct."""

    n: int = 0
    node: _CallNode | None = None


def _calls_itself() -> dict[str, str]:
    """A function whose value is its own spec again."""
    return {"call": f"{__name__}._calls_itself"}


def _calls_its_twin() -> dict[str, str]:
    """A function whose value is a call to a function whose value is a call to this one."""
    return {"call": f"{__name__}._twin_of_a_call"}


def _twin_of_a_call() -> dict[str, str]:
    """The other half of :func:`_calls_its_twin`."""
    return {"call": f"{__name__}._calls_its_twin"}


def _counts_down(i: int = 0) -> Any:
    """A function whose value is a call again three times, then 5."""
    return 5 if i == 3 else {"call": f"{__name__}._counts_down", "args": {"i": i + 1}}


def _calls_forever(i: int = 0) -> dict[str, Any]:
    """A function whose value is a call again, never the same one."""
    return {"call": f"{__name__}._calls_forever", "args": {"i": i + 1}}


def _holds_itself() -> dict[str, Any]:
    """A function whose value is a node that is its own child."""
    node: dict[str, Any] = {"child": None}
    node["child"] = node
    return node


def _nests(levels: int) -> dict[str, Any] | None:
    """A function whose value is a node chain *levels* children deep."""
    node = None
    for _ in range(levels):
        node = {"child": node}
    return node


class TestACallsValueIsBoundedContract:
    """A call's value is bounded where it enters, as ``build()`` data is, in every front-end (BUG-297).

    A call whose value is another call at the same node, and a value holding itself, are refused
    rather than raising a raw ``RecursionError``.
    """

    def test_a_call_whose_value_is_the_same_call_is_refused_as_a_cycle(self, loader: ConfargLoader) -> None:
        """The spec a call returns is one already made at the node, so the calls never end."""
        with pytest.raises(ConfargError, match=r"at 'n'.* returns .*_calls_itself.*a call already made there"):
            loader.load(_BoundedCallConfig, argv=["--n.call", f"{__name__}._calls_itself"], env={})

    def test_a_cycle_through_two_targets_names_both(self, loader: ConfargLoader) -> None:
        """A cycle of two calls is refused naming each target it goes through."""
        with pytest.raises(ConfargError, match=r"_calls_its_twin' -> .*_twin_of_a_call' -> .*_calls_its_twin'\)"):
            loader.load(_BoundedCallConfig, argv=["--n.call", f"{__name__}._calls_its_twin"], env={})

    def test_a_chain_that_ends_builds(self, loader: ConfargLoader) -> None:
        """A call returning another call is configuration written in its place: made, until a value comes."""
        assert loader.load(_BoundedCallConfig, argv=["--n.call", f"{__name__}._counts_down"], env={}).n == 5

    def test_a_chain_that_never_ends_is_refused_past_the_bound(self, loader: ConfargLoader) -> None:
        """A chain that never repeats is refused once its links and the node's depth pass the bound."""
        refusal = r"at 'n'.*64 calls from .*_calls_forever.* to .*_calls_forever.*deeper than 64 levels"
        with pytest.raises(ConfargError, match=refusal):
            loader.load(_BoundedCallConfig, argv=["--n.call", f"{__name__}._calls_forever"], env={})

    def test_a_value_holding_itself_is_refused_as_one(self, loader: ConfargLoader) -> None:
        """A value holding itself is refused naming both positions, as ``build()`` data is."""
        with pytest.raises(ConfargError, match=r"'node.child' holds 'node', a value that contains itself"):
            loader.load(_BoundedCallConfig, argv=["--node.call", f"{__name__}._holds_itself"], env={})

    def test_a_value_nesting_past_the_bound_is_refused(self, loader: ConfargLoader) -> None:
        """A value is counted from the node it lands at, as a decoded JSON value is."""
        argv = ["--node.call", f"{__name__}._nests", "--node.args.levels"]
        with pytest.raises(ConfargError, match=r"nests deeper than 64 levels, at .* \(65 levels\)"):
            loader.load(_BoundedCallConfig, argv=[*argv, "64"], env={})
        assert loader.load(_BoundedCallConfig, argv=[*argv, "63"], env={}).node is not None


@dataclass
class _ListCallConfig:
    """A list-kind field a call fills."""

    xs: list[int] = dataclasses_field(default_factory=list)


def _a_pair() -> tuple[int, int]:
    """A function whose value is a tuple."""
    return (1, 2)


class TestATupleReadsWhereAListReadsContract:
    """A call's tuple value fills a list-kind field as the list it spells, in every front-end (FEAT-60)."""

    def test_a_tuple_builds_the_list(self, loader: ConfargLoader) -> None:
        """``list[int]`` refused it."""
        assert loader.load(_ListCallConfig, argv=["--xs.call", f"{__name__}._a_pair"], env={}).xs == [1, 2]


@dataclass
class _CallModel:
    """A struct a call's value holds an instance of."""

    x: int = 0


@dataclass
class _CallBase:
    """A struct with a subclass, so a dict for it needs its tag."""

    x: int = 0


@dataclass
class _CallSubModel(_CallBase):
    """The subclass a call returns an instance of."""

    y: int = 1


@dataclass
class _CallBox[T]:
    """A generic struct, whose members its bound types."""

    item: T


class _CallPort(int):
    """An ``int`` subclass, which stays itself under ``int``."""


class _CallMode(StrEnum):
    """A ``StrEnum``, whose member reads as its text under ``str``."""

    FAST = "fast"


@dataclass
class _ReadCallConfig:
    """Fields a call's value fills, read by construction as ``build()`` data is."""

    t: tuple[int, int] = (0, 0)
    xs: list[int] = dataclasses_field(default_factory=list)
    fs: list[float] = dataclasses_field(default_factory=list)
    seq: collections.abc.Sequence[int] = dataclasses_field(default_factory=list)
    n: int = 0
    s: str = ""
    day: date | None = None
    m: _CallBase | None = None
    ms: list[_CallModel] = dataclasses_field(default_factory=list)
    box: _CallBox[int] | None = None


_SHARED_MODEL = _CallModel(1)
_SHARED_MODELS = [_SHARED_MODEL]
_SUB_MODEL = _CallSubModel(4)


def _three_ints() -> tuple[int, int, int]:
    return (1, 2, 3)


def _letters() -> list[str]:
    return ["a", "b"]


def _ints() -> list[int]:
    return [1, 2]


def _int_pair() -> tuple[int, int]:
    return (1, 2)


def _true() -> bool:
    return True


def _port() -> _CallPort:
    return _CallPort(8080)


def _mode() -> _CallMode:
    return _CallMode.FAST


def _a_datetime() -> datetime:
    return datetime(2026, 1, 2, 3, 4)


def _sub_model() -> _CallBase:
    return _SUB_MODEL


def _shared_models() -> list[_CallModel]:
    return _SHARED_MODELS


def _mixed_models() -> list[Any]:
    return [_SHARED_MODEL, {"x": 2}]


def _box_of_text() -> _CallBox[Any]:
    return _CallBox("s")


class TestACallsValueIsReadByConstructionContract:
    """A call's value is read by construction, as ``build()`` data is, in every front-end (BUG-293).

    Every depth is checked, not only the outer class: a three-item tuple under
    ``tuple[int, int]`` and strings in a ``list[int]`` are refused.
    """

    def _load(self, loader: ConfargLoader, name: str, target: str) -> Any:
        return getattr(loader.load(_ReadCallConfig, argv=[f"--{name}.call", f"{__name__}.{target}"], env={}), name)

    @pytest.mark.parametrize(
        ("name", "target", "refusal"),
        [
            pytest.param("t", "_three_ints", r"at 't': expected 2 elements, got 3", id="tuple-length"),
            pytest.param("xs", "_letters", r"str 'a' to int at 'xs\[0\]'", id="list-items"),
            pytest.param("n", "_true", r"bool True to int at 'n'", id="bool-under-int"),
            pytest.param("day", "_a_datetime", r"at 'day'", id="datetime-under-date"),
            pytest.param("box", "_box_of_text", r"it holds 's' at 'box\.item', which is no int", id="generic-member"),
        ],
    )
    def test_a_value_construction_refuses_is_refused(
        self,
        loader: ConfargLoader,
        name: str,
        target: str,
        refusal: str,
    ) -> None:
        """Each refused at its own position, as ``from_dict()`` refuses the same value."""
        with pytest.raises(TypeCoercionError, match=refusal):
            self._load(loader, name, target)

    @pytest.mark.parametrize(
        ("name", "target", "expected"),
        [
            pytest.param("fs", "_ints", [1.0, 2.0], id="ints-under-float"),
            pytest.param("seq", "_int_pair", [1, 2], id="tuple-under-sequence"),
            pytest.param("n", "_port", _CallPort(8080), id="int-subclass"),
            pytest.param("s", "_mode", "fast", id="strenum-under-str"),
            pytest.param("ms", "_mixed_models", [_CallModel(1), _CallModel(2)], id="instance-and-dict"),
        ],
    )
    def test_a_value_is_built_as_build_data_is(
        self,
        loader: ConfargLoader,
        name: str,
        target: str,
        expected: Any,
    ) -> None:
        """Each item coerced at its own position, an instance taken and a dict built."""
        built = self._load(loader, name, target)
        assert built == expected
        assert type(built) is type(expected)
        if isinstance(built, list):
            assert [type(b) for b in built] == [type(e) for e in expected]

    def test_a_subclass_instance_is_the_same_object(self, loader: ConfargLoader) -> None:
        """An instance needs no tag: its class is the tag's answer."""
        assert self._load(loader, "m", "_sub_model") is _SUB_MODEL

    def test_a_container_is_a_new_one_holding_the_same_items(self, loader: ConfargLoader) -> None:
        """The function's list is not the field's, so mutating one leaves the other."""
        built = self._load(loader, "ms", "_shared_models")
        assert built == _SHARED_MODELS
        assert built is not _SHARED_MODELS
        assert built[0] is _SHARED_MODEL

    def test_each_built_value_dumps_and_reads_back(self, loader: ConfargLoader) -> None:
        """A value holding an instance dumps as its fields, which read back as the same value."""
        cfg = loader.load(_ReadCallConfig, argv=["--ms.call", f"{__name__}._mixed_models"], env={})
        assert confarg.from_dict(_ReadCallConfig, confarg.dump(cfg)) == cfg


@dataclass
class _AnyCallConfig:
    """An ``Any`` field a call fills."""

    a: Any = None


def _nine() -> int:
    return 9


def _spec_of_nine() -> dict[str, str]:
    return {"call": f"{__name__}._nine"}


def _path_of_nine() -> str:
    return f"{__name__}._nine"


def _tagged_model() -> dict[str, Any]:
    return {"class": f"{__name__}._CallModel", "x": 3}


class TestACallsValueIsConfigurationOnAnAnyNodeContract:
    """An ``Any`` node reads a call's value as configuration written in its place, in every front-end (BUG-293)."""

    @pytest.mark.parametrize(
        ("target", "expected"),
        [
            pytest.param("_spec_of_nine", 9, id="opener"),
            pytest.param("_tagged_model", _CallModel(3), id="tag"),
            pytest.param("_path_of_nine", f"{__name__}._nine", id="bare-string-stays-text"),
        ],
    )
    def test_the_value_is_read_as_configuration(self, loader: ConfargLoader, target: str, expected: Any) -> None:
        """An opener and a tag are read; a bare string stays the text it is, as it does in a file."""
        assert loader.load(_AnyCallConfig, argv=["--a.call", f"{__name__}.{target}"], env={}).a == expected


def _plus_one(x: int) -> int:
    return x + 1


def _plus(x: int, k: int) -> int:  # noqa: FURB118  # a user function with its own dotted path
    return x + k


def _two_args(x: int, y: int) -> int:  # noqa: FURB118  # a user function with its own dotted path
    return x + y


@dataclass
class _CallAdder:
    """A callable class a call's value names by its tag."""

    k: int = 1

    def __call__(self, x: int) -> int:
        return x + self.k


@dataclass
class _CallableCallConfig:
    """A Callable field a call fills."""

    f: Callable[[int], int] = _plus_one


def _make_plus_one() -> Callable[[int], int]:
    return _plus_one


def _path_of_plus_one() -> str:
    return f"{__name__}._plus_one"


def _path_of_two_args() -> str:
    return f"{__name__}._two_args"


def _bind_of_plus() -> dict[str, Any]:
    return {"bind": f"{__name__}._plus", "args": {"k": 5}}


def _call_of_make_plus_one() -> dict[str, str]:
    return {"call": f"{__name__}._make_plus_one"}


def _tagged_adder() -> dict[str, Any]:
    return {"class": f"{__name__}._CallAdder", "k": 7}


def _classfn_of_adder() -> dict[str, Any]:
    return {"classfn": f"{__name__}._CallAdder.__call__", "k": 3}


def _a_pin() -> dict[str, str]:
    return {"__cast__": "int", "__value__": "5"}


def _three() -> int:
    return 3


class TestACallsValueIsConfigurationOnACallableNodeContract:
    """A Callable node reads a call's value as configuration written in its place, in every front-end (FEAT-61)."""

    @pytest.mark.parametrize(
        ("target", "x", "expected"),
        [
            pytest.param("_path_of_plus_one", 1, 2, id="dotted-path"),
            pytest.param("_bind_of_plus", 1, 6, id="bind-with-args"),
            pytest.param("_call_of_make_plus_one", 1, 2, id="nested-call"),
            pytest.param("_tagged_adder", 1, 8, id="class-instance"),
            pytest.param("_classfn_of_adder", 1, 4, id="classfn"),
            pytest.param("_make_plus_one", 1, 2, id="a-callable-as-it-is"),
        ],
    )
    def test_the_value_is_read_as_a_callable_spec(
        self,
        loader: ConfargLoader,
        target: str,
        x: int,
        expected: int,
    ) -> None:
        """A path, a ``bind:``, a nested call, a tag and a ``classfn:`` each build what a file writing them builds."""
        cfg = loader.load(_CallableCallConfig, argv=["--f.call", f"{__name__}.{target}"], env={})
        assert cfg.f(x) == expected

    def test_a_file_and_the_environment_agree(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """The call a file and a variable spell builds what the flag builds."""
        cfg_file = tmp_path / "c.json"
        cfg_file.write_text(json.dumps({"f": {"call": f"{__name__}._path_of_plus_one"}}))
        from_file = loader.load(_CallableCallConfig, argv=[], env={}, files=[str(cfg_file)])
        env = {"MYAPP_F__CALL": f"{__name__}._path_of_plus_one"}
        from_env = loader.load(_CallableCallConfig, argv=[], env=env, env_prefix="MYAPP_")
        assert from_file.f is _plus_one
        assert from_env.f is _plus_one

    @pytest.mark.parametrize(
        ("target", "written", "refusal"),
        [
            pytest.param(
                "_path_of_two_args",
                f"{__name__}._two_args",
                r"Callable at 'f': _two_args cannot be called as Callable\[\[int\], int\] calls it",
                id="call-shape",
            ),
            pytest.param(
                "_three",
                3,
                r"Cannot construct Callable at 'f': expected a callable, str or dict, got int 3",
                id="int",
            ),
            pytest.param(
                "_a_pin",
                {"__cast__": "int", "__value__": "5"},
                r"Cannot cast to int at 'f'",
                id="pin",
            ),
        ],
    )
    def test_a_value_is_refused_as_the_same_value_in_a_file(
        self,
        loader: ConfargLoader,
        target: str,
        written: Any,
        refusal: str,
    ) -> None:
        """The signature check, the shape and the pin each refuse it as they refuse a file writing it."""
        with pytest.raises(TypeCoercionError, match=refusal):
            loader.load(_CallableCallConfig, argv=["--f.call", f"{__name__}.{target}"], env={})
        with pytest.raises(TypeCoercionError, match=refusal):
            confarg.build(_CallableCallConfig, {"f": written})

    def test_a_call_used_as_a_target_is_read_as_a_bare_callable(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Under ``bind:``, a call's value is the target, not the field: its own arguments go under ``args``."""
        cfg_file = tmp_path / "c.json"
        spec = {"bind": {"call": f"{__name__}._path_of_two_args"}, "args": {"y": 10}}
        cfg_file.write_text(json.dumps({"f": spec}))
        assert loader.load(_CallableCallConfig, argv=[], env={}, files=[str(cfg_file)]).f(1) == 11

    @pytest.mark.parametrize(
        ("target", "refusal"),
        [
            pytest.param("_calls_itself", r"at 'f'.* returns .*_calls_itself.*a call already made there", id="cycle"),
            pytest.param(
                "_calls_forever",
                r"at 'f'.*64 calls from .*_calls_forever.*deeper than 64 levels",
                id="chain",
            ),
        ],
    )
    def test_a_chain_of_calls_is_bounded(self, loader: ConfargLoader, target: str, refusal: str) -> None:
        """A call whose value is a call again is made in its place, bounded as on a typed field."""
        with pytest.raises(ConfargError, match=refusal):
            loader.load(_CallableCallConfig, argv=["--f.call", f"{__name__}.{target}"], env={})

    @pytest.mark.parametrize("target", ["_path_of_plus_one", "_bind_of_plus", "_tagged_adder", "_classfn_of_adder"])
    def test_each_built_value_dumps_and_reads_back(self, loader: ConfargLoader, target: str) -> None:
        """The value dumps as its spec, never as the call, and that spec reads back to the same callable."""
        cfg = loader.load(_CallableCallConfig, argv=["--f.call", f"{__name__}.{target}"], env={})
        dumped = confarg.dump(cfg)
        assert "call" not in dumped["f"]
        assert confarg.from_dict(_CallableCallConfig, dumped).f(1) == cfg.f(1)


class TestCallOnTheCliRegistrationContract:
    """A typed call's and a nested target spec's flags are discovered from the signatures they name (FEAT-32)."""

    def test_typed_call_registers_its_targets_parameters(self, populating_loader: ConfargLoader) -> None:
        """``--n.call`` is registered when typed and buys ``--n.args.<param>``."""
        flags = populating_loader.registered_flags(
            _TypedCallConfig,
            argv=["--n.call", f"{__name__}._twice"],
            config_flag="",
        )
        assert flags is not None
        assert {"n.call", "n.args.x"} <= flags

    def test_typed_call_is_not_registered_untyped(self, populating_loader: ConfargLoader) -> None:
        """``--help`` lists no ``call`` flag per field."""
        flags = populating_loader.registered_flags(_TypedCallConfig, config_flag="")
        assert flags is not None
        assert "n.call" not in flags
        assert "p.call" not in flags

    def test_nested_classfn_target_registers_owner_and_method(self, populating_loader: ConfargLoader) -> None:
        """The owner's constructor sits below the opener and the method's parameters under ``args``."""
        flags = populating_loader.registered_flags(
            _TypedCallConfig,
            argv=["--fn.call.classfn", f"{__name__}._Multiplier.by"],
            config_flag="",
        )
        assert flags is not None
        assert {"fn.call.k", "fn.args.k"} <= flags

    def test_nested_class_target_registers_constructor_and_call(self, populating_loader: ConfargLoader) -> None:
        """A ``bind:`` over a ``class:`` buys the constructor below it and ``__call__`` under ``args``."""
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=["--fn.bind.class", f"{__name__}._Greeter"],
            config_flag="",
        )
        assert flags is not None
        assert {"fn.bind.greeting", "fn.args.name", "fn.args.punct"} <= flags
        assert "fn.greeting" not in flags

    def test_an_any_nodes_bind_registers_its_targets_parameters(self, populating_loader: ConfargLoader) -> None:
        """An ``Any`` reads every opener, so ``--data.bind`` buys ``--data.args.<param>`` as on a Callable."""
        flags = populating_loader.registered_flags(
            _WithAnyField,
            argv=["--data.bind", f"{__name__}._shout"],
            config_flag="",
        )
        assert flags is not None
        assert {"data.args.name", "data.args.punct"} <= flags

    @pytest.mark.parametrize(
        ("target", "argv", "absent"),
        [
            (_TypedCallConfig, ["--d.bind", f"{__name__}._shout"], "d.args."),
            (_WithAnyField, ["--data.args.bind", f"{__name__}._shout"], "data.args.args."),
        ],
    )
    def test_a_key_no_spec_reads_buys_no_arguments(
        self,
        populating_loader: ConfargLoader,
        target: type,
        argv: list[str],
        absent: str,
    ) -> None:
        """A dict's ``bind`` key is data, and so is an argument named ``bind``: neither opens a spec."""
        flags = populating_loader.registered_flags(target, argv=argv, config_flag="")
        assert flags is not None
        assert not any(f.startswith(absent) for f in flags)

    def test_an_argument_named_call_opens_no_call(self, populating_loader: ConfargLoader) -> None:
        """Below the ``args`` of a target no opener names, ``call`` is a parameter: it buys no ``args.args`` flags."""
        flags = populating_loader.registered_flags(
            _CallableConfig,
            argv=["--fn.args.call", f"{__name__}._shout"],
            config_flag="",
        )
        assert flags is not None
        assert "fn.args.call" in flags
        assert not any(f.startswith("fn.args.args.") for f in flags)

    def test_an_any_nodes_class_registers_its_constructor(self, populating_loader: ConfargLoader) -> None:
        """``--data.class`` buys the constructor's flags, as on a Callable."""
        flags = populating_loader.registered_flags(
            _WithAnyField,
            argv=["--data.class", f"{__name__}._AnyBuilt"],
            config_flag="",
        )
        assert flags is not None
        assert {"data.a", "data.tags"} <= flags


def _specs_by_name(specs: list[FlagSpec]) -> dict[str, FlagSpec]:
    """Return *specs* by name."""
    return {s.name: s for s in specs}


class TestOpenerHelpContract:
    """An opener's flag is described as the opener it is, wherever it is registered (BUG-197, BUG-250).

    One writer for every opener: a Callable's (``its result is the callable``) and a typed
    call's (``its result is the value of 'n'``). The node is named by its path, the flags around
    it by the ``--FLAG`` placeholder, since the walk knows no prefix. The help is the shared
    ``FlagSpec``'s, so it is asserted once.
    """

    def test_a_typed_calls_opener(self) -> None:
        """``--n.call`` names the function whose result is ``n``, not a value in a callable spec."""
        specs = _specs_by_name(
            build_dynamic_flags(_TypedCallConfig, ["--n.call", f"{__name__}._twice"], config_flag=""),
        )
        assert specs["n.call"].metavar == "DOTTED.PATH"
        assert specs["n.call"].note == (
            "Dotted import path of the function to call with the --FLAG.args.PARAM flags; "
            "its result is the value of 'n'."
        )

    @pytest.mark.parametrize(
        ("target", "argv", "name", "subject"),
        [
            (_CallableConfig, ["--fn.bind.class", f"{__name__}._Greeter"], "fn.bind.class", "the 'fn.bind' callable"),
            (
                _TypedCallConfig,
                ["--n.call.classfn", f"{__name__}._ClassfnOwner.scale"],
                "n.call.classfn",
                "the 'n.call' callable",
            ),
            (_WithAnyField, ["--data.bind", f"{__name__}._shout"], "data.bind", "the value of 'data'"),
            (_WithAnyField, ["--data.call", f"{__name__}._shout"], "data.call", "the value of 'data'"),
        ],
    )
    def test_an_opener_typed_on_argv(self, target: type, argv: list[str], name: str, subject: str) -> None:
        """A nested target spec's opener, and an ``Any`` node's, read as openers of what they build."""
        spec = _specs_by_name(build_dynamic_flags(target, argv, config_flag=""))[name]
        assert spec.metavar == "DOTTED.PATH"
        assert subject in spec.note

    def test_an_argument_named_like_an_opener_is_no_opener(self) -> None:
        """Below ``args`` an opener's word is a parameter name."""
        specs = _specs_by_name(build_dynamic_flags(_CallableConfig, ["--fn.args.call", "x"], config_flag=""))
        spec = specs["fn.args.call"]
        assert spec.metavar != "DOTTED.PATH"

    def test_a_note_names_no_prefixed_flag(self) -> None:
        """Under a prefix the notes keep the placeholder and the field's path, static and typed on argv alike."""
        static = _specs_by_name(build_static_flags(_CallableConfig, config_flag="", cli_prefix="app"))
        assert static["app.fn.bind"].note == (
            "Dotted import path for the 'fn' callable "
            "(function or class; the --FLAG.args.PARAM flags are partially applied to it)."
        )
        argv = ["--app.n.call", f"{__name__}._twice"]
        typed = _specs_by_name(build_dynamic_flags(_TypedCallConfig, argv, config_flag="", cli_prefix="app"))
        assert "--FLAG.args.PARAM" in typed["app.n.call"].note
        assert "'n'" in typed["app.n.call"].note

    def test_a_unions_call_is_the_unions(self) -> None:
        """Beside a struct variant, ``call`` computes the union's value, the other openers the Callable."""
        specs = _specs_by_name(build_static_flags(_CallableOrLevelCfg, config_flag=""))
        assert specs["f.call"].note == (
            "Dotted import path of the function to call with the --FLAG.args.PARAM flags; "
            "its result is the value of 'f'."
        )
        assert specs["f.bind"].note.startswith("Dotted import path for the 'f' callable (")
        assert specs["f.classfn"].note.startswith("Dotted import path for the 'f' callable (")

    def test_the_tag_beside_a_callable_also_names_a_callable_class(self) -> None:
        """A class no struct variant holds builds the Callable variant, so the tag's help says so."""
        specs = _specs_by_name(build_static_flags(_CallableOrLevelCfg, config_flag=""))
        assert specs["f.class"].metavar == "DOTTED.CLASS.PATH"
        assert "or a callable class to instantiate as its callable" in specs["f.class"].note

    def test_the_tag_beside_structs_alone_names_a_variant(self) -> None:
        """Without a Callable, a tag names a variant only."""
        notes = [s.note for s in build_static_flags(_RootDBConfig, config_flag="")]
        assert not any("callable" in note for note in notes)

    def test_a_root_unions_openers(self) -> None:
        """At the root there is no field to name: the root callable and the root value."""
        specs = _specs_by_name(build_static_flags(Callable[[int], int] | _UnionLevel, config_flag=""))
        assert specs["bind"].note == (
            "Dotted import path for the root callable "
            "(function or class; the --FLAG.args.PARAM flags are partially applied to it)."
        )
        assert specs["call"].note == (
            "Dotted import path of the function to call with the --FLAG.args.PARAM flags; its result is the root value."
        )
        assert "or a callable class to instantiate as its callable" in specs["class"].note


# ---------------------------------------------------------------------------
# The bare-string shorthand refined by a sibling flag
# ---------------------------------------------------------------------------


def _shout(name: str, punct: str = ".") -> str:
    """Module-level function whose second parameter is a bind target."""
    return f"{name.upper()}{punct}"


@dataclass
class _ScalarThenSubkey:
    """A dict field: it has no bare-scalar shorthand, so a scalar there means nothing."""

    d: dict[str, str] | None = None


@dataclass
class _CallableHolder:
    """A callable field named so no path segment reads as a directive."""

    hook: Callable[[str], str] | None = None


@dataclass
class _NestedCallable:
    """A callable field one level down, so the shorthand sits below the root."""

    inner: _CallableHolder = dataclasses_field(default_factory=_CallableHolder)


class TestShorthandRefinementContract:
    """A whole value followed by a sibling subkey resolves, in every channel and front-end.

    ``--fn <path>`` is the documented shorthand for ``--fn.bind <path>``, so an argument
    ``--fn.args.<param>`` refines it exactly as it refines the explicit opener.  A field
    with no such shorthand keeps last-write-wins: the subkey opens the scalar away.
    """

    def test_shorthand_then_bind_via_cli(self, loader: ConfargLoader) -> None:
        """The shorthand names the target; ``--fn.args.<param>`` partially applies it."""
        cfg = loader.load(
            _CallableConfig,
            argv=["--fn", f"{__name__}._shout", "--fn.args.punct", "!"],
            env={},
        )
        assert cfg.fn("hi") == "HI!"

    def test_shorthand_matches_explicit_opener(self, loader: ConfargLoader) -> None:
        """``--fn X`` and ``--fn.bind X`` merge to the same dict once an argument flag joins them."""
        shorthand = loader.merge(
            _CallableConfig,
            argv=["--fn", f"{__name__}._shout", "--fn.args.punct", "!"],
            env={},
        )
        explicit = loader.merge(
            _CallableConfig,
            argv=["--fn.bind", f"{__name__}._shout", "--fn.args.punct", "!"],
            env={},
        )
        assert shorthand == explicit

    def test_shorthand_then_bind_via_env(self, loader: ConfargLoader) -> None:
        """The env channel spells the same pair and reaches the same callable."""
        cfg = loader.load(
            _CallableConfig,
            argv=[],
            env={"APP_FN": f"{__name__}._shout", "APP_FN__ARGS__PUNCT": "!"},
            env_prefix="APP_",
        )
        assert cfg.fn("hi") == "HI!"

    def test_explicit_opener_wins_over_shorthand(self, loader: ConfargLoader) -> None:
        """An opener flag beats the shorthand it refines, as it beats a whole-value blob."""
        cfg = loader.load(
            _CallableConfig,
            argv=["--fn", f"{__name__}._shout", "--fn.bind", "str.upper"],
            env={},
        )
        assert cfg.fn("hi") == "HI"

    def test_subkey_opens_a_scalar_with_no_shorthand(self, loader: ConfargLoader) -> None:
        """A dict field has no shorthand, so the later subkey replaces the scalar."""
        merged = loader.merge(_ScalarThenSubkey, argv=["--d", "oops", "--d.c", "x"], env={})
        assert merged == {"d": {"c": "x"}}

    def test_an_opener_delete_replaces_the_shorthand(self, loader: ConfargLoader) -> None:
        """A delete of the opener is a rival spelling of the target, so it replaces the shorthand."""
        merged = loader.merge(_CallableConfig, argv=["--fn", f"{__name__}._shout", "--fn.bind-"], env={})
        assert merged == {"fn": {"bind": DICT_DELETE}}

    def test_shorthand_survives_an_argument_delete(self, loader: ConfargLoader) -> None:
        """A delete travels with the patch ops, and must still open the shorthand (BUG-24)."""
        merged = loader.merge(_CallableConfig, argv=["--fn", f"{__name__}._shout", "--fn.args.punct-"], env={})
        assert merged == {"fn": {"bind": f"{__name__}._shout", "args": {"punct": DICT_DELETE}}}

    def test_nested_shorthand_survives_a_delete(self, loader: ConfargLoader) -> None:
        """The shorthand is opened wherever it sits, not only at the root."""
        merged = loader.merge(
            _NestedCallable,
            argv=["--inner.hook", f"{__name__}._shout", "--inner.hook.args.punct-"],
            env={},
        )
        assert merged == {"inner": {"hook": {"bind": f"{__name__}._shout", "args": {"punct": DICT_DELETE}}}}


def _exclaim(name: str) -> str:
    """A target with no ``punct`` parameter, which a stale argument would not fit."""
    return f"{name}!"


def _whisper(name: str, punct: str = ".") -> str:
    """A target sharing ``_shout``'s parameters, which a stale argument would fit silently."""
    return f"{name.lower()}{punct}"


@dataclass
class _RestatedTask:
    """A struct whose subclass the tag names."""

    retries: int = 0
    tags: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _RestatedSubTask(_RestatedTask):
    """A subclass with a field its base lacks."""

    extra: int = 0


@dataclass
class _Restated:
    """A Callable field and a struct field, each restated within one source."""

    fn: Callable[[str], str] | None = None
    task: _RestatedTask = dataclasses_field(default_factory=_RestatedTask)


@dataclass
class _RestatedBelow:
    """Tagged structs reached through an appended item and through keys argv spells more than one way."""

    items: list[_RestatedTask] = dataclasses_field(default_factory=list)
    colors: dict[_KeyColor, _RestatedTask] = dataclasses_field(default_factory=dict)
    flags: dict[bool, _RestatedTask] = dataclasses_field(default_factory=dict)


class TestARestatedOpenerStartsAfreshContract:
    """Within one source, a second opener or tag at a node starts it afresh, as a higher layer's does (BUG-238).

    The arguments and fields written for the first target go with it. The first opener stays
    order-free.
    """

    def test_a_restated_bind_drops_the_arguments(self, loader: ConfargLoader) -> None:
        """The new target takes the same parameter, so a stale argument would bind with no error."""
        argv = ["--fn.bind", f"{__name__}._shout", "--fn.args.punct", "!", "--fn.bind", f"{__name__}._whisper"]
        cfg = loader.load(_Restated, argv=argv, env={})
        assert cfg.fn is not None
        assert cfg.fn("HI") == "hi."

    def test_an_opener_after_a_whole_value_drops_its_arguments(self, loader: ConfargLoader) -> None:
        """A ``{…}`` value names a target too, which a later opener flag replaces whole."""
        blob = json.dumps({"bind": f"{__name__}._shout", "args": {"punct": "!"}})
        cfg = loader.load(_Restated, argv=["--fn", blob, "--fn.bind", f"{__name__}._whisper"], env={})
        assert cfg.fn is not None
        assert cfg.fn("HI") == "hi."

    def test_an_opener_variable_after_a_whole_value_drops_its_arguments(self, loader: ConfargLoader) -> None:
        """The environment spells the same pair, the broader variable first."""
        env = {
            "APP_FN": json.dumps({"bind": f"{__name__}._shout", "args": {"punct": "!"}}),
            "APP_FN__BIND": f"{__name__}._whisper",
        }
        cfg = loader.load(_Restated, argv=[], env=env, env_prefix="APP_")
        assert cfg.fn is not None
        assert cfg.fn("HI") == "hi."

    def test_a_restated_tag_drops_the_fields(self, loader: ConfargLoader) -> None:
        """The fields of the class first named do not reach the one named next."""
        argv = ["--task.class", f"{__name__}._RestatedSubTask", "--task.extra", "1"]
        argv += ["--task.class", f"{__name__}._RestatedTask"]
        assert loader.load(_Restated, argv=argv, env={}).task == _RestatedTask()

    @pytest.mark.parametrize(
        ("first", "again", "expected"),
        [
            pytest.param(
                "items.-1",
                "items.-1",
                _RestatedBelow(items=[_RestatedTask()]),
                id="appended-item",
            ),
            pytest.param(
                "colors.RED",
                "colors.r",
                _RestatedBelow(colors={_KeyColor.RED: _RestatedTask()}),
                id="enum-key",
            ),
            pytest.param(
                "flags.true",
                "flags.True",
                _RestatedBelow(flags={True: _RestatedTask()}),
                id="bool-key",
            ),
        ],
    )
    def test_a_restated_tag_below_a_node_the_path_reaches_by_its_identity(
        self,
        loader: ConfargLoader,
        first: str,
        again: str,
        expected: _RestatedBelow,
    ) -> None:
        """The restart finds the node the way the write does: through an appended item, by the key's identity."""
        argv = ["--items+", "{}"] if first.startswith("items") else []
        argv += [f"--{first}.class", f"{__name__}._RestatedSubTask", f"--{first}.extra", "1"]
        argv += [f"--{again}.class", f"{__name__}._RestatedTask"]
        assert loader.load(_RestatedBelow, argv=argv, env={}) == expected

    @pytest.mark.parametrize(
        ("first", "again"),
        [
            pytest.param("items.-1", "items.-1", id="appended-item"),
            pytest.param("colors.RED", "colors.r", id="enum-key"),
            pytest.param("flags.true", "flags.True", id="bool-key"),
        ],
    )
    def test_a_restated_tag_below_a_node_drops_its_runs(
        self,
        loader: ConfargLoader,
        first: str,
        again: str,
    ) -> None:
        """The tokens a list flag collected for the first class do not reach the one restated under another spelling."""
        argv = ["--items+", "{}"] if first.startswith("items") else []
        argv += [f"--{first}.class", f"{__name__}._RestatedSubTask", f"--{first}.tags", "a"]
        argv += [f"--{again}.class", f"{__name__}._RestatedTask", f"--{first}.tags", "c"]
        cfg = loader.load(_RestatedBelow, argv=argv, env={})
        assert [*cfg.items, *cfg.colors.values(), *cfg.flags.values()] == [_RestatedTask(tags=["c"])]

    def test_a_first_tag_keeps_the_fields_before_it(self, loader: ConfargLoader) -> None:
        """A tag after fields restates nothing: the fields are the class's."""
        argv = ["--task.retries", "1", "--task.class", f"{__name__}._RestatedSubTask"]
        assert loader.load(_Restated, argv=argv, env={}).task == _RestatedSubTask(retries=1)

    def test_a_first_opener_keeps_the_arguments_before_it(self, loader: ConfargLoader) -> None:
        """Arguments typed before the opener are its arguments."""
        cfg = loader.load(_Restated, argv=["--fn.args.punct", "!", "--fn.bind", f"{__name__}._whisper"], env={})
        assert cfg.fn is not None
        assert cfg.fn("HI") == "hi!"

    def test_a_path_through_an_opener_restates_nothing(self, loader: ConfargLoader) -> None:
        """``--fn.bind.x`` refines the nested target the earlier flags named."""
        argv = ["--fn.bind.class", f"{__name__}._Multiplier", "--fn.bind.k", "2", "--fn.bind.k", "3"]
        merged = loader.merge(_Restated, argv=argv, env={})
        assert merged == {"fn": {"bind": {"class": f"{__name__}._Multiplier", "k": 3}}}


@dataclass
class _SelfNamedBox[T]:
    """A generic struct with a subclass, so it demands its tag."""

    v: int = 0


@dataclass
class _SelfNamedSubBox[T](_SelfNamedBox[T]):
    """The subclass that makes its base demand the tag."""

    w: int = 0


@dataclass
class _SelfNamed:
    """A field typed by a base with subclasses, and one by a parameterized generic base."""

    task: _RestatedTask = dataclasses_field(default_factory=_RestatedTask)
    box: _SelfNamedBox[int] = dataclasses_field(default_factory=_SelfNamedBox)


class TestATagNamingTheBaseItselfContract:
    """A tag naming the class its field declares builds that class from its own flags (BUG-358).

    A struct naming itself registers its own flags once, not again without end.
    """

    def test_a_base_named_by_its_tag(self, loader: ConfargLoader) -> None:
        """The base, which has a subclass, is the class the tag names."""
        argv = ["--task.class", f"{__name__}._RestatedTask", "--task.retries", "3"]
        assert loader.load(_SelfNamed, argv=argv, env={}).task == _RestatedTask(retries=3)

    def test_a_generic_base_named_by_its_tag(self, loader: ConfargLoader) -> None:
        """The tag binds ``_SelfNamedBox[int]``, equal to the field's type though not the same object."""
        argv = ["--box.class", f"{__name__}._SelfNamedBox", "--box.v", "3"]
        assert loader.load(_SelfNamed, argv=argv, env={}).box == _SelfNamedBox(v=3)


@dataclass
class _AloneBase:
    """A base whose subclasses a tag chooses between."""


@dataclass
class _AloneS1(_AloneBase):
    """The subclass the tags name, itself a base."""

    one: int = 1


@dataclass
class _AloneS11(_AloneS1):
    """A subclass of the named class, which the tag does not build."""

    eleven: int = 11


@dataclass
class _AloneS2(_AloneBase):
    """The sibling of the named class."""

    two: int = 2


@dataclass
class _AloneOther:
    """A struct unrelated to the base."""

    oth: int = 0


@dataclass
class _Alone:
    """A field typed by a base, a union of its subclasses, and a union of the base with another struct."""

    item: _AloneBase = dataclasses_field(default_factory=_AloneBase)
    u: _AloneS1 | _AloneS2 = dataclasses_field(default_factory=_AloneS1)
    w: _AloneBase | _AloneOther = dataclasses_field(default_factory=_AloneOther)


def _members_below(flags: set[str], node: str) -> set[str]:
    """Return the members registered below *node*, its class key aside."""
    return {f.removeprefix(f"{node}.") for f in flags if f.startswith(f"{node}.")} - {"class"}


class TestANamedNodeRegistersItsClassAloneContract:
    """A node that names a class registers that class's fields and no other's (BUG-360).

    Help and completion offer no flag the parse refuses.
    """

    @pytest.mark.parametrize(
        ("node", "named", "members"),
        [
            pytest.param("item", "_AloneS1", {"one"}, id="a-subclass-below-its-base"),
            pytest.param("item", "_AloneS11", {"one", "eleven"}, id="a-subclass-below-a-subclass"),
            pytest.param("item", "_AloneBase", set(), id="the-base-itself"),
            pytest.param("u", "_AloneS1", {"one"}, id="a-union-variant"),
            pytest.param("u", "_AloneS11", {"one", "eleven"}, id="a-subclass-of-a-union-variant"),
            pytest.param("w", "_AloneS1", {"one"}, id="a-subclass-of-a-base-variant"),
            pytest.param("w", "_AloneOther", {"oth"}, id="the-other-variant"),
        ],
    )
    def test_the_named_class_alone(
        self,
        populating_loader: ConfargLoader,
        node: str,
        named: str,
        members: set[str],
    ) -> None:
        """The node lists the members of the class the tag builds there, and none of its siblings' or subclasses'."""
        flags = populating_loader.registered_flags(_Alone, argv=[f"--{node}.class", f"{__name__}.{named}"])
        assert flags is not None
        assert _members_below(flags, node) == members

    @pytest.mark.parametrize("node", ["item", "u"])
    def test_a_restated_tag_lists_each_class_it_names(self, populating_loader: ConfargLoader, node: str) -> None:
        """A tag argv restates types the flags written under each class it names by that class."""
        argv = [f"--{node}.class", f"{__name__}._AloneS1", f"--{node}.class", f"{__name__}._AloneS2"]
        flags = populating_loader.registered_flags(_Alone, argv=argv)
        assert flags is not None
        assert _members_below(flags, node) == {"one", "two"}

    def test_a_tag_a_whole_value_holds(self, populating_loader: ConfargLoader) -> None:
        """A whole ``{…}`` value's class key names the node as a ``--<path>.class`` flag does."""
        flags = populating_loader.registered_flags(
            _Alone,
            argv=["--item", json.dumps({"class": f"{__name__}._AloneS1"})],
        )
        assert flags is not None
        assert _members_below(flags, "item") == {"one"}

    def test_a_whole_value_restating_the_tag(self, loader: ConfargLoader) -> None:
        """A flag below the class a whole value names after argv's tag is that class's member."""
        restated = json.dumps({"class": f"{__name__}._AloneS2"})
        argv = ["--item.class", f"{__name__}._AloneS1", "--item", restated, "--item.two", "3"]
        assert loader.load(_Alone, argv=argv, env={}).item == _AloneS2(two=3)

    def test_a_root_union(self, populating_loader: ConfargLoader) -> None:
        """A tag on a union target lists the variant it names alone."""
        flags = populating_loader.registered_flags(_AloneS1 | _AloneS2, argv=["--class", f"{__name__}._AloneS1"])
        assert flags is not None
        assert {"one"} <= flags
        assert not {"two", "eleven"} & flags

    def test_a_tag_from_a_layer_below_argv(self, populating_loader: ConfargLoader, tmp_path: Path) -> None:
        """A tag a ``--config`` file holds names the node as argv's does."""
        config = tmp_path / "c.json"
        config.write_text(json.dumps({"item": {"class": f"{__name__}._AloneS2"}}))
        flags = populating_loader.registered_flags(_Alone, argv=["--config", str(config)])
        assert flags is not None
        assert _members_below(flags, "item") == {"two"}

    @pytest.mark.parametrize("layer", ["files", "env"])
    def test_a_tag_below_an_empty_argv(self, populating_loader: ConfargLoader, tmp_path: Path, layer: str) -> None:
        """A layer below argv names the node with nothing on argv, as with a token: an empty line completes by it."""
        named = f"{__name__}._AloneS2"
        config = tmp_path / "c.json"
        config.write_text(json.dumps({"item": {"class": named}}))
        sources: dict[str, Any] = (
            {"files": [config]} if layer == "files" else {"env": {"APP_ITEM__CLASS": named}, "env_prefix": "APP_"}
        )
        flags = populating_loader.registered_flags(_Alone, argv=[], **sources)
        assert flags is not None
        assert _members_below(flags, "item") == {"two"}

    @pytest.mark.parametrize(
        "tag",
        [
            pytest.param("no.such.module.Class", id="unimportable"),
            pytest.param(f"{__name__}._AloneOther", id="no-subclass"),
            pytest.param("${defaults.kind}", id="an-expression"),
        ],
    )
    def test_a_tag_naming_no_class_lists_every_subclass(self, populating_loader: ConfargLoader, tag: str) -> None:
        """A tag registration reads no class from leaves the node unnamed, as the parse's walk does."""
        flags = populating_loader.registered_flags(_Alone, argv=["--item.class", tag])
        assert flags is not None
        assert _members_below(flags, "item") == {"one", "eleven", "two"}

    @pytest.mark.parametrize(
        ("node", "named", "member"),
        [
            pytest.param("item", "_AloneS1", "eleven", id="a-subclass-of-the-named-class"),
            pytest.param("item", "_AloneBase", "one", id="a-subclass-of-the-named-base"),
            pytest.param("u", "_AloneS1", "eleven", id="a-subclass-of-the-named-variant"),
        ],
    )
    def test_a_member_of_a_subclass_of_the_named_class_is_refused_at_parse(
        self,
        loader: ConfargLoader,
        node: str,
        named: str,
        member: str,
    ) -> None:
        """The named class is the one built, so a member only its subclasses declare is an unknown argument."""
        argv = [f"--{node}.class", f"{__name__}.{named}", f"--{node}.{member}", "5"]
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_Alone, argv=argv, env={})

    @pytest.mark.parametrize(
        ("node", "named", "member"),
        [
            pytest.param("item", "_AloneS1", "eleven", id="a-subclass-of-the-named-class"),
            pytest.param("item", "_AloneS1", "two", id="a-sibling-of-the-named-class"),
            pytest.param("u", "_AloneS1", "eleven", id="a-subclass-of-the-named-variant"),
            pytest.param("u", "_AloneS1", "two", id="a-sibling-variant"),
        ],
    )
    def test_the_environment_reads_the_named_class_alone(
        self,
        loader: ConfargLoader,
        node: str,
        named: str,
        member: str,
    ) -> None:
        """A variable below a named node matches a field of the named class alone, as argv's flag does."""
        prefix = f"APP_{node.upper()}__"
        env = {f"{prefix}CLASS": f"{__name__}.{named}", f"{prefix}{member.upper()}": "5"}
        with pytest.raises(ConfargError, match="has no matching field"):
            loader.merge(_Alone, argv=[], env=env, env_prefix="APP_")


@dataclass
class _SlotApp:
    """A slot any class may fill, named by its class key."""

    slot: Any = None


@dataclass
class _SlotFlat:
    a: int = 0


@dataclass
class _SlotSelfHolding:
    a: int = 0
    child: _SlotSelfHolding | None = None


@dataclass
class _SlotPing:
    a: int = 0
    pong: _SlotPong | None = None


@dataclass
class _SlotPong:
    b: int = 0
    ping: _SlotPing | None = None


@dataclass
class _SlotInner:
    x: int = 0


@dataclass
class _SlotOuter:
    inner: _SlotInner = dataclasses_field(default_factory=_SlotInner)


@dataclass
class _SlotCycleBase:
    a: int = 0
    kid: _SlotCycleBase | None = None


@dataclass
class _SlotCycleSub(_SlotCycleBase):
    extra: int = 0


@dataclass
class _SlotMid:
    """A root holding the slot one level down, so the slot's holder lies between the root and the slot."""

    mid: _SlotApp = dataclasses_field(default_factory=_SlotApp)


@dataclass
class _SlotBack:
    """A class holding the slot's holder: named in the slot, it holds a node already on the path."""

    y: int = 0
    holder: _SlotApp | None = None


class TestAClassAnAnySlotNamesContract:
    """A class the class key names below an ``Any`` registers its fields as a field typed by it does.

    ``--slot.inner.x`` is offered as it is accepted; the walk below it stops at a node already on its path (BUG-225).
    """

    @pytest.mark.parametrize(
        ("cls", "expected"),
        [
            pytest.param(_SlotFlat, {"a"}, id="flat"),
            pytest.param(_SlotSelfHolding, {"a", "child"}, id="self-holding"),
            pytest.param(_SlotPing, {"a", "pong", "pong.b", "pong.ping"}, id="mutual"),
            pytest.param(_SlotOuter, {"inner", "inner.x"}, id="nested-not-cut"),
            pytest.param(
                _SlotCycleSub,
                # the base is entered once, below the subclass, then is on the path
                {"a", "extra", "kid", "kid.a", "kid.class", "kid.extra", "kid.kid"},
                id="through-a-subclass",
            ),
        ],
    )
    def test_the_named_class_down_to_the_node_on_its_path(
        self,
        populating_loader: ConfargLoader,
        cls: type,
        expected: set[str],
    ) -> None:
        """The class's flags are offered down to the node already on the path, which keeps its whole-value flag."""
        flags = populating_loader.registered_flags(_SlotApp, argv=["--slot.class", f"{__name__}.{cls.__qualname__}"])
        assert flags is not None
        assert {f.removeprefix("slot.") for f in flags if f.startswith("slot.")} - {"class"} == expected

    @pytest.mark.parametrize("root", [_SlotApp, _SlotMid], ids=["at-the-root", "one-level-down"])
    def test_the_slot_holder_is_on_the_path(self, populating_loader: ConfargLoader, root: type) -> None:
        """Every node from the root down to the slot is on the path, as in the static walk: the holder stays flat."""
        slot = "slot" if root is _SlotApp else "mid.slot"
        flags = populating_loader.registered_flags(root, argv=[f"--{slot}.class", f"{__name__}._SlotBack"])
        assert flags is not None
        assert {f.removeprefix(f"{slot}.") for f in flags if f.startswith(f"{slot}.")} == {"class", "y", "holder"}

    def test_under_a_prefix(self, populating_loader: ConfargLoader) -> None:
        """The stop holds below a ``cli_prefix``, where the flags land under it."""
        argv = ["--app.slot.class", f"{__name__}._SlotSelfHolding"]
        flags = populating_loader.registered_flags(_SlotApp, argv=argv, cli_prefix="app")
        assert flags is not None
        assert {"app.slot.a", "app.slot.child"} <= flags
        assert not [f for f in flags if f.startswith("app.slot.child.")]

    def test_a_member_below_a_nested_struct_builds(self, loader: ConfargLoader) -> None:
        """What is offered is accepted: the nested member builds on every front-end."""
        argv = ["--slot.class", f"{__name__}._SlotOuter", "--slot.inner.x", "5"]
        assert loader.load(_SlotApp, argv=argv, env={}).slot == _SlotOuter(inner=_SlotInner(x=5))


@dataclass
class _UnderInner:
    """The base a class key below a named node chooses a subclass of."""

    a: int = 0


@dataclass
class _UnderInnerA1(_UnderInner):
    """The subclass the class key names."""

    a1: int = 0


@dataclass
class _UnderInnerA2(_UnderInner):
    """Its sibling, which the class key does not build."""

    a2: int = 0


@dataclass
class _UnderS1:
    """The variant that types ``inner`` by the base."""

    inner: _UnderInner = dataclasses_field(default_factory=_UnderInner)


@dataclass
class _UnderS2:
    """The variant that types ``inner`` apart."""

    inner: int = 0


@dataclass
class _UnderBase:
    """A base whose subclasses type ``inner`` apart."""


@dataclass
class _UnderB1(_UnderBase):
    """The subclass that types ``inner`` by the base."""

    inner: _UnderInner = dataclasses_field(default_factory=_UnderInner)


@dataclass
class _UnderB2(_UnderBase):
    """The subclass that types ``inner`` apart."""

    inner: int = 0


@dataclass
class _Under:
    """A union field and a base field whose variants and subclasses type ``inner`` apart."""

    u: _UnderS1 | _UnderS2 = dataclasses_field(default_factory=_UnderS1)
    item: _UnderBase = dataclasses_field(default_factory=_UnderBase)


class TestAClassKeyBelowANamedNodeContract:
    """A class key below a node another naming types is read by that naming (BUG-362).

    Below a union or a base whose variants type a member apart, the naming above decides which
    field reads the value, so the class key there names a class rather than nothing.
    """

    _A1 = json.dumps({"class": f"{__name__}._UnderInnerA1"})

    @pytest.mark.parametrize(
        ("node", "argv", "file"),
        [
            pytest.param("u", ["--u.class", f"{__name__}._UnderS1", "--u.inner", _A1], None, id="a-tag-flag"),
            pytest.param(
                "u",
                ["--u", json.dumps({"class": f"{__name__}._UnderS1"}), "--u.inner", _A1],
                None,
                id="a-tag-in-a-whole-value",
            ),
            pytest.param(
                "u",
                ["--u", json.dumps({"class": f"{__name__}._UnderS1", "inner": json.loads(_A1)})],
                None,
                id="one-whole-value",
            ),
            pytest.param("u", ["--u.inner", _A1], {"u": {"class": f"{__name__}._UnderS1"}}, id="a-tag-in-a-file"),
            pytest.param(
                "u",
                [],
                {"u": {"class": f"{__name__}._UnderS1", "inner": json.loads(_A1)}},
                id="a-file-alone",
            ),
            pytest.param(
                "item",
                ["--item.class", f"{__name__}._UnderB1", "--item.inner", _A1],
                None,
                id="a-subclass-tag-flag",
            ),
            pytest.param(
                "item",
                ["--item", json.dumps({"class": f"{__name__}._UnderB1", "inner": json.loads(_A1)})],
                None,
                id="a-subclass-in-one-whole-value",
            ),
            pytest.param(
                "item",
                ["--item.inner", _A1],
                {"item": {"class": f"{__name__}._UnderB1"}},
                id="a-subclass-tag-in-a-file",
            ),
        ],
    )
    def test_the_class_the_key_names_registers_alone(
        self,
        populating_loader: ConfargLoader,
        tmp_path: Path,
        node: str,
        argv: list[str],
        file: dict[str, Any] | None,
    ) -> None:
        """The member lists the fields of the class its key names, and the build is that class."""
        if file is not None:
            config = tmp_path / "c.json"
            config.write_text(json.dumps(file))
            argv = ["--config", str(config), *argv]
        flags = populating_loader.registered_flags(_Under, argv=argv)
        assert flags is not None
        assert _members_below(flags, f"{node}.inner") == {"a", "a1"}
        built = getattr(populating_loader.load(_Under, argv=argv, env={}), node).inner
        assert built == _UnderInnerA1()

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--u.inner", _A1, "--u.class", f"{__name__}._UnderS1"], id="a-tag-after-the-value"),
            pytest.param(
                ["--u.class", f"{__name__}._UnderS2", "--u.inner", _A1, "--u.class", f"{__name__}._UnderS1"],
                id="a-tag-typing-the-member-apart-before-the-value",
            ),
        ],
    )
    def test_a_value_is_typed_by_the_naming_written_before_it(
        self,
        populating_loader: ConfargLoader,
        argv: list[str],
    ) -> None:
        """A value the loop reads as text, no tag naming the node yet that reads it whole, names nothing."""
        flags = populating_loader.registered_flags(_Under, argv=argv)
        assert flags is not None
        assert _members_below(flags, "u.inner") == {"a", "a1", "a2"}


@dataclass
class _LayeredTypes:
    """A field of each type whose keys the merge reads differently."""

    labels: dict[str, str] = dataclasses_field(default_factory=dict)
    fn: Callable[[str], str] | None = None
    n: int = 0


class TestTheTypeDecidesAcrossLayersContract:
    """What a key above means to what a lower layer set is the type's to say, in every channel and front-end.

    The key alone does not decide: a tag-spelled key does not replace a dict's entries, the
    arguments below a shorthand a file sets refine it (BUG-232), and a ``bind:`` replaces the
    spec below it (BUG-231).
    """

    def test_a_tag_key_in_a_dict_refines_the_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--labels.class`` and ``APP_LABELS__CLASS`` add an entry: a dict holds ``class`` as data."""
        base = tmp_yaml("labels: {team: ml}\n")
        expected = {"team": "ml", "class": "confidential"}
        cli = loader.load(_LayeredTypes, argv=["--labels.class", "confidential"], env={}, files=[base])
        assert cli.labels == expected
        env = {"APP_LABELS__CLASS": "confidential"}
        assert loader.load(_LayeredTypes, argv=[], env=env, env_prefix="APP_", files=[base]).labels == expected

    def test_a_tag_key_refines_a_root_json(self, loader: ConfargLoader) -> None:
        """Within one source too: a field folds over the root ``--json`` object by its type."""
        argv = ["--json", json.dumps({"labels": {"team": "ml"}}), "--labels.class", "x"]
        assert loader.load(_LayeredTypes, argv=argv, env={}).labels == {"team": "ml", "class": "x"}

    def test_args_refine_the_shorthand_a_file_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The target a file named by its bare path stays under the arguments a flag or a variable adds."""
        base = tmp_yaml(f"fn: {__name__}._shout\n")
        cli = loader.load(_LayeredTypes, argv=["--fn.args.punct", "!"], env={}, files=[base])
        assert cli.fn is not None
        assert cli.fn("hi") == "HI!"
        env = {"APP_FN__ARGS__PUNCT": "!"}
        from_env = loader.load(_LayeredTypes, argv=[], env=env, env_prefix="APP_", files=[base])
        assert from_env.fn is not None
        assert from_env.fn("hi") == "HI!"

    def test_an_opener_replaces_the_spec_a_file_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--fn.bind`` names a new target: the file's arguments are the old one's."""
        base = tmp_yaml(f"fn: {{bind: {__name__}._shout, args: {{punct: '?'}}}}\n")
        cli = loader.load(_LayeredTypes, argv=["--fn.bind", f"{__name__}._exclaim"], env={}, files=[base])
        assert cli.fn is not None
        assert cli.fn("hi") == "hi!"
        env = {"APP_FN__BIND": f"{__name__}._exclaim"}
        from_env = loader.load(_LayeredTypes, argv=[], env=env, env_prefix="APP_", files=[base])
        assert from_env.fn is not None
        assert from_env.fn("hi") == "hi!"

    def test_a_path_through_a_call_refines_the_target_a_file_set(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--n.call.k`` refines the nested target: it names none, so the file's spec stays."""
        base = tmp_yaml(f"n: {{call: {{classfn: {__name__}._ClassfnOwner.scale, k: 1}}, args: {{k: 2}}}}\n")
        assert loader.load(_LayeredTypes, argv=["--n.call.k", "3"], env={}, files=[base]).n == 6
        env = {"APP_N__CALL__K": "3"}
        assert loader.load(_LayeredTypes, argv=[], env=env, env_prefix="APP_", files=[base]).n == 6


@dataclass
class _TagSpelledLabelsJob:
    """A class a tag can select beside a dict variant."""

    kind: str = "batch"


@dataclass
class _TagSpelledLabels:
    """A dict variant beside a variant no tag selects, and beside one a tag selects; a union reading no dict."""

    labels: int | dict[str, str] = 0
    job: _TagSpelledLabelsJob | dict[str, str] = dataclasses_field(default_factory=dict)
    nested: int | dict[str, dict[str, str]] = 0
    plain: int | str = 0


class TestATagSpelledKeyInAUnionWithADictContract:
    """A union no tag selects a variant of holds a ``class`` key as its dict variant's data (BUG-276).

    ``int | dict[str, str]`` holds ``{class: confidential}`` as a lone ``dict[str, str]`` does,
    as an entry.
    """

    def test_a_dict_variant_holds_the_key_over_a_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--labels.class`` and ``APP_LABELS__CLASS`` add an entry beside the file's, as on a lone dict."""
        base = tmp_yaml("labels: {team: ml}\n")
        expected = {"team": "ml", "class": "confidential"}
        argv = ["--labels.class", "confidential"]
        assert loader.merge(_TagSpelledLabels, argv=argv, env={}, files=[base]) == {"labels": expected}
        assert loader.load(_TagSpelledLabels, argv=argv, env={}, files=[base]).labels == expected
        env = {"APP_LABELS__CLASS": "confidential"}
        assert loader.load(_TagSpelledLabels, argv=[], env=env, env_prefix="APP_", files=[base]).labels == expected

    def test_a_variant_a_tag_selects_keeps_the_tag(self, loader: ConfargLoader) -> None:
        """Beside a struct variant the key is still the tag, so a class that does not import is refused."""
        with pytest.raises(TypeCoercionError, match="Cannot import class 'confidential'"):
            loader.load(_TagSpelledLabels, argv=["--job.class", "confidential"], env={})

    def test_the_entry_is_never_imported(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        tmp_yaml,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No channel imports the module an entry spells: the tag pre-import and the default layer read it as data.

        Neither reads an unshadowed ``class`` key as a tag where construction holds the entry as
        data. Nor does the pre-import import a tag the union refuses unimported, as ``int | str`` does.
        """
        (tmp_path / "bug276_entry.py").write_text(
            "import pathlib\npathlib.Path(__file__).with_suffix('.ran').touch()\n",
        )
        ran = tmp_path / "bug276_entry.ran"
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.delitem(sys.modules, "bug276_entry", raising=False)
        expected = {"class": "bug276_entry.Thing"}
        base = tmp_yaml("labels: {class: bug276_entry.Thing}\n")
        assert loader.load(_TagSpelledLabels, argv=["--labels.class", "bug276_entry.Thing"], env={}).labels == expected
        env = {"APP_LABELS__CLASS": "bug276_entry.Thing"}
        assert loader.load(_TagSpelledLabels, argv=[], env=env, env_prefix="APP_").labels == expected
        assert loader.load(_TagSpelledLabels, argv=[], env={}, files=[base]).labels == expected
        assert confarg.build(_TagSpelledLabels, {"labels": expected}).labels == expected
        with pytest.raises(TypeCoercionError, match="picks the class"):
            loader.load(_TagSpelledLabels, argv=["--plain.class", "bug276_entry.Thing"], env={})
        assert not ran.exists()

    def test_an_entry_beside_the_key_merges_as_the_dict_variant_reads_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An entry's dict refines the one below whatever key stands beside it, as on a lone dict.

        The merge walk typed the node's entries by the tag where it held a ``class`` key, so a
        ``class`` key inside ``a`` replaced the ``a`` below instead of refining it.
        """
        base = tmp_yaml("nested: {class: {k: v}, a: {team: ml}}\n", "base.yaml")
        over = tmp_yaml("nested: {a: {class: c}}\n", "over.yaml")
        expected = {"class": {"k": "v"}, "a": {"team": "ml", "class": "c"}}
        assert loader.load(_TagSpelledLabels, argv=[], env={}, files=[base, over]).nested == expected


@dataclass
class _TagSpelledEntries:
    """Types no class flag selects a class at: a lone dict, a leaf, a union whose dict variant holds the key."""

    labels: dict[str, str] = dataclasses_field(default_factory=dict)
    n: int = 0
    u: int | dict[str, str] = 0


#: The classes of the import-before-registration probes, laid out per test so a subclass is new to each.
_BUG286_BASE = """
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Inner:
    b: int = 0


@dataclass
class A:
    f: Inner | None = None


@dataclass
class B:
    f: int = 0


@dataclass
class Base:
    a: int = 0


class Maker:
    def __init__(self, inner: Base) -> None:
        self.inner = inner

    def __call__(self) -> int:
        return 1


@dataclass
class OBase:
    extra: int = 0


@dataclass
class Fork:
    x: A | B = field(default_factory=B)


@dataclass
class WithMaker:
    fn: Callable[[], int] | None = None


@dataclass
class Overridden:
    o: OBase = field(default_factory=OBase)
"""

#: Subclasses nobody imports but a tag; ``{base}`` is the base module's name.
_BUG286_SUB = """
from dataclasses import dataclass, field

from {base} import Base, Inner, OBase


@dataclass
class InnerSub(Inner):
    deep: int = 0


@dataclass
class Sub(Base):
    extra: int = 0


@dataclass
class OSub(OBase):
    extra: Inner = field(default_factory=Inner)
"""


class TestAClassFlagIsImportedWhereItSelectsAClassContract:
    """argv's class flag imports its module only where the type at its path reads it as selecting a class (BUG-286).

    ``--labels.class pkg.mod.Thing`` on a lone ``dict[str, str]`` runs no ``pkg.mod``, since
    construction holds the value as data, and neither does a union's dict entry under a
    ``cli_prefix``.
    """

    def test_a_flag_no_type_selects_by_is_never_imported(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A dict's entry, a leaf's refused tag and, under a prefix, a union's dict entry run no module."""
        (tmp_path / "bug286_entry.py").write_text(
            "import pathlib\npathlib.Path(__file__).with_suffix('.ran').touch()\n",
        )
        ran = tmp_path / "bug286_entry.ran"
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.delitem(sys.modules, "bug286_entry", raising=False)
        entry = {"class": "bug286_entry.Thing"}
        assert loader.load(_TagSpelledEntries, argv=["--labels.class", "bug286_entry.Thing"], env={}).labels == entry
        with pytest.raises(TypeCoercionError, match="picks the class"):
            loader.load(_TagSpelledEntries, argv=["--n.class", "bug286_entry.Thing"], env={})
        argv = ["--app.u.class", "bug286_entry.Thing"]
        assert loader.load(_TagSpelledEntries, argv=argv, env={}, cli_prefix="app").u == entry
        assert not ran.exists()

    @pytest.fixture
    def probes(self, request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
        """Lay out the probe classes under names new to this test, and return their base module."""
        prefix = f"bug286_{re.sub(r'\W', '_', request.node.name)}"
        (tmp_path / f"{prefix}_base.py").write_text(_BUG286_BASE)
        (tmp_path / f"{prefix}_sub.py").write_text(_BUG286_SUB.format(base=f"{prefix}_base"))
        monkeypatch.syspath_prepend(str(tmp_path))
        base = __import__(f"{prefix}_base")
        yield base
        for name in (f"{prefix}_base", f"{prefix}_sub"):
            sys.modules.pop(name, None)

    @staticmethod
    def _argv(probes: Any, case: str) -> list[str]:
        """Return the command line of the probe *case*: an outer tag, and one below it naming a subclass."""
        sub = probes.__name__.removesuffix("_base") + "_sub"
        return {
            "fork": ["--x.class", f"{probes.__name__}.A", "--x.f.class", f"{sub}.InnerSub", "--x.f.deep", "3"],
            "maker": [
                "--fn.class",
                f"{probes.__name__}.Maker",
                "--fn.inner.class",
                f"{sub}.Sub",
                "--fn.inner.extra",
                "4",
            ],
            "override": ["--o.class", f"{sub}.OSub", "--o.extra.class", f"{sub}.InnerSub", "--o.extra.deep", "2"],
        }[case]

    def test_a_union_whose_variants_type_the_path_apart(self, loader: ConfargLoader, probes: Any) -> None:
        """One variant reads the tag as a class, another as an ``int``: the subclass is imported, its field set."""
        built = loader.load(probes.Fork, argv=self._argv(probes, "fork"), env={})
        assert (type(built.x.f).__name__, built.x.f.deep) == ("InnerSub", 3)

    def test_a_class_spec_argument_under_a_callable(self, loader: ConfargLoader, probes: Any) -> None:
        """Below a Callable's ``class:`` the walk types the argument by the class the spec names."""
        built = loader.load(probes.WithMaker, argv=self._argv(probes, "maker"), env={})
        assert (type(built.fn.inner).__name__, built.fn.inner.extra) == ("Sub", 4)

    def test_a_subclass_overriding_a_fields_type(self, loader: ConfargLoader, probes: Any) -> None:
        """The base types ``extra`` as an ``int``, the subclass the tag names as a struct: the tag below it selects."""
        built = loader.load(probes.Overridden, argv=self._argv(probes, "override"), env={})
        assert (type(built.o.extra).__name__, built.o.extra.deep) == ("InnerSub", 2)

    @pytest.mark.parametrize(
        ("case", "target", "flag"),
        [
            pytest.param("fork", "Fork", "x.f.deep", id="fork"),
            pytest.param("maker", "WithMaker", "fn.inner.extra", id="maker"),
            pytest.param("override", "Overridden", "o.extra.deep", id="override"),
        ],
    )
    def test_the_subclass_flag_is_registered(
        self,
        populating_loader: ConfargLoader,
        probes: Any,
        case: str,
        target: str,
        flag: str,
    ) -> None:
        """Registration sees the subclass the tag below the outer one names, so its own field has a flag."""
        flags = populating_loader.registered_flags(getattr(probes, target), argv=self._argv(probes, case))
        assert flags is not None
        assert flag in flags


# ---------------------------------------------------------------------------
# An opener's word as a field of a class: or classfn: spec, parity across channels
# ---------------------------------------------------------------------------


class _BindFieldCallable:
    """__init__ takes a parameter literally named ``bind``; __call__ takes ``lr``.

    Beside ``class``, every other key is a field, so the ``bind`` argument is set inside a
    ``class`` spec that an outer ``bind`` partially applies.
    """

    def __init__(self, bind: int) -> None:
        self.bind = bind

    def __call__(self, lr: int) -> int:
        return self.bind + lr


class _BindFieldOwner:
    """__init__ takes a parameter named ``bind``, with an instance method."""

    def __init__(self, bind: int) -> None:
        self.bind = bind

    def method(self, x: int) -> int:
        return x + self.bind


@dataclass
class _BareCallableConfig:
    """Config with a bare Callable field (skips arity checks after binding)."""

    fn: Callable


class TestOpenerWordAsFieldContract:
    """A field named like an opener is reached beside ``class`` or ``classfn``, in every channel and front-end."""

    def test_class_field_named_bind_below_an_outer_bind_via_cli(self, loader: ConfargLoader) -> None:
        """The inner ``bind`` sets __init__, ``--fn.args.lr`` binds __call__."""
        cfg = loader.load(
            _BareCallableConfig,
            argv=["--fn.bind.class", f"{__name__}._BindFieldCallable", "--fn.bind.bind", "5", "--fn.args.lr", "10"],
            env={},
        )
        assert cfg.fn() == 15  # _BindFieldCallable(bind=5), partial(lr=10) -> 5 + 10

    def test_owner_field_named_bind_via_cli(self, loader: ConfargLoader) -> None:
        """Beside ``classfn``, ``--fn.bind`` is the owning class's constructor argument."""
        cfg = loader.load(
            _BareCallableConfig,
            argv=["--fn.classfn", f"{__name__}._BindFieldOwner.method", "--fn.bind", "100"],
            env={},
        )
        assert cfg.fn(1) == 101  # _BindFieldOwner(bind=100).method(1) -> 1 + 100

    def test_class_field_named_bind_via_env(self, loader: ConfargLoader) -> None:
        """The env channel spells the same spec."""
        cfg = loader.load(
            _BareCallableConfig,
            argv=[],
            env={
                "APP_FN__BIND__CLASS": f"{__name__}._BindFieldCallable",
                "APP_FN__BIND__BIND": "5",
                "APP_FN__ARGS__LR": "10",
            },
            env_prefix="APP_",
        )
        assert cfg.fn() == 15


# ---------------------------------------------------------------------------
# Sibling kwargs of a callable that no signature describes
# ---------------------------------------------------------------------------


class TestCallableSiblingKwargContract:
    """A ``--<field>.<name>`` below a ``Callable`` is registered from the path, not a signature.

    Every front-end fails the same way on a name the target's signature does not carry, or on
    one below a field with no opener at all, which names no target to inspect (BUG-28).
    """

    def test_an_underscored_opener_word_merges_as_data(self, loader: ConfargLoader) -> None:
        """``--fn._bind X`` is an ordinary key below the field."""
        merged = loader.merge(_CallableConfig, argv=["--fn._bind", f"{__name__}._shout"], env={})
        assert merged == {"fn": {"_bind": f"{__name__}._shout"}}

    def test_an_underscored_opener_word_is_rejected_by_construction(self, loader: ConfargLoader) -> None:
        """The spec holds no opener, and ``build()`` says so in every front-end."""
        with pytest.raises(TypeCoercionError, match="must specify one of"):
            loader.load(_CallableConfig, argv=["--fn._bind", f"{__name__}._shout"], env={})

    def test_active_bind_word_beside_another_opener_merges_as_data(self, loader: ConfargLoader) -> None:
        """The mirror: the active bind word beside a call opener is data the parser stores.

        Spelled in one write: a second opener flag restates the spec rather than joining it (BUG-238).
        """
        merged = loader.merge(
            _CallableConfig,
            argv=["--fn", json.dumps({"call": f"{__name__}._shout", "bind": "5"})],
            env={},
        )
        assert merged == {"fn": {"call": f"{__name__}._shout", "bind": "5"}}

    def test_active_bind_word_beside_another_opener_is_rejected_by_construction(
        self,
        loader: ConfargLoader,
    ) -> None:
        """Two openers in one spec — construction says so, in every front-end."""
        argv = ["--fn", json.dumps({"call": f"{__name__}._shout", "bind": "5"})]
        with pytest.raises(TypeCoercionError, match=r"must not specify more than one of"):
            loader.load(_CallableConfig, argv=argv, env={})

    def test_sibling_kwarg_without_an_opener_merges(self, loader: ConfargLoader) -> None:
        """No opener names no target, so only the path can say the flag is addressable."""
        merged = loader.merge(_CallableConfig, argv=["--fn.greeting", "Hi"], env={})
        assert merged == {"fn": {"greeting": "Hi"}}

    def test_sibling_kwarg_without_an_opener_is_rejected_by_construction(self, loader: ConfargLoader) -> None:
        """The missing opener is what the user hears about, not an unrecognized flag."""
        with pytest.raises(TypeCoercionError, match="must specify one of"):
            loader.load(_CallableConfig, argv=["--fn.greeting", "Hi"], env={})

    def test_argument_beside_a_call_opener(self, loader: ConfargLoader) -> None:
        """An argument the ``.call`` target's signature does not name is refused at parse, in every front-end.

        The target's signature types its arguments, so every front-end refuses a stray one at
        parse, as a typo below a struct (BUG-28).
        """
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(
                _CallableConfig,
                argv=["--fn.call", f"{__name__}._shout", "--fn.args.greeting", "Hi"],
                env={},
            )

    def test_argument_beside_the_bare_shorthand(self, loader: ConfargLoader) -> None:
        """The shorthand is opened first, so its target types the stray argument, refused as the opener's is."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(
                _CallableConfig,
                argv=["--fn", f"{__name__}._shout", "--fn.args.greeting", "Hi"],
                env={},
            )

    def test_sibling_kwarg_below_a_nested_callable(self, loader: ConfargLoader) -> None:
        """The rule holds wherever the callable sits, not only at the root."""
        merged = loader.merge(_NestedCallable, argv=["--inner.hook.greeting", "Hi"], env={})
        assert merged == {"inner": {"hook": {"greeting": "Hi"}}}

    def test_sibling_kwarg_delete_stays_value_less(self, loader: ConfargLoader) -> None:
        """Registering from the path must not claim a delete flag as a value flag (BUG-29).

        ``--fn.<key>-`` addresses a key below the callable, so the path predicate matches
        it, but it is the patch scan's flag and takes no argument.
        """
        merged = loader.merge(
            _CallableConfig,
            argv=["--fn.bind", f"{__name__}._shout", "--fn.args.punct-"],
            env={},
        )
        assert merged == {"fn": {"bind": f"{__name__}._shout", "args": {"punct": DICT_DELETE}}}


@dataclass
class _CallableFieldNamedBind:
    """A struct whose callable field is spelled like a callable opener."""

    bind: Callable[[str], str] | None = None


@dataclass
class _StructWithCallableFieldNamedBind:
    """The opener scan must not read ``inner`` itself as a callable (BUG-30)."""

    inner: _CallableFieldNamedBind = dataclasses_field(default_factory=_CallableFieldNamedBind)


class TestOpenerScanTypeGuidedContract:
    """The argv opener scan is type-guided: ``--<path>.bind`` opens only a callable-typed path.

    ``build_dynamic_flags`` pattern-matches ``--<field>.bind/.class/.call`` against argv,
    which a struct field literally named ``bind`` (or ``class``/``call``) would trip.
    The scan asks the target type whether ``<path>`` is callable-typed before treating the
    suffix as an opener, so a plain struct field named like an opener is a value, not an
    opener (BUG-30).
    """

    def test_spurious_opener_not_registered(self, populating_loader: ConfargLoader) -> None:
        """``--inner.bind`` opens ``inner.bind`` (callable), not ``inner`` (a struct)."""
        flags = populating_loader.registered_flags(
            _StructWithCallableFieldNamedBind,
            argv=["--inner.bind", f"{__name__}._shout"],
            config_flag="",
        )
        assert flags is not None
        assert "inner.bind.args.name" in flags
        assert "inner.bind.args.punct" in flags
        assert "inner.args.name" not in flags
        assert "inner.args.punct" not in flags

    def test_field_named_bind_merges_as_the_callable_shorthand(self, loader: ConfargLoader) -> None:
        """``--inner.bind <path>`` is the shorthand for the ``inner.bind`` callable field.

        The bare string stays bare until a subkey joins it, exactly as
        ``--fn <path>`` does for a root callable field (the opener opens at build, not
        at merge, unless a sibling flag forces it).
        """
        merged = loader.merge(
            _StructWithCallableFieldNamedBind,
            argv=["--inner.bind", f"{__name__}._shout"],
            env={},
        )
        assert merged == {"inner": {"bind": f"{__name__}._shout"}}

    def test_field_named_bind_binds(self, loader: ConfargLoader) -> None:
        """An argument ``--inner.bind.args.<param>`` opens the shorthand, as for any callable."""
        cfg = loader.load(
            _StructWithCallableFieldNamedBind,
            argv=["--inner.bind", f"{__name__}._shout", "--inner.bind.args.punct", "!"],
            env={},
        )
        assert cfg.inner.bind("hi") == "HI!"


# ---------------------------------------------------------------------------
# Explicit .json / __json force-cast
# ---------------------------------------------------------------------------


class TestJsonCastContract:
    """The explicit ``.json`` suffix parses a value as JSON for any field type.

    It is the fifth member of the ``.str``/``.int``/``.float``/``.bool`` cast family:
    an escape hatch that is predictable regardless of the field type and reaches cases
    the implicit two-gate magic cannot (``Any``-typed fields, ``null`` in a list).  A
    real field/dict-key of the same name always wins over the cast.
    """

    def test_struct_field_from_json(self, loader: ConfargLoader) -> None:
        """--db.json '{...}' builds a nested struct."""
        cfg = loader.load(Nested, argv=["--db.json", '{"host": "h", "port": 9}'], env={})
        assert cfg.db == Simple(host="h", port=9)

    def test_list_with_null_from_json(self, loader: ConfargLoader) -> None:
        """--values.json '[null, 5]' passes a None the space-separated syntax can't express."""
        cfg = loader.load(_WithIntNoneList, argv=["--values.json", "[null, 5]"], env={})
        assert cfg.values == [None, 5]

    def test_any_field_only_reachable_via_json(self, loader: ConfargLoader) -> None:
        """.json decodes into an ``Any`` field, which the two-gate magic never touches."""
        cfg = loader.load(_WithAnyField, argv=["--data.json", '{"a": 1}'], env={})
        assert cfg.data == {"a": 1}

    def test_json_null_is_stored_not_dropped(self, loader: ConfargLoader) -> None:
        """--data.json null yields None (the falsy result is not mistaken for 'no cast')."""
        cfg = loader.load(_WithAnyField, argv=["--data.json", "null"], env={})
        assert cfg.data is None

    def test_invalid_json_raises(self, loader: ConfargLoader) -> None:
        """An explicit .json with a malformed value hard-errors (explicit → loud)."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=["--db.json", "not json"], env={})

    def test_real_json_field_wins(self, loader: ConfargLoader) -> None:
        """A field literally named ``json`` is addressed as a field, not a cast."""
        cfg = loader.load(_WithJsonNamedField, argv=["--json", "7"], env={})
        assert cfg.json == 7

    def test_nested_real_json_field_wins(self, loader: ConfargLoader) -> None:
        """--inner.json 3 sets the real sub-field ``json`` rather than casting ``inner``."""
        cfg = loader.load(_OuterInner, argv=["--inner.json", "3"], env={})
        assert cfg.inner.json == 3

    def test_dict_key_named_json(self, loader: ConfargLoader) -> None:
        """On a dict field, --d.json addresses the key ``json`` (a valid key path wins)."""
        cfg = loader.load(_WithDictField, argv=["--d.json", "5"], env={})
        assert cfg.d == {"json": 5}

    def test_merged_dict_is_shared(self, loader: ConfargLoader) -> None:
        """merge() yields the decoded structure raw, identically across every integration."""
        data = loader.merge(Nested, argv=["--db.json", '{"host": "h", "port": 9}'], env={})
        assert data["db"] == {"host": "h", "port": 9}

    def test_bare_object_on_any_is_a_string_via_cli(self, loader: ConfargLoader) -> None:
        """Without .json, a brace value on an Any field stays a string (the magic never guesses)."""
        data = loader.merge(_WithAnyField, argv=["--data", '{"a": 1}'], env={})
        assert data["data"] == '{"a": 1}'

    def test_bare_object_on_any_agrees_across_cli_and_env(self, loader: ConfargLoader) -> None:
        """CLI and env store the identical string for a bare object on an Any field."""
        cli = loader.merge(_WithAnyField, argv=["--data", '{"a": 1}'], env={})
        env = loader.merge(_WithAnyField, argv=[], env={"MYAPP_DATA": '{"a": 1}'}, env_prefix="MYAPP_")
        assert cli["data"] == env["data"] == '{"a": 1}'


class TestUnionWithAnyContract:
    """``Any`` beside typed variants takes only the text they refuse, in every front-end (BUG-117)."""

    def test_a_number_goes_to_the_int_variant(self, loader: ConfargLoader) -> None:
        """--x 3 builds the int 3, not the text '3'."""
        cfg = loader.load(_WithAnyVariants, argv=["--x", "3"], env={})
        assert cfg.x == 3
        assert type(cfg.x) is int

    def test_text_the_int_refuses_is_a_plain_str(self, loader: ConfargLoader) -> None:
        """--x abc is the str 'abc': the int variant refuses it, Any keeps it."""
        cfg = loader.load(_WithAnyVariants, argv=["--x", "abc"], env={})
        assert cfg.x == "abc"
        assert type(cfg.x) is str

    def test_the_environment_agrees(self, loader: ConfargLoader) -> None:
        """MYAPP_X=3 builds the int 3, as --x 3 does."""
        cfg = loader.load(_WithAnyVariants, argv=[], env={"MYAPP_X": "3"}, env_prefix="MYAPP_")
        assert cfg.x == 3

    def test_a_str_cast_is_admitted(self, loader: ConfargLoader) -> None:
        """--p.str a keeps 'a' a str: Any holds every cast's type, so Path cannot steal it."""
        cfg = loader.load(_WithAnyVariants, argv=["--p.str", "a"], env={})
        assert cfg.p == "a"
        assert type(cfg.p) is str


class TestAnyHoldsNoTokenContract:
    """An ``Any`` field built from argv or the environment holds a plain str, never a token."""

    def test_cli(self, loader: ConfargLoader) -> None:
        """--data abc is the plain str 'abc'."""
        cfg = loader.load(_WithAnyField, argv=["--data", "abc"], env={})
        assert type(cfg.data) is str

    def test_env(self, loader: ConfargLoader) -> None:
        """MYAPP_DATA=abc is the plain str 'abc'."""
        cfg = loader.load(_WithAnyField, argv=[], env={"MYAPP_DATA": "abc"}, env_prefix="MYAPP_")
        assert type(cfg.data) is str


class TestAnyReadsSpecsContract:
    """An ``Any`` field reads ``class:`` and ``call:`` from argv and the environment, in every front-end (FEAT-42)."""

    _CLASS = f"{__name__}._AnyBuilt"
    _FN = f"{__name__}._any_triple"

    def test_class_builds_the_named_class(self, loader: ConfargLoader) -> None:
        """--data.class names the class, --data.a its field, typed as the class declares it."""
        cfg = loader.load(_WithAnyField, argv=["--data.class", self._CLASS, "--data.a", "2"], env={})
        assert cfg.data == _AnyBuilt(a=2)

    def test_call_takes_its_arguments_under_args(self, loader: ConfargLoader) -> None:
        """--data.call names the function, --data.args.x its argument."""
        cfg = loader.load(_WithAnyField, argv=["--data.call", self._FN, "--data.args.x", "4"], env={})
        assert cfg.data == 12

    def test_the_environment_agrees(self, loader: ConfargLoader) -> None:
        """MYAPP_DATA__CLASS and MYAPP_DATA__A build what the flags build."""
        env = {"MYAPP_DATA__CLASS": self._CLASS, "MYAPP_DATA__A": "2"}
        cfg = loader.load(_WithAnyField, argv=[], env=env, env_prefix="MYAPP_")
        assert cfg.data == _AnyBuilt(a=2)

    def test_a_spec_below_a_key(self, loader: ConfargLoader) -> None:
        """A key below an Any field is an Any node in turn, so it reads a spec too."""
        argv = ["--data.k.class", self._CLASS, "--data.k.a", "5"]
        cfg = loader.load(_WithAnyField, argv=argv, env={})
        assert cfg.data == {"k": _AnyBuilt(a=5)}

    def test_a_key_with_no_opener_is_a_dict_of_text(self, loader: ConfargLoader) -> None:
        """--data.k v is the dict {k: 'v'}, its value a plain str."""
        cfg = loader.load(_WithAnyField, argv=["--data.k", "v"], env={})
        assert cfg.data == {"k": "v"}
        assert type(cfg.data["k"]) is str

    def test_a_class_beside_a_scalar_variant(self, loader: ConfargLoader) -> None:
        """In int | Any, --x.class builds the class the int cannot hold."""
        cfg = loader.load(_WithAnyVariants, argv=["--x.class", self._CLASS, "--x.a", "1"], env={})
        assert cfg.x == _AnyBuilt(a=1)

    def test_the_named_class_fields_are_registered(self, populating_loader: ConfargLoader) -> None:
        """The adapters register the fields of the class argv names."""
        flags = populating_loader.registered_flags(_WithAnyField, argv=["--data.class", self._CLASS, "--data.a", "1"])
        assert flags is not None
        assert "data.class" in flags
        assert "data.a" in flags

    def test_a_call_beside_classfn_is_a_field_of_the_owner(self, loader: ConfargLoader) -> None:
        """``classfn`` takes every other key as its owner's field, a ``call`` among them, as on a Callable.

        On an ``Any`` too, the ``call`` is a field, not a typed call (FEAT-61).
        """
        argv = ["--data.classfn", f"{__name__}._OwnsACall.shift", "--data.call", "3"]
        cfg = loader.load(_WithAnyField, argv=argv, env={})
        assert cfg.data(1) == 4


@dataclass
class _OwnsACall:
    """An owner whose field is spelled like the ``call`` opener."""

    call: int = 0

    def shift(self, x: int) -> int:
        return x + self.call


class _TagNamedTagger:
    """A callable class the class key names, its list field taking a run of tokens (BUG-305)."""

    def __init__(self, tags: list[str]) -> None:
        self.tags = tags

    def __call__(self) -> list[str]:
        return self.tags


@dataclass
class _WithTagNamedSpecs:
    """Spec readers alone and beside a scalar variant, which the class key opens (BUG-305)."""

    data: Any = None
    x: int | Any = 0
    fn: Callable[[], list[str]] = list
    c: int | Callable[[], list[str]] = 0


class TestTheClassKeyOpensASpecContract:
    """The class key is the class opener at every spec reader, in every front-end (BUG-305).

    The keys beside it are typed by the class it names, a list taking its run of tokens.
    """

    _ANY = f"{__name__}._AnyBuilt"
    _CALLABLE = f"{__name__}._TagNamedTagger"

    @pytest.mark.parametrize("name", ["data", "x"])
    def test_an_any_builds_the_class_the_class_key_names(self, space_sep_loader: ConfargLoader, name: str) -> None:
        """--data.class names the class, alone or beside int, and --data.tags takes its run."""
        argv = [f"--{name}.class", self._ANY, f"--{name}.a", "2", f"--{name}.tags", "p", "q"]
        cfg = space_sep_loader.load(_WithTagNamedSpecs, argv=argv, env={})
        assert getattr(cfg, name) == _AnyBuilt(a=2, tags=["p", "q"])

    @pytest.mark.parametrize("name", ["fn", "c"])
    def test_a_callable_builds_the_class_the_class_key_names(self, space_sep_loader: ConfargLoader, name: str) -> None:
        """--fn.class names the callable class, alone or beside int, and --fn.tags takes its run."""
        argv = [f"--{name}.class", self._CALLABLE, f"--{name}.tags", "p", "q"]
        cfg = space_sep_loader.load(_WithTagNamedSpecs, argv=argv, env={})
        assert getattr(cfg, name)() == ["p", "q"]

    def test_the_environment_agrees(self, loader: ConfargLoader) -> None:
        """MYAPP_C__CLASS builds what --c.class builds."""
        env = {"MYAPP_C__CLASS": self._CALLABLE, "MYAPP_C__TAGS": '["p"]'}
        cfg = loader.load(_WithTagNamedSpecs, argv=[], env=env, env_prefix="MYAPP_")
        assert cfg.c() == ["p"]

    def test_the_class_key_is_the_registered_opener(self, populating_loader: ConfargLoader) -> None:
        """A Callable's opener flags spell the class key, and the named class's fields follow."""
        argv = ["--fn.class", self._CALLABLE]
        flags = populating_loader.registered_flags(_WithTagNamedSpecs, argv=argv, config_flag="")
        assert flags is not None
        assert {"fn.class", "fn.bind", "fn.call", "fn.classfn", "fn.tags"} <= flags


class TestRootJsonContract:
    """A bare ``--json`` injects the whole config at CLI priority: the root peer of ``--field.json``.

    It mirrors the per-field ``.json`` cast for the root object — field flags refine it and a
    real root field named ``json`` still wins (see ``test_real_json_field_wins`` above).
    """

    def test_struct_root_from_json(self, loader: ConfargLoader) -> None:
        """--json '{...}' builds the whole struct root."""
        cfg = loader.load(Nested, argv=["--json", '{"db": {"host": "h", "port": 9}, "debug": true}'], env={})
        assert cfg == Nested(db=Simple(host="h", port=9), debug=True)

    def test_union_root_from_json_structural(self, loader: ConfargLoader) -> None:
        """--json selects a union-root variant by structure, no --class needed."""
        cfg = loader.load(_RootDBConfig, argv=["--json", '{"dbpath": "/tmp/x.db"}'], env={}, config_flag="")
        assert cfg == _RootSQLite(dbpath="/tmp/x.db")

    def test_union_root_from_json_explicit_class(self, loader: ConfargLoader) -> None:
        """--json may carry an explicit class tag for the union root."""
        blob = json.dumps({"class": f"{__name__}._RootSQLite", "dbpath": "/tmp/x.db"})
        cfg = loader.load(_RootDBConfig, argv=["--json", blob], env={}, config_flag="")
        assert cfg == _RootSQLite(dbpath="/tmp/x.db")

    def test_field_flag_overrides_json_either_order(self, loader: ConfargLoader) -> None:
        """A per-field CLI flag wins over --json regardless of argv order."""
        base = '{"db": {"host": "h", "port": 9}}'
        a = loader.load(Nested, argv=["--json", base, "--db.port", "1"], env={})
        b = loader.load(Nested, argv=["--db.port", "1", "--json", base], env={})
        assert a == b == Nested(db=Simple(host="h", port=1))

    def test_json_beats_env(self, loader: ConfargLoader) -> None:
        """Root --json lands at CLI priority, overriding env for the same key."""
        cfg = loader.load(
            Nested,
            argv=["--json", '{"db": {"host": "from-json"}}'],
            env={"MYAPP_DB__HOST": "from-env"},
            env_prefix="MYAPP_",
        )
        assert cfg.db.host == "from-json"

    def test_non_object_for_struct_root_raises(self, loader: ConfargLoader) -> None:
        """A non-object --json for a structured target is rejected."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=["--json", "[1, 2]"], env={})

    def test_invalid_json_raises(self, loader: ConfargLoader) -> None:
        """A malformed root --json hard-errors (explicit → loud)."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=["--json", "{bad"], env={})

    def test_merged_dict_is_shared(self, loader: ConfargLoader) -> None:
        """merge() folds the decoded object into the raw dict identically across integrations."""
        data = loader.merge(Nested, argv=["--json", '{"db": {"host": "h", "port": 9}}'], env={})
        assert data["db"] == {"host": "h", "port": 9}


@dataclass
class _EnvCastInner:
    """A struct beside a ``str`` variant, which a ``__str`` cast selects over it."""

    a: int = 0


@dataclass
class _EnvCastCfg:
    """One field per scalar cast a variable may name, and an ``Any`` the casts pin below."""

    s: int | str = 0
    v: str | _EnvCastInner = ""
    b: bool | str = False
    fl: float | str = 0.0
    xs: list[int | str] = dataclasses.field(default_factory=list)
    a: Any = None
    d: dict[str, int] = dataclasses.field(default_factory=dict)


@dataclass
class _CastCasedFields:
    """Fields spelled like a cast word, in its own case and in another."""

    str: int = 0
    Json: int = 0


@dataclass
class _CastCasedHolder:
    """A root field ``Json`` beside a struct holding fields spelled like cast words."""

    n: _CastCasedFields = dataclasses.field(default_factory=_CastCasedFields)
    Json: int = 0
    a: int = 0


@dataclass
class _EnvCastNarrowA:
    """The variant whose ``x`` holds an ``int`` and a ``str``."""

    x: int | str = 0


@dataclass
class _EnvCastNarrowB:
    """The variant whose ``x`` holds an ``int`` alone, which no ``__str`` cast names."""

    x: int = 0


@dataclass
class _EnvCastNarrowed:
    """A union whose tag narrows what a cast below it may name."""

    u: _EnvCastNarrowA | _EnvCastNarrowB = dataclasses.field(default_factory=_EnvCastNarrowA)


@dataclass
class _EnvCastScalarX:
    """A variant whose ``x`` is a scalar."""

    x: int = 0


@dataclass
class _EnvCastListX:
    """A variant whose ``x`` is a list, which only its tag tells a ``[``-led value it reads."""

    x: list[int] = dataclasses.field(default_factory=list)


@dataclass
class _EnvCastTagged:
    """A union a ``json`` cast's object names the variant of."""

    u: _EnvCastScalarX | _EnvCastListX = dataclasses.field(default_factory=_EnvCastScalarX)


def _env_cast_greet(x: int | str = 0) -> str:
    """Return a greeting, the target of a callable shorthand a cast refines."""
    return f"x={x!r}"


@dataclass
class _EnvCastCallable:
    """A callable field, set by its shorthand and refined by a cast below it."""

    f: Callable[..., str] = _env_cast_greet


class TestEnvCastContract:
    """The env counterpart ``FOO__field__<cast>`` mirrors the CLI ``.<cast>`` suffix (BUG-324)."""

    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            pytest.param({"APP_S__str": "5"}, {"s": "5"}, id="str-over-int"),
            pytest.param({"APP_V__str": "x"}, {"v": "x"}, id="str-over-struct"),
            pytest.param({"APP_B__STR": "true"}, {"b": "true"}, id="upper-case-str"),
            pytest.param({"APP_B__BOOL": "yes"}, {"b": True}, id="bool"),
            pytest.param({"APP_FL__FLOAT": "1.5"}, {"fl": 1.5}, id="float"),
            pytest.param({"APP_XS__0__STR": "5"}, {"xs": ["5"]}, id="item"),
            pytest.param({"APP_A__STR": "5"}, {"a": "5"}, id="below-any"),
            pytest.param({"APP_A__INT": "5"}, {"a": 5}, id="int-below-any"),
            pytest.param({"APP_A__X__STR": "5"}, {"a": {"x": "5"}}, id="deeper-below-any"),
            pytest.param({"APP_D__STR": "5"}, {"d": {"str": 5}}, id="dict-key-wins"),
        ],
    )
    def test_env_scalar_cast_pins_as_its_flag(
        self,
        loader: ConfargLoader,
        env: dict[str, str],
        expected: dict[str, Any],
    ) -> None:
        """A variable's trailing scalar cast pins its value as the flag of its path does, in any case."""
        cfg = loader.load(_EnvCastCfg, argv=[], env=env, env_prefix="APP_")
        assert {k: getattr(cfg, k) for k in expected} == expected
        argv = ["--" + ".".join(next(iter(env)).removeprefix("APP_").lower().split("__")), next(iter(env.values()))]
        from_flag = loader.load(_EnvCastCfg, argv=argv, env={})
        assert {k: getattr(from_flag, k) for k in expected} == expected

    def test_env_scalar_cast_refuses_a_value_its_type_does_not_read(self, loader: ConfargLoader) -> None:
        """``APP_S__INT=x`` is refused as ``--s.int x`` is."""
        with pytest.raises(TypeCoercionError, match=r"Cannot coerce str 'x' to int at 's'"):
            loader.load(_EnvCastCfg, argv=[], env={"APP_S__INT": "x"}, env_prefix="APP_")

    @pytest.mark.parametrize("order", ["given", "reversed"])
    def test_env_plain_variable_refines_its_scalar_cast(self, loader: ConfargLoader, order: str) -> None:
        """At one path the plain variable applies after the cast, whatever the mapping's order."""
        env = {"APP_S": "1", "APP_S__STR": "2"}
        env = dict(reversed(env.items())) if order == "reversed" else env
        assert loader.load(_EnvCastCfg, argv=[], env=env, env_prefix="APP_").s == 1

    def test_env_scalar_cast_over_a_file(self, loader: ConfargLoader, tmp_json) -> None:
        """A variable's cast replaces a file's value, as the flag's does."""
        path = tmp_json('{"s": 3}')
        cfg = loader.load(_EnvCastCfg, argv=[], files=[path], env={"APP_S__STR": "2"}, env_prefix="APP_")
        assert cfg.s == "2"

    @pytest.mark.parametrize(
        ("env", "expected"),
        [
            pytest.param({"APP_N__STR": "5"}, _CastCasedHolder(n=_CastCasedFields(str=5)), id="field-str"),
            pytest.param({"APP_N__JSON": "5"}, _CastCasedHolder(n=_CastCasedFields(Json=5)), id="field-Json"),
            pytest.param({"APP_JSON": "5"}, _CastCasedHolder(Json=5), id="root-field-Json"),
        ],
    )
    def test_env_member_spelled_in_another_case_wins_over_the_cast(
        self,
        loader: ConfargLoader,
        env: dict[str, str],
        expected: _CastCasedHolder,
    ) -> None:
        """A member a cast word names case-insensitively is the variable's, as it wins over the class key."""
        assert loader.load(_CastCasedHolder, argv=[], env=env, env_prefix="APP_") == expected

    def test_env_cast_detected_with_the_class_its_node_names(self, loader: ConfargLoader) -> None:
        """A cast the tagged variant does not hold is refused at parse, naming the path as the flag's refusal does."""
        env = {"APP_U__CLASS": f"{__name__}._EnvCastNarrowB", "APP_U__X__STR": "5"}
        with pytest.raises(
            ConfargError,
            match=r"'APP_U__X__STR' has no matching field \(field 'u\.x\.str' not found\)",
        ):
            loader.load(_EnvCastNarrowed, argv=[], env=env, env_prefix="APP_")

    def test_env_json_cast_detected_with_the_callable_its_node_names(self, loader: ConfargLoader) -> None:
        """Below a ``call:`` spec, a cast on a key no argument spells is refused at parse, as its flag is."""
        env = {"APP_F__CALL": f"{__name__}._env_cast_greet", "APP_F__X__JSON": '"5"'}
        with pytest.raises(
            ConfargError,
            match=r"'APP_F__X__JSON' has no matching field \(field 'f\.x\.json' not found\)",
        ):
            loader.load(_EnvCastCallable, argv=[], env=env, env_prefix="APP_")

    def test_env_json_cast_names_the_class_at_its_path(self, loader: ConfargLoader) -> None:
        """The class a ``json`` cast's object names types the variables below its node, as on argv."""
        env = {"APP_U__JSON": f'{{"class": "{__name__}._EnvCastListX"}}', "APP_U__X": "[1, 2]"}
        cfg = loader.load(_EnvCastTagged, argv=[], env=env, env_prefix="APP_")
        assert cfg.u == _EnvCastListX(x=[1, 2])

    @pytest.mark.parametrize(
        ("variable", "value"),
        [pytest.param("APP_F__ARGS__X__JSON", '"5"', id="json"), pytest.param("APP_F__ARGS__X__STR", "5", id="str")],
    )
    def test_env_cast_refines_a_callable_shorthand(self, loader: ConfargLoader, variable: str, value: str) -> None:
        """A cast below a bare shorthand opens it into a spec it refines, as the flag of its path does."""
        env = {"APP_F": f"{__name__}._env_cast_greet", variable: value}
        cfg = loader.load(_EnvCastCallable, argv=[], env=env, env_prefix="APP_")
        assert cfg.f() == "x='5'"

    def test_env_struct_from_json(self, loader: ConfargLoader) -> None:
        """MYAPP_DB__json='{...}' builds a nested struct from env."""
        cfg = loader.load(
            Nested,
            argv=[],
            env={"MYAPP_DB__json": '{"host": "eh", "port": 1}'},
            env_prefix="MYAPP_",
        )
        assert cfg.db == Simple(host="eh", port=1)

    def test_env_invalid_json_raises(self, loader: ConfargLoader) -> None:
        """A malformed __json env value hard-errors, matching the CLI."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=[], env={"MYAPP_DB__json": "nope"}, env_prefix="MYAPP_")

    def test_env_real_json_field_wins(self, loader: ConfargLoader) -> None:
        """MYAPP_INNER__json sets the real ``json`` sub-field, not a cast on ``inner``."""
        cfg = loader.load(_OuterInner, argv=[], env={"MYAPP_INNER__json": "9"}, env_prefix="MYAPP_")
        assert cfg.inner.json == 9

    def test_env_root_json_injects_whole_config(self, loader: ConfargLoader) -> None:
        """MYAPP_JSON='{...}' injects the whole configuration, mirroring a bare ``--json``."""
        cfg = loader.load(
            Nested,
            argv=[],
            env={"MYAPP_JSON": '{"db": {"host": "eh", "port": 1}, "debug": true}'},
            env_prefix="MYAPP_",
        )
        assert cfg == Nested(db=Simple(host="eh", port=1), debug=True)

    def test_env_root_json_loses_to_field_env_var(self, loader: ConfargLoader) -> None:
        """A per-field env var refines the injected object, as a CLI flag refines ``--json``."""
        cfg = loader.load(
            Nested,
            argv=[],
            env={"MYAPP_JSON": '{"db": {"host": "eh", "port": 1}}', "MYAPP_DB__PORT": "2"},
            env_prefix="MYAPP_",
        )
        assert cfg.db == Simple(host="eh", port=2)

    def test_env_root_json_loses_to_cli(self, loader: ConfargLoader) -> None:
        """Root env JSON lands at env priority: the CLI still wins."""
        cfg = loader.load(
            Nested,
            argv=["--db.host", "cli"],
            env={"MYAPP_JSON": '{"db": {"host": "eh", "port": 1}}'},
            env_prefix="MYAPP_",
        )
        assert cfg.db == Simple(host="cli", port=1)

    @pytest.mark.parametrize(
        "env",
        [{"MYAPP_": "3", "MYAPP_JSON": "4"}, {"MYAPP_JSON": "4", "MYAPP_": "3"}],
    )
    def test_env_scalar_root_plain_var_beats_root_json(self, loader: ConfargLoader, env: dict[str, str]) -> None:
        """On a scalar root the plain variable wins over ``<PREFIX>JSON`` whatever the dict order.

        The environment has no order for "last typed wins" to read, so the plain value
        refines the cast as a per-field variable refines it on a struct root (REF-44).
        """
        assert loader.load(int, argv=[], env=env, env_prefix="MYAPP_") == 3

    def test_env_root_real_json_field_wins(self, loader: ConfargLoader) -> None:
        """A real root field named ``json`` is addressed as a field, not a cast."""
        cfg = loader.load(_WithJsonNamedField, argv=[], env={"MYAPP_JSON": "7"}, env_prefix="MYAPP_")
        assert cfg.json == 7

    def test_env_root_non_object_for_struct_root_raises(self, loader: ConfargLoader) -> None:
        """A non-object root JSON for a structured target is rejected, as on the CLI."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=[], env={"MYAPP_JSON": "[1, 2]"}, env_prefix="MYAPP_")

    def test_env_root_invalid_json_raises(self, loader: ConfargLoader) -> None:
        """A malformed root JSON env value hard-errors (explicit -> loud)."""
        with pytest.raises(ConfargError):
            loader.load(Nested, argv=[], env={"MYAPP_JSON": "{bad"}, env_prefix="MYAPP_")


class _CastNamedParams:
    """A class whose constructor's parameters are spelled like cast words."""

    def __init__(self, int: str = "", json: dict[str, int] | None = None) -> None:  # noqa: A002  # spelled like a cast on purpose
        self.int = int
        self.json = json

    def __call__(self) -> None:
        """Make an instance a Callable's value."""


@dataclass
class _CastBelowANamingNode:
    """Nodes reading a spec, whose class key names ``_CastNamedParams``."""

    x: Any = None
    f: Callable[..., Any] | None = None


_CAST_NAMED = f"{__name__}._CastNamedParams"


class TestACastWordNamingAMemberOfTheNamedClass:
    """Below a node naming a class, a member spelled like a cast is the member, as the file reads it (BUG-340)."""

    @pytest.mark.parametrize(
        ("field", "key", "value", "expected"),
        [
            pytest.param("x", "int", "5", {"int": "5", "json": None}, id="int-below-any"),
            pytest.param("x", "json", '{"k": 1}', {"int": "", "json": {"k": 1}}, id="json-below-any"),
            pytest.param("f", "json", '{"k": 1}', {"int": "", "json": {"k": 1}}, id="json-below-callable"),
        ],
    )
    @pytest.mark.parametrize("channel", ["argv", "env", "file-named"])
    def test_the_member_wins(  # noqa: PLR0913, PLR0917  # the cases' four columns, the channel and the loader
        self,
        loader: ConfargLoader,
        tmp_json,
        channel: str,
        field: str,
        key: str,
        value: str,
        expected: dict[str, Any],
    ) -> None:
        """``--x.class C --x.int 5`` builds ``C(int='5')``, as ``{x: {class: C, int: '5'}}`` does."""
        if channel == "argv":
            argv, env, files = [f"--{field}.class", _CAST_NAMED, f"--{field}.{key}", value], {}, []
        elif channel == "env":
            argv, env, files = (
                [],
                {f"APP_{field.upper()}__CLASS": _CAST_NAMED, f"APP_{field.upper()}__{key.upper()}": value},
                [],
            )
        else:
            argv, env, files = [f"--{field}.{key}", value], {}, [tmp_json(json.dumps({field: {"class": _CAST_NAMED}}))]
        built = loader.load(_CastBelowANamingNode, argv=argv, env=env, env_prefix="APP_", files=files)
        assert type(getattr(built, field)) is _CastNamedParams
        assert vars(getattr(built, field)) == expected

    def test_the_file_spelling_is_the_reference(self, loader: ConfargLoader, tmp_json) -> None:
        """No cast word in a file: the key is the member."""
        path = tmp_json(json.dumps({"x": {"class": _CAST_NAMED, "int": "5"}}))
        assert vars(loader.load(_CastBelowANamingNode, argv=[], env={}, files=[path]).x) == {"int": "5", "json": None}

    def test_a_cast_below_an_any_naming_nothing_stays_a_cast(self, loader: ConfargLoader) -> None:
        """``--x.int 5`` on a bare ``Any`` still pins the int (BUG-324)."""
        assert loader.load(_CastBelowANamingNode, argv=["--x.int", "5"], env={}).x == 5


# ---------------------------------------------------------------------------
# Whole-value flags (a bare ``--<field> '{...}'`` assigning an object in one token)
# ---------------------------------------------------------------------------


@dataclass
class _WholeInner:
    """Struct with a nested dict field, to exercise whole-value flags at depth."""

    a: int = 1
    d: dict[str, int] = dataclasses.field(default_factory=dict)


@dataclass
class _WholeSqlite:
    """Struct-union variant for whole-value tests."""

    dbpath: str = ""


@dataclass
class _WholeServer:
    """Struct-union variant for whole-value tests."""

    host: str = ""
    port: int = 0


@dataclass
class _WholeValue:
    """One field per type that accepts a whole ``{...}`` token."""

    env: dict[str, str] = dataclasses.field(default_factory=dict)
    opt: dict[str, str] | None = None
    sub: _WholeInner = dataclasses.field(default_factory=_WholeInner)
    u: _WholeSqlite | _WholeServer | None = None


@dataclass
class _WholeMid:
    """Struct whose own field is a struct: two levels for bare-flag order tests (BUG-85)."""

    inner: _WholeInner = dataclasses.field(default_factory=_WholeInner)


@dataclass
class _WholeMidHolder:
    """Holder whose struct field holds a struct (BUG-85)."""

    x: _WholeMid = dataclasses.field(default_factory=_WholeMid)


class _WholePlain:
    """Plain class, not a dataclass: a struct everywhere else in construction."""

    def __init__(self, host: str = "h", port: int = 1) -> None:
        """Initialize with a host and a port."""
        self.host, self.port = host, port


@dataclass
class _WholePlainConfig:
    """Target whose struct field is a plain class rather than a dataclass."""

    db: _WholePlain = dataclasses.field(default_factory=_WholePlain)


# Vanilla raises its own ConfargError; argparse, click, typer and cyclopts reject the flag in
# their own parsers and exit.  Both are "the front-end refused it", which is the contract.
_REJECTS_BARE_FLAG = (ConfargError, SystemExit)


class TestWholeValueFlagContract:
    """A dict, struct, struct-union or callable field takes its whole value in one token.

    ``--env '{"a": "b"}'`` assigns the entire mapping, the peer of the env channel's
    ``MYAPP_ENV='{"a": "b"}'``.  The flag is registered statically, so it shows up in
    ``--help`` beside the bare ``--tags``/``--pair`` flags that lists and tuples get.
    A token that is not a JSON object is kept raw and rejected by ``build()``, because
    the merge layer never validates.
    """

    def test_whole_dict_from_json(self, loader: ConfargLoader) -> None:
        """--env '{...}' assigns the whole mapping in one token."""
        cfg = loader.load(_WholeValue, argv=["--env", '{"a": "b"}'], env={})
        assert cfg.env == {"a": "b"}

    def test_nested_whole_dict_from_json(self, loader: ConfargLoader) -> None:
        """A dict nested inside a struct takes a whole value too."""
        cfg = loader.load(_WholeValue, argv=["--sub.d", '{"k": 1}'], env={})
        assert cfg.sub.d == {"k": 1}

    def test_whole_dict_merges_with_subkey(self, loader: ConfargLoader) -> None:
        """A later --env.<key> refines the mapping assigned as a whole."""
        cfg = loader.load(_WholeValue, argv=["--env", '{"a": "b"}', "--env.c", "d"], env={})
        assert cfg.env == {"a": "b", "c": "d"}

    def test_whole_optional_dict_from_json(self, loader: ConfargLoader) -> None:
        """An optional dict takes the whole mapping its non-optional peer takes."""
        cfg = loader.load(_WholeValue, argv=["--opt", '{"a": "b"}'], env={})
        assert cfg.opt == {"a": "b"}

    def test_whole_optional_dict_merges_with_subkey(self, loader: ConfargLoader) -> None:
        """A later --opt.<key> refines the optional mapping assigned as a whole."""
        cfg = loader.load(_WholeValue, argv=["--opt", '{"a": "b"}', "--opt.c", "d"], env={})
        assert cfg.opt == {"a": "b", "c": "d"}

    def test_whole_optional_dict_matches_env_channel(self, loader: ConfargLoader) -> None:
        """The CLI and env spellings of a whole optional mapping agree, as for a plain dict."""
        cli = loader.merge(_WholeValue, argv=["--opt", '{"a": "b"}'], env={})
        env = loader.merge(_WholeValue, argv=[], env={"MYAPP_OPT": '{"a": "b"}'}, env_prefix="MYAPP_")
        assert cli["opt"] == env["opt"] == {"a": "b"}

    def test_whole_struct_from_json(self, loader: ConfargLoader) -> None:
        """--sub '{...}' assigns a whole nested struct."""
        cfg = loader.load(_WholeValue, argv=["--sub", '{"a": 2}'], env={})
        assert cfg.sub == _WholeInner(a=2)

    def test_whole_plain_class_from_json(self, loader: ConfargLoader) -> None:
        """A plain-class field takes the blob its dataclass peer takes (BUG-39)."""
        cfg = loader.load(_WholePlainConfig, argv=["--db", '{"host": "x", "port": 9}'], env={})
        assert (cfg.db.host, cfg.db.port) == ("x", 9)

    def test_whole_plain_class_merges_with_subkey(self, loader: ConfargLoader) -> None:
        """A later --db.<param> refines the plain-class object assigned as a whole (BUG-39)."""
        cfg = loader.load(_WholePlainConfig, argv=["--db", '{"host": "x"}', "--db.port", "9"], env={})
        assert (cfg.db.host, cfg.db.port) == ("x", 9)

    def test_whole_plain_class_matches_env_channel(self, loader: ConfargLoader) -> None:
        """The CLI and env spellings of a whole plain-class value merge alike (BUG-39)."""
        blob = '{"host": "x", "port": 9}'
        cli = loader.merge(_WholePlainConfig, argv=["--db", blob], env={})
        env = loader.merge(_WholePlainConfig, argv=[], env={"MYAPP_DB": blob}, env_prefix="MYAPP_")
        assert cli["db"] == env["db"] == {"host": "x", "port": 9}

    def test_struct_non_object_token_is_kept_raw(self, loader: ConfargLoader) -> None:
        """merge() keeps a struct flag's non-object token verbatim, as the dict flag's (BUG-82).

        Vanilla's ``_consume_value`` leaves the token raw for ``build()`` to refuse, so
        every front-end stores it too, rather than building the field's default over a typo.
        """
        data = loader.merge(_WholeValue, argv=["--sub", "oops"], env={})
        assert data["sub"] == "oops"

    def test_struct_non_object_token_fails_to_build(self, loader: ConfargLoader) -> None:
        """build() is what rejects it, loudly on every front-end (BUG-82)."""
        with pytest.raises(TypeCoercionError, match="got str 'oops', which is no _WholeInner"):
            loader.load(_WholeValue, argv=["--sub", "oops"], env={})

    def test_struct_non_object_token_below_a_namedtuple_is_kept_raw(self, loader: ConfargLoader) -> None:
        """The same token at a namedtuple's struct field is kept too (BUG-82, via BUG-68).

        A struct field below a namedtuple reaches the same struct branch of the
        per-field dispatch.
        """
        data = loader.merge(_WithStructFieldPoint, argv=["--pt.inner", "oops"], env={})
        assert data["pt"]["inner"] == "oops"

    def test_struct_bare_flag_after_subflag_takes_the_field(self, loader: ConfargLoader) -> None:
        """A bare --<field> typed after its sub-flags replaces the subtree, as any later write does (BUG-85).

        Vanilla writes the flags in the order argv spells them, so a bare
        ``--x.inner 9`` overwrites the ``--x.inner.a`` write before it. The
        adapters agree.
        """
        assert loader.merge(_WholeMidHolder, argv=["--x.inner.a", "7", "--x.inner", "9"], env={}) == {
            "x": {"inner": "9"},
        }

    def test_struct_bare_flag_after_subflag_fails_to_build(self, loader: ConfargLoader) -> None:
        """build() is what rejects the raw token, loudly on every front-end (BUG-85, via BUG-82)."""
        with pytest.raises(TypeCoercionError, match="got str '9', which is no _WholeInner"):
            loader.load(_WholeMidHolder, argv=["--x.inner.a", "7", "--x.inner", "9"], env={})

    def test_struct_bare_flag_before_subflag_stays_refined(self, loader: ConfargLoader) -> None:
        """A bare --<field> typed first is descended into by the sub-flag typed after it (BUG-85).

        Only the bare flag typed after its
        sub-flags replaces the subtree.
        """
        assert loader.merge(_WholeMidHolder, argv=["--x.inner", "9", "--x.inner.a", "7"], env={}) == {
            "x": {"inner": {"a": 7}},
        }

    def test_struct_whole_value_after_subflag_takes_the_field(self, loader: ConfargLoader) -> None:
        """A whole value typed after a sub-flag replaces it, the blob spelling of BUG-85."""
        assert loader.merge(
            _WholeMidHolder,
            argv=["--x.inner.a", "7", "--x.inner", '{"a": 2}'],
            env={},
        ) == {"x": {"inner": {"a": 2}}}

    def test_union_plain_flag_before_variant_flag_is_descended_into(self, loader: ConfargLoader) -> None:
        """A bare union flag typed first is refined by the variant flag typed after it (BUG-85).

        Argv order decides on a union as on a struct.
        """
        assert loader.merge(_WholeValue, argv=["--u", "9", "--u.dbpath", "x"], env={}) == {
            "u": {"dbpath": "x"},
        }

    def test_union_plain_flag_after_variant_flag_takes_the_field(self, loader: ConfargLoader) -> None:
        """A bare union flag typed after the variant flags replaces the subtree (BUG-85).

        The plain write lands after the walks.
        """
        assert loader.merge(_WholeValue, argv=["--u.dbpath", "x", "--u", "9"], env={}) == {"u": "9"}

    def test_union_whole_value_after_variant_flag_takes_the_field(self, loader: ConfargLoader) -> None:
        """A whole value typed after a variant flag replaces it, the union spelling of BUG-85."""
        assert loader.merge(
            _WholeValue,
            argv=["--u.dbpath", "x", "--u", '{"host": "h"}'],
            env={},
        ) == {"u": {"host": "h"}}

    def test_registered_leaf_scalar_after_param_flag_takes_the_field(
        self,
        loader: ConfargLoader,
    ) -> None:
        """A registered leaf's scalar typed after its ``__init__`` parameter flags replaces them (BUG-85)."""
        assert loader.merge(_RegisteredLeaf, argv=["--id.hex", "ab", "--id", "7"], env={}) == {"id": "7"}

    def test_registered_leaf_scalar_before_param_flag_stays_refined(
        self,
        loader: ConfargLoader,
    ) -> None:
        """A scalar typed before the parameter flags keeps the walk's answer (BUG-85)."""
        assert loader.merge(_RegisteredLeaf, argv=["--id", "7", "--id.hex", "ab"], env={}) == {
            "id": {"hex": "ab"},
        }

    def test_tagged_registered_leaf_takes_the_whole_value(
        self,
        loader: ConfargLoader,
    ) -> None:
        """A tag naming a registered leaf's class opens it from the CLI too (BUG-39).

        A registered leaf is opaque to every implicit decision, but an explicit tag builds
        it from its ``__init__`` parameters -- the hatch the coercion error points at.  The
        whole-value predicate therefore asks ``_is_struct``, not the narrower
        ``_is_struct_variant``: the token has to be decoded before the tag inside it can be
        seen.
        """
        blob = f'{{"class": "uuid.UUID", "hex": "{_UUID_TEXT.replace("-", "")}"}}'
        cfg = loader.load(_RegisteredLeaf, argv=["--id", blob], env={})
        assert cfg.id == UUID(_UUID_TEXT)

    def test_flat_tagged_registered_leaf_builds_on_every_frontend(
        self,
        loader: ConfargLoader,
    ) -> None:
        """The flat spelling of the tagged-leaf hatch crosses the adapter seam (BUG-56).

        ``--id.class`` / ``--id.hex`` is what ``ID__CLASS`` / ``ID__HEX`` says in the
        environment, and every front-end's type walk treats a
        registered leaf structurally.
        """
        hex_text = _UUID_TEXT.replace("-", "")
        cfg = loader.load(_RegisteredLeaf, argv=["--id.class", "uuid.UUID", "--id.hex", hex_text], env={})
        assert cfg.id == UUID(_UUID_TEXT)

    def test_flat_tagged_optional_registered_leaf_builds_on_every_frontend(
        self,
        loader: ConfargLoader,
    ) -> None:
        """The flat tagged-leaf hatch reaches a registered leaf below ``| None`` too.

        The walk forks at the union and steps into the leaf's ``__init__``.
        """
        hex_text = _UUID_TEXT.replace("-", "")
        cfg = loader.load(_OptionalRegisteredLeaf, argv=["--id.class", "uuid.UUID", "--id.hex", hex_text], env={})
        assert cfg.id == UUID(_UUID_TEXT)

    def test_flat_tagged_registered_leaf_matches_env_channel(
        self,
        loader: ConfargLoader,
    ) -> None:
        """The flat CLI spelling merges exactly what ID__CLASS / ID__HEX merges (BUG-56)."""
        hex_text = _UUID_TEXT.replace("-", "")
        cli = loader.merge(
            _RegisteredLeaf,
            argv=["--id.class", "uuid.UUID", "--id.hex", hex_text],
            env={},
        )
        env = loader.merge(
            _RegisteredLeaf,
            argv=[],
            env={"MYAPP_ID__CLASS": "uuid.UUID", "MYAPP_ID__HEX": hex_text},
            env_prefix="MYAPP_",
        )
        assert cli == env == {"id": {"class": "uuid.UUID", "hex": hex_text}}

    def test_flat_leaf_param_refines_whole_value(self, loader: ConfargLoader) -> None:
        """A --id.<param> beside a tagged blob refines it, as a struct's sub-flag does (BUG-56)."""
        hex_text = _UUID_TEXT.replace("-", "")
        blob = '{"class": "uuid.UUID"}'
        cfg = loader.load(_RegisteredLeaf, argv=["--id", blob, "--id.hex", hex_text], env={})
        assert cfg.id == UUID(_UUID_TEXT)

    def test_flat_leaf_flags_register_only_when_typed(
        self,
        populating_loader: ConfargLoader,
    ) -> None:
        """Typed flat leaf flags register; an empty argv keeps them off --help (BUG-56).

        The registration is argv-scanned, like an escaped opener: a registered leaf's
        ordinary spelling is its scalar, and one flag per ``__init__`` parameter would
        clutter ``--help`` for the escape hatch.
        """
        hex_text = _UUID_TEXT.replace("-", "")
        typed = populating_loader.registered_flags(
            _RegisteredLeaf,
            argv=["--id.class", "uuid.UUID", "--id.hex", hex_text],
        )
        assert typed is not None
        assert {"id.class", "id.hex"} <= typed
        quiet = populating_loader.registered_flags(_RegisteredLeaf)
        assert quiet is not None
        assert not {f for f in quiet if f.startswith("id.")}

    def test_flat_leaf_unknown_param_refused(self, loader: ConfargLoader) -> None:
        """--id.bogus names no __init__ parameter, so every front-end refuses it (BUG-56)."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_RegisteredLeaf, argv=["--id.class", "uuid.UUID", "--id.bogus", "x"], env={})

    def test_flat_tagged_registered_leaf_root_builds_on_every_frontend(
        self,
        loader: ConfargLoader,
    ) -> None:
        """The flat tagged-leaf hatch reaches a registered leaf as the root target (BUG-71).

        The root has no field to descend from: the tag flag's only segment is the tag,
        which the type walk answers whatever the target. The ``__init__`` parameters are
        registered statically, the root being walked structurally, as the union holding
        the same leaf is.
        """
        hex_text = _UUID_TEXT.replace("-", "")
        cfg = loader.load(UUID, argv=["--app.class", "uuid.UUID", "--app.hex", hex_text], env={}, cli_prefix="app")
        assert cfg == UUID(_UUID_TEXT)

    def test_flat_tagged_registered_leaf_root_merges_like_the_file_channel(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """A root-leaf tag merges at the top level, as the file and env channels do (BUG-71, BUG-90).

        The file channel's top-level ``class:`` key and the env channel's root-level
        ``CLASS`` variable merge to the same dict the tag flag produces.
        """
        hex_text = _UUID_TEXT.replace("-", "")
        cli = loader.merge(UUID, argv=["--app.class", "uuid.UUID", "--app.hex", hex_text], env={}, cli_prefix="app")
        cfg = tmp_yaml(f'class: uuid.UUID\nhex: "{hex_text}"\n')
        file = loader.merge(UUID, argv=[], env={}, files=[cfg])
        env = loader.merge(
            UUID,
            argv=[],
            env={"MYAPP_CLASS": "uuid.UUID", "MYAPP_HEX": hex_text},
            env_prefix="MYAPP_",
        )
        assert cli == file == env == {"class": "uuid.UUID", "hex": hex_text}

    def test_flat_leaf_root_tag_registers_only_when_typed(
        self,
        populating_loader: ConfargLoader,
    ) -> None:
        """The root-leaf tag flag registers when typed; an empty argv keeps it off --help (BUG-71).

        Like a field's flat leaf flags, the tag is registered only when typed -- but the
        root's ``__init__`` parameters are static, so the quiet run still shows them.
        """
        typed = populating_loader.registered_flags(UUID, argv=["--app.class", "uuid.UUID"], cli_prefix="app")
        assert typed is not None
        assert "app.class" in typed
        quiet = populating_loader.registered_flags(UUID, cli_prefix="app")
        assert quiet is not None
        assert "app.class" not in quiet

    def test_flat_leaf_root_unknown_param_refused(self, loader: ConfargLoader) -> None:
        """--app.bogus names no __init__ parameter of the root leaf, so every front-end refuses it (BUG-71)."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(UUID, argv=["--app.class", "uuid.UUID", "--app.bogus", "x"], env={}, cli_prefix="app")

    def test_whole_struct_union_from_json(self, loader: ConfargLoader) -> None:
        """--u '{...}' carries its own discriminator and builds the variant."""
        cfg = loader.load(
            _WholeValue,
            argv=["--u", f'{{"class": "{__name__}._WholeSqlite", "dbpath": "/x"}}'],
            env={},
        )
        assert cfg.u == _WholeSqlite(dbpath="/x")

    def test_whole_callable_from_json(self, loader: ConfargLoader) -> None:
        """A callable field decodes its blob into a spec rather than keeping the string."""
        cfg = loader.load(
            _CallableConfig,
            argv=[
                "--fn",
                f'{{"bind": {{"class": "{__name__}._Greeter", "greeting": "Hi"}}, "args": {{"punct": "!"}}}}',
            ],
            env={},
        )
        assert cfg.fn("world") == "Hi, world!"

    def test_whole_optional_callable_from_json(self, loader: ConfargLoader) -> None:
        """An optional callable decodes the blob its non-optional peer decodes (BUG-17)."""
        cfg = loader.load(
            _OptCallableConfig,
            argv=[
                "--fn",
                f'{{"bind": {{"class": "{__name__}._Greeter", "greeting": "Hi"}}, "args": {{"punct": "!"}}}}',
            ],
            env={},
        )
        assert cfg.fn is not None
        assert cfg.fn("world") == "Hi, world!"

    def test_bind_flag_registers_from_whole_callable_blob(self, loader: ConfargLoader) -> None:
        """A target named inside the blob still buys its --fn.args.<param> flag (BUG-22)."""
        blob = json.dumps({"bind": f"{__name__}._shout"})
        cfg = loader.load(_CallableConfig, argv=["--fn", blob, "--fn.args.punct", "!"], env={})
        assert cfg.fn("world") == "WORLD!"

    def test_factory_flag_registers_from_whole_optional_callable_blob(self, loader: ConfargLoader) -> None:
        """The blob's nested class spec takes its constructor kwarg flags too, optional field included (BUG-22)."""
        blob = json.dumps({"bind": {"class": f"{__name__}._Greeter"}})
        cfg = loader.load(
            _OptCallableConfig,
            argv=["--fn", blob, "--fn.bind.greeting", "Hi", "--fn.args.punct", "!"],
            env={},
        )
        assert cfg.fn is not None
        assert cfg.fn("world") == "Hi, world!"

    def test_dict_blob_buys_no_callable_flags(self, populating_loader: ConfargLoader) -> None:
        """A mapping that happens to carry a 'class' key is not read as a callable spec (BUG-22)."""
        blob = json.dumps({"class": f"{__name__}._Greeter"})
        flags = populating_loader.registered_flags(_WholeValue, argv=["--env", blob])
        assert flags is not None
        assert not {f for f in flags if f.startswith(("env.greeting", "env.bind."))}

    def test_whole_optional_callable_matches_env_channel(self, loader: ConfargLoader) -> None:
        """The CLI and env spellings of a whole optional callable spec agree, as for a dict."""
        blob = f'{{"class": "{__name__}._Greeter", "greeting": "Hi"}}'
        cli = loader.merge(_OptCallableConfig, argv=["--fn", blob], env={})
        env = loader.merge(_OptCallableConfig, argv=[], env={"MYAPP_FN": blob}, env_prefix="MYAPP_")
        assert cli["fn"] == env["fn"] == {"class": f"{__name__}._Greeter", "greeting": "Hi"}

    def test_whole_dict_matches_env_channel(self, loader: ConfargLoader) -> None:
        """The CLI and env spellings of a whole mapping merge to the identical dict."""
        cli = loader.merge(_WholeValue, argv=["--env", '{"a": "b"}'], env={})
        env = loader.merge(_WholeValue, argv=[], env={"MYAPP_ENV": '{"a": "b"}'}, env_prefix="MYAPP_")
        assert cli["env"] == env["env"] == {"a": "b"}

    def test_non_object_token_is_kept_raw(self, loader: ConfargLoader) -> None:
        """merge() keeps a non-JSON token verbatim: the merge layer never validates."""
        data = loader.merge(_WholeValue, argv=["--env", "oops"], env={})
        assert data["env"] == "oops"

    def test_non_object_token_fails_to_build(self, loader: ConfargLoader) -> None:
        """build() is what rejects it, with the same diagnosis everywhere."""
        with pytest.raises(TypeCoercionError, match="expected dict"):
            loader.load(_WholeValue, argv=["--env", "oops"], env={})

    def test_malformed_object_raises(self, loader: ConfargLoader) -> None:
        """A token that opens a JSON object but is malformed hard-errors identically."""
        with pytest.raises(ConfargError, match="Invalid JSON"):
            loader.load(_WholeValue, argv=["--env", "{"], env={})

    def test_bare_struct_flag_without_a_value_is_rejected(self, loader: ConfargLoader) -> None:
        """--sub with no token is rejected everywhere: a whole-value flag needs its value (BUG-8).

        Cyclopts cannot express a parameter whose token count varies, so no front-end takes
        the bare form as a no-op; each refuses it, as on the ``dict`` and ``dict | None``
        fields below.
        """
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_WholeValue, argv=["--sub"], env={})

    def test_bare_struct_flag_before_another_flag_is_rejected(self, loader: ConfargLoader) -> None:
        """--sub followed by another flag is rejected too, not silently skipped."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_WholeValue, argv=["--sub", "--env", '{"a": "b"}'], env={})

    def test_bare_dict_flag_without_a_value_is_rejected(self, loader: ConfargLoader) -> None:
        """The dict peer of the struct flag refuses the bare form identically."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_WholeValue, argv=["--env"], env={})

    def test_bare_optional_dict_flag_without_a_value_is_rejected(self, loader: ConfargLoader) -> None:
        """Optionality does not buy a bare form either."""
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_WholeValue, argv=["--opt"], env={})

    @pytest.mark.parametrize(
        "argv",
        [["--env.a.b"], ["--env.a.b", "--env.k", "1"], ["--opt.a.b"]],
        ids=["alone", "before-a-flag", "optional-dict"],
    )
    def test_bare_flag_two_segments_below_a_dict_is_rejected(self, loader: ConfargLoader, argv: list[str]) -> None:
        """A key path no type reaches below a dict needs its value like any other (BUG-161).

        ``--env.a`` reaches the dict's value type and is refused bare; one segment deeper the
        walk reaches nothing and the path is taken as a key below the dict, which must not
        turn the missing value into a flag dropped without a word.
        """
        with pytest.raises(_REJECTS_BARE_FLAG) as excinfo:
            loader.merge(_WholeValue, argv=argv, env={})
        if isinstance(excinfo.value, ConfargError):
            assert f"Missing value for '{argv[0]}'" in str(excinfo.value)

    def test_whole_value_flags_registered(self, populating_loader: ConfargLoader) -> None:
        """Every adapter registers the bare flag, so it is visible in --help."""
        flags = populating_loader.registered_flags(_WholeValue)
        assert flags is not None
        assert {"env", "opt", "sub", "u"} <= flags


# ---------------------------------------------------------------------------
# A leaf built by a C ``__new__`` takes no tag (BUG-306)
# ---------------------------------------------------------------------------


@dataclass
class _CNewLeaves:
    """Registered leaves whose ``__new__`` is written in C: ``Decimal`` reads a text signature on every Python."""

    price: Decimal | None = None
    when: datetime | None = None


_C_NEW_TAGS = [
    pytest.param("price", "decimal.Decimal", {"value": "1.5"}, id="decimal"),
    pytest.param("when", "datetime.datetime", {"year": "2026", "month": "1", "day": "2"}, id="datetime"),
]


class TestACNewLeafTakesNoTagContract:
    """No tag opens a leaf built by a ``__new__`` written in C, from any channel, on any Python (BUG-306).

    Its text signature names parameters with no annotation, and only on the interpreters that
    give it one, so reading it would set the channels and the Pythons apart.
    """

    @pytest.mark.parametrize(("name", "tag", "params"), _C_NEW_TAGS)
    def test_the_flat_tag_is_refused(self, loader: ConfargLoader, name: str, tag: str, params: dict[str, str]) -> None:
        """``--price.value`` and ``PRICE__VALUE`` name no member, so every front-end refuses them."""
        argv = [f"--{name}.class", tag, *(t for k, v in params.items() for t in (f"--{name}.{k}", v))]
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.load(_CNewLeaves, argv=argv, env={})
        env = {f"MYAPP_{name.upper()}__CLASS": tag} | {
            f"MYAPP_{name.upper()}__{k.upper()}": v for k, v in params.items()
        }
        with pytest.raises(ConfargError, match="has no matching field"):
            loader.load(_CNewLeaves, argv=[], env=env, env_prefix="MYAPP_")

    @pytest.mark.parametrize(("name", "tag", "params"), _C_NEW_TAGS)
    def test_the_file_tag_is_refused(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        name: str,
        tag: str,
        params: dict[str, str],
    ) -> None:
        """A file's tag reaches construction, which reads the leaf from one value."""
        cfg = tmp_yaml(f"{name}:\n  class: {tag}\n" + "".join(f'  {k}: "{v}"\n' for k, v in params.items()))
        with pytest.raises(TypeCoercionError, match=f"{tag.rsplit('.', 1)[1]} is built from one value, not from keys"):
            loader.load(_CNewLeaves, argv=[], env={}, files=[cfg])


# ---------------------------------------------------------------------------
# A metaclass ``__call__`` does not hide the constructor's parameters
# ---------------------------------------------------------------------------


class _ForwardingCall(type):
    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        return super().__call__(*args, **kwargs)


class _NewUnderACall(metaclass=_ForwardingCall):
    x: int

    def __new__(cls, x: int = 0) -> _NewUnderACall:
        obj = super().__new__(cls)
        obj.x = x
        return obj


class _InitUnderACall(metaclass=_ForwardingCall):
    def __init__(self, x: int = 0) -> None:
        self.x = x


@dataclass
class _UnderACall:
    new: _NewUnderACall | None = None
    init: _InitUnderACall | None = None


class TestAMetaclassCallDoesNotHideTheConstructorContract:
    """A metaclass ``__call__(cls, *args, **kwargs)`` is not read in place of ``__new__`` or ``__init__``.

    ``inspect.signature(cls)`` reads the metaclass's ``__call__``, whose ``(args, kwargs)`` would
    make the file refuse ``x`` and argv refuse ``--new.x``.
    """

    @pytest.mark.parametrize("name", ["new", "init"])
    def test_every_channel_reaches_the_parameter(self, loader: ConfargLoader, tmp_yaml, name: str) -> None:
        """``--new.x``, ``MYAPP_NEW__X`` and a file's ``new: {x: 3}`` each set ``x``."""
        assert getattr(loader.load(_UnderACall, argv=[f"--{name}.x", "3"], env={}), name).x == 3
        env = {f"MYAPP_{name.upper()}__X": "3"}
        assert getattr(loader.load(_UnderACall, argv=[], env=env, env_prefix="MYAPP_"), name).x == 3
        cfg = tmp_yaml(f"{name}:\n  x: 3\n")
        assert getattr(loader.load(_UnderACall, argv=[], env={}, files=[cfg]), name).x == 3


# ---------------------------------------------------------------------------
# Local variables (the reserved ``locals:`` namespace)
# ---------------------------------------------------------------------------


@dataclass
class _LocalsConfig:
    """Config whose fields are all derived from local variables."""

    root: str = ""
    logs: str = ""
    n: int = 0


@dataclass
class _LocalsNode:
    """Block a mounted fragment describes, including its own scratch values."""

    host: str = ""


@dataclass
class _LocalsNested:
    """Target whose nested block carries a namespace of its own."""

    db: _LocalsNode = dataclasses_field(default_factory=_LocalsNode)


@dataclass
class _LocalsShadow:
    """Config that claims ``locals``, pushing the namespace to ``_locals``."""

    locals: str = ""
    root: str = ""


@dataclass
class _LocalsOwningVariant:
    """A variant that claims ``locals`` as a real field."""

    locals: int = 0


@dataclass
class _LocalsFreeVariant:
    """A variant that claims neither name."""

    x: int = 0


@dataclass
class _LocalsInAUnion:
    """Target whose field may build either variant."""

    item: _LocalsOwningVariant | _LocalsFreeVariant


@dataclass
class _LocalsFromField:
    """Config whose ``env`` field feeds a local variable, the documented override path."""

    deploy_env: str = "dev"
    path: str = ""


class TestLocalsContract:
    """The reserved ``locals:`` namespace behaves identically in every front-end.

    A local is declared in a configuration file, which is what gives it a type,
    and modified from any channel.  Modification therefore has full
    cross-channel parity; only declaration is file-only, because declaring means
    fixing a type and env and CLI have none to fix.  An override is coerced to
    the declared type, so ``${locals.n * 2}`` keeps adding rather than repeating
    a string, and a write to an undeclared name is an error rather than a new
    variable.

    The bare whole-namespace form (``--locals VALUE``) has parity too: the graft
    makes ``locals`` a dict-typed path, so every front-end registers the flag and
    the pipeline — not the host framework — rejects the assignment.
    """

    def test_whole_namespace_cannot_be_assigned(self, loader: ConfargLoader) -> None:
        """A bare --locals would replace the namespace; every front-end says so itself."""
        with pytest.raises(ConfargError, match="cannot be assigned as a whole"):
            loader.load(_LocalsConfig, argv=["--locals", "x"], env={})

    def test_locals_feed_expressions(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Config-file locals resolve into fields and never reach the target type."""
        cfg = tmp_yaml("""
locals:
  base: /srv/app
  k: 3
root: ${locals.base}
logs: ${locals.base}/logs
n: ${locals.k * 2}
""")
        result = loader.load(_LocalsConfig, argv=["--config", str(cfg)], env={})
        assert result == _LocalsConfig(root="/srv/app", logs="/srv/app/logs", n=6)

    def test_locals_keep_their_file_type(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A numeric local stays numeric, so arithmetic adds rather than concatenates."""
        cfg = tmp_yaml("locals:\n  k: 3\nn: ${locals.k * 2}\n")
        assert loader.load(_LocalsConfig, argv=["--config", str(cfg)], env={}).n == 6

    def test_locals_may_reference_locals(self, loader: ConfargLoader, tmp_yaml) -> None:
        """One local may be an expression over another; resolution order is topological."""
        cfg = tmp_yaml("locals:\n  a: 2\n  b: ${locals.a * 3}\nn: ${locals.b}\n")
        assert loader.load(_LocalsConfig, argv=["--config", str(cfg)], env={}).n == 6

    def test_cli_modifies_a_declared_local(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--locals.<name> retargets a declared local, identically in every front-end."""
        cfg = tmp_yaml("locals:\n  base: /srv\nroot: ${locals.base}\nlogs: ${locals.base}/logs\n")
        result = loader.load(_LocalsConfig, argv=["--config", str(cfg), "--locals.base", "/home/bob"], env={})
        assert result.root == "/home/bob"
        assert result.logs == "/home/bob/logs"

    def test_env_modifies_a_declared_local(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The env channel modifies a local exactly as the CLI does."""
        cfg = tmp_yaml("locals:\n  base: /srv\nroot: ${locals.base}\n")
        result = loader.load(
            _LocalsConfig,
            argv=["--config", str(cfg)],
            env={"MYAPP_LOCALS__BASE": "/home/bob"},
            env_prefix="MYAPP_",
        )
        assert result.root == "/home/bob"

    def test_override_keeps_the_declared_type(self, loader: ConfargLoader, tmp_yaml) -> None:
        """An overridden int local stays an int, so the expression adds, not repeats.

        This is the property the earlier config-file-only rule existed to protect;
        coercing against the declaration preserves it while allowing the override.
        """
        cfg = tmp_yaml("locals:\n  k: 3\nn: ${locals.k * 2}\n")
        assert loader.load(_LocalsConfig, argv=["--config", str(cfg), "--locals.k", "5"], env={}).n == 10
        from_env = loader.load(
            _LocalsConfig,
            argv=["--config", str(cfg)],
            env={"MYAPP_LOCALS__K": "5"},
            env_prefix="MYAPP_",
        )
        assert from_env.n == 10

    def test_undeclared_local_raises(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A local no config file declared cannot be introduced from CLI or env."""
        cfg = tmp_yaml("locals:\n  base: /srv\nroot: ${locals.base}\n")
        with pytest.raises(ConfargError, match="declared by no configuration file"):
            loader.load(_LocalsConfig, argv=["--config", str(cfg), "--locals.nope", "x"], env={})
        with pytest.raises(ConfargError, match="declared by no configuration file"):
            loader.load(
                _LocalsConfig,
                argv=["--config", str(cfg)],
                env={"MYAPP_LOCALS__NOPE": "x"},
                env_prefix="MYAPP_",
            )

    def test_type_changing_override_raises(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A local's scalar type comes from its declaration and cannot change."""
        cfg = tmp_yaml("locals:\n  k: 3\nn: ${locals.k}\n")
        with pytest.raises(TypeCoercionError):
            loader.load(_LocalsConfig, argv=["--config", str(cfg), "--locals.k", "abc"], env={})

    def test_config_flag_override_path(self, loader: ConfargLoader, tmp_yaml) -> None:
        """--config.locals FILE is the supported way to override a local from the CLI."""
        base = tmp_yaml("locals:\n  base: /srv\nroot: ${locals.base}\n")
        over = tmp_yaml("base: /opt\n", "override.yaml")
        result = loader.load(
            _LocalsConfig,
            argv=["--config", str(base), "--config.locals", str(over)],
            env={},
        )
        assert result.root == "/opt"

    def test_local_derived_from_a_real_field(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A local may be an expression over a real field, which stays CLI/env settable."""
        cfg = tmp_yaml("locals:\n  e: ${deploy_env}\npath: /srv/${locals.e}\n")
        result = loader.load(_LocalsFromField, argv=["--config", str(cfg), "--deploy_env", "prod"], env={})
        assert result.path == "/srv/prod"

    def test_merge_preserves_locals(self, loader: ConfargLoader, tmp_yaml) -> None:
        """merge() keeps the namespace, so a merged dict round-trips through dump_file()."""
        cfg = tmp_yaml("locals:\n  base: /srv\nroot: ${locals.base}\n")
        data = loader.merge(_LocalsConfig, argv=["--config", str(cfg)], env={})
        assert data["locals"] == {"base": "/srv"}
        assert data["root"] == "${locals.base}"

    def test_either_spelling_works(self, loader: ConfargLoader, tmp_yaml) -> None:
        """With ``locals`` free, ``_locals`` addresses the namespace just as well."""
        cfg = tmp_yaml("_locals:\n  base: /srv\nroot: ${_locals.base}\n")
        result = loader.load(_LocalsConfig, argv=["--config", str(cfg), "--_locals.base", "/home/bob"], env={})
        assert result.root == "/home/bob"

    def test_declaring_under_both_spellings_is_ambiguous(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Two declaration blocks are refused rather than one silently winning."""
        cfg = tmp_yaml("locals:\n  a: 1\n_locals:\n  b: 2\nroot: x\n")
        with pytest.raises(ConfargError, match="ambiguous"):
            loader.load(_LocalsConfig, argv=["--config", str(cfg)], env={})

    def test_a_locals_field_keeps_its_name(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A real ``locals`` field wins the name; the namespace moves to ``_locals``.

        The field stays settable from the CLI, which is what the derived name is for.
        """
        cfg = tmp_yaml("locals: iamafield\n_locals:\n  base: /srv\nroot: ${_locals.base}\n")
        result = loader.load(
            _LocalsShadow,
            argv=["--config", str(cfg), "--locals", "other", "--_locals.base", "/opt"],
            env={},
        )
        assert result.locals == "other"
        assert result.root == "/opt"

    def test_a_nested_namespace_works_in_every_front_end(self, loader: ConfargLoader, tmp_path, tmp_yaml) -> None:
        """A mounted fragment declares, uses and exposes its own namespace.

        An included file's root lands where it is mounted, so the namespace is
        derived per node.  Declaring stays file-only; modifying keeps full
        cross-channel parity at depth, just as it has at the root.
        """
        (tmp_path / "db.yaml").write_text("locals:\n  h: db.internal\nhost: ${locals.h}\n")
        cfg = tmp_yaml(f"db:\n  {INCLUDE_KEY}: ./db.yaml\n")
        assert loader.load(_LocalsNested, argv=["--config", str(cfg)], env={}).db.host == "db.internal"
        cli = loader.load(_LocalsNested, argv=["--config", str(cfg), "--db.locals.h", "from-cli"], env={})
        assert cli.db.host == "from-cli"
        env = loader.load(
            _LocalsNested,
            argv=["--config", str(cfg)],
            env={"MYAPP_DB__LOCALS__H": "from-env"},
            env_prefix="MYAPP_",
        )
        assert env.db.host == "from-env"

    def test_an_undeclared_nested_local_is_rejected_everywhere(
        self,
        loader: ConfargLoader,
        tmp_path,
        tmp_yaml,
    ) -> None:
        """The declared-ness check follows the namespace down, in all five front-ends."""
        (tmp_path / "db.yaml").write_text("locals:\n  h: db.internal\nhost: ${locals.h}\n")
        cfg = tmp_yaml(f"db:\n  {INCLUDE_KEY}: ./db.yaml\n")
        with pytest.raises(ConfargError, match=r"db\.locals\.nope"):
            loader.load(_LocalsNested, argv=["--config", str(cfg), "--db.locals.nope", "x"], env={})

    def test_a_field_a_variant_claims_is_set_everywhere(self, loader: ConfargLoader) -> None:
        """``locals`` is a field of a class the node may build, so it is no namespace there (BUG-258)."""
        tag = f"{__name__}._LocalsOwningVariant"
        result = loader.load(_LocalsInAUnion, argv=["--item.class", tag, "--item.locals", "7"], env={})
        assert result.item == _LocalsOwningVariant(locals=7)

    def test_a_local_beside_a_patch_of_its_own_layer_is_overridden_everywhere(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """A file appending an item and refining it keeps the item's namespace declared (BUG-339)."""
        cfg = tmp_yaml(
            "items:\n  __append__:\n    - sub: {locals: {n: 1}, v: '${.locals.n}'}\n  '0': {sub: {w: 2}}\n",
        )
        result = loader.load(_LocalsHolders, argv=["--config", str(cfg), "--items.0.sub.locals.n", "5"], env={})
        assert result.items == [_LocalsHolder(_LocalsPair(v=5, w=2))]


@dataclass
class _LocalsPair:
    """A block whose ``v`` reads a local the block declares."""

    v: int = 0
    w: int = 0


@dataclass
class _LocalsHolder:
    """A list element holding the block one level down."""

    sub: _LocalsPair = dataclasses_field(default_factory=_LocalsPair)


@dataclass
class _LocalsHolders:
    """Root holding the list."""

    items: list[_LocalsHolder] = dataclasses_field(default_factory=list)


# ---------------------------------------------------------------------------
# Questions about a path, asked across a union's branches
# ---------------------------------------------------------------------------


@dataclass
class _WalkInner:
    """A struct variant holding a list, beside the collection variant of each union below."""

    q: int = 0
    xs: list[int] = dataclasses_field(default_factory=list)


@dataclass
class _WalkUnions:
    """Fields whose path leaves a union only through one variant."""

    opt: _WalkInner | None = None
    m: dict[str, int] | _WalkInner = dataclasses_field(default_factory=dict)
    deep: dict[str, dict[str, Any]] | _WalkInner = dataclasses_field(default_factory=dict)
    od: dict[str, Any] | None = None


@dataclass
class _LocalsOptNested:
    """Target whose nested namespace sits in an optional block."""

    db: _LocalsNode | None = None


class TestUnionPathWalkContract:
    """Each question about a flag's path follows every branch of the unions it crosses.

    Registration asks whether a path is a collection patch, a callable's key or
    unknown; the loop asks which type the path reaches and whether a dict lies above
    it. All of them are answered by the one type walk, which forks at a union, so a
    path that only one variant accepts is accepted alike in every front-end and in the
    environment.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#one-walk-many-questions
    """

    def test_index_patch_below_an_optional_struct(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--opt.xs.1`` reaches the list through the struct variant of ``_WalkInner | None``."""
        base = tmp_yaml("opt:\n  xs: [1, 2]\n")
        cfg = loader.load(_WalkUnions, argv=["--config", str(base), "--opt.xs.1", "9"], env={})
        assert cfg.opt == _WalkInner(xs=[1, 9])

    def test_dict_key_through_the_dict_variant(self, loader: ConfargLoader) -> None:
        """A key the struct variant refuses is a key of the dict variant, typed by its value."""
        cli = loader.merge(_WalkUnions, argv=["--m.k", "5"], env={})
        env = loader.merge(_WalkUnions, argv=[], env={"MYAPP_M__K": "5"}, env_prefix="MYAPP_")
        assert cli == env == {"m": {"k": 5}}

    def test_a_path_below_a_dict_reached_through_a_union_is_a_key(self, loader: ConfargLoader) -> None:
        """``deep.a`` lands on a dict in the one branch that accepts it, so what is below is a key."""
        cfg = loader.load(_WalkUnions, argv=["--deep.a.b.c", "1"], env={})
        assert cfg.deep == {"a": {"b": {"c": "1"}}}

    @pytest.mark.parametrize("path", ["od.a.b", "m.k.j"])
    def test_a_path_below_a_union_typed_dict_is_a_key(self, loader: ConfargLoader, path: str) -> None:
        """The field itself is the union, so only its dict variant stands above the path (BUG-158).

        ``od`` is ``dict[str, Any] | None`` and ``m`` is ``dict[str, int] | _WalkInner``: what is
        below either is a key, as it is below a plain dict field and in the environment.
        """
        env_key = "MYAPP_" + "__".join(path.upper().split("."))
        cli = loader.merge(_WalkUnions, argv=[f"--{path}", "1"], env={})
        env = loader.merge(_WalkUnions, argv=[], env={env_key: "1"}, env_prefix="MYAPP_")
        first, second, third = path.split(".")
        assert cli == env == {first: {second: {third: "1"}}}

    @pytest.mark.parametrize("path", ["od.a", "od.a.b", "deep.a.b", "deep.a.b.c"])
    def test_an_append_below_a_dict_is_refused_as_an_append(self, loader: ConfargLoader, path: str) -> None:
        """An append onto a key below a dict is refused for its type, however deep the key (BUG-166).

        ``--od.a+`` reaches the dict's value type, ``Any``, and is refused as no list, set or
        frozenset. One segment deeper the walk reaches nothing and the path is taken as a key
        no declaration types, which ``--od.a.b 1`` writes: its append is refused for the same
        reason, never as a field that does not exist.
        """
        token = f"--{path}+"
        with pytest.raises(ConfargError) as excinfo:
            loader.merge(_WalkUnions, argv=[token, "1"], env={})
        assert not isinstance(excinfo.value, UnknownArgumentError)
        assert str(excinfo.value) == (
            f"Cannot use + (append) syntax on {token!r}: field {path!r} has type Any,"
            " which is not a list, set, or frozenset."
        )

    def test_keys_below_an_optional_callable(self, loader: ConfargLoader) -> None:
        """An argument, and a key of a nested bind target, are keys inside the spec of ``Callable | None``."""
        argument = ["--fn.bind", f"{__name__}._shout", "--fn.args.punct", "!"]
        assert loader.merge(_OptCallableConfig, argv=argument, env={}) == {
            "fn": {"bind": f"{__name__}._shout", "args": {"punct": "!"}},
        }
        assert loader.load(_OptCallableConfig, argv=argument, env={}).fn("hi") == "HI!"
        nested = ["--fn.bind.class", f"{__name__}._Greeter", "--fn.bind.greeting", "Hi", "--fn.args.punct", "!"]
        assert loader.load(_OptCallableConfig, argv=nested, env={}).fn("world") == "Hi, world!"

    def test_nested_namespace_below_an_optional_struct(self, loader: ConfargLoader, tmp_path, tmp_yaml) -> None:
        """``--db.locals.h`` enters the namespace of the struct variant of ``_LocalsNode | None``."""
        (tmp_path / "db.yaml").write_text("locals:\n  h: db.internal\nhost: ${locals.h}\n")
        cfg = tmp_yaml(f"db:\n  {INCLUDE_KEY}: ./db.yaml\n")
        cli = loader.load(_LocalsOptNested, argv=["--config", str(cfg), "--db.locals.h", "from-cli"], env={})
        env = loader.load(
            _LocalsOptNested,
            argv=["--config", str(cfg)],
            env={"MYAPP_DB__LOCALS__H": "from-env"},
            env_prefix="MYAPP_",
        )
        assert (cli.db, env.db) == (_LocalsNode("from-cli"), _LocalsNode("from-env"))


# ---------------------------------------------------------------------------
# Dynamic flag registration failures
# ---------------------------------------------------------------------------


class TestDynamicFlagFailureContract:
    """A failure inside dynamic flag registration is announced by every front-end (BUG-5)."""

    def test_registration_failure_warns_in_every_front_end(
        self,
        populating_loader: ConfargLoader,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``populate_*`` keeps its static flags but warns that the dynamic ones are missing.

        All three adapters route registration through the same ``build_dynamic_flags``, so one
        warning path has to cover them; silence would leave the user with nothing but the
        framework's own "unknown flag" message.
        """

        def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
            msg = "deliberate boom"
            raise RuntimeError(msg)

        monkeypatch.setattr(build_mod, "_collect_fn_paths_from_argv", _boom)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            flags = populating_loader.registered_flags(Simple)
        assert flags is not None
        assert "host" in flags  # static registration is unaffected
        assert any(issubclass(w.category, ConfargWarning) and "deliberate boom" in str(w.message) for w in caught)


# ---------------------------------------------------------------------------
# Subclass named by a tag but not yet imported (BUG-6)
# ---------------------------------------------------------------------------


@pytest.fixture
def plugin_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Callable[[int], tuple[Any, str]]]:
    """Build a base module plus an un-imported plugin subclass module on sys.path.

    Returns ``make(n) -> (base_module, plugin_module_name)`` with only the
    base imported: the plugin is importable but absent from ``sys.modules``, so
    ``Handler.__subclasses__()`` is empty until something imports it by name.  Each call gets
    freshly named modules because ``__subclasses__()`` bleeds for the process lifetime
    (tests/_typedload/test_construct.py records the same constraint).
    """
    import importlib  # noqa: PLC0415 — only this fixture needs it
    import sys  # noqa: PLC0415

    made: list[str] = []
    monkeypatch.syspath_prepend(str(tmp_path))

    def make(n: int = 0) -> tuple[Any, str]:
        base_name, plug_name = f"_cfg_base_{n}", f"_cfg_plug_{n}"
        (tmp_path / f"{base_name}.py").write_text(
            "from dataclasses import dataclass, field\n\n\n"
            "@dataclass\nclass Handler:\n    name: str = 'base'\n\n\n"
            "@dataclass\nclass Config:\n    handler: Handler = field(default_factory=Handler)\n",
            newline="\n",
        )
        (tmp_path / f"{plug_name}.py").write_text(
            f"from dataclasses import dataclass\nfrom {base_name} import Handler\n\n\n"
            "@dataclass\nclass FileHandler(Handler):\n    path: str = '/var/log/a'\n",
            newline="\n",
        )
        made.extend((base_name, plug_name))
        base = importlib.import_module(base_name)
        assert plug_name not in sys.modules  # the whole point: the plugin is not loaded
        return base, plug_name

    yield make

    for name in made:
        sys.modules.pop(name, None)


class TestUnimportedSubclassContract:
    """A class named by the class key is usable before anything imports it (BUG-6).

    ``build()`` resolves the tag by importing it, so the same keys in a config file already
    work; the CLI channel has to reach the same answer in every front-end.
    """

    def test_tag_on_argv(self, loader: ConfargLoader, plugin_pair: Any) -> None:
        """--handler.class names a subclass nobody imported, and its own flags follow."""
        base, plug = plugin_pair(0)
        result = loader.load(
            base.Config,
            argv=["--handler.class", f"{plug}.FileHandler", "--handler.path", "/x"],
            env={},
        )
        assert type(result.handler).__name__ == "FileHandler"
        assert (result.handler.name, result.handler.path) == ("base", "/x")

    def test_tag_in_config_file_selects_subclass(
        self,
        loader: ConfargLoader,
        plugin_pair: Any,
        tmp_path: Path,
    ) -> None:
        """The tag reaches the parser from a --config file, not only from argv."""
        base, plug = plugin_pair(1)
        cfg = tmp_path / "app.toml"
        cfg.write_text(f'[handler]\nclass = "{plug}.FileHandler"\n', newline="\n")
        result = loader.load(base.Config, argv=["--config", str(cfg)], env={})
        assert type(result.handler).__name__ == "FileHandler"
        assert result.handler.path == "/var/log/a"

    def test_tag_in_config_file_registers_subclass_flags(
        self,
        populating_loader: ConfargLoader,
        plugin_pair: Any,
        tmp_path: Path,
    ) -> None:
        """A tag read from a --config file makes the subclass's flags registrable too.

        The registration half, which is the one BUG-6 names; the collection half is pinned by
        :meth:`test_tag_in_config_file_collects_subclass_field` below.
        """
        base, plug = plugin_pair(5)
        cfg = tmp_path / "app.toml"
        cfg.write_text(f'[handler]\nclass = "{plug}.FileHandler"\n', newline="\n")
        flags = populating_loader.registered_flags(base.Config, argv=["--config", str(cfg)])
        assert flags is not None
        assert {"handler.class", "handler.path"} <= flags

    def test_tag_in_config_file_collects_subclass_field(
        self,
        loader: ConfargLoader,
        plugin_pair: Any,
        tmp_path: Path,
    ) -> None:
        """A subclass field typed on the CLI survives a tag that came from a --config file."""
        base, plug = plugin_pair(6)
        cfg = tmp_path / "app.toml"
        cfg.write_text(f'[handler]\nclass = "{plug}.FileHandler"\n', newline="\n")
        result = loader.load(base.Config, argv=["--config", str(cfg), "--handler.path", "/x"], env={})
        assert type(result.handler).__name__ == "FileHandler"
        assert result.handler.path == "/x"

    def test_selector_and_subclass_fields_registered(
        self,
        populating_loader: ConfargLoader,
        plugin_pair: Any,
    ) -> None:
        """populate_* accepts both the selector and the named subclass's own flags."""
        base, plug = plugin_pair(3)
        argv = ["--handler.class", f"{plug}.FileHandler", "--handler.path", "/x"]
        flags = populating_loader.registered_flags(base.Config, argv=argv, config_flag="")
        assert flags is not None
        assert {"handler.class", "handler.path"} <= flags

    @pytest.mark.parametrize("spec_field", ["tool", "anything"])
    def test_a_spec_a_file_names_imports_its_module_before_registration(
        self,
        populating_loader: ConfargLoader,
        spec_field: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A Callable's or an ``Any``'s class key in a --config file is imported as argv's is (BUG-341).

        The module a spec's class lives in is loaded, so a subclass it declares has flags, as
        the same key on argv registers them.
        """
        base, plug = f"_bug341_base_{spec_field}", f"_bug341_plug_{spec_field}"
        (tmp_path / f"{base}.py").write_text(
            "from collections.abc import Callable\nfrom dataclasses import dataclass, field\n"
            "from typing import Any\n\n\n"
            "@dataclass\nclass Handler:\n    name: str = 'base'\n\n\n"
            "@dataclass\nclass Config:\n    handler: Handler = field(default_factory=Handler)\n"
            "    tool: Callable[..., Any] | None = None\n    anything: Any = None\n",
            newline="\n",
        )
        (tmp_path / f"{plug}.py").write_text(
            f"from dataclasses import dataclass\nfrom {base} import Handler\n\n\n"
            "@dataclass\nclass FileHandler(Handler):\n    path: str = '/var/log/a'\n\n\n"
            "class Tool:\n    def __init__(self, k: int = 0) -> None:\n        self.k = k\n",
            newline="\n",
        )
        monkeypatch.syspath_prepend(str(tmp_path))
        for name in (base, plug):
            monkeypatch.delitem(sys.modules, name, raising=False)
        config = __import__(base).Config
        cfg = tmp_path / "app.json"
        cfg.write_text(json.dumps({spec_field: {"class": f"{plug}.Tool"}}), newline="\n")
        try:
            flags = populating_loader.registered_flags(config, argv=["--config", str(cfg)])
        finally:
            for name in (base, plug):
                sys.modules.pop(name, None)
        assert flags is not None
        assert "handler.path" in flags

    @pytest.mark.parametrize(
        ("target", "doc"),
        [
            pytest.param("Config", {"items": [{"class": "{plug}.ItemSub"}]}, id="a-list-item"),
            pytest.param("Config", {"table": {"k": {"class": "{plug}.ItemSub"}}}, id="a-dict-entry"),
            pytest.param(
                "Config",
                {"union": {"class": "{base}.Holder", "item": {"class": "{plug}.ItemSub"}}},
                id="below-a-named-variant",
            ),
            pytest.param(
                "Config",
                {"other": {"class": "{base}.LocalSub", "inner": {"class": "{plug}.ItemSub"}}},
                id="below-a-named-subclass",
            ),
            pytest.param("Base | None", {"class": "{plug}.SubB"}, id="an-optional-root"),
            pytest.param("Item | Base", {"class": "{plug}.SubB"}, id="a-union-root"),
        ],
    )
    def test_a_class_key_a_file_holds_anywhere_the_walk_reaches_is_imported(
        self,
        populating_loader: ConfargLoader,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        target: str,
        doc: dict[str, Any],
    ) -> None:
        """A file's class key is imported before registration at each position argv's is (BUG-343).

        A class named in a list item, a dict entry, below a named variant or subclass, or at a
        union root is imported, so a subclass its module declares has flags.
        """
        # The modules are named apart per case: a subclass, once imported, stays listed.
        base, plug = f"_bug343_base_{tmp_path.name}", f"_bug343_plug_{tmp_path.name}"
        (tmp_path / f"{base}.py").write_text(
            "from dataclasses import dataclass, field\n\n\n"
            "@dataclass\nclass Base:\n    a: int = 0\n\n\n"
            "@dataclass\nclass Item:\n    i: int = 0\n\n\n"
            "@dataclass\nclass Holder:\n    item: Item = field(default_factory=Item)\n\n\n"
            "@dataclass\nclass LocalSub(Base):\n    inner: Item = field(default_factory=Item)\n\n\n"
            "@dataclass\nclass Config:\n    base: Base = field(default_factory=Base)\n"
            "    items: list[Item] = field(default_factory=list)\n"
            "    table: dict[str, Item] = field(default_factory=dict)\n"
            "    union: Holder | Base = field(default_factory=Holder)\n"
            "    other: Base = field(default_factory=Base)\n",
            newline="\n",
        )
        (tmp_path / f"{plug}.py").write_text(
            f"from dataclasses import dataclass\nfrom {base} import Base, Item\n\n\n"
            "@dataclass\nclass ItemSub(Item):\n    extra: int = 0\n\n\n"
            "@dataclass\nclass SubB(Base):\n    only_in_plug: int = 0\n",
            newline="\n",
        )
        monkeypatch.syspath_prepend(str(tmp_path))
        for name in (base, plug):
            monkeypatch.delitem(sys.modules, name, raising=False)
        module = __import__(base)
        resolved = {
            "Config": module.Config,
            "Base | None": module.Base | None,
            "Item | Base": module.Item | module.Base,
        }[target]
        cfg = tmp_path / "app.json"
        cfg.write_text(json.dumps(doc).replace("{plug}", plug).replace("{base}", base), newline="\n")
        try:
            flags = populating_loader.registered_flags(resolved, argv=["--config", str(cfg)])
        finally:
            for name in (base, plug):
                sys.modules.pop(name, None)
        assert flags is not None
        assert ("base.only_in_plug" if target == "Config" else "only_in_plug") in flags

    def test_root_level_tag(self, loader: ConfargLoader, plugin_pair: Any) -> None:
        """A bare --class selects an unimported subclass for a root target too."""
        base, plug = plugin_pair(4)
        result = loader.load(base.Handler, argv=["--class", f"{plug}.FileHandler", "--path", "/x"], env={})
        assert type(result).__name__ == "FileHandler"
        assert result.path == "/x"


@dataclass
class _DashValued:
    """One field per shape a ``--``-prefixed value has to reach."""

    key: str = ""
    tags: list[str] = dataclasses.field(default_factory=list)
    d: dict[str, str] = dataclasses.field(default_factory=dict)


class TestDashPrefixedValueContract:
    """``--key=--value`` delivers a ``--``-prefixed value on every front-end.

    The ``=`` form is the escape argparse, click and cyclopts all honor natively, and
    vanilla does not split it back into two tokens. The dict-subkey and append spellings
    go through the shared argv scan, which keeps it whole too.
    """

    def test_scalar(self, loader: ConfargLoader) -> None:
        """``--key=--value`` stores the dashed token as the field's value."""
        assert loader.load(_DashValued, argv=["--key=--value"], env={}).key == "--value"

    def test_scalar_single_dash(self, loader: ConfargLoader) -> None:
        """``--key=-v`` delivers a single-dash value: the one spelling all five take (BUG-223)."""
        assert loader.load(_DashValued, argv=["--key=-v"], env={}).key == "-v"

    def test_list_element_single_dash(self, loader: ConfargLoader) -> None:
        """``--tags=-a`` gives a one-element list of a single-dash item (BUG-223)."""
        assert loader.load(_DashValued, argv=["--tags=-a"], env={}).tags == ["-a"]

    def test_negative_number_needs_no_escape(self, loader: ConfargLoader) -> None:
        """A negative number in the space form is a value on all five, a string field's included (BUG-223)."""
        assert loader.load(_DashValued, argv=["--key", "-5"], env={}).key == "-5"

    def test_single_dash_space_form_is_a_value_where_no_option_reads_it(self) -> None:
        """``--key -x`` sets ``-x`` on vanilla, click and typer (BUG-223).

        Vanilla has no single-dash flags and click takes the next token for a one-value
        option, so the token has nothing else to be
        (docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#a-single-dash-value-is-the-backends-to-read).
        """
        for loader in (VanillaLoader(), ClickLoader(), TyperLoader()):
            assert loader.load(_DashValued, argv=["--key", "-x"], env={}).key == "-x", loader.id

    def test_single_dash_space_form_is_refused_where_the_backend_reads_an_option(self) -> None:
        """Argparse and cyclopts refuse ``--key -x`` in their own words, as for their own options (BUG-223).

        The approved divergence
        (docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#a-single-dash-value-is-the-backends-to-read):
        each reads ``-x`` as an option by its own rule, and ``--key=-x`` is the escape.
        """
        for loader in (ArgparseLoader(), CycloptsLoader()):
            with pytest.raises(SystemExit) as excinfo:
                loader.load(_DashValued, argv=["--key", "-x"], env={})
            assert excinfo.value.code != 0, loader.id

    def test_dict_subkey(self, loader: ConfargLoader) -> None:
        """``--d.x=--v`` keys a dict with a dashed value."""
        assert loader.load(_DashValued, argv=["--d.x=--v"], env={}).d == {"x": "--v"}

    def test_list_element(self, loader: ConfargLoader) -> None:
        """``--tags=--a`` gives a one-element list, and stops before the next real flag."""
        cfg = loader.load(_DashValued, argv=["--tags=--a", "--key", "k"], env={})
        assert cfg.tags == ["--a"]
        assert cfg.key == "k"

    def test_list_append(self, loader: ConfargLoader) -> None:
        """``--tags+=--a`` appends a dashed element."""
        cfg = loader.load(_DashValued, argv=["--tags", "x", "--tags+=--a"], env={})
        assert cfg.tags == ["x", "--a"]

    def test_list_append_beside_a_bare_append(self, loader: ConfargLoader) -> None:
        """A bare append next door neither eats the ``=`` escape nor costs the dashed element."""
        cfg = loader.load(_DashValued, argv=["--tags", "x", "--tags+=--a", "--tags+"], env={})
        assert cfg.tags == ["x", "--a"]

    def test_only_the_eq_value_is_shielded(self, loader: ConfargLoader) -> None:
        """The shield covers the ``=`` value alone: a following ``--`` token is still a flag."""
        cfg = loader.load(_DashValued, argv=["--tags=--a", "--d.x=v"], env={})
        assert cfg.tags == ["--a"]
        assert cfg.d == {"x": "v"}


class TestRemoteConfigSourceContract:
    """A URL works wherever a config-file path works, identically on every front-end.

    Every channel reaches the same loader, so these are the tests that would catch a front-end
    that parsed a location differently or converted it to a path on the way in.
    """

    def test_config_flag_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """--config accepts a URL token."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 5432\n")
        cfg = loader.load(Simple, argv=["--config", f"{tmp_http}/app.yaml"], env={})
        assert cfg == Simple(host="served", port=5432)

    def test_config_flag_equals_form_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """The --config=<url> form parses the whole URL as one value."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 5432\n")
        cfg = loader.load(Simple, argv=[f"--config={tmp_http}/app.yaml"], env={})
        assert cfg == Simple(host="served", port=5432)

    def test_files_param_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """files= accepts a URL string alongside paths."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 9999\n")
        cfg = loader.load(Simple, argv=[], env={}, files=[f"{tmp_http}/app.yaml"])
        assert cfg == Simple(host="served", port=9999)

    def test_env_config_pointer_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """An env var naming a config location may name a URL."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 7777\n")
        cfg = loader.load(
            Simple,
            argv=[],
            env={"APP_CONFIG_FILE": f"{tmp_http}/app.yaml"},
            env_config="APP_CONFIG_FILE",
        )
        assert cfg == Simple(host="served", port=7777)

    def test_env_config_var_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """The <PREFIX>CONFIG env channel may name a URL."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 4444\n")
        cfg = loader.load(
            Simple,
            argv=[],
            env={"MYAPP_CONFIG": f"{tmp_http}/app.yaml"},
            env_prefix="MYAPP_",
        )
        assert cfg == Simple(host="served", port=4444)

    def test_subkey_config_flag_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """--config.<subpath> mounts a served document under that key."""
        (tmp_path / "db.yaml").write_text("host: db_host\nport: 5555\nname: db_name\n")
        cfg = loader.load(AppConfig, argv=["--config.db", f"{tmp_http}/db.yaml"], env={})
        assert cfg.db == DbConfig(host="db_host", port=5555, name="db_name")

    def test_subkey_env_config_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """CONFIG__<SUBPATH> mounts a served document under that key."""
        (tmp_path / "db.yaml").write_text("host: db_host\nport: 5555\nname: db_name\n")
        cfg = loader.load(
            AppConfig,
            argv=[],
            env={"MYAPP_CONFIG__DB": f"{tmp_http}/db.yaml"},
            env_prefix="MYAPP_",
        )
        assert cfg.db == DbConfig(host="db_host", port=5555, name="db_name")

    def test_append_config_flag_takes_a_url(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """--config.<subpath>+ appends a served document to a list field."""
        (tmp_path / "one.yaml").write_text("host: appended\nport: 1\n")
        cfg = loader.load(WithCsvRows, argv=["--config.db+", f"{tmp_http}/one.yaml"], env={})
        assert cfg.db == [Simple(host="appended", port=1)]

    def test_a_url_and_a_path_merge_in_order(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """A URL and a local path are one priority level, applied left to right."""
        (tmp_path / "base.yaml").write_text("host: base\nport: 1000\n")
        override = tmp_path / "override.yaml"
        override.write_text("port: 2000\n")
        cfg = loader.load(
            Simple,
            argv=["--config", f"{tmp_http}/base.yaml", "--config", str(override)],
            env={},
        )
        assert cfg == Simple(host="base", port=2000)

    def test_cli_still_overrides_a_url_config(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """Source precedence is unchanged: a URL is a config file, below env and CLI."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 1111\n")
        cfg = loader.load(Simple, argv=["--config", f"{tmp_http}/app.yaml", "--port", "2222"], env={})
        assert cfg == Simple(host="served", port=2222)

    def test_env_still_overrides_a_url_config(self, loader: ConfargLoader, tmp_path: Path, tmp_http: str) -> None:
        """A served document loses to an inline env var, as a local file does."""
        (tmp_path / "app.yaml").write_text("host: served\nport: 1111\n")
        cfg = loader.load(
            Simple,
            argv=["--config", f"{tmp_http}/app.yaml"],
            env={"MYAPP_PORT": "3333"},
            env_prefix="MYAPP_",
        )
        assert cfg == Simple(host="served", port=3333)

    def test_a_file_url_equals_the_path_it_names(self, loader: ConfargLoader, tmp_yaml) -> None:
        """file:// is not a second code path: it produces the same merged dict."""
        cfg_file = tmp_yaml("host: filehost\nport: 5432\n")
        from_path = loader.merge(Simple, argv=["--config", str(cfg_file)], env={})
        from_url = loader.merge(Simple, argv=["--config", cfg_file.as_uri()], env={})
        assert from_path == from_url

    def test_a_class_tag_in_a_served_document_is_seen(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        tmp_http: str,
    ) -> None:
        """The tag pre-scan reads served documents too, so a subclass field still gets its flag."""
        (tmp_path / "app.yaml").write_text(f"class: {__name__}._SQLiteDB\n")
        result = loader.load(
            _BaseDB,
            argv=["--config", f"{tmp_http}/app.yaml", "--dbpath", "/var/db/app.sqlite"],
            env={},
        )
        assert result == _SQLiteDB(dbpath="/var/db/app.sqlite")

    def test_an_unregistered_scheme_is_reported(self, loader: ConfargLoader) -> None:
        """Every front-end reports an unknown scheme the same way."""
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="No handler registered"):
            loader.load(Simple, argv=["--config", "gs://bucket/app.yaml"], env={})

    def test_a_registered_scheme_reaches_every_front_end(
        self,
        loader: ConfargLoader,
        scheme_registry,
    ) -> None:
        """A handler registered once serves all five front-ends, through every channel."""
        confarg.register_scheme("mem", lambda loc: b"host: from-mem\nport: 8080\n")
        cfg = loader.load(Simple, argv=["--config", "mem://anywhere/app.yaml"], env={})
        assert cfg == Simple(host="from-mem", port=8080)


# ---------------------------------------------------------------------------
# Mount parity: --config.<path>, CONFIG__<PATH> and __include__ are one operation
# ---------------------------------------------------------------------------


@dataclass
class _MountHost:
    """Target whose one field is a free-form node, so any fragment shape can land there."""

    node: Any = None


@dataclass
class _MountTagHost:
    """Target with a union-typed node, so a fragment can name its variant with a class tag."""

    db: _RootSQLite | _RootDBServer | None = None


class TestMountParity:
    """The three mount routes accept the same fragment and produce the same merged dict.

    They are spelled differently on purpose
    (docs-dev/architecture/design-decisions/mount-keyword-per-channel.md#the-mount-keyword-is-spelled-per-channel), but
    what they mount does not differ: each reads its value as an ``__include__`` value through
    one resolver (docs-dev/architecture/config-files/mounting.md#mounting),
    so the CLI and env routes take the non-dict roots, data files and CSV options ``__include__``
    takes at the same node.
    """

    @pytest.mark.parametrize(
        ("fragment_name", "fragment", "expected"),
        [
            ("frag.yaml", "a: 1\nb: two\n", {"a": 1, "b": "two"}),
            ("frag.yaml", "- 1\n- 2\n", [1, 2]),
            ("frag.yaml", "42\n", 42),
            ("frag.json", '["x", "y"]', ["x", "y"]),
        ],
        ids=["dict-root", "list-root", "scalar-root", "json-list-root"],
    )
    def test_every_route_mounts_every_fragment_shape(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        fragment_name: str,
        fragment: str,
        expected: Any,
    ) -> None:
        """All three routes mount a fragment of any root type identically."""
        frag = tmp_path / fragment_name
        frag.write_text(fragment, encoding="utf-8")
        via_include = tmp_path / "via_include.yaml"
        via_include.write_text(f"node:\n  {INCLUDE_KEY}: ./{fragment_name}\n", encoding="utf-8")

        from_cli = loader.merge(_MountHost, argv=["--config.node", str(frag)], env={})
        from_env = loader.merge(
            _MountHost,
            argv=[],
            env={"MYAPP_CONFIG__NODE": str(frag)},
            env_prefix="MYAPP_",
        )
        from_file = loader.merge(_MountHost, argv=[], env={}, files=[via_include])

        assert from_cli == {"node": expected}
        assert from_env == from_cli
        assert from_file == from_cli

    def test_a_subpath_naming_no_field_is_refused_by_the_flag_routes(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
    ) -> None:
        """The two routes that intercept a flag check their subpath; the file route cannot (BUG-50).

        A file's mount key is a node the file author wrote, so the same typo is data there
        and surfaces at ``build()`` as an unknown field instead.
        """
        frag = tmp_path / "frag.yaml"
        frag.write_text("host: h\n", encoding="utf-8")
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.merge(_MountHost, argv=["--config.nodee", str(frag)], env={})
        with pytest.raises(_REJECTS_BARE_FLAG):
            loader.merge(
                _MountHost,
                argv=[],
                env={"MYAPP_CONFIG__NODEE": str(frag)},
                env_prefix="MYAPP_",
            )

    def test_every_route_takes_the_options_object(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """The {path, orient, header} include form is spelled in every channel."""
        csv = tmp_path / "users.csv"
        csv.write_text("name,age\nalice,30\n", encoding="utf-8")
        spec = {"path": csv.as_posix(), "orient": "columns"}
        via_include = tmp_path / "via_include.yaml"
        via_include.write_text(
            f"node:\n  {INCLUDE_KEY}:\n    path: ./users.csv\n    orient: columns\n",
            encoding="utf-8",
        )
        expected = {"node": {"name": ["alice"], "age": ["30"]}}

        from_cli = loader.merge(_MountHost, argv=["--config.node", json.dumps(spec)], env={})
        from_env = loader.merge(
            _MountHost,
            argv=[],
            env={"MYAPP_CONFIG__NODE": json.dumps(spec)},
            env_prefix="MYAPP_",
        )
        from_file = loader.merge(_MountHost, argv=[], env={}, files=[via_include])

        assert from_cli == expected
        assert from_env == expected
        assert from_file == expected

    def test_a_data_file_mounts_at_a_node_from_the_cli(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """A CSV lands at a subpath without the append suffix."""
        csv = tmp_path / "rows.csv"
        csv.write_text("val\nalpha\nbeta\n", encoding="utf-8")
        target = make_target("vals", list[str], default_factory=list)
        result = loader.load(target, argv=["--config.vals", str(csv)], env={})
        assert result.vals == ["alpha", "beta"]

    def test_include_inside_an_appended_fragment_is_resolved(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
    ) -> None:
        """An __include__ in a file reached by --config.<path>+ is resolved.

        The dunder key never reaches the merged dict as user data (BUG-42).
        """
        (tmp_path / "part.yaml").write_text("host: inner\n", encoding="utf-8")
        item = tmp_path / "item.yaml"
        item.write_text(f"{INCLUDE_KEY}: part.yaml\n", encoding="utf-8")
        target = make_target("items", list[dict[str, str]], default_factory=list)

        merged = loader.merge(target, argv=["--config.items+", str(item)], env={})
        assert merged == {"items": {ListOp.APPEND: [{"host": "inner"}]}}

    def test_append_parity_between_cli_and_file(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """--config.f+ FILE and f: {__append__: {__include__: FILE}} mean the same thing.

        Both extend the list with the fragment's items: appending is the append op's job
        and the mount has no say in it
        (docs-dev/architecture/design-decisions/plus-is-a-merge-operator.md#the--suffix-is-a-merge-operator-not-a-list-spelling).
        """
        rows = tmp_path / "rows.yaml"
        rows.write_text("- gamma\n- delta\n", encoding="utf-8")
        base = tmp_path / "base.yaml"
        base.write_text("tags:\n  - alpha\n", encoding="utf-8")
        via_file = tmp_path / "via_file.yaml"
        via_file.write_text(f"tags:\n  __append__:\n    {INCLUDE_KEY}: ./rows.yaml\n", encoding="utf-8")
        target = make_target("tags", list[str], default_factory=list)

        from_cli = loader.load(target, argv=["--config.tags+", str(rows)], env={}, files=[base])
        from_file = loader.load(target, argv=[], env={}, files=[base, via_file])

        assert from_cli.tags == ["alpha", "gamma", "delta"]
        assert from_file.tags == from_cli.tags

    def test_class_tag_in_an_include_replaces_the_node(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """A class tag inside an include discards the base node, as --config does.

        The rule in
        docs-dev/architecture/design-decisions/class-tag-replaces.md#a-class-tag-replaces-not-merges holds for
        ``db: {__include__: …}`` as for ``--config.db``.
        """
        sqlite = tmp_path / "sqlite.yaml"
        sqlite.write_text(
            f"class: {__name__}._RootSQLite\ndbpath: /tmp/db.sqlite\n",
            encoding="utf-8",
        )
        base = tmp_path / "base.yaml"
        base.write_text("db:\n  host: example.com\n  port: 5432\n  name: mydb\n", encoding="utf-8")
        via_include = tmp_path / "via_include.yaml"
        via_include.write_text(f"db:\n  {INCLUDE_KEY}: ./sqlite.yaml\n", encoding="utf-8")

        from_cli = loader.merge(_MountTagHost, argv=["--config.db", str(sqlite)], env={}, files=[base])
        from_file = loader.merge(_MountTagHost, argv=[], env={}, files=[base, via_include])

        assert "host" not in from_cli["db"]  # the tag replaced the server config outright
        assert from_file == from_cli


# ---------------------------------------------------------------------------
# A variant that demands its tag takes no part in the untagged match (BUG-295)
# ---------------------------------------------------------------------------


@dataclass
class _AllDefaultsDB:
    k: int = 0


@dataclass
class _NeedsDB:
    x: str


@dataclass
class _DemandingBesideAllDefaults:
    db: _BaseDB | _AllDefaultsDB


@dataclass
class _DemandingBesideNeeds:
    db: _BaseDB | _NeedsDB


@dataclass
class _HoldsDemanding:
    inner: _BaseDB


@dataclass
class _HoldsAllDefaults:
    inner: _AllDefaultsDB


@dataclass
class _DemandingOneLevelDown:
    holder: _HoldsDemanding | _HoldsAllDefaults


class TestAVariantThatDemandsItsTagContract:
    """A struct with subclasses is built only through a class a tag names, so an untagged value never selects it."""

    def test_an_empty_value_builds_the_variant_that_takes_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``{}`` builds the all-defaults variant, not the base that demands its tag."""
        cfg = tmp_yaml("db: {}\n")
        result = loader.load(_DemandingBesideAllDefaults, argv=["--config", str(cfg)], env={})
        assert result == _DemandingBesideAllDefaults(db=_AllDefaultsDB())

    def test_a_value_no_variant_takes_is_the_unions_refusal(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A value the other variant refuses gets the union's refusal, its line for the base naming the demand.

        The base's refusal does not stand for the union's: the other variant's reason is said too.
        """
        cfg = tmp_yaml("db: {}\n")
        with pytest.raises(TypeCoercionError) as excinfo:
            loader.load(_DemandingBesideNeeds, argv=["--config", str(cfg)], env={})
        message = str(excinfo.value)
        assert message.startswith("Cannot coerce dict {} to _BaseDB | _NeedsDB at 'db':")
        assert "_BaseDB: cannot construct '_BaseDB' at 'db': it has subclasses" in message
        assert "_NeedsDB: " in message

    def test_a_fields_value_tells_variants_apart_by_the_same_rule(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Two variants told apart by a field's value: ``{}`` there is no value of the field that demands its tag."""
        cfg = tmp_yaml("holder:\n  inner: {}\n")
        result = loader.load(_DemandingOneLevelDown, argv=["--config", str(cfg)], env={})
        assert result == _DemandingOneLevelDown(holder=_HoldsAllDefaults(inner=_AllDefaultsDB()))


# ---------------------------------------------------------------------------
# Key order: the merged dict is written in argv order (BUG-87)
# ---------------------------------------------------------------------------


@dataclass
class _OrderV1:
    a: int = 1


@dataclass
class _OrderV2:
    b: int = 2


@dataclass
class _OrderInner:
    x: int = 0
    y: int = 0


@dataclass
class _OrderBase:
    base_field: int = 0


@dataclass
class _OrderSub(_OrderBase):
    sub_field: int = 0


@dataclass
class _OrderHolder:
    p: int = 0
    q: int = 0
    s: _OrderInner = dataclasses_field(default_factory=_OrderInner)
    u: _OrderV1 | _OrderV2 | None = None
    b: _OrderBase = dataclasses_field(default_factory=_OrderBase)


class TestMergedKeyOrderContract:
    """Vanilla writes each flag where argv spells it, so a dump of the merged dict is byte-identical.

    Dict equality ignores order, so each case compares the serialized dict (BUG-87).
    """

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            pytest.param(["--q", "1", "--p", "2"], {"q": 1, "p": 2}, id="fields-against-declaration-order"),
            pytest.param(
                ["--s.y", "1", "--p", "3", "--s.x", "2"],
                {"s": {"y": 1, "x": 2}, "p": 3},
                id="nested-interleaved",
            ),
            pytest.param(
                ["--u.a", "7", "--u.class", f"{__name__}._OrderV1"],
                {"u": {"a": 7, "class": f"{__name__}._OrderV1"}},
                id="union-tag-after-variant-flags",
            ),
            pytest.param(
                ["--b.class", f"{__name__}._OrderSub", "--b.sub_field", "4", "--b.base_field", "3"],
                {"b": {"class": f"{__name__}._OrderSub", "sub_field": 4, "base_field": 3}},
                id="inheritance-tag-before-fields",
            ),
        ],
    )
    def test_keys_follow_argv(self, loader: ConfargLoader, argv: list[str], expected: dict[str, Any]) -> None:
        """Every front-end serializes the merged dict exactly as vanilla does."""
        merged = loader.merge(_OrderHolder, argv=argv, env={}, config_flag="")
        assert json.dumps(merged) == json.dumps(expected)


# ---------------------------------------------------------------------------
# Occurrences are written in argv order (BUG-111, BUG-95)
# ---------------------------------------------------------------------------


class _OrderPt(NamedTuple):
    x: int = 0
    y: int = 0


@dataclass
class _OrderInterleaved:
    pt: _OrderPt = dataclasses_field(default_factory=_OrderPt)
    s: _OrderInner = dataclasses_field(default_factory=_OrderInner)
    b: str | bool | None = None


class TestArgvOrderContract:
    """Every front-end writes each occurrence where argv spells it, as vanilla's loop does."""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            pytest.param(
                ["--pt.x", "1", "--pt", "7", "8", "--pt.y", "2"],
                {"pt": {ListOp.BASE: [7, 8], "y": 2}},
                id="arity-flag-between-sub-flags",
            ),
            pytest.param(["--s.x", "1", "--s", '{"y": 5}', "--s.y", "2"], {"s": {"y": 2}}, id="blob-between-sub-flags"),
            pytest.param(["--b.json", "5", "--b", "no"], {"b": "no"}, id="plain-flag-after-cast"),
            pytest.param(["--b", "no", "--b.json", "5"], {"b": 5}, id="cast-after-plain-flag"),
            pytest.param(["--s.x", "1", "--s.x", "2"], {"s": {"x": 2}}, id="repeated-scalar-flag"),
        ],
    )
    def test_later_occurrence_wins(self, loader: ConfargLoader, argv: list[str], expected: dict[str, Any]) -> None:
        """A later occurrence overwrites what an earlier one wrote at its path (BUG-111, BUG-95)."""
        assert loader.merge(_OrderInterleaved, argv=argv, env={}, config_flag="") == expected


# ---------------------------------------------------------------------------
# Final[T] is T: every walk sees through the qualifier
# ---------------------------------------------------------------------------


@dataclass
class _FinalInner:
    x: int = 1


@dataclass
class _WithFinals:
    inner: Final[_FinalInner] = dataclasses_field(default_factory=_FinalInner)
    n: Final[int] = 3


class TestFinalContract:
    """A ``Final[T]`` field merges and builds exactly as a ``T`` field does."""

    def test_struct_sub_flag(self, loader: ConfargLoader) -> None:
        """The sub-flags registration lists for ``Final[Struct]`` are the ones the walk accepts."""
        assert loader.load(_WithFinals, argv=["--inner.x", "5"], env={}).inner == _FinalInner(x=5)

    def test_scalar_merges_coerced(self, loader: ConfargLoader) -> None:
        """A ``Final[int]`` token is coerced at merge time, as an ``int`` token is."""
        assert loader.merge(_WithFinals, argv=["--n", "4"], env={}) == {"n": 4}


# ---------------------------------------------------------------------------
# A missing field's remedy names a flag the CLI accepts
# ---------------------------------------------------------------------------


@dataclass
class _RemedyItem:
    name: str
    size: int


@dataclass
class _RemedyList:
    items: list[_RemedyItem]


@dataclass
class _RemedyPair:
    t: tuple[_RemedyItem, _RemedyItem]


@dataclass
class _RemedyVarTuple:
    v: tuple[_RemedyItem, ...]


@dataclass
class _RemedyDict:
    d: dict[str, _RemedyItem]


@dataclass
class _RemedyNestedList:
    rows: list[list[_RemedyItem]]


@dataclass
class _RemedyPoint:
    p: _Point


@dataclass
class _RemedyOptionalPoint:
    p: _Point | None = None


class TestMissingFieldRemedyContract:
    """The flag a ``MissingFieldError`` tells the user to pass is one every front-end accepts."""

    @pytest.mark.parametrize(
        ("target", "argv", "flag"),
        [
            pytest.param(_RemedyList, ["--items.0.name", "a"], "--items.0.size", id="list-element"),
            pytest.param(
                _RemedyPair,
                ["--t.0.name", "a", "--t.0.size", "1", "--t.1.name", "b"],
                "--t.1.size",
                id="fixed-tuple-element",
            ),
            pytest.param(_RemedyVarTuple, ["--v.0.name", "a"], "--v.0.size", id="var-tuple-element"),
            pytest.param(_RemedyNestedList, ["--rows.0.0.name", "a"], "--rows.0.0.size", id="nested-list-element"),
            pytest.param(_RemedyDict, ["--d.k.name", "a"], "--d.k.size", id="dict-value"),
            pytest.param(_RemedyOptionalPoint, ["--p", "1"], "--p.y", id="short-optional-namedtuple-run"),
        ],
    )
    def test_remedy_flag_completes_the_load(
        self,
        loader: ConfargLoader,
        target: type,
        argv: list[str],
        flag: str,
    ) -> None:
        """Passing the flag the message names, as the CLI spells it, builds the field it reported (BUG-165).

        A namedtuple's positions shorter than its arity leave a field missing like any other
        (BUG-167).
        """
        with pytest.raises(MissingFieldError) as exc_info:
            loader.load(target, argv=argv, env={})
        remedy = re.search(r"Set it via CLI \((\S+)\)", str(exc_info.value))
        assert remedy is not None
        assert remedy.group(1) == flag
        loader.load(target, argv=[*argv, flag, "1"], env={})

    def test_remedy_flag_keeps_a_dict_key_spelled_like_an_index(self, loader: ConfargLoader) -> None:
        """A dict key spelled ``x[0]`` is one segment of the flag, never an index (BUG-169)."""
        with pytest.raises(MissingFieldError, match=re.escape("Set it via CLI (--d.x[0].size)")):
            loader.load(_RemedyDict, argv=["--d.x[0].name", "a"], env={})
        cfg = loader.load(_RemedyDict, argv=["--d.x[0].name", "a", "--d.x[0].size", "1"], env={})
        assert cfg.d == {"x[0]": _RemedyItem("a", 1)}

    def test_short_whole_value_namedtuple_names_the_missing_field(
        self,
        whole_value_arity_loader: ConfargLoader,
    ) -> None:
        """A whole ``[...]`` token shorter than a namedtuple reports the field it stops before (BUG-167)."""
        with pytest.raises(MissingFieldError, match=r"Set it via CLI \(--p\.y\)"):
            whole_value_arity_loader.load(_RemedyPoint, argv=["--p", "[1]"], env={})
        cfg = whole_value_arity_loader.load(_RemedyPoint, argv=["--p", "[1]", "--p.y", "2"], env={})
        assert cfg.p == _Point(1, 2)

    @pytest.mark.parametrize(
        ("target", "argv", "flag"),
        [
            pytest.param(_RemedyItem, ["--app.name", "a"], "--app.size", id="field"),
            pytest.param(_RemedyList, ["--app.items.0.name", "a"], "--app.items.0.size", id="list-element"),
            pytest.param(_RemedyOptionalPoint, ["--app.p", "1"], "--app.p.y", id="short-optional-namedtuple-run"),
        ],
    )
    def test_remedy_flag_is_spelled_under_the_cli_prefix(
        self,
        loader: ConfargLoader,
        target: type,
        argv: list[str],
        flag: str,
    ) -> None:
        """Under a ``cli_prefix`` the remedy names the flag inside it, the one the CLI accepts (BUG-168)."""
        with pytest.raises(MissingFieldError) as exc_info:
            loader.load(target, argv=argv, env={}, cli_prefix="app")
        remedy = re.search(r"Set it via CLI \((\S+)\)", str(exc_info.value))
        assert remedy is not None
        assert remedy.group(1) == flag
        loader.load(target, argv=[*argv, flag, "1"], env={}, cli_prefix="app")

    @pytest.mark.parametrize(
        ("cli_prefix", "usage", "argv"),
        [
            pytest.param("app", "--app <value>", ["--app", "5"], id="prefix"),
            pytest.param("", "--json <json>", ["--json", "5"], id="no-prefix"),
        ],
    )
    def test_scalar_root_remedy_names_the_flag_that_sets_it(
        self,
        loader: ConfargLoader,
        cli_prefix: str,
        usage: str,
        argv: list[str],
    ) -> None:
        """A scalar target no channel supplied names its flag: the bare prefix, or the root cast without one (BUG-168).

        Without a prefix the bare ``--<prefix>`` has no spelling, so the remedy offers the root
        ``json`` cast, the one CLI spelling such a root keeps.
        """
        with pytest.raises(MissingFieldError, match=re.escape(f"via CLI flag ({usage})")):
            loader.load(int, argv=[], env={}, cli_prefix=cli_prefix)
        assert loader.load(int, argv=argv, env={}, cli_prefix=cli_prefix) == 5

    def test_struct_root_refusing_empty_call_is_a_missing_root(self, loader: ConfargLoader) -> None:
        """A struct root no channel supplied is missing when its constructor refuses `{}` (BUG-184).

        ``OneOf`` defaults every ``__init__`` parameter and still refuses an empty call, so the
        all-default shortcut does not apply: the root is reported as a scalar root nothing
        supplied, never as the constructor's own ``TypeError``.
        """
        with pytest.raises(MissingFieldError, match="No value provided for target type"):
            loader.load(OneOf, argv=[], env={})

    @pytest.mark.parametrize(
        ("cli_prefix", "flag"),
        [pytest.param("app", "--app.json", id="prefix"), pytest.param("", "--json", id="no-prefix")],
    )
    def test_remedy_below_a_non_struct_root_names_the_root_cast(
        self,
        loader: ConfargLoader,
        cli_prefix: str,
        flag: str,
    ) -> None:
        """A field below a non-struct root is set only with the whole root, so its remedy names the root cast (BUG-172).

        No flag addresses a path below such a root: ``--0.size`` reads as a positional, and
        ``--app.0.size`` would be refused.
        """
        with pytest.raises(MissingFieldError) as exc_info:
            loader.load(list[_RemedyItem], argv=[flag, '[{"name": "a"}]'], env={}, cli_prefix=cli_prefix)
        assert f"Set it via CLI ({flag} <json>)" in str(exc_info.value)
        got = loader.load(list[_RemedyItem], argv=[flag, '[{"name": "a", "size": 1}]'], env={}, cli_prefix=cli_prefix)
        assert got == [_RemedyItem("a", 1)]


class TestClassTagPointsToCall:
    """An incompatible ``class`` tag on a typed field refuses and names the ``call`` spec (FEAT-29)."""

    def test_tag_refusal_names_call_on_every_frontend(self, loader: ConfargLoader) -> None:
        """The refusal for a tag naming an unrelated class names call on every front-end."""
        with pytest.raises(TypeCoercionError, match=re.escape("is not a subclass of")) as info:
            loader.load(_TaglessOptional, argv=["--inner.class", "decimal.Decimal"], env={}, config_flag="")
        assert "'call:'" in str(info.value)


class TestAClassKeyNamingTheRunningScriptContract:
    """A tag naming the running script by its file's name says the class is a copy, in every front-end (FEAT-67)."""

    _SCRIPT = """
        from dataclasses import dataclass, field


        @dataclass
        class DBServerConfig:
            host: str = "h"


        @dataclass
        class SQLiteConfig:
            path: str = "p"


        @dataclass
        class Config:
            db: DBServerConfig | SQLiteConfig = field(default_factory=SQLiteConfig)
    """

    def test_the_refusal_names_the_class_it_copies(
        self,
        loader: ConfargLoader,
        running_script: Callable[..., Any],
    ) -> None:
        """``--db.class myapp.SQLiteConfig`` from ``myapp.py`` is a copy of ``__main__.SQLiteConfig``."""
        main = running_script(self._SCRIPT)
        with pytest.raises(TypeCoercionError, match=r"'myapp\.SQLiteConfig' is a copy of __main__\.SQLiteConfig"):
            loader.load(main.Config, argv=["--db.class", "myapp.SQLiteConfig"], env={})


class TestAnAppendThroughAUnion:
    """``--xs+`` appends wherever the walk takes ``--xs.<i>``, a union's sequence variant included (D4).

    A file's ``__append__`` builds on such a field, and the command line takes ``--xs.0`` and
    ``--xs.0-`` there, so the append does not ask the folded type whether it is a list.
    """

    @pytest.mark.parametrize(
        "field_type",
        [list[int] | None, list[int] | str, list[int] | set[str]],
        ids=["optional", "with-a-leaf", "two-sequences"],
    )
    def test_an_append_with_nothing_below(self, loader: ConfargLoader, field_type: Any) -> None:
        """With no base, the append is the whole list."""
        target = make_target("xs", field_type, default=None)
        assert loader.load(target, argv=["--xs+", "1"], env={}).xs in ([1], ["1"], {"1"})

    @pytest.mark.parametrize(
        "field_type",
        [list[int] | None, list[int] | str],
        ids=["optional", "with-a-leaf"],
    )
    def test_an_append_over_a_files_list(self, loader: ConfargLoader, tmp_yaml, field_type: Any) -> None:
        """Over a file's list, the append extends it, as a file's ``__append__`` would."""
        base = tmp_yaml("xs: [0]\n")
        target = make_target("xs", field_type, default=None)
        assert loader.load(target, argv=["--config", str(base), "--xs+", "1"], env={}).xs == [0, 1]

    def test_a_union_with_no_sequence_still_refuses(self, loader: ConfargLoader) -> None:
        """``int | str`` has no variant a ``+`` could append to."""
        target = make_target("xs", int | str, default=0)
        with pytest.raises(ConfargError, match=re.escape("which is not a list, set, or frozenset")):
            loader.load(target, argv=["--xs+", "1"], env={})


class _OverPt(NamedTuple):
    """A two-field namedtuple, whose fields a patch names."""

    x: int
    y: int


@dataclass
class _WithOverPt:
    """A namedtuple field with no default."""

    pt: _OverPt


@dataclass
class _WithPinnedUnion:
    """A field a pin can select the scalar variant of."""

    u: int | tuple[int, int] = 0


class TestAnOverrideThatReplacesTheListBelow:
    """A layer's own base or a cast pin replaces what a lower layer held, on every front-end."""

    def test_a_name_patch_beside_a_flags_whole_value_over_the_environment(self, loader: ConfargLoader) -> None:
        """``--pt 1 2 --pt.y 5`` over ``APP_PT='[7, 8]'`` builds as it does with no variable (5a)."""
        cfg = loader.load(
            _WithOverPt,
            argv=["--pt", "1", "2", "--pt.y", "5"],
            env={"APP_PT": "[7, 8]"},
            env_prefix="APP_",
        )
        assert cfg.pt == _OverPt(1, 5)

    def test_a_pin_over_a_lower_files_list(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The second file's pin selects the scalar, as it does alone (5b)."""
        lower = tmp_yaml("u: [1, 2]\n", filename="lower.yaml")
        upper = tmp_yaml("u: {__cast__: int, __value__: 5}\n", filename="upper.yaml")
        assert loader.load(_WithPinnedUnion, files=[lower, upper], argv=[], env={}).u == 5


@dataclass
class _DefaultedTuples:
    """A fixed and a variadic tuple with defaults, a scalar an expression reads, a nested pair."""

    t: tuple[int, int] = (0, 0)
    v: tuple[int, ...] = (0, 1)
    n: int = 42
    m: int = 0
    d: tuple[dict[str, int], int] = ({"a": 1}, 0)


@dataclass
class _UndefaultedTuple:
    """A fixed tuple with no default."""

    t: tuple[int, int]


class _DefaultPt(NamedTuple):
    """A namedtuple whose fields a patch names."""

    x: int
    y: int


_DEFAULT_PT = _DefaultPt(1, 2)


@dataclass
class _WithDefaultPt:
    """A namedtuple field with a default (BUG-109)."""

    pt: _DefaultPt = _DEFAULT_PT


@dataclass
class _ItemWithTuple:
    """A list item holding a defaulted tuple and a scalar a relative reference reads."""

    t: tuple[int, int] = (0, 0)
    port: int = 80
    url: str = ""


@dataclass
class _WithItems:
    """Items whose defaults sit below a list."""

    items: list[_ItemWithTuple] = dataclasses.field(default_factory=list)


@dataclass
class _LiteralDefault:
    """A default string spelled like an expression, which stays text."""

    s: str = "${HOME}"
    copy: str = ""


@dataclass
class _ShapeBase:
    """A struct a tag dispatches below."""

    size: tuple[int, int] = (1, 1)


@dataclass
class _WideShape(_ShapeBase):
    """A subclass with its own tuple default."""

    size: tuple[int, int] = (9, 9)


@dataclass
class _WithShape:
    """A field whose class a tag selects."""

    shape: _ShapeBase = dataclasses.field(default_factory=_ShapeBase)


@dataclass
class _Sqlite:
    """A variant a structural match tells apart by its keys."""

    path: str = "db.sqlite"


@dataclass
class _Postgres:
    """The other variant, holding the default a reference reads."""

    host: str = "localhost"
    port: int = 5432


@dataclass
class _IntX:
    """A variant a structural match tells apart from ``_StrX`` by the value at ``x``."""

    x: int = 0
    n: int = 1


@dataclass
class _StrX:
    """The same keys as ``_IntX``, another default at ``n``."""

    x: str = ""
    n: int = 2


@dataclass
class _Job:
    """A struct variant beside a dict one."""

    name: str
    retries: int = 0


@dataclass
class _WithStructUnions:
    """Unions of structs no class key names, and a label referencing below them (BUG-357)."""

    k: int = 5
    db: _Sqlite | _Postgres | None = None
    v: _IntX | _StrX | None = None
    job: _Job | dict[str, str] = dataclasses.field(default_factory=dict)
    label: str = ""


@dataclass
class _ListOfStructUnions:
    """A list of a union of structs no class key names, and a label referencing into it."""

    items: list[_Sqlite | _Postgres] = dataclasses.field(default_factory=list)
    label: str = ""


@dataclass
class _HoldsAStructUnion:
    """A union of structs no class key names, one level down."""

    db: _Sqlite | _Postgres = dataclasses.field(default_factory=_Sqlite)


@dataclass
class _SettlesStructUnions:
    """Unions of structs an expression sets, and a label referencing below them (BUG-367)."""

    src: dict[str, Any] = dataclasses.field(default_factory=dict)
    srcl: list[Any] = dataclasses.field(default_factory=list)
    empty: dict[str, Any] = dataclasses.field(default_factory=dict)
    db: _Sqlite | _Postgres = dataclasses.field(default_factory=_Sqlite)
    sub: _HoldsAStructUnion = dataclasses.field(default_factory=_HoldsAStructUnion)
    items: list[_Sqlite | _Postgres] = dataclasses.field(default_factory=list)
    label: str = ""


class TestADefaultBelowAUnionAStructuralMatchDecides:
    """The default layer lays the variant construction's struct match picks: a reference reads it (BUG-357)."""

    @pytest.mark.parametrize(
        ("argv", "label"),
        [
            (["--db.host", "db1", "--label", "port ${db.port}"], "port 5432"),
            (["--db.path-", "--db.host", "db1", "--label", "port ${db.port}"], "port 5432"),
            (["--v.x", "7", "--label", "n=${v.n}"], "n=1"),
            (["--v.x", "abc", "--label", "n=${v.n}"], "n=2"),
        ],
        ids=["keys", "keys-after-a-delete", "value-int", "value-str"],
    )
    def test_a_reference_reads_the_matched_variants_default(
        self,
        loader: ConfargLoader,
        argv: list[str],
        label: str,
    ) -> None:
        """The reference reads what the built value holds."""
        assert loader.load(_WithStructUnions, argv=argv, env={}).label == label

    def test_a_file_value_decides_as_on_argv(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file's native ``7`` picks ``_IntX`` as the token does."""
        cfg = tmp_yaml("v: {x: 7}\nlabel: 'n=${v.n}'\n")
        assert loader.load(_WithStructUnions, files=[cfg], argv=[], env={}).label == "n=1"

    def test_an_expression_the_keys_settle_lays_the_variant(self, loader: ConfargLoader) -> None:
        """The keys alone pick ``_Postgres``: the expression at ``host`` is never read."""
        argv = ["--db.host", "${label}", "--label", "x", "--v.x", "${db.port}"]
        assert loader.load(_WithStructUnions, argv=argv, env={}).v == _IntX(x=5432)

    def test_an_expression_the_values_would_read_lays_nothing(self, loader: ConfargLoader) -> None:
        """Before resolution ``${k}`` reads as text, picking ``_StrX``; the build is ``_IntX``, so nothing is laid."""
        built = loader.load(_WithStructUnions, argv=["--v.x", "${k}"], env={})
        assert built.v == _IntX(x=5, n=1)
        with pytest.raises(MissingReferenceError, match=r"v\.n"):
            loader.load(_WithStructUnions, argv=["--v.x", "${k}", "--label", "${v.n}"], env={})


class TestAReferenceBelowAnUndecidedUnionReportsItsRefusal:
    """A reference missing below a union construction refuses raises that refusal, the miss its cause (BUG-357)."""

    @pytest.mark.parametrize(
        ("db", "error", "match"),
        [
            ("{}", AmbiguousUnionError, r"Ambiguous union at 'db'"),
            ("{host: db1, path: x}", TypeCoercionError, r"Postgres: unknown field\(s\) \['path'\]"),
        ],
        ids=["ambiguous", "no-variant-covers"],
    )
    def test_the_refusal_is_raised(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        db: str,
        error: type[Exception],
        match: str,
    ) -> None:
        """The error construction raises without the reference, worded as it words it."""
        cfg = tmp_yaml(f"db: {db}\nlabel: 'port ${{db.port}}'\n")
        with pytest.raises(error, match=match) as raised:
            loader.load(_WithStructUnions, files=[cfg], argv=[], env={})
        assert isinstance(raised.value.__cause__, MissingReferenceError)

    @pytest.mark.parametrize("index", ["0", "-1"])
    def test_an_index_reaches_the_union_by_its_position(self, loader: ConfargLoader, tmp_yaml, index: str) -> None:
        """``items[-1]`` of a one-item list is ``items[0]``: the union there is refused either way."""
        cfg = tmp_yaml(f"items: [{{}}]\nlabel: '${{items[{index}].port}}'\n")
        with pytest.raises(AmbiguousUnionError, match=r"Ambiguous union at 'items\[0\]'") as raised:
            loader.load(_ListOfStructUnions, files=[cfg], argv=[], env={})
        assert isinstance(raised.value.__cause__, MissingReferenceError)

    def test_a_miss_elsewhere_stays_a_miss(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The refusal stands only for a reference below the union."""
        cfg = tmp_yaml("db: {}\nlabel: '${nope}'\n")
        with pytest.raises(MissingReferenceError, match="nope"):
            loader.load(_WithStructUnions, files=[cfg], argv=[], env={})

    def test_a_union_construction_builds_keeps_the_miss(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``{owner: ops}`` builds the dict variant: nothing is refused, the key is missing."""
        cfg = tmp_yaml("job: {owner: ops}\nlabel: '${job.name}'\n")
        with pytest.raises(MissingReferenceError, match=r"job\.name"):
            loader.load(_WithStructUnions, files=[cfg], argv=[], env={})

    @pytest.mark.parametrize(
        ("yaml", "argv", "match"),
        [
            ("src: {}\ndb: '${src}'\nlabel: '${db.port}'\n", ["--db.path-"], r"Ambiguous union at 'db'"),
            ("src: {}\nitems: ['${src}']\nlabel: '${items[0].port}'\n", ["--items.0.path-"], r"at 'items\[0\]'"),
            ("src: {}\nitems: ['${src}']\nlabel: '${items[-1].port}'\n", ["--items.0.path-"], r"at 'items\[0\]'"),
            (
                "srcl: [{}]\nitems: '${srcl}'\nlabel: '${items[-1].port}'\n",
                ["--items.0.path-"],
                r"at 'items\[0\]'",
            ),
        ],
        ids=["field", "list-item", "list-item-negative-index", "list-negative-index"],
    )
    def test_a_union_an_expression_settles_undecided_is_refused(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        yaml: str,
        argv: list[str],
        match: str,
    ) -> None:
        """A patch over ``${src}`` settles into ``{}``: the union is refused as ``db: {}`` is (BUG-367)."""
        cfg = tmp_yaml(yaml)
        with pytest.raises(AmbiguousUnionError, match=match) as raised:
            loader.load(_SettlesStructUnions, files=[cfg], argv=argv, env={})
        assert isinstance(raised.value.__cause__, MissingReferenceError)

    def test_a_delete_that_met_a_key_of_the_settled_dict_decides(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--items.0.path-`` removes the ``path`` ``${srcl}`` gave: ``_Sqlite`` builds, ``port`` misses (BUG-371)."""
        built = tmp_yaml("srcl: [{path: x}]\nitems: '${srcl}'\n")
        assert loader.load(_SettlesStructUnions, files=[built], argv=["--items.0.path-"], env={}).items == [_Sqlite()]
        cfg = tmp_yaml("srcl: [{path: x}]\nitems: '${srcl}'\nlabel: '${items[-1].port}'\n")
        with pytest.raises(MissingReferenceError, match=r"items\.-1\.port"):
            loader.load(_SettlesStructUnions, files=[cfg], argv=["--items.0.path-"], env={})

    def test_a_union_an_outer_settle_decides_keeps_the_miss(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """``sub.db`` settles into ``{}``, then ``sub`` over ``{db: {host: h}}``: ``_Postgres`` (BUG-367)."""
        low = tmp_path / "low.yaml"
        low.write_text("src: {db: {host: h}}\nempty: {}\nsub: '${src}'\nlabel: '${sub.db.port}'\n", encoding="utf-8")
        high = tmp_path / "high.yaml"
        high.write_text("sub: {db: '${empty}'}\n", encoding="utf-8")
        with pytest.raises(MissingReferenceError, match=r"sub\.db\.port"):
            loader.load(_SettlesStructUnions, files=[low, high], argv=["--sub.db.path-"], env={})


class TestAFieldDefaultIsTheBaseLayer:
    """A field default is what a patch applies over and what an expression reads (BUG-221, BUG-109).

    It enters ``build()`` below every source, as a lower file holding it would, so a list op
    on a defaulted tuple is applied or refused, never dropped, and ``${n}`` reads the 42 the
    class declares.
    """

    def test_a_files_append_to_a_fixed_tuple_is_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """BUG-221: the append overruns the default as it would a file's ``t: [0, 0]``."""
        cfg = tmp_yaml("t: {__append__: [1]}\n")
        with pytest.raises(ConfargError, match=re.escape("expected 2 elements, got 3")):
            loader.load(_DefaultedTuples, files=[cfg], argv=[], env={})

    def test_an_append_to_a_fixed_tuple_with_no_default_names_the_op(self, loader: ConfargLoader, tmp_yaml) -> None:
        """With nothing below it, the op itself is refused, as a dict field refuses it."""
        cfg = tmp_yaml("t: {__append__: [1]}\n")
        msg = "Cannot apply '__append__' to the tuple[int, int] at 't': it is an operation on a list."
        with pytest.raises(ConfargError, match=re.escape(msg)):
            loader.load(_UndefaultedTuple, files=[cfg], argv=[], env={})

    def test_an_append_extends_a_variadic_default(self, loader: ConfargLoader) -> None:
        """``--v+ 3`` over ``(0, 1)``."""
        assert loader.load(_DefaultedTuples, argv=["--v+", "3"], env={}).v == (0, 1, 3)

    def test_a_delete_shortens_a_variadic_default(self, loader: ConfargLoader) -> None:
        """``--v.0-`` and ``APP_V__0-`` alike."""
        assert loader.load(_DefaultedTuples, argv=["--v.0-"], env={}).v == (1,)
        assert loader.load(_DefaultedTuples, argv=[], env={"APP_V__0-": "1"}, env_prefix="APP_").v == (1,)

    def test_a_delete_from_a_fixed_default_unsets_the_position(self, loader: ConfargLoader) -> None:
        """``--t.0-`` unsets position 0 of the default, which an ``int`` position cannot leave unset (BUG-243)."""
        with pytest.raises(MissingFieldError, match=re.escape("Missing required field 't[0]'")):
            loader.load(_DefaultedTuples, argv=["--t.0-"], env={})

    def test_an_expression_reads_a_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``${n}`` reads 42 from a file, a flag and a variable alike."""
        cfg = tmp_yaml("m: '${n}'\n")
        assert loader.load(_DefaultedTuples, files=[cfg], argv=[], env={}).m == 42
        assert loader.load(_DefaultedTuples, argv=["--m", "${n}"], env={}).m == 42
        assert loader.load(_DefaultedTuples, argv=[], env={"APP_M": "${n}"}, env_prefix="APP_").m == 42

    def test_a_stray_key_on_a_defaulted_tuple_is_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``t: {foo: 1}`` is refused as it is with no default, never dropped."""
        cfg = tmp_yaml("t: {foo: 1}\n")
        with pytest.raises(ConfargError, match=re.escape("dict keys must be integer indices")):
            loader.load(_DefaultedTuples, files=[cfg], argv=[], env={})

    def test_a_whole_field_delete_falls_back_to_the_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--t-`` drops what the file set, and the default is what is left."""
        cfg = tmp_yaml("t: [5, 6]\n")
        assert loader.load(_DefaultedTuples, files=[cfg], argv=["--t-"], env={}).t == (0, 0)

    def test_a_patch_refines_a_default_element(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``d: {0: {b: 2}}`` merges into the default's dict, as over a file's ``[{a: 1}, 0]``."""
        cfg = tmp_yaml("d: {0: {b: 2}}\n")
        assert loader.load(_DefaultedTuples, files=[cfg], argv=[], env={}).d == ({"a": 1, "b": 2}, 0)

    @pytest.mark.parametrize("argv", [["--pt.1", "5"], ["--pt.y", "5"]], ids=["index", "name"])
    def test_a_namedtuple_patch_keeps_the_default(self, loader: ConfargLoader, argv: list[str]) -> None:
        """BUG-109: the default's other field survives the patch."""
        assert loader.load(_WithDefaultPt, argv=argv, env={}).pt == _DefaultPt(1, 5)

    def test_a_namedtuple_variable_keeps_the_default(self, loader: ConfargLoader) -> None:
        """BUG-109, from the environment."""
        cfg = loader.load(_WithDefaultPt, argv=[], env={"APP_PT__Y": "5"}, env_prefix="APP_")
        assert cfg.pt == _DefaultPt(1, 5)

    def test_a_tagged_subclass_patches_its_own_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The class the tag names lays its defaults, not the annotation's."""
        name = f"{__name__}._WideShape"
        cfg = tmp_yaml(f"shape: {{class: {name}, size: {{1: 5}}}}\n")
        assert loader.load(_WithShape, files=[cfg], argv=[], env={}).shape == _WideShape(size=(9, 5))

    def test_a_list_item_patches_its_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Defaults are laid below a list item as below a field."""
        cfg = tmp_yaml("items: [{t: {1: 5}}]\n")
        assert loader.load(_WithItems, files=[cfg], argv=[], env={}).items == [_ItemWithTuple(t=(0, 5))]

    def test_a_relative_reference_reads_an_items_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``${.port}`` in an item reads the item's own default."""
        cfg = tmp_yaml("items: [{url: 'http://h:${.port}'}]\n")
        assert loader.load(_WithItems, files=[cfg], argv=[], env={}).items[0].url == "http://h:80"

    def test_a_default_spelled_like_an_expression_stays_text(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The default is text, and a reference to it reads the text."""
        cfg = tmp_yaml("copy: '${s}'\n")
        built = loader.load(_LiteralDefault, files=[cfg], argv=[], env={})
        assert built == _LiteralDefault(s="${HOME}", copy="${HOME}")


# ---------------------------------------------------------------------------
# A type that holds itself (BUG-224)
# ---------------------------------------------------------------------------


@dataclass
class _SelfHolding:
    """A struct holding itself."""

    a: int = 0
    child: _SelfHolding | None = None


class _SelfHoldingPair(NamedTuple):
    """A namedtuple holding itself, with a mount point among its fields."""

    leaf: Simple | None = None
    nxt: _SelfHoldingPair | None = None


@dataclass
class _HoldsSelfHoldingPair:
    pair: _SelfHoldingPair | None = None


@dataclass
class _CycleBase:
    a: int = 0


@dataclass
class _CycleSub(_CycleBase):
    """A subclass holding its base, so the cycle runs through the subclass walk."""

    kid: _CycleBase | None = None


class TestSelfHoldingTypeContract:
    """A type that holds itself registers, and every depth vanilla reads is read alike (BUG-224).

    The static walk enters no node already on the path, as the mount-point listing does;
    the deeper flags are registered when argv types them.
    """

    def test_a_path_below_the_cut_is_read_at_any_depth(self, loader: ConfargLoader) -> None:
        """``--child.child.a`` is two struct re-entries deep, which no static flag reaches."""
        built = loader.load(_SelfHolding, argv=["--child.child.a", "5"], env={})
        assert built == _SelfHolding(child=_SelfHolding(child=_SelfHolding(a=5)))

    def test_a_member_flag_and_a_whole_value_below_the_cut(self, loader: ConfargLoader) -> None:
        """The node's own whole-value flag and its members' flags both reach below the cut."""
        argv = ["--child.a", "1", "--child.child", '{"a": 2}']
        built = loader.load(_SelfHolding, argv=argv, env={})
        assert built == _SelfHolding(child=_SelfHolding(a=1, child=_SelfHolding(a=2)))

    def test_a_namedtuple_that_holds_itself(self, loader: ConfargLoader) -> None:
        """A namedtuple on the path is a node the walk does not enter twice, as a struct is."""
        built = loader.load(_HoldsSelfHoldingPair, argv=["--pair.nxt.nxt.leaf.port", "1"], env={})
        deepest = _SelfHoldingPair(leaf=Simple(port=1))
        assert built == _HoldsSelfHoldingPair(pair=_SelfHoldingPair(nxt=_SelfHoldingPair(nxt=deepest)))

    def test_a_cycle_through_a_subclass(self, loader: ConfargLoader) -> None:
        """A subclass field holding the base closes the cycle through the subclass walk."""
        sub, base = f"{__name__}._CycleSub", f"{__name__}._CycleBase"
        argv = ["--class", sub, "--kid.class", sub, "--kid.kid.class", base, "--kid.kid.a", "3"]
        built = loader.load(_CycleBase, argv=argv, env={})
        assert built == _CycleSub(kid=_CycleSub(kid=_CycleBase(a=3)))

    def test_help_lists_the_node_and_not_its_members(self, populating_loader: ConfargLoader) -> None:
        """A struct already on the path keeps its own flag; its members' flags are registered when typed."""
        flags = populating_loader.registered_flags(_SelfHolding)
        assert flags is not None
        assert {"a", "child", "config.child"} <= flags
        assert not {f for f in flags if f.startswith("child.")}
        typed = populating_loader.registered_flags(_SelfHolding, argv=["--child.child.a", "5"])
        assert typed is not None
        assert "child.child.a" in typed
        assert "child.a" not in typed  # registered only when typed

    def test_a_namedtuple_cycle_lists_its_mount_point_once(self, populating_loader: ConfargLoader) -> None:
        """The mount-point listing ends on a namedtuple that holds itself, as on a struct."""
        flags = populating_loader.registered_flags(_HoldsSelfHoldingPair)
        assert flags is not None
        assert "config.pair.leaf" in flags
        assert "config.pair.nxt.leaf" not in flags


@dataclass
class _OpSec:
    a: int = 1
    b: int = 2


@dataclass
class _OpTarget:
    name: str = "dflt"
    sec: _OpSec = dataclasses_field(default_factory=_OpSec)
    xs: list[int] = dataclasses_field(default_factory=list)


class TestAFileSpellsAnOpInItsValue:
    """A file's op in the value means what argv's and the environment's op on the path means (FEAT-43).

    Argv and the environment spell an op on a path, a flag's or a variable's name, which is never
    data; a file's keys are its data, so it spells the op as a reserved key of the value instead.
    """

    @pytest.mark.parametrize(
        ("file_op", "argv", "env"),
        [
            pytest.param("name: {__unset__: true}", ["--name-"], {"APP_NAME-": ""}, id="node-delete"),
            pytest.param("xs: {__append__: [9]}", ["--xs+", "9"], {"APP_XS+": "9"}, id="append"),
            pytest.param("xs: {__delete__: [0]}", ["--xs.0-"], {"APP_XS__0-": ""}, id="index-delete"),
            pytest.param(
                "sec: {__unset__: true, a: 7}",
                ["--sec-", "--sec.a", "7"],
                {"APP_SEC-": "", "APP_SEC__A": "7"},
                id="node-delete-then-a-key",
            ),
            pytest.param(
                "xs: {__unset__: true, __append__: [9]}",
                ["--xs-", "--xs+", "9"],
                {"APP_XS-": "", "APP_XS+": "9"},
                id="node-delete-then-an-append",
            ),
        ],
    )
    def test_the_three_channels_agree(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        file_op: str,
        argv: list[str],
        env: dict[str, str],
    ) -> None:
        """Over the same lower file, the file's op, the flag and the variable build the same object."""
        base = tmp_yaml("name: low\nsec: {a: 5, b: 6}\nxs: [1, 2, 3]\n", "base.yaml")
        top = tmp_yaml(f"{file_op}\n", "top.yaml")
        via_file = loader.load(_OpTarget, argv=[], env={}, files=[base, top])
        via_argv = loader.load(_OpTarget, argv=argv, env={}, files=[base])
        via_env = loader.load(_OpTarget, argv=[], env=env, env_prefix="APP_", files=[base])
        assert via_file == via_argv == via_env

    @pytest.mark.parametrize(
        ("argv", "env"),
        [
            pytest.param([], {"APP_SEC.__unset__": "true"}, id="variable"),
            pytest.param(["--sec", '{"__unset__": true}'], {}, id="decoded-value"),
            pytest.param(["--config.sec.__unset__", "x.yaml"], {}, id="mount-point"),
        ],
    )
    def test_unset_is_reserved_on_the_other_channels(
        self,
        loader: ConfargLoader,
        argv: list[str],
        env: dict[str, str],
    ) -> None:
        """``__unset__`` is refused off a file as every reserved key is; its flag is in ``_RESERVED_KEYS``."""
        with pytest.raises(ConfargError, match="__unset__"):
            loader.load(_OpTarget, argv=argv, env=env, env_prefix="APP_", env_separator=".")


# ---------------------------------------------------------------------------
# A node types its keys by the class it names (BUG-233, BUG-236, BUG-110, BUG-113)
# ---------------------------------------------------------------------------


class _NamingJoiner:
    """A callable class whose constructor takes a list, which a run of tokens fills."""

    def __init__(self, parts: list[str], sep: str = "-") -> None:
        self.parts = parts
        self.sep = sep

    def __call__(self) -> str:
        return self.sep.join(self.parts)


class _NamingSingle:
    """A callable class whose ``parts`` is one string, which takes one token."""

    def __init__(self, parts: str) -> None:
        self.parts = parts

    def __call__(self) -> str:
        return self.parts


class _NamingMul:
    """A callable class built from an ``int``."""

    def __init__(self, factor: int) -> None:
        self.factor = factor

    def __call__(self, x: int) -> int:
        return x * self.factor


class _NamingWrap:
    """A callable class taking a Callable, which a nested spec builds."""

    def __init__(self, inner: Callable[[int], int]) -> None:
        self.inner = inner

    def __call__(self, x: int) -> int:
        return self.inner(x)


def _naming_join(parts: list[str], sep: str = "-") -> str:
    """A ``bind:`` / ``call:`` target taking a list."""
    return sep.join(parts)


def _naming_count(parts: list[str]) -> int:
    """A ``call:`` target filling an ``int`` field from a list."""
    return len(parts)


class _NamingPoint(NamedTuple):
    """A fixed-length sequence a named class declares."""

    x: int
    y: int


@dataclass
class _NamingShapes:
    """A callable class whose fields take a fixed count of tokens, or a run under ``Optional``."""

    pt: _NamingPoint = dataclasses_field(default_factory=lambda: _NamingPoint(0, 0))
    opt: tuple[int, int] | None = None

    def __call__(self) -> tuple[_NamingPoint, tuple[int, int] | None]:
        return self.pt, self.opt


def _naming_point(pt: _NamingPoint) -> _NamingPoint:
    """A ``bind:`` target taking a namedtuple."""
    return pt


_SHAPES = f"{__name__}._NamingShapes"


@dataclass
class _NamingCfg:
    """A Callable, an ``Any``, an ``int`` a typed call fills, and an ``int`` leaf."""

    f: Callable[..., Any] | None = None
    w: Callable[[int], int] | None = None
    x: Any = None
    n: int = 0
    leaf: int = 0


@dataclass
class _NamingA:
    """A struct with an ``a``."""

    a: int = 0


@dataclass
class _NamingB:
    """A struct with a ``b``."""

    b: int = 0


@dataclass
class _NamingBase:
    """A base whose subclasses type ``inner`` apart."""


@dataclass
class _NamingS1(_NamingBase):
    """``inner`` is an ``A``."""

    inner: _NamingA = dataclasses_field(default_factory=_NamingA)


@dataclass
class _NamingS2(_NamingBase):
    """``inner`` is a ``B``."""

    inner: _NamingB = dataclasses_field(default_factory=_NamingB)


@dataclass
class _NamingOpts:
    """``tags`` is a list."""

    tags: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _NamingOther:
    """``tags`` is one string."""

    tags: str = ""


@dataclass
class _NamingTask:
    """A base the tag restates a subclass of."""

    tags: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _NamingTaskA(_NamingTask):
    """The first class named."""


@dataclass
class _NamingTaskB(_NamingTask):
    """The class named next."""


@dataclass
class _NamingStructs:
    """A base-typed field whose subclasses type ``inner`` apart, a union of structs, a restated tag."""

    item: _NamingBase = dataclasses_field(default_factory=_NamingBase)
    o: _NamingOpts | _NamingOther = dataclasses_field(default_factory=_NamingOpts)
    task: _NamingTask = dataclasses_field(default_factory=_NamingTask)


_JOINER = f"{__name__}._NamingJoiner"


class TestANodeTypesItsKeysByTheClassItNamesContract:
    """A key below a node naming a class is typed by that class, in every channel and front-end.

    The declared types alone would type such a path wrongly: one ``str`` segment below a Callable
    (BUG-233), one token below a class's list argument (BUG-236), every segment after a tag
    (BUG-110), and every subclass's fields folded below a base-typed field (BUG-113).
    """

    def test_a_nested_spec_below_a_constructor_argument(self, loader: ConfargLoader) -> None:
        """``inner`` is ``Wrap``'s Callable argument, so it opens a spec of its own (BUG-233)."""
        argv = ["--w.class", f"{__name__}._NamingWrap", "--w.inner.class", f"{__name__}._NamingMul"]
        cfg = loader.load(_NamingCfg, argv=[*argv, "--w.inner.factor", "4"], env={})
        assert cfg.w is not None
        assert cfg.w(1) == 4

    def test_below_an_unnamed_callable_a_key_is_open_at_any_depth(self, loader: ConfargLoader) -> None:
        """Before any opener, a path below a Callable is untyped at any depth, as before PR-11."""
        argv = ["--w.inner.factor", "4", "--w.class", f"{__name__}._NamingWrap"]
        cfg = loader.load(_NamingCfg, argv=[*argv, "--w.inner.class", f"{__name__}._NamingMul"], env={})
        assert cfg.w is not None
        assert cfg.w(1) == 4

    def test_a_list_argument_takes_a_run(self, space_sep_loader: ConfargLoader) -> None:
        """The class declares ``parts: list[str]``, so the flag takes the run (BUG-236)."""
        cfg = space_sep_loader.load(_NamingCfg, argv=["--f.class", _JOINER, "--f.parts", "a", "b"], env={})
        assert cfg.f() == "a-b"

    def test_a_list_argument_takes_repeated_flags(self, repeated_loader: ConfargLoader) -> None:
        """The clicklike spelling of the same list."""
        argv = ["--f.class", _JOINER, "--f.parts", "a", "--f.parts", "b"]
        assert repeated_loader.load(_NamingCfg, argv=argv, env={}).f() == "a-b"

    def test_a_list_argument_takes_an_index(self, loader: ConfargLoader) -> None:
        """``--f.parts.0`` indexes the list the class declares."""
        argv = ["--f.class", _JOINER, "--f.parts.0", "a", "--f.parts.1", "b"]
        assert loader.load(_NamingCfg, argv=argv, env={}).f() == "a-b"

    def test_a_bind_target_types_its_arguments(self, space_sep_loader: ConfargLoader) -> None:
        """``args`` holds the target's parameters, typed as it declares them."""
        argv = ["--f.bind", f"{__name__}._naming_join", "--f.args.parts", "a", "b"]
        assert space_sep_loader.load(_NamingCfg, argv=argv, env={}).f() == "a-b"

    def test_a_typed_call_types_its_arguments(self, space_sep_loader: ConfargLoader) -> None:
        """A ``call:`` filling an ``int`` reads its target's parameters too."""
        argv = ["--n.call", f"{__name__}._naming_count", "--n.args.parts", "a", "b", "c"]
        assert space_sep_loader.load(_NamingCfg, argv=argv, env={}).n == 3

    def test_an_any_node_types_by_the_class_it_names(self, space_sep_loader: ConfargLoader) -> None:
        """An ``Any`` reads every opener, so its keys are the named class's too."""
        argv = ["--x.class", _JOINER, "--x.parts", "a", "b"]
        assert space_sep_loader.load(_NamingCfg, argv=argv, env={}).x() == "a-b"

    @pytest.mark.parametrize("field", ["x", "f"], ids=["below-an-any", "below-a-class-opener"])
    def test_a_namedtuple_field_takes_its_positions(self, loader: ConfargLoader, field: str) -> None:
        """The named class declares ``pt: Point``, so the flag takes one token per position."""
        argv = [f"--{field}.class", _SHAPES, f"--{field}.pt", "1", "2"]
        assert loader.merge(_NamingCfg, argv=argv, env={}) == {field: {"class": _SHAPES, "pt": [1, 2]}}
        assert getattr(loader.load(_NamingCfg, argv=argv, env={}), field)() == (_NamingPoint(1, 2), None)

    @pytest.mark.parametrize("field", ["x", "f"], ids=["below-an-any", "below-a-class-opener"])
    def test_an_optional_tuple_field_takes_a_run(self, space_sep_loader: ConfargLoader, field: str) -> None:
        """The named class declares ``opt: tuple[int, int] | None``, a union taking a run."""
        argv = [f"--{field}.class", _SHAPES, f"--{field}.opt", "1", "2"]
        cfg = space_sep_loader.load(_NamingCfg, argv=argv, env={})
        assert getattr(cfg, field)() == (_NamingPoint(0, 0), (1, 2))

    def test_a_bind_target_namedtuple_argument_takes_its_positions(self, loader: ConfargLoader) -> None:
        """``--f.args.pt`` is typed by the target's ``pt: Point`` parameter."""
        argv = ["--f.bind", f"{__name__}._naming_point", "--f.args.pt", "1", "2"]
        assert loader.load(_NamingCfg, argv=argv, env={}).f() == _NamingPoint(1, 2)

    def test_the_environment_decodes_a_list_argument(self, loader: ConfargLoader) -> None:
        """``APP_F__PARTS`` is a ``list[str]`` of the class, so its JSON array decodes."""
        env = {"APP_F__CLASS": _JOINER, "APP_F__PARTS": '["a","b"]'}
        assert loader.load(_NamingCfg, argv=[], env=env, env_prefix="APP_").f() == "a-b"

    def test_the_environment_types_a_variable_whatever_its_order(self, loader: ConfargLoader) -> None:
        """``APP_F__ARGS`` sorts before ``APP_F__BIND``: the environment has no order, so its opener types it."""
        env = {"APP_F__BIND": f"{__name__}._naming_join", "APP_F__ARGS__PARTS": '["a","b"]'}
        assert loader.load(_NamingCfg, argv=[], env=env, env_prefix="APP_").f() == "a-b"

    def test_a_lower_layer_names_the_class(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """A file, the environment and a ``--config`` file each name the class a flag's keys are typed by."""
        spec = tmp_yaml(f"f: {{class: {_JOINER}}}\n")
        argv = ["--f.parts", "a", "b"]
        assert space_sep_loader.load(_NamingCfg, argv=argv, env={}, files=[spec]).f() == "a-b"
        env = {"APP_F__CLASS": _JOINER}
        assert space_sep_loader.load(_NamingCfg, argv=argv, env=env, env_prefix="APP_").f() == "a-b"
        assert space_sep_loader.load(_NamingCfg, argv=["--config", str(spec), *argv], env={}).f() == "a-b"

    def test_a_lower_layer_names_the_class_of_a_variable(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The environment's keys are typed by a file's class too."""
        spec = tmp_yaml(f"f: {{class: {_JOINER}}}\n")
        env = {"APP_F__PARTS": '["a","b"]'}
        assert loader.load(_NamingCfg, argv=[], env=env, env_prefix="APP_", files=[spec]).f() == "a-b"

    def test_an_opener_after_its_keys_types_none_of_them(self, space_sep_loader: ConfargLoader) -> None:
        """On argv the opener comes first: a run written before it is one untyped token."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            space_sep_loader.load(_NamingCfg, argv=["--f.parts", "a", "b", "--f.class", _JOINER], env={})

    def test_an_argv_opener_after_a_key_hides_a_lower_layers_class(
        self,
        space_sep_loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """Argv names the node, so the file's class does not build the key and does not type it."""
        spec = tmp_yaml(f"f: {{class: {_JOINER}}}\n")
        argv = ["--f.parts", "a", "b", "--f.class", f"{__name__}._NamingSingle"]
        with pytest.raises((UnknownArgumentError, SystemExit)):
            space_sep_loader.load(_NamingCfg, argv=argv, env={}, files=[spec])

    def test_an_argv_opener_before_a_key_types_it_over_a_lower_layers_class(
        self,
        loader: ConfargLoader,
        tmp_yaml,
    ) -> None:
        """Argv's own class types the key it builds, whatever the file named."""
        spec = tmp_yaml(f"f: {{class: {_JOINER}}}\n")
        argv = ["--f.class", f"{__name__}._NamingSingle", "--f.parts", "a"]
        assert loader.load(_NamingCfg, argv=argv, env={}, files=[spec]).f() == "a"

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--f.class", _JOINER, "--f.prts", "a"], id="class-field"),
            pytest.param(["--f.bind", f"{__name__}._naming_join", "--f.args.prts", "a"], id="bind-argument"),
            pytest.param(["--x.class", _JOINER, "--x.prts", "a"], id="any-field"),
        ],
    )
    def test_a_key_the_named_class_does_not_declare_is_refused(self, loader: ConfargLoader, argv: list[str]) -> None:
        """The class's signature is its key set, as a struct's fields are: a typo is refused at parse."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_NamingCfg, argv=argv, env={})

    def test_a_restated_opener_types_each_key_by_the_opener_in_force(self, space_sep_loader: ConfargLoader) -> None:
        """Each occurrence is typed by the opener written before it; the restart then drops the first."""
        argv = ["--f.class", _JOINER, "--f.parts", "a", "b", "--f.class", f"{__name__}._NamingSingle"]
        assert space_sep_loader.load(_NamingCfg, argv=[*argv, "--f.parts", "c"], env={}).f() == "c"

    def test_a_restated_tag_drops_the_tokens_of_the_first_class(self, space_sep_loader: ConfargLoader) -> None:
        """The restart drops the run written for the first class, as two layers would (BUG-238)."""
        argv = ["--task.class", f"{__name__}._NamingTaskA", "--task.tags", "a", "b"]
        argv += ["--task.class", f"{__name__}._NamingTaskB", "--task.tags", "c"]
        assert space_sep_loader.load(_NamingStructs, argv=argv, env={}).task == _NamingTaskB(tags=["c"])

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--leaf.class.junk", "X"], id="tag"),
            pytest.param(["--x.class.junk", "X"], id="any-opener"),
            pytest.param(["--f.classfn.junk", "X"], id="callable-opener"),
        ],
    )
    def test_nothing_lies_below_a_class_path(self, loader: ConfargLoader, argv: list[str]) -> None:
        """A tag's or an object opener's value is a dotted-path leaf (BUG-110)."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_NamingCfg, argv=argv, env={})

    def test_a_tag_types_the_subclass_it_names(self, loader: ConfargLoader) -> None:
        """``S1`` and ``S2`` type ``inner`` apart; the tag says which one builds it (BUG-113)."""
        argv = ["--item.class", f"{__name__}._NamingS1", "--item.inner.a", "1"]
        assert loader.load(_NamingStructs, argv=argv, env={}).item == _NamingS1(inner=_NamingA(a=1))

    def test_a_tag_types_the_variant_it_names(self, space_sep_loader: ConfargLoader) -> None:
        """``Opts.tags`` is a list where ``Other.tags`` is a string; the tag picks the list."""
        argv = ["--o.class", f"{__name__}._NamingOpts", "--o.tags", "x", "y"]
        assert space_sep_loader.load(_NamingStructs, argv=argv, env={}).o == _NamingOpts(tags=["x", "y"])

    def test_a_tag_refuses_a_field_only_another_subclass_declares(self, loader: ConfargLoader) -> None:
        """Below ``S1``, ``inner.b`` is ``S2``'s field: refused, as a typo below a struct is."""
        argv = ["--item.class", f"{__name__}._NamingS1", "--item.inner.b", "1"]
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_NamingStructs, argv=argv, env={})


@dataclass
class _MembersDerived:
    n: int = 1
    derived: int = dataclasses_field(init=False, default=0)

    def __post_init__(self) -> None:
        self.derived = self.n * 10


@dataclass
class _MembersSeeded:
    n: int = 1
    seed: InitVar[int] = 0

    def __post_init__(self, seed: int) -> None:
        self.n += seed


@dataclass(init=False)
class _MembersHandInit:
    a: int
    b: int = 2

    def __init__(self, total: int) -> None:
        self.a = total - 2
        self.b = 2


class _MembersFast:
    def __init__(self) -> None:
        self.fast = True


class _MembersSlow:
    """No ``__init__`` of its own."""


@dataclass
class _MembersCfg:
    derived: _MembersDerived = dataclasses_field(default_factory=_MembersDerived)
    seeded: _MembersSeeded = dataclasses_field(default_factory=_MembersSeeded)
    hand: _MembersHandInit = dataclasses_field(default_factory=lambda: _MembersHandInit(4))
    mode: _MembersFast | _MembersSlow = dataclasses_field(default_factory=_MembersFast)


class TestAStructsMembersAreItsConstructorsParametersContract:
    """Every channel sets a struct through the parameters its constructor takes (FEAT-14, BUG-153)."""

    def test_an_init_var_is_set(self, loader: ConfargLoader) -> None:
        """``--seeded.seed`` reaches the ``InitVar``, typed by the type it wraps."""
        assert loader.load(_MembersCfg, argv=["--seeded.seed", "5"], env={}).seeded.n == 6

    def test_an_init_false_field_is_refused(self, loader: ConfargLoader) -> None:
        """``--derived.derived`` names no parameter, so it is no flag."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_MembersCfg, argv=["--derived.derived", "5"], env={})

    def test_an_init_false_field_is_computed(self, loader: ConfargLoader) -> None:
        """The computed field is never passed, so the struct builds."""
        assert loader.load(_MembersCfg, argv=["--derived.n", "3"], env={}).derived.derived == 30

    def test_a_handwritten_init_parameter_is_set(self, loader: ConfargLoader) -> None:
        """``--hand.total`` reaches the handwritten ``__init__``; its fields are no flags."""
        hand = loader.load(_MembersCfg, argv=["--hand.total", "7"], env={}).hand
        assert (hand.a, hand.b) == (5, 2)
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.merge(_MembersCfg, argv=["--hand.a", "1"], env={})

    @pytest.mark.parametrize("variant", [_MembersFast, _MembersSlow])
    def test_a_class_taking_nothing_is_selected_by_its_tag(self, loader: ConfargLoader, variant: type) -> None:
        """A variant whose constructor takes nothing is a struct with no fields, selected by its tag."""
        argv = ["--mode.class", f"{__name__}.{variant.__name__}"]
        assert type(loader.load(_MembersCfg, argv=argv, env={}).mode) is variant

    def test_object_init_offers_no_kwargs_flag(self, loader: ConfargLoader) -> None:
        """``object.__init__``'s ``**kwargs`` is no member of a class inheriting it."""
        argv = ["--mode.class", f"{__name__}._MembersSlow", "--mode.kwargs.x", "1"]
        with pytest.raises((UnknownArgumentError, SystemExit, TypeCoercionError)):
            loader.load(_MembersCfg, argv=argv, env={})

    def test_the_env_and_file_channels_set_an_init_var(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """The env and file spellings of the ``InitVar`` reach it as the flag does."""
        env = loader.load(_MembersCfg, argv=[], env={"APP_SEEDED__SEED": "5"}, env_prefix="APP_")
        path = tmp_path / "c.yaml"
        path.write_text("seeded: {seed: 5}\nhand: {total: 7}\n")
        from_file = loader.load(_MembersCfg, argv=[], env={}, files=[path])
        assert (env.seeded.n, from_file.seeded.n, from_file.hand.a) == (6, 6, 5)


class _MembersPlain:
    """A plain class: its parameters carry the only annotations it has."""

    def __init__(self, items: list[str] | None = None, x: int = 1) -> None:
        self.items = items or []
        self.x = x


@dataclass
class _MembersPlainCfg:
    p: _MembersPlain = dataclasses_field(default_factory=_MembersPlain)


class TestAFlagIsTypedByTheMemberItSets:
    """Registration types a flag by the member's own annotation, as the CLI walk does."""

    def test_a_plain_class_list_parameter_takes_its_tokens(self, space_sep_loader: ConfargLoader) -> None:
        """``--p.items a b`` fills the list on every space-separated front-end, as on vanilla."""
        argv = ["--p.items", "a", "b"]
        assert space_sep_loader.load(_MembersPlainCfg, argv=argv, env={}).p.items == ["a", "b"]

    @pytest.mark.parametrize(
        ("target", "flag"),
        [
            pytest.param(_MembersPlainCfg, "p.x", id="plain-class-parameter"),
            pytest.param(_MembersCfg, "seeded.seed", id="init-var"),
            pytest.param(_MembersCfg, "hand.total", id="handwritten-init-parameter"),
        ],
    )
    def test_the_flag_is_described_by_the_members_type(self, target: type, flag: str) -> None:
        """The flag's metavar names the member's type, not ``ANY`` nor the ``InitVar`` wrapper."""
        specs = {s.name: s for s in build_static_flags(target)}
        assert specs[flag].metavar == "INT"


@dataclass
class _ForbiddenLiteral:
    x: Literal[1.0, 2.5] = 2.5  # ty: ignore[invalid-type-form]  # PEP 586 forbids a float member, which is the point


@dataclass
class _ForbiddenLiteralBranch:
    x: Literal[1.0] | str = ""  # ty: ignore[invalid-type-form]  # PEP 586 forbids a float member, which is the point


@dataclass
class _BytesLiteralMember:
    x: Literal[b"ab", "cd"] = "cd"


@dataclass
class _UnsupportedBranch:
    x: bytes | int = 0


class TestALiteralMemberIsWhatPep586AllowsContract:
    """A member PEP 586 forbids makes the annotation invalid; a bytes member is one confarg reads nowhere."""

    @pytest.mark.parametrize("token", ["1", "1.0", "2.5"])
    def test_a_forbidden_member_refuses_every_value(self, loader: ConfargLoader, token: str) -> None:
        """``--x 1`` builds no float member: confarg names the forbidden one, on every front-end."""
        with pytest.raises(TypeCoercionError, match=re.escape("member 1.0 is of type float")):
            loader.load(_ForbiddenLiteral, argv=["--x", token], env={})

    def test_an_untouched_forbidden_literal_keeps_its_default(self, loader: ConfargLoader) -> None:
        """The refusal is lazy, as an unsupported leaf's: no value reaches the field, so its default stands."""
        assert loader.load(_ForbiddenLiteral, argv=[], env={}).x == 2.5

    @pytest.mark.parametrize("token", ["1", "a"])
    def test_a_forbidden_member_refuses_its_union(self, loader: ConfargLoader, token: str) -> None:
        """The other branch never takes the value instead: the annotation is invalid, not a branch to skip."""
        with pytest.raises(TypeCoercionError, match=re.escape("member 1.0 is of type float")):
            loader.load(_ForbiddenLiteralBranch, argv=["--x", token], env={})

    def test_a_bytes_member_is_skipped(self, loader: ConfargLoader) -> None:
        """The members confarg reads still build, as a ``bytes | int`` field still reads an int."""
        assert loader.load(_BytesLiteralMember, argv=["--x", "cd"], env={}).x == "cd"

    def test_a_skipped_unsupported_branch_is_named(self, loader: ConfargLoader) -> None:
        """A value no branch takes is refused naming the branch confarg reads nothing as."""
        with pytest.raises(TypeCoercionError, match=re.escape("\n  bytes: no leaf type confarg reads")):
            loader.load(_UnsupportedBranch, argv=["--x", "ab"], env={})

    def test_an_unsupported_branch_lets_the_others_read(self, loader: ConfargLoader) -> None:
        """``bytes | int`` reads an int, its bytes branch left to code that builds the object."""
        assert loader.load(_UnsupportedBranch, argv=["--x", "1"], env={}).x == 1

    def test_registration_offers_the_members_confarg_reads(self) -> None:
        """A bytes member is no choice, and a forbidden Literal offers none: confarg refuses its value itself."""
        specs = {s.name: s for s in build_static_flags(_BytesLiteralMember)}
        assert specs["x"].choices == ["cd"]
        specs = {s.name: s for s in build_static_flags(_ForbiddenLiteral)}
        assert specs["x"].choices is None


_UserId = NewType("_UserId", int)
_Tags = NewType("_Tags", list[str])


@dataclass
class _NewTypeLeaf:
    x: int = 0


_NewTypeInner = NewType("_NewTypeInner", _NewTypeLeaf)


@dataclass
class _WithNewTypes:
    u: _UserId = _UserId(0)
    t: _Tags = dataclasses_field(default_factory=lambda: _Tags([]))
    inner: _NewTypeInner = dataclasses_field(default_factory=lambda: _NewTypeInner(_NewTypeLeaf()))


class TestANewTypeIsItsSupertypeContract:
    """A ``NewType`` field reads, merges and registers as its supertype, on every front-end."""

    def test_a_scalar_reads_as_its_supertype(self, loader: ConfargLoader) -> None:
        """``--u 7`` builds the int a ``UserId`` is, coerced at merge time as an int token is."""
        assert loader.load(_WithNewTypes, argv=["--u", "7"], env={}).u == 7
        assert loader.merge(_WithNewTypes, argv=["--u", "7"], env={}) == {"u": 7}

    def test_a_collection_takes_its_tokens(self, space_sep_loader: ConfargLoader) -> None:
        """``--t a b`` fills the list a ``Tags`` is: the field is no leaf."""
        assert space_sep_loader.load(_WithNewTypes, argv=["--t", "a", "b"], env={}).t == ["a", "b"]

    def test_a_struct_registers_its_members(self, loader: ConfargLoader) -> None:
        """``--inner.x`` sets the member of the dataclass the ``NewType`` names."""
        assert loader.load(_WithNewTypes, argv=["--inner.x", "5"], env={}).inner == _NewTypeLeaf(x=5)


class _ScoresDict(dict[str, int]):
    pass


class _TagList(list[str]):
    pass


class _PortInt(int):
    def __new__(cls, value: int) -> _PortInt:
        if not 0 < value < 65536:  # the TCP port range
            msg = f"port out of range: {value}"
            raise ValueError(msg)
        return super().__new__(cls, value)


class _PairTuple(tuple[int, int]):
    __slots__ = ()


_PORT = _PortInt(80)
_PAIR = _PairTuple((0, 0))


@dataclass
class _WithBuiltinSubclasses:
    od: collections.OrderedDict[str, int] = dataclasses_field(default_factory=collections.OrderedDict)
    counts: collections.Counter[str] = dataclasses_field(default_factory=collections.Counter)
    scores: _ScoresDict = dataclasses_field(default_factory=_ScoresDict)
    tags: _TagList = dataclasses_field(default_factory=_TagList)
    port: _PortInt = _PORT
    pair: _PairTuple = _PAIR
    seq: collections.abc.Sequence[int] = dataclasses_field(default_factory=list)
    bare_seq: collections.abc.Sequence = ()
    bare_map: collections.abc.Mapping = dataclasses_field(default_factory=dict)


class TestABuiltinSubclassIsThatBuiltinContract:
    """A subclass of a builtin reads as the builtin on every front-end, and is built as the subclass."""

    def test_a_dict_subclass_takes_key_flags(self, loader: ConfargLoader) -> None:
        """``--od.a 1`` sets a key, typed by the subclass's parameters."""
        cfg = loader.load(_WithBuiltinSubclasses, argv=["--od.a", "1", "--scores.b", "2"], env={})
        assert cfg.od == collections.OrderedDict(a=1)
        assert type(cfg.od) is collections.OrderedDict
        assert cfg.scores == {"b": 2}
        assert type(cfg.scores) is _ScoresDict

    def test_a_counter_counts_in_ints(self, loader: ConfargLoader) -> None:
        """A Counter's values are its counts, ints, as typeshed declares them."""
        cfg = loader.load(_WithBuiltinSubclasses, argv=["--counts.a", "3"], env={})
        assert cfg.counts == collections.Counter(a=3)
        assert type(cfg.counts) is collections.Counter

    def test_a_list_subclass_takes_its_tokens(self, space_sep_loader: ConfargLoader) -> None:
        """``--tags a b`` fills the list subclass."""
        cfg = space_sep_loader.load(_WithBuiltinSubclasses, argv=["--tags", "a", "b"], env={})
        assert cfg.tags == ["a", "b"]
        assert type(cfg.tags) is _TagList

    def test_a_scalar_subclass_reads_as_its_builtin(self, loader: ConfargLoader) -> None:
        """``--port 8080`` builds the int subclass, which the merged dict holds as the plain int."""
        assert loader.load(_WithBuiltinSubclasses, argv=["--port", "8080"], env={}).port == _PortInt(8080)
        assert type(loader.load(_WithBuiltinSubclasses, argv=["--port", "8080"], env={}).port) is _PortInt
        assert type(loader.merge(_WithBuiltinSubclasses, argv=["--port", "8080"], env={})["port"]) is int

    def test_the_subclass_refusal_is_a_coercion_error(self, loader: ConfargLoader) -> None:
        """The subclass's own validation runs, its refusal naming the class and the field."""
        with pytest.raises(TypeCoercionError, match=re.escape("to _PortInt at 'port': port out of range: 70000")):
            loader.load(_WithBuiltinSubclasses, argv=["--port", "70000"], env={})

    def test_a_fixed_tuple_subclass_takes_its_arity(self, loader: ConfargLoader) -> None:
        """A ``tuple[int, int]`` subclass is a fixed-length sequence of two."""
        cfg = loader.load(_WithBuiltinSubclasses, argv=["--pair.0", "1", "--pair.1", "2"], env={})
        assert cfg.pair == (1, 2)
        assert type(cfg.pair) is _PairTuple

    def test_a_bare_abstract_collection_reads_as_its_concrete_one(self, space_sep_loader: ConfargLoader) -> None:
        """A bare ``collections.abc.Sequence`` is a list, as ``typing.Sequence`` is, where it read as a struct."""
        cfg = space_sep_loader.load(_WithBuiltinSubclasses, argv=["--bare_seq", "a", "b", "--bare_map.k", "v"], env={})
        assert cfg.bare_seq == ["a", "b"]
        assert cfg.bare_map == {"k": "v"}


@dataclass
class _PendingItem:
    """An appended element describing itself."""

    name: str = ""
    label: str = ""


@dataclass
class _PendingDb:
    """A struct an expression stands for as a whole."""

    host: str = "h0"
    port: int = 0


@dataclass
class _PendingOps:
    """Lists a pending op stands at, and a field set to an expression a flag then patches."""

    names: list[str] = dataclasses_field(default_factory=list)
    items: list[_PendingItem] = dataclasses_field(default_factory=list)
    proto: _PendingDb = dataclasses_field(default_factory=_PendingDb)
    db: _PendingDb = dataclasses_field(default_factory=_PendingDb)
    first: str = ""
    count: int = 0
    name: str = "top"


class TestPendingListOpContract:
    """A list op and a patch the merge leaves pending read as the value they make, on every front-end."""

    def test_an_appended_item_is_read_by_index(self, loader: ConfargLoader) -> None:
        """``${names[0]}`` reads the appended item, not a key ``0`` of the op dict (BUG-220)."""
        result = loader.load(_PendingOps, argv=["--names+", "a", "--first", "${names[0]}"], env={})
        assert result.first == "a"

    def test_a_flag_patches_the_value_an_expression_stands_for(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A flag patches the section ``db: '${proto}'`` stands for, keeping its other fields."""
        cfg = tmp_yaml("proto: {host: ph, port: 5}\ndb: '${proto}'\n")
        assert loader.load(_PendingOps, argv=["--config", str(cfg), "--db.host", "x"], env={}).db == _PendingDb("x", 5)

    def test_an_appended_fragment_reads_its_own_key(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A bare reference in an appended fragment reads the fragment's ``name``, not the root's."""
        frag = tmp_yaml("name: one\nlabel: '${name}'\n", "frag.yaml")
        result = loader.load(_PendingOps, argv=["--config.items+", str(frag)], env={})
        assert result.items == [_PendingItem("one", "one")]


# ---------------------------------------------------------------------------
# A configuration nests at most 64 levels, on every front-end (BUG-248)
# ---------------------------------------------------------------------------


@dataclass
class _Deep:
    """A field below which any depth can be spelled."""

    d: Any = None


@dataclass
class _UnionChainA:
    """A variant of a recursive union that no node holding ``child`` alone builds: ``a`` is required."""

    a: int
    child: _UnionChainA | _UnionChainB | None = None


@dataclass
class _UnionChainB:
    """The variant every level of the chain builds, the walk forking at its union all the same."""

    child: _UnionChainA | _UnionChainB | None = None
    x: int = 0


def _union_ladder(n: int) -> Any:
    """Return a root over *n* levels of ``X_k | Y_k | None``, each variant holding the next level's union.

    No class repeats on a path, so the registration walk enters every level. The classes belong
    to a module no source backs: before Python 3.13, looking for a field docstring in this
    module's source parses all of it once per class, half a second each.
    """
    below: Any = None
    for k in reversed(range(n)):
        fields: list[Any] = [("v", int, dataclasses_field(default=0))]
        if below is not None:
            fields.insert(0, ("n", below | None, dataclasses_field(default=None)))
        extra = ("w", int, dataclasses_field(default=0))
        x = dataclasses.make_dataclass(f"_LadderX{k}", fields, module="_ladder")
        y = dataclasses.make_dataclass(f"_LadderY{k}", [*fields, extra], module="_ladder")
        below = x | y
    root_fields = [("n", below | None, dataclasses_field(default=None))]
    return dataclasses.make_dataclass("_LadderRoot", root_fields, module="_ladder")


def _registration_work(register: Callable[[], object]) -> int:
    """Count the fields *register* registers flags for."""
    real = build_mod._specs_for_field
    count = 0

    def counting(*args: Any, **kwargs: Any) -> Any:
        nonlocal count
        count += 1
        return real(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(build_mod, "_specs_for_field", counting)
        register()
    return count


def _chain(n: int, leaf: Any = 1) -> Any:
    """Return *leaf* held *n* levels down a chain of ``{"a": ...}``."""
    value = leaf
    for _ in range(n):
        value = {"a": value}
    return value


class TestDepthContract:
    """A flag's path, its JSON value and a mount count from the configuration root, on every front-end."""

    @pytest.mark.parametrize("n", [63, 64], ids=["at-the-bound", "past-the-bound"])
    def test_a_json_value_counts_from_the_flags_path(self, loader: ConfargLoader, n: int) -> None:
        """``--d.json`` lands its value at ``d``, one level down; past 64 it is refused naming the flag."""
        argv = ["--d.json", json.dumps(_chain(n))]
        if n == 63:
            assert loader.load(_Deep, argv=argv, env={}).d == _chain(63)
        else:
            with pytest.raises(ConfargError, match="deeper than 64 levels") as info:
                loader.load(_Deep, argv=argv, env={})
            assert "--d.json" in str(info.value)

    @pytest.mark.parametrize("n", [63, 64], ids=["at-the-bound", "past-the-bound"])
    def test_a_flags_path_is_counted(self, loader: ConfargLoader, n: int) -> None:
        """A path of 64 segments writes at 64, one of 65 at 65."""
        argv = ["--d" + ".a" * n, "1"]
        if n == 63:
            assert loader.load(_Deep, argv=argv, env={}).d == _chain(63, "1")
        else:
            with pytest.raises(ConfargError, match="deeper than 64 levels"):
                loader.load(_Deep, argv=argv, env={})

    @pytest.mark.parametrize("channel", ["flag", "variable"])
    def test_a_path_through_a_union_at_every_level_loads(self, loader: ConfargLoader, channel: str) -> None:
        """A path of 64 segments, each below ``A | B | None``, is walked level by level (BUG-260).

        Keeping every branch of each union's fork would make 2^63 of them here.
        """
        path = ["child"] * 63 + ["x"]
        if channel == "flag":
            cfg = loader.load(_UnionChainB, argv=["--" + ".".join(path), "1"], env={})
        else:
            env = {"APP_" + "__".join(p.upper() for p in path): "1"}
            cfg = loader.load(_UnionChainB, argv=[], env=env, env_prefix="APP_")
        node: Any = cfg
        for _ in range(63):
            node = node.child
        assert node == _UnionChainB(x=1)

    def test_a_ladder_of_unions_registers_each_level_once(self, loader: ConfargLoader) -> None:
        """Both variants of a union hold the next one: its flags are registered once, not once per variant (BUG-260).

        Walking each variant's subtree under the same prefix would make 2^40 of them here.
        """
        assert loader.merge(_union_ladder(40), argv=["--n.v", "1"], env={}) == {"n": {"v": 1}}

    def test_doubling_a_ladder_at_most_quadruples_the_registration(self) -> None:
        """The same promise, counted: it fails in seconds where the test above would hang."""

        def ladder(n: int) -> int:
            return _registration_work(lambda: build_static_flags(_union_ladder(n)))

        assert ladder(12) <= 4 * ladder(6)

    def test_doubling_a_typed_chain_at_most_quadruples_the_registration(self) -> None:
        """The walk lifting its stop along a typed flag enters the chain's union once per level, not per variant."""

        def chain(n: int) -> int:
            argv = ["--" + ".".join(["child"] * n + ["x"]), "1"]
            return _registration_work(lambda: build_mod.build_dynamic_flags(_UnionChainB, argv))

        assert chain(12) <= 4 * chain(6)

    def test_a_very_long_flag_is_refused_before_it_is_typed(self, loader: ConfargLoader) -> None:
        """The type walk recurses once per segment, so the path is refused before it, not with a raw RecursionError."""
        with pytest.raises(ConfargError, match="deeper than 64 levels"):
            loader.load(_Deep, argv=["--d" + ".a" * 600, "1"], env={})

    def test_a_very_long_mount_point_is_refused_before_it_is_typed(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The mount check walks each prefix of the subpath, so the subpath is refused before it."""
        frag = tmp_yaml("a: 1\n", "frag.yaml")
        with pytest.raises(ConfargError, match="deeper than 64 levels"):
            loader.load(_Deep, argv=["--config.d" + ".m" * 600, str(frag)], env={})

    def test_a_mounted_fragment_counts_from_the_root(self, loader: ConfargLoader, tmp_yaml) -> None:
        """32 segments of mount path and 33 levels of fragment put the leaf at 65."""
        frag = tmp_yaml(json.dumps(_chain(33)), "frag.yaml")
        with pytest.raises(ConfargError, match="deeper than 64 levels") as info:
            loader.load(_Deep, argv=["--config.d" + ".m" * 31, str(frag)], env={})
        assert "frag.yaml" in str(info.value)


# ---------------------------------------------------------------------------
# A configuration copies at most 100 000 positions, on every front-end (BUG-259)
# ---------------------------------------------------------------------------


@pytest.fixture
def _bound_100(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lower the copy bound to 100 positions, so a test reaches it without building 100 000."""
    monkeypatch.setattr(_depth, "MAX_COPIED", 100)


@pytest.mark.usefixtures("_bound_100")
class TestCopiesContract:
    """Every front-end opens one copy budget per configuration, its merge and its build sharing it."""

    def test_a_location_read_again_through_argv_copies(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Two reads of a 61-position file copy 61; three copy 122, past the bound."""
        a = tmp_path / "a.json"
        a.write_text(json.dumps({f"k{j}": j for j in range(61)}))
        twice = ["--config.d.x", str(a), "--config.d.y", str(a)]
        assert len(loader.load(_Deep, argv=twice, env={}).d["y"]) == 61
        with pytest.raises(InvalidConfigFileError, match=r"a\.json again: it copies more than 100 positions"):
            loader.load(_Deep, argv=[*twice, "--config.d.z", str(a)], env={})

    def test_the_merge_and_the_build_share_one_budget(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file's 90 alias copies and two reads of ten positions argv writes are 110 in one configuration."""
        path = tmp_yaml("d:\n  l0: &l0 [x, x, x, x, x, x, x, x, x, x]\n  refs: [" + ", ".join(["*l0"] * 9) + "]\n")
        argv = ["--d.r", "${d.l0}", "--d.s", "${d.l0}"]
        with pytest.raises(UnsafeExpressionError, match=r"\(110 copied\)"):  # 90 by aliases, 20 by the two reads
            loader.load(_Deep, argv=argv, env={}, files=[path])

    def test_registration_reads_with_a_budget_of_its_own(self, populating_loader: ConfargLoader, tmp_yaml) -> None:
        """``populate_*`` reads ``files=`` before the merge reads it again: 60 alias copies each, not 120."""
        path = tmp_yaml("d:\n  l0: &l0 [x, x, x, x, x, x, x, x, x, x]\n  refs: [" + ", ".join(["*l0"] * 6) + "]\n")
        assert len(populating_loader.load(_Deep, argv=[], env={}, files=[path]).d["refs"]) == 6


class TestGenericStructContract:
    """A parameterized generic class is a struct, its type parameters bound, on every front-end (FEAT-13)."""

    def test_a_parameter_reads_as_the_argument_the_field_binds(self, loader: ConfargLoader) -> None:
        """``b: Box[int]`` types ``--b.item`` as an int, and refuses a word."""
        assert loader.load(_g.Holder, argv=["--b.item", "3"], env={}).b == _g.Box(item=3)
        with pytest.raises((TypeCoercionError, SystemExit)):
            loader.load(_g.Holder, argv=["--b.item", "x"], env={})

    def test_a_bare_generic_reads_its_parameter_as_any(self, loader: ConfargLoader) -> None:
        """``Box`` with no argument reads ``T`` as a type checker does: ``Any``, the word kept as written."""
        result = loader.load(_g.Holder, argv=["--b.item", "3", "--bare.item", "x"], env={})
        assert result.bare == _g.Box(item="x")

    def test_a_subclass_binds_its_base(self, loader: ConfargLoader) -> None:
        """``class IntCell(Cell[int])`` reads the ``item: T`` it inherits as an int."""
        result = loader.load(_g.Holder, argv=["--b.item", "3", "--ic.item", "5"], env={})
        assert result.ic == _g.IntCell(item=5)

    def test_parameters_reach_nested_and_container_members(self, loader: ConfargLoader) -> None:
        """``Box[Box[int]]`` and ``Pair[str, int]``'s ``dict[K, V]`` are typed through the binding."""
        argv = ["--b.item", "3", "--nested.item.item", "4", "--pair.key", "k", "--pair.lookup.a", "5"]
        result = loader.load(_g.Holder, argv=argv, env={})
        assert result.nested == _g.Box(item=_g.Box(item=4))
        assert result.pair == _g.Pair(key="k", lookup={"a": 5})

    def test_a_tag_binds_the_class_it_names_through_its_bases(self, loader: ConfargLoader) -> None:
        """Under ``Tagged[int]``, a tag naming ``Labeled`` builds ``Labeled[int]``: its ``item`` is an int."""
        tag = ["--b.item", "3", "--tagged.class", f"{_g.__name__}.Labeled"]
        result = loader.load(_g.Holder, argv=[*tag, "--tagged.item", "4", "--tagged.label", "hi"], env={})
        assert result.tagged == _g.Labeled(item=4, label="hi")
        with pytest.raises((TypeCoercionError, SystemExit)):
            loader.load(_g.Holder, argv=[*tag, "--tagged.item", "x"], env={})

    def test_the_environment_types_a_parameter_alike(self, loader: ConfargLoader) -> None:
        """A variable below a generic field is coerced as its flag is."""
        result = loader.load(_g.Holder, argv=[], env={"APP_B__ITEM": "3", "APP_IC__ITEM": "5"}, env_prefix="APP_")
        assert (result.b, result.ic) == (_g.Box(item=3), _g.IntCell(item=5))

    def test_a_generic_root(self, loader: ConfargLoader) -> None:
        """The target itself may be a parameterized generic."""
        assert loader.load(_g.Pair[str, int], argv=["--key", "k", "--lookup.a", "1"], env={}) == _g.Pair(
            key="k",
            lookup={"a": 1},
        )


type _HelpedPort = Annotated[int, FieldMeta(help="aliased", metavar="ALIASED")]


@dataclasses.dataclass
class _WrappedMeta:
    final: Final[Annotated[int, FieldMeta(help="final", metavar="FINAL")]] = 0
    aliased: _HelpedPort = 0
    outer: Annotated[Final[int], FieldMeta(help="outer", metavar="OUTER")] = 0
    final_aliased: Final[_HelpedPort] = 0


class TestFieldMetaUnderWrappers:
    """``FieldMeta`` is read through the wrappers every type walk sees through: ``Final`` and a type alias."""

    @pytest.mark.parametrize(
        ("name", "meta"),
        [("final", "final"), ("aliased", "aliased"), ("outer", "outer"), ("final_aliased", "aliased")],
    )
    def test_help_and_metavar_are_kept(self, name: str, meta: str) -> None:
        """The flag's help and metavar are the ``FieldMeta``'s, whichever wrapper holds the ``Annotated``."""
        spec = next(s for s in build_static_flags(_WrappedMeta) if s.name == name)
        assert (spec.help, spec.metavar) == (meta, meta.upper())


type _SelfHeld = _SelfHeldToo | int  # ty: ignore[cyclic-type-alias-definition]  # refused on purpose
type _SelfHeldToo = _SelfHeld | str  # ty: ignore[cyclic-type-alias-definition]  # refused on purpose


@dataclasses.dataclass
class _HoldsItself:
    x: _SelfHeld = 0


@dataclasses.dataclass
class _ItemsOfAUnion:
    xs: list[int | str] = dataclasses_field(default_factory=list)


class TestAMetavarNamesAClassOnly:
    """A metavar is a class's name or the generic word, on every Python (REF-97).

    Since 3.14 a union's ``__name__`` is ``Union``, which a ``__name__`` fallback would write
    ``UNION``.
    """

    def test_a_union_item_is_an_item(self) -> None:
        """``list[int | str]`` reads ``[ITEM ...]``."""
        spec = next(s for s in build_static_flags(_ItemsOfAUnion) if s.name == "xs")
        assert spec.metavar == "ITEM"


class TestAnAliasedUnionVariantContract:
    """A union variant behind an alias reads as the union written inline, on every front-end (BUG-278)."""

    def test_a_token_reaches_the_aliased_leaves(self, loader: ConfargLoader) -> None:
        """``--num 3`` and ``--num 2.5`` reach ``int`` and ``float`` behind ``AliasIntOrFloat | bool``."""
        assert loader.load(WithAliasedVariants, argv=["--num", "3"], env={}).num == 3
        assert loader.load(WithAliasedVariants, argv=["--num", "2.5"], env={}).num == 2.5

    def test_the_none_word_reaches_an_aliased_none(self, loader: ConfargLoader) -> None:
        """``None`` behind ``AliasMaybeInt | str`` is selected by the none word, as on ``int | None | str``."""
        assert loader.load(WithAliasedVariants, argv=["--maybe", "None"], env={}).maybe is None

    def test_an_aliased_struct_variant_takes_its_members(self, loader: ConfargLoader) -> None:
        """``--service.ttl`` sets the ``CacheConfig`` behind ``AliasUnion | None``."""
        result = loader.load(WithAliasedVariants, argv=["--service.ttl", "600"], env={})
        assert result.service == CacheConfig(ttl=600)

    def test_the_environment_reaches_the_aliased_leaves(self, loader: ConfargLoader) -> None:
        """A variable is coerced through the aliased variants as the flag is."""
        result = loader.load(WithAliasedVariants, argv=[], env={"APP_NUM": "2.5"}, env_prefix="APP_")
        assert result.num == 2.5

    def test_a_union_holding_itself_is_refused(self, loader: ConfargLoader) -> None:
        """Every front-end refuses ``type A = B | int; type B = A | str``, wherever its walk first reads the union."""
        with pytest.raises(TypeError, match="is a union holding itself"):
            loader.load(_HoldsItself, argv=["--x", "3"], env={})

    def test_a_parameterized_registered_class_takes_a_token(self, loader: ConfargLoader, leaf_registry: None) -> None:
        """``re.Pattern[str]`` reads ``--p a+`` through the registration of ``re.Pattern``, on every front-end."""
        confarg.register_leaf_type(re.Pattern, re.compile, serialize=lambda p: p.pattern)
        target = make_target("p", re.Pattern[str], default=re.compile("a"))
        assert loader.load(target, argv=["--p", "b+"], env={}).p == re.compile("b+")

    def test_the_flags_are_the_inline_unions(self, populating_loader: ConfargLoader) -> None:
        """Each field registers the flags of its inline twin: casts, members and tag, none for a duplicate."""
        assert populating_loader.registered_flags(WithAliasedVariants) == populating_loader.registered_flags(
            WithInlineVariants,
        )


class TestDescriptorFieldContract:
    """A dataclass field annotated by a data descriptor takes what ``__set__`` takes, on every front-end (FEAT-40)."""

    def test_a_str_reaches_the_descriptor(self, loader: ConfargLoader) -> None:
        """``locate: LocatorField = LocatorField()`` takes ``Locator | str``; the descriptor converts the str."""
        assert loader.load(_d.PartSpec, argv=["--locate", "foo*"], env={}).locate == _d.Pattern(pattern="foo*")

    def test_a_struct_variant_of_the_input_type_is_reached_by_its_tag(self, loader: ConfargLoader) -> None:
        """The ``Locator`` variant of ``Locator | str`` is set field by field once a tag names its class."""
        argv = ["--locate.class", f"{_d.__name__}.Pattern", "--locate.pattern", "p"]
        assert loader.load(_d.PartSpec, argv=argv, env={}).locate == _d.Pattern(pattern="p")

    def test_the_annotation_alone_is_read_alike(self, loader: ConfargLoader) -> None:
        """No descriptor installed, the conversion in ``__post_init__``: the annotation still says ``Locator | str``."""
        assert loader.load(_d.Annotated_, argv=["--locate", "q"], env={}).locate == _d.Pattern(pattern="q")

    def test_the_environment_reaches_it_alike(self, loader: ConfargLoader) -> None:
        """A variable is coerced to the input type as the flag is."""
        result = loader.load(_d.PartSpec, argv=[], env={"APP_LOCATE": "foo*"}, env_prefix="APP_")
        assert result.locate == _d.Pattern(pattern="foo*")

    def test_a_generic_descriptor_binds_its_parameters(self, loader: ConfargLoader) -> None:
        """``Converted[tuple[int, int], int]`` takes ``tuple[int, int] | int``; class access gives the default."""
        assert loader.load(_d.Shapes, argv=["--size", "3", *_d.SHAPES_REQUIRED], env={}).size == (3, 3)
        assert loader.load(_d.Shapes, argv=_d.SHAPES_REQUIRED, env={}).size == (1, 1)

    def test_a_handle_into_a_registry(self, loader: ConfargLoader) -> None:
        """A ``__set__`` taking a str alone makes the field a str to every channel."""
        assert loader.load(_d.Step, argv=["--transform", "resize"], env={}).transform == _d.Resize(size=3)

    def test_a_descriptor_returning_itself_on_class_access_is_required(self, loader: ConfargLoader) -> None:
        """The dataclass takes the descriptor as the default, which is no value of the field: it is required."""
        with pytest.raises((MissingFieldError, SystemExit)):
            loader.load(_d.SelfDefault, argv=[], env={})


class TestDescriptorFieldSpaceSeparatedContract:
    """A descriptor's input type takes its arity as the same union field would."""

    def test_a_fixed_tuple_variant_takes_its_run(self, space_sep_loader: ConfargLoader) -> None:
        """``--size 3 4`` fills the ``tuple[int, int]`` variant, as on ``size: tuple[int, int] | int``."""
        argv = ["--size", "3", "4", *_d.SHAPES_REQUIRED]
        assert space_sep_loader.load(_d.Shapes, argv=argv, env={}).size == (3, 4)


# ---------------------------------------------------------------------------
# A naming types what the layer it comes from builds: lists, deletes, ancestors
# ---------------------------------------------------------------------------


class _NamingCamelMul:
    """A callable class whose member is spelled in camelCase, which a variable spells in capitals."""

    def __init__(self, maxFactor: int = 1) -> None:  # the camelCase spelling is the point
        self.maxFactor = maxFactor

    def __call__(self, x: int) -> int:
        return x * self.maxFactor


@dataclass
class _NamingListCfg:
    """A list of callables, each of which a layer may name by its own spec."""

    fs: list[Callable[..., Any]] = dataclasses_field(default_factory=list)


@dataclass
class _NamingDeep:
    """A dict a value deep enough to pass the recursion limit can fill."""

    d: dict[str, Any] = dataclasses_field(default_factory=dict)


class TestANamingTypesWhatItsLayerBuildsContract:
    """A naming types a key only where the layer it comes from builds it, on argv and in the environment alike.

    A naming one spec down types the environment's member, a naming inside a list is reached,
    and a layer that names, deletes or rewrites an ancestor ends a lower layer's naming below
    it, as the merge drops it (follow-ups of BUG-233, BUG-236).
    """

    def test_the_environment_spells_a_member_one_spec_down(self, loader: ConfargLoader) -> None:
        """``APP_W__INNER__MAXFACTOR`` is ``Mul``'s ``maxFactor``, named below ``Wrap``'s ``inner``."""
        env = {
            "APP_W__CLASS": f"{__name__}._NamingWrap",
            "APP_W__INNER__CLASS": f"{__name__}._NamingCamelMul",
            "APP_W__INNER__MAXFACTOR": "4",
        }
        cfg = loader.load(_NamingCfg, argv=[], env=env, env_prefix="APP_")
        assert cfg.w is not None
        assert cfg.w(1) == 4

    def test_an_environment_list_names_the_class_of_its_items(self, space_sep_loader: ConfargLoader) -> None:
        """A spec inside a list the environment sets types the flag below the item."""
        env = {"APP_FS": json.dumps([{"class": _JOINER}])}
        cfg = space_sep_loader.load(_NamingListCfg, argv=["--fs.0.parts", "a", "b"], env=env, env_prefix="APP_")
        assert cfg.fs[0]() == "a-b"

    def test_a_file_list_names_the_class_of_its_items(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """So does a spec inside a list a file sets."""
        spec = tmp_yaml(f"fs: [{{class: {_JOINER}}}]\n")
        cfg = space_sep_loader.load(_NamingListCfg, argv=["--fs.0.parts", "a", "b"], env={}, files=[spec])
        assert cfg.fs[0]() == "a-b"

    def test_an_argv_delete_cuts_the_lower_naming(self, space_sep_loader: ConfargLoader) -> None:
        """``--f-`` drops what lies below argv at ``f``, so its class types no key argv writes after."""
        env = {"APP_F__CLASS": _JOINER}
        with pytest.raises((UnknownArgumentError, SystemExit)):
            space_sep_loader.load(_NamingCfg, argv=["--f-", "--f.parts", "a", "b"], env=env, env_prefix="APP_")

    def test_an_environment_delete_cuts_the_lower_naming(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``APP_F-`` drops the file's ``f``, so the file's class does not decode ``APP_F__PARTS``."""
        spec = tmp_yaml(f"f: {{class: {_JOINER}}}\n")
        env = {"APP_F-": "", "APP_F__PARTS": '["a","b"]'}
        merged = loader.merge(_NamingCfg, argv=[], env=env, env_prefix="APP_", files=[spec])
        assert merged["f"]["parts"] == '["a","b"]'

    def test_an_argv_opener_cuts_a_lower_naming_below_it(self, space_sep_loader: ConfargLoader) -> None:
        """Argv's ``Wrap`` replaces the environment's ``f``, so the environment's ``inner`` class types nothing."""
        env = {"APP_F__INNER__CLASS": _JOINER}
        argv = ["--f.class", f"{__name__}._NamingWrap", "--f.inner.parts", "a", "b"]
        with pytest.raises((UnknownArgumentError, SystemExit)):
            space_sep_loader.load(_NamingCfg, argv=argv, env=env, env_prefix="APP_")

    def test_an_environment_opener_cuts_a_file_naming_below_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The environment's ``Wrap`` replaces the file's ``f``, so the file's ``inner`` class decodes nothing."""
        spec = tmp_yaml(f"f: {{inner: {{class: {_JOINER}}}}}\n")
        env = {"APP_F__CLASS": f"{__name__}._NamingWrap", "APP_F__INNER__PARTS": '["a","b"]'}
        merged = loader.merge(_NamingCfg, argv=[], env=env, env_prefix="APP_", files=[spec])
        assert merged["f"]["inner"]["parts"] == '["a","b"]'

    def test_a_value_past_the_recursion_limit_is_refused_by_depth(self, loader: ConfargLoader) -> None:
        """The scan for what argv names decodes as the loop does, so the depth refusal speaks first (BUG-262)."""
        deep = '{"a":' * 1200 + "1" + "}" * 1200
        with pytest.raises(ConfargError, match="64 levels"):
            loader.load(_NamingDeep, argv=["--d", deep], env={})

    def test_a_warning_a_named_class_raises_on_import_is_seen_once(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Registration reads the layers silently of confarg's own warnings only: a module warns once in its life."""
        sys.modules.pop("tests._naming_noisy", None)
        spec = tmp_yaml("f: {class: tests._naming_noisy.Noisy}\n")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            loader.merge(_NamingCfg, argv=[], env={"APP_F__X": "1"}, env_prefix="APP_", files=[spec])
        assert [str(w.message) for w in caught if issubclass(w.category, UserWarning)].count(
            "noisy module imported",
        ) == 1


# ---------------------------------------------------------------------------
# A naming-typed run wins over the static shape of the same flag (BUG-272)
# ---------------------------------------------------------------------------


@dataclass
class _WidenBase:
    """A base declaring ``x`` as one ``int``."""

    x: int = 0


@dataclass
class _WidenSub(_WidenBase):
    """A subclass widening ``x`` to a list, which a tag naming it types the flag by."""

    x: list[int] = dataclasses_field(default_factory=list)  # ty: ignore[invalid-attribute-override]  # the override under test


@dataclass
class _WidenCfg:
    """A field the static walk registers by the base's annotation."""

    db: _WidenBase | None = None


_WIDEN_SPEC = f"db: {{class: {__name__}._WidenSub}}\n"


class TestANamingTypedRunWinsOverTheStaticShapeContract:
    """A flag the static walk registers as one token, and a node's naming types as a run, binds the run.

    The loaders keep the wider flag, so the framework binds the run ``merge()`` accepts, and the
    stray check counts only what the framework binds (BUG-272).
    """

    def test_a_file_naming_the_subclass_types_a_run(self, space_sep_loader: ConfargLoader, tmp_yaml) -> None:
        """``Sub.x`` is a list: ``--db.x 1 2`` is ``[1, 2]`` in every space-separated front-end."""
        spec = tmp_yaml(_WIDEN_SPEC)
        cfg = space_sep_loader.load(_WidenCfg, argv=["--db.x", "1", "2"], env={}, files=[spec])
        assert cfg.db == _WidenSub(x=[1, 2])

    def test_a_file_naming_the_subclass_types_repeated_flags(self, repeated_loader: ConfargLoader, tmp_yaml) -> None:
        """The clicklike spelling of the same list."""
        spec = tmp_yaml(_WIDEN_SPEC)
        cfg = repeated_loader.load(_WidenCfg, argv=["--db.x", "1", "--db.x", "2"], env={}, files=[spec])
        assert cfg.db == _WidenSub(x=[1, 2])

    def test_registration_records_the_runs_it_loaded(self, tmp_yaml) -> None:
        """The flags a greedy framework binds a run to are those it was given, the widened one included."""
        spec = tmp_yaml(_WIDEN_SPEC)
        parser = make_parser(_WidenCfg, argv=["--db.x", "1", "2"], files=[spec])
        nargs = {s: a.nargs for a in parser._actions for s in a.option_strings}
        registration = parser.parse_args(["--db.x", "1", "2"]).__confarg_registration__
        assert nargs["--db.x"] == "*"
        assert registration.counts["db.x"] is None  # a run


@dataclass
class _UnionKeyed:
    """Dicts keyed by a union."""

    u: dict[int | str, int] = dataclasses_field(default_factory=dict)
    n: dict[int | None, int] = dataclasses_field(default_factory=dict)


class TestAUnionKeyReadsAsATokenContract:
    """A dict keyed by a union reads each key as a union reads a token, on every channel and front-end (BUG-261)."""

    def test_argv_and_environment(self, loader: ConfargLoader) -> None:
        """A key that spells a number is the int, any other the text; ``null`` is the None key."""
        argv = ["--u.1", "5", "--u.a", "6", "--n.null", "7"]
        cfg = loader.load(_UnionKeyed, argv=argv, env={})
        assert (cfg.u, cfg.n) == ({1: 5, "a": 6}, {None: 7})
        env = {"APP_U__1": "5", "APP_U__A": "6", "APP_N__NULL": "7"}
        cfg = loader.load(_UnionKeyed, argv=[], env=env, env_prefix="APP_")
        assert (cfg.u, cfg.n) == ({1: 5, "a": 6}, {None: 7})

    def test_a_flag_meets_the_files_key(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--u.1`` writes the key a file's ``1`` is: the merge reads both as the one int key."""
        base = tmp_yaml("u: {1: 5, a: 6}\nn: {null: 1}\n")
        cfg = loader.load(_UnionKeyed, argv=["--u.1", "9", "--n.none", "2"], env={}, files=[base])
        assert (cfg.u, cfg.n) == ({1: 9, "a": 6}, {None: 2})


class TestALoneRootKeyInARootFileContract:
    """A root configuration file's lone ``__root__`` holds a non-struct target's value (BUG-242).

    The file is no include, whose lone ``__root__`` is unwrapped: a scalar or a list under it is
    the root's value, and a dict keeps the key ``build()`` reads.
    """

    @pytest.mark.parametrize(
        ("target", "text", "expected"),
        [
            pytest.param(int, "__root__: 5\n", 5, id="scalar"),
            pytest.param(dict[str, int], "__root__: {a: 1}\n", {"a": 1}, id="dict"),
            pytest.param(list[int], "__root__: [1, 2]\n", [1, 2], id="list"),
        ],
    )
    def test_files_and_the_config_flag(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        target: Any,
        text: str,
        expected: Any,
    ) -> None:
        """``files=`` and ``--config`` read the value under the key, as the environment's pointer does."""
        path = tmp_yaml(text)
        assert loader.load(target, files=[path], argv=[], env={}) == expected
        assert loader.load(target, argv=["--config", str(path)], env={}) == expected
        assert loader.load(target, argv=[], env={"APP_CONFIG": str(path)}, env_prefix="APP_") == expected

    def test_a_toml_root_file(self, loader: ConfargLoader, tmp_toml) -> None:
        """TOML, whose document root is a table, carries a scalar or a list root only under the key."""
        assert loader.load(int, files=[tmp_toml("__root__ = 5\n")], argv=[], env={}) == 5
        assert loader.load(list[int], files=[tmp_toml("__root__ = [1, 2]\n")], argv=[], env={}) == [1, 2]

    def test_an_include_at_the_root_of_a_root_file(self, loader: ConfargLoader, tmp_yaml, tmp_toml) -> None:
        """An include at a root file's top lands at the root too, and the locals beside it merge on top."""
        tmp_toml("__root__ = [1, 2]\n", "frag.toml")
        path = tmp_yaml("__include__: ./frag.toml\nlocals:\n  n: 3\n")
        assert loader.load(list[int], files=[path], argv=[], env={}) == [1, 2]
        assert loader.merge(list[int], files=[path], argv=[], env={}) == {"__root__": [1, 2], "locals": {"n": 3}}

    def test_a_fragment_mounted_at_a_node_is_still_unwrapped(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A mounted fragment's lone ``__root__`` is its whole content, as before."""
        path = tmp_yaml("__root__: [1, 2]\n")
        target = make_target("xs", list[int], default_factory=list)
        assert loader.load(target, argv=[], env={"APP_CONFIG__XS": str(path)}, env_prefix="APP_").xs == [1, 2]
        assert loader.load(target, argv=["--config.xs", str(path)], env={}).xs == [1, 2]


@dataclass
class _MixedRootA:
    a: int = 0
    b: int = 0


@dataclass
class _MixedRootB:
    c: int = 0


class TestAMixedRootIsSetWholeOrByFieldContract:
    """A root union of a struct and another variant is set whole, as a non-struct root is, or by field (BUG-266).

    The bare prefix, the root cast and a root file that is no mapping set its other variants.
    """

    def _load(  # the loader and the target, then each channel
        self,
        loader: ConfargLoader,
        target: Any = int | _MixedRootA,
        *,
        argv: list[str] | None = None,
        env: dict[str, str] | None = None,
        files: list[Any] | None = None,
    ) -> Any:
        return loader.load(
            target,
            argv=argv or [],
            env=env or {},
            files=files or [],
            cli_prefix="app",
            env_prefix="APP_",
        )

    def test_every_channel_sets_it_whole(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The bare flag, the root cast, the bare variable, its cast and a root file's ``__root__``."""
        assert self._load(loader, argv=["--app", "5"]) == 5
        assert self._load(loader, argv=["--app.json", "5"]) == 5
        assert self._load(loader, env={"APP_": "5"}) == 5
        assert self._load(loader, env={"APP_JSON": "5"}) == 5
        assert self._load(loader, files=[tmp_yaml("__root__: 5\n")]) == 5

    def test_the_struct_variant_is_still_patched_by_field(self, loader: ConfargLoader) -> None:
        """``--app.a`` and ``APP_A`` set a field of the struct variant, as before."""
        assert self._load(loader, argv=["--app.a", "3"]) == _MixedRootA(a=3)
        assert self._load(loader, env={"APP_A": "3"}) == _MixedRootA(a=3)
        assert self._load(loader, argv=["--app.json", '{"a": 3}']) == _MixedRootA(a=3)

    def test_within_argv_the_last_written_wins(self, loader: ConfargLoader) -> None:
        """A field after the whole value replaces it, and the whole value after a field, as at a field."""
        assert self._load(loader, argv=["--app", "5", "--app.a", "3"]) == _MixedRootA(a=3)
        assert self._load(loader, argv=["--app.a", "3", "--app", "5"]) == 5

    def test_the_environment_applies_the_broader_variable_first(self, loader: ConfargLoader) -> None:
        """The bare variable is broader than a field's, so the field refines past it."""
        assert self._load(loader, env={"APP_": "5", "APP_A": "3"}) == _MixedRootA(a=3)

    def test_a_higher_layer_wins(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A whole value over a file's fields replaces them; a field over a file's whole value replaces it."""
        assert self._load(loader, argv=["--app", "5"], files=[tmp_yaml("a: 3\n")]) == 5
        assert self._load(loader, argv=["--app.b", "4"], files=[tmp_yaml("__root__: 5\n")]) == _MixedRootA(b=4)

    def test_an_optional_struct_root_is_nulled(self, loader: ConfargLoader) -> None:
        """``None`` is a variant set whole as ``int`` is; with nothing supplied the struct is built."""
        target = _MixedRootA | None
        assert self._load(loader, target, argv=["--app", "none"]) is None
        assert self._load(loader, target, argv=["--app.json", "null"]) is None
        assert self._load(loader, target, env={"APP_": "none"}) is None
        assert self._load(loader, target, env={"APP_JSON": "null"}) is None
        assert self._load(loader, target) == _MixedRootA()

    def test_the_root_cast_meets_the_fields_as_the_bare_flag_does(self, loader: ConfargLoader) -> None:
        """A cast to a value is a whole value: after a field it replaces it, and a field after it replaces it."""
        assert self._load(loader, argv=["--app.json", "5", "--app.a", "3"]) == _MixedRootA(a=3)
        assert self._load(loader, argv=["--app.a", "3", "--app.json", "5"]) == 5
        assert self._load(loader, env={"APP_JSON": "5", "APP_A": "3"}) == _MixedRootA(a=3)

    def test_a_cast_object_folds_in_below_a_whole_value(self, loader: ConfargLoader) -> None:
        """An object the cast decodes is the fields it holds, folded in below the flags beside it, in either order."""
        assert self._load(loader, argv=["--app", "5", "--app.json", '{"a": 3}']) == 5
        assert self._load(loader, argv=["--app.json", '{"a": 3}', "--app", "5"]) == 5
        assert self._load(loader, env={"APP_": "5", "APP_JSON": '{"a": 3}'}) == 5

    def test_the_tag_is_written_as_a_field(self, loader: ConfargLoader) -> None:
        """The tag picks the struct variant: it replaces a whole value before it, and a whole value after it wins."""
        tag = f"{__name__}._MixedRootA"
        assert self._load(loader, argv=["--app", "5", "--app.class", tag]) == _MixedRootA()
        assert self._load(loader, argv=["--app.class", tag, "--app", "5"]) == 5

    def test_a_sequence_variant_takes_a_run(self, space_sep_loader: ConfargLoader) -> None:
        """``list[int] | A`` takes a field's run of its type: the cast ends it, and a run after the cast wins."""
        target = list[int] | _MixedRootA
        assert self._load(space_sep_loader, target, argv=["--app", "1", "2"]) == [1, 2]
        assert self._load(space_sep_loader, target, argv=["--app", "1", "--app.a", "3", "--app", "2"]) == [1, 2]
        assert self._load(space_sep_loader, target, argv=["--app", "1", "2", "--app.json", "[3]"]) == [3]
        assert self._load(space_sep_loader, target, argv=["--app.json", "[3]", "--app", "4"]) == [4]
        assert self._load(space_sep_loader, target, argv=["--app", "1", "--app.a", "3"]) == _MixedRootA(a=3)

    def test_a_sequence_variant_joins_repeated_flags(self, repeated_loader: ConfargLoader) -> None:
        """Where a list is spelled by repeating its flag, the bare flag repeated is one run, as a field's is."""
        target = list[int] | _MixedRootA
        assert self._load(repeated_loader, target, argv=["--app", "1", "--app", "2"]) == [1, 2]
        assert self._load(repeated_loader, target, argv=["--app", "1", "--app.a", "3"]) == _MixedRootA(a=3)

    def test_a_root_file_holds_the_struct_whole(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A root file's lone ``__root__`` may hold the struct variant's fields: the root is then set whole to it."""
        assert self._load(loader, files=[tmp_yaml("__root__:\n  a: 3\n")]) == _MixedRootA(a=3)

    def test_a_field_delete_drops_the_whole_value(self, loader: ConfargLoader) -> None:
        """A delete is a field write: the struct is then built from nothing, as a field falls back to its default."""
        assert self._load(loader, argv=["--app", "5", "--app.a-"]) == _MixedRootA()
        assert self._load(loader, argv=["--app.a-", "--app", "5"]) == 5
        assert self._load(loader, env={"APP_": "5", "APP_A-": ""}) == _MixedRootA()

    def test_the_locals_stand_beside_either(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The locals namespace is neither the whole value nor a field, so neither drops it."""
        declares = tmp_yaml("locals:\n  x: 1\na: ${locals.x}\n")
        assert self._load(loader, argv=["--app", "5", "--app.locals.x", "2"], files=[declares]) == 5
        assert self._load(loader, argv=["--app.locals.x", "2", "--app", "5"], files=[declares]) == 5
        assert self._load(loader, argv=["--app.locals.x", "2"], files=[declares]) == _MixedRootA(a=2)

    def test_a_root_file_nulls_an_optional_struct_root(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A root file's ``__root__: null`` sets an ``A | None`` root whole, as ``--app none`` does."""
        assert self._load(loader, _MixedRootA | None, files=[tmp_yaml("__root__: null\n")]) is None

    def test_a_root_file_holding_both_is_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A mapping is not ordered, so nothing in it says which of the two was written last."""
        with pytest.raises(TypeCoercionError, match=re.escape("from the key(s) ['a']: '__root__' sets its whole")):
            self._load(loader, files=[tmp_yaml("__root__: 5\na: 3\n")])

    def test_a_union_of_structs_alone_is_set_by_field(self, loader: ConfargLoader) -> None:
        """``A | B`` has no variant set whole: the bare flag and a cast to no object are refused, the variable warns."""
        target = _MixedRootA | _MixedRootB
        # Vanilla raises UnknownArgumentError; adapters raise SystemExit or their equivalent.
        with pytest.raises((UnknownArgumentError, SystemExit)):
            self._load(loader, target, argv=["--app", "5"])
        with pytest.raises(ConfargError, match=re.escape("--app.json for a structured target must be a JSON object")):
            self._load(loader, target, argv=["--app.json", "5"])
        with pytest.warns(ConfargWarning, match=re.escape("this root is set field by field")):
            assert loader.merge(target, argv=[], env={"APP_": "5"}, env_prefix="APP_") == {}

    def test_the_bare_flag_registers_as_a_field_of_its_type(self) -> None:
        """The bare flag is the whole-value flag a field of the root's type registers: one JSON token, or a run."""
        for target, shape in (
            (int | _MixedRootA, ("JSON", None)),
            (_MixedRootA | None, ("JSON", None)),
            (list[int] | _MixedRootA, None),
        ):
            field = {s.name: s for s in build_static_flags(make_target("x", target, default=None))}["x"]
            root = {s.name: s for s in build_static_flags(target, cli_prefix="app")}["app"]
            assert (root.metavar, root.nargs) == (field.metavar, field.nargs)
            if shape is not None:
                assert (root.metavar, root.nargs) == shape


class TestAKeyBesideARootSetWholeContract:
    """A root file's key beside ``__root__``, at a root that is no struct, is refused rather than dropped.

    ``build()`` reads ``__root__`` alone, so ``port: 1`` in a root file for an ``int`` would be
    dropped beside it, and alone reported as no value provided.
    """

    @pytest.mark.parametrize(
        "text",
        [pytest.param("__root__: 5\nport: 1\n", id="beside"), pytest.param("port: 1\n", id="alone")],
    )
    def test_a_root_file(self, loader: ConfargLoader, tmp_yaml, text: str) -> None:
        """The key is named, whether ``__root__`` stands beside it or no file holds one."""
        with pytest.raises(TypeCoercionError, match=re.escape("from the key(s) ['port']: '__root__' sets its whole")):
            loader.load(int, files=[tmp_yaml(text)], argv=["--json", "5"], env={})

    def test_the_locals_stand_beside_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """The locals namespace is no key of the value."""
        assert loader.load(int, files=[tmp_yaml("__root__: ${locals.n}\nlocals:\n  n: 5\n")], argv=[], env={}) == 5

    @pytest.mark.parametrize(
        "target",
        [
            pytest.param(dict[str, int], id="dict"),
            pytest.param(dict[str, int] | _MixedRootA, id="dict-or-struct"),
        ],
    )
    def test_a_dict_root_keeps_the_namespace(self, loader: ConfargLoader, tmp_yaml, target: Any) -> None:
        """A dict root's keys live under ``__root__``, so ``locals`` beside it is the namespace, on every channel."""
        path = tmp_yaml("locals:\n  n: 5\n__root__:\n  z: ${locals.n}\n")
        assert loader.load(target, files=[path], argv=[], env={}) == {"z": 5}
        assert loader.load(target, files=[path], argv=["--app.locals.n", "7"], env={}, cli_prefix="app") == {"z": 7}
        assert loader.load(target, files=[path], argv=[], env={"APP_LOCALS__N": "7"}, env_prefix="APP_") == {"z": 7}


# ---------------------------------------------------------------------------
# What the host binds: a token is read once, by whoever the host gave it to
# ---------------------------------------------------------------------------


@dataclass
class _BesideHost:
    host: str = "x"
    xs: list[int] = dataclasses_field(default_factory=list)
    tags: list[str] = dataclasses_field(default_factory=list)


@dataclass
class _PairBesideHost:
    pair: tuple[int, int] = (0, 0)
    spair: tuple[str, str] = ("", "")


class TestWhatTheHostBinds:
    """confarg reads a flag by what its registration made the host bind, and stops at the host's ``--``.

    Two parsers read one argv on an adapter; a token the host gave to its own parameter is not
    confarg's, and a token the host gave to a confarg flag is that flag's
    (docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning).
    """

    @pytest.mark.parametrize(
        ("argv", "rest", "merged"),
        [
            pytest.param(["--", "--host", "y"], ["--host", "y"], {}, id="a-flag-after-it"),
            pytest.param(["--host", "h", "--", "--xs", "1"], ["--xs", "1"], {"host": "h"}, id="after-a-flag"),
            pytest.param(["--", "a", "--tags"], ["a", "--tags"], {}, id="a-bare-flag-after-it"),
            pytest.param(["--tags", "--", "a"], ["a"], {"tags": []}, id="a-bare-flag-before-it"),
            pytest.param(["--name", "n", "--", "--host", "y"], ["--host", "y"], {}, id="after-a-host-option"),
        ],
    )
    def test_reading_stops_at_the_hosts_separator(
        self,
        host_loader: ConfargLoader,
        argv: list[str],
        rest: list[str],
        merged: dict[str, Any],
    ) -> None:
        """What follows a bare ``--`` is the host's positionals on every host, so no confarg flag (BUG-332)."""
        host, result = host_loader.beside_host(_BesideHost, argv)
        assert host["rest"] == rest
        assert result == merged

    def test_a_config_flag_after_the_separator_mounts_nothing(self, host_loader: ConfargLoader) -> None:
        """The ``--config`` scan that runs ahead of the loop stops at ``--`` too: the file is the host's (BUG-332)."""
        host, result = host_loader.beside_host(_BesideHost, ["--", "--config", "no-such-file.yaml"])
        assert host["rest"] == ["--config", "no-such-file.yaml"]
        assert result == {}

    def test_an_equals_value_is_no_separator(self, host_loader: ConfargLoader) -> None:
        """``--host=--`` spells the value ``--``: only a bare ``--`` ends the reading."""
        host, result = host_loader.beside_host(_BesideHost, ["--host=--", "--xs", "1"])
        assert host["rest"] == []
        assert result == {"host": "--", "xs": [1]}

    def test_the_tokens_after_an_equals_value_are_the_hosts(self, host_loader: ConfargLoader) -> None:
        """Every host binds the text after a list flag's ``=``, and no more: the next is its positional (BUG-332)."""
        host, result = host_loader.beside_host(_BesideHost, ["--xs=1", "2"])
        assert host["rest"] == ["2"]
        assert result == {"xs": [1]}

    def test_a_single_dash_host_option_ends_a_run(self, host_loader: ConfargLoader) -> None:
        """A host's ``-v`` ends the run before it on every host, so it and what follows are not items (BUG-332)."""
        host, result = host_loader.beside_host(_BesideHost, ["--tags", "a", "-v", "b"])
        assert host == {"v": True, "name": None, "rest": ["b"]}
        assert result == {"tags": ["a"]}

    def test_a_negative_number_stays_an_item(self, host_loader: ConfargLoader) -> None:
        """A negative number is a value to every host, so it stays in the run."""
        host, result = host_loader.beside_host(_BesideHost, ["--xs", "-1"])
        assert host["rest"] == []
        assert result == {"xs": [-1]}

    def test_a_list_flag_binds_one_token_per_occurrence(self, exact_count_host_loader: ConfargLoader) -> None:
        """Click and typer bind a list flag one token per occurrence: the next is their positional (BUG-332)."""
        host, result = exact_count_host_loader.beside_host(_BesideHost, ["--xs", "1", "a.txt", "--xs", "2"])
        assert host["rest"] == ["a.txt"]
        assert result == {"xs": [1, 2]}

    def test_a_config_flag_binds_one_path_per_occurrence(
        self,
        exact_count_host_loader: ConfargLoader,
        tmp_path: Path,
    ) -> None:
        """Click and typer bind ``--config`` one path per occurrence, so the next token is not mounted (BUG-332)."""
        cfg = tmp_path / "a.yaml"
        cfg.write_text("host: from-file\n")
        host, result = exact_count_host_loader.beside_host(_BesideHost, ["--config", str(cfg), "b.txt"])
        assert host["rest"] == ["b.txt"]
        assert result == {"host": "from-file"}

    @pytest.mark.parametrize(
        ("argv", "message"),
        [
            pytest.param(["--host", "--"], "Missing value for '--host'", id="a-confarg-flag"),
            pytest.param(["--host", "--", "--xs", "1"], "'--xs' follows a bare '--'", id="a-confarg-flag-then-one"),
            pytest.param(["--name", "--", "--xs", "1"], "'--xs' follows a bare '--'", id="a-host-option-then-one"),
        ],
    )
    def test_a_separator_an_option_takes_as_its_value_is_refused(
        self,
        exact_count_host_loader: ConfargLoader,
        argv: list[str],
        message: str,
    ) -> None:
        """Click takes ``--`` as an option's value, where confarg's reading stops: refused, never read another way.

        ``--host=--`` is the spelling that says the value is ``--``.
        """
        with pytest.raises(ConfargError, match=re.escape(message)):
            exact_count_host_loader.beside_host(_BesideHost, argv)

    def test_a_fixed_arity_flags_tokens_are_its_positions(self, exact_count_host_loader: ConfargLoader) -> None:
        """Click and typer bind a fixed-arity flag its arity, so a JSON-led first token is a position (BUG-346)."""
        host, result = exact_count_host_loader.beside_host(_PairBesideHost, ["--spair", '["a","b"]', "c"])
        assert host["rest"] == []
        assert result == {"spair": ['["a","b"]', "c"]}

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--pair", "[1,2]", "3"], id="space"),
            pytest.param(["--pair=[1,2]", "3"], id="equals"),
        ],
    )
    def test_no_token_after_a_fixed_arity_whole_value_is_dropped(self, loader: ConfargLoader, argv: list[str]) -> None:
        """``--pair [1,2] 3`` is refused on every front-end, never ``(1, 2)`` with the ``3`` lost (BUG-346).

        vanilla, argparse and cyclopts read the whole value and refuse the ``3`` as a stray, or, on
        argparse's ``=`` spelling, refuse it as an unrecognized argument of their own; click and
        typer bind both tokens to the flag, so they are its positions, and ``[1,2]`` is no ``int``.
        """
        argparse_exits = isinstance(loader, ArgparseLoader) and argv[0].startswith("--pair=")
        with pytest.raises(SystemExit if argparse_exits else ConfargError):
            loader.load(_PairBesideHost, argv=argv, env={})


# ---------------------------------------------------------------------------
# An Enum's every spelling passes every front-end (BUG-319, BUG-352)
# ---------------------------------------------------------------------------


class _Perm(Flag):
    """A Flag whose combinations are values no member is."""

    R = 1
    W = 2
    X = 4
    RW = 3  # an alias of R|W


class _AliasedLevel(Enum):
    """An Enum with an alias."""

    WARNING = "warning"
    WARN = "warning"  # noqa: PIE796  # the alias under test


@dataclass
class _WithFlagAndAlias:
    """A Flag field, an aliased Enum field, Literals over each, and an optional Enum."""

    perm: _Perm = _Perm.R
    level: _AliasedLevel = _AliasedLevel.WARNING
    lit: Literal[Color.RED, Color.BLUE] = Color.RED
    flit: Literal[_Perm.R, _Perm.RW] = _Perm.R
    color: Color | None = Color.RED
    mode: Literal["fast", "slow"] | None = "fast"


class TestEveryEnumSpellingPassesTheFrontEnd:
    """An Enum, Flag or Literal value vanilla reads passes every adapter's parse, and reads the same.

    A Flag combination has open-ended spellings, so a Flag registers no choices; an alias, a
    Literal's Enum member by name or value, and an optional field's none word are among the
    choices of the others (BUG-319, BUG-352).
    """

    @pytest.mark.parametrize(
        ("argv", "field", "expected"),
        [
            pytest.param(["--perm", "R|W"], "perm", _Perm.R | _Perm.W, id="flag-names"),
            pytest.param(["--perm", "3"], "perm", _Perm.R | _Perm.W, id="flag-int"),
            pytest.param(["--perm", "0b111"], "perm", _Perm.R | _Perm.W | _Perm.X, id="flag-binary"),
            pytest.param(["--perm", "RW|X"], "perm", _Perm.R | _Perm.W | _Perm.X, id="flag-alias-part"),
            pytest.param(["--perm", "RW"], "perm", _Perm.RW, id="flag-alias"),
            pytest.param(["--perm", "0"], "perm", _Perm(0), id="flag-empty"),
            pytest.param(["--level", "WARN"], "level", _AliasedLevel.WARNING, id="enum-alias"),
            pytest.param(["--lit", "BLUE"], "lit", Color.BLUE, id="literal-enum-name"),
            pytest.param(["--lit", "blue"], "lit", Color.BLUE, id="literal-enum-value"),
            pytest.param(["--flit", "R|W"], "flit", _Perm.RW, id="literal-flag-names"),
            pytest.param(["--color", "none"], "color", None, id="optional-enum-none"),
            pytest.param(["--mode", "null"], "mode", None, id="optional-literal-none"),
        ],
    )
    def test_a_spelling_vanilla_reads_reads_everywhere(
        self,
        loader: ConfargLoader,
        argv: list[str],
        field: str,
        expected: Any,
    ) -> None:
        """Every front-end builds what vanilla builds from the spelling."""
        cfg = loader.load(_WithFlagAndAlias, argv=argv, env={})
        assert getattr(cfg, field) == expected

    @pytest.mark.parametrize(
        "argv",
        [
            pytest.param(["--perm", "R|Q"], id="flag-unknown-part"),
            pytest.param(["--perm", "8"], id="flag-out-of-bounds"),
            pytest.param(["--flit", "W"], id="literal-flag-non-member"),
        ],
    )
    def test_a_refused_flag_spelling_is_confargs_refusal(self, loader: ConfargLoader, argv: list[str]) -> None:
        """A Flag spelling outside the domain is refused by confarg on every front-end, not by a host's gate."""
        with pytest.raises(TypeCoercionError):
            loader.load(_WithFlagAndAlias, argv=argv, env={})

    def test_a_flag_registers_no_choices_and_completes_its_names(self) -> None:
        """A Flag flag takes no choices, and completes a member name after the last ``|``."""
        spec = next(s for s in build_static_flags(_WithFlagAndAlias) if s.name == "perm")
        assert spec.choices is None
        assert spec.completer is not None
        assert spec.completer("") == ["R", "W", "X", "RW"]
        assert spec.completer("R|") == ["R|W", "R|X", "R|RW"]
        assert spec.completer("R|W|R") == ["R|W|RW"]


@dataclass
class _ColorKind:
    """A variant whose ``kind`` is an Enum."""

    kind: Color = Color.RED


@dataclass
class _TextKind:
    """A variant whose ``kind`` takes any text."""

    kind: str = "x"


@dataclass
class _PermKind:
    """A variant whose ``kind`` is a Flag."""

    kind: _Perm = _Perm.R


@dataclass
class _KindVariants:
    """A field whose variants type one member three ways."""

    v: _ColorKind | _TextKind | _PermKind = dataclasses.field(default_factory=_ColorKind)


class TestAVariantsChoicesGateNoOtherVariant:
    """A member one variant gates by choices takes another variant's open value on every front-end."""

    @pytest.mark.parametrize(
        ("cls", "token", "expected"),
        [
            pytest.param(_TextKind, "hello", "hello", id="str"),
            pytest.param(_PermKind, "R|W", _Perm.R | _Perm.W, id="flag"),
        ],
    )
    def test_the_named_variant_reads_its_value(
        self,
        loader: ConfargLoader,
        cls: type,
        token: str,
        expected: Any,
    ) -> None:
        """``--v.kind`` is no Enum gate once another variant reads it as text or a Flag."""
        argv = ["--v.class", dotted_name(cls), "--v.kind", token]
        assert loader.load(_KindVariants, argv=argv, env={}).v == cls(kind=expected)


class _TdLimits(TypedDict):
    """A TypedDict field's keys: one required, one ``NotRequired`` (postponed, so read off the resolved hints)."""

    cpu: int
    mem: NotRequired[str]


class _TdPartial(TypedDict, total=False):
    """A TypedDict whose keys are all optional but one ``Required``."""

    a: int
    b: Required[str]


class _TdMoreLimits(_TdLimits):
    """A TypedDict extending ``_TdLimits``."""

    gpu: int


class _TdPage[T](TypedDict):
    """A generic TypedDict."""

    items: list[T]


class _TdExt(typing_extensions.TypedDict):
    """A ``typing_extensions`` TypedDict, with its ``ReadOnly`` and ``NotRequired``."""

    cpu: typing_extensions.ReadOnly[int]
    mem: typing_extensions.NotRequired[str]


@dataclass
class _TdDc:
    """A dataclass variant beside a TypedDict one."""

    x: int


@dataclass
class _WithTd:
    """A TypedDict field, an optional one, a union of a dataclass and a TypedDict, a generic and an extension one."""

    limits: _TdLimits
    partial: _TdPartial | None = None
    u: _TdDc | _TdLimits | None = None
    page: _TdPage[int] | None = None
    ext: _TdExt | None = None


class _TdKwargs:
    """A class whose ``**kwargs`` is a TypedDict (PEP 692)."""

    def __init__(self, a: int, **kw: Unpack[_TdLimits]) -> None:
        self.a = a
        self.kw = kw


@dataclass
class _WithTdKwargs:
    """A struct field whose class takes ``**kw: Unpack[_TdLimits]``."""

    k: _TdKwargs


_TdClassKey = TypedDict("_TdClassKey", {"class": str, "level": int})  # 'class' is no class-syntax key


@dataclass
class _WithTdClassKey:
    """A TypedDict declaring the class key."""

    t: _TdClassKey


class TestATypedDictIsAStructOfItsKeys:
    """A TypedDict reads as a struct whose members are its keys, built as a plain dict, on every front-end (FEAT-45)."""

    def test_each_key_is_set_by_its_flag(self, loader: ConfargLoader) -> None:
        """``--limits.cpu 3`` is typed by the key's annotation; an absent ``NotRequired`` key stays absent."""
        assert loader.load(_WithTd, argv=["--limits.cpu", "3"], env={}).limits == {"cpu": 3}
        cfg = loader.load(_WithTd, argv=["--limits.cpu", "3", "--limits.mem", "2G"], env={})
        assert cfg.limits == {"cpu": 3, "mem": "2G"}
        assert type(cfg.limits) is dict

    def test_a_key_is_set_by_its_variable(self, loader: ConfargLoader) -> None:
        """``APP_LIMITS__CPU=3`` reaches the key as its flag does."""
        cfg = loader.load(_WithTd, argv=[], env={"APP_LIMITS__CPU": "3"}, env_prefix="APP_")
        assert cfg.limits == {"cpu": 3}

    def test_a_whole_json_value_is_read_key_by_key(self, loader: ConfargLoader) -> None:
        """``--limits '{"cpu": 3}'`` is the TypedDict's keys, as a struct's whole value is."""
        assert loader.load(_WithTd, argv=["--limits", '{"cpu": 3}'], env={}).limits == {"cpu": 3}

    def test_a_missing_required_key_offers_its_flag(self, loader: ConfargLoader) -> None:
        """A required key nothing sets is a missing field, ``Required`` inside a ``total=False`` one too."""
        with pytest.raises(MissingFieldError, match=re.escape("--partial.b")):
            loader.load(_WithTd, argv=["--limits.cpu", "1", "--partial.a", "2"], env={})
        cfg = loader.load(_WithTd, argv=["--limits.cpu", "1", "--partial.b", "x"], env={})
        assert cfg.partial == {"b": "x"}

    def test_an_undeclared_key_is_refused(self, loader: ConfargLoader) -> None:
        """A key the TypedDict does not declare is unknown, as a struct's is."""
        with pytest.raises((UnknownArgumentError, SystemExit)):
            loader.load(_WithTd, argv=["--limits.cpu", "1", "--limits.gpu", "2"], env={})
        with pytest.raises(TypeCoercionError, match=re.escape("Unknown field(s) ['gpu'] for _TdLimits at 'limits'")):
            loader.load(_WithTd, argv=["--limits", '{"cpu": 1, "gpu": 2}'], env={})

    def test_a_union_reads_it_by_its_keys_or_its_class_key(self, loader: ConfargLoader) -> None:
        """Beside a dataclass, the keys select the TypedDict, and a class key naming it does too."""
        base = ["--limits.cpu", "1"]
        assert loader.load(_WithTd, argv=[*base, "--u.cpu", "2"], env={}).u == {"cpu": 2}
        assert loader.load(_WithTd, argv=[*base, "--u.x", "2"], env={}).u == _TdDc(2)
        argv = [*base, "--u.class", dotted_name(_TdLimits), "--u.cpu", "2"]
        assert loader.load(_WithTd, argv=argv, env={}).u == {"cpu": 2}

    def test_a_class_key_names_no_other_typeddict(self, loader: ConfargLoader) -> None:
        """A class key at a TypedDict field names that TypedDict alone, not even one extending it."""
        value = json.dumps({"class": dotted_name(_TdMoreLimits), "cpu": 1, "gpu": 2})
        message = f"Class '{dotted_name(_TdMoreLimits)}' at 'limits' is not {dotted_name(_TdLimits)}:"
        with pytest.raises(TypeCoercionError, match=re.escape(message)):
            loader.load(_WithTd, argv=["--limits", value], env={})

    def test_a_generic_typeddict_reads_its_bound_parameters(self, loader: ConfargLoader) -> None:
        """``_TdPage[int]`` types its ``list[T]`` key as ``list[int]``."""
        cfg = loader.load(_WithTd, argv=["--limits.cpu", "1", "--page.items", "[1, 2]"], env={})
        assert cfg.page == {"items": [1, 2]}

    def test_a_typing_extensions_typeddict_reads_alike(self, loader: ConfargLoader) -> None:
        """A ``typing_extensions`` TypedDict, ``ReadOnly`` and ``NotRequired`` keys included, reads as ``typing``'s."""
        cfg = loader.load(_WithTd, argv=["--limits.cpu", "1", "--ext.cpu", "2"], env={})
        assert cfg.ext == {"cpu": 2}

    def test_a_typeddict_root(self, loader: ConfargLoader) -> None:
        """A TypedDict target loads as the dict of its keys."""
        assert loader.load(_TdLimits, argv=["--cpu", "4"], env={}) == {"cpu": 4}

    def test_an_unpacked_kwargs_is_typed_key_by_key(self, loader: ConfargLoader) -> None:
        """``**kw: Unpack[TD]`` is a ``TD`` member: ``--k.kw.cpu 2`` reaches the constructor as an int."""
        cfg = loader.load(_WithTdKwargs, argv=["--k.a", "1", "--k.kw.cpu", "2"], env={})
        assert (cfg.k.a, cfg.k.kw) == (1, {"cpu": 2})

    def test_a_key_no_member_can_be_refuses_the_typeddict(self, loader: ConfargLoader) -> None:
        """A key spelled ``class`` is the class key on every node, so the TypedDict declaring it is refused."""
        with pytest.raises(ConfargError, match=re.escape("declares the key 'class'")):
            loader.load(_WithTdClassKey, argv=["--t.level", "1"], env={})

    def test_help_lists_each_key(self, populating_loader: ConfargLoader) -> None:
        """Registration lists a flag per key, as it lists a struct's fields."""
        flags = populating_loader.registered_flags(_WithTd)
        assert flags is not None
        assert {"limits.cpu", "limits.mem"} <= flags


@dataclass
class _ValuePort:
    value: int


@dataclass
class _ValueName:
    value: str


@dataclass
class _ValueRatio:
    value: float


@dataclass
class _ValueFlag:
    value: bool


@dataclass
class _StructsToldApartByAToken:
    v: _ValuePort | _ValueName | None = None
    ratio_flag: _ValueRatio | _ValueFlag | None = None
    ratio_port: _ValueRatio | _ValuePort | None = None
    box: _g.Box[bool] | _g.Box[int] | None = None


class TestAStructMatchReadsATokenAsItsFieldTypesUnionContract:
    """A token tells struct variants apart as the union of their field types reads it, as a file's value does (BUG-351).

    Matching every field type that can read the token, a ``str`` field always among them, would
    make argv and the environment refuse as ambiguous what a file's value builds.
    """

    @pytest.mark.parametrize(
        ("field", "token", "expected"),
        [
            pytest.param("v", "5", _ValuePort(value=5), id="int-above-str"),
            pytest.param("v", "five", _ValueName(value="five"), id="text-is-str"),
            pytest.param("ratio_flag", "1", _ValueRatio(value=1.0), id="float-above-bool"),
            pytest.param("ratio_flag", "true", _ValueFlag(value=True), id="a-bool-word-is-bool"),
            pytest.param("ratio_port", "1", _ValuePort(value=1), id="int-above-float"),
            pytest.param("ratio_port", "1.5", _ValueRatio(value=1.5), id="a-decimal-is-float"),
            pytest.param("box", "1", _g.Box(item=1), id="two-bindings-of-one-generic"),
        ],
    )
    def test_argv_and_environment(self, loader: ConfargLoader, field: str, token: str, expected: Any) -> None:
        """``--<field>.value`` and ``APP_<FIELD>__VALUE`` build the variant whose field type steals the token."""
        key = "item" if field == "box" else "value"
        by_argv = loader.load(_StructsToldApartByAToken, argv=[f"--{field}.{key}", token], env={})
        env = {f"APP_{field.upper()}__{key.upper()}": token}
        by_env = loader.load(_StructsToldApartByAToken, argv=[], env=env, env_prefix="APP_")
        assert getattr(by_argv, field) == getattr(by_env, field) == expected
        assert type(getattr(by_argv, field).__dict__[key]) is type(expected.__dict__[key])


@dataclass
class _FactoryDefaults:
    """Collection defaults a ``default_factory`` makes, laid as the base layer (FEAT-38)."""

    xs: list[int] = dataclasses_field(default_factory=lambda: [0])
    d: dict[str, int] = dataclasses_field(default_factory=lambda: {"x": 1, "z": 3})
    empty: list[int] = dataclasses_field(default_factory=list)
    n: int = 0


@dataclass
class _EmptiedDicts:
    """Dict fields with no default, which a delete of the only key a file set empties (FEAT-38)."""

    req: dict[str, int]
    opt: dict[str, int] | None = None


class TestAFactoryDefaultIsTheBaseLayerContract:
    """A ``default_factory``'s value is the layer below every source, on every front-end and channel (FEAT-38)."""

    def test_an_append_extends_it(self, loader: ConfargLoader) -> None:
        """``--xs+ 1`` over a factory's ``[0]`` builds ``[0, 1]``, as over a file's ``xs: [0]``."""
        by_argv = loader.load(_FactoryDefaults, argv=["--xs+", "1"], env={})
        by_env = loader.load(_FactoryDefaults, argv=[], env={"APP_XS+": "1"}, env_prefix="APP_")
        assert by_argv.xs == by_env.xs == [0, 1]

    def test_a_key_refines_a_dict_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A flag, a variable and a file each add a key to the default's."""
        expected = {"x": 1, "z": 3, "y": 2}
        assert loader.load(_FactoryDefaults, argv=["--d.y", "2"], env={}).d == expected
        assert loader.load(_FactoryDefaults, argv=[], env={"APP_D__Y": "2"}, env_prefix="APP_").d == expected
        assert loader.load(_FactoryDefaults, argv=["--config", str(tmp_yaml("d: {y: 2}\n"))], env={}).d == expected

    def test_a_deleted_key_stays_gone_over_a_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--d.x-`` removes the file's ``x`` and the default's alike, so the same flag means the same thing."""
        base = tmp_yaml("d: {x: 2}\n")
        assert loader.load(_FactoryDefaults, argv=["--d.x-"], env={}).d == {"z": 3}
        assert loader.load(_FactoryDefaults, argv=["--config", str(base), "--d.x-"], env={}).d == {"z": 3}
        rewritten = loader.load(_FactoryDefaults, argv=["--config", str(base), "--d.x-", "--d.x", "9"], env={})
        assert rewritten.d == {"x": 9, "z": 3}

    def test_deleting_a_files_last_key_leaves_an_empty_dict(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A dict a file set stays set when a flag deletes its last key: ``{}``, not a missing field or ``None``."""
        base = tmp_yaml("req: {a: 1}\nopt: {a: 1}\n")
        built = loader.load(_EmptiedDicts, argv=["--config", str(base), "--req.a-", "--opt.a-"], env={})
        assert built.req == {}
        assert built.opt == {}

    def test_an_expression_reads_it(self, loader: ConfargLoader) -> None:
        """``${len(xs)}`` and ``${d.z}`` read the made default."""
        assert loader.load(_FactoryDefaults, argv=["--n", "${len(xs) + d.z}"], env={}).n == 4  # 1 + 3

    def test_index_keys_over_an_empty_default_spell_the_list(self, loader: ConfargLoader) -> None:
        """An empty list is no base: ``APP_EMPTY__0`` and ``--empty.0`` build the list, as over nothing."""
        by_argv = loader.load(_FactoryDefaults, argv=["--empty.0", "5", "--empty.1", "6"], env={})
        env = {"APP_EMPTY__0": "5", "APP_EMPTY__1": "6"}
        by_env = loader.load(_FactoryDefaults, argv=[], env=env, env_prefix="APP_")
        assert by_argv.empty == by_env.empty == [5, 6]


@dataclass
class _InstPart:
    a: int = 1
    p: int = 2


@dataclass
class _InstBase:
    p: int = 2


@dataclass
class _InstDerived(_InstBase):
    extra: int = 0


@dataclass
class _InstSqlite:
    path: str = "db.sqlite"
    timeout: int = 5


@dataclass
class _InstPostgres:
    host: str
    port: int = 5432


@dataclass
class _InstHolder:
    db: _InstSqlite | _InstPostgres = dataclasses_field(default_factory=_InstSqlite)


@dataclass
class _InstJob:
    name: str


@dataclass
class _InstDoubler:
    n: int = 1
    m: int = 0

    def __post_init__(self) -> None:
        self.n *= 2


class _InstGreeter(Protocol):
    name: str

    def greet(self) -> str: ...


@dataclass
class _InstHello:
    name: str = "world"

    def greet(self) -> str:
        return f"hello {self.name}"


@dataclass
class _InstanceDefaults:
    """Struct instance defaults, laid as the base layer (FEAT-39)."""

    sub: _InstPart = dataclasses_field(default_factory=lambda: _InstPart(a=10, p=5))
    base: _InstBase = dataclasses_field(default_factory=lambda: _InstDerived(extra=3))
    db: _InstSqlite | _InstPostgres = dataclasses_field(default_factory=lambda: _InstSqlite(timeout=30))
    pg: _InstSqlite | _InstPostgres = dataclasses_field(default_factory=lambda: _InstPostgres("prod"))
    holder: _InstHolder = dataclasses_field(default_factory=lambda: _InstHolder(_InstSqlite(timeout=30)))
    named: dict[str, _InstSqlite | _InstPostgres] = dataclasses_field(
        default_factory=lambda: {"k": _InstSqlite(timeout=30)},
    )
    job: _InstJob | dict[str, str] = dataclasses_field(default_factory=lambda: _InstJob("x"))
    dbl: _InstDoubler = dataclasses_field(default_factory=lambda: _InstDoubler(3))
    greeter: _InstGreeter = dataclasses_field(default_factory=_InstHello)
    label: str = ""


class TestAnInstanceDefaultIsTheBaseLayerContract:
    """A struct instance default is the layer below every source, on every front-end and channel (FEAT-39)."""

    def test_a_field_refines_it(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A flag, a variable and a file each set ``p`` over the instance's ``a=10``."""
        expected = _InstPart(a=10, p=7)
        assert loader.load(_InstanceDefaults, argv=["--sub.p", "7"], env={}).sub == expected
        assert loader.load(_InstanceDefaults, argv=[], env={"APP_SUB__P": "7"}, env_prefix="APP_").sub == expected
        config = ["--config", str(tmp_yaml("sub: {p: 7}\n"))]
        assert loader.load(_InstanceDefaults, argv=config, env={}).sub == expected

    def test_an_expression_reads_it(self, loader: ConfargLoader) -> None:
        """``${sub.a}`` reads the instance's value, no source naming ``sub``."""
        assert loader.load(_InstanceDefaults, argv=["--label", "a=${sub.a}"], env={}).label == "a=10"

    def test_a_delete_falls_back_to_the_class_default_over_a_file_too(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--sub.p-`` removes the file's ``p`` and the instance's alike: ``_InstPart``'s own ``p``."""
        expected = _InstPart(a=10, p=2)
        assert loader.load(_InstanceDefaults, argv=["--sub.p-"], env={}).sub == expected
        config = ["--config", str(tmp_yaml("sub: {p: 3}\n"))]
        assert loader.load(_InstanceDefaults, argv=[*config, "--sub.p-"], env={}).sub == expected
        by_env = loader.load(_InstanceDefaults, argv=config, env={"APP_SUB__P-": ""}, env_prefix="APP_")
        assert by_env.sub == expected

    def test_a_refined_instance_runs_its_post_init_again(self, loader: ConfargLoader) -> None:
        """``_InstDoubler(3)`` holds ``n=6``; refined, it is built from ``n=6`` again, as its dump reloads."""
        assert loader.load(_InstanceDefaults, argv=[], env={}).dbl.n == 6
        refined = loader.load(_InstanceDefaults, argv=["--dbl.m", "1"], env={}).dbl
        assert (refined.n, refined.m) == (12, 1)

    def test_a_protocol_fields_instance_is_refined_on_every_channel(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Below a Protocol nothing names, a key is read as below ``Any``, by the class the default is laid with."""
        expected = _InstHello("y")
        assert loader.load(_InstanceDefaults, argv=["--greeter.name", "y"], env={}).greeter == expected
        by_env = loader.load(_InstanceDefaults, argv=[], env={"APP_GREETER__NAME": "y"}, env_prefix="APP_")
        assert by_env.greeter == expected
        config = ["--config", str(tmp_yaml("greeter: {name: y}\n"))]
        assert loader.load(_InstanceDefaults, argv=config, env={}).greeter == expected
        assert loader.load(_InstanceDefaults, argv=["--label", "${greeter.name}"], env={}).label == "world"

    def test_a_key_below_a_protocol_its_class_lacks_is_refused(self, loader: ConfargLoader) -> None:
        """A key the default's class lacks is refused by construction, as below ``Any``."""
        with pytest.raises((ConfargError, SystemExit)):
            loader.load(_InstanceDefaults, argv=["--greeter.surname", "y"], env={})

    def test_a_subclass_instance_keeps_its_class(self, loader: ConfargLoader) -> None:
        """The default is laid with its class key, so ``--base.p 7`` builds ``_InstDerived``."""
        assert loader.load(_InstanceDefaults, argv=["--base.p", "7"], env={}).base == _InstDerived(p=7, extra=3)

    @pytest.mark.parametrize(
        ("argv", "field", "expected"),
        [
            (["--db.path", "x.db"], "db", _InstSqlite("x.db", 30)),
            (["--db.host", "h"], "db", _InstPostgres("h")),
            (["--pg.port", "1"], "pg", _InstPostgres("prod", 1)),
            (["--holder.db.path", "x.db"], "holder", _InstHolder(_InstSqlite("x.db", 30))),
            (["--holder.db.host", "h"], "holder", _InstHolder(_InstPostgres("h"))),
            (["--named.k.path", "x.db"], "named", {"k": _InstSqlite("x.db", 30)}),
            (["--named.k.host", "h"], "named", {"k": _InstPostgres("h")}),
            (["--job.name", "y"], "job", _InstJob("y")),
            (["--job.a", "b"], "job", {"a": "b"}),
        ],
        ids=[
            "refines-its-variant",
            "keys-pick-another",
            "a-required-field-it-holds-counts",
            "below-an-instance-refines-its-variant",
            "below-an-instance-keys-pick-another",
            "in-a-dict-refines-its-variant",
            "in-a-dict-keys-pick-another",
            "beside-a-dict-refines-its-variant",
            "beside-a-dict-keys-pick-the-dict",
        ],
    )
    def test_a_unions_default_is_the_base_of_its_variant(
        self,
        loader: ConfargLoader,
        argv: list[str],
        field: str,
        expected: object,
    ) -> None:
        """Keys the default's variant takes refine it; keys picking another variant replace it."""
        assert getattr(loader.load(_InstanceDefaults, argv=argv, env={}), field) == expected

    def test_a_unions_empty_node_is_its_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file's ``{}`` writes no key: the default's class decides, even where ``{}`` alone builds the other."""
        config = ["--config", str(tmp_yaml("db: {}\npg: {}\n"))]
        built = loader.load(_InstanceDefaults, argv=config, env={})
        assert (built.db, built.pg) == (_InstSqlite(timeout=30), _InstPostgres("prod"))

    def test_a_unions_default_is_back_once_every_written_key_is_deleted(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--pg.path-`` over a file's ``pg: {path: x}`` leaves no key written: ``_InstPostgres("prod")``."""
        config = ["--config", str(tmp_yaml("pg: {path: x}\n"))]
        assert loader.load(_InstanceDefaults, argv=[*config, "--pg.path-"], env={}).pg == _InstPostgres("prod")


@dataclass
class _DeletedInner:
    v: int = 0


@dataclass
class _DeletedA:
    x: int


@dataclass
class _DeletedB:
    x: int
    y: int = 5


@dataclass
class _DeletedB2:
    x: int
    y: int = 6


@dataclass
class _DictOrStruct:
    """Unions whose struct match a key delete must not turn (BUG-371)."""

    d: dict[str, int] | _DeletedInner
    s: _DeletedA | _DeletedB = dataclasses_field(default_factory=lambda: _DeletedA(0))
    tied: _DeletedB | _DeletedB2 | None = None


@dataclass
class _DeletedSqlite:
    path: str


@dataclass
class _DeletedPostgres:
    host: str
    port: int


@dataclass
class _DeletedSub:
    p: int = 0


@dataclass
class _DeletedSubX(_DeletedSub):
    q: int = 0


@dataclass
class _SwitchesVariant:
    """Unions a delete leaves no variant holding the keys below of, and fields beside them (BUG-371)."""

    db: _DeletedSqlite | _DeletedPostgres = dataclasses_field(default_factory=lambda: _DeletedSqlite("p"))
    sub: _DeletedSub = dataclasses_field(default_factory=_DeletedSub)
    bare: _DeletedSqlite | _DeletedPostgres | None = None


@dataclass
class _UnionDictDefaults:
    """A dict default at unions with a dict variant, the base layer below every source (BUG-371)."""

    d: dict[str, int] | _DeletedInner = dataclasses_field(default_factory=lambda: {"a": 1, "b": 2})
    n: dict[str, int] | int = dataclasses_field(default_factory=lambda: {"a": 1, "b": 2})


class TestAKeyDeleteKeepsTheUnionsVariantContract:
    """A key a delete removed after a layer set it still counts for the union's struct match (BUG-371)."""

    @pytest.mark.parametrize(
        ("text", "argv", "env", "expected"),
        [
            pytest.param("d: {a: 1}\n", ["--d.a-"], {"APP_D__A-": ""}, {}, id="emptied"),
            pytest.param("d: {a: 1, v: 2}\n", ["--d.a-"], {"APP_D__A-": ""}, {"v": 2}, id="left-a-field-name"),
            pytest.param("d: {v: 1}\n", ["--d.v-"], {"APP_D__V-": ""}, _DeletedInner(), id="struct-below"),
            pytest.param("d: {v: 1}\n", ["--d.zz-"], {"APP_D__ZZ-": ""}, _DeletedInner(1), id="unmet-counts-nothing"),
        ],
    )
    def test_a_dict_or_struct_union_builds_the_variant_below(  # noqa: PLR0913, PLR0917  # the cases' four columns
        self,
        loader: ConfargLoader,
        tmp_yaml,
        text: str,
        argv: list[str],
        env: dict[str, str],
        expected: Any,
    ) -> None:
        """A dict below stays a dict, a struct below stays the struct, by a flag and a variable alike."""
        config = ["--config", str(tmp_yaml(text))]
        by_argv = loader.load(_DictOrStruct, argv=[*config, *argv], env={})
        by_env = loader.load(_DictOrStruct, argv=config, env=env, env_prefix="APP_")
        assert by_argv.d == by_env.d == expected
        assert type(by_argv.d) is type(by_env.d) is type(expected)

    def test_a_struct_union_keeps_the_struct_below(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--s.y-`` over a file's ``{x: 1, y: 2}``, which builds ``B``, falls back to ``B``'s ``y``."""
        config = ["--config", str(tmp_yaml("d: {}\ns: {x: 1, y: 2}\n"))]
        assert loader.load(_DictOrStruct, argv=[*config, "--s.y-"], env={}).s == _DeletedB(1, 5)

    def test_a_tie_names_the_deleted_keys(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Two structs holding the deleted key both still match it: the refusal says it was deleted."""
        config = ["--config", str(tmp_yaml("d: {}\ntied: {x: 1, y: 2}\n"))]
        with pytest.raises(AmbiguousUnionError, match=r"Provided fields: \['x'\]; deleted: \['y'\]"):
            loader.load(_DictOrStruct, argv=[*config, "--tied.y-"], env={})

    def test_a_deleted_tag_removes_only_the_tag(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``--d.class-`` leaves the keys beside the tag to the struct match, which reads ``{v: 1}`` as the struct."""
        tag = dotted_name(_DeletedInner)
        config = ["--config", str(tmp_yaml(f"d: {{class: {tag}, v: 1}}\n"))]
        assert loader.load(_DictOrStruct, argv=[*config, "--d.class-"], env={}).d == _DeletedInner(1)

    @pytest.mark.parametrize("field", ["d", "n"])
    def test_a_deleted_key_stays_gone_from_a_union_default(self, loader: ConfargLoader, tmp_yaml, field: str) -> None:
        """``--d.a-`` removes the file's ``a`` and the default's alike, as at a lone dict."""
        config = ["--config", str(tmp_yaml(f"{field}: {{a: 5}}\n"))]
        assert getattr(loader.load(_UnionDictDefaults, argv=[f"--{field}.a-"], env={}), field) == {"b": 2}
        assert getattr(loader.load(_UnionDictDefaults, argv=[*config, f"--{field}.a-"], env={}), field) == {"b": 2}

    def test_a_written_empty_dict_stays_written(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file's ``{}`` a delete misses in stays set: ``{}`` at a lone dict, the struct ``{}`` builds at a union."""
        config = ["--config", str(tmp_yaml("req: {}\n"))]
        assert loader.load(_EmptiedDicts, argv=[*config, "--req.a-"], env={}).req == {}
        config = ["--config", str(tmp_yaml("d: {}\n"))]
        assert loader.load(_DictOrStruct, argv=[*config, "--d.a-"], env={}).d == _DeletedInner()

    def test_a_default_emptied_by_its_deletes_stays_a_dict(self, loader: ConfargLoader) -> None:
        """Every key of the default deleted, the field holds ``{}``, not the struct ``{}`` reads as alone."""
        built = loader.load(_UnionDictDefaults, argv=["--d.a-", "--d.b-"], env={})
        assert built.d == {}

    def test_deleting_the_keys_below_switches_the_variant(self, loader: ConfargLoader, tmp_yaml) -> None:
        """No variant holds ``host``, ``port`` and ``path``: the keys written decide, ``--db.path x`` the struct."""
        config = ["--config", str(tmp_yaml("db: {host: h, port: 1}\n"))]
        argv = [*config, "--db.host-", "--db.port-", "--db.path", "x"]
        assert loader.load(_SwitchesVariant, argv=argv, env={}).db == _DeletedSqlite("x")

    def test_a_deleted_required_field_is_no_variant_left(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``host`` and ``port`` deleted, ``_DeletedPostgres`` builds nothing: the union refuses ``{}`` as written."""
        config = ["--config", str(tmp_yaml("bare: {host: h, port: 1}\n"))]
        with pytest.raises(TypeCoercionError, match=r"Cannot coerce dict \{\} to _DeletedSqlite \| _DeletedPostgres"):
            loader.load(_SwitchesVariant, argv=[*config, "--bare.host-", "--bare.port-"], env={})

    def test_every_key_deleted_falls_back_to_the_instance_default(self, loader: ConfargLoader, tmp_yaml) -> None:
        """No variant left of what the file wrote, the default ``_DeletedSqlite("p")`` is the base (FEAT-39)."""
        config = ["--config", str(tmp_yaml("db: {host: h, port: 1}\n"))]
        built = loader.load(_SwitchesVariant, argv=[*config, "--db.host-", "--db.port-"], env={})
        assert built.db == _DeletedSqlite("p")

    def test_a_struct_fields_deleted_tag_builds_the_declared_class(self, loader: ConfargLoader, tmp_yaml) -> None:
        """At a struct the class key replaces what lies below: ``--sub.class-`` leaves the field's own default."""
        tag = dotted_name(_DeletedSubX)
        config = ["--config", str(tmp_yaml(f"sub: {{class: {tag}, p: 3, q: 4}}\n"))]
        assert loader.load(_SwitchesVariant, argv=[*config, "--sub.class-"], env={}).sub == _DeletedSub()

    def test_a_delete_twice_over_a_written_empty_dict_counts_nothing(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``APP_D__A-`` and ``--d.a-`` both miss in the file's ``{}``: the struct ``{}`` builds, as for one."""
        config = ["--config", str(tmp_yaml("d: {}\n"))]
        built = loader.load(_DictOrStruct, argv=[*config, "--d.a-"], env={"APP_D__A-": ""}, env_prefix="APP_")
        assert built.d == _DeletedInner()

    def test_a_delete_missing_in_its_sources_own_empty_dict_keeps_it(self, loader: ConfargLoader) -> None:
        """``--req '{}' --req.a-`` builds ``{}``, as a file's ``{}`` below ``--req.a-`` does."""
        assert loader.load(_EmptiedDicts, argv=["--req", "{}", "--req.a-"], env={}).req == {}


@dataclass
class _PatchesAnExpressionsDict:
    """Dict-holding fields an expression sets, a delete patching them (BUG-371)."""

    src: dict[str, Any] = dataclasses_field(default_factory=dict)
    d: dict[str, int] = dataclasses_field(default_factory=lambda: {"q": 1})
    u: dict[str, int] | _DeletedInner = dataclasses_field(default_factory=lambda: {"q": 1})


class TestAKeyDeleteOverAnExpressionsDictContract:
    """A delete patching the dict an expression resolves to reads as one over a file's (BUG-371)."""

    @pytest.mark.parametrize(("field", "expected"), [("d", {}), ("u", _DeletedInner())])
    def test_a_delete_of_an_absent_key_deletes_nothing(
        self,
        loader: ConfargLoader,
        tmp_yaml,
        field: str,
        expected: Any,
    ) -> None:
        """``${src}`` resolving to ``{}`` set the field: ``--d.a-`` deletes nothing, and ``{}`` reads as written."""
        config = ["--config", str(tmp_yaml(f"{field}: ${{src}}\n"))]
        built = getattr(loader.load(_PatchesAnExpressionsDict, argv=[*config, f"--{field}.a-"], env={}), field)
        assert built == expected
        assert type(built) is type(expected)

    def test_a_union_keeps_the_variant_the_expression_built(self, loader: ConfargLoader, tmp_yaml) -> None:
        """``${src}`` resolving to ``{a: 1}`` builds the dict: deleting ``a`` leaves the dict ``{}``."""
        config = ["--config", str(tmp_yaml("src: {a: 1}\nu: ${src}\n"))]
        assert loader.load(_PatchesAnExpressionsDict, argv=[*config, "--u.a-"], env={}).u == {}
