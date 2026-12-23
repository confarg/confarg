# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Tests for config files: loading TOML, YAML and JSON, nested, multiple files, subpath targeting, and writing them."""

from __future__ import annotations

import enum
import math
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tests._loaders import ConfargLoader

import pytest

import confarg
from confarg.exceptions import ConfargError, ConfargWarning
from tests.conftest import (
    AppConfig,
    Color,
    DeepNested,
    Flat,
    WithCollections,
    WithDefaults,
    make_target,
)

# ---------------------------------------------------------------------------
# JSON loading
# ---------------------------------------------------------------------------


class TestJsonLoading:
    """JSON config file loading."""

    def test_flat_json(self, loader: ConfargLoader, tmp_json) -> None:
        """Load all flat fields from JSON."""
        path = tmp_json('{"name": "json_name", "count": 42, "rate": 3.14, "verbose": true}')
        result = loader.load(Flat, argv=[], env={}, files=[path])
        assert result.name == "json_name"
        assert result.count == 42
        assert result.rate == pytest.approx(3.14)
        assert result.verbose is True

    def test_nested_json(self, loader: ConfargLoader, tmp_json) -> None:
        """Load nested dataclass fields from JSON."""
        path = tmp_json("""\
            {
              "debug": true,
              "db": {"host": "jhost", "port": 5432, "name": "jdb"},
              "cache": {"enabled": false, "ttl": 120}
            }
        """)
        result = loader.load(AppConfig, argv=[], env={}, files=[path])
        assert result.db.host == "jhost"
        assert result.db.port == 5432
        assert result.cache.enabled is False
        assert result.debug is True

    def test_json_list(self, loader: ConfargLoader, tmp_json) -> None:
        """List field from JSON array."""
        WithList = make_target("items", list[int], default_factory=list)
        path = tmp_json('{"items": [1, 2, 3]}')
        result = loader.load(WithList, argv=[], env={}, files=[path])
        assert result.items == [1, 2, 3]

    def test_json_dict(self, loader: ConfargLoader, tmp_json) -> None:
        """Dict field from JSON object."""
        WithDict = make_target("metadata", dict[str, int], default_factory=dict)
        path = tmp_json('{"metadata": {"a": 1, "b": 2}}')
        result = loader.load(WithDict, argv=[], env={}, files=[path])
        assert result.metadata == {"a": 1, "b": 2}

    def test_json_non_object_raises(self, loader: ConfargLoader, tmp_path) -> None:
        """JSON file whose top-level value is not an object raises an error."""
        p = tmp_path / "bad.json"
        p.write_text("[1, 2, 3]")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[p])


# ---------------------------------------------------------------------------
# TOML loading
# ---------------------------------------------------------------------------


class TestTomlLoading:
    """TOML config file loading."""

    def test_flat_toml(self, loader: ConfargLoader, tmp_toml) -> None:
        """Load all flat fields from TOML."""
        path = tmp_toml("""\
            name = "toml_name"
            count = 42
            rate = 3.14
            verbose = true
        """)
        result = loader.load(Flat, argv=[], env={}, files=[path])
        assert result.name == "toml_name"
        assert result.count == 42
        assert result.rate == pytest.approx(3.14)
        assert result.verbose is True

    def test_nested_toml(self, loader: ConfargLoader, tmp_toml) -> None:
        """Load nested dataclass fields from TOML."""
        path = tmp_toml("""\
            debug = true

            [db]
            host = "dbhost"
            port = 5432
            name = "mydb"

            [cache]
            enabled = false
            ttl = 120
        """)
        result = loader.load(AppConfig, argv=[], env={}, files=[path])
        assert result.db.host == "dbhost"
        assert result.db.port == 5432
        assert result.cache.enabled is False
        assert result.cache.ttl == 120
        assert result.debug is True

    def test_deep_nested_toml(self, loader: ConfargLoader, tmp_toml) -> None:
        """Load three levels of nesting from TOML."""
        path = tmp_toml("""\
            version = "2.0"

            [app]
            debug = true

            [app.db]
            host = "deep"
            port = 1
            name = "d"

            [app.cache]
            enabled = true
            ttl = 10
        """)
        result = loader.load(DeepNested, argv=[], env={}, files=[path])
        assert result.app.db.host == "deep"
        assert result.version == "2.0"

    def test_toml_partial(self, loader: ConfargLoader, tmp_toml) -> None:
        """TOML provides only some fields; defaults fill the rest."""
        path = tmp_toml('name = "partial"\n')
        result = loader.load(WithDefaults, argv=[], env={}, files=[path])
        assert result.name == "partial"
        assert result.count == 0

    def test_toml_list(self, loader: ConfargLoader, tmp_toml) -> None:
        """List field from TOML array."""
        WithList = make_target("items", list[int], default_factory=list)
        path = tmp_toml("items = [1, 2, 3]\n")
        result = loader.load(WithList, argv=[], env={}, files=[path])
        assert result.items == [1, 2, 3]

    def test_toml_dict(self, loader: ConfargLoader, tmp_toml) -> None:
        """Dict field from TOML inline table."""
        WithDict = make_target("metadata", dict[str, int], default_factory=dict)
        path = tmp_toml("""\
            [metadata]
            a = 1
            b = 2
        """)
        result = loader.load(WithDict, argv=[], env={}, files=[path])
        assert result.metadata == {"a": 1, "b": 2}

    def test_toml_enum(self, loader: ConfargLoader, tmp_toml) -> None:
        """Enum field from TOML string value."""
        WithEnum = make_target("color", Color, default=Color.RED)
        path = tmp_toml('color = "green"\n')
        result = loader.load(WithEnum, argv=[], env={}, files=[path])
        assert result.color is Color.GREEN


# ---------------------------------------------------------------------------
# YAML loading
# ---------------------------------------------------------------------------


