# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for _tags.py -- finding and importing the classes a configuration names by its tag.

The scans are framework-neutral, so they are unit-tested here; that a *front-end* honours a
subclass nobody imported is a contract test (tests/cli/test_backend_contract.py).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from confarg import _tags
from confarg._parse_cli import _config_pairs_in
from confarg._tags import (
    _partial_config_from_argv,
    _tags_from_argv,
    _tags_from_config,
    argv_key_values,
    class_named,
    collect_tags,
    config_positions,
    import_tagged_classes,
)
from tests.conftest import make_target, raiser

if TYPE_CHECKING:
    from confarg._merge import MergeDict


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
# _partial_config_from_argv
# ---------------------------------------------------------------------------


class TestPartialConfigFromArgv:
    """Tests for _partial_config_from_argv."""

    def test_reads_toml_from_argv(self, tmp_path) -> None:
        """Test that TOML config file is read from argv."""
        cfg = tmp_path / "cfg.toml"
        cfg.write_text('[db]\nclass = "myapp.ServerDB"\n')
        result = _partial_config_from_argv([f"--config={cfg}"], "config")
        assert result == {"db": {"class": "myapp.ServerDB"}}

    def test_reads_multiple_config_files(self, tmp_path) -> None:
        """Test that multiple config files are merged together."""
        cfg1 = tmp_path / "a.toml"
        cfg1.write_text("x = 1\n")
        cfg2 = tmp_path / "b.toml"
        cfg2.write_text("y = 2\n")
        result = _partial_config_from_argv(["--config", str(cfg1), str(cfg2)], "config")
        assert result == {"x": 1, "y": 2}

    def test_missing_file_silently_ignored(self) -> None:
        """Test that a missing config file is silently ignored."""
        result = _partial_config_from_argv(["--config", "/nonexistent/file.toml"], "config")
        assert result == {}

    def test_does_not_read_subkey_config_flags(self, tmp_path) -> None:
        """--config.db file.toml is a subkey flag; root config collector ignores it."""
        cfg = tmp_path / "cfg.toml"
        cfg.write_text("x = 1\n")
        result = _partial_config_from_argv([f"--config.db={cfg}"], "config")
        assert result == {}

    def test_yaml_file_read(self, tmp_path) -> None:
        """Test that YAML config files are also read correctly."""
        pytest.importorskip("yaml")
        cfg = tmp_path / "cfg.yaml"
        cfg.write_text("db:\n  class: myapp.ServerDB\n")
        result = _partial_config_from_argv([f"--config={cfg}"], "config")
        assert result == {"db": {"class": "myapp.ServerDB"}}

    def test_empty_argv(self) -> None:
        """Test that empty argv returns an empty dict."""
        result = _partial_config_from_argv([], "config")
        assert result == {}

    def test_reads_the_run_vanilla_reads(self, tmp_path) -> None:
        """The paths after --config are the run vanilla's loop reads, a bare ``--`` inside it (REF-26).

        The scan stopped at any token starting with ``--``, where ``_config_pairs_in`` reads
        the ``--`` and what follows it as paths: the two named different files.
        """
        a, b = tmp_path / "a.toml", tmp_path / "b.toml"
        a.write_text("x = 1\n")
        b.write_text("y = 2\n")
        argv = ["--config", str(a), "--", str(b)]
        assert [path for _, path in _config_pairs_in(argv, _AppConfig, "", "config")] == [str(a), "--", str(b)]
        assert _partial_config_from_argv(argv, "config") == {"x": 1, "y": 2}

    def test_equals_spelled_flag_takes_a_run(self, tmp_path) -> None:
        """``--config=a b`` reads both paths, as vanilla's loop does (REF-26)."""
        a, b = tmp_path / "a.toml", tmp_path / "b.toml"
        a.write_text("x = 1\n")
        b.write_text("y = 2\n")
        assert _partial_config_from_argv([f"--config={a}", str(b)], "config") == {"x": 1, "y": 2}

    def test_a_value_spelled_like_the_flag_is_no_flag(self, tmp_path) -> None:
        """The value half of ``--name=--config`` is a value, so the path after it is no config file (REF-26).

        That half equals ``"--config"`` as a str does: only ``_looks_like_flag`` tells it from the flag.
        """
        a = tmp_path / "a.toml"
        a.write_text("x = 1\n")
        assert _partial_config_from_argv(["--name=--config", str(a)], "config") == {}


