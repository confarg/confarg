# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Hypothesis-based property tests: round-trip coercion, name construction, merge priority invariants."""

from __future__ import annotations

import dataclasses
import json
import keyword
import warnings

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

import confarg
from confarg.dictexpr import escape_expressions
from confarg.exceptions import ConfargError, ConfargWarning
from tests.conftest import (
    Color,
    WithDefaults,
    cli_safe_strs,
    env_prefixes,
    leaf_bools,
    leaf_floats,
    leaf_ints,
    leaf_strs,
    make_target,
    valid_identifiers,
)

# ---------------------------------------------------------------------------
# Round-trip coercion: value -> str -> parse -> value
# ---------------------------------------------------------------------------


class TestRoundTripCoercion:
    """Property: value -> string -> parse produces the original value."""

    @given(value=leaf_ints)
    def test_int_round_trip(self, value: int) -> None:
        """Int survives string round-trip via CLI."""
        result = confarg.load(WithDefaults, argv=["--count", str(value)], env={})
        assert result.count == value

    @given(value=leaf_floats)
    def test_float_round_trip(self, value: float) -> None:
        """Float survives string round-trip via CLI."""
        result = confarg.load(WithDefaults, argv=["--rate", str(value)], env={})
        # Use approximate comparison for floats
        assert abs(result.rate - value) < 1e-6

    @given(value=leaf_bools)
    def test_bool_round_trip(self, value: bool) -> None:  # noqa: FBT001
        """Bool survives string round-trip via env."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": str(value).lower()}, env_prefix="MYAPP_")
        assert result.verbose is value

    @example("--A")
    @given(value=leaf_strs)
    def test_str_round_trip(self, value: str) -> None:
        """Str survives round-trip via CLI, dashed values included (expression syntax escaped with $${...}).

        Dev Notes:
            docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value
        """
        result = confarg.load(WithDefaults, argv=[f"--name={escape_expressions(value)}"], env={})
        assert result.name == value

    @example("${count}")
    @example("$${count}")
    @example("a ${count} $${x} ${")
    @given(value=leaf_strs)
    def test_str_dump_build_round_trip(self, value: str) -> None:
        """Any text an object holds builds back from its dump as that text, never as an expression (BUG-318)."""
        obj = WithDefaults(name=value)
        assert confarg.build(WithDefaults, confarg.dump(obj)) == obj
        assert confarg.from_dict(WithDefaults, confarg.dump(obj)) == obj

    @example("${count}")
    @example("$${count}")
    @example("a ${count} $${x} ${")
    @given(value=leaf_strs)
    def test_str_resolve_round_trip(self, value: str) -> None:
        """Any text a configuration spells reads back from its resolved dict as that text, by every reader (BUG-326)."""
        merged = confarg.merge(WithDefaults, argv=[f"--name={escape_expressions(value)}"], env={})
        resolved = confarg.resolve(WithDefaults, merged)
        assert confarg.from_dict(WithDefaults, resolved).name == value
        assert confarg.build(WithDefaults, resolved).name == value
        assert confarg.resolve(WithDefaults, resolved) == resolved

    @example("0x10")
    @example("1e400")
    @example("nan")
    @given(text=st.from_regex(r"\A[-+]?(0[xob])?[0-9a-f_.]{1,6}(e[-+]?[0-9]{1,3})?\Z"))
    def test_number_resolve_round_trip(self, text: str) -> None:
        """A number's text reads back from the resolved dict as ``build()`` reads it, at every type that takes it."""
        for tp in (int | float, int | str, float | str, bool | float | str):
            target = dataclasses.make_dataclass("Target", [("x", tp)])
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ConfargWarning)
                merged = confarg.merge(target, argv=[f"--x={text}"], env={})
                try:
                    built = confarg.build(target, merged)
                except ConfargError:
                    continue
                resolved = confarg.resolve(target, merged)
                assert repr(confarg.from_dict(target, resolved)) == repr(built)
                assert repr(confarg.resolve(target, resolved)) == repr(resolved)

    @given(value=leaf_ints)
    def test_int_round_trip_env(self, value: int) -> None:
        """Int survives string round-trip via env."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_COUNT": str(value)}, env_prefix="MYAPP_")
        assert result.count == value

    @given(value=leaf_floats)
    def test_float_round_trip_env(self, value: float) -> None:
        """Float survives string round-trip via env."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_RATE": str(value)}, env_prefix="MYAPP_")
        assert abs(result.rate - value) < 1e-6


# ---------------------------------------------------------------------------
# Env var name construction (real property tests)
# ---------------------------------------------------------------------------

_no_dunder = valid_identifiers.filter(lambda s: "__" not in s and not keyword.iskeyword(s))