class TestYamlLoading:
    """YAML config file loading."""

    def test_flat_yaml(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Load all flat fields from YAML."""
        path = tmp_yaml("""\
            name: yaml_name
            count: 99
            rate: 2.718
            verbose: false
        """)
        result = loader.load(Flat, argv=[], env={}, files=[path])
        assert result.name == "yaml_name"
        assert result.count == 99
        assert result.rate == pytest.approx(2.718)
        assert result.verbose is False

    def test_nested_yaml(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Load nested dataclass fields from YAML."""
        path = tmp_yaml("""\
            debug: true
            db:
              host: yhost
              port: 3306
              name: ydb
            cache:
              enabled: true
              ttl: 600
        """)
        result = loader.load(AppConfig, argv=[], env={}, files=[path])
        assert result.db.host == "yhost"
        assert result.cache.ttl == 600

    def test_yaml_list(self, loader: ConfargLoader, tmp_yaml) -> None:
        """List field from YAML sequence."""
        WithList = make_target("items", list[int], default_factory=list)
        path = tmp_yaml("""\
            items:
              - 10
              - 20
              - 30
        """)
        result = loader.load(WithList, argv=[], env={}, files=[path])
        assert result.items == [10, 20, 30]

    def test_yaml_dict(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Dict field from YAML mapping."""
        WithDict = make_target("metadata", dict[str, int], default_factory=dict)
        path = tmp_yaml("""\
            metadata:
              x: 1
              y: 2
        """)
        result = loader.load(WithDict, argv=[], env={}, files=[path])
        assert result.metadata == {"x": 1, "y": 2}


@dataclass
class _Words:
    off: int = 0
    on: int = 0
    yes: int = 0
    no: int = 0
    true: int = 0
    false: int = 0
    null: int = 0


@dataclass
class _KeyedBy:
    s: dict[str, int] = field(default_factory=dict)
    i: dict[int, int] = field(default_factory=dict)
    b: dict[bool, int] = field(default_factory=dict)
    a: dict[Any, Any] = field(default_factory=dict)


def _load_yaml(tmp_path: Path, text: str, target: Any = _KeyedBy) -> Any:
    path = tmp_path / "c.yaml"
    path.write_text(text)
    return confarg.load(target, argv=[], env={}, files=[path])


class TestAYamlKeyIsItsText:
    """A plain YAML key reaches confarg as its text, typed by the target as a TOML or JSON key is (BUG-254)."""

    @pytest.mark.parametrize("word", ["off", "on", "yes", "no", "true", "false", "null"])
    def test_a_field_is_named_by_a_word_yaml_reads_as_a_bool_or_null(self, tmp_path: Path, word: str) -> None:
        """``off: 5`` sets the field ``off``, where YAML 1.1 read the key as ``False``."""
        assert getattr(_load_yaml(tmp_path, f"{word}: 5\n", _Words), word) == 5

    @pytest.mark.parametrize(
        ("key", "text"),
        [
            pytest.param("1", "1", id="int"),
            pytest.param("1.5", "1.5", id="float"),
            pytest.param("2001-01-01", "2001-01-01", id="date"),
            pytest.param("null", "null", id="null"),
            pytest.param("~", "~", id="tilde"),
            pytest.param("off", "off", id="bool-word"),
            pytest.param("1:30", "1:30", id="base-60"),
        ],
    )
    def test_a_str_keyed_dict_holds_the_text(self, tmp_path: Path, key: str, text: str) -> None:
        """A ``dict[str, int]`` takes every plain key as written."""
        assert _load_yaml(tmp_path, f"s: {{{key}: 5}}\n").s == {text: 5}

    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            pytest.param("1", 1, id="decimal"),
            pytest.param("-1", -1, id="negative"),
            pytest.param("0x1f", 31, id="hex"),
            pytest.param("0o17", 15, id="octal-1.2"),
            pytest.param("1_000", 1000, id="underscores"),
        ],
    )
    def test_an_int_key_reads_as_its_text_does(self, tmp_path: Path, key: str, expected: int) -> None:
        """An ``int`` key is the text coerced as a TOML key, a flag or a variable is."""
        assert _load_yaml(tmp_path, f"i: {{{key}: 5}}\n").i == {expected: 5}

    @pytest.mark.parametrize("key", ["01", "017", "1:30"])
    def test_yaml_11_int_readings_are_no_key_spelling(self, tmp_path: Path, key: str) -> None:
        """YAML 1.1's leading-zero octal and base-60 readings are refused, as ``--i.017`` is."""
        with pytest.raises(
            confarg.exceptions.TypeCoercionError,
            match=rf"Cannot read key '{key}' of the dict at 'i' as int",
        ):
            _load_yaml(tmp_path, f"i: {{{key}: 5}}\n")

    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            pytest.param("true", True, id="true"),
            pytest.param("yes", True, id="yes"),
            pytest.param("1", True, id="one"),
            pytest.param("off", False, id="off"),
            pytest.param("0", False, id="zero"),
        ],
    )
    def test_a_bool_key_reads_as_its_text_does(self, tmp_path: Path, key: str, *, expected: bool) -> None:
        """A ``bool`` key is the text coerced as a TOML key is, so ``1`` and ``0`` are taken as well."""
        assert _load_yaml(tmp_path, f"b: {{{key}: 5}}\n").b == {expected: 5}

    @pytest.mark.parametrize(
        ("key", "text"),
        [
            pytest.param("1", "1", id="int"),
            pytest.param("true", "true", id="bool"),
            pytest.param("~", "~", id="tilde"),
            pytest.param("? ", "", id="empty"),
        ],
    )
    def test_an_untyped_key_is_its_text(self, tmp_path: Path, key: str, text: str) -> None:
        """Under ``Any`` a plain key is the text, as a TOML or a JSON file gives it; ``? :`` is the empty key."""
        assert _load_yaml(tmp_path, f"a: {{{key}: 5}}\n").a == {text: 5}

    def test_an_explicit_tag_keeps_its_type(self, tmp_path: Path) -> None:
        """A key the author tagged is typed by the tag, as a tagged value is."""
        assert _load_yaml(tmp_path, "a: {!!int 1: 5}\n").a == {1: 5}

    def test_an_explicitly_tagged_key_is_refused_where_its_type_is_not_taken(self, tmp_path: Path) -> None:
        """``!!int 1`` under a ``dict[str, int]`` is the int the author wrote, refused as before."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=r"Cannot read key 1 of the dict at 's' as str"):
            _load_yaml(tmp_path, "s: {!!int 1: 5}\n")

    def test_a_quoted_key_is_unchanged(self, tmp_path: Path) -> None:
        """A quoted key is text already."""
        assert _load_yaml(tmp_path, "a: {'1': 5, \"off\": 6}\n").a == {"1": 5, "off": 6}

    def test_a_merge_key_still_merges(self, tmp_path: Path) -> None:
        """``<<`` is no key but YAML's merge: the anchored mapping's keys land in the one holding it."""
        loaded = _load_yaml(tmp_path, "base: &b {1: x, off: y}\na: {<<: *b, 2: z}\n", _AnyHolderMapping)
        assert loaded.a == {"1": "x", "off": "y", "2": "z"}

    def test_values_keep_their_yaml_reading(self, tmp_path: Path) -> None:
        """Only keys change: a value is kept as the file typed it."""
        assert _load_yaml(tmp_path, "a: {k: off, n: 1, z: ~}\n").a == {"k": False, "n": 1, "z": None}

    def test_an_anchor_written_as_a_key_is_text_where_it_is_aliased(self, tmp_path: Path) -> None:
        """A scalar is read where it is written: an anchored key aliased as a value is the same text."""
        assert _load_yaml(tmp_path, "a: {? &k 1 : x, v: *k}\n").a == {"1": "x", "v": "1"}

    def test_a_key_of_an_included_fragment_is_its_text(self, tmp_path: Path) -> None:
        """Every YAML mapping reads its keys so, an included fragment's as well as a root's."""
        (tmp_path / "frag.yaml").write_text("off: 1\n2: 3\n")
        assert _load_yaml(tmp_path, "a: {__include__: frag.yaml}\n").a == {"off": 1, "2": 3}


@dataclass
class _AnyHolderMapping:
    base: Any = None
    a: Any = None


# ---------------------------------------------------------------------------
# Multiple config files
# ---------------------------------------------------------------------------


class TestMultipleFiles:
    """Multiple config files with override semantics."""

    def test_later_file_overrides(self, loader: ConfargLoader, tmp_toml) -> None:
        """Second file overrides values from the first."""
        p1 = tmp_toml("name = 'first'\ncount = 1\nrate = 0.0\nverbose = false\n", "a.toml")
        p2 = tmp_toml("name = 'second'\n", "b.toml")
        result = loader.load(Flat, argv=[], env={}, files=[p1, p2])
        assert result.name == "second"
        assert result.count == 1  # from first file

    def test_three_files_layered(self, loader: ConfargLoader, tmp_toml) -> None:
        """Three files layered: each overrides the previous."""
        p1 = tmp_toml("name = 'a'\ncount = 1\nrate = 0.0\nverbose = false\n", "1.toml")
        p2 = tmp_toml("name = 'b'\ncount = 2\n", "2.toml")
        p3 = tmp_toml("count = 3\n", "3.toml")
        result = loader.load(Flat, argv=[], env={}, files=[p1, p2, p3])
        assert result.name == "b"
        assert result.count == 3

    def test_toml_and_yaml_mixed(self, loader: ConfargLoader, tmp_toml, tmp_yaml) -> None:
        """TOML and YAML files can be mixed."""
        p1 = tmp_toml("name = 'toml'\ncount = 1\nrate = 0.0\nverbose = false\n", "base.toml")
        p2 = tmp_yaml("name: yaml\n", "override.yaml")
        result = loader.load(Flat, argv=[], env={}, files=[p1, p2])
        assert result.name == "yaml"
        assert result.count == 1


# ---------------------------------------------------------------------------
# Subpath targeting
# ---------------------------------------------------------------------------


class TestSubpathTargeting:
    """Config file targeting a sub-path of the schema."""

    def test_subpath_via_cli_config_flag(self, tmp_toml) -> None:
        """--config.db targets the db subtree."""
        path = tmp_toml("""\
            host = "sub"
            port = 1234
            name = "subdb"
        """)
        result = confarg.load(AppConfig, argv=["--config.db", str(path)], env={})
        assert result.db.host == "sub"
        assert result.db.port == 1234


class TestCliMultipleConfigFiles:
    """Multiple config files passed to a single --config flag."""

    def test_two_files_right_overrides_left(self, tmp_toml) -> None:
        """Second path after --config overrides the first."""
        p1 = tmp_toml("name = 'first'\ncount = 1\nrate = 0.0\nverbose = false\n", "a.toml")
        p2 = tmp_toml("name = 'second'\n", "b.toml")
        result = confarg.load(Flat, argv=["--config", str(p1), str(p2)], env={})
        assert result.name == "second"
        assert result.count == 1  # from first file, not overridden

    def test_three_files_layered(self, tmp_toml) -> None:
        """Three paths after --config applied left-to-right."""
        p1 = tmp_toml("name = 'a'\ncount = 1\nrate = 0.0\nverbose = false\n", "1.toml")
        p2 = tmp_toml("name = 'b'\ncount = 2\n", "2.toml")
        p3 = tmp_toml("count = 3\n", "3.toml")
        result = confarg.load(Flat, argv=["--config", str(p1), str(p2), str(p3)], env={})
        assert result.name == "b"
        assert result.count == 3

    def test_subpath_multiple_files(self, tmp_toml) -> None:
        """Multiple paths after --config.db both target the db subtree."""
        p1 = tmp_toml("host = 'h1'\nport = 1111\nname = 'db'\n", "db1.toml")
        p2 = tmp_toml("host = 'h2'\n", "db2.toml")
        result = confarg.load(AppConfig, argv=["--config.db", str(p1), str(p2)], env={})
        assert result.db.host == "h2"  # second file wins
        assert result.db.port == 1111  # only in first file

    def test_cli_files_override_files_param(self, tmp_toml) -> None:
        """--config files (higher priority) override files= param."""
        p_base = tmp_toml("name = 'base'\ncount = 0\nrate = 0.0\nverbose = false\n", "base.toml")
        p_cli1 = tmp_toml("name = 'cli1'\n", "c1.toml")
        p_cli2 = tmp_toml("name = 'cli2'\n", "c2.toml")
        result = confarg.load(
            Flat,
            argv=["--config", str(p_cli1), str(p_cli2)],
            env={},
            files=[p_base],
        )
        assert result.name == "cli2"


# ---------------------------------------------------------------------------
# File format detection
# ---------------------------------------------------------------------------


class TestFileFormat:
    """Config file format is detected from extension."""

    def test_toml_extension(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """File with .toml extension is parsed as TOML."""
        p = tmp_path / "test.toml"
        p.write_text('name = "ext"\ncount = 1\nrate = 0.0\nverbose = false\n')
        result = loader.load(Flat, argv=[], env={}, files=[p])
        assert result.name == "ext"

    def test_yaml_extension(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """File with .yaml extension is parsed as YAML."""
        p = tmp_path / "test.yaml"
        p.write_text("name: yamlext\ncount: 1\nrate: 0.0\nverbose: false\n")
        result = loader.load(Flat, argv=[], env={}, files=[p])
        assert result.name == "yamlext"

    def test_yml_extension(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """File with .yml extension is parsed as YAML."""
        p = tmp_path / "test.yml"
        p.write_text("name: ymlext\ncount: 1\nrate: 0.0\nverbose: false\n")
        result = loader.load(Flat, argv=[], env={}, files=[p])
        assert result.name == "ymlext"

    def test_json_extension(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """File with .json extension is parsed as JSON."""
        p = tmp_path / "test.json"
        p.write_text('{"name": "jsonext", "count": 1, "rate": 0.0, "verbose": false}')
        result = loader.load(Flat, argv=[], env={}, files=[p])
        assert result.name == "jsonext"

    def test_unknown_extension_raises(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Unknown file extension raises an error."""
        p = tmp_path / "test.ini"
        p.write_text("[section]\nkey=val\n")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[p])


