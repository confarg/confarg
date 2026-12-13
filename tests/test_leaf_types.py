# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for leaf type parsing: the scalars, None, Enum, Path, the date and time types, Literal, Annotated, aliases."""

from __future__ import annotations

import enum
import math
import re
import warnings
from dataclasses import field, make_dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, Optional
from uuid import UUID

if TYPE_CHECKING:
    from tests._loaders import ConfargLoader

import pytest
import typing_extensions

import confarg
from confarg._types import _allows_none, _resolve_type, _spell_type, _union_args
from confarg.exceptions import TypeCoercionError
from tests.conftest import (
    AliasInt,
    AliasIntOrFloat,
    AliasMaybeInt,
    CacheConfig,
    Color,
    DbConfig,
    Flat,
    IntColor,
    WithAliasAnnotated,
    WithAliasDc,
    WithAliasedVariants,
    WithAliasUnion,
    WithDefaults,
    WithHostPort,
    make_target,
)

# ---------------------------------------------------------------------------
# int
# ---------------------------------------------------------------------------


class TestInt:
    """Integer leaf type parsing."""

    @pytest.mark.parametrize(
        ("cli_val", "expected"),
        [
            ("42", 42),
            ("-7", -7),
            ("0", 0),
            ("0x1F", 31),
            ("0o37", 31),
            ("0b11111", 31),
        ],
        ids=["positive", "negative", "zero", "hex", "octal", "binary"],
    )
    def test_int_from_cli(self, loader: ConfargLoader, cli_val: str, expected: int) -> None:
        """Parse integers from CLI args, including hex, octal, and binary literals."""
        result = loader.load(
            Flat,
            argv=["--name", "x", "--count", cli_val, "--rate", "1.0", "--verbose", "true"],
            env={},
        )
        assert result.count == expected

    @pytest.mark.parametrize(
        "cli_val",
        ["042", "-042"],
        ids=["leading-zero-positive", "leading-zero-negative"],
    )
    def test_int_leading_zero_raises_cli(self, loader: ConfargLoader, cli_val: str) -> None:
        """Non-zero decimal integers with a leading zero raise an error from CLI."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            loader.load(
                Flat,
                argv=["--name", "x", "--count", cli_val, "--rate", "1.0", "--verbose", "true"],
                env={},
            )

    @pytest.mark.parametrize(
        ("env_val", "expected"),
        [("99", 99), ("0x1F", 31), ("0o37", 31)],
        ids=["decimal", "hex", "octal"],
    )
    def test_int_from_env(self, loader: ConfargLoader, env_val: str, expected: int) -> None:
        """Parse integers from env vars, including hex and octal."""
        result = loader.load(
            Flat,
            argv=["--name", "x", "--rate", "1.0", "--verbose", "true"],
            env={"MYAPP_COUNT": env_val},
            env_prefix="MYAPP_",
        )
        assert result.count == expected


# ---------------------------------------------------------------------------
# float
# ---------------------------------------------------------------------------


class TestFloat:
    """Float leaf type parsing."""

    @pytest.mark.parametrize(
        ("cli_val", "expected"),
        [
            ("3.14", 3.14),
            ("-0.5", -0.5),
            ("1e-3", pytest.approx(0.001)),
        ],
        ids=["positive", "negative", "scientific"],
    )
    def test_float_from_cli(self, loader: ConfargLoader, cli_val: str, expected) -> None:
        """Parse float values from CLI args."""
        result = loader.load(
            Flat,
            argv=["--name", "x", "--count", "1", "--rate", cli_val, "--verbose", "true"],
            env={},
        )
        assert result.rate == expected

    def test_float_from_env(self, loader: ConfargLoader) -> None:
        """Parse a float from an env var."""
        result = loader.load(
            Flat,
            argv=["--name", "x", "--count", "1", "--verbose", "true"],
            env={"MYAPP_RATE": "2.718"},
            env_prefix="MYAPP_",
        )
        assert result.rate == pytest.approx(2.718)

    # -- nan / inf from CLI ---------------------------------------------------

    @pytest.mark.parametrize(
        ("cli_val", "check"),
        [
            ("nan", math.isnan),
            ("NaN", math.isnan),
            ("NAN", math.isnan),
            ("Nan", math.isnan),
            ("inf", lambda r: math.isinf(r) and r > 0),
            ("Inf", lambda r: math.isinf(r) and r > 0),
            ("INF", lambda r: math.isinf(r) and r > 0),
            ("Infinity", lambda r: math.isinf(r) and r > 0),
            ("INFINITY", lambda r: math.isinf(r) and r > 0),
            ("-inf", lambda r: math.isinf(r) and r < 0),
        ],
        ids=["nan", "NaN", "NAN", "Nan", "inf", "Inf", "INF", "Infinity", "INFINITY", "-inf"],
    )
    def test_float_special_from_cli(self, cli_val: str, check) -> None:
        """Parse nan/inf variants from CLI args — vanilla only.

        Some values (e.g. ``-inf``) are misinterpreted by argparse as flags
        rather than argument values, so this test uses the vanilla loader only.
        """
        result = confarg.load(
            Flat,
            argv=["--name", "x", "--count", "1", "--rate", cli_val, "--verbose", "true"],
            env={},
        )
        assert check(result.rate)

    # -- nan / inf from env ---------------------------------------------------

    @pytest.mark.parametrize(
        ("env_val", "check"),
        [
            ("nan", math.isnan),
            ("inf", lambda r: math.isinf(r) and r > 0),
            ("-inf", lambda r: math.isinf(r) and r < 0),
        ],
        ids=["nan", "inf", "-inf"],
    )
    def test_float_special_from_env(self, loader: ConfargLoader, env_val: str, check) -> None:
        """Parse nan/inf from env vars."""
        result = loader.load(
            Flat,
            argv=["--name", "x", "--count", "1", "--verbose", "true"],
            env={"MYAPP_RATE": env_val},
            env_prefix="MYAPP_",
        )
        assert check(result.rate)

    # -- nan / inf from config files ------------------------------------------

    @pytest.mark.parametrize(
        ("toml_content", "check"),
        [
            ("rate = nan\n", math.isnan),
            ("rate = inf\n", lambda r: math.isinf(r) and r > 0),
            ("rate = -inf\n", lambda r: math.isinf(r) and r < 0),
        ],
        ids=["nan", "inf", "-inf"],
    )
    def test_float_special_from_toml(self, loader: ConfargLoader, tmp_toml, toml_content: str, check) -> None:
        """Parse nan/inf from TOML config files."""
        path = tmp_toml(toml_content)
        result = loader.load(WithDefaults, argv=[], env={}, files=[path])
        assert check(result.rate)

    @pytest.mark.parametrize(
        ("yaml_content", "check"),
        [
            ("rate: .nan\n", math.isnan),
            ("rate: .inf\n", lambda r: math.isinf(r) and r > 0),
            ("rate: -.inf\n", lambda r: math.isinf(r) and r < 0),
        ],
        ids=["nan", "inf", "-inf"],
    )
    def test_float_special_from_yaml(self, loader: ConfargLoader, tmp_yaml, yaml_content: str, check) -> None:
        """Parse nan/inf from YAML config files."""
        path = tmp_yaml(yaml_content)
        result = loader.load(WithDefaults, argv=[], env={}, files=[path])
        assert check(result.rate)


# ---------------------------------------------------------------------------
# bool
# ---------------------------------------------------------------------------


class TestBool:
    """Boolean leaf type parsing."""

    def test_bool_flag_true(self, loader: ConfargLoader) -> None:
        """--verbose true sets bool to True."""
        result = loader.load(Flat, argv=["--name", "x", "--count", "0", "--rate", "0", "--verbose", "true"], env={})
        assert result.verbose is True

    def test_bool_flag_false(self, loader: ConfargLoader) -> None:
        """--verbose false sets bool to False."""
        result = loader.load(Flat, argv=["--name", "x", "--count", "0", "--rate", "0", "--verbose", "false"], env={})
        assert result.verbose is False

    @pytest.mark.parametrize(
        ("env_val", "expected"),
        [("true", True), ("false", False)],
        ids=["true", "false"],
    )
    def test_bool_from_env(self, loader: ConfargLoader, env_val: str, expected: bool) -> None:  # noqa: FBT001
        """Truthy/falsy env var strings set bool correctly."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": env_val}, env_prefix="MYAPP_")
        assert result.verbose is expected


# ---------------------------------------------------------------------------
# str
# ---------------------------------------------------------------------------