class TestEnvNameConstruction:
    """Property: the library reads env vars using the uppercased field name."""

    @given(field_name=_no_dunder, value=leaf_strs)
    def test_flat_field_read_from_uppercase_env(self, field_name: str, value: str) -> None:
        """FIELD_NAME.upper() in env maps to field_name on the dataclass."""
        target = make_target(field_name, str, default="")
        result = confarg.load(
            target,
            argv=[],
            env={f"MYAPP_{field_name.upper()}": escape_expressions(value)},
            env_prefix="MYAPP_",
        )
        assert getattr(result, field_name) == value

    @given(
        prefix=env_prefixes.filter(lambda s: "__" not in s),
        value=leaf_strs,
    )
    def test_prefixed_env_reads_field(self, prefix: str, value: str) -> None:
        """PREFIX__NAME env var maps to field 'name' with env_prefix=PREFIX."""
        target = make_target("name", str, default="")
        result = confarg.load(target, argv=[], env={f"{prefix}__NAME": escape_expressions(value)}, env_prefix=prefix)
        assert result.name == value


# ---------------------------------------------------------------------------
# Merge priority invariant
# ---------------------------------------------------------------------------


class TestMergePriorityInvariant:
    """Property: CLI always overrides env, env always overrides config."""

    @example(cli_val="--A", env_val="x")
    @given(cli_val=cli_safe_strs, env_val=leaf_strs)
    def test_cli_beats_env(self, cli_val: str, env_val: str) -> None:
        """CLI value always wins over env value for the same field, dashed values included.

        Dev Notes:
            docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value
        """
        result = confarg.load(
            WithDefaults,
            argv=[f"--name={escape_expressions(cli_val)}"],
            env={"MYAPP_NAME": escape_expressions(env_val)},
            env_prefix="MYAPP_",
        )
        assert result.name == cli_val

    @given(cli_val=leaf_ints, env_val=leaf_ints)
    def test_cli_beats_env_int(self, cli_val: int, env_val: int) -> None:
        """CLI int always wins over env int."""
        result = confarg.load(
            WithDefaults,
            argv=["--count", str(cli_val)],
            env={"MYAPP_COUNT": str(env_val)},
            env_prefix="MYAPP_",
        )
        assert result.count == cli_val

    @given(env_val=leaf_strs)
    @settings(max_examples=50, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_env_beats_config(self, env_val: str, tmp_path) -> None:
        """Env value always wins over config file value."""
        config_file = tmp_path / "config.toml"
        config_file.write_text('name = "from_config"\n')
        result = confarg.load(
            WithDefaults,
            argv=[],
            env={"MYAPP_NAME": escape_expressions(env_val)},
            env_prefix="MYAPP_",
            files=[config_file],
        )
        assert result.name == env_val

    @example(cli_val="--A", env_val="x")
    @given(cli_val=cli_safe_strs, env_val=leaf_strs)
    @settings(max_examples=50, suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_cli_beats_config(self, cli_val: str, env_val: str, tmp_path) -> None:
        """CLI value always wins over config file value, dashed values included.

        Dev Notes:
            docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value
        """
        config_file = tmp_path / "config.toml"
        config_file.write_text('name = "from_config"\n')
        result = confarg.load(
            WithDefaults,
            argv=[f"--name={escape_expressions(cli_val)}"],
            env={"MYAPP_NAME": escape_expressions(env_val)},
            env_prefix="MYAPP_",
            files=[config_file],
        )
        assert result.name == cli_val


# ---------------------------------------------------------------------------
# Bool coercion strings
# ---------------------------------------------------------------------------

_VALID_BOOL_STRINGS = frozenset(["true", "True", "TRUE", "1", "yes", "on", "false", "False", "FALSE", "0", "no", "off"])


class TestBoolCoercionProperty:
    """Property: standard truthy/falsy strings coerce correctly; others raise."""

    @given(val=st.sampled_from(sorted(["true", "True", "TRUE", "1", "yes", "on"])))
    def test_truthy_strings(self, val: str) -> None:
        """All truthy strings coerce to True."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": val}, env_prefix="MYAPP_")
        assert result.verbose is True

    @given(val=st.sampled_from(sorted(["false", "False", "FALSE", "0", "no", "off"])))
    def test_falsy_strings(self, val: str) -> None:
        """All falsy strings coerce to False."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": val}, env_prefix="MYAPP_")
        assert result.verbose is False

    @given(
        val=st.text(
            alphabet=st.characters(whitelist_categories=("L", "N")),
            min_size=1,
            max_size=20,
        ).filter(lambda s: s not in _VALID_BOOL_STRINGS),
    )
    @settings(max_examples=50)
    def test_invalid_bool_string_raises(self, val: str) -> None:
        """Strings outside the recognised bool set raise TypeCoercionError."""
        with pytest.raises(confarg.exceptions.TypeCoercionError):
            confarg.load(WithDefaults, argv=[], env={"MYAPP_VERBOSE": val}, env_prefix="MYAPP_")


