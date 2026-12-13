# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for dynamic tab-completion support (_completion.py + _argparse.py union changes)."""

from __future__ import annotations

import argparse
import builtins
from collections.abc import Callable  # noqa: TC003  # a runtime dataclass annotation
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal
from unittest.mock import MagicMock, patch

import pytest

from confarg.cli._build import build_static_flags
from confarg.cli.argparse import from_namespace, populate_parser, setup_completion
from confarg.cli.argparse._completion import (
    _extend_walk,
    _extend_walk_specs,
    _pre_extend_parser_for_completion,
    _WalkCtx,
)

if TYPE_CHECKING:
    import collections

# ---------------------------------------------------------------------------
# Dataclasses used across tests
# ---------------------------------------------------------------------------


@dataclass
class _DBBase:
    """Abstract DB base."""


@dataclass
class _ServerDB(_DBBase):
    host: str
    """Hostname."""
    port: int = 5432
    """Port."""


@dataclass
class _SQLiteDB(_DBBase):
    dbpath: str = ":memory:"
    """SQLite file path."""


@dataclass
class _AppConfig:
    db: _ServerDB | _SQLiteDB
    """Database configuration."""
    debug: bool = False


@dataclass
class _NestedUnionInVariant:
    """A variant whose 'cache' field is itself a union."""


@dataclass
class _CacheA:
    url: str = "redis://localhost"


@dataclass
class _CacheB:
    ttl: int = 60


@dataclass
class _ServerWithCache(_DBBase):
    host: str = "localhost"
    cache: _CacheA | _CacheB = field(default_factory=_CacheA)


@dataclass
class _AppWithNestedUnion:
    db: _DBBase


@dataclass
class _ExtendWalkInner:
    x: int = 0


@dataclass
class _ExtendWalkOuter:
    inner: _ExtendWalkInner


# ---------------------------------------------------------------------------
# TestPopulateParser — union class-tag flag registration
# ---------------------------------------------------------------------------