class TestArgvKeyValues:
    """argv_key_values splits argv as vanilla's loop does (REF-26)."""

    def test_a_dashed_token_that_is_no_flag_is_a_value(self) -> None:
        """``--3`` is no flag to the loop (``_looks_like_flag``), so it is ``--n``'s value."""
        assert list(argv_key_values(["--n", "--3"])) == [("n", "--3")]

    def test_a_bare_separator_is_no_flag(self) -> None:
        """A bare ``--`` names no key."""
        assert list(argv_key_values(["--", "x"])) == []

    def test_equals_value_spelled_like_a_flag_is_a_value(self) -> None:
        """The value half of ``--a=--b`` is a value, and ``--b`` names no key."""
        assert list(argv_key_values(["--a=--b", "c"])) == [("a", "--b")]


# ---------------------------------------------------------------------------
# _tags_from_argv
# ---------------------------------------------------------------------------


class TestTagsFromArgv:
    """Tests for _tags_from_argv."""

    def test_space_separated(self) -> None:
        """Test that space-separated --field.class value is parsed."""
        tags = _tags_from_argv(["--db.class", "myapp.ServerDB"])
        assert tags == {"db": ["myapp.ServerDB"]}

    def test_equals_form(self) -> None:
        """Test that --field.class=value form is parsed."""
        tags = _tags_from_argv(["--db.class=myapp.ServerDB"])
        assert tags == {"db": ["myapp.ServerDB"]}

    def test_multiple_tags(self) -> None:
        """Test that multiple class tag flags are all collected."""
        tags = _tags_from_argv(
            ["--db.class", "myapp.ServerDB", "--cache.class", "myapp.Redis"],
        )
        assert tags == {"db": ["myapp.ServerDB"], "cache": ["myapp.Redis"]}

    def test_a_restated_tag(self) -> None:
        """Each class argv names at one path is collected, in order (BUG-360)."""
        tags = _tags_from_argv(["--db.class", "myapp.ServerDB", "--db.port", "1", "--db.class=myapp.SQLiteDB"])
        assert tags == {"db": ["myapp.ServerDB", "myapp.SQLiteDB"]}

    def test_nested_prefix(self) -> None:
        """Test that a deeply nested class tag is keyed by full prefix."""
        tags = _tags_from_argv(["--db.backend.class", "myapp.Redis"])
        assert tags == {"db.backend": ["myapp.Redis"]}

    def test_no_match(self) -> None:
        """Test that argv with no class tags returns an empty dict."""
        tags = _tags_from_argv(["--host", "localhost", "--port", "5432"])
        assert tags == {}

    def test_ignores_flag_without_value(self) -> None:
        """Test that a class tag flag with no following value is ignored."""
        # --db.class at end of argv with no following value
        tags = _tags_from_argv(["--db.class"])
        assert tags == {}

    def test_ignores_flag_followed_by_another_flag(self) -> None:
        """Test that a class tag flag followed by another flag is ignored."""
        tags = _tags_from_argv(["--db.class", "--other"])
        assert tags == {}


# ---------------------------------------------------------------------------
# _tags_from_config
# ---------------------------------------------------------------------------


@dataclass
class _SelfLeaf:
    """A struct field of the node below, which the scan reaches without data."""

    a: int = 0


@dataclass
class _SelfNode:
    """A struct holding itself, through an optional field."""

    leaf: _SelfLeaf = field(default_factory=_SelfLeaf)
    child: _SelfNode | None = None


