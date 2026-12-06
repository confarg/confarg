# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for error handling: exception hierarchy, missing fields, coercion errors, unknown args."""

from __future__ import annotations

import enum
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, NewType, Optional
from uuid import UUID

if TYPE_CHECKING:
    from pathlib import Path

    from tests._loaders import ConfargLoader

import re
import subprocess
import sys
import textwrap

import pytest

import confarg
from confarg._merge import ListOp
from confarg._types import _spell_type
from confarg.exceptions import ConfargWarning
from tests.conftest import (
    AppConfig,
    Color,
    Flat,
    WithDefaults,
    make_target,
)


class Point(NamedTuple):
    """Two-field namedtuple, for the container-rejects-a-token messages."""

    x: int
    y: int


def shout(text: str = "hi") -> str:
    """Callable target, for the bind-rejects-a-token message."""
    return text.upper()


# ---------------------------------------------------------------------------
# Exception hierarchy
# ---------------------------------------------------------------------------


class TestExceptionHierarchy:
    """Exception types and their inheritance."""

    def test_confarg_error_is_base(self) -> None:
        """All confarg exceptions inherit from ConfargError."""
        assert issubclass(confarg.exceptions.MissingFieldError, confarg.exceptions.ConfargError)
        assert issubclass(confarg.exceptions.SymbolImportError, confarg.exceptions.ConfargError)
        assert issubclass(confarg.exceptions.TypeCoercionError, confarg.exceptions.ConfargError)
        assert issubclass(confarg.exceptions.InvalidConfigFileError, confarg.exceptions.ConfargError)
        assert issubclass(confarg.exceptions.UnknownArgumentError, confarg.exceptions.ConfargError)
        assert issubclass(confarg.exceptions.AmbiguousUnionError, confarg.exceptions.ConfargError)

    def test_confarg_error_is_exception(self) -> None:
        """ConfargError inherits from Exception."""
        assert issubclass(confarg.exceptions.ConfargError, Exception)


# ---------------------------------------------------------------------------
# Unknown fields
# ---------------------------------------------------------------------------


@dataclass
class Named:
    """One-field struct, for the unknown-field messages."""

    name: str = ""


class TestUnknownFields:
    """The keys a struct declares no field for are listed as a file spells them."""

    WithNamed = make_target("one", Named, default_factory=Named)

    def test_keys_of_different_types_are_listed_together(self) -> None:
        """A YAML integer key beside a string key is refused by name, not with a raw ``TypeError``."""
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=re.escape("Unknown field(s) ['1', 'x'] for Named"),
        ):
            confarg.build(self.WithNamed, {"one": {1: "a", "x": "b"}})

    def test_a_list_op_is_listed_by_the_key_a_file_writes(self) -> None:
        """``one: {__append__: [1], bogus: 2}`` names ``__append__`` as written, beside the other key."""
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=re.escape("Unknown field(s) ['__append__', 'bogus'] for Named"),
        ):
            confarg.build(self.WithNamed, {"one": {ListOp.APPEND: [1], "bogus": 2}})


# ---------------------------------------------------------------------------
# Missing required fields
# ---------------------------------------------------------------------------


class TestMissingFields:
    """Errors when required fields are not provided."""

    def test_missing_all_required(self, loader: ConfargLoader) -> None:
        """Flat has no defaults; omitting all fields raises one MissingFieldError per field, in a group (FEAT-5)."""
        with pytest.raises(confarg.exceptions.ConfargErrorGroup) as caught:
            loader.load(Flat, argv=[], env={})
        missing = caught.value.exceptions
        assert all(isinstance(e, confarg.exceptions.MissingFieldError) for e in missing)
        assert [e.args[0] for e in missing] == [("name",), ("count",), ("rate",), ("verbose",)]

    def test_missing_one_required(self, loader: ConfargLoader) -> None:
        """Omitting one required field raises MissingFieldError."""
        with pytest.raises(confarg.exceptions.MissingFieldError):
            loader.load(
                Flat,
                argv=["--name", "x", "--rate", "1.0", "--verbose", "true"],
                env={},
            )

    def test_missing_nested_required(self, loader: ConfargLoader) -> None:
        """Omitting required nested fields raises MissingFieldError."""
        with pytest.raises(confarg.exceptions.MissingFieldError):
            loader.load(AppConfig, argv=[], env={})

    def test_error_message_contains_field_name(self, loader: ConfargLoader) -> None:
        """MissingFieldError message mentions the missing field."""
        with pytest.raises(confarg.exceptions.MissingFieldError, match="count"):
            loader.load(
                Flat,
                argv=["--name", "x", "--rate", "1.0", "--verbose", "true"],
                env={},
            )

    def test_scalar_target_missing_value_message(self) -> None:
        """MissingFieldError for scalar targets does not mention positional arguments."""
        with pytest.raises(confarg.exceptions.MissingFieldError) as exc_info:
            confarg.build(int, {})
        msg = str(exc_info.value)
        assert "positional" not in msg
        assert "cli" in msg.lower()
        assert "env" in msg.lower()
        assert "config" in msg

    @pytest.mark.parametrize(
        ("target", "data", "error", "path"),
        [
            pytest.param(
                dict[str, Flat],
                {"x": {"name": "a"}},
                confarg.exceptions.ConfargErrorGroup,  # count, rate and verbose
                "x.count",
                id="dict",
            ),
            pytest.param(dict[str, int], {"x": "no"}, confarg.exceptions.TypeCoercionError, "x", id="dict-value"),
            pytest.param(Point, {"x": 1, "y": "no"}, confarg.exceptions.TypeCoercionError, "y", id="namedtuple"),
        ],
    )
    def test_path_below_a_collection_root_has_no_leading_dot(
        self,
        target: Any,
        data: Any,
        error: type[Exception],
        path: str,
    ) -> None:
        """A field below a dict or namedtuple target is named by its own path, as one below a dataclass is."""
        with pytest.raises(error) as caught:
            confarg.build(target, {"__root__": data})
        assert f"'{path}'" in str(caught.value)  # a group's own message is its count alone


# ---------------------------------------------------------------------------
# Type coercion errors
# ---------------------------------------------------------------------------


@dataclass
class _DefaultPair:
    t: tuple[int, int] = (1, 2)


@dataclass
class _NestedDefaultPair:
    a: _DefaultPair