class TestUnionClassTagRegistration:
    """Tests for class-tag flag registration in union types."""

    def test_struct_union_registers_class_flag(self) -> None:
        """Multi-variant struct union registers --db.class."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.class" in flags

    def test_class_flag_dest_is_dotted(self) -> None:
        """--db.class action has dest 'db.class'."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        action = next(a for a in parser._actions if "--db.class" in a.option_strings)
        assert action.dest == "db.class"

    def test_class_flag_has_completer_with_known_variants(self) -> None:
        """--db.class action has .completer suggesting concrete variant paths."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        action = next(a for a in parser._actions if "--db.class" in a.option_strings)
        assert hasattr(action, "completer")
        suggestions = action.completer(prefix="", parsed_args=None)  # ty: ignore[call-non-callable]  # argcomplete monkey-patches .completer onto actions
        module = _ServerDB.__module__
        assert f"{module}._ServerDB" in suggestions
        assert f"{module}._SQLiteDB" in suggestions

    def test_completer_filters_by_prefix(self) -> None:
        """Completer only returns paths starting with the given prefix."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        action = next(a for a in parser._actions if "--db.class" in a.option_strings)
        module = _ServerDB.__module__
        suggestions = action.completer(prefix=f"{module}._Server", parsed_args=None)  # ty: ignore[unresolved-attribute]  # argcomplete monkey-patches .completer onto actions
        assert f"{module}._ServerDB" in suggestions
        assert f"{module}._SQLiteDB" not in suggestions

    def test_non_struct_union_no_class_flag(self) -> None:
        """Int | str union does NOT register a --value.class flag (no struct variants)."""

        @dataclass
        class _WithPrimUnion:
            value: int | str = 0

        parser = argparse.ArgumentParser()
        populate_parser(_WithPrimUnion, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--value.class" not in flags

    def test_str_int_union_registers_value_and_cast_flags(self) -> None:
        """Int | str registers --value and cast override flags (stealing rule applies)."""

        @dataclass
        class _WithPrimUnion:
            value: int | str = 0

        parser = argparse.ArgumentParser()
        populate_parser(_WithPrimUnion, parser)
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--value" in flags
        assert "--value.str" in flags
        assert "--value.int" in flags


# ---------------------------------------------------------------------------
# _pre_extend_parser_for_completion
# ---------------------------------------------------------------------------


@dataclass
class _TagSpelledEntries:
    """A lone dict, and a union whose dict variant holds a ``class`` key: no tag selects a class at either."""

    labels: dict[str, str] = field(default_factory=dict)
    u: int | dict[str, str] = 0


class TestPreExtendParser:
    """Tests for _pre_extend_parser_for_completion helper."""

    def _make_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        return parser

    def test_reads_each_config_file_once(self, tmp_path, location_reads: collections.Counter[str]) -> None:
        """Argv's ``--config`` files are read once, for the tags and the walks alike (REF-26)."""
        cfg = tmp_path / "cfg.toml"
        cfg.write_text("debug = true\n")
        _pre_extend_parser_for_completion(argparse.ArgumentParser(), _AppConfig, "config", ["--config", str(cfg)])
        assert location_reads == {str(cfg): 1}

    def test_a_root_tag_under_a_prefix_extends_the_prefix_itself(self) -> None:
        """``--app.class`` on a root union lands its variant's flags at ``--app.<field>``, never ``--app..``."""
        parser = argparse.ArgumentParser()
        populate_parser(_ServerDB | _SQLiteDB, parser, argv=[], cli_prefix="app")
        with patch("confarg.cli.argparse._completion._extend_walk", wraps=_extend_walk) as walk:
            _pre_extend_parser_for_completion(
                parser,
                _ServerDB | _SQLiteDB,
                config_flag="config",
                argv=["--app.class", f"{_ServerDB.__module__}._ServerDB"],
            )
        assert [c.args[3] for c in walk.call_args_list] == ["app"]
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--app.host" in flags
        assert not [f for f in flags if f.startswith("--app..")]

    @pytest.mark.parametrize(
        "flag",
        [pytest.param("--labels.class", id="dict"), pytest.param("--u.class", id="union-holding-it-as-data")],
    )
    def test_a_flag_no_type_selects_by_imports_nothing(self, flag: str) -> None:
        """A dict's ``class`` entry is data, so completion imports no module it spells, as loading does (BUG-286).

        The completion scan merged argv's class flags unfiltered, so it imported the value of
        an entry the type walk of every other scan already left alone.
        """
        target = _TagSpelledEntries
        parser = argparse.ArgumentParser()
        populate_parser(target, parser, argv=[])
        with patch("confarg.cli.argparse._completion._tag_named_struct") as named:
            _pre_extend_parser_for_completion(parser, target, config_flag="config", argv=[flag, "pkg.mod.Thing"])
        named.assert_not_called()

    def test_extends_with_variant_fields_from_cli_argv(self) -> None:
        """Test that variant fields are added to parser when class tag is in argv."""
        parser = self._make_parser()
        module = _ServerDB.__module__
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--db.class={module}._ServerDB"],
        )
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.host" in flags
        assert "--db.port" in flags

    def test_extends_with_variant_fields_from_config_file(self, tmp_path) -> None:
        """Test that variant fields are added to parser when class tag is in a config file."""
        module = _ServerDB.__module__
        cfg = tmp_path / "cfg.toml"
        cfg.write_text(f'[db]\nclass = "{module}._ServerDB"\n')
        parser = self._make_parser()
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--config={cfg}"],
        )
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.host" in flags
        assert "--db.port" in flags

    def test_cli_class_tag_wins_over_config_file(self, tmp_path) -> None:
        """Test that CLI class tag takes priority over config file class tag (no crash)."""
        module = _SQLiteDB.__module__
        cfg = tmp_path / "cfg.toml"
        cfg.write_text(f'[db]\nclass = "{module}._ServerDB"\n')
        parser = self._make_parser()
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--config={cfg}", f"--db.class={module}._SQLiteDB"],
        )
        # All variant flags are registered by populate_parser; _pre_extend_parser_for_completion
        # adds nothing new here since existing_dests guards against duplicates.
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.dbpath" in flags
        assert "--db.host" in flags

    def test_bad_class_path_silently_ignored(self) -> None:
        """Test that a non-importable class path is silently ignored (no crash)."""
        parser = self._make_parser()
        flags_before = {s for a in parser._actions for s in a.option_strings}
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=["--db.class=nonexistent.module.Foo"],
        )
        flags_after = {s for a in parser._actions for s in a.option_strings}
        # No extra flags beyond what populate_parser already registered, no crash
        assert flags_after == flags_before

    def test_no_argv_no_extension(self) -> None:
        """Test that empty argv leaves the parser unchanged."""
        parser = self._make_parser()
        flags_before = {s for a in parser._actions for s in a.option_strings}
        _pre_extend_parser_for_completion(parser, _AppConfig, config_flag="config", argv=[])
        flags_after = {s for a in parser._actions for s in a.option_strings}
        assert flags_before == flags_after

    def test_does_not_duplicate_already_registered_flags(self) -> None:
        """Test that calling pre-extend twice does not duplicate flags."""
        module = _ServerDB.__module__
        parser = self._make_parser()
        # Pre-extend twice; second call should not raise DuplicateError
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--db.class={module}._ServerDB"],
        )
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--db.class={module}._ServerDB"],
        )
        flags = {s for a in parser._actions for s in a.option_strings}
        assert flags.count("--db.host") if isinstance(flags, list) else "--db.host" in flags

    def test_nested_union_in_variant_registers_sub_class_flag(self) -> None:
        """A variant that itself has a union field gets its --sub.class flag registered."""
        module = _ServerWithCache.__module__

        @dataclass
        class _AppWithCache:
            db: _DBBase

        parser = argparse.ArgumentParser()
        populate_parser(_AppWithCache, parser)
        _pre_extend_parser_for_completion(
            parser,
            _AppWithCache,
            config_flag="config",
            argv=[f"--db.class={module}._ServerWithCache"],
        )
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.host" in flags
        assert "--db.cache.class" in flags