@dataclass
class _SelfHolder:
    """A target holding the self-holding struct."""

    node: _SelfNode = field(default_factory=_SelfNode)


@dataclass
class _SpecHolder:
    """Fields whose class key opens a callable spec, beside one holding it as data."""

    tool: Callable[..., Any] | None = None
    anything: Any = None
    labels: dict[str, str] = field(default_factory=dict)


class TestTagsFromConfig:
    """Tests for _tags_from_config."""

    def test_stops_where_the_data_stops(self) -> None:
        """The scan walks the data, so a type that holds itself ends where the data does.

        It descended into every struct field the data lacks as ``{}``, so a self-holding
        type recursed forever, whatever a ``--config`` file held.
        """
        assert _tags_from_config({"other": 1}, _SelfHolder) == {}

    def test_finds_struct_class_key(self) -> None:
        """Test that a class key is found in the merged config dict."""
        merged: MergeDict = {"db": {"class": "myapp.ServerDB", "host": "localhost"}}
        tags = _tags_from_config(merged, _AppConfig)
        assert tags == {"db": ["myapp.ServerDB"]}

    def test_empty_when_no_class_key(self) -> None:
        """Test that no class key in config yields an empty dict."""
        merged: MergeDict = {"db": {"host": "localhost"}}
        tags = _tags_from_config(merged, _AppConfig)
        assert tags == {}

    def test_empty_when_merged_empty(self) -> None:
        """Test that an empty merged config yields an empty tags dict."""
        tags = _tags_from_config({}, _AppConfig)
        assert tags == {}

    def test_a_spec_s_class_key_is_collected(self) -> None:
        """A Callable's and an ``Any``'s class key name the class construction builds, as argv's do (BUG-341).

        The scan collected the key on a struct and a union of several variants only, so the
        module a spec in a lower layer names stayed unloaded until construction.
        """
        merged: MergeDict = {
            "tool": {"class": "pkg.Tool"},
            "anything": {"class": "pkg.Thing"},
            "labels": {"class": "pkg.Entry"},
        }
        assert _tags_from_config(merged, _SpecHolder) == {"tool": ["pkg.Tool"], "anything": ["pkg.Thing"]}


@dataclass
class _Made:
    """What a typed call below builds, its own keys a struct's."""

    leaf: _SelfLeaf = field(default_factory=_SelfLeaf)


@dataclass
class _Walked:
    """A target whose struct fields are entered by their data, or not."""

    node: _SelfNode = field(default_factory=_SelfNode)
    made: _Made = field(default_factory=_Made)
    after: int = 0