# ---------------------------------------------------------------------------
# Invalid config files
# ---------------------------------------------------------------------------


class TestInvalidConfigFiles:
    """Error handling for invalid config files."""

    def test_nonexistent_file(self, loader: ConfargLoader) -> None:
        """Non-existent file raises an error."""
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[Path("/nonexistent.toml")])

    def test_malformed_toml(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Malformed TOML raises an error."""
        p = tmp_path / "bad.toml"
        p.write_text("this is not valid toml [[[")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[p])

    def test_malformed_yaml(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Malformed YAML raises an error."""
        p = tmp_path / "bad.yaml"
        p.write_text(":\n  - :\n    - : :\n  [invalid")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[p])

    def test_malformed_json(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """Malformed JSON raises an error."""
        p = tmp_path / "bad.json"
        p.write_text("{name: no quotes}")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            loader.load(Flat, argv=[], env={}, files=[p])

    @pytest.mark.parametrize(
        ("suffix", "content"),
        [
            (".yaml", "- item1\n- item2\n"),
            (".yaml", "just a scalar\n"),
            (".yml", "- item1\n"),
            (".json", "[1, 2]"),
            (".json", '"just a scalar"'),
        ],
    )
    def test_non_dict_root_rejected(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        suffix: str,
        content: str,
    ) -> None:
        """A root config file whose top-level value is not a mapping is rejected, in every format."""
        p = tmp_path / f"root{suffix}"
        p.write_text(content)
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="must be a mapping"):
            loader.load(WithDefaults, argv=[], env={}, files=[p])

    def test_non_dict_root_after_include_rejected(self, loader: ConfargLoader, tmp_path: Path) -> None:
        """A root file resolving to a non-mapping through __include__ is rejected the same way."""
        (tmp_path / "inner.yaml").write_text("- item1\n- item2\n")
        p = tmp_path / "root.yaml"
        p.write_text("__include__: inner.yaml\n")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="must be a mapping"):
            loader.load(WithDefaults, argv=[], env={}, files=[p])

    @pytest.mark.parametrize("content", ["", "null\n"])
    def test_empty_yaml_root_is_not_rejected(
        self,
        loader: ConfargLoader,
        tmp_path: Path,
        content: str,
    ) -> None:
        """An empty YAML document contributes nothing rather than raising."""
        p = tmp_path / "empty.yaml"
        p.write_text(content)
        result = loader.load(WithDefaults, argv=[], env={}, files=[p])
        assert result.name == "default"