class TestStr:
    """String leaf type parsing."""

    def test_str_from_cli(self, loader: ConfargLoader) -> None:
        """Parse a string from a CLI arg."""
        result = loader.load(
            Flat,
            argv=["--name", "hello", "--count", "0", "--rate", "0", "--verbose", "true"],
            env={},
        )
        assert result.name == "hello"

    def test_str_empty_from_cli(self, loader: ConfargLoader) -> None:
        """Parse an empty string from a CLI arg."""
        result = loader.load(Flat, argv=["--name", "", "--count", "0", "--rate", "0", "--verbose", "true"], env={})
        assert result.name == ""

    def test_str_from_env(self, loader: ConfargLoader) -> None:
        """Parse a string from an env var."""
        result = loader.load(WithDefaults, argv=[], env={"MYAPP_NAME": "world"}, env_prefix="MYAPP_")
        assert result.name == "world"


# ---------------------------------------------------------------------------
# None type
# ---------------------------------------------------------------------------


WithNone = make_target("nothing", type(None), default=None)


class TestNoneType:
    """None type parsing — bare CLI flags and empty env vars produce None."""

    def test_none_field_default(self, loader: ConfargLoader) -> None:
        """A field typed as None keeps its default."""
        result = loader.load(WithNone, argv=[], env={})
        assert result.nothing is None

    def test_none_bare_flag_cli(self, loader: ConfargLoader) -> None:
        """--nothing none sets a None-typed field to None."""
        result = loader.load(WithNone, argv=["--nothing", "none"], env={})
        assert result.nothing is None

    def test_none_empty_env(self, loader: ConfargLoader) -> None:
        """An empty env var (NOTHING=) sets a None-typed field to None."""
        result = loader.load(WithNone, argv=[], env={"MYAPP_NOTHING": ""}, env_prefix="MYAPP_")
        assert result.nothing is None

    @pytest.mark.parametrize(
        "target_cls",
        [
            make_target("value", Optional[int], default=None),
            make_target("value", int | None, default=None),
        ],
        ids=["Optional[int]", "int | None"],
    )
    def test_optional_unset_via_none_sentinel_cli(self, loader: ConfargLoader, tmp_toml, target_cls) -> None:
        """--value none overrides a config-file value back to None."""
        path = tmp_toml("value = 42\n")
        result = loader.load(target_cls, argv=["--value", "none"], env={}, files=[path])
        assert result.value is None

    @pytest.mark.parametrize(
        "target_cls",
        [
            make_target("value", Optional[int], default=None),
            make_target("value", int | None, default=None),
        ],
        ids=["Optional[int]", "int | None"],
    )
    def test_optional_unset_via_empty_env(self, loader: ConfargLoader, tmp_toml, target_cls) -> None:
        """Empty env VALUE= raises for int|None — use VALUE__NONE= to set None."""
        path = tmp_toml("value = 42\n")
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="To set this field to None"):
            loader.load(target_cls, argv=[], env={"MYAPP_VALUE": ""}, env_prefix="MYAPP_", files=[path])

    def test_optional_str_none_sentinel_cli(self, loader: ConfargLoader) -> None:
        """--value none sets str | None field to Python None (steal rule)."""
        WithOptionalStr = make_target("value", str | None, default=None)
        result = loader.load(WithOptionalStr, argv=["--value", "none"], env={})
        assert result.value is None

    def test_optional_str_none_string_is_literal(self) -> None:
        """--value.str none for str | None keeps the string 'none' — vanilla only.

        The ``.str`` escape flag is specific to the vanilla CLI parser and is not
        registered by the CLI integrations.
        """
        WithOptionalStr = make_target("value", str | None, default=None)
        result = confarg.load(WithOptionalStr, argv=["--value.str", "none"], env={})
        assert result.value == "none"

    def test_optional_str_empty_env_is_empty_string(self, loader: ConfargLoader) -> None:
        """VALUE= for str | None gives empty string, not None."""
        WithOptionalStr = make_target("value", str | None, default=None)
        result = loader.load(WithOptionalStr, argv=[], env={"MYAPP_VALUE": ""}, env_prefix="MYAPP_")
        assert result.value == ""

    def test_none_string_is_literal_for_non_optional(self) -> None:
        """'none' for a non-optional int field raises an error — vanilla only.

        CLI integrations treat the value as a string and raise TypeCoercionError
        the same way, but the exception path differs for some frameworks at parse
        time, so this is tested with the vanilla loader only.
        """
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(WithDefaults, argv=["--count", "none"], env={})


# ---------------------------------------------------------------------------
# Enum
# ---------------------------------------------------------------------------


class TestEnum:
    """Enum leaf type parsing."""

    def test_enum_from_cli_by_value(self) -> None:
        """Parse an enum from its value via CLI."""
        WithEnum = make_target("color", Color, default=Color.RED)
        result = confarg.load(WithEnum, argv=["--color", "green"], env={})
        assert result.color is Color.GREEN

    def test_enum_from_env_by_value(self) -> None:
        """Parse an enum from its value via env var."""
        WithEnum = make_target("color", Color, default=Color.RED)
        result = confarg.load(WithEnum, argv=[], env={"MYAPP_COLOR": "blue"}, env_prefix="MYAPP_")
        assert result.color is Color.BLUE

    def test_enum_default(self) -> None:
        """Enum keeps its default when not provided."""
        WithEnum = make_target("color", Color, default=Color.RED)
        result = confarg.load(WithEnum, argv=[], env={})
        assert result.color is Color.RED

    def test_int_enum_from_cli(self) -> None:
        """Parse an IntEnum from its value via CLI."""
        WithIntEnum = make_target("color", IntColor, default=IntColor.RED)
        result = confarg.load(WithIntEnum, argv=["--color", "2"], env={})
        assert result.color is IntColor.GREEN

    def test_enum_name_takes_priority_over_value(self) -> None:
        """When input matches both a member name and a different member's value, name wins."""

        class Ambiguous(enum.Enum):
            RED = "GREEN"  # name="RED", value="GREEN"
            GREEN = "green"

        WithAmbiguous = make_target("x", Ambiguous, default=Ambiguous.GREEN)
        result = confarg.load(WithAmbiguous, argv=["--x", "GREEN"], env={})
        assert result.x is Ambiguous.GREEN  # matched by name "GREEN", not by value of RED member

    def test_an_alias_is_a_member_its_refusal_lists(self) -> None:
        """An alias reads as its member, and a refused value's message lists it among the members."""

        class Level(enum.Enum):
            WARNING = "warning"
            WARN = "warning"  # noqa: PIE796  # the alias under test

        T = make_target("x", Level, default=Level.WARNING)
        assert confarg.build(T, {"x": "WARN"}).x is Level.WARNING
        with pytest.raises(
            TypeCoercionError,
            match=re.escape("Valid members: 'WARNING' ('warning'), 'WARN' ('warning')"),
        ):
            confarg.build(T, {"x": "ERR"})


# ---------------------------------------------------------------------------
# Flag — a combination of members (BUG-319)
# ---------------------------------------------------------------------------


class _Perm(enum.Flag):
    R = 1
    W = 2
    X = 4
    RW = 3  # an alias of R|W


class _Mode(enum.IntFlag):  # boundary KEEP: every int is a Mode
    R = 4
    W = 2
    X = 1