class TestConfigPositions:
    """The one walk both config-parallel collectors read (REF-58), in step with the parse's type walk."""

    def test_pre_order_where_the_data_goes(self) -> None:
        """Each key the data holds is followed by the positions below it, in the data's order.

        A key the data does not hold is no position, and a typed ``call:``'s keys are the
        call's: nothing below it is one.
        """
        data: MergeDict = {
            "node": {"child": {"leaf": {"a": 1}}},
            "made": {"call": "builtins.dict", "leaf": {}},
        }
        assert [(path, value) for path, _, value in config_positions(data, _Walked)] == [
            ((), data),
            (("node",), data["node"]),
            (("node", "child"), {"leaf": {"a": 1}}),
            (("node", "child", "leaf"), {"a": 1}),
            (("node", "child", "leaf", "a"), 1),
            (("made",), data["made"]),
        ]

    def test_members_come_in_declaration_order(self) -> None:
        """A struct's keys are walked as the class declares them, so --help's order holds whatever the file's is."""
        data: MergeDict = {"after": 1, "made": {}, "node": {}}
        assert [path for path, _, _ in config_positions(data, _Walked)] == [(), ("node",), ("made",), ("after",)]

    def test_a_root_that_is_no_struct_holds_its_own_position(self) -> None:
        """The root is a position whatever its type; a key its type refuses is none."""
        assert list(config_positions({"a": 1}, int)) == [((), (int,), {"a": 1})]

    def test_a_named_variant_types_its_keys(self) -> None:
        """Below a union naming a variant, a key is typed by that variant alone (BUG-343, BUG-362)."""
        data: MergeDict = {"u": {"class": f"{__name__}._ForkA", "f": {"b": 1}}}
        positions = {path: types for path, types, _ in config_positions(data, _Forked)}
        assert positions["u", "f"] == (_Inner | None,)

    def test_ways_reaching_a_position_apart_yield_it_once(self) -> None:
        """An unnamed union whose variants type a key apart yields it once, with each type."""
        data: MergeDict = {"u": {"f": {"class": "x.Y"}}}
        positions = [(path, types) for path, types, _ in config_positions(data, _Forked)]
        assert [types for path, types in positions if path == ("u", "f")] == [(_Inner | None, int)]

    def test_list_items_and_dict_entries(self) -> None:
        """An item and an entry are positions, typed by the element and the value type (BUG-343)."""
        data: MergeDict = {"items": [{"b": 1}], "table": {"k": {"b": 2}}}
        positions = {path: types for path, types, _ in config_positions(data, _Collections)}
        assert positions["items", "0"] == (_Inner,)
        assert positions["table", "k"] == (_Inner,)

    def test_a_dict_key_holding_a_dot_is_one_segment(self) -> None:
        """A position's path is its segments: a dotted dict key spelled back would read as two."""
        data: MergeDict = {"table": {"a.b": {"b": 1}}}
        positions = {path: types for path, types, _ in config_positions(data, _Collections)}
        assert positions["table", "a.b"] == (_Inner,)


# ---------------------------------------------------------------------------
# collect_tags / import_tagged_classes
# ---------------------------------------------------------------------------


class TestRootLevelTag:
    """The root target is tagged by a bare ``--class``, keyed by the empty path."""

    def test_bare_flag_from_argv(self) -> None:
        """A bare --class carries the root target's own tag."""
        assert _tags_from_argv(["--class", "myapp.ServerDB"]) == {"": ["myapp.ServerDB"]}

    def test_bare_flag_equals_form(self) -> None:
        """The --class=PATH spelling too."""
        assert _tags_from_argv(["--class=myapp.ServerDB"]) == {"": ["myapp.ServerDB"]}

    def test_root_tag_from_config(self) -> None:
        """A tag on the root struct itself, not on one of its fields."""
        assert _tags_from_config({"class": "myapp.ServerDB"}, _DBBase) == {"": ["myapp.ServerDB"]}


class TestCollectTags:
    """Both sources together, argv winning."""

    def test_argv_wins_over_config(self, tmp_path) -> None:
        """The same field path tagged in both places resolves to the argv value."""
        cfg = tmp_path / "c.toml"
        cfg.write_text('[db]\nclass = "myapp.SQLiteDB"\n', newline="\n")
        tags = collect_tags(
            ["--config", str(cfg), "--db.class", "myapp.ServerDB"],
            _AppConfig,
            config_flag="config",
        )
        assert tags == {"db": ["myapp.ServerDB"]}

    def test_config_only(self, tmp_path) -> None:
        """A tag reaches the scan through a --config file alone."""
        cfg = tmp_path / "c.toml"
        cfg.write_text('[db]\nclass = "myapp.SQLiteDB"\n', newline="\n")
        tags = collect_tags(["--config", str(cfg)], _AppConfig, config_flag="config")
        assert tags == {"db": ["myapp.SQLiteDB"]}

    def test_config_flag_disabled(self, tmp_path) -> None:
        """With no config flag there is no file to read, and argv still answers."""
        tags = collect_tags(["--db.class", "myapp.ServerDB"], _AppConfig, config_flag="")
        assert tags == {"db": ["myapp.ServerDB"]}


@dataclass
class _Spec:
    v: int = 0