@dataclass
class _Untyped:
    """Fields typing nothing, so a document's keys reach the merge as its parser built them."""

    s: Any = None
    d: Any = None
    rows: Any = None


class TestADocumentWritesEachKeyOnce:
    """A mapping writing one key twice is refused where it is parsed, never kept last (BUG-313)."""

    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            pytest.param("s: a\ns: b\n", "key 's' is written twice in one mapping, at lines 1 and 2", id="same"),
            pytest.param("s: a\ns: a\n", "key 's' is written twice in one mapping, at lines 1 and 2", id="same-value"),
            pytest.param("s: a\n's': b\n", "key 's' is written twice in one mapping, at lines 1 and 2", id="quoted"),
            pytest.param(
                "d:\n  x: 1\n  x: 2\n",
                "key 'x' is written twice in one mapping, at lines 2 and 3",
                id="nested",
            ),
            pytest.param("d: {x: 1, x: 2}\n", "key 'x' is written twice in one mapping, both on line 1", id="flow"),
            pytest.param("&k s: a\n*k : b\n", "key 's' is written twice in one mapping, both on line 1", id="alias"),
            pytest.param(
                "d:\n  !!int 1: a\n  !!int 01: b\n",
                "key 1 is written twice in one mapping, at lines 2 and 3",
                id="int-spellings",
            ),
            pytest.param(
                "d:\n  !!int 1: a\n  !!bool true: b\n",
                "keys 1 and True both read as the key 1 in one mapping, at lines 2 and 3",
                id="int-and-bool",
            ),
            pytest.param(
                "d:\n  !!int 1: a\n  !!float 1.0: b\n",
                "keys 1 and 1.0 both read as the key 1 in one mapping, at lines 2 and 3",
                id="int-and-float",
            ),
            pytest.param(
                "b1: &b1 {x: 1}\nb2: &b2 {y: 2}\nd:\n  <<: *b1\n  <<: *b2\n",
                "key '<<' is written twice in one mapping, at lines 4 and 5",
                id="merge-key",
            ),
            pytest.param(
                "b: &b {x: 0}\nd:\n  <<: *b\n  x: 1\n  x: 2\n",
                "key 'x' is written twice in one mapping, at lines 4 and 5",
                id="own-twice-over-merged",  # the merge keeps one pair a key, which must not hide the second
            ),
            pytest.param("d: !!set {a, a}\n", "key 'a' is written twice in one mapping, both on line 1", id="set"),
            pytest.param(
                "d: {!!float .nan: a, !!float .nan: b}\n",
                "key nan is written twice in one mapping, both on line 1",
                id="nan",  # PyYAML builds every .nan as one object, which a dict holds once
            ),
        ],
    )
    def test_yaml_names_both_lines(self, tmp_path: Path, text: str, reason: str) -> None:
        """YAML calls a duplicate key an error, and so does a key two spellings build alike in a dict."""
        p = tmp_path / "dup.yaml"
        p.write_text(text)
        with pytest.raises(
            confarg.exceptions.InvalidConfigFileError,
            match=rf"^Cannot read .*dup\.yaml: {re.escape(reason)}\.$",
        ):
            confarg.merge(_Untyped, argv=[], env={}, files=[p])

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            pytest.param("b: &b {x: 1}\nd:\n  <<: *b\n  x: 2\n", {"x": 2}, id="own-over-merged"),
            pytest.param(
                "b: &b {!!int 1: merged}\nd:\n  <<: *b\n  !!int 01: own\n",
                {1: "own"},
                id="own-spelled-otherwise",
            ),
            pytest.param("b1: &b1 {x: 1}\nb2: &b2 {x: 2}\nd:\n  <<: [*b1, *b2]\n", {"x": 1}, id="earlier-merged"),
            pytest.param(
                "a: &a {!!int 1: a}\nb: &b {<<: *a, !!int 01: b}\nd:\n  <<: *b\n",
                {1: "b"},
                id="merged-source-merges",  # b is flattened as d's source before it is built itself
            ),
        ],
    )
    def test_a_merged_key_is_no_duplicate(self, tmp_path: Path, text: str, expected: Any) -> None:
        """A mapping's own key overrides one ``<<`` merges in, and the earliest merged mapping wins, as YAML says."""
        p = tmp_path / "merged.yaml"
        p.write_text(text)
        assert confarg.merge(_Untyped, argv=[], env={}, files=[p])["d"] == expected

    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            pytest.param('{"s": "a", "s": "b"}', "key 's' is written twice in the top-level object", id="top-level"),
            pytest.param(
                '{"s": "a", "\\u0073": "b"}',
                "key 's' is written twice in the top-level object",
                id="escaped",
            ),
            pytest.param(
                '{"d": {"host": "a", "port": 1, "host": "b"}}',
                "key 'host' is written twice in the object at 'd'",
                id="nested",
            ),
            pytest.param(
                '{"rows": [{"x": 1}, {"x": 1, "x": 2}]}',
                "key 'x' is written twice in the object at 'rows[1]'",
                id="in-a-list",
            ),
        ],
    )
    def test_json_names_the_object(self, tmp_path: Path, text: str, reason: str) -> None:
        """JSON's parser gives an object no position, so the refusal names its path in the document."""
        p = tmp_path / "dup.json"
        p.write_text(text)
        with pytest.raises(
            confarg.exceptions.InvalidConfigFileError,
            match=rf"^Cannot read .*dup\.json: {re.escape(reason)}\.$",
        ):
            confarg.merge(_Untyped, argv=[], env={}, files=[p])

    def test_a_mount_value_spelled_as_json(self, tmp_path: Path) -> None:
        """The dict form of a ``--config.<path>`` value is JSON, read by the same decoder."""
        value = f'{{"path": "{(tmp_path / "a.json").as_posix()}", "path": "b.json"}}'
        with pytest.raises(
            ConfargError,
            match=re.escape(
                f"Cannot read the config-file value {value!r}: key 'path' is written twice in the top-level object.",
            ),
        ):
            confarg.merge(_Untyped, argv=["--config.d", value], env={})


