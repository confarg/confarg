# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""What argparse registers for argcomplete to complete: class-key completers, choices, and the variant a tag names."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal

from confarg.cli.argparse import from_namespace, populate_parser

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
# from_namespace — union dispatch via --field.class flag
# ---------------------------------------------------------------------------


class TestFromNamespaceUnionDispatch:
    """Tests for from_namespace union dispatch via --field.class flag."""

    def test_dispatch_via_class_tag_flag(self) -> None:
        """Passing --db.class from CLI causes from_namespace to construct the right variant."""
        module = _ServerDB.__module__
        parser = argparse.ArgumentParser()
        argv = [f"--db.class={module}._ServerDB", "--db.host=pg.example.com", "--db.port=9999"]
        populate_parser(_AppConfig, parser, argv=argv, env={})
        ns = parser.parse_args(argv)
        result = from_namespace(_AppConfig, ns, argv=argv, env={})
        assert isinstance(result.db, _ServerDB)
        assert result.db.host == "pg.example.com"
        assert result.db.port == 9999

    def test_dispatch_sqlite_variant(self) -> None:
        """Test that the SQLite variant is correctly dispatched via class tag."""
        module = _SQLiteDB.__module__
        parser = argparse.ArgumentParser()
        argv = [f"--db.class={module}._SQLiteDB", "--db.dbpath=/data/mydb.sqlite"]
        populate_parser(_AppConfig, parser, argv=argv, env={})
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
        args = [f"--config={cfg}"]
        populate_parser(_AppConfig, parser, argv=args, env={})
        ns = parser.parse_args(args)
        result = from_namespace(_AppConfig, ns, env={}, argv=args)
        assert isinstance(result.db, _ServerDB)
        assert result.db.host == "cfg_host"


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