class TestFlag:
    """A Flag reads an int through the class, the int's text, or its member names joined by ``|``."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            pytest.param(3, _Perm.R | _Perm.W, id="int"),
            pytest.param(0, _Perm(0), id="int-empty"),
            pytest.param(-1, _Perm.R | _Perm.W | _Perm.X, id="negative-int-is-its-complement"),
            pytest.param("3", _Perm.R | _Perm.W, id="int-text"),
            pytest.param("0b101", _Perm.R | _Perm.X, id="binary-text"),
            pytest.param("0x7", _Perm.R | _Perm.W | _Perm.X, id="hex-text"),
            pytest.param("R", _Perm.R, id="name"),
            pytest.param("RW", _Perm.RW, id="alias"),
            pytest.param("R|W", _Perm.R | _Perm.W, id="names"),
            pytest.param("RW|X", _Perm.R | _Perm.W | _Perm.X, id="alias-part"),
            pytest.param("R|R", _Perm.R, id="repeated-name"),
            pytest.param("1", _Perm.R, id="member-value"),
        ],
    )
    def test_a_file_reads(self, value: Any, expected: _Perm) -> None:
        """A file's int or string reads as the combination it spells."""
        T = make_target("p", _Perm, default=_Perm.R)
        assert confarg.build(T, {"p": value}).p == expected

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(8, id="out-of-strict-bounds"),
            pytest.param(True, id="bool"),
            pytest.param(3.0, id="float"),
            pytest.param("R | W", id="spaced"),
            pytest.param("R|", id="empty-part"),
            pytest.param("R|4", id="int-part"),
            pytest.param("_Perm.R|W", id="repr"),
            pytest.param("03", id="leading-zero"),
            pytest.param("r", id="other-case"),
        ],
    )
    def test_a_value_outside_the_spellings_is_refused(self, value: Any) -> None:
        """A refusal names the members and how a combination is spelled."""
        T = make_target("p", _Perm, default=_Perm.R)
        message = "Valid members: 'R' ('1'), 'W' ('2'), 'X' ('4'), 'RW' ('3'), combined as 'R|W' or by their sum"
        with pytest.raises(TypeCoercionError, match=re.escape(message)):
            confarg.build(T, {"p": value})

    def test_an_int_flag_keeps_the_bits_its_boundary_keeps(self) -> None:
        """An IntFlag reads an int no member covers, as ``_Mode(8)`` does."""
        T = make_target("m", _Mode, default=_Mode.R)
        assert confarg.build(T, {"m": 8}).m == _Mode(8)
        assert confarg.build(T, {"m": "0o7"}).m == _Mode.R | _Mode.W | _Mode.X

    @pytest.mark.parametrize("argv", [["--p", "R|W"], ["--p", "3"]])
    def test_argv_reads(self, argv: list[str]) -> None:
        """A token reads as a file's string does."""
        T = make_target("p", _Perm, default=_Perm.R)
        assert confarg.load(T, argv=argv, env={}).p == _Perm.R | _Perm.W

    @pytest.mark.parametrize("text", ["R|X", "5"])
    def test_env_reads(self, text: str) -> None:
        """A variable reads as a token does."""
        T = make_target("p", _Perm, default=_Perm.R)
        assert confarg.load(T, argv=[], env={"APP_P": text}, env_prefix="APP_").p == _Perm.R | _Perm.X

    @pytest.mark.parametrize("value", [_Perm.R | _Perm.X, _Perm(0), _Mode(8)])
    def test_a_dump_reads_back_without_a_warning(self, value: enum.Flag) -> None:
        """``dump()`` writes the int, which reads back, so it warns of nothing."""
        T = make_target("p", type(value), default=value)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            dumped = confarg.dump(T(p=value))
        assert dumped == {"p": value.value}
        assert confarg.build(T, dumped).p == value

    def test_a_literal_over_a_flag_compares_the_combination(self) -> None:
        """A Literal's Flag member is matched by any spelling of its value, and nothing else."""
        T = make_target("p", Literal[_Perm.R, _Perm.RW], default=_Perm.R)
        assert confarg.build(T, {"p": "R|W"}).p is _Perm.RW
        assert confarg.build(T, {"p": 3}).p is _Perm.RW
        with pytest.raises(TypeCoercionError):
            confarg.build(T, {"p": "R|X"})


# ---------------------------------------------------------------------------
# Union[Enum, scalar] — stealing rule and explicit cast
# ---------------------------------------------------------------------------


class _Value(enum.Enum):
    FOO = 1
    BAR = 2


class TestEnumScalarUnion:
    """Stealing rule (enum > scalar > str) and explicit .TYPE cast for Union[Enum, scalar]."""

    def test_enum_steals_from_str_by_name(self) -> None:
        """'FOO' matches enum member by name even in Union[Enum, str]."""
        T = make_target("value", _Value | str, default="x")
        result = confarg.load(T, argv=["--value", "FOO"], env={})
        assert result.value is _Value.FOO

    def test_enum_steals_from_str_by_value(self) -> None:
        """'1' matches enum member by value even in Union[Enum, str]."""
        T = make_target("value", _Value | str, default="x")
        result = confarg.load(T, argv=["--value", "1"], env={})
        assert result.value is _Value.FOO

    def test_str_cast_escapes_enum_stealing(self) -> None:
        """--value.str FOO forces str even when FOO is an enum member name."""
        T = make_target("value", _Value | str, default="x")
        result = confarg.load(T, argv=["--value.str", "FOO"], env={})
        assert result.value == "FOO"
        assert type(result.value) is str

    def test_str_cast_non_member_string(self) -> None:
        """--value.str with a value not matching any enum member still produces str."""
        T = make_target("value", _Value | str, default="x")
        result = confarg.load(T, argv=["--value.str", "hello"], env={})
        assert result.value == "hello"

    def test_enum_steals_from_int_by_value(self) -> None:
        """'1' matches enum member by value in Union[Enum, int]."""
        T = make_target("value", _Value | int, default=0)
        result = confarg.load(T, argv=["--value", "1"], env={})
        assert result.value is _Value.FOO

    def test_int_cast_escapes_enum_stealing(self) -> None:
        """--value.int 1 forces int even when 1 is an enum member value."""
        T = make_target("value", _Value | int, default=0)
        result = confarg.load(T, argv=["--value.int", "1"], env={})
        assert result.value == 1
        assert type(result.value) is int

    def test_int_cast_hex(self) -> None:
        """--value.int 0x1 forces int parsing via int(s, 0)."""
        T = make_target("value", _Value | int, default=0)
        result = confarg.load(T, argv=["--value.int", "0x1"], env={})
        assert result.value == 1
        assert type(result.value) is int

    def test_enum_priority_over_int_regardless_of_declaration_order(self) -> None:
        """Enum wins over int even when int is declared first in the union."""
        T = make_target("value", int | _Value, default=0)
        result = confarg.load(T, argv=["--value", "1"], env={})
        assert result.value is _Value.FOO

    def test_str_fallback_when_no_enum_match(self) -> None:
        """Non-matching string falls through to str when enum doesn't match."""
        T = make_target("value", _Value | str, default="x")
        result = confarg.load(T, argv=["--value", "UNKNOWN"], env={})
        assert result.value == "UNKNOWN"
        assert type(result.value) is str


class TestCastDict:
    """Tagged ``{__cast__, __value__}`` dict for explicit typing in config files."""

    def test_cast_str_in_union_enum_str(self, tmp_toml) -> None:
        """Config file with __cast__ forces str even in Union[Enum, str]."""
        T = make_target("value", _Value | str, default="x")
        path = tmp_toml('[value]\n__cast__ = "str"\n__value__ = "FOO"\n')
        result = confarg.load(T, argv=[], env={}, files=[path])
        assert result.value == "FOO"
        assert type(result.value) is str

    def test_cast_int_in_union_enum_int(self, tmp_toml) -> None:
        """Config file with __cast__ forces int even in Union[Enum, int]."""
        T = make_target("value", _Value | int, default=0)
        path = tmp_toml('[value]\n__cast__ = "int"\n__value__ = 1\n')
        result = confarg.load(T, argv=[], env={}, files=[path])
        assert result.value == 1
        assert type(result.value) is int

    def test_cast_unknown_type_raises(self, tmp_toml) -> None:
        """Unknown __cast__ type raises ConfargError."""
        T = make_target("value", _Value | str, default="x")
        path = tmp_toml('[value]\n__cast__ = "uuid"\n__value__ = "abc"\n')
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(T, argv=[], env={}, files=[path])

    def test_cast_not_held_by_a_fixed_tuple_field_is_refused_alike(self, tmp_toml) -> None:
        """A pin naming a type the field does not hold is refused, defaulted or not (BUG-210).

        The defaulted side once read the pin as an index patch and built the default
        silently; both sides now refuse it the same way.
        """
        WithDefault = make_target("u", tuple[int, int], default=(0, 0))
        WithoutDefault = make_target("u", tuple[int, int])
        path = tmp_toml('[u]\n__cast__ = "int"\n__value__ = 5\n')
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="does not hold"):
            confarg.load(WithDefault, argv=[], env={}, files=[path])
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="does not hold"):
            confarg.load(WithoutDefault, argv=[], env={}, files=[path])

    def test_cast_not_held_by_a_variant_union_field_is_refused_alike(self, tmp_toml) -> None:
        """A pin naming no variant of `tuple[int, int] | None` is refused, defaulted or not."""
        WithDefault = make_target("u", tuple[int, int] | None, default=(0, 0))
        WithoutDefault = make_target("u", tuple[int, int] | None)
        path = tmp_toml('[u]\n__cast__ = "int"\n__value__ = 5\n')
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="does not hold"):
            confarg.load(WithDefault, argv=[], env={}, files=[path])
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="does not hold"):
            confarg.load(WithoutDefault, argv=[], env={}, files=[path])

    def test_cast_held_by_a_union_variant_is_honored_alike(self, tmp_toml) -> None:
        """A pin naming a variant the union holds is honored, defaulted or not (BUG-210)."""
        WithDefault = make_target("u", int | tuple[int, int], default=(0, 0))
        WithoutDefault = make_target("u", int | tuple[int, int])
        path = tmp_toml('[u]\n__cast__ = "int"\n__value__ = 5\n')
        assert confarg.load(WithDefault, argv=[], env={}, files=[path]).u == 5
        assert confarg.load(WithoutDefault, argv=[], env={}, files=[path]).u == 5

    def test_cast_str_held_by_a_variant_union_field_with_default(self, tmp_toml) -> None:
        """A pin naming the str of `tuple[int, int] | str` is honored with a default too."""
        WithDefault = make_target("u", tuple[int, int] | str, default=(0, 0))
        path = tmp_toml('[u]\n__cast__ = "str"\n__value__ = "5"\n')
        assert confarg.load(WithDefault, argv=[], env={}, files=[path]).u == "5"

    def test_cast_not_held_by_a_leaf_field_is_refused(self, tmp_toml) -> None:
        """A pin may not escape the field's type: an int at a str field is refused."""
        T = make_target("u", str)
        path = tmp_toml('[u]\n__cast__ = "int"\n__value__ = 5\n')
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="does not hold"):
            confarg.load(T, argv=[], env={}, files=[path])