# ---------------------------------------------------------------------------
# Config file with collections
# ---------------------------------------------------------------------------


class TestConfigFileCollections:
    """Collections loaded from config files."""

    def test_collections_from_toml(self, loader: ConfargLoader, tmp_toml) -> None:
        """Multiple collection types from TOML."""
        path = tmp_toml("""\
            names = ["a", "b"]
            counts = [1, 2, 3]
            tags = ["t1", "t2"]

            [mapping]
            k = 10
        """)
        result = loader.load(WithCollections, argv=[], env={}, files=[path])
        assert result.names == ["a", "b"]
        assert result.tags == {"t1", "t2"}
        assert result.mapping == {"k": 10}

    def test_collections_from_yaml(self, loader: ConfargLoader, tmp_yaml) -> None:
        """Multiple collection types from YAML."""
        path = tmp_yaml("""\
            names:
              - a
              - b
            counts:
              - 1
              - 2
            tags:
              - t1
            mapping:
              k: 10
        """)
        result = loader.load(WithCollections, argv=[], env={}, files=[path])
        assert result.names == ["a", "b"]
        assert result.tags == {"t1"}
        assert result.mapping == {"k": 10}


# ---------------------------------------------------------------------------
# env_config: config file path via env var
# ---------------------------------------------------------------------------


class TestEnvConfig:
    """Config file path specified via an env var (env_config parameter)."""

    def test_basic(self, tmp_toml) -> None:
        """Env var pointing to a file loads that file."""
        path = tmp_toml('name = "from_env_config"\ncount = 7\nrate = 1.5\nverbose = true')
        result = confarg.load(
            Flat,
            argv=[],
            env={"MYAPP_MY_CONFIG": str(path)},
            env_prefix="MYAPP_",
            env_config="MYAPP_MY_CONFIG",
        )
        assert result.name == "from_env_config"
        assert result.count == 7

    def test_env_var_not_set(self, tmp_toml) -> None:
        """When the named env var is absent, no file is loaded."""
        result = confarg.load(
            Flat,
            argv=["--name", "cli_name", "--count", "1", "--rate", "0.5", "--verbose", "true"],
            env={},
            env_config="MY_CONFIG",
        )
        assert result.name == "cli_name"

    def test_env_config_none_is_default(self, tmp_toml) -> None:
        """env_config=None (default) does nothing even if the dict has a path-like value."""
        path = tmp_toml('name = "should_not_load"\ncount = 99\nrate = 0.1\nverbose = false')
        result = confarg.load(
            Flat,
            argv=["--name", "cli_name", "--count", "1", "--rate", "0.5", "--verbose", "true"],
            env={"MY_CONFIG": str(path)},
        )
        assert result.name == "cli_name"

    def test_priority_over_files(self, tmp_toml) -> None:
        """env_config file overrides values from the static files= list."""
        base = tmp_toml('name = "base"\ncount = 1\nrate = 0.1\nverbose = false', "base.toml")
        override = tmp_toml('name = "env_override"', "override.toml")
        result = confarg.load(
            Flat,
            argv=[],
            env={"MY_CONFIG": str(override)},
            env_config="MY_CONFIG",
            files=[base],
        )
        assert result.name == "env_override"
        assert result.count == 1  # from base, not overridden

    def test_priority_under_env_vars(self, tmp_toml) -> None:
        """Regular env vars override values from the env_config file."""
        path = tmp_toml('name = "from_file"\ncount = 5\nrate = 1.0\nverbose = false')
        result = confarg.load(
            Flat,
            argv=[],
            env={"MYAPP_MY_CONFIG": str(path), "MYAPP_NAME": "from_env"},
            env_prefix="MYAPP_",
            env_config="MYAPP_MY_CONFIG",
        )
        assert result.name == "from_env"
        assert result.count == 5

    def test_priority_under_cli(self, tmp_toml) -> None:
        """CLI args override values from the env_config file."""
        path = tmp_toml('name = "from_file"\ncount = 5\nrate = 1.0\nverbose = false')
        result = confarg.load(
            Flat,
            argv=["--name", "from_cli"],
            env={"MYAPP_MY_CONFIG": str(path)},
            env_prefix="MYAPP_",
            env_config="MYAPP_MY_CONFIG",
        )
        assert result.name == "from_cli"
        assert result.count == 5

    def test_priority_under_cli_config(self, tmp_toml) -> None:
        """CLI --config file overrides the env_config file."""
        env_file = tmp_toml('name = "from_env_config"\ncount = 1\nrate = 0.1\nverbose = false', "env.toml")
        cli_file = tmp_toml('name = "from_cli_config"\ncount = 2\nrate = 0.2\nverbose = true', "cli.toml")
        result = confarg.load(
            Flat,
            argv=["--config", str(cli_file)],
            env={"MYAPP_MY_CONFIG": str(env_file)},
            env_prefix="MYAPP_",
            env_config="MYAPP_MY_CONFIG",
        )
        assert result.name == "from_cli_config"

    def test_bad_path_raises(self) -> None:
        """A non-existent path in the env var raises InvalidConfigFileError."""
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            confarg.load(
                Flat,
                argv=[],
                env={"MY_CONFIG": "/nonexistent/path/config.toml"},
                env_config="MY_CONFIG",
            )


# ---------------------------------------------------------------------------
# Env var sub-config files: CONFARG_CONFIG__subpath=file.yaml
# ---------------------------------------------------------------------------