@dataclass
class _SubSpec(_Spec):
    w: int = 0


@dataclass
class _Holder:
    """A base naming no ``g``: the loop reads ``--f.g`` below it as text."""


@dataclass
class _HolderWithSpec(_Holder):
    g: _Spec = field(default_factory=_Spec)


@dataclass
class _HolderWithDict(_Holder):
    g: dict[str, str] = field(default_factory=dict)


@dataclass
class _HolderConfig:
    f: _Holder = field(default_factory=_Holder)


class TestAnArgvNamingReplacesALowerOne:
    """A node argv names is typed by no lower layer's naming, however argv spells its tag (REF-125).

    The naming scan ahead of the loop read argv unsplit, so an ``=``-spelled tag named
    nothing to it: the lower layer's class typed ``f.g`` as a struct, and the class key its
    whole value holds was collected, and imported, where the loop reads that value as text.
    """

    @pytest.mark.parametrize(
        "tag",
        [
            pytest.param([f"--f.class={__name__}._HolderWithDict"], id="equals"),
            pytest.param(["--f.class", f"{__name__}._HolderWithDict"], id="space"),
        ],
    )
    def test_the_tag_s_spelling_does_not_matter(self, tag: list[str]) -> None:
        """The lower layer names ``_HolderWithSpec`` at ``f``; argv's tag replaces it, so ``g``'s class key is data."""
        below: MergeDict = {"f": {"class": f"{__name__}._HolderWithSpec"}}
        argv = ["--f.g", f'{{"class": "{__name__}._SubSpec"}}', *tag]
        tags = collect_tags(argv, _HolderConfig, config_flag="config", below=below)
        assert tags == {"f": [f"{__name__}._HolderWithDict"]}


@dataclass
class _Inner:
    b: int = 0


@dataclass
class _ForkA:
    f: _Inner | None = None


@dataclass
class _ForkB:
    f: int = 0


@dataclass
class _Forked:
    """A union whose variants type ``f`` apart."""

    u: _ForkA | _ForkB = field(default_factory=_ForkA)


@dataclass
class _Collections:
    """A list and a dict of structs."""

    items: list[_Inner] = field(default_factory=list)
    table: dict[str, _Inner] = field(default_factory=dict)


class TestAnArgvTagIsCollectedWhereItSelectsAClass:
    """argv's class flag is collected only where the type at its path reads it as selecting a class (BUG-286).

    The scan is lexical, and skipped only a union no tag selects a variant of, so a ``dict``'s
    entry or a leaf's refused tag was imported, running the module it names.
    """

    @pytest.mark.parametrize(
        ("field_type", "selects"),
        [
            pytest.param(dict[str, str], False, id="dict"),
            pytest.param(int, False, id="int"),
            pytest.param(datetime, False, id="leaf-built-from-one-value"),
            pytest.param(type, False, id="type"),
            pytest.param(list[int], False, id="list"),
            pytest.param(int | dict[str, str], False, id="union-holding-it-as-data"),
            pytest.param(int | str, False, id="union-refusing-it"),
            pytest.param(_DBBase, True, id="struct"),
            pytest.param(_DBBase | None, True, id="optional-struct"),
            pytest.param(UUID, True, id="leaf-a-tag-opens"),
            pytest.param(Any, True, id="any"),
            pytest.param(Callable[[], int], True, id="callable"),
            pytest.param(_DBBase | int, True, id="union-with-a-struct"),
        ],
    )
    def test_by_the_type_at_its_path(
        self,
        field_type: Any,
        selects: bool,  # noqa: FBT001  # a parametrized expectation, not a call's flag
    ) -> None:
        """Construction imports a tag only where it selects a class; the scan asks the same question."""
        target = make_target("f", field_type, default=None)
        tags = collect_tags(["--f.class", "myapp.Thing"], target, config_flag="")
        assert tags == ({"f": ["myapp.Thing"]} if selects else {})

    def test_a_path_the_walk_cannot_resolve_is_collected(self) -> None:
        """A path through a subclass nobody imported yet resolves nowhere: its tag may select a class there."""
        tags = collect_tags(["--db.extra.class", "myapp.Thing"], _AppConfig, config_flag="")
        assert tags == {"db.extra": ["myapp.Thing"]}

    def test_a_tag_any_way_reads_as_a_class_is_collected(self) -> None:
        """A union's variants may type the path apart; one reading the tag as a class is enough.

        Folded into one type, ``_Inner | None`` and ``int`` disagree and read as ``str``, which
        would have dropped a subclass's flags on every adapter.
        """
        target = make_target("x", _ForkA | _ForkB, default=None)
        tags = collect_tags(["--x.f.class", "myapp.Thing"], target, config_flag="")
        assert tags == {"x.f": ["myapp.Thing"]}

    def test_the_cli_prefix_is_stripped_first(self) -> None:
        """Under a prefix the path resolves as it does bare: the prefix is no field of the target."""
        target = make_target("u", int | dict[str, str], default=0)
        argv = ["--app.u.class", "myapp.Thing", "--host.class", "myapp.X"]
        assert collect_tags(argv, target, config_flag="", cli_prefix="app") == {}
        argv = ["--app.db.class", "myapp.ServerDB", "--host.class", "myapp.X"]
        assert collect_tags(argv, _AppConfig, config_flag="", cli_prefix="app") == {"db": ["myapp.ServerDB"]}