# ---------------------------------------------------------------------------
# Path
# ---------------------------------------------------------------------------


class TestPath:
    """Path leaf type parsing."""

    def test_path_from_cli(self, loader: ConfargLoader) -> None:
        """Parse a Path from a CLI arg."""
        WithPath = make_target("location", Path, default=Path())
        result = loader.load(WithPath, argv=["--location", "/tmp/foo"], env={})
        assert result.location == Path("/tmp/foo")

    def test_path_from_env(self, loader: ConfargLoader) -> None:
        """Parse a Path from an env var."""
        WithPath = make_target("location", Path, default=Path())
        result = loader.load(WithPath, argv=[], env={"MYAPP_LOCATION": "/var/log"}, env_prefix="MYAPP_")
        assert result.location == Path("/var/log")


class TestAnEmptyValueIsNoPath:
    """An empty value at a ``Path`` is refused, as at an ``int``, never read as ``Path('.')`` (BUG-365).

    ``Path('')`` is ``Path('.')``, but ``open('')`` and ``os.stat('')`` fail: a cleared variable
    (``APP_OUT=``) would silently write to the working directory. ``.`` spells "here".
    """

    _HINT = "Cannot coerce str '' to Path at 'out': an empty value names no path; '.' is the current directory"

    def test_on_argv(self, loader: ConfargLoader) -> None:
        """``--out ''`` is refused on every front-end."""
        WithPath = make_target("out", Path, default=Path("build"))
        with pytest.raises(TypeCoercionError, match=re.escape(self._HINT)):
            loader.load(WithPath, argv=["--out", ""], env={})

    def test_in_the_environment(self) -> None:
        """A cleared variable is refused, not read as the working directory."""
        WithPath = make_target("out", Path, default=Path("build"))
        with pytest.raises(TypeCoercionError, match=re.escape(self._HINT)):
            confarg.load(WithPath, argv=[], env={"APP_OUT": ""}, env_prefix="APP_")

    def test_in_a_file(self, tmp_json) -> None:
        """A file's empty string is refused as the text channels' empty token is."""
        WithPath = make_target("out", Path, default=Path("build"))
        with pytest.raises(TypeCoercionError, match=re.escape(self._HINT)):
            confarg.load(WithPath, argv=[], env={}, files=[tmp_json('{"out": ""}')])

    def test_an_optional_path_offers_the_none_remedy(self) -> None:
        """At ``Path | None`` the variant's refusal then says how to spell ``None``, as ``UUID | None``'s does."""
        WithPath = make_target("out", Path | None, default=None)
        with pytest.raises(TypeCoercionError) as info:
            confarg.load(WithPath, argv=["--out", ""], env={})
        assert str(info.value) == f"{self._HINT}. To set this field to None, pass 'none' or 'null'."

    def test_an_empty_item_is_refused(self) -> None:
        """An empty item of a ``list[Path]`` is no path either."""
        WithPaths = make_target("outs", list[Path], default_factory=list)
        with pytest.raises(TypeCoercionError, match=r"Cannot coerce str '' to Path at 'outs\[1\]'"):
            confarg.load(WithPaths, argv=["--outs", "a", ""], env={})

    def test_the_current_directory_is_spelled_dot(self, loader: ConfargLoader) -> None:
        """``.`` still builds the working directory."""
        WithPath = make_target("out", Path, default=Path("build"))
        assert loader.load(WithPath, argv=["--out", "."], env={}).out == Path()


# ---------------------------------------------------------------------------
# Decimal
# ---------------------------------------------------------------------------


class TestDecimal:
    """``Decimal`` is a leaf with no registration, read alike from every channel."""

    def test_from_cli(self, loader: ConfargLoader) -> None:
        """``--price 1.1`` is the decimal the text spells."""
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        result = loader.load(WithPrice, argv=["--price", "1.1"], env={})
        assert result.price == Decimal("1.1")
        assert type(result.price) is Decimal

    def test_from_env(self, loader: ConfargLoader) -> None:
        """An environment variable reads as the CLI does."""
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        result = loader.load(WithPrice, argv=[], env={"MYAPP_PRICE": "1.1"}, env_prefix="MYAPP_")
        assert result.price == Decimal("1.1")

    @pytest.mark.parametrize(
        ("fixture", "content"),
        [("tmp_yaml", "price: 1.1\n"), ("tmp_json", '{"price": 1.1}'), ("tmp_toml", "price = 1.1\n")],
        ids=["yaml", "json", "toml"],
    )
    def test_a_file_float_reads_as_written(self, request, loader: ConfargLoader, fixture: str, content: str) -> None:
        """A file's ``1.1`` is ``Decimal('1.1')``, as argv's is, not the float's binary expansion."""
        path = request.getfixturevalue(fixture)(content)
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        assert loader.load(WithPrice, argv=[], env={}, files=[path]).price == Decimal("1.1")

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(5, Decimal(5)), ("1.10", Decimal("1.10")), (float("inf"), Decimal("Infinity"))],
    )
    def test_a_native_value_reads(self, value: object, expected: Decimal) -> None:
        """An int, a str and a special float from a file are each the decimal they spell."""
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        assert str(confarg.from_dict(WithPrice, {"price": value}).price) == str(expected)

    def test_a_bool_is_refused(self) -> None:
        """A real ``bool`` is no decimal, as it is no int or float."""
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Cannot coerce bool True to Decimal at 'price'"):
            confarg.from_dict(WithPrice, {"price": True})

    def test_a_malformed_token_is_a_coercion_error(self, loader: ConfargLoader) -> None:
        """``--price abc`` is refused by confarg, not by a raw ``decimal.InvalidOperation``."""
        WithPrice = make_target("price", Decimal, default=Decimal(0))
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Cannot coerce str 'abc' to Decimal at 'price'"):
            loader.load(WithPrice, argv=["--price", "abc"], env={})

    def test_a_default_is_laid(self, loader: ConfargLoader) -> None:
        """A ``Decimal`` default is the base layer, so a reference reads it."""
        Prices = make_dataclass(
            "Prices",
            [("base", Decimal, field(default=Decimal("1.5"))), ("total", Decimal, field(default=Decimal(0)))],
        )
        assert loader.load(Prices, argv=["--total", "${base * 2}"], env={}).total == Decimal("3.0")


# ---------------------------------------------------------------------------
# UUID
# ---------------------------------------------------------------------------

_UUID_TEXT = "12345678-1234-5678-1234-567812345678"


class TestUUID:
    """``UUID`` is a leaf with no registration, read from its text."""

    def test_from_cli(self, loader: ConfargLoader) -> None:
        """``--id <text>`` is the UUID the text spells."""
        WithId = make_target("id", UUID, default=UUID(int=0))
        assert loader.load(WithId, argv=["--id", _UUID_TEXT], env={}).id == UUID(_UUID_TEXT)

    def test_from_env(self, loader: ConfargLoader) -> None:
        """An environment variable reads as the CLI does."""
        WithId = make_target("id", UUID, default=UUID(int=0))
        assert loader.load(WithId, argv=[], env={"MYAPP_ID": _UUID_TEXT}, env_prefix="MYAPP_").id == UUID(_UUID_TEXT)

    def test_from_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """A file's text reads as the CLI's does."""
        WithId = make_target("id", UUID, default=UUID(int=0))
        path = tmp_yaml(f"id: {_UUID_TEXT}\n")
        assert loader.load(WithId, argv=[], env={}, files=[path]).id == UUID(_UUID_TEXT)

    def test_a_number_is_refused(self) -> None:
        """A file's number is refused by confarg, not by a raw ``AttributeError`` from ``UUID()``."""
        WithId = make_target("id", UUID, default=UUID(int=0))
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Cannot coerce int 5 to UUID at 'id'"):
            confarg.from_dict(WithId, {"id": 5})

    def test_a_malformed_token_is_refused(self, loader: ConfargLoader) -> None:
        """Text that spells no UUID is refused."""
        WithId = make_target("id", UUID, default=UUID(int=0))
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="Cannot coerce str 'nope' to UUID at 'id'"):
            loader.load(WithId, argv=["--id", "nope"], env={})


# ---------------------------------------------------------------------------
# The date and time types
# ---------------------------------------------------------------------------

_DAY = date(2021, 2, 3)
_PLUS_2 = timezone(timedelta(hours=2))
_COERCION = confarg.exceptions.TypeCoercionError