class TestTypeCoercionErrors:
    """Errors when a value cannot be coerced to the target type."""

    def test_index_patch_on_a_default_tuple_names_its_whole_path(self) -> None:
        """An out-of-range patch on a nested default tuple names ``a.t``, not the bare field ``t``."""
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=r"tuple\[int, int\] at 'a\.t': index 5 out of range",
        ):
            confarg.build(_NestedDefaultPair, {"a": {"t": {"5": 9}}})

    def test_int_coercion_failure(self, loader: ConfargLoader) -> None:
        """Non-numeric string for int field raises TypeCoercionError."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            loader.load(
                Flat,
                argv=["--name", "x", "--count", "notanumber", "--rate", "0", "--verbose", "true"],
                env={},
            )

    def test_float_coercion_failure(self, loader: ConfargLoader) -> None:
        """Non-numeric string for float field raises TypeCoercionError."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            loader.load(
                Flat,
                argv=["--name", "x", "--count", "1", "--rate", "notafloat", "--verbose", "true"],
                env={},
            )

    def test_bool_coercion_failure_from_env(self, loader: ConfargLoader) -> None:
        """Unrecognized string for bool from env raises TypeCoercionError."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            loader.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": "maybe"}, env_prefix="MYAPP_")

    def test_literal_invalid_value(self) -> None:
        """Invalid Literal value raises an error — vanilla only.

        CLI integrations validate choices at parse time (raising framework-level
        errors); vanilla validates at coercion time (raising ConfargError).
        """
        WithLiteral = make_target("mode", Literal["fast", "slow"], default="fast")
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(WithLiteral, argv=["--mode", "invalid"], env={})

    def test_enum_invalid_value(self) -> None:
        """Invalid enum value raises TypeCoercionError — vanilla only.

        CLI integrations validate choices at parse time (raising framework-level
        errors); vanilla validates at coercion time (raising TypeCoercionError).
        """
        WithEnum = make_target("color", Color, default=Color.RED)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=r"Valid members:.*RED.*GREEN.*BLUE"):
            confarg.load(WithEnum, argv=["--color", "purple"], env={})

    def test_optional_int_null_string_hints_none_sentinel_cli(self, loader: ConfargLoader) -> None:
        """TypeCoercionError for Optional[int] hints to use 'none' or 'null'."""
        WithOpt = make_target("value", int | None, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=r"'none' or 'null'"):
            loader.load(WithOpt, argv=["--value", "blah"], env={})

    def test_optional_int_null_string_hints_none_sentinel_env(self, loader: ConfargLoader) -> None:
        """TypeCoercionError for Optional[int] from env hints to use 'none' or 'null'."""
        WithOpt = make_target("value", int | None, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=r"'none' or 'null'"):
            loader.load(WithOpt, argv=[], env={"MYAPP_VALUE": "blah"}, env_prefix="MYAPP_")


@dataclass
class Inner:
    """Struct with an int field, for an error reported below an optional field."""

    q: int = 0


@dataclass
class Required:
    """Struct with a required field, for a missing field below an optional field."""

    r: int


class TestOptionalReportsItsVariantsError:
    """An ``X | None`` field fails as an ``X`` field does, the remedy added only for a token (BUG-159)."""

    @staticmethod
    def _failure(fn: Callable[[], object]) -> confarg.exceptions.ConfargError:
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            fn()
        return excinfo.value

    @pytest.mark.parametrize(
        ("annotation", "value"),
        [
            (Inner, {"q": "notint"}),
            (Required, {}),
            (list[int], [1, "x"]),
            (list[int], ["x"]),
            (tuple[int, int], [1, "x"]),
            (Callable[[], int], {"fn": "builtins.len"}),
            (int, "none"),
        ],
        ids=[
            "struct-field",
            "missing-field",
            "list-item",
            "one-item-list",
            "tuple-item",
            "callable-spec",
            "file-string",
        ],
    )
    def test_a_value_no_none_word_reads_fails_as_the_variant(self, annotation: Any, value: Any) -> None:
        """A dict, a list or a file's string could not have meant None: no remedy, nothing hidden."""
        plain = self._failure(lambda: confarg.build(make_target("value", annotation), {"value": value}))
        optional = self._failure(
            lambda: confarg.build(make_target("value", annotation | None, default=None), {"value": value}),
        )
        assert (type(optional), str(optional)) == (type(plain), str(plain))

    @pytest.mark.parametrize(
        ("annotation", "token"),
        [
            (int, "abc"),
            (int, ""),
            (Inner, "abc"),
            (list[int], "x"),
            (Callable[[], int], "builtins.len"),
        ],
        ids=["int", "empty", "struct", "list-item", "callable-shorthand"],
    )
    def test_a_token_fails_as_the_variant_with_the_none_remedy(
        self,
        loader: ConfargLoader,
        annotation: Any,
        token: str,
    ) -> None:
        """A token is where a none word is read, so the variant's own error gains the remedy."""
        env = {"MYAPP_VALUE": token}
        plain = self._failure(
            lambda: loader.load(make_target("value", annotation), argv=[], env=env, env_prefix="MYAPP_"),
        )
        optional = self._failure(
            lambda: loader.load(
                make_target("value", annotation | None, default=None),
                argv=[],
                env=env,
                env_prefix="MYAPP_",
            ),
        )
        assert type(optional) is type(plain)
        assert str(optional) == f"{str(plain).removesuffix('.')}. To set this field to None, pass 'none' or 'null'."

    @pytest.mark.parametrize(
        ("argv", "remedy"),
        [(["--value", "x"], True), (["--value", "1", "--value", "x"], False), (["--value.json", '["x"]'], False)],
        ids=["lone-token", "two-tokens", "json-list"],
    )
    def test_a_lone_run_at_an_optional_sequence_gains_the_remedy(
        self,
        loader: ConfargLoader,
        argv: list[str],
        remedy: bool,  # noqa: FBT001  # a parametrized expectation
    ) -> None:
        """``--value x`` could have been ``--value none``, which nulls the list: its one item's error says so."""
        target = make_target("value", list[int] | None, default=None)
        error = self._failure(lambda: loader.load(target, argv=argv, env={}))
        assert str(error).endswith("To set this field to None, pass 'none' or 'null'.") is remedy