class _Scaler:
    """An owner whose method shares its parameter name with the constructor."""

    def __init__(self, k: int) -> None:
        self.k = k

    def by(self, k: int) -> Callable[[int], int]:
        return lambda v: v * self.k * k


@dataclass
class _CallableApp:
    fn: Callable[[int], int] | None = None


class TestPreExtendNestedTargetSpec:
    """A nested target spec typed on argv buys its flags for completion too (FEAT-32)."""

    def test_classfn_below_call_registers_owner_and_method(self) -> None:
        """``--fn.call.classfn`` buys the owner's ``--fn.call.k`` and the method's ``--fn.args.k``."""
        parser = argparse.ArgumentParser()
        populate_parser(_CallableApp, parser)
        _pre_extend_parser_for_completion(
            parser,
            _CallableApp,
            config_flag="config",
            argv=["--fn.call.classfn", f"{__name__}._Scaler.by"],
        )
        flags = {s for a in parser._actions for s in a.option_strings}
        assert {"--fn.call.k", "--fn.args.k"} <= flags


# ---------------------------------------------------------------------------
# _extend_walk
# ---------------------------------------------------------------------------


class TestExtendWalk:
    """Tests for _extend_walk helper function."""

    def test_registers_leaf_fields(self) -> None:
        """Test that leaf fields are registered as parser arguments."""
        parser = argparse.ArgumentParser()
        existing = {a.dest for a in parser._actions}
        _extend_walk(_ServerDB, _WalkCtx(parser=parser, existing_dests=existing), parser, "db")
        flags = {s for a in parser._actions for s in a.option_strings}
        assert "--db.host" in flags
        assert "--db.port" in flags

    def test_skips_already_registered(self) -> None:
        """Test that already-registered flags are not duplicated."""
        parser = argparse.ArgumentParser()
        parser.add_argument("--db.host", dest="db.host", default=argparse.SUPPRESS)
        existing = {a.dest for a in parser._actions}
        _extend_walk(_ServerDB, _WalkCtx(parser=parser, existing_dests=existing), parser, "db")
        # Should not raise, host registered once
        host_actions = [a for a in parser._actions if "--db.host" in a.option_strings]
        assert len(host_actions) == 1

    def test_creates_argument_group_for_nested_struct(self) -> None:
        """Test that a nested struct creates an argument group."""
        parser = argparse.ArgumentParser()
        existing = {a.dest for a in parser._actions}
        _extend_walk(_ExtendWalkOuter, _WalkCtx(parser=parser, existing_dests=existing), parser, "")
        group_titles = {g.title for g in parser._action_groups}
        assert "inner" in group_titles