def _when() -> type:
    return make_target("when", date, default=date(2000, 1, 1))


def _at() -> type:
    return make_target("at", datetime, default=datetime(2000, 1, 1))


def _t() -> type:
    return make_target("t", time, default=time(0))


def _span() -> type:
    return make_target("span", timedelta, default=timedelta(0))


def _tz() -> type:
    return make_target("tz", timezone, default=UTC)


class TestDate:
    """``date`` is a leaf with no registration, read from the text ``date.fromisoformat`` reads."""

    def test_from_cli(self, loader: ConfargLoader) -> None:
        """``--when 2021-02-03`` is the date the text spells."""
        assert loader.load(_when(), argv=["--when", "2021-02-03"], env={}).when == _DAY

    def test_from_env(self, loader: ConfargLoader) -> None:
        """An environment variable reads as the CLI does."""
        assert loader.load(_when(), argv=[], env={"MYAPP_WHEN": "20210203"}, env_prefix="MYAPP_").when == _DAY

    @pytest.mark.parametrize(
        ("fixture", "content"),
        [
            ("tmp_yaml", "when: 2021-02-03\n"),
            ("tmp_toml", "when = 2021-02-03\n"),
            ("tmp_json", '{"when": "2021-02-03"}'),
            ("tmp_yaml", "when: '2021-W05-3'\n"),
        ],
        ids=["yaml-native", "toml-native", "json-text", "yaml-week-date"],
    )
    def test_from_file(self, request, loader: ConfargLoader, fixture: str, content: str) -> None:
        """A file's native date and a file's text are the same date."""
        path = request.getfixturevalue(fixture)(content)
        assert loader.load(_when(), argv=[], env={}, files=[path]).when == _DAY

    def test_a_datetime_text_is_refused(self, loader: ConfargLoader) -> None:
        """A datetime's text is no date, and the message names the form a date takes."""
        with pytest.raises(
            _COERCION,
            match=(
                r"Cannot coerce str '2021-02-03T00:00' to date at 'when':"
                r" a date is ISO 8601 text, such as '2021-02-03'$"
            ),
        ):
            loader.load(_when(), argv=["--when", "2021-02-03T00:00"], env={})

    @pytest.mark.parametrize(
        ("fixture", "content"),
        [("tmp_yaml", "when: 2021-02-03 10:20:30\n"), ("tmp_toml", "when = 2021-02-03T00:00:00\n")],
        ids=["yaml", "toml-midnight"],
    )
    def test_a_native_datetime_is_refused(self, request, loader: ConfargLoader, fixture: str, content: str) -> None:
        """A file's datetime is refused as its text is, a midnight one included, though it is a ``date`` subclass."""
        path = request.getfixturevalue(fixture)(content)
        with pytest.raises(_COERCION, match=r"Cannot coerce datetime .* to date at 'when': a date is ISO 8601 text"):
            loader.load(_when(), argv=[], env={}, files=[path])

    def test_a_reference_writes_the_iso_text(self, loader: ConfargLoader) -> None:
        """An interpolation writes a date as its dump does."""
        Named = make_dataclass("Named", [("when", date, field(default=_DAY)), ("name", str, field(default=""))])
        assert loader.load(Named, argv=["--name", "log-${when}.txt"], env={}).name == "log-2021-02-03.txt"


class TestDatetime:
    """``datetime`` is a leaf read from the text ``datetime.fromisoformat`` reads, or a date at midnight."""

    def test_from_cli_keeps_the_offset(self, loader: ConfargLoader) -> None:
        """An offset is kept as written: nothing is converted to UTC or to local time."""
        at = loader.load(_at(), argv=["--at", "2021-02-03T10:20:30+02:00"], env={}).at
        assert at == datetime(2021, 2, 3, 10, 20, 30, tzinfo=_PLUS_2)
        assert at.utcoffset() == timedelta(hours=2)

    @pytest.mark.parametrize(
        ("fixture", "content"),
        [
            ("tmp_yaml", "at: 2021-02-03\n"),
            ("tmp_toml", "at = 2021-02-03\n"),
            ("tmp_json", '{"at": "2021-02-03"}'),
        ],
        ids=["yaml-native", "toml-native", "json-text"],
    )
    def test_a_date_is_its_midnight(self, request, loader: ConfargLoader, fixture: str, content: str) -> None:
        """A file's native date reads as its text does, as the midnight that starts it."""
        path = request.getfixturevalue(fixture)(content)
        at = loader.load(_at(), argv=[], env={}, files=[path]).at
        assert at == datetime(2021, 2, 3)
        assert type(at) is datetime

    def test_a_timestamp_is_refused(self, loader: ConfargLoader) -> None:
        """A Unix timestamp is no ISO 8601 text."""
        with pytest.raises(_COERCION, match=r"to datetime at 'at': a datetime is ISO 8601 text, such as"):
            loader.load(_at(), argv=["--at", "1612347630"], env={})

    def test_an_expression_computes_with_the_objects(self, loader: ConfargLoader) -> None:
        """``${start + span}`` adds a duration to a datetime, each read as its object."""
        Window = make_dataclass(
            "Window",
            [
                ("start", datetime, field(default=datetime(2000, 1, 1))),
                ("span", timedelta, field(default=timedelta(0))),
                ("end", datetime, field(default=datetime(2000, 1, 1))),
            ],
        )
        argv = ["--start", "2021-02-03T10:00", "--span", "PT1H30M", "--end", "${start + span}"]
        assert loader.load(Window, argv=argv, env={}).end == datetime(2021, 2, 3, 11, 30)


class TestTime:
    """``time`` is a leaf read from the text ``time.fromisoformat`` reads; a number is refused."""

    def test_from_cli(self, loader: ConfargLoader) -> None:
        """``--t 10:20`` is ten twenty, the hour first."""
        assert loader.load(_t(), argv=["--t", "10:20"], env={}).t == time(10, 20)

    @pytest.mark.parametrize(
        ("fixture", "content"),
        [("tmp_toml", "t = 10:20:30\n"), ("tmp_yaml", "t: '10:20:30'\n")],
        ids=["toml-native", "yaml-quoted"],
    )
    def test_from_file(self, request, loader: ConfargLoader, fixture: str, content: str) -> None:
        """TOML's native local time and YAML's quoted text are the same time."""
        path = request.getfixturevalue(fixture)(content)
        assert loader.load(_t(), argv=[], env={}, files=[path]).t == time(10, 20, 30)

    def test_yaml_s_base_60_number_is_refused_naming_the_quote(self, loader: ConfargLoader, tmp_yaml) -> None:
        """YAML 1.1 reads an unquoted ``10:20`` as 620; the refusal says so and how to write the time."""
        path = tmp_yaml("t: 10:20\n")
        with pytest.raises(
            _COERCION,
            match=(
                r"Cannot coerce int 620 to time at 't': a time is ISO 8601 text, such as '10:20:30';"
                r" YAML reads an unquoted 10:20 as the base-60 number 620, so quote it$"
            ),
        ):
            loader.load(_t(), argv=[], env={}, files=[path])

    def test_a_small_number_is_refused_with_no_yaml_clause(self, loader: ConfargLoader, tmp_json) -> None:
        """An int below 60 is no base-60 reading, so the refusal names the form alone."""
        path = tmp_json('{"t": 5}')
        with pytest.raises(_COERCION, match=r"to time at 't': a time is ISO 8601 text, such as '10:20:30'$"):
            loader.load(_t(), argv=[], env={}, files=[path])


class TestTimedelta:
    """``timedelta`` is a leaf read from an ISO 8601 duration; a number is refused."""

    @pytest.mark.parametrize("text", ["PT1H30M", "pt1h30m", "PT1.5H", "PT90M", "PT5400S"])
    def test_from_cli(self, loader: ConfargLoader, text: str) -> None:
        """Every spelling of ninety minutes reads as ninety minutes."""
        assert loader.load(_span(), argv=["--span", text], env={}).span == timedelta(minutes=90)

    def test_from_env(self, loader: ConfargLoader) -> None:
        """A negative duration is a minus before its length."""
        assert loader.load(_span(), argv=[], env={"MYAPP_SPAN": "-P1W"}, env_prefix="MYAPP_").span == timedelta(days=-7)

    @pytest.mark.parametrize("text", ["90", "1:30", "1:30:00", "1 day, 0:00:00", "P1M"])
    def test_any_other_text_is_refused(self, loader: ConfargLoader, text: str) -> None:
        """Seconds, colon forms, Python's ``str()`` and a variable unit name the ISO form instead."""
        with pytest.raises(_COERCION, match=r"to timedelta at 'span': a duration is ISO 8601 text, such as 'PT1H30M'$"):
            loader.load(_span(), argv=["--span", text], env={})

    def test_yaml_s_base_60_number_is_refused(self, loader: ConfargLoader, tmp_yaml) -> None:
        """YAML 1.1 reads an unquoted ``1:30:00`` as 5400; quoting it would not help, so the hint does not say to."""
        path = tmp_yaml("span: 1:30:00\n")
        with pytest.raises(
            _COERCION,
            match=(
                r"Cannot coerce int 5400 to timedelta at 'span': a duration is ISO 8601 text, such as 'PT1H30M';"
                r" YAML reads an unquoted 1:30:00 as the base-60 number 5400$"
            ),
        ):
            loader.load(_span(), argv=[], env={}, files=[path])

    def test_a_float_is_refused(self, loader: ConfargLoader, tmp_json) -> None:
        """A number of seconds is a number, whatever its type."""
        path = tmp_json('{"span": 90.5}')
        with pytest.raises(_COERCION, match=r"Cannot coerce float 90.5 to timedelta at 'span'"):
            loader.load(_span(), argv=[], env={}, files=[path])