class TestImportTaggedClasses:
    """The import is a visibility hint: it never raises, whatever the path names."""

    def test_imports_named_class(self) -> None:
        """The module holding the named class is in sys.modules afterwards."""
        import sys  # noqa: PLC0415

        sys.modules.pop("wave", None)  # a stdlib module nothing else here imports
        import_tagged_classes(["--db.class", "wave.Wave_read"], _AppConfig, config_flag="")
        assert "wave" in sys.modules

    @pytest.mark.parametrize(
        "path",
        ["no.such.module.Cls", "not-a-dotted-path", "", "builtins.NoSuchAttribute"],
    )
    def test_bad_path_is_swallowed(self, path: str) -> None:
        """An unimportable, malformed or empty path is not an error here."""
        import_tagged_classes(["--db.class", path], _AppConfig, config_flag="")

    def test_no_tags_is_a_no_op(self) -> None:
        """Argv naming no class imports nothing."""
        import_tagged_classes(["--host", "localhost"], _AppConfig, config_flag="config")


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
class TestATagReaderLetsAnExhaustedStackThrough:
    """A ``RecursionError`` or a ``MemoryError`` passes through a tag reader, as it does out of the import.

    Swallowed, it read as a path naming no class or a file that does not load, which hid
    the unbounded recursion of a tag naming the base itself in every run but a covered one
    (BUG-358).
    """

    def test_class_named(self, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]) -> None:
        """The reader registration asks which class a tag names."""
        monkeypatch.setattr(_tags, "_import_dotted", raiser(error))
        with pytest.raises(error):
            class_named("wave.Wave_read")

    def test_import_tagged_classes(self, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]) -> None:
        """The import of every class the configuration names."""
        monkeypatch.setattr(_tags, "_import_dotted", raiser(error))
        with pytest.raises(error):
            import_tagged_classes(["--db.class", "wave.Wave_read"], _AppConfig, config_flag="")

    @pytest.mark.parametrize("argv", [["--config", "a.toml"], ["--config=a.toml"]])
    def test_partial_config_from_argv(
        self,
        monkeypatch: pytest.MonkeyPatch,
        error: type[BaseException],
        argv: list[str],
    ) -> None:
        """The read of the ``--config`` files argv names, in either spelling of the flag."""
        monkeypatch.setattr(_tags, "_load_file", raiser(error))
        with pytest.raises(error):
            _partial_config_from_argv(argv, "config")