@dataclass
class _Lvl:
    level: int = 0


@dataclass
class _CallableVariants:
    f: Callable[[int], int] | _Lvl = field(default_factory=_Lvl)
    g: Callable[[int], int] = abs


class TestExtendWalkOpeners:
    """The completion walk lists and describes a node's openers as static registration does (BUG-250)."""

    def test_openers_match_static_registration(self) -> None:
        """A union's Callable and a lone one: the same opener flags, the same help, the tag's included."""
        ctx = _WalkCtx(parser=argparse.ArgumentParser(), existing_dests=set())
        walked = {s.name: s for s in _extend_walk_specs(_CallableVariants, ctx, "")}
        static = {s.name: s for s in build_static_flags(_CallableVariants, config_flag="")}
        openers = {name for name in static if name.rsplit(".", 1)[-1] in {"bind", "call", "class", "classfn"}}
        assert openers == {f"{node}.{opener}" for node in "fg" for opener in ("bind", "call", "class", "classfn")}
        assert {name: walked[name].note for name in openers} == {name: static[name].note for name in openers}


@dataclass
class _SlotApp:
    slot: Any = None


@dataclass
class _Flat:
    a: int = 0


@dataclass
class _SelfHolding:
    a: int = 0
    child: _SelfHolding | None = None


@dataclass
class _PingNode:
    a: int = 0
    pong: _PongNode | None = None


@dataclass
class _PongNode:
    b: int = 0
    ping: _PingNode | None = None


@dataclass
class _Inner:
    x: int = 0


@dataclass
class _Outer:
    inner: _Inner = field(default_factory=_Inner)


@dataclass
class _CycleBase:
    a: int = 0
    kid: _CycleBase | None = None


@dataclass
class _CycleSub(_CycleBase):
    extra: int = 0


