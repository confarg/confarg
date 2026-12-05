# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for argparse integration: populate_parser, from_namespace, FieldMeta."""

from __future__ import annotations

import abc
import argparse
from dataclasses import dataclass, field, make_dataclass
from enum import Enum
from typing import Annotated, Literal, NamedTuple

import pytest

import confarg
import confarg.cli.argparse as confargargparse
from confarg.cli import FieldMeta
from confarg.cli._spec import _get_field_docstrings, _struct_doc
from confarg.cli.argparse import from_namespace, make_parser, populate_parser

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _cleanup_custom_leaf_types(leaf_registry: None) -> None:
    """Restore both leaf registries after each test that registers a custom type."""


# ---------------------------------------------------------------------------
# Dataclasses used across tests
# ---------------------------------------------------------------------------


class _EsColor(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass
class _WithEnumStr:
    value: _EsColor | str = _EsColor.RED


class _EsStatus(Enum):
    OK = 1
    ERR = 2


@dataclass
class _WithEnumInt:
    value: _EsStatus | int = _EsStatus.OK


@dataclass
class _WithStrFloat:
    input: str | float


@dataclass
class _WithStrBool:
    input: str | bool


@dataclass
class Simple:
    """Simple dataclass for testing basic flag registration."""

    host: str
    """Database hostname."""

    port: int = 5432
    """Port to connect on."""

    debug: bool = False
    """Enable debug mode."""


@dataclass
class WithCollections:
    """Dataclass with collection-typed fields for testing."""

    tags: list[str] = field(default_factory=list)
    """List of tags."""

    coords: tuple[float, float] = (0.0, 0.0)
    """Fixed two-element tuple."""

    scores: tuple[int, ...] = ()
    """Variable-length tuple of ints."""


@dataclass
class DbConfig:
    """Database configuration."""

    host: str
    """Hostname."""

    port: int = 5432
    """Port."""


@dataclass
class AppConfig:
    """Top-level application configuration."""

    db: DbConfig
    debug: bool = False
    """Global debug flag."""


@dataclass
class _Inner:
    value: int = 0


@dataclass
class _Middle:
    inner: _Inner
    field: str = ""


@dataclass
class _DeepConfig:
    middle: _Middle
    name: str = ""


class Color(Enum):
    """Color enumeration for testing enum flag support."""

    RED = "red"
    GREEN = "green"
    BLUE = "blue"


@dataclass
class WithEnum:
    """Dataclass with an Enum field for testing."""

    color: Color = Color.RED
    """Favourite color."""


@dataclass
class WithLiteral:
    """Dataclass with a Literal field for testing."""

    level: Literal["debug", "info", "warning"] = "info"
    """Log level."""


@dataclass
class WithFieldMeta:
    """Dataclass with FieldMeta annotations for testing help and metavar."""

    port: Annotated[int, FieldMeta(help="TCP port.", metavar="PORT")] = 8080
    """Fallback docstring (should not appear — FieldMeta.help wins)."""


@dataclass
class WithMultiUnion:
    """Dataclass with a str | int union field (stealing rule registers cast flags)."""

    value: int | str = 0


@dataclass
class _StructVariantA:
    x: int = 0


@dataclass
class _StructVariantB:
    y: str = ""


@dataclass
class _WithStructUnion:
    item: _StructVariantA | _StructVariantB


@dataclass
class NoDocstrings:
    """Dataclass with no field docstrings for testing graceful fallback."""

    name: str
    count: int = 0


class _Hex:
    """Custom leaf type: hex-string → integer wrapper, used to test register_leaf_type."""

    __hash__ = None  # unhashable by design; only __eq__ is needed for assertions

    def __init__(self, value: int) -> None:
        self.value = value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Hex) and other.value == self.value


@dataclass
class _WithPairAndList:
    """A fixed-arity field and a list field, for the token after an ``=`` value."""

    pair: tuple[int, int] = (0, 0)
    xs: list[int] = field(default_factory=list)


@dataclass
class _WithHex:
    color: _Hex


# ---------------------------------------------------------------------------
# _get_field_docstrings
# ---------------------------------------------------------------------------