class TestTimezone:
    """``timezone`` is a leaf read from a UTC offset, as a datetime's text ends with one."""

    @pytest.mark.parametrize(("text", "expected"), [("+02:00", _PLUS_2), ("Z", UTC), ("z", UTC)])
    def test_from_cli(self, loader: ConfargLoader, text: str, expected: timezone) -> None:
        """An offset, or ``Z`` in either case."""
        assert loader.load(_tz(), argv=["--tz", text], env={}).tz == expected

    def test_from_file(self, loader: ConfargLoader, tmp_yaml) -> None:
        """YAML reads an unquoted offset as text."""
        path = tmp_yaml("tz: +02:00\n")
        assert loader.load(_tz(), argv=[], env={}, files=[path]).tz == _PLUS_2

    def test_utc_is_refused(self, loader: ConfargLoader) -> None:
        """Python's ``str()`` of a timezone is no ISO 8601 offset."""
        with pytest.raises(
            _COERCION,
            match=r"to timezone at 'tz': a timezone is an ISO 8601 offset, such as '\+02:00' or 'Z'$",
        ):
            loader.load(_tz(), argv=["--tz", "UTC"], env={})


class TestDateAndDatetimeUnion:
    """A date's text meets ``date | datetime`` by the stealing rule: declaration order breaks the tie."""

    @pytest.mark.parametrize(
        ("tp", "expected"),
        [(date | datetime, _DAY), (datetime | date, datetime(2021, 2, 3))],
        ids=["date-first", "datetime-first"],
    )
    def test_a_date_text_goes_to_the_first_declared(self, loader: ConfargLoader, tp: object, expected: date) -> None:
        """Both are registered leaves, one rank, so the one declared first takes a date's text."""
        result = loader.load(make_target("v", tp, default=None), argv=["--v", "2021-02-03"], env={}).v
        assert result == expected
        assert type(result) is type(expected)

    def test_a_datetime_text_goes_to_datetime(self, loader: ConfargLoader) -> None:
        """The date refuses a datetime's text, whichever is declared first."""
        V = make_target("v", date | datetime, default=None)
        assert loader.load(V, argv=["--v", "2021-02-03T10:00"], env={}).v == datetime(2021, 2, 3, 10)

    def test_a_date_dumps_as_a_cast_where_datetime_comes_first(self) -> None:
        """Its bare text would read back as a midnight datetime, so the dump pins it."""
        V = make_target("v", datetime | date, default=None)
        dumped = confarg.dump(V(v=_DAY))
        assert dumped == {"v": {"__cast__": "date", "__value__": "2021-02-03"}}
        assert confarg.build(V, dumped).v == _DAY

    def test_text_no_date_reads_is_a_string(self, loader: ConfargLoader) -> None:
        """``str | date`` reads a date's text as a date, and any other as the string."""
        V = make_target("v", str | date, default="")
        assert loader.load(V, argv=["--v", "2021-02-03"], env={}).v == _DAY
        assert loader.load(V, argv=["--v", "soon"], env={}).v == "soon"


# ---------------------------------------------------------------------------
# Literal
# ---------------------------------------------------------------------------


class TestLiteral:
    """Literal type parsing."""

    def test_literal_valid_value(self) -> None:
        """Parse a valid Literal value from CLI."""
        WithLiteral = make_target("mode", Literal["fast", "slow"], default="fast")
        result = confarg.load(WithLiteral, argv=["--mode", "slow"], env={})
        assert result.mode == "slow"

    def test_literal_default(self) -> None:
        """Literal keeps its default when not provided."""
        WithLiteral = make_target("mode", Literal["fast", "slow"], default="fast")
        result = confarg.load(WithLiteral, argv=[], env={})
        assert result.mode == "fast"

    def test_literal_invalid_raises(self) -> None:
        """Providing an invalid Literal value raises an error."""
        WithLiteral = make_target("mode", Literal["fast", "slow"], default="fast")
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(WithLiteral, argv=["--mode", "turbo"], env={})

    @pytest.mark.parametrize("token", ["none", "null"])
    def test_literal_none_from_str_token(self, token: str) -> None:
        """'none'/'null' tokens coerce to None in Literal[None, str]."""
        WithLiteral = make_target("value", Literal[None, "toto"], default="toto")
        result = confarg.load(WithLiteral, argv=["--value", token], env={})
        assert result.value is None

    def test_literal_int_stealing_over_str(self) -> None:
        """Int member is preferred over str member for Literal["16", 16]."""
        WithLiteral = make_target("value", Literal["16", 16], default=16)
        result = confarg.load(WithLiteral, argv=["--value", "16"], env={})
        assert result.value == 16
        assert type(result.value) is int

    def test_literal_int_hex_notation(self) -> None:
        """Hex notation resolves to the matching int member."""
        WithLiteral = make_target("value", Literal["16", 16], default=16)
        result = confarg.load(WithLiteral, argv=["--value", "0x10"], env={})
        assert result.value == 16
        assert type(result.value) is int

    def test_literal_int_hex_no_match_raises(self) -> None:
        """Hex value that doesn't match any Literal member raises an error."""
        WithLiteral = make_target("value", Literal["16", 16], default=16)
        with pytest.raises(confarg.exceptions.ConfargError):
            confarg.load(WithLiteral, argv=["--value", "0xF"], env={})

    def test_literal_over_enum_accepts_native_value(self) -> None:
        """A Literal over an Enum member accepts the member's value from a config file.

        ``dump()`` writes the Enum member's value, so a native string carrying that
        value must build the member — the same text ``--color red`` already builds
        on the CLI (BUG-32).
        """
        WithEnumLiteral = make_target("color", Literal[Color.RED], default=Color.RED)
        result = confarg.build(WithEnumLiteral, {"color": "red"})
        assert result.color is Color.RED

    def test_literal_over_enum_accepts_native_name(self) -> None:
        """A Literal over an Enum member also accepts the member's name from a file."""
        WithEnumLiteral = make_target("color", Literal[Color.RED], default=Color.RED)
        result = confarg.build(WithEnumLiteral, {"color": "RED"})
        assert result.color is Color.RED

    def test_literal_over_enum_round_trips(self) -> None:
        """dump() then build() returns the same object for a Literal over an Enum."""
        WithEnumLiteral = make_target("color", Literal[Color.RED], default=Color.RED)
        obj = WithEnumLiteral(color=Color.RED)
        dumped = confarg.dump(obj)
        assert dumped == {"color": "red"}
        assert confarg.build(WithEnumLiteral, dumped) == obj


# Members PEP 586 forbids, on purpose: the tests below check that confarg refuses them.
_FLOAT_LITERAL = Literal[1.0, 2.5]  # ty: ignore[invalid-type-form]  # a float member, on purpose
_ONE_FLOAT_LITERAL = Literal[1.0]  # ty: ignore[invalid-type-form]  # a float member, on purpose
_COMPLEX_LITERAL = Literal[1j]  # ty: ignore[invalid-type-form]  # a complex member, on purpose
_FLOAT_BESIDE_STR_LITERAL = Literal["a", 1.5]  # ty: ignore[invalid-type-form]  # a float member, on purpose