class TestTaggedClassThatHoldsItself:
    """The walk below a ``--<field>.class`` tag stops at a node already on its path (BUG-225)."""

    @staticmethod
    def _offered(tagged: type, *, cli_prefix: str | None = None) -> set[str]:
        parser = argparse.ArgumentParser()
        populate_parser(_SlotApp, parser, argv=[], cli_prefix=cli_prefix)
        flag = "--slot.class" if cli_prefix is None else f"--{cli_prefix}.slot.class"
        _pre_extend_parser_for_completion(
            parser,
            _SlotApp,
            config_flag="config",
            argv=[flag, f"{tagged.__module__}.{tagged.__qualname__}"],
        )
        return {a.dest for a in parser._actions if "slot." in a.dest and not a.dest.endswith(".class")}

    @pytest.mark.parametrize(
        ("cls", "expected"),
        [
            pytest.param(_Flat, {"slot.a"}, id="flat"),
            pytest.param(_SelfHolding, {"slot.a", "slot.child"}, id="self-holding"),
            pytest.param(_PingNode, {"slot.a", "slot.pong", "slot.pong.b", "slot.pong.ping"}, id="mutual"),
            pytest.param(_Outer, {"slot.inner", "slot.inner.x"}, id="nested-not-cut"),
            pytest.param(
                _CycleSub,
                {"slot.a", "slot.extra", "slot.kid", "slot.kid.a", "slot.kid.kid"},
                id="through-a-subclass",  # the base is entered once, below the subclass, then is on the path
            ),
        ],
    )
    def test_offers_the_shallow_flags(self, cls: type, expected: set[str]) -> None:
        """The class's flags are offered down to the node already on the path, which keeps its whole-value flag."""
        assert self._offered(cls) == expected

    def test_under_a_prefix(self) -> None:
        """The stop holds below a ``cli_prefix``, where the flags land under it."""
        offered = self._offered(_SelfHolding, cli_prefix="app")
        assert {"app.slot.a", "app.slot.child"} <= offered
        assert not [d for d in offered if d.startswith("app.slot.child.")]

    def test_the_walk_raises_nothing(self) -> None:
        """No RecursionError is left for the best-effort wrapper to swallow."""
        ctx = _WalkCtx(parser=argparse.ArgumentParser(), existing_dests=set())
        names = {s.name for s in _extend_walk_specs(_SelfHolding, ctx, "slot", concrete=True)}
        assert names == {"slot.a", "slot.child"}


# ---------------------------------------------------------------------------
# from_namespace — union dispatch via --field.class flag
# ---------------------------------------------------------------------------


class TestFromNamespaceUnionDispatch:
    """Tests for from_namespace union dispatch via --field.class flag."""

    def test_dispatch_via_class_tag_flag(self) -> None:
        """Passing --db.class from CLI causes from_namespace to construct the right variant."""
        module = _ServerDB.__module__
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        # Also register the variant's fields (simulating what setup_completion does)
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--db.class={module}._ServerDB"],
        )
        argv = [f"--db.class={module}._ServerDB", "--db.host=pg.example.com", "--db.port=9999"]
        ns = parser.parse_args(argv)
        result = from_namespace(_AppConfig, ns, argv=argv, env={})
        assert isinstance(result.db, _ServerDB)
        assert result.db.host == "pg.example.com"
        assert result.db.port == 9999

    def test_dispatch_sqlite_variant(self) -> None:
        """Test that the SQLite variant is correctly dispatched via class tag."""
        module = _SQLiteDB.__module__
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--db.class={module}._SQLiteDB"],
        )
        argv = [f"--db.class={module}._SQLiteDB", "--db.dbpath=/data/mydb.sqlite"]
        ns = parser.parse_args(argv)
        result = from_namespace(_AppConfig, ns, argv=argv, env={})
        assert isinstance(result.db, _SQLiteDB)
        assert result.db.dbpath == "/data/mydb.sqlite"

    def test_class_tag_from_config_file(self, tmp_path) -> None:
        """Class tag from config file; CLI provides variant fields."""
        module = _ServerDB.__module__
        cfg = tmp_path / "db.toml"
        cfg.write_text(f'[db]\nclass = "{module}._ServerDB"\nhost = "cfg_host"\n')
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)
        _pre_extend_parser_for_completion(
            parser,
            _AppConfig,
            config_flag="config",
            argv=[f"--config={cfg}"],
        )
        args = [f"--config={cfg}"]
        ns = parser.parse_args(args)
        result = from_namespace(_AppConfig, ns, env={}, argv=args)
        assert isinstance(result.db, _ServerDB)
        assert result.db.host == "cfg_host"


# ---------------------------------------------------------------------------
# setup_completion — import guard
# ---------------------------------------------------------------------------