class TestEnvVarSubConfig:
    """Sub-config file loading via CONFARG_CONFIG[__subpath]=file.yaml."""

    def test_subpath(self, tmp_toml) -> None:
        """CONFARG_CONFIG__DB=db.toml loads db section from a file."""
        db_file = tmp_toml("host = 'dbhost'\nport = 5432\nname = 'mydb'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={"CONFARG_CONFIG__DB": str(db_file)},
            env_prefix="CONFARG_",
        )
        assert result.db.host == "dbhost"
        assert result.db.port == 5432

    def test_unknown_subpath_rejected(self, tmp_toml) -> None:
        """CONFARG_CONFIG__DBB is an error naming the variable, not a silent mount (BUG-50)."""
        db_file = tmp_toml("host = 'h'\nport = 1\nname = 'n'\n", "db.toml")
        with pytest.raises(ConfargError, match="names no field") as excinfo:
            confarg.load(
                AppConfig,
                argv=[],
                env={"CONFARG_CONFIG__DBB": str(db_file)},
                env_prefix="CONFARG_",
            )
        assert "CONFARG_CONFIG__DBB" in str(excinfo.value)
        assert "Valid fields" in str(excinfo.value)

    def test_lowercase_subpath_still_mounts(self, tmp_toml) -> None:
        """A case-insensitive match on a real field stays accepted (BUG-50)."""
        db_file = tmp_toml("host = 'h'\nport = 1\nname = 'n'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={"CONFARG_CONFIG__db": str(db_file)},
            env_prefix="CONFARG_",
        )
        assert result.db.host == "h"

    def test_root_load(self, tmp_toml) -> None:
        """CONFARG_CONFIG=file.toml (no subpath) loads the file at root."""
        path = tmp_toml(
            "name = 'from_env_file'\ncount = 7\nrate = 1.5\nverbose = true\n",
            "conf.toml",
        )
        result = confarg.load(
            Flat,
            argv=[],
            env={"CONFARG_CONFIG": str(path)},
            env_prefix="CONFARG_",
        )
        assert result.name == "from_env_file"
        assert result.count == 7

    def test_case_insensitive_flag(self, tmp_toml) -> None:
        """The CONFIG segment is matched case-insensitively."""
        db_file = tmp_toml("host = 'h'\nport = 1\nname = 'n'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={"CONFARG_config__DB": str(db_file)},
            env_prefix="CONFARG_",
        )
        assert result.db.host == "h"

    def test_priority_over_files_param(self, tmp_toml) -> None:
        """Env-var sub-config overrides the same keys from the files= param."""
        base = tmp_toml(
            "[db]\nhost = 'base'\nport = 1\nname = 'base'\n",
            "base.toml",
        )
        db_file = tmp_toml("host = 'env_file'\nport = 5432\nname = 'mydb'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={"CONFARG_CONFIG__DB": str(db_file)},
            env_prefix="CONFARG_",
            files=[base],
        )
        assert result.db.host == "env_file"

    def test_priority_under_inline_env(self, tmp_toml) -> None:
        """Inline env vars override keys from an env-var sub-config file."""
        db_file = tmp_toml("host = 'from_file'\nport = 5432\nname = 'mydb'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={
                "CONFARG_CONFIG__DB": str(db_file),
                "CONFARG_DB__HOST": "from_inline",
            },
            env_prefix="CONFARG_",
        )
        assert result.db.host == "from_inline"
        assert result.db.port == 5432  # still from the file

    def test_priority_under_cli_config(self, tmp_toml) -> None:
        """--config.db (CLI) overrides the env-var sub-config file."""
        env_file = tmp_toml("host = 'from_env_file'\nport = 1\nname = 'e'\n", "env.toml")
        cli_file = tmp_toml("host = 'from_cli_file'\nport = 2\nname = 'c'\n", "cli.toml")
        result = confarg.load(
            AppConfig,
            argv=["--config.db", str(cli_file)],
            env={"CONFARG_CONFIG__DB": str(env_file)},
            env_prefix="CONFARG_",
        )
        assert result.db.host == "from_cli_file"

    def test_priority_under_inline_cli(self, tmp_toml) -> None:
        """Inline CLI args override keys from an env-var sub-config file."""
        db_file = tmp_toml("host = 'from_file'\nport = 5432\nname = 'mydb'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=["--db.host", "from_cli"],
            env={"CONFARG_CONFIG__DB": str(db_file)},
            env_prefix="CONFARG_",
        )
        assert result.db.host == "from_cli"
        assert result.db.port == 5432

    def test_multiple_subpaths(self, tmp_toml) -> None:
        """Multiple env-var sub-config pointers load into separate subtrees."""
        db_file = tmp_toml("host = 'h'\nport = 5432\nname = 'db'\n", "db.toml")
        cache_file = tmp_toml("enabled = false\nttl = 60\n", "cache.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={
                "CONFARG_CONFIG__DB": str(db_file),
                "CONFARG_CONFIG__CACHE": str(cache_file),
            },
            env_prefix="CONFARG_",
        )
        assert result.db.host == "h"
        assert result.cache.enabled is False
        assert result.cache.ttl == 60

    def test_custom_config_flag(self, tmp_toml) -> None:
        """A custom config_flag= is honored in env var matching."""
        db_file = tmp_toml("host = 'h'\nport = 1\nname = 'n'\n", "db.toml")
        result = confarg.load(
            AppConfig,
            argv=[],
            env={"CONFARG_INCLUDE__DB": str(db_file)},
            env_prefix="CONFARG_",
            config_flag="include",
        )
        assert result.db.host == "h"

    def test_bad_path_raises(self) -> None:
        """A non-existent path in a CONFIG env var raises InvalidConfigFileError."""
        with pytest.raises(confarg.exceptions.InvalidConfigFileError):
            confarg.load(
                AppConfig,
                argv=[],
                env={"CONFARG_CONFIG__DB": "/nonexistent/db.toml"},
                env_prefix="CONFARG_",
            )

    def test_env_config_load_order_shallow_before_deep(self, tmp_toml) -> None:
        """Env-var config files are loaded shallower-path-first so deeper paths win.

        Without the sort, dict insertion order would determine the winner.  This
        test constructs the env dict so that the deeper var (CONFIG__DB) is
        inserted first; if no sort were applied the global file (CONFIG) would
        load second and its db.host value would incorrectly win.
        """
        global_file = tmp_toml(
            "[db]\nhost = 'global_host'\nport = 5432\nname = 'db'\n",
            "global.toml",
        )
        db_file = tmp_toml("host = 'db_host'\nport = 5432\nname = 'db'\n", "db.toml")
        # CONFIG__DB inserted first — without sorting it would load first and be
        # overridden by CONFIG (global), giving the wrong winner.
        result = confarg.load(
            AppConfig,
            argv=[],
            env={
                "CONFARG_CONFIG__DB": str(db_file),
                "CONFARG_CONFIG": str(global_file),
            },
            env_prefix="CONFARG_",
        )
        assert result.db.host == "db_host"  # deeper path wins


# ---------------------------------------------------------------------------
# Remote config sources
# ---------------------------------------------------------------------------