class TestALiteralMemberIsWhatPep586Allows:
    """A member PEP 586 forbids is refused wherever a value reaches it; a bytes member reads as nothing."""

    @pytest.mark.parametrize("value", [1, 1.0, "1.0"])
    def test_a_file_value_meets_the_forbidden_member(self, value: object) -> None:
        """Every value is refused naming the member, a file's as a token's."""
        WithFloatLiteral = make_target("x", _FLOAT_LITERAL, default=2.5)
        with pytest.raises(
            TypeCoercionError,
            match=re.escape("Literal[1.0, 2.5] at 'x': its member 1.0 is of type float"),
        ):
            confarg.build(WithFloatLiteral, {"x": value})

    @pytest.mark.parametrize(
        ("tp", "value"),
        [
            pytest.param(_COMPLEX_LITERAL, 1j, id="complex"),
            pytest.param(_FLOAT_BESIDE_STR_LITERAL, "a", id="beside-a-str-member"),
            pytest.param(dict[str, _ONE_FLOAT_LITERAL], {"k": 1.0}, id="dict-value"),
            pytest.param(list[_ONE_FLOAT_LITERAL] | list[str], ["a"], id="below-a-union-branch"),
            pytest.param(Optional[_ONE_FLOAT_LITERAL], None, id="optional-none"),
        ],
    )
    def test_the_forbidden_member_is_refused_wherever_it_is_reached(self, tp: object, value: object) -> None:
        """No other branch takes the value instead, and a None does not slip past the annotation."""
        Target = make_target("x", tp, default=None)
        with pytest.raises(TypeCoercionError, match=r"is of type (float|complex); a Literal member is"):
            confarg.build(Target, {"x": value})

    def test_a_lone_bytes_member_is_an_unsupported_leaf(self) -> None:
        """``Literal[b'ab']`` holds nothing confarg reads, as ``bytes`` does not."""
        WithBytesLiteral = make_target("x", Literal[b"ab"], default=b"ab")
        with pytest.raises(TypeCoercionError, match=re.escape("Unsupported leaf type Literal[b'ab'] at 'x'")):
            confarg.load(WithBytesLiteral, argv=["--x", "ab"], env={})
        assert confarg.load(WithBytesLiteral, argv=[], env={}).x == b"ab"

    def test_a_bytes_member_is_spelled_by_no_token(self) -> None:
        """The bytes member is skipped: the token its ``str()`` spells no longer matches it."""
        WithBytesMember = make_target("x", Literal[b"ab", "cd"], default="cd")
        with pytest.raises(TypeCoercionError, match=re.escape("to Literal['cd'] at 'x'")):
            confarg.load(WithBytesMember, argv=["--x", "b'ab'"], env={})

    def test_a_bytes_member_is_held_by_no_file(self) -> None:
        """A file's bytes value, which YAML's ``!!binary`` spells, is refused naming the members left."""
        WithBytesMember = make_target("x", Literal[b"ab", "cd"], default="cd")
        with pytest.raises(TypeCoercionError, match=re.escape("to Literal['cd'] at 'x'")):
            confarg.build(WithBytesMember, {"x": b"ab"})

    def test_a_union_refusal_names_the_branch_it_skipped(self) -> None:
        """``bytes | int`` refuses ``'ab'`` saying no value reads as bytes, not that the value is wrong.

        A ``bytes`` instance is taken, the one reading such a leaf has (BUG-293).
        """
        WithBytesOrInt = make_target("x", bytes | int, default=0)
        with pytest.raises(TypeCoercionError, match=re.escape("at 'x':\n  bytes: no leaf type confarg reads")):
            confarg.build(WithBytesOrInt, {"x": "ab"})
        assert confarg.build(WithBytesOrInt, {"x": b"ab"}).x == b"ab"


# ---------------------------------------------------------------------------
# Annotated
# ---------------------------------------------------------------------------


class TestAnnotated:
    """Annotated type parsing (metadata ignored)."""

    def test_annotated_int(self, loader: ConfargLoader) -> None:
        """Annotated[int, ...] parses as plain int."""
        WithAnnotated = make_target("value", Annotated[int, "some metadata"], default=0)
        result = loader.load(WithAnnotated, argv=["--value", "42"], env={})
        assert result.value == 42

    def test_annotated_default(self, loader: ConfargLoader) -> None:
        """Annotated field keeps its default."""
        WithAnnotated = make_target("value", Annotated[int, "some metadata"], default=0)
        result = loader.load(WithAnnotated, argv=[], env={})
        assert result.value == 0


# ---------------------------------------------------------------------------
# Type alias (3.12+)
# ---------------------------------------------------------------------------


class TestTypeAlias:
    """Python 3.12+ type alias support (``type HostPort = tuple[str, int]``)."""

    def test_type_alias_default(self, loader: ConfargLoader) -> None:
        """Field using a type alias keeps its default."""
        result = loader.load(WithHostPort, argv=[], env={})
        assert result.endpoint == ("localhost", 80)

    def test_type_alias_from_cli(self, loader: ConfargLoader) -> None:
        """Field using a type alias is parsed from CLI args."""
        result = loader.load(WithHostPort, argv=["--endpoint", "myhost", "9090"], env={})
        assert result.endpoint == ("myhost", 9090)

    def test_type_alias_from_env(self, loader: ConfargLoader) -> None:
        """Field using a type alias is parsed from indexed env vars."""
        result = loader.load(
            WithHostPort,
            argv=[],
            env={"MYAPP_ENDPOINT__0": "envhost", "MYAPP_ENDPOINT__1": "443"},
            env_prefix="MYAPP_",
        )
        assert result.endpoint == ("envhost", 443)


class TestTypeAlias312:
    """Python 3.12 ``type X = ...`` alias shapes: scalar, dataclass, union, annotated."""

    # ------------------------------------------------------------------
    # type Alias = int  (scalar alias)
    # ------------------------------------------------------------------

    def test_scalar_alias_from_cli(self, loader: ConfargLoader) -> None:
        """Type Alias = int — field parsed from CLI."""
        target = make_target("value", AliasInt)
        result = loader.load(target, argv=["--value", "42"], env={})
        assert result.value == 42

    def test_scalar_alias_from_env(self, loader: ConfargLoader) -> None:
        """Type Alias = int — field parsed from env var."""
        target = make_target("value", AliasInt)
        result = loader.load(target, argv=[], env={"MYAPP_VALUE": "99"}, env_prefix="MYAPP_")
        assert result.value == 99

    def test_scalar_alias_default(self, loader: ConfargLoader) -> None:
        """Type Alias = int — default value is preserved."""
        target = make_target("value", AliasInt, default=7)
        result = loader.load(target, argv=[], env={})
        assert result.value == 7

    # ------------------------------------------------------------------
    # type Alias = MyDataClass  (dataclass alias)
    # ------------------------------------------------------------------

    def test_dc_alias_from_cli(self, loader: ConfargLoader) -> None:
        """Type Alias = DbConfig — nested fields parsed from CLI."""
        result = loader.load(
            WithAliasDc,
            argv=["--db.host", "localhost", "--db.port", "5432", "--db.name", "mydb"],
            env={},
        )
        assert result.db == DbConfig(host="localhost", port=5432, name="mydb")

    def test_dc_alias_from_env(self, loader: ConfargLoader) -> None:
        """Type Alias = DbConfig — nested fields parsed from env vars."""
        result = loader.load(
            WithAliasDc,
            argv=[],
            env={"MYAPP_DB__HOST": "envhost", "MYAPP_DB__PORT": "3306", "MYAPP_DB__NAME": "envdb"},
            env_prefix="MYAPP_",
        )
        assert result.db == DbConfig(host="envhost", port=3306, name="envdb")

    # ------------------------------------------------------------------
    # type Alias = DC1 | DC2  (union alias)
    # ------------------------------------------------------------------

    def test_union_alias_first_variant_from_cli(self) -> None:
        """Type Alias = DbConfig | CacheConfig — first variant from CLI — vanilla only.

        CLI integrations only register ``--service.class`` for union fields;
        auto-disambiguation from provided fields is a vanilla-parser feature.
        """
        result = confarg.load(
            WithAliasUnion,
            argv=["--service.host", "db.local", "--service.port", "5432", "--service.name", "prod"],
            env={},
        )
        assert result.service == DbConfig(host="db.local", port=5432, name="prod")

    def test_union_alias_second_variant_from_cli(self) -> None:
        """Type Alias = DbConfig | CacheConfig — second variant from CLI — vanilla only."""
        result = confarg.load(
            WithAliasUnion,
            argv=["--service.enabled", "true", "--service.ttl", "600"],
            env={},
        )
        assert result.service == CacheConfig(enabled=True, ttl=600)

    def test_union_alias_first_variant_from_env(self, loader: ConfargLoader) -> None:
        """Type Alias = DbConfig | CacheConfig — first variant resolved from env vars."""
        result = loader.load(
            WithAliasUnion,
            argv=[],
            env={"MYAPP_SERVICE__HOST": "db.local", "MYAPP_SERVICE__PORT": "5432", "MYAPP_SERVICE__NAME": "prod"},
            env_prefix="MYAPP_",
        )
        assert result.service == DbConfig(host="db.local", port=5432, name="prod")

    # ------------------------------------------------------------------
    # type Alias = Annotated[DC1 | DC2, metadata]  (annotated alias)
    # ------------------------------------------------------------------

    def test_annotated_alias_first_variant_from_cli(self) -> None:
        """Type Alias = Annotated[DC1 | DC2, meta] — first variant from CLI — vanilla only."""
        result = confarg.load(
            WithAliasAnnotated,
            argv=["--service.host", "db.local", "--service.port", "5432", "--service.name", "prod"],
            env={},
        )
        assert result.service == DbConfig(host="db.local", port=5432, name="prod")

    def test_annotated_alias_second_variant_from_cli(self) -> None:
        """Type Alias = Annotated[DC1 | DC2, meta] — second variant from CLI — vanilla only."""
        result = confarg.load(
            WithAliasAnnotated,
            argv=["--service.enabled", "true", "--service.ttl", "600"],
            env={},
        )
        assert result.service == CacheConfig(enabled=True, ttl=600)

    def test_annotated_alias_matches_unannotated_alias(self, loader: ConfargLoader) -> None:
        """Annotated alias produces same result as plain union alias (env-based disambiguation)."""
        union_result = loader.load(
            WithAliasUnion,
            argv=[],
            env={"MYAPP_SERVICE__ENABLED": "true", "MYAPP_SERVICE__TTL": "300"},
            env_prefix="MYAPP_",
        )
        annotated_result = loader.load(
            WithAliasAnnotated,
            argv=[],
            env={"MYAPP_SERVICE__ENABLED": "true", "MYAPP_SERVICE__TTL": "300"},
            env_prefix="MYAPP_",
        )
        assert union_result.service == annotated_result.service