class TestSetupCompletionImportGuard:
    """Tests for setup_completion import guard behavior."""

    def test_raises_import_error_when_argcomplete_absent(self) -> None:
        """Test that ImportError is raised when argcomplete is not installed."""
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "argcomplete":
                msg = "No module named 'argcomplete'"
                raise ImportError(msg)
            return real_import(name, *args, **kwargs)

        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)

        with patch("builtins.__import__", side_effect=mock_import), pytest.raises(ImportError, match="argcomplete"):
            setup_completion(parser, _AppConfig)

    def test_calls_argcomplete_autocomplete(self) -> None:
        """setup_completion calls argcomplete.autocomplete(parser)."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppConfig, parser)

        mock_ac = MagicMock()

        with patch.dict("sys.modules", {"argcomplete": mock_ac}):
            setup_completion(parser, _AppConfig, argv=[])

        mock_ac.autocomplete.assert_called_once_with(parser)


# ---------------------------------------------------------------------------
# Literal and Enum completion — choices= is set so argcomplete can suggest values
# ---------------------------------------------------------------------------


class _LogLevel(Enum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass
class _WithLiteral:
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


@dataclass
class _WithOptionalLiteral:
    log_level: Literal["DEBUG", "INFO", "WARNING"] | None = None


@dataclass
class _WithEnum:
    log_level: _LogLevel = _LogLevel.INFO


@dataclass
class _LoggingSection:
    level: Literal["DEBUG", "INFO", "WARNING"] = "INFO"


@dataclass
class _AppWithLogging:
    logging: _LoggingSection = field(default_factory=_LoggingSection)
    name: str = "app"


@dataclass
class _VariantWithLiteral:
    mode: Literal["fast", "safe", "debug"] = "safe"


class TestLiteralEnumCompletion:
    """Tests that Literal and Enum fields register choices= for argcomplete."""

    def _action_for(self, parser: argparse.ArgumentParser, flag: str) -> argparse.Action:
        return next(a for a in parser._actions if f"--{flag}" in a.option_strings)

    def test_literal_field_choices(self) -> None:
        """Literal field registers choices= so argcomplete can suggest values."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithLiteral, parser)
        action = self._action_for(parser, "log_level")
        assert action.choices is not None
        assert set(action.choices) == {"DEBUG", "INFO", "WARNING", "ERROR"}

    def test_optional_literal_field_choices(self) -> None:
        """Optional[Literal[...]] field registers its members and the none words that null it (BUG-352)."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithOptionalLiteral, parser)
        action = self._action_for(parser, "log_level")
        assert action.choices is not None
        assert set(action.choices) == {"DEBUG", "INFO", "WARNING", "none", "null"}

    def test_enum_field_choices(self) -> None:
        """Enum field registers choices= using member names and values."""
        parser = argparse.ArgumentParser()
        populate_parser(_WithEnum, parser)
        action = self._action_for(parser, "log_level")
        assert action.choices is not None
        assert set(action.choices) == {"DEBUG", "INFO", "WARNING", "ERROR", "debug", "info", "warning", "error"}

    def test_nested_literal_field_choices(self) -> None:
        """Nested struct with Literal field: --logging.level gets choices=."""
        parser = argparse.ArgumentParser()
        populate_parser(_AppWithLogging, parser)
        action = self._action_for(parser, "logging.level")
        assert action.choices is not None
        assert set(action.choices) == {"DEBUG", "INFO", "WARNING"}

    def test_extend_walk_literal_field_choices(self) -> None:
        """_extend_walk (dynamic variant extension) also sets choices= for Literal fields."""
        parser = argparse.ArgumentParser()
        ctx = _WalkCtx(parser=parser, existing_dests={a.dest for a in parser._actions})
        _extend_walk(_VariantWithLiteral, ctx, parser, "backend")
        action = self._action_for(parser, "backend.mode")
        assert action.choices is not None
        assert set(action.choices) == {"fast", "safe", "debug"}