class TestGetFieldDocstrings:
    """Tests for _get_field_docstrings helper."""

    def test_extracts_docstrings(self) -> None:
        """Test that field docstrings are extracted correctly."""
        docs = _get_field_docstrings(Simple)
        assert docs["host"] == "Database hostname."
        assert docs["port"] == "Port to connect on."
        assert docs["debug"] == "Enable debug mode."

    def test_no_docstrings(self) -> None:
        """Test that a class with no docstrings returns an empty dict."""
        docs = _get_field_docstrings(NoDocstrings)
        assert docs == {}

    def test_dynamic_class_returns_empty(self) -> None:
        """Test that dynamically created dataclasses return an empty docstring dict."""
        Dyn = make_dataclass("Dyn", [("x", int)])
        assert _get_field_docstrings(Dyn) == {}


# ---------------------------------------------------------------------------
# populate_parser — flag registration
# ---------------------------------------------------------------------------


class TestPopulateParser:
    """Tests for populate_parser flag registration."""

    def _flags(self, dc_type) -> set[str]:
        parser = argparse.ArgumentParser()
        populate_parser(dc_type, parser)
        return {s for a in parser._actions for s in a.option_strings}

    def test_simple_flags_registered(self) -> None:
        """Test that simple fields register the expected CLI flags."""
        flags = self._flags(Simple)
        assert "--host" in flags
        assert "--port" in flags
        assert "--debug" in flags
        assert "--no-debug" not in flags

    def test_nested_flags_registered(self) -> None:
        """Test that nested dataclass fields register dot-separated flags."""
        flags = self._flags(AppConfig)
        assert "--db.host" in flags
        assert "--db.port" in flags
        assert "--debug" in flags

    def test_collection_flags(self) -> None:
        """Test that collection fields register the expected flags."""
        flags = self._flags(WithCollections)
        assert "--tags" in flags
        assert "--coords" in flags
        assert "--scores" in flags

    def test_enum_flag(self) -> None:
        """Test that Enum fields register choices from enum members."""
        parser = argparse.ArgumentParser()
        populate_parser(WithEnum, parser)
        color_action = next(a for a in parser._actions if "--color" in a.option_strings)
        assert color_action.choices is not None
        assert set(color_action.choices) == {"RED", "GREEN", "BLUE", "red", "green", "blue"}

    def test_literal_flag(self) -> None:
        """Test that Literal fields register choices from literal values."""
        parser = argparse.ArgumentParser()
        populate_parser(WithLiteral, parser)
        level_action = next(a for a in parser._actions if "--level" in a.option_strings)
        assert level_action.choices is not None
        assert set(level_action.choices) == {"debug", "info", "warning"}

    def test_literal_none_choices_include_tokens(self) -> None:
        """Literal[None, str] choices include 'none'/'null' so argparse accepts them."""

        @dataclass
        class WithNoneLiteral:
            value: Literal[None, "toto"] = "toto"

        parser = argparse.ArgumentParser()
        populate_parser(WithNoneLiteral, parser)
        action = next(a for a in parser._actions if "--value" in a.option_strings)
        assert action.choices is not None
        assert "none" in action.choices
        assert "null" in action.choices
        assert "toto" in action.choices

    def test_choices_still_reject_a_plain_out_of_domain_value(self) -> None:
        """Widening choices for ``${...}`` must not disable the check for ordinary values."""
        parser = argparse.ArgumentParser()
        populate_parser(WithLiteral, parser)
        with pytest.raises(SystemExit):
            parser.parse_args(["--level", "nope"])

    def test_choices_admit_an_unresolved_expression(self) -> None:
        """A ``${...}`` token parses; its domain is only knowable after resolution."""
        parser = argparse.ArgumentParser()
        populate_parser(WithLiteral, parser)
        assert parser.parse_args(["--level", "${other}"]).level == "${other}"

    def test_choices_still_render_natively_in_usage(self) -> None:
        """The permissive container keeps argparse's own ``{a,b}`` metavar."""
        parser = argparse.ArgumentParser()
        populate_parser(WithLiteral, parser)
        assert "{debug,info,warning}" in parser.format_usage()

    def test_dict_field_registers_only_the_whole_value_flag(self) -> None:
        """A dict field gets the bare --mapping JSON flag; its keys are registered from argv."""

        @dataclass
        class WithDict:
            mapping: dict[str, int] = field(default_factory=dict)

        parser = argparse.ArgumentParser()
        populate_parser(WithDict, parser, argv=[])
        flags = {a.option_strings[0] for a in parser._actions if a.option_strings}
        assert "--mapping" in flags
        assert not any(f.startswith("--mapping.") for f in flags)
        assert "JSON" in parser.format_usage()

    def test_str_int_union_flag_registered(self) -> None:
        """Int | str registers --value and cast override flags (stealing rule applies)."""
        parser = argparse.ArgumentParser()
        populate_parser(WithMultiUnion, parser)
        dests = {a.dest for a in parser._actions}
        assert "value" in dests
        assert "value.str" in dests
        assert "value.int" in dests

    def test_struct_union_registers_class_tag_flag(self) -> None:
        """Multi-variant struct union gets --<field>.class and the bare whole-value flag."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithStructUnion, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--item.class" in flags
        assert "--item" in flags  # a whole variant object carries its own discriminator

    def test_struct_union_registers_variant_field_flags(self) -> None:
        """Multi-variant struct union also registers each variant's own field flags."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithStructUnion, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--item.x" in flags
        assert "--item.y" in flags

    def test_registered_leaf_type_flag(self) -> None:
        """A field whose type is registered as a leaf gets a single flat flag, not sub-flags."""
        confarg.register_leaf_type(_Hex, lambda s: _Hex(int(s, 16)))

        parser = argparse.ArgumentParser()
        populate_parser(_WithHex, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--color" in flags
        assert "--color.value" not in flags

    def test_argument_groups_for_nested(self) -> None:
        """Test that nested dataclasses create named argument groups."""
        parser = argparse.ArgumentParser()
        populate_parser(AppConfig, parser)
        group_titles = {g.title for g in parser._action_groups}
        assert "db" in group_titles

    def test_suppress_default_not_in_namespace(self) -> None:
        """Test that unprovided optional fields are absent from the namespace."""
        parser = argparse.ArgumentParser()
        populate_parser(Simple, parser)
        ns = parser.parse_args(["--host", "localhost"])
        assert "port" not in vars(ns)  # not provided → SUPPRESS keeps it absent
        assert "debug" not in vars(ns)


# ---------------------------------------------------------------------------
# populate_parser — help text
# ---------------------------------------------------------------------------


class TestHelpText:
    """Tests for help text generation in populate_parser."""

    def _help(self, dc_type, flag: str) -> str:
        parser = argparse.ArgumentParser()
        populate_parser(dc_type, parser)
        for action in parser._actions:
            if flag in action.option_strings:
                return action.help or ""
        return ""

    def test_docstring_used_as_help(self) -> None:
        """Test that field docstrings are used as help text."""
        h = self._help(Simple, "--host")
        assert "Database hostname" in h

    def test_default_appended_to_help(self) -> None:
        """Test that the default value is appended to help text."""
        h = self._help(Simple, "--port")
        assert "5432" in h

    def test_fieldmeta_help_overrides_docstring(self) -> None:
        """Test that FieldMeta.help overrides the field docstring."""
        h = self._help(WithFieldMeta, "--port")
        assert "TCP port." in h
        assert "Fallback" not in h

    def test_fieldmeta_metavar(self) -> None:
        """Test that FieldMeta.metavar is applied to the argparse action."""
        parser = argparse.ArgumentParser()
        populate_parser(WithFieldMeta, parser)
        action = next(a for a in parser._actions if "--port" in a.option_strings)
        assert action.metavar == "PORT"

    def test_no_docstring_no_crash(self) -> None:
        """Test that fields without docstrings do not cause a crash."""
        h = self._help(NoDocstrings, "--name")
        assert isinstance(h, str)

    def test_optional_field_help_includes_none_sentinel(self) -> None:
        """Help text for Optional[X] fields mentions 'none' and 'null'."""

        @dataclass
        class WithOpt:
            value: int | None = None

        h = self._help(WithOpt, "--value")
        assert "none" in h.lower()
        assert "null" in h.lower()


# ---------------------------------------------------------------------------
# from_namespace — round-trip
# ---------------------------------------------------------------------------


class TestFromNamespace:
    """Tests for from_namespace round-trip parsing."""

    def test_fixed_tuple_field(self) -> None:
        """Test that fixed-length tuple fields parse positional values."""
        parser = argparse.ArgumentParser()
        populate_parser(WithCollections, parser)
        argv = ["--coords", "1.5", "2.5"]
        ns = parser.parse_args(argv)
        result = from_namespace(WithCollections, ns, argv=argv)
        assert result.coords == (1.5, 2.5)

    def test_enum_field(self) -> None:
        """Test that Enum fields parse to the correct Enum member."""
        parser = argparse.ArgumentParser()
        populate_parser(WithEnum, parser)
        argv = ["--color", "BLUE"]
        ns = parser.parse_args(argv)
        result = from_namespace(WithEnum, ns, argv=argv)
        assert result.color == Color.BLUE

    def test_registered_leaf_type_round_trip(self) -> None:
        """A registered leaf type is coerced correctly end-to-end via argparse."""
        confarg.register_leaf_type(_Hex, lambda s: _Hex(int(s, 16)))

        parser = make_parser(_WithHex)
        argv = ["--color", "ff"]
        ns = parser.parse_args(argv)
        result = from_namespace(_WithHex, ns, argv=argv)
        assert isinstance(result.color, _Hex)
        assert result.color.value == 255

    def test_literal_none_cli(self) -> None:
        """--value none is accepted and coerced to None for Literal[None, str]."""

        @dataclass
        class WithNoneLiteral:
            value: Literal[None, "toto"] = "toto"

        parser = argparse.ArgumentParser()
        populate_parser(WithNoneLiteral, parser)
        argv = ["--value", "none"]
        ns = parser.parse_args(argv)
        result = from_namespace(WithNoneLiteral, ns, argv=argv)
        assert result.value is None

    def test_literal_int_stealing_cli(self) -> None:
        """--value 16 coerces to int 16 (not string '16') for Literal['16', 16]."""

        @dataclass
        class WithMixedLiteral:
            value: Literal["16", 16] = 16

        parser = argparse.ArgumentParser()
        populate_parser(WithMixedLiteral, parser)
        argv = ["--value", "16"]
        ns = parser.parse_args(argv)
        result = from_namespace(WithMixedLiteral, ns, argv=argv)
        assert result.value == 16
        assert type(result.value) is int

    def test_coexists_with_user_flags(self) -> None:
        """User can add their own flags; from_namespace ignores them."""
        parser = argparse.ArgumentParser()
        populate_parser(Simple, parser)
        parser.add_argument("--verbose", action="store_true")
        argv = ["--host", "h", "--verbose"]
        ns = parser.parse_args(argv)
        result = from_namespace(Simple, ns, argv=argv)
        assert result.host == "h"
        assert ns.verbose is True

    def test_enum_str_union_main_flag_registered(self) -> None:
        """Union[Enum, str] generates a --value flag (no choices restriction)."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnumStr, parser)
        dests = {a.dest for a in parser._actions}
        assert "value" in dests

    def test_enum_str_union_cast_flag_registered(self) -> None:
        """Union[Enum, str] generates a --value.str cast flag."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnumStr, parser)
        dests = {a.dest for a in parser._actions}
        assert "value.str" in dests

    def test_enum_int_union_cast_flag_registered(self) -> None:
        """Union[Enum, int] generates a --value.int cast flag."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnumInt, parser)
        dests = {a.dest for a in parser._actions}
        assert "value.int" in dests
        assert "value.str" not in dests  # only scalar types present in union

    def test_enum_str_cast_via_argparse(self) -> None:
        """--value.str red forces str even when 'red' is an enum member value."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnumStr, parser)
        argv = ["--value.str", "red"]
        ns = parser.parse_args(argv)
        result = from_namespace(_WithEnumStr, ns, argv=argv)
        assert result.value == "red"
        assert type(result.value) is str

    def test_enum_int_cast_via_argparse(self) -> None:
        """--value.int 1 forces int even when 1 is an enum member value."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnumInt, parser)
        argv = ["--value.int", "1"]
        ns = parser.parse_args(argv)
        result = from_namespace(_WithEnumInt, ns, argv=argv)
        assert result.value == 1
        assert type(result.value) is int

    def test_str_float_main_flag_registered(self) -> None:
        """Str | float registers --input (no enum required)."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithStrFloat, parser)
        assert "input" in {a.dest for a in parser._actions}

    def test_str_bool_main_flag_registered(self) -> None:
        """Str | bool registers --input (no enum required)."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithStrBool, parser)
        assert "input" in {a.dest for a in parser._actions}

    def test_struct_union_field_inferred_without_class_tag(self) -> None:
        """Struct union field is constructed from variant fields alone, no --item.class needed."""
        parser = argparse.ArgumentParser(allow_abbrev=False)
        populate_parser(_WithStructUnion, parser)
        argv = ["--item.x", "42"]
        ns = parser.parse_args(argv)
        result = from_namespace(_WithStructUnion, ns, argv=argv, env={})
        assert isinstance(result.item, _StructVariantA)
        assert result.item.x == 42

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            pytest.param(["--pair=[1,2]", "3"], _WithPairAndList(pair=(1, 2)), id="fixed-arity-whole-value"),
            pytest.param(["--xs+=[1,2]", "3"], _WithPairAndList(xs=[1, 2]), id="json-array-append"),
        ],
    )
    def test_the_token_after_an_equals_value_is_the_hosts_positional(
        self,
        argv: list[str],
        expected: _WithPairAndList,
    ) -> None:
        """The token after an ``=`` value is the host's own positional: argparse binds the ``=`` text alone.

        ``--pair=[1,2] 3`` was refused as a stray although argparse bound the ``3`` to the host's
        positional (BUG-345); the append, which asks the same question since, must not be.
        """
        parser = argparse.ArgumentParser()
        parser.add_argument("rest", nargs="*")
        populate_parser(_WithPairAndList, parser, argv=argv)
        ns = parser.parse_args(argv)
        assert ns.rest == ["3"]
        assert from_namespace(_WithPairAndList, ns, argv=argv, env={}) == expected

    def test_a_run_ends_where_the_parser_reads_an_option(self) -> None:
        """A run ends at a token the parser itself reads as an option, a negative number the host registered included.

        argparse reads ``-1`` as a value unless the host registered an option spelled like a
        negative number; the parser's own classification is asked, so the two agree (BUG-332).
        """
        argv = ["--xs", "2", "-1"]
        parser = argparse.ArgumentParser()
        parser.add_argument("-1", dest="one", action="store_true")
        populate_parser(_WithPairAndList, parser, argv=argv)
        ns = parser.parse_args(argv)
        assert ns.one is True
        assert from_namespace(_WithPairAndList, ns, argv=argv, env={}) == _WithPairAndList(xs=[2])


# ---------------------------------------------------------------------------
# Config file support in populate_parser / from_namespace
# ---------------------------------------------------------------------------


class TestConfigFileSupport:
    """Config files can be passed via --config flag or the files= parameter."""

    def test_multiple_config_files_merged(self, tmp_path) -> None:
        """Later config files in the list override earlier ones."""
        cfg1 = tmp_path / "base.toml"
        cfg1.write_text('host = "base"\nport = 1000\n')
        cfg2 = tmp_path / "override.toml"
        cfg2.write_text("port = 2000\n")
        parser = argparse.ArgumentParser()
        populate_parser(Simple, parser)
        args = ["--config", str(cfg1), str(cfg2)]
        ns = parser.parse_args(args)
        result = from_namespace(Simple, ns, env={}, argv=args)
        assert result.host == "base"
        assert result.port == 2000

    def test_subkey_config_deep_flags(self) -> None:
        """--config.<path> flags are generated for every mount point, recursively (BUG-88)."""
        parser = argparse.ArgumentParser()
        populate_parser(_DeepConfig, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--config.middle" in flags
        assert "--config.middle.inner" in flags


# ---------------------------------------------------------------------------
# Index spellings are accepted but hidden from --help
# ---------------------------------------------------------------------------


class _HelpPoint(NamedTuple):
    """Namedtuple whose index spellings stay out of --help (BUG-80)."""

    x: int = 0
    y: int = 0


@dataclass
class _WithHelpPoint:
    pt: _HelpPoint = field(default_factory=_HelpPoint)


class _HelpTagged(NamedTuple):
    """Namedtuple whose fields carry their own help (BUG-112)."""

    name: str = "n"
    tags: list[str] = []  # noqa: RUF012  # a namedtuple field, never mutated
    """Labels attached to the point."""
    inner: _HelpPoint = _HelpPoint()


@dataclass
class _WithHelpTagged:
    tagged: _HelpTagged = field(default_factory=_HelpTagged)


@dataclass
class _WithHelpPatches:
    pair: tuple[str, str] = ("left", "right")
    items: list[int] = field(default_factory=lambda: [1, 2, 3])
    tags: dict[str, int] = field(default_factory=dict)


# Every kind of collection-patch flag argv registers: a fixed tuple's and a list's element,
# a delete, an append, a dict key and a cast (Q-2).
_PATCH_ARGV = ["--pair.0", "a", "--items.0", "5", "--items.1-", "--items+", "4", "--tags.k", "3", "--items.json", "[1]"]
_PATCH_FLAGS = ["--pair.0", "--items.0", "--items.1-", "--items+", "--tags.k", "--items.json"]


class TestHelpHidesIndexSpellings:
    """Index spellings patch a position; --help advertises the name spellings (BUG-80)."""

    def test_namedtuple_index_flags_hidden(self) -> None:
        """A namedtuple's per-index flags are accepted but absent from --help."""
        parser = make_parser(_WithHelpPoint, config_flag="")
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--pt.x" in flags
        assert "--pt.0" in flags
        assert "--pt.-1" in flags
        help_text = parser.format_help()
        assert "--pt.x" in help_text
        assert "--pt.0" not in help_text
        assert "--pt.-1" not in help_text

    def test_namedtuple_name_flag_help_names_its_position(self) -> None:
        """The advertised name spelling tells the field's position, since its index flags are hidden."""
        parser = make_parser(_WithHelpPoint, config_flag="")
        helps = {s: a.help for a in parser._actions for s in a.option_strings}
        assert helps["--pt.x"] == "(index 0) (default: 0)"
        assert helps["--pt.y"] == "(index 1) (default: 0)"

    def test_namedtuple_field_help_is_a_struct_fields_with_its_position(self) -> None:
        """Every field of a namedtuple keeps its docstring and default, then names its position (BUG-112)."""
        parser = make_parser(_WithHelpTagged, config_flag="")
        helps = {s: a.help for a in parser._actions for s in a.option_strings}
        assert helps["--tagged.tags"] == "Labels attached to the point. (index 1) (default: [])"
        assert helps["--tagged.inner"] == "(index 2) (default: _HelpPoint(x=0, y=0)) (positional order: x, y)"
        assert helps["--tagged.inner.x"] == "(index 0) (default: 0)"

    def test_patch_flags_hidden_when_typed(self) -> None:
        """Every collection-patch flag argv registers is accepted but kept out of --help (Q-2)."""
        parser = make_parser(_WithHelpPatches, config_flag="", argv=_PATCH_ARGV)
        flags = {s for a in parser._actions for s in a.option_strings}
        help_text = parser.format_help()
        assert "--items" in help_text
        assert [f for f in _PATCH_FLAGS if f not in flags or f in help_text] == []


class TestMakeParser:
    """make_parser creates a pre-populated ArgumentParser with safe defaults."""

    def test_allow_abbrev_false_by_default(self) -> None:
        """make_parser disables abbreviation matching by default."""
        parser = make_parser(Simple)
        assert parser.allow_abbrev is False

    def test_allow_abbrev_override(self) -> None:
        """make_parser forwards allow_abbrev=True when explicitly requested."""
        parser = make_parser(Simple, allow_abbrev=True)
        assert parser.allow_abbrev is True

    def test_fields_populated(self) -> None:
        """make_parser registers the target's fields as arguments."""
        parser = make_parser(Simple)
        dests = {a.dest for a in parser._actions}
        assert "host" in dests
        assert "port" in dests
        assert "debug" in dests

    def test_kwargs_forwarded(self) -> None:
        """Extra kwargs (description, prog) are forwarded to ArgumentParser."""
        parser = make_parser(Simple, description="My app", prog="myapp")
        assert parser.description == "My app"
        assert parser.prog == "myapp"

    def test_parse_and_construct(self) -> None:
        """make_parser produces a parser that round-trips through from_namespace."""
        parser = make_parser(Simple, config_flag="")
        argv = ["--host", "localhost", "--port", "9999"]
        ns = parser.parse_args(argv)
        result = from_namespace(Simple, ns, argv=argv, env={})
        assert result.host == "localhost"
        assert result.port == 9999


# ---------------------------------------------------------------------------
# cli_prefix (argparse-specific: recovery via the Namespace, host-flag coexistence)
# ---------------------------------------------------------------------------


@dataclass
class _PrefixVariantA:
    x: int = 0


@dataclass
class _PrefixVariantB:
    y: int = 0


@dataclass
class _WithPrefixedHelp:
    pet: _PrefixVariantA | _PrefixVariantB = field(default_factory=_PrefixVariantA)


@dataclass
class _UndocumentedVariant:
    xs: list[int] = field(default_factory=list)


@dataclass
class _DocumentedVariant:
    """The documented variant."""

    y: int = 0


@dataclass
class _WithGroups:
    pet: _UndocumentedVariant | _DocumentedVariant = field(default_factory=_UndocumentedVariant)


def test_a_group_has_no_description_python_wrote() -> None:
    """A dataclass with no docstring heads its group with none, not with the signature Python wrote for it."""
    text = make_parser(_WithGroups).format_help()
    assert "The documented variant." in text
    assert "_UndocumentedVariant(xs:" not in text


class _PlainBase(abc.ABC):
    def __init__(self, n: int = 1) -> None:
        self.n = n

    @abc.abstractmethod
    def run(self) -> None: ...  # abstract, so ABC is no lint noise


class _PlainGeneric[T]:
    def __init__(self, n: int = 1) -> None:
        self.n = n


class _ProseBase:
    """The author's prose."""

    def __init__(self, n: int = 1) -> None:
        self.n = n


class _ProseChild(_ProseBase):
    pass


class _ProseBoom(Exception):
    pass


@pytest.mark.parametrize(
    ("cls", "expected"),
    [(_PlainBase, ""), (_PlainGeneric, ""), (_ProseChild, ""), (_ProseBoom, ""), (_ProseBase, "The author's prose.")],
    ids=["abc", "generic", "child-of-documented", "exception", "documented"],
)
def test_a_group_is_headed_by_its_own_docstring_only(cls: type, expected: str) -> None:
    """A class with no docstring of its own heads its group with none, not with one a base gave it (BUG-292)."""
    assert _struct_doc(cls) == expected


@dataclass
class _WithPercentDefault:
    fmt: str = "%d items"


def test_a_percent_in_a_default_prints_as_written() -> None:
    """Argparse reads help as a ``%``-format string; a default's ``%`` is data, not a format (BUG-226 drive-by)."""
    text = " ".join(make_parser(_WithPercentDefault).format_help().split())
    assert "(default: '%d items')" in text


class TestCliPrefixArgparse:
    """The prefix registered by populate_parser reaches from_namespace on its own."""

    def test_help_names_only_flags_the_prefix_registers(self) -> None:
        """A flag the help spells is one the parser has: ``--app.config.FIELD``, never ``--config.FIELD``."""
        parser = make_parser(_WithPrefixedHelp, cli_prefix="app")
        text = " ".join(parser.format_help().split())
        assert "Use --app.config.FIELD FILE to scope" in text
        assert "(e.g. --app.config.db db.toml merges" in text
        assert "Once set, use that class's field flags." in text
        assert "--config." not in text.replace("--app.config.", "")
        assert "--pet." not in text.replace("--app.pet.", "")

    def test_coexists_with_host_flags(self) -> None:
        """The host application's own flags are untouched, and confarg ignores them."""
        parser = argparse.ArgumentParser()
        parser.add_argument("--verbose", action="store_true")
        parser.add_argument("--port", type=int)  # the host's --port, not Simple.port
        populate_parser(Simple, parser, cli_prefix="app", config_flag="", argv=[])

        argv = ["--verbose", "--port", "1", "--app.host", "h", "--app.port", "9999"]

        ns = parser.parse_args(argv)
        assert ns.verbose is True
        assert ns.port == 1

        result = from_namespace(Simple, ns, argv=argv, env={}, config_flag="")
        assert result.host == "h"
        assert result.port == 9999

    def test_prefix_recovered_from_namespace(self) -> None:
        """from_namespace needs no cli_prefix of its own."""
        parser = make_parser(Simple, cli_prefix="app", config_flag="")
        argv = ["--app.host", "h"]
        ns = parser.parse_args(argv)
        assert from_namespace(Simple, ns, argv=argv, env={}, config_flag="").host == "h"

    def test_matching_prefix_accepted(self) -> None:
        """Repeating the registered prefix is allowed."""
        parser = make_parser(Simple, cli_prefix="app", config_flag="")
        argv = ["--app.host", "h"]
        ns = parser.parse_args(argv)
        assert from_namespace(Simple, ns, argv=argv, env={}, cli_prefix="app", config_flag="").host == "h"

    def test_mismatched_prefix_raises(self) -> None:
        """A prefix disagreeing with the registered one fails loudly, not silently."""
        parser = make_parser(Simple, cli_prefix="app", config_flag="")
        ns = parser.parse_args(["--app.host", "h"])
        with pytest.raises(confarg.exceptions.ConfargError, match="cli_prefix mismatch"):
            from_namespace(Simple, ns, env={}, cli_prefix="cfg", config_flag="")

    def test_no_prefix_leaves_one_bookkeeping_key(self) -> None:
        """Without a prefix the Namespace carries one confarg key: what registration read, which the merge reuses."""
        parser = make_parser(Simple, config_flag="")
        ns = parser.parse_args(["--host", "h"])
        assert [k for k in vars(ns) if k.startswith("__confarg")] == ["__confarg_registration__"]


class TestTheEnvironmentIsReadAgainAtTheMerge:
    """Registration reads the environment to type the flags; the merge reads it again (Q8 of BUG-233's design).

    A snapshot would keep registration and merge in step, but would never read a variable set
    after the parser is built, unlike ``load()``.
    """

    def test_a_variable_set_after_parsing_is_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``os.environ`` as the merge finds it is what the merge reads."""
        monkeypatch.setenv("APP_HOST", "first")
        parser = make_parser(Simple, env_prefix="APP_", config_flag="", argv=[])
        ns = parser.parse_args([])
        monkeypatch.setenv("APP_HOST", "second")
        assert from_namespace(Simple, ns, argv=[]).host == "second"


class TestArgvIsTheParsedArgv:
    """The CLI channel is read off argv, so a parse result argv does not spell is refused."""

    def test_parse_result_argv_does_not_spell_raises(self) -> None:
        """A custom parse_args list merged against another argv names the flag it would lose."""
        parser = make_parser(Simple, config_flag="")
        ns = parser.parse_args(["--host", "h"])
        with pytest.raises(confarg.exceptions.ConfargError, match=r"holds '--host', which argv does not spell"):
            from_namespace(Simple, ns, argv=[], env={}, config_flag="")

    def test_the_bare_prefix_flag_argv_spells_is_read(self) -> None:
        """The parse result's bare ``--app`` names the root, spelled when argv spells it, whatever the root holds.

        Its key had the prefix stripped to ``""``, which argv's stripped flags never spell,
        and on a dict root a key path below the root is no unknown path, so the parse
        result was refused as one argv does not spell.
        """
        parser = make_parser(dict[str, int], cli_prefix="app", config_flag="")
        argv = ["--app", '{"a": 1}']
        ns = parser.parse_args(argv)
        assert from_namespace(dict[str, int], ns, argv=argv, env={}, config_flag="") == {"a": 1}

    def test_the_bare_prefix_flag_argv_does_not_spell_raises(self) -> None:
        """A bare ``--app`` in the parse result that argv does not spell is refused, named as typed."""
        parser = make_parser(dict[str, int], cli_prefix="app", config_flag="")
        ns = parser.parse_args(["--app", '{"a": 1}'])
        with pytest.raises(confarg.exceptions.ConfargError, match=r"holds '--app', which argv does not spell"):
            from_namespace(dict[str, int], ns, argv=[], env={}, config_flag="")

    def test_host_flag_argv_does_not_spell_is_left_alone(self) -> None:
        """A host parameter is not confarg's to judge, whatever its default."""
        parser = make_parser(Simple, config_flag="")
        parser.add_argument("--dry-run", action="store_true")
        ns = parser.parse_args(["--host", "h"])
        assert from_namespace(Simple, ns, argv=["--host", "h"], env={}, config_flag="").host == "h"


# ---------------------------------------------------------------------------
# Public API surface
# ---------------------------------------------------------------------------


def test_public_api() -> None:
    """confarg.cli.argparse exports exactly the six documented public functions."""
    assert set(confargargparse.__all__) == {
        "from_namespace",
        "load_flags_into_parser",
        "make_parser",
        "merge_namespace",
        "populate_parser",
        "setup_completion",
    }
    for name in confargargparse.__all__:
        assert hasattr(confargargparse, name)