class TestRemoteConfigSources:
    """Every format loads over a URL exactly as it does from a path."""

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("app.yaml", "name: served\ncount: 7\n"),
            ("app.yml", "name: served\ncount: 7\n"),
            ("app.json", '{"name": "served", "count": 7}'),
            ("app.toml", 'name = "served"\ncount = 7\n'),
        ],
    )
    def test_every_format_loads_over_http(self, tmp_path: Path, tmp_http: str, name: str, content: str) -> None:
        """The format is chosen by the URL's extension, for each supported format."""
        (tmp_path / name).write_text(content, encoding="utf-8")
        cfg = confarg.load(WithDefaults, files=[f"{tmp_http}/{name}"], argv=[])
        assert (cfg.name, cfg.count) == ("served", 7)

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("app.yaml", "name: from-file-url\ncount: 2\n"),
            ("app.json", '{"name": "from-file-url", "count": 2}'),
            ("app.toml", 'name = "from-file-url"\ncount = 2\n'),
        ],
    )
    def test_every_format_loads_over_a_file_url(self, tmp_path: Path, name: str, content: str) -> None:
        """A file:// URL reaches the same loaders, with no network involved."""
        p = tmp_path / name
        p.write_text(content, encoding="utf-8")
        cfg = confarg.load(WithDefaults, files=[p.as_uri()], argv=[])
        assert (cfg.name, cfg.count) == ("from-file-url", 2)

    def test_a_url_and_its_path_produce_the_same_merged_dict(self, tmp_path: Path) -> None:
        """file:// is not a second code path."""
        p = tmp_path / "app.yaml"
        p.write_text("name: same\ncount: 1\n", encoding="utf-8")
        assert confarg.merge(WithDefaults, files=[str(p)], argv=[]) == confarg.merge(
            WithDefaults,
            files=[p.as_uri()],
            argv=[],
        )

    def test_a_query_string_does_not_confuse_the_format(self, tmp_path: Path, tmp_http: str) -> None:
        """An extension followed by a query string still dispatches on the extension."""
        (tmp_path / "app.yaml").write_text("name: served\n", encoding="utf-8")
        cfg = confarg.load(WithDefaults, files=[f"{tmp_http}/app.yaml?env=prod"], argv=[])
        assert cfg.name == "served"

    def test_an_extensionless_url_is_refused(self, tmp_http: str) -> None:
        """Nothing sniffs content, so a URL with no extension cannot be loaded."""
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="no file extension"):
            confarg.load(WithDefaults, files=[f"{tmp_http}/api/config"], argv=[])

    def test_an_unsupported_extension_is_refused(self, tmp_path: Path, tmp_http: str) -> None:
        """An unsupported extension over HTTP gets the same verdict as on disk."""
        (tmp_path / "app.xyz").write_text("nope", encoding="utf-8")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="Unsupported"):
            confarg.load(WithDefaults, files=[f"{tmp_http}/app.xyz"], argv=[])

    def test_a_malformed_served_document_names_the_url(self, tmp_path: Path, tmp_http: str) -> None:
        """A parse failure reports the location it came from."""
        (tmp_path / "app.json").write_text("{bad json", encoding="utf-8")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match=r"Malformed JSON.*app\.json"):
            confarg.load(WithDefaults, files=[f"{tmp_http}/app.json"], argv=[])

    def test_a_non_dict_root_over_http_is_refused(self, tmp_path: Path, tmp_http: str) -> None:
        """The root-is-a-mapping rule applies to a served document too."""
        (tmp_path / "app.yaml").write_text("- one\n- two\n", encoding="utf-8")
        with pytest.raises(confarg.exceptions.InvalidConfigFileError, match="must be a mapping"):
            confarg.load(WithDefaults, files=[f"{tmp_http}/app.yaml"], argv=[])

    def test_an_empty_served_document_contributes_nothing(self, tmp_path: Path, tmp_http: str) -> None:
        """An empty document is the one non-dict root that passes, over HTTP as on disk."""
        (tmp_path / "app.yaml").write_text("", encoding="utf-8")
        cfg = confarg.load(WithDefaults, files=[f"{tmp_http}/app.yaml"], argv=[])
        assert cfg == WithDefaults()

    def test_urls_layer_left_to_right(self, tmp_path: Path, tmp_http: str) -> None:
        """Two URLs in files= are one priority level, later winning."""
        (tmp_path / "base.yaml").write_text("name: base\ncount: 1\n", encoding="utf-8")
        (tmp_path / "over.yaml").write_text("count: 2\n", encoding="utf-8")
        cfg = confarg.load(
            WithDefaults,
            files=[f"{tmp_http}/base.yaml", f"{tmp_http}/over.yaml"],
            argv=[],
        )
        assert (cfg.name, cfg.count) == ("base", 2)

    def test_expressions_in_a_served_document_resolve(self, tmp_path: Path, tmp_http: str) -> None:
        """A served document is a configuration layer like any other, expressions included."""
        (tmp_path / "app.yaml").write_text("name: served\nrate: ${count * 1.5}\ncount: 4\n", encoding="utf-8")
        cfg = confarg.load(WithDefaults, files=[f"{tmp_http}/app.yaml"], argv=[])
        assert cfg.rate == 6.0

    def test_a_served_document_is_mounted_under_a_subpath(self, tmp_path: Path, tmp_http: str) -> None:
        """A URL mounts under --config.<subpath> as a path does."""
        (tmp_path / "db.yaml").write_text("host: h\nport: 1\nname: n\n", encoding="utf-8")
        cfg = confarg.load(AppConfig, argv=["--config.db", f"{tmp_http}/db.yaml"], env={})
        assert (cfg.db.host, cfg.db.port, cfg.db.name) == ("h", 1, "n")


# ---------------------------------------------------------------------------
# Writing a file: what each format holds (BUG-245, BUG-251)
# ---------------------------------------------------------------------------


class _Level(enum.IntEnum):
    LOW = 1


@dataclass
class _IntKeys:
    d: dict[int, int] = field(default_factory=dict)


@dataclass
class _BoolKeys:
    d: dict[bool, int] = field(default_factory=dict)


@dataclass
class _FloatKeys:
    d: dict[float, int] = field(default_factory=dict)


@dataclass
class _EnumKeys:
    d: dict[_Level, int] = field(default_factory=dict)


@dataclass
class _DateKeys:
    d: dict[date, int] = field(default_factory=dict)


@dataclass
class _AnyHolder:
    a: Any = None


@dataclass
class _LockHolder:
    name: str = "svc"
    lock: Any = field(default_factory=threading.Lock)


@dataclass
class _Optional:
    timeout: int | None = None


@dataclass
class _Numbers:
    ratio: float = math.inf
    big: int = 2**70


_FORMATS = [".toml", ".json", ".yaml"]
_FORMAT_NAMES = {".toml": "TOML", ".json": "JSON", ".yaml": "YAML"}