type _IntOrStr = int | str
type _Cyclic = _CyclicToo | int  # ty: ignore[cyclic-type-alias-definition]  # a union holding itself, refused on purpose
type _CyclicToo = _Cyclic | str  # ty: ignore[cyclic-type-alias-definition]  # a union holding itself, refused on purpose
type _Json = int | str | list[_Json] | dict[str, _Json]
type _PingList = int | list[_PongList]
type _PongList = int | list[_PingList]
type _NoneAlias = None
type _AnnotatedCycle = Annotated[_CycleBack, "m"] | int  # ty: ignore[cyclic-type-alias-definition]  # refused on purpose
type _CycleBack = _AnnotatedCycle | str  # ty: ignore[cyclic-type-alias-definition]  # refused on purpose


class TestAnAliasedUnionVariant:
    """A variant that resolves to a union is spread into its own, as typing spreads one written inline (BUG-278)."""

    @pytest.mark.parametrize(
        ("tp", "variants"),
        [
            pytest.param(AliasIntOrFloat | bool, [int, float, bool], id="spread-in-place"),
            pytest.param(Annotated[int | float, "m"] | bool, [int, float, bool], id="annotated"),
            pytest.param(Optional[AliasIntOrFloat], [int, float, type(None)], id="optional"),
            pytest.param(AliasMaybeInt | int, [int, type(None)], id="a-duplicate-is-dropped"),
            pytest.param(_IntOrStr | AliasIntOrFloat, [int, str, float], id="the-first-occurrence-keeps-its-place"),
            pytest.param(_IntOrStr | str, [int, str], id="a-duplicate-of-a-spread-variant-is-dropped"),
        ],
    )
    def test_the_variants_are_the_inline_unions(self, tp: Any, variants: list[Any]) -> None:
        """The variants every walk reads, in the order typing gives the inline spelling."""
        assert [_resolve_type(v) for v in _union_args(tp)] == variants

    @pytest.mark.parametrize(
        ("tp", "kept"),
        [
            pytest.param(AliasInt | int, [AliasInt], id="the-alias-first"),
            pytest.param(int | AliasInt, [int], id="the-class-first"),
        ],
    )
    def test_a_variant_reading_as_an_earlier_one_is_dropped(self, tp: Any, kept: list[Any]) -> None:
        """Of two variants reading alike, the first is kept as written: the alias is ``int`` to every walk."""
        assert _union_args(tp) == kept

    @pytest.mark.parametrize(
        "tp",
        [
            pytest.param(Annotated[None, "m"] | None, id="annotated-none-first"),
            pytest.param(_NoneAlias | None, id="aliased-none-first"),
            pytest.param(_NoneAlias | int, id="aliased-none-only"),
        ],
    )
    def test_a_none_variant_is_none_whatever_writes_it(self, tp: Any) -> None:
        """A wrapper around ``None`` adds nothing a walk reads: the one None variant is ``NoneType``."""
        assert [v for v in _union_args(tp) if v is not int] == [type(None)]
        assert _allows_none(tp)

    def test_an_aliased_none_reads_the_none_word(self, loader: ConfargLoader) -> None:
        """``_NoneAlias | int`` takes ``None`` from a token, as ``None | int`` does, on every front-end."""
        Target = make_target("x", _NoneAlias | int, default=0)
        assert loader.load(Target, argv=["--x", "None"], env={}).x is None
        assert loader.load(Target, argv=["--x", "3"], env={}).x == 3

    @pytest.mark.parametrize("value", [3, 2.5, True])
    def test_a_file_value_reaches_the_aliased_leaves(self, value: object) -> None:
        """A file's int, float and bool are each taken by the variant of their own type."""
        assert confarg.build(WithAliasedVariants, {"num": value}).num == value

    @pytest.mark.parametrize("tp", [AliasIntOrFloat | bool, Annotated[int | float, "m"] | bool])
    def test_a_root_target_reaches_the_aliased_leaves(self, tp: Any) -> None:
        """A root target is no field, whose ``Annotated`` ``get_type_hints`` strips: the union walk spreads it."""
        assert confarg.build(tp, {"__root__": 2.5}) == 2.5

    def test_a_file_none_is_an_aliased_none(self) -> None:
        """A file's null at ``AliasMaybeInt | str`` is the ``None`` variant, read back from its dump."""
        obj = WithAliasedVariants(maybe=None)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            dumped = confarg.dump(obj)
        assert confarg.build(WithAliasedVariants, dumped) == obj

    def test_a_union_containing_itself_is_refused(self) -> None:
        """``type A = B | int; type B = A | str`` is refused naming an alias of the cycle, as mypy and pyright do.

        A ``TypeError``, as ``register_leaf_type`` raises for a key no value reaches: an annotation
        no type checker accepts is a programming mistake, which ``except ConfargError`` must not
        swallow. The field's own alias is resolved before any walk reads its variants, so the alias
        the walk meets again may be the other one.
        """
        Target = make_target("x", _Cyclic, default=0)
        with pytest.raises(TypeError, match=r"^_Cyclic(Too)? is a union holding itself"):
            confarg.build(Target, {"x": 3})

    def test_a_cycle_through_an_annotated_names_the_alias(self) -> None:
        """The walk meets the alias again, not the ``Annotated`` around it, and names the alias."""
        with pytest.raises(TypeError, match=r"^_AnnotatedCycle is a union holding itself"):
            _union_args(_AnnotatedCycle)


class TestATypingExtensionsAlias:
    """An alias ``typing_extensions`` builds is a wrapper too, whatever its class (its own before 3.15)."""

    def test_its_union_is_read(self) -> None:
        """``TypeAliasType("IntOrFloat", int | float)`` reads as the alias ``type`` statement writes."""
        IntOrFloat = typing_extensions.TypeAliasType("IntOrFloat", int | float)  # noqa: UP040  # the class under test
        Target = make_target("x", IntOrFloat | bool, default=0)
        assert confarg.load(Target, argv=["--x", "2.5"], env={}).x == 2.5


class TestARecursiveAlias:
    """An alias recursing through a collection, as a JSON type does, is walked once per alias."""

    def test_a_recursive_alias_reads_its_values(self) -> None:
        """The Literal check stops at an alias it is already walking, rather than recursing forever."""
        Target = make_target("j", _Json, default=0)
        assert confarg.build(Target, {"j": [1, {"a": "b"}]}).j == [1, {"a": "b"}]
        assert confarg.load(Target, argv=["--j", "3"], env={}).j == 3

    def test_a_refusal_at_it_names_the_alias_met_again(self) -> None:
        """The message spells the alias, then its own name where the alias comes round again (BUG-316)."""
        Target = make_target("j", _Json, default=0)
        with pytest.raises(TypeCoercionError) as exc_info:
            confarg.build(Target, {"j": 1.5})
        assert str(exc_info.value) == "Cannot coerce float 1.5 to int | str | list[_Json] | dict[str, _Json] at 'j'"

    def test_a_refusal_below_a_collection_of_it_names_it_too(self) -> None:
        """An alias reached through an argument is spelled once, and by its name inside itself."""
        Target = make_target("j", list[_Json], default=None)
        with pytest.raises(TypeCoercionError) as exc_info:
            confarg.build(Target, {"j": [1.5]})
        assert str(exc_info.value) == "Cannot coerce float 1.5 to int | str | list[_Json] | dict[str, _Json] at 'j[0]'"

    def test_two_aliases_holding_each_other_end(self) -> None:
        """Aliases holding each other end too: the one nested is named, as each holds itself through the other."""
        assert _spell_type(_PingList) == "int | list[_PongList]"