class TestUnionWithNoneOffersTheRemedyOnlyToAToken:
    """A union of several variants and ``None`` adds the none-word remedy as ``X | None`` does (BUG-162).

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
    """

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("none", "Cannot coerce str 'none' to int | float | None at 'value'"),
            ("abc", "Cannot coerce str 'abc' to int | float | None at 'value'"),
            ([1, 2], "Cannot coerce list [1, 2] to int | float | None at 'value'"),
            ({"a": 1}, "Cannot coerce dict {'a': 1} to int | float | None at 'value'"),
        ],
        ids=["file-none-word", "file-string", "list", "dict"],
    )
    def test_a_value_no_none_word_reads_gets_no_remedy(self, value: object, expected: str) -> None:
        """A file's string, a list or a dict could not have meant None: the remedy would mislead."""
        Target = make_target("value", int | float | None, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.build(Target, {"value": value})
        assert str(excinfo.value) == expected

    def test_a_token_gets_the_remedy(self, loader: ConfargLoader) -> None:
        """A token is where a none word is read, so its refusal says how to pass None."""
        Target = make_target("value", int | float | None, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            loader.load(Target, argv=["--value", "abc"], env={})
        assert str(excinfo.value) == (
            "Cannot coerce str 'abc' to int | float | None at 'value'."
            " To set this field to None, pass 'none' or 'null'."
        )


@dataclass
class _Feat46Opts:
    level: int = 0


@dataclass
class _Feat46A:
    a: int = 0


@dataclass
class _Feat46B:
    b: int


@dataclass
class _Feat46NeedsA:
    a: int


class _Feat46Base:
    """A class a ``type[X]`` variant is bounded by."""


class _Feat46Factory:
    """A class a ``Callable[[], int]`` would call as a factory, whose instances are no int."""


class TestAUnionRefusalNamesEachVariantsReason:
    """A union's refusal gives each variant's reason on a line of its own, where it says more than the union (FEAT-46).

    Each variant's reason was computed and dropped as the walk tried the next variant, so the
    refusal named the field and the union and never why: a typo'd import, an Enum's members, a
    field a struct variant does not declare. A variant that only says the value is no value of
    its type, or of its shape, has no line.
    """

    @staticmethod
    def _refusal(target: Any, data: dict[str, Any]) -> str:
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            confarg.build(target, data)
        return str(excinfo.value)

    def test_an_enum_variant_names_its_members(self) -> None:
        """``int`` and the ``Literal`` say only "not one"; the enum lists what it takes."""
        Target = make_target("c", int | Color | Literal["a", "b"], default=0)
        assert self._refusal(Target, {"c": "x"}) == (
            "Cannot coerce str 'x' to int | Color | Literal['a', 'b'] at 'c':\n"
            "  Color: valid members 'RED' ('red'), 'GREEN' ('green'), 'BLUE' ('blue')"
        )

    def test_a_callable_variant_names_the_import_that_failed(self) -> None:
        """A struct variant cannot take a string, so only the Callable's reason is given."""
        Target = make_target("f", Callable | _Feat46Opts, default=None)
        assert self._refusal(Target, {"f": "os.dubble"}) == (
            "Cannot coerce str 'os.dubble' to Callable | _Feat46Opts at 'f':\n"
            "  Callable: cannot import 'os.dubble': module 'os' has no attribute 'dubble'"
        )

    def test_a_type_variant_names_its_bound(self) -> None:
        """A class outside the ``type[X]`` bound is named, with the bound."""
        Target = make_target("t", type[_Feat46Base] | int, default=0)
        assert self._refusal(Target, {"t": "builtins.str"}) == (
            f"Cannot coerce str 'builtins.str' to type[_Feat46Base] | int at 't':\n"
            f"  type[_Feat46Base]: class 'builtins.str' is not a subclass of {__name__}._Feat46Base"
        )

    def test_a_registered_leaf_gives_its_own_reason(self) -> None:
        """A registered leaf's refusal says what it is read from; the list and the int say nothing more."""
        Target = make_target("u", datetime | list[int] | int, default=0)
        assert self._refusal(Target, {"u": "notadate"}) == (
            "Cannot coerce str 'notadate' to datetime | list[int] | int at 'u':\n"
            "  datetime: a datetime is ISO 8601 text, such as '2021-02-03T10:20:30+02:00'"
        )

    def test_a_refusal_inside_the_value_is_given_whole(self) -> None:
        """The list takes the list and refuses its element, which names where; the scalars refuse its shape."""
        Target = make_target("u", datetime | list[int] | int, default=0)
        assert self._refusal(Target, {"u": ["x"]}) == (
            "Cannot coerce list ['x'] to datetime | list[int] | int at 'u':\n"
            "  list[int]: cannot coerce str 'x' to int at 'u[0]'"
        )

    def test_struct_variants_name_the_fields_they_refuse(self) -> None:
        """Every rung keeps its variants' reasons: a struct names the fields it does not declare."""
        Target = make_target("v", _Feat46A | _Feat46B | None, default=None)
        assert self._refusal(Target, {"v": {"c": 1}}) == (
            "Cannot coerce dict {'c': 1} to _Feat46A | _Feat46B | None at 'v':\n"
            "  _Feat46A: unknown field(s) ['c']. Valid fields: ['a']\n"
            "  _Feat46B: unknown field(s) ['c']. Valid fields: ['b']"
        )

    def test_a_struct_variant_names_the_field_it_misses(self) -> None:
        """A missing field is a reason, without the flag a remedy would name under a prefix only load() knows."""
        Target = make_target("v", _Feat46NeedsA | _Feat46B, default=None)
        assert self._refusal(Target, {"v": {}}) == (
            "Cannot coerce dict {} to _Feat46NeedsA | _Feat46B at 'v':\n"
            "  _Feat46NeedsA: missing required field 'v.a' of type int\n"
            "  _Feat46B: missing required field 'v.b' of type int"
        )

    def test_a_dict_variant_names_the_key_it_refuses(self) -> None:
        """A tag-spelled key a dict variant reads as data and refuses is named (BUG-276)."""
        Target = make_target("ud", int | dict[int, str], default=0)
        assert self._refusal(Target, {"ud": {"class": "x"}}) == (
            "Cannot coerce dict {'class': 'x'} to int | dict[int, str] at 'ud':\n"
            "  dict[int, str]: key 'class' is no int"
        )

    def test_a_branch_confarg_reads_nothing_as_has_its_line(self, loader: ConfargLoader) -> None:
        """``bytes`` is skipped, which its line says, as every reason is said."""
        Target = make_target("by", int | bytes, default=0)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            loader.load(Target, argv=["--by", "abc"], env={})
        assert str(excinfo.value) == (
            "Cannot coerce str 'abc' to int | bytes at 'by':\n  bytes: no leaf type confarg reads"
        )

    def test_the_none_remedy_closes_the_lines(self, loader: ConfargLoader) -> None:
        """A token's none-word remedy comes after the reasons, on a line of its own, on every front-end."""
        Target = make_target("c", int | Color | None, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            loader.load(Target, argv=["--c", "x"], env={})
        assert str(excinfo.value) == (
            "Cannot coerce str 'x' to int | Color | None at 'c':\n"
            "  Color: valid members 'RED' ('red'), 'GREEN' ('green'), 'BLUE' ('blue')\n"
            "To set this field to None, pass 'none' or 'null'."
        )

    def test_no_line_leaves_the_one_line_refusal(self) -> None:
        """Where every variant says only "not one", the refusal is the one line it was."""
        Target = make_target("n", int | float, default=0)
        assert self._refusal(Target, {"n": "abc"}) == "Cannot coerce str 'abc' to int | float at 'n'"

    @pytest.mark.parametrize(
        ("field_type", "value"),
        [
            pytest.param(tuple[int, int] | tuple[str, str, str], [1, 2, 3, 4], id="tuple-length"),
            pytest.param(Point | int, [1, 2, 3], id="namedtuple-length"),
            pytest.param(list[int] | int, {"b": 1}, id="keys-not-indices"),
            pytest.param(Callable | int, 1.5, id="callable-shape"),
        ],
    )
    def test_a_sequence_or_callable_refusing_the_shape_has_no_line(self, field_type: Any, value: Any) -> None:
        """A length, keys naming no position or a value neither text nor a dict are the value's shape."""
        Target = make_target("v", field_type, default=None)
        refusal = self._refusal(Target, {"v": value})
        assert "\n" not in refusal
        assert refusal.startswith(f"Cannot coerce {type(value).__name__} {value!r} to ")

    def test_a_leaf_built_from_fields_has_no_line_for_a_dict(self) -> None:
        """A registered leaf a tag opens is still read from one value: a dict without the tag is no shape of it."""
        Target = make_target("v", UUID | _Feat46Opts, default=None)
        assert self._refusal(Target, {"v": {"b": 1}}) == (
            "Cannot coerce dict {'b': 1} to UUID | _Feat46Opts at 'v':\n"
            "  _Feat46Opts: unknown field(s) ['b']. Valid fields: ['level']"
        )

    @pytest.mark.parametrize(
        ("field_type", "value", "line"),
        [
            pytest.param(
                type | int,
                "nope.Nothing",
                "type: cannot import 'nope.Nothing': no importable module found in path",
                id="type-import",
            ),
            pytest.param(type | int, "os.path", "type: expected a class, got 'module'", id="type-no-class"),
            pytest.param(
                Callable[[], int] | int,
                f"{__name__}._Feat46Factory",
                f"Callable[[], int]: class '{__name__}._Feat46Factory' would be used as a factory, but its"
                " instances are not int (the Callable's declared return type). To use an instance of"
                f" {__name__}._Feat46Factory as the callable, use the dict form: 'class: {__name__}._Feat46Factory'",
                id="callable-factory",
            ),
            pytest.param(
                Callable | int,
                "math.pi",
                f"Callable: 'math.pi' resolved to {math.pi!r}, which is not callable",
                id="callable-not-callable",
            ),
            pytest.param(
                Callable | int,
                {"b": 1},
                "Callable: a callable dict must specify one of 'bind', 'class', 'call' or 'classfn'",
                id="callable-no-opener",
            ),
        ],
    )
    def test_a_refusal_at_the_unions_own_path_says_its_reason_alone(
        self,
        field_type: Any,
        value: Any,
        line: str,
    ) -> None:
        """A variant's line gives its reason, not its message again: the union's line names the path."""
        Target = make_target("v", field_type, default=None)
        refusal = self._refusal(Target, {"v": value})
        assert refusal.splitlines()[1:] == [f"  {line}"]

    @pytest.mark.parametrize(
        ("field_type", "value", "line"),
        [
            pytest.param(
                list[Color] | int,
                ["red", "purple"],
                "list[Color]: cannot coerce str 'purple' to Color at 'v[1]'. Valid members: 'RED' ('red'),"
                " 'GREEN' ('green'), 'BLUE' ('blue')",
                id="enum-in-a-list",
            ),
            pytest.param(
                list[type] | int,
                ["os.path"],
                "list[type]: cannot coerce 'os.path' at 'v[0]': expected a class, got 'module'",
                id="type-in-a-list",
            ),
            pytest.param(
                dict[str, type] | int,
                {"k": "nope.Nothing"},
                "dict[str, type]: cannot import class 'nope.Nothing' at 'v.k': Cannot import 'nope.Nothing':"
                " no importable module found in path. Use a fully-qualified dotted path, e.g. 'mypackage.MyClass'",
                id="type-in-a-dict",
            ),
        ],
    )
    def test_a_refusal_inside_the_value_says_its_message(self, field_type: Any, value: Any, line: str) -> None:
        """A refusal raised below the union's position gives its whole message, which names where it stands (BUG-329).

        The reason a factory says apart is relative to the position it was raised at, so a
        union's line gave ``list[Color]: valid members ...``, naming neither the value nor
        the position refused.
        """
        Target = make_target("v", field_type, default=None)
        refusal = self._refusal(Target, {"v": value})
        assert refusal.splitlines()[1:] == [f"  {line}"]


@dataclass
class _AmbiguousA:
    a: int = 0


@dataclass
class _AmbiguousB:
    b: int = 0


class TestTheAmbiguityRemedyNamesTheClassPath:
    """An ambiguous union's remedy spells the class key's value as the dotted path it is imported by."""

    def test_the_remedy_is_a_value_the_class_key_takes(self) -> None:
        """The example names the class by its path, which builds the variant: a bare name did not import."""
        Holder = make_target("g", _AmbiguousA | _AmbiguousB)
        with pytest.raises(confarg.exceptions.AmbiguousUnionError) as excinfo:
            confarg.from_dict(Holder, {"g": {}})
        example = f"{__name__}._AmbiguousA"
        assert f"To select a variant add a 'class' key, e.g. 'class': {example!r}." in str(excinfo.value)
        assert confarg.from_dict(Holder, {"g": {"class": example}}).g == _AmbiguousA()


@dataclass
class _Ref101Base:
    a: int = 0


class TestAClassPathIsRefusedInOneWording:
    """A ``type`` field's path, a tag and a ``class:`` spec are read by one reader, each refusal keeping its subject.

    The ``type`` field's reader used to repeat the tag's step for step, in other words: a tag
    naming nothing pointed at ``'mypackage.mymodule.MyClass'``, and one naming a function said
    it "must be a class path" (REF-101).
    """

    #: Each place a class path is read, its field's type, and the data holding *path* there.
    PLACES = (
        pytest.param(type, lambda path: path, "at 'v'", id="type-field"),
        pytest.param(_Ref101Base | None, lambda path: {"class": path}, "from the 'class' key at 'v'", id="tag"),
        pytest.param(Any, lambda path: {"class": path}, "from the 'class' key at 'v'", id="any-spec"),
    )

    @pytest.mark.parametrize(("field_type", "spelled", "subject"), PLACES)
    def test_a_path_naming_nothing(self, field_type: Any, spelled: Callable[[str], Any], subject: str) -> None:
        """Nothing answers to it: the remedy is the full dotted path, as ``dump()`` writes one."""
        Target = make_target("v", field_type, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.build(Target, {"v": spelled("nope.Nothing")})
        assert str(excinfo.value) == (
            f"Cannot import class 'nope.Nothing' {subject}: Cannot import 'nope.Nothing': no importable module"
            " found in path. Use a fully-qualified dotted path, e.g. 'mypackage.MyClass'."
        )

    @pytest.mark.parametrize(("field_type", "spelled", "subject"), PLACES)
    def test_a_path_naming_no_class(self, field_type: Any, spelled: Callable[[str], Any], subject: str) -> None:
        """What it names is no class."""
        Target = make_target("v", field_type, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.build(Target, {"v": spelled("os.path.join")})
        assert str(excinfo.value) == f"Cannot coerce 'os.path.join' {subject}: expected a class, got 'function'."

    @pytest.mark.parametrize(("field_type", "spelled", "subject"), PLACES)
    def test_a_module_that_fails(
        self,
        field_type: Any,
        spelled: Callable[[str], Any],
        subject: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A module on the path fails while it is imported: the import error, naming the module."""
        (tmp_path / "ref101_broken.py").write_text("raise RuntimeError('boom')\n")
        monkeypatch.syspath_prepend(str(tmp_path))
        Target = make_target("v", field_type, default=None)
        with pytest.raises(confarg.exceptions.SymbolImportError) as excinfo:
            confarg.build(Target, {"v": spelled("ref101_broken.Thing")})
        assert str(excinfo.value) == (
            f"Cannot import class 'ref101_broken.Thing' {subject}: Cannot import 'ref101_broken.Thing':"
            " error loading module 'ref101_broken': boom"
        )


class TestUnionWithACarriedBaseFailsAsItsSequenceVariant:
    """A union refusing a base-carrying patch fails as its sequence variant (BUG-200).

    The merge defers a name patch over a list as ``{__base__: base, **patch}``; when no union
    variant takes that dict, the refusal is the sequence variant's own, which names the key it
    cannot place instead of printing the merge's internal base key.

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
    """

    @staticmethod
    def _failure(fn: Callable[[], object]) -> confarg.exceptions.ConfargError:
        with pytest.raises(confarg.exceptions.ConfargError) as excinfo:
            fn()
        return excinfo.value

    @pytest.mark.parametrize(
        ("annotation", "default_factory", "key"),
        [
            (list[int], list, "z"),
            (list[int], list, "*"),
            (tuple[int, int], tuple, "z"),
        ],
        ids=["list-name-key", "list-star-key", "fixed-tuple-name-key"],
    )
    def test_a_patch_over_a_unions_sequence_fails_as_the_sequence_variant(
        self,
        annotation: Any,
        default_factory: Callable[[], Any],
        key: str,
    ) -> None:
        """A key the sequence cannot take is refused naming it, as the sequence's own target does."""
        data: dict[str, Any] = {"u": {ListOp.BASE: [1, 2], key: 5}}
        plain = self._failure(
            lambda: confarg.build(make_target("u", annotation, default_factory=default_factory), data),
        )
        union = self._failure(
            lambda: confarg.build(
                make_target("u", annotation | dict[str, int], default_factory=default_factory),
                data,
            ),
        )
        assert (type(union), str(union)) == (type(plain), str(plain))
        assert str(ListOp.BASE) not in str(union)

    def test_a_name_patch_from_the_command_line_over_a_files_list(self, loader: ConfargLoader, tmp_path: Any) -> None:
        """A ``--u.z`` over a file's list at a union field names the key, on every front-end."""
        base = tmp_path / "base.json"
        base.write_text('{"u": [1, 2]}')
        WithUnion = make_target("u", list[int] | dict[str, int], default_factory=list)
        with pytest.raises(
            confarg.exceptions.ConfargError,
            match=re.escape("with key 'z', which spells no index"),
        ) as excinfo:
            loader.load(WithUnion, argv=["--u.z", "5"], files=[str(base)], env={})
        assert str(ListOp.BASE) not in str(excinfo.value)


class TestTokensStayOutOfMessages:
    """A channel token is named as the ``str`` it is, never as the private wrapper.

    Dev Notes:
        docs-dev/architecture/types/token-model.md#token-model
    """

    @pytest.mark.parametrize(
        ("annotation", "default_factory", "expected"),
        [
            (dict[str, int], dict, "Cannot construct dict at 'value': expected dict, got str 'abc'"),
            (list[int], list, "Cannot coerce str 'abc' to int at 'value[0]'"),
            (set[int], set, "Cannot coerce str 'abc' to int at 'value[0]'"),
            (tuple[int, str], None, "Cannot construct tuple[int, str] at 'value': expected 2 elements, got 1"),
        ],
        ids=["dict", "list", "set", "tuple"],
    )
    def test_container_rejecting_a_token_names_it_str(
        self,
        annotation: object,
        default_factory: object,
        expected: str,
    ) -> None:
        """A scalar token handed to a container, or read as its one item, prints as ``str``, not ``_StrToken``.

        A sequence reads the variable as a run of one token, so its token reaches an item or a position:
        docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token
        """
        kwargs = {"default_factory": default_factory} if default_factory else {"default": None}
        Target = make_target("value", annotation, **kwargs)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.load(Target, argv=[], env={"MYAPP_VALUE": "abc"}, env_prefix="MYAPP_")
        assert str(excinfo.value) == expected

    def test_callable_bind_rejecting_a_token_quotes_it_as_text(self) -> None:
        """A scalar token at ``bind:`` is a target path, and its refusal quotes it as text (BUG-57)."""
        Target = make_target("fn", Callable[..., Any], default=shout)
        env = {"MYAPP_FN__BIND": "notadict"}
        with pytest.raises(confarg.exceptions.SymbolImportError) as excinfo:
            confarg.load(Target, argv=[], env=env, env_prefix="MYAPP_")
        assert str(excinfo.value) == "Cannot import 'notadict': no importable module found in path"


# ---------------------------------------------------------------------------
# Unknown arguments
# ---------------------------------------------------------------------------


class TestUnknownArguments:
    """Errors for unrecognized CLI arguments."""

    def test_unknown_cli_arg(self) -> None:
        """Unknown CLI flag raises UnknownArgumentError."""
        with pytest.raises(confarg.exceptions.UnknownArgumentError):
            confarg.load(WithDefaults, argv=["--nonexistent", "val"], env={})

    def test_unknown_nested_cli_arg(self) -> None:
        """Unknown nested CLI path raises UnknownArgumentError."""
        with pytest.raises(confarg.exceptions.UnknownArgumentError):
            confarg.load(WithDefaults, argv=["--foo.bar", "val"], env={})

    def test_unknown_arg_message_contains_name(self) -> None:
        """UnknownArgumentError message mentions the unknown argument."""
        with pytest.raises(confarg.exceptions.UnknownArgumentError, match="nonexistent"):
            confarg.load(WithDefaults, argv=["--nonexistent", "val"], env={})

    @pytest.mark.parametrize(
        ("argv", "cli_prefix"),
        [
            (["--help"], None),
            (["-h"], None),
            (["--x", "2", "--help"], None),
            (["--help"], "cfg"),
            (["-h"], "cfg"),
        ],
    )
    def test_a_help_flag_naming_no_field_points_at_the_adapters(self, argv: list[str], cli_prefix: str | None) -> None:
        """A ``--help`` or ``-h`` vanilla refuses says that help comes with a CLI adapter (FEAT-76)."""
        with pytest.raises(confarg.exceptions.UnknownArgumentError) as exc:
            confarg.load(make_target("x", int, default=1), argv=argv, env={}, cli_prefix=cli_prefix)
        assert "Vanilla load() has no --help" in str(exc.value)
        assert "confarg.cli" in str(exc.value)

    def test_another_unknown_flag_carries_no_help_hint(self) -> None:
        """Only the two help spellings get the hint: any other unknown flag is refused as before."""
        with pytest.raises(confarg.exceptions.UnknownArgumentError) as exc:
            confarg.load(make_target("x", int, default=1), argv=["--helpme"], env={})
        assert "Vanilla load() has no --help" not in str(exc.value)

    def test_a_field_named_help_still_reads_the_help_flag(self) -> None:
        """A target declaring a ``help`` field keeps reading ``--help`` as that field."""
        assert confarg.load(make_target("help", int, default=1), argv=["--help", "3"], env={}).help == 3


# ---------------------------------------------------------------------------
# Non-dataclass without prefix
# ---------------------------------------------------------------------------


class TestNonDataclassErrors:
    """Errors for non-dataclass targets without proper setup."""

    def test_non_dataclass_no_prefix_is_handled(self) -> None:
        """Non-dataclass target without prefix raises or handles gracefully."""
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(int, argv=["42"], env={})


class _Hidden:
    """Plain class that keeps its argument under another name, so dump() cannot read it back."""

    def __init__(self, offset: int) -> None:
        self._offset = offset


@dataclass
class _HoldsHidden:
    h: _Hidden | None
    hs: list[_Hidden]


class TestUnreadablePlainClassField:
    """A plain class whose state dump() cannot read is refused at the path that holds it."""

    @pytest.mark.parametrize(
        ("value", "where"),
        [
            pytest.param(_HoldsHidden(h=_Hidden(1), hs=[]), "h", id="field"),
            pytest.param(_HoldsHidden(h=None, hs=[_Hidden(1)]), "hs[0]", id="list-item"),
        ],
    )
    def test_the_message_names_the_path(self, value: _HoldsHidden, where: str) -> None:
        """The refusal says where the instance sits, not only which class it is."""
        with pytest.raises(confarg.exceptions.ConfargError) as exc_info:
            confarg.dump(value)
        assert str(exc_info.value).startswith(
            f"Cannot serialize _Hidden at '{where}': field 'offset' is declared in _Hidden.__init__",
        )


class TestRemoteSourceErrors:
    """Messages for the failures only a remote config source can have."""

    def test_unknown_scheme_lists_what_is_registered(self) -> None:
        """The message names the registered schemes and how to add one."""
        error = confarg.exceptions.InvalidConfigFileError.unknown_scheme("gs", ["file", "http", "s3"])
        text = str(error)
        assert "gs://" in text
        assert "file, http, s3" in text
        assert "confarg.register_scheme('gs', ...)" in text

    def test_unknown_scheme_hints_the_local_file_escape(self) -> None:
        """A filename with a colon in it has a documented spelling, and the error gives it."""
        error = confarg.exceptions.InvalidConfigFileError.unknown_scheme("weird", ["file"])
        assert "./weird:" in str(error)

    def test_unreachable_names_the_location_and_the_cause(self) -> None:
        """A read failure reports both what could not be read and why."""
        error = confarg.exceptions.InvalidConfigFileError.unreachable(
            "https://h/app.yaml",
            OSError("connection reset"),
        )
        text = str(error)
        assert "https://h/app.yaml" in text
        assert "connection reset" in text

    def test_no_format_explains_the_extension_rule(self) -> None:
        """An extensionless location is told why it cannot be loaded."""
        text = str(confarg.exceptions.InvalidConfigFileError.no_format("https://h/api/config"))
        assert "https://h/api/config" in text
        assert "no file extension" in text
        assert "Content-Type" in text

    def test_cross_origin_include_names_both_locations(self) -> None:
        """The refusal says which document tried to reach what."""
        text = str(
            confarg.exceptions.InvalidConfigFileError.cross_origin_include(
                "https://h/app.yaml",
                "file:///etc/shadow",
            ),
        )
        assert "https://h/app.yaml" in text
        assert "file:///etc/shadow" in text
        assert "own scheme and host" in text

    def test_every_new_error_is_an_invalid_config_file_error(self) -> None:
        """The new failures join the existing config-file error class, not a new one."""
        for error in (
            confarg.exceptions.InvalidConfigFileError.unreachable("x", OSError("e")),
            confarg.exceptions.InvalidConfigFileError.unknown_scheme("gs", ["file"]),
            confarg.exceptions.InvalidConfigFileError.no_format("x"),
            confarg.exceptions.InvalidConfigFileError.cross_origin_include("a", "b"),
        ):
            assert isinstance(error, confarg.exceptions.ConfargError)


class TestListOpOnMessage:
    """One text for a list op where the type has no list: a dict, a fixed tuple, a namedtuple (BUG-221)."""

    @pytest.mark.parametrize("what", ["dict", "tuple[int, int]", "namedtuple Pt"])
    def test_the_text_names_the_op_and_the_target(self, what: str) -> None:
        """The reserved key, what the field is, and where."""
        err = confarg.exceptions.TypeCoercionError.list_op_on("__append__", what, "a.b")
        assert str(err) == f"Cannot apply '__append__' to the {what} at 'a.b': it is an operation on a list."


type _MyInt = int
type _IntOrFloat = int | float
_UserId = NewType("_UserId", int)


class _Colorish(enum.Enum):
    """An enum no ``__cast__`` names, whose dumped str a registered leaf beside it takes back."""

    RED = "red"


class _Word:
    """A registered leaf, which ranks above an enum when a union reads a str."""

    def __init__(self, text: str) -> None:
        self.text = text


type _AliasedColorish = _Colorish


@dataclass
class _ColorishOrWord:
    c: _AliasedColorish | _Word = _Colorish.RED


class TestASequenceRefusalIsOneSpelling:
    """A fixed-length sequence's arity and index-key refusals each have one spelling (REF-77).

    Each site spelled them inline, and they had drifted on the type's name: a namedtuple by its
    ``__name__``, a fixed tuple by its repr, which names a class by its module.
    """

    @pytest.mark.parametrize(
        ("field_type", "value", "expected"),
        [
            pytest.param(
                Point,
                [1, 2, 3],
                "Cannot construct Point at 'p': expected 2 elements, got 3",
                id="namedtuple",
            ),
            pytest.param(
                tuple[_Feat46Opts, int],
                [{}, 1, 2],
                "Cannot construct tuple[_Feat46Opts, int] at 'p': expected 2 elements, got 3",
                id="tuple-too-long",
            ),
            pytest.param(
                tuple[int, int],
                [1],
                "Cannot construct tuple[int, int] at 'p': expected 2 elements, got 1",
                id="short",
            ),
            pytest.param(
                tuple[int, int],
                {ListOp.BASE: [1, 2, 3], "0": 5},
                "Cannot construct tuple[int, int] at 'p': expected 2 elements, got 3",
                id="carried-base",
            ),
            pytest.param(
                tuple[_Feat46Opts, int],
                {"a": 1},
                "Cannot construct tuple[_Feat46Opts, int] at 'p': dict keys must be integer indices",
                id="tuple-keys",
            ),
            pytest.param(
                list[int],
                {"a": 1},
                "Cannot construct collection at 'p': dict keys must be integer indices",
                id="list",
            ),
        ],
    )
    def test_a_refusal_names_the_type_as_confarg_reads_it(self, field_type: Any, value: Any, expected: str) -> None:
        """The type is named as every message names one, a class by its name."""
        Target = make_target("p", field_type, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.build(Target, {"p": value})
        assert str(excinfo.value) == expected

    def test_a_callable_refuses_its_shape_as_every_shape_is_refused(self) -> None:
        """A Callable handed neither a callable, a string nor a dict says so in ``wrong_shape``'s words."""
        Target = make_target("f", Callable, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as excinfo:
            confarg.build(Target, {"f": 1.5})
        assert str(excinfo.value) == "Cannot construct Callable at 'f': expected a callable, str or dict, got float 1.5"


class TestAMessageNamesATypeByWhatConfargReads:
    """A message names an annotation as confarg reads it, the same on every Python (REF-97, BUG-277).

    Since 3.14 a union's ``__name__`` is ``Union``: a spelling falling back on ``__name__`` named
    every union so.
    """

    @pytest.mark.parametrize(
        ("field_type", "spelled"),
        [
            pytest.param(_IntOrFloat | bool, "int | float | bool", id="aliased-union-variant"),
            pytest.param(_MyInt | bytes, "int | bytes", id="aliased-class-variant"),
            pytest.param(list[int] | bool, "list[int] | bool", id="generic-variant"),
        ],
    )
    def test_a_union_refusal_names_its_variants(self, field_type: Any, spelled: str) -> None:
        """Each variant by the type it stands for, a generic one with its arguments."""
        Target = make_target("x", field_type, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape(f"to {spelled} at 'x'")):
            confarg.build(Target, {"x": "abc"})

    def test_a_too_deep_root_union_is_named_by_its_variants(self) -> None:
        """The nesting refusal of a root union names it as written, not ``Union``."""
        deep: Any = "leaf"
        for _ in range(70):
            deep = {"k": deep}
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape("Cannot build int | dict[str, Any]:")):
            confarg.build(int | dict[str, Any], {"__root__": deep})

    def test_an_append_refusal_names_an_optional_by_its_variants(self) -> None:
        """``Optional[int]`` reads ``int | None``, where 3.12's repr wrote ``typing.Optional[int]``."""
        Target = make_target("x", Optional[int], default=None)
        with pytest.raises(confarg.exceptions.ConfargError, match=re.escape("field 'x' has type int | None, which")):
            confarg.load(Target, argv=["--x+", "1"], env={})

    def test_an_unsupported_leaf_is_named_by_its_class_name(self) -> None:
        """A class reads ``complex``, not ``<class 'complex'>``."""
        Target = make_target("x", Optional[complex], default=None)
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=re.escape("Unsupported leaf type complex at 'x'"),
        ):
            confarg.load(Target, argv=["--x", "1j"], env={})

    def test_a_registration_refusal_echoes_its_argument(self) -> None:
        """A refused argument is named as the caller wrote it: a NewType by its own name, a union by its variants."""
        with pytest.raises(TypeError, match=re.escape("register_leaf_type(_UserId): _UserId is a NewType")):
            confarg.register_leaf_type(_UserId, int)  # ty: ignore[invalid-argument-type]  # refused on purpose
        with pytest.raises(TypeError, match=re.escape("register_leaf_type(int | str): int | str is no class")):
            confarg.register_leaf_type(int | str, str)  # ty: ignore[invalid-argument-type]  # refused on purpose

    def test_native_types_names_a_union_as_written(self) -> None:
        """``native_types`` echoes a union by its variants."""
        flat = Flat(name="n", count=1, rate=1.0, verbose=False)
        with pytest.raises(
            TypeError,
            match=re.escape("native_types names int | str, which is no registered leaf type"),
        ):
            confarg.dump(flat, native_types=(int | str,))  # ty: ignore[invalid-argument-type]  # refused on purpose

    @pytest.mark.parametrize(
        ("root", "spelled"),
        [
            pytest.param(str | float, "str | float", id="union"),
            pytest.param(Literal["a", "b"], "Literal['a', 'b']", id="literal"),
        ],
    )
    def test_a_variable_below_a_value_root_names_the_root(self, root: Any, spelled: str) -> None:
        """The environment's warning names a non-struct root by its spelling, never ``Union`` or ``Literal``."""
        with pytest.warns(ConfargWarning, match=re.escape(f"is below the {spelled} root")):
            confarg.load(root, argv=[], env={"P_X": "1", "P_": "a"}, env_prefix="P_")

    def test_an_unpinnable_variant_is_named_as_it_reads(self, leaf_registry: None) -> None:
        """The dump's warning names an aliased enum variant by the enum, unquoted, as every message names a class."""
        confarg.register_leaf_type(_Word, _Word, serialize=lambda w: w.text)
        with pytest.warns(ConfargWarning, match=re.escape("will not read back as _Colorish: another union variant")):
            confarg.dump(_ColorishOrWord())

    @pytest.mark.parametrize(
        ("tp", "read", "written"),
        [
            pytest.param(type(None), "None", "NoneType", id="none-type"),
            pytest.param(int | None, "int | None", "int | None", id="optional"),
            pytest.param(Any, "Any", "Any", id="any"),
            pytest.param(_UserId, "int", "_UserId", id="newtype"),
            pytest.param(_MyInt, "int", "_MyInt", id="alias"),
            pytest.param(Literal["a", "b"], "Literal['a', 'b']", "Literal['a', 'b']", id="literal"),
            pytest.param(Literal["a", b"x"], "Literal['a']", "Literal['a', b'x']", id="literal-with-bytes"),
            pytest.param(list[Optional[int]], "list[int | None]", "list[int | None]", id="nested-optional"),
            pytest.param(dict[str, Any], "dict[str, Any]", "dict[str, Any]", id="nested-any"),
            pytest.param(list[_MyInt], "list[int]", "list[_MyInt]", id="nested-alias"),
            pytest.param(list[Literal["a"]], "list[Literal['a']]", "list[Literal['a']]", id="nested-literal"),
            pytest.param(tuple[int, ...], "tuple[int, ...]", "tuple[int, ...]", id="variadic-tuple"),
            pytest.param(tuple[()], "tuple[()]", "tuple[()]", id="empty-tuple"),
            pytest.param(Callable[[int], str], "Callable[[int], str]", "Callable[[int], str]", id="callable"),
            pytest.param(Callable[..., str], "Callable[..., str]", "Callable[..., str]", id="callable-any-args"),
        ],
    )
    def test_the_two_spellings(self, tp: Any, read: str, written: str) -> None:
        """A message names what confarg reads; a refusal echoing an argument names it as written.

        A generic's arguments are spelled the same way, so a nested type reads as it does alone,
        the same on every Python: ``repr`` wrote ``list[typing.Optional[int]]`` on 3.12 and
        ``list[int | None]`` on 3.14. A Literal reads the members confarg reads.
        """
        assert (_spell_type(tp), _spell_type(tp, as_written=True)) == (read, written)

    def test_a_literal_reads_alike_alone_and_in_a_union(self) -> None:
        """A lone Literal's refusal and a union's name it with one spelling, ``Literal[...]``."""
        Lone = make_target("x", Literal["a", "b"], default="a")
        Union_ = make_target("x", int | Literal["a", "b"], default=0)
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("to Literal['a', 'b'] at 'x'")):
            confarg.build(Lone, {"x": "c"})
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=re.escape("to int | Literal['a', 'b'] at 'x'")):
            confarg.build(Union_, {"x": "c"})

    @pytest.mark.parametrize(
        ("field_type", "spelled"),
        [
            pytest.param(int, "int", id="class"),
            pytest.param(Optional[int], "int | None", id="optional"),
            pytest.param(list[Optional[int]], "list[int | None]", id="generic"),
        ],
    )
    def test_a_missing_field_names_its_type(self, field_type: Any, spelled: str) -> None:
        """``MissingFieldError`` names the field's type as every message does, never by ``repr``."""
        Target = make_target("x", field_type)
        with pytest.raises(confarg.exceptions.MissingFieldError) as exc_info:
            confarg.build(Target, {})
        assert str(exc_info.value).startswith(f"Missing required field 'x' of type {spelled}. ")

    def test_a_missing_target_names_its_type(self) -> None:
        """A scalar target nothing supplied is named by its type: ``int``, not ``<class 'int'>``."""
        with pytest.raises(confarg.exceptions.MissingFieldError) as exc_info:
            confarg.build(int, {})
        assert str(exc_info.value).startswith("No value provided for target type int. ")


@dataclass
class _RootA:
    a: int = 0


@dataclass
class _RootB:
    b: int = 0


class TestARefusalAtTheRootSaysSo:
    """A refusal names the root as ``the root``, never as the empty path or the ``__root__`` key (BUG-290, REF-109)."""

    @pytest.mark.parametrize(
        ("target", "data", "first_line"),
        [
            pytest.param(int, {"__root__": "x"}, "Cannot coerce str 'x' to int at the root", id="leaf"),
            pytest.param(
                _RootA | _RootB,
                {"zz": 1},
                "Cannot coerce dict {'zz': 1} to _RootA | _RootB at the root:",
                id="union",
            ),
            pytest.param(
                _RootA,
                {"zz": 1},
                "Unknown field(s) ['zz'] for _RootA at the root. Valid fields: ['a']",
                id="struct",
            ),
            pytest.param(
                tuple[int, int],
                {"__root__": [1]},
                "Cannot construct tuple[int, int] at the root: expected 2 elements, got 1",
                id="fixed-tuple",
            ),
            pytest.param(list[int], {"__root__": ["x"]}, "Cannot coerce str 'x' to int at '[0]'", id="element"),
        ],
    )
    def test_build_names_the_root(self, target: Any, data: dict[str, Any], first_line: str) -> None:
        """Every construction refusal of the root value says ``at the root``; a root element keeps its index."""
        with pytest.raises(confarg.exceptions.ConfargError) as exc_info:
            confarg.build(target, data)
        assert str(exc_info.value).splitlines()[0] == first_line

    def test_every_channel_names_the_root(self, tmp_path: Any) -> None:
        """The file, the environment and ``from_dict()`` reach the same refusal as ``build()``."""
        (tmp_path / "c.json").write_text('{"__root__": "x"}', encoding="utf-8")
        expected = "Cannot coerce str 'x' to int at the root"
        with pytest.raises(confarg.exceptions.ConfargError) as from_file:
            confarg.load(int, argv=[], env={}, files=[str(tmp_path / "c.json")])
        with pytest.raises(confarg.exceptions.ConfargError) as from_env:
            confarg.load(int, argv=[], env={"APP": "x"}, env_prefix="APP")
        with pytest.raises(confarg.exceptions.ConfargError) as from_dict:
            confarg.from_dict(int, {"__root__": "x"})
        assert [str(e.value) for e in (from_file, from_env, from_dict)] == [expected] * 3

    def test_a_written_file_names_the_root(self, tmp_path: Any) -> None:
        """``dump_file()`` refuses a root key with no text at the root, not at ``'__root__'``."""
        with pytest.raises(confarg.exceptions.ConfargError, match=r"Cannot write the key \(1, 2\) at the root to JSON"):
            confarg.dump_file({(1, 2): 1}, tmp_path / "x.json")


class TestARefusedDictKeyIsSaidToBeAKey:
    """A key its dict's key type refuses is named as a key of the dict, not read as the value (BUG-289)."""

    @pytest.mark.parametrize(
        ("key_type", "spelled"),
        [
            pytest.param(int, "int", id="leaf"),
            pytest.param(int | float, "int | float", id="union"),
        ],
    )
    def test_the_refusal_names_the_key_the_dict_and_the_type(self, key_type: Any, spelled: str) -> None:
        """One line, whether the key type is a leaf or a union: the key, where the dict stands, the type."""
        Target = make_target("v", dict[key_type, int], default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(Target, {"v": {"b": 1}})
        assert str(exc_info.value) == f"Cannot read key 'b' of the dict at 'v' as {spelled}"

    def test_a_root_dict_names_the_root(self) -> None:
        """The position of the dict is spelled as every message spells it."""
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(dict[int, int], {"__root__": {"b": 1}})
        assert str(exc_info.value) == "Cannot read key 'b' of the dict at the root as int"

    def test_a_union_gives_the_key_as_the_variants_reason(self) -> None:
        """The variant's line says the key is no int, without repeating the union's position."""
        Target = make_target("v", dict[int, int] | dict[str, int], default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(Target, {"v": {"b": 1, "1": "q"}})
        assert str(exc_info.value).splitlines()[1:] == [
            "  dict[int, int]: key 'b' is no int",
            "  dict[str, int]: cannot coerce str 'q' to int at 'v.1'",
        ]

    def test_a_leaf_gives_the_reason_it_has_beyond_the_key(self) -> None:
        """An Enum's members, a date's format, stay in the refusal after the key and the dict."""
        Target = make_target("v", dict[Color, int], default=None)
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=r"^Cannot read key 'b' of the dict at 'v' as Color: ",
        ):
            confarg.build(Target, {"v": {"b": 1}})

    def test_a_key_type_no_key_reads_as_is_refused_as_such(self) -> None:
        """The key type is what is wrong, not the key: the refusal keeps naming the type."""
        Target = make_target("v", dict[tuple[int, int], int], default=None)
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=r"^Unsupported leaf type tuple\[int, int\] at 'v'",
        ):
            confarg.build(Target, {"v": {"b": 1}})


_SCRIPT = """
    from dataclasses import dataclass, field


    @dataclass
    class DBServerConfig:
        host: str = "h"


    @dataclass
    class SQLiteConfig:
        path: str = "p"


    @dataclass
    class Base:
        x: int = 0


    @dataclass
    class Sub(Base):
        y: int = 1


    @dataclass
    class Unrelated:
        z: int = 0


    @dataclass
    class Config:
        db: DBServerConfig | SQLiteConfig = field(default_factory=SQLiteConfig)
        base: Base = field(default_factory=Base)
        kind: type[Base] = Base
"""

_A_COPY = (
    "{name!r} is a copy of __main__.{qualname}: the path imports the running script a second time, under another"
    " name. Define the classes in a module the script imports."
)


class TestAClassKeyNamingTheRunningScriptSaysSo:
    """A path naming the running script imports it again, and each refusal of its class says so (FEAT-67).

    The script runs as ``__main__``, so ``myapp.SQLiteConfig`` is a copy of ``__main__.SQLiteConfig``,
    and the refusal listed ``__main__`` classes beside the copy, leaving the reader to work out why.
    """

    @pytest.mark.parametrize(
        ("data", "first"),
        [
            pytest.param(
                {"db": {"class": "myapp.SQLiteConfig"}},
                "Class 'myapp.SQLiteConfig' at 'db' is not compatible with any union variant."
                " Expected a subclass of one of: ['__main__.DBServerConfig', '__main__.SQLiteConfig'].",
                id="union-tag",
            ),
            pytest.param(
                {"base": {"class": "myapp.Sub"}},
                "Class 'myapp.Sub' at 'base' is not a subclass of __main__.Base.",
                id="struct-tag",
            ),
            pytest.param(
                {"kind": "myapp.Sub"},
                "Class 'myapp.Sub' at 'kind' is not a subclass of __main__.Base.",
                id="type-field",
            ),
        ],
    )
    def test_each_refusal_says_the_class_is_a_copy(
        self,
        running_script: Callable[..., Any],
        data: dict[str, Any],
        first: str,
    ) -> None:
        """A union's tag, a struct's tag and a ``type[X]`` field name the copy and the class it copies."""
        main = running_script(_SCRIPT)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(main.Config, data)
        tag = next(iter(data.values()))
        name = tag["class"] if isinstance(tag, dict) else tag
        hint = _A_COPY.format(name=name, qualname=name.rpartition(".")[2])
        message = str(exc_info.value)
        assert message.startswith(f"{first} {hint}")

    def test_a_module_of_the_same_name_elsewhere_is_not_the_script(
        self,
        running_script: Callable[..., Any],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A ``myapp`` that is another file than the one running is no copy of it, whatever its classes."""
        main = running_script(_SCRIPT, folder="app")
        other = tmp_path / "other"
        other.mkdir()
        (other / "myapp.py").write_text(textwrap.dedent(_SCRIPT), encoding="utf-8")
        monkeypatch.syspath_prepend(str(other))
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(main.Config, {"base": {"class": "myapp.Sub"}})
        assert "copy" not in str(exc_info.value)

    def test_a_main_without_a_file_gets_no_hint(
        self,
        running_script: Callable[..., Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An interactive session or a frozen app has no script file to compare: the refusal is the plain one."""
        main = running_script(_SCRIPT)
        monkeypatch.delattr(main, "__file__")
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(main.Config, {"base": {"class": "myapp.Sub"}})
        assert str(exc_info.value).startswith(
            "Class 'myapp.Sub' at 'base' is not a subclass of __main__.Base. A 'call:'",
        )

    def test_a_class_whose_copy_would_be_refused_too_gets_no_hint(self, running_script: Callable[..., Any]) -> None:
        """The script's own ``Unrelated`` is no ``Base`` either, so moving it would not help: no hint."""
        main = running_script(_SCRIPT)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(main.Config, {"base": {"class": "myapp.Unrelated"}})
        assert "copy" not in str(exc_info.value)

    @pytest.mark.parametrize("module_form", [False, True], ids=["script", "dash-m"])
    def test_a_real_run_says_so(self, tmp_path: Path, *, module_form: bool) -> None:
        """``python myapp.py`` and ``python -m app.myapp`` both import the script again, and both are told."""
        package = tmp_path / "app"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        run = textwrap.dedent("""

            import sys

            import confarg

            try:
                confarg.load(Config, argv=sys.argv[1:], env={})
            except Exception as e:
                print(e)
        """)
        (package / "myapp.py").write_text(textwrap.dedent(_SCRIPT) + run, encoding="utf-8")
        name = "app.myapp.SQLiteConfig" if module_form else "myapp.SQLiteConfig"
        command = ["-m", "app.myapp"] if module_form else [str(package / "myapp.py")]
        cwd = tmp_path if module_form else package
        result = subprocess.run(
            [sys.executable, *command, "--db.class", name],
            capture_output=True,
            text=True,
            cwd=cwd,
            check=True,
        )
        assert _A_COPY.format(name=name, qualname="SQLiteConfig") in result.stdout


@dataclass
class _Inner:
    """A struct whose name starts with a vowel, for the struct refusal's wording."""

    q: int = 0


class _Port(int):
    """An int subclass whose constructor takes no lone int, for the subclass refusal's wording."""

    def __new__(cls, value: int, unit: str) -> _Port:
        """Build the port; *unit* is what makes a lone int no argument list it takes."""
        del unit
        return super().__new__(cls, value)


class TestARefusalNeedsNoArticleBeforeAName:
    """A refusal never puts a fixed "a" before a name it interpolates: "a Inner", "a int" (BUG-364).

    No article is chosen at run time, as pydantic's "instance of X" and CPython's "must be str, not
    int" choose none: a class name's spelling does not tell its sound ("a UserConfig", "an HTTPServer").
    """

    def test_a_struct_refusal_names_an_instance(self) -> None:
        """The value is no struct: an instance of it, or a dict of its fields, builds one."""
        Target = make_target("p", _Inner, default=None)
        with pytest.raises(confarg.exceptions.TypeCoercionError) as info:
            confarg.load(Target, argv=["--p", "abc"], env={})
        assert str(info.value).endswith(
            "which is no _Inner; an instance of _Inner, or a dict of its fields, builds one.",
        )

    def test_a_subclass_refusal_names_the_builtins_type(self) -> None:
        """The subclass's constructor refuses the builtin's value: a value of type int."""
        Target = make_target("port", _Port, default=None)
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=r"_Port at 'port' does not take a value of type int:",
        ):
            confarg.load(Target, argv=["--port", "8"], env={})