class TestAFileWritesAKeyAsItsFormatHoldsIt:
    """Every format writes a key that is no string as the text the other channels spell it by (BUG-245, BUG-254)."""

    @pytest.mark.parametrize("suffix", _FORMATS)
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(_IntKeys({1: 5}), id="int"),
            pytest.param(_BoolKeys({True: 5}), id="bool"),
            pytest.param(_FloatKeys({1.5: 5}), id="float"),
            pytest.param(_EnumKeys({_Level.LOW: 5}), id="int-enum"),
            pytest.param(_DateKeys({date(2020, 1, 1): 5}), id="date"),
        ],
    )
    def test_a_typed_key_reads_back(self, tmp_path: Path, suffix: str, value: Any) -> None:
        """Every typed key is written, and reads back as the key it was."""
        out = tmp_path / f"c{suffix}"
        confarg.dump_file(value, out)
        assert confarg.load(type(value), argv=[], env={}, files=[out]) == value

    @pytest.mark.parametrize(
        ("key", "spelled"),
        [
            pytest.param(1, "1", id="int"),
            pytest.param(True, "true", id="bool"),
            pytest.param(None, "null", id="none"),
            pytest.param(1.5, "1.5", id="float"),
            pytest.param(date(2020, 1, 1), "2020-01-01", id="date"),
        ],
    )
    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_a_raw_key_is_written_as_its_spelling(self, tmp_path: Path, suffix: str, key: Any, spelled: str) -> None:
        """A raw dict's key, as a YAML file loads it, is written as JSON spells it, a date as its ISO text."""
        out = tmp_path / f"c{suffix}"
        confarg.dump_file({"a": {key: 6}}, out)
        assert confarg.load(_AnyHolder, argv=[], env={}, files=[out]).a == {spelled: 6}

    def test_a_merged_yaml_dict_is_written_to_toml(self, tmp_path: Path) -> None:
        """The ticket's case: a YAML file's integer and date keys, merged, then written to TOML."""
        (tmp_path / "base.yaml").write_text("d: {1: 5}\na: {2020-01-01: 6}\n")
        merged = confarg.merge(_AnyHolder, files=[str(tmp_path / "base.yaml")], argv=[], env={})
        confarg.dump_file(merged, tmp_path / "out.toml")
        assert (tmp_path / "out.toml").read_text() == "[d]\n1 = 5\n\n[a]\n2020-01-01 = 6\n"

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_two_keys_spelled_alike_keep_both_values(self, tmp_path: Path, suffix: str) -> None:
        """``1`` and ``'1'`` would both be written ``"1"``: the second is written under a placeholder key."""
        out = tmp_path / f"c{suffix}"
        with pytest.warns(ConfargWarning, match=r"Key '1' at 'a' is written as \"<unwritten key: '1'>\""):
            confarg.dump_file(_AnyHolder({1: 5, "1": 6}), out)
        assert confarg.load(_AnyHolder, argv=[], env={}, files=[out]).a == {"1": 5, "<unwritten key: '1'>": 6}

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_two_keys_spelled_alike_in_a_dict_are_refused(self, tmp_path: Path, suffix: str) -> None:
        """A dict is written as it is: ``1`` and ``'1'`` are refused, offering no format, as none holds both."""
        out = tmp_path / f"c{suffix}"
        fmt = _FORMAT_NAMES[suffix]
        with pytest.raises(ConfargError, match=rf"keys 1 and '1' at 'a' to {fmt}: both are written '1'\.$"):
            confarg.dump_file({"a": {1: 5, "1": 6}}, out)
        assert not out.exists()

    def test_a_yaml_key_is_written_quoted(self, tmp_path: Path) -> None:
        """PyYAML quotes text another YAML reader would type, so every reader reads the key confarg does."""
        out = tmp_path / "c.yaml"
        confarg.dump_file(_AnyHolder({1: 6, None: 7}), out)
        assert out.read_text().splitlines()[3:] == ["a:", "  '1': 6", "  'null': 7"]

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_a_key_no_reader_reads_back_is_refused(self, tmp_path: Path, suffix: str) -> None:
        """A tuple key has no text, and a YAML file's complex key does not load: refused by every format."""
        with pytest.raises(ConfargError, match=r"key \(1, 2\) at 'a'"):
            confarg.dump_file({"a": {(1, 2): 6}}, tmp_path / f"c{suffix}")


class TestAFileRefusesAValueItsFormatDoesNotHold:
    """``dump_file()`` refuses a value its format does not hold, naming its path, leaving the file alone (BUG-251)."""

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_an_object_no_configuration_spells_is_a_placeholder(self, tmp_path: Path, suffix: str) -> None:
        """A lock in an ``Any`` field is no value a file holds: the file holds a placeholder naming its class."""
        out = tmp_path / f"c{suffix}"
        with pytest.warns(ConfargWarning, match="lock"):
            confarg.dump_file(_LockHolder(), out)
        assert confarg.load(_LockHolder, argv=[], env={}, files=[out]).lock == "<unwritten: _thread.lock>"

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_an_object_in_a_dict_is_refused(self, tmp_path: Path, suffix: str) -> None:
        """A dict is written as it is, so a lock in it is refused, naming ``lock``."""
        with pytest.raises(ConfargError, match=r"Cannot write .*lock.* at 'lock'"):
            confarg.dump_file({"lock": threading.Lock()}, tmp_path / f"c{suffix}")

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_a_refused_dump_leaves_the_file_as_it_was(self, tmp_path: Path, suffix: str) -> None:
        """Nothing is written before the whole file is known to be writable."""
        out = tmp_path / f"c{suffix}"
        out.write_text("# hand-written\n")
        with pytest.raises(ConfargError):
            confarg.dump_file({"lock": threading.Lock()}, out)
        assert out.read_text() == "# hand-written\n"

    def test_a_raw_object_is_refused(self, tmp_path: Path) -> None:
        """A raw dict's object is refused as an instance's is, at its path inside a list."""
        with pytest.raises(ConfargError, match=r"Cannot write .*object.* at 'a\[1\]' to JSON"):
            confarg.dump_file({"a": [1, object()]}, tmp_path / "c.json")

    def test_toml_refuses_none(self, tmp_path: Path) -> None:
        """TOML has no null: a None in a dict is refused, naming its path and the formats that hold it."""
        with pytest.raises(ConfargError, match=r"Cannot write None at 'timeout' to TOML.*YAML.*JSON"):
            confarg.dump_file({"timeout": None}, tmp_path / "c.toml")

    @pytest.mark.parametrize(
        ("value", "where"),
        [(_Optional(), "timeout"), (_AnyHolder([1, None]), "a[1]")],
        ids=["typed", "any-list"],
    )
    def test_toml_writes_an_objects_none_as_a_placeholder(self, tmp_path: Path, value: Any, where: str) -> None:
        """TOML has no null: an object's None is written as a placeholder, and the warning says so."""
        out = tmp_path / "c.toml"
        with pytest.warns(ConfargWarning) as record:
            confarg.dump_file(value, out)
        assert [str(w.message) for w in record] == [
            f"Value at {where!r} is written as '<unwritten: None>': TOML has no null.",
        ]
        assert '"<unwritten: None>"' in out.read_text()

    @pytest.mark.parametrize("suffix", [".json", ".yaml"])
    def test_json_and_yaml_hold_none(self, tmp_path: Path, suffix: str) -> None:
        """A JSON and a YAML file write None as their null."""
        confarg.dump_file(_Optional(), tmp_path / f"c{suffix}")
        assert confarg.load(_Optional, argv=[], env={}, files=[tmp_path / f"c{suffix}"]) == _Optional()

    @pytest.mark.parametrize("suffix", _FORMATS)
    def test_a_value_confarg_reads_back_is_written(self, tmp_path: Path, suffix: str) -> None:
        """An infinite float and an int past 64 bits are written: confarg's own reader reads them back."""
        confarg.dump_file(_Numbers(), tmp_path / f"c{suffix}")
        assert confarg.load(_Numbers, argv=[], env={}, files=[tmp_path / f"c{suffix}"]) == _Numbers()