# ---------------------------------------------------------------------------
# Collection round-trip
# ---------------------------------------------------------------------------


class TestCollectionRoundTrip:
    """Property: collection values survive round-trip through CLI."""

    @given(values=st.lists(leaf_ints, min_size=0, max_size=10))
    def test_list_round_trip(self, values: list[int]) -> None:
        """List of ints survives CLI round-trip."""
        WithList = make_target("items", list[int], default_factory=list)
        args = ["--items"] + [str(v) for v in values] if values else []
        result = confarg.load(WithList, argv=args, env={})
        assert result.items == values

    @given(values=st.lists(leaf_ints, min_size=1, max_size=10))
    def test_list_indexed_round_trip(self, values: list[int]) -> None:
        """List of ints via indexed args survives round-trip."""
        WithList = make_target("items", list[int], default_factory=list)
        args: list[str] = []
        for i, v in enumerate(values):
            args.extend([f"--items.{i}", str(v)])
        result = confarg.load(WithList, argv=args, env={})
        assert result.items == values

    @example(values=frozenset({"--A"}))
    @example(values=frozenset({""}))
    @example(values=frozenset({"["}))
    @example(values=frozenset({"[a"}))
    @example(values=frozenset({"[1]"}))
    @example(values=frozenset({"[]"}))
    @example(values=frozenset({'["a"]'}))
    @given(
        values=st.frozensets(
            leaf_strs,
            min_size=0,
            max_size=10,
        ),
    )
    def test_set_round_trip(self, values: frozenset[str]) -> None:
        """Set of strings survives CLI round-trip, empty and dashed elements included.

        Each element is one ``--tags=<value>`` occurrence: the ``=`` form carries
        a value the space form would take for a flag, and repeated occurrences
        accumulate into the set (expression syntax escaped with $${...}).
        A lone ``[``-led token is the whole value, read as a JSON list, so a set holding
        only such an element is spelled by the ``.json`` cast, which reads it as the item it is.

        Dev Notes:
            docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value
        """
        WithSet = make_target("tags", set[str], default_factory=set)
        lone_json_led = len(values) == 1 and next(iter(values)).startswith("[")
        args = (
            ["--tags.json", escape_expressions(json.dumps(sorted(values)))]
            if lone_json_led
            else [f"--tags={escape_expressions(v)}" for v in values]
        )
        result = confarg.load(WithSet, argv=args, env={})
        assert result.tags == set(values)

    @given(
        keys=st.lists(
            st.from_regex(r"[a-z][a-z0-9]{0,9}", fullmatch=True),
            min_size=0,
            max_size=5,
            unique=True,
        ),
        vals=st.lists(leaf_ints, min_size=0, max_size=5),
    )
    def test_dict_round_trip_env(self, keys: list[str], vals: list[int]) -> None:
        """Dict[str, int] survives round-trip through indexed env vars."""
        d = dict(zip(keys, vals, strict=False))
        WithDict = make_target("mapping", dict[str, int], default_factory=dict)
        env = {f"MYAPP_MAPPING__{k}": str(v) for k, v in d.items()}
        result = confarg.load(WithDict, argv=[], env=env, env_prefix="MYAPP_")
        assert result.mapping == d


# ---------------------------------------------------------------------------
# Enum round-trip
# ---------------------------------------------------------------------------


class TestEnumRoundTrip:
    """Property: every enum member round-trips through CLI and env."""

    @given(color=st.sampled_from(list(Color)))
    def test_enum_from_cli_value(self, color: Color) -> None:
        """Enum member round-trips via its .value string through CLI."""
        WithEnum = make_target("color", Color, default=Color.RED)
        result = confarg.load(WithEnum, argv=["--color", color.value], env={})
        assert result.color is color

    @given(color=st.sampled_from(list(Color)))
    def test_enum_from_env_value(self, color: Color) -> None:
        """Enum member round-trips via its .value string through env."""
        WithEnum = make_target("color", Color, default=Color.RED)
        result = confarg.load(WithEnum, argv=[], env={"MYAPP_COLOR": color.value}, env_prefix="MYAPP_")
        assert result.color is color

    @given(color=st.sampled_from(list(Color)))
    def test_enum_dump_load_identity(self, color: Color) -> None:
        """Dump then load gives the same enum member."""
        WithEnum = make_target("color", Color, default=Color.RED)
        obj = WithEnum(color=color)
        dumped = confarg.dump(obj)
        loaded = confarg.load(WithEnum, argv=[], env={"MYAPP_COLOR": dumped["color"]}, env_prefix="MYAPP_")
        assert loaded.color is color
