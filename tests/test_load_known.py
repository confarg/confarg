# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""What ``load_known()`` and ``merge_known()`` promise beyond reading argv as ``load()`` does.

That they read confarg's flags as ``load()`` does is the contract suite's, through its
``known`` loader; here is what is theirs alone: the tokens handed back, the required prefix
and the bare ``--`` (docs-dev/architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host).
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import pytest

import confarg
from confarg._api import _merge_known
from confarg._defaults import _resolve_options
from confarg._files import Reads
from confarg.exceptions import ConfargError, InvalidConfigFileError, TypeCoercionError, UnknownArgumentError


@dataclass
class _Db:
    host: str = "localhost"
    port: int = 5432


@dataclass
class _Cfg:
    db: _Db = field(default_factory=_Db)
    tags: list[str] = field(default_factory=list)
    pair: tuple[int, int] = (0, 0)
    verbose: bool = False


@dataclass
class _Named:
    name: str = ""


@dataclass
class _Either:
    u: str | list[str] = ""


def _known(argv: list[str], **opts: Any) -> tuple[_Cfg, list[str]]:
    return confarg.load_known(_Cfg, argv=argv, cli_prefix="cfg", env={}, **opts)


class TestHandedBack:
    """Every token confarg does not read is handed back, as typed and in argv order."""

    def test_the_hosts_tokens_come_back_in_order(self) -> None:
        """A positional, an option with its value and a short option, wherever they stand."""
        cfg, rest = _known(["build", "--cfg.db.port", "6000", "--out", "x.txt", "-v", "a.txt"])
        assert cfg.db.port == 6000
        assert rest == ["build", "--out", "x.txt", "-v", "a.txt"]

    def test_an_equals_token_comes_back_as_typed(self) -> None:
        """A host option's ``--name=value`` is one token, never split: its value may look like a confarg flag."""
        cfg, rest = _known(["--name=--cfg.verbose", "--cfg.db.port=7"])
        assert (cfg.db.port, cfg.verbose) == (7, False)
        assert rest == ["--name=--cfg.verbose"]

    def test_a_confarg_flag_after_a_host_option_is_confargs(self) -> None:
        """``--name --cfg.verbose true``: the flag is confarg's, and the host meets ``--name`` with no value."""
        cfg, rest = _known(["--name", "--cfg.verbose", "true"])
        assert cfg.verbose is True
        assert rest == ["--name"]

    def test_a_flag_outside_the_prefix_comes_back(self) -> None:
        """``--cfgx`` is no flag of the namespace: the application's parser judges it."""
        _, rest = _known(["--cfgx", "5", "--verbose"])
        assert rest == ["--cfgx", "5", "--verbose"]

    def test_a_token_past_a_fixed_length_flag_comes_back(self) -> None:
        """``load()`` refuses it as a stray; beside a host, it is the host's positional."""
        cfg, rest = _known(["--cfg.pair", "1", "2", "3"])
        assert cfg.pair == (1, 2)
        assert rest == ["3"]

    def test_a_list_run_takes_every_token_up_to_the_next_flag(self) -> None:
        """Vanilla's grammar: a positional after a list flag is the list's."""
        cfg, rest = _known(["--cfg.tags", "a", "b", "a.txt"])
        assert cfg.tags == ["a", "b", "a.txt"]
        assert rest == []

    @pytest.mark.parametrize("spelling", [["--cfg.tags", "x"], ["--cfg.tags=x"], ["--cfg.tags+", "x"]])
    def test_a_short_option_ends_a_list_run(self, spelling: list[str]) -> None:
        """A ``-`` then a letter is the application's short option, never a list item (BUG-368)."""
        cfg, rest = _known(["build", *spelling, "-v", "y"])
        assert cfg.tags == ["x"]
        assert rest == ["build", "-v", "y"]

    def test_a_short_option_first_leaves_a_bare_occurrence(self) -> None:
        """``--cfg.tags -O2`` clears the list, as argparse's ``nargs="*"`` does, and ``-O2`` comes back (BUG-368)."""
        cfg, rest = _known(["--cfg.tags", "-O2"])
        assert cfg.tags == []
        assert rest == ["-O2"]

    @pytest.mark.parametrize("item", ["-1", "-.5", "-1e3", "-inf", "-Infinity", "-nan", "-", "-_x"])
    def test_a_dash_led_token_of_no_letter_stays_in_the_run(self, item: str) -> None:
        """A negative number, a lone ``-`` or ``-_x`` is no short option: the run takes it, as on ``load()``."""
        cfg, rest = _known(["--cfg.tags", "a", item])
        assert cfg.tags == ["a", item]
        assert rest == []

    def test_the_equals_form_carries_a_dash_led_item(self) -> None:
        """``=`` is the escape, as for any dashed value: ``-O2`` is the flag's by construction."""
        cfg, rest = _known(["--cfg.tags=-O2", "--cfg.tags+=-Wall", "-v"])
        assert cfg.tags == ["-O2", "-Wall"]
        assert rest == ["-v"]

    def test_a_union_with_a_sequence_variant_reads_a_run(self) -> None:
        """``str | list[str]`` reads a run, as on ``load()``: a short option first leaves it bare (BUG-368)."""
        cfg, rest = confarg.load_known(_Either, argv=["--cfg.u", "-v"], cli_prefix="cfg", env={})
        assert (cfg.u, rest) == ([], ["-v"])
        cfg, rest = confarg.load_known(_Either, argv=["--cfg.u", "a", "-v"], cli_prefix="cfg", env={})
        assert (cfg.u, rest) == ("a", ["-v"])

    def test_a_one_value_flag_still_takes_a_short_option_shaped_value(self) -> None:
        """Only a run ends at it: a flag that needs one value takes the token, as on ``load()`` (BUG-368)."""
        cfg, rest = confarg.load_known(_Named, argv=["--cfg.name", "-v", "build"], cli_prefix="cfg", env={})
        assert cfg.name == "-v"
        assert rest == ["build"]

    def test_nothing_comes_back_from_an_argv_of_confargs_alone(self) -> None:
        """An argv holding confarg's flags alone leaves the application nothing."""
        _, rest = _known(["--cfg.tags", "a", "--cfg.verbose", "true"])
        assert rest == []


class TestSeparator:
    """A bare ``--`` ends the reading; it and what follows it are handed back."""

    def test_the_separator_and_its_tail_come_back_last(self) -> None:
        """After the host's tokens met before it, so the host still honours it."""
        cfg, rest = _known(["run", "--cfg.tags", "a", "--", "--cfg.db.port", "2", "-v"])
        assert cfg.tags == ["a"]
        assert cfg.db.port == 5432
        assert rest == ["run", "--", "--cfg.db.port", "2", "-v"]

    def test_it_ends_a_list_run(self) -> None:
        """The remedy for a positional a list flag would otherwise take."""
        cfg, rest = _known(["--cfg.tags", "a", "b", "--", "a.txt"])
        assert cfg.tags == ["a", "b"]
        assert rest == ["--", "a.txt"]

    def test_an_equals_value_is_no_separator(self) -> None:
        """``--cfg.tags=--`` is one token, and the ``--`` in it the flag's value."""
        cfg, rest = _known(["--cfg.tags=--", "x"])
        assert cfg.tags == ["--", "x"]
        assert rest == []


class TestPrefix:
    """The prefix is required: nothing registers the flags, so nothing would catch a field reading a host's flag."""

    def test_an_empty_prefix_is_refused(self) -> None:
        """``""`` would read every flag naming a field, the application's own included."""
        with pytest.raises(ValueError, match=re.escape("load_known() needs a non-empty cli_prefix")):
            confarg.load_known(_Cfg, argv=[], cli_prefix="")
        with pytest.raises(ValueError, match=re.escape("merge_known() needs a non-empty cli_prefix")):
            confarg.merge_known(_Cfg, argv=[], cli_prefix="")

    def test_a_malformed_prefix_is_refused_before_any_flag_is_handed_back(self) -> None:
        """Under ``cfg.`` no flag of the user's is confarg's: each would come back, its override lost (BUG-368)."""
        with pytest.raises(ValueError, match=re.escape("load_known() got cli_prefix='cfg.'")):
            confarg.load_known(_Cfg, argv=["--cfg.db.port", "2"], cli_prefix="cfg.", env={})
        with pytest.raises(ValueError, match=re.escape("merge_known() got cli_prefix='--cfg'")):
            confarg.merge_known(_Cfg, argv=["--cfg.db.port", "2"], cli_prefix="--cfg", env={})

    def test_a_missing_prefix_is_refused(self) -> None:
        """The keyword is required: Python refuses the call."""
        with pytest.raises(TypeError, match="cli_prefix"):
            confarg.load_known(_Cfg, argv=[])  # ty: ignore[no-matching-overload]  # the refusal under test

    @pytest.mark.parametrize(("token", "verb"), [("--cfg+", "appends onto"), ("--cfg-", "deletes from")])
    def test_a_merge_suffix_on_the_bare_prefix_is_refused_as_by_load(self, token: str, verb: str) -> None:
        """It names the root, which the application's parser could only call unknown."""
        with pytest.raises(UnknownArgumentError, match=f"nothing {verb} it"):
            _known([token, "a"])

    def test_a_typo_under_the_prefix_is_confargs_to_refuse(self) -> None:
        """The namespace is confarg's alone, so a field it does not name is refused, not handed back."""
        with pytest.raises(UnknownArgumentError, match=re.escape("'db.prot' not found")):
            _known(["--cfg.db.prot", "1", "build"])

    def test_a_union_root_loads_as_on_load(self) -> None:
        """A union is no ``type[T]``: the second overload types it, as ``load()``'s does."""
        value, rest = confarg.load_known(int | str, argv=["--n", "x", "build"], cli_prefix="n", env={})
        assert (value, rest) == ("x", ["build"])

    def test_a_root_set_whole_reads_the_bare_prefix(self) -> None:
        """A root that is no struct is set by the bare ``--<prefix>``, as on ``load()``."""
        value, rest = confarg.load_known(int, argv=["--n", "5", "build"], cli_prefix="n", env={})
        assert (value, rest) == (5, ["build"])


class TestSources:
    """The other sources are read as ``load()`` reads them."""

    def test_files_and_the_environment_lie_below_argv(self, tmp_path) -> None:
        """File, then environment, then argv, as ``load()`` merges them."""
        path = tmp_path / "c.yaml"
        path.write_text("db: {host: file, port: 1}\ntags: [f]\n", encoding="utf-8")
        cfg, rest = confarg.load_known(
            _Cfg,
            argv=["--cfg.db.port", "3", "build"],
            cli_prefix="cfg",
            files=[path],
            env={"APP_DB__PORT": "2", "APP_VERBOSE": "true"},
            env_prefix="APP_",
        )
        assert (cfg.db.host, cfg.db.port, cfg.tags, cfg.verbose) == ("file", 3, ["f"], True)
        assert rest == ["build"]

    def test_the_config_flag_lives_under_the_prefix(self, tmp_path) -> None:
        """``--cfg.config`` mounts a file; the application's own ``--config`` comes back."""
        path = tmp_path / "c.yaml"
        path.write_text("db: {port: 9}\n", encoding="utf-8")
        cfg, rest = _known(["build", "--cfg.config", str(path), "--config", "app.ini"])
        assert cfg.db.port == 9
        assert rest == ["build", "--config", "app.ini"]

    def test_a_config_run_takes_the_positionals_after_it(self, tmp_path) -> None:
        """A run of paths, as on ``load()``: write it after the positionals, or end it with ``--``."""
        path = tmp_path / "c.yaml"
        path.write_text("db: {port: 9}\n", encoding="utf-8")
        with pytest.raises(InvalidConfigFileError, match="build"):
            _known(["--cfg.config", str(path), "build"])
        cfg, rest = _known(["--cfg.config", str(path), "--", "build"])
        assert (cfg.db.port, rest) == (9, ["--", "build"])

    def test_a_short_option_ends_a_config_run(self, tmp_path) -> None:
        """``--cfg.config prod.yaml -v`` loads one file, and ``-v`` is the application's (BUG-368)."""
        path = tmp_path / "c.yaml"
        path.write_text("db: {port: 9}\n", encoding="utf-8")
        cfg, rest = _known(["build", "--cfg.config", str(path), "-v"])
        assert (cfg.db.port, rest) == (9, ["build", "-v"])

    def test_a_config_flag_before_a_short_option_has_no_path(self) -> None:
        """``--cfg.config -v`` names no file: refused as the bare flag is (BUG-368)."""
        with pytest.raises(ConfargError, match=re.escape("Missing file path after --cfg.config")):
            _known(["--cfg.config", "-v"])

    def test_argv_defaults_to_sys_argv(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """As on ``load()``, read at call time."""
        monkeypatch.setattr(sys, "argv", ["prog", "--cfg.db.port", "4", "build"])
        cfg, rest = confarg.load_known(_Cfg, cli_prefix="cfg", env={})
        assert (cfg.db.port, rest) == (4, ["build"])

    def test_a_refused_value_raises_as_load_raises_it(self) -> None:
        """A value under the prefix the field cannot take is refused at build, naming the field."""
        with pytest.raises(TypeCoercionError, match=re.escape("'db.port'")):
            _known(["--cfg.db.port", "x", "build"])


class TestMergeKnown:
    """``merge_known()`` is ``load_known()`` without the build."""

    def test_it_returns_the_dict_merge_returns(self) -> None:
        """The merged dict is ``merge()``'s for the flags it read."""
        merged, rest = confarg.merge_known(_Cfg, argv=["x", "--cfg.db.port", "1"], cli_prefix="cfg", env={})
        assert merged == confarg.merge(_Cfg, argv=["--cfg.db.port", "1"], cli_prefix="cfg", env={})
        assert rest == ["x"]


def test_the_application_parses_what_is_handed_back() -> None:
    """The use the entry is for: a background configuration read ahead of the application's own parser."""
    parser = argparse.ArgumentParser()
    parser.add_argument("command")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("files", nargs="*")
    cfg, rest = _known(["--cfg.db.host", "db.local", "build", "-v", "--cfg.verbose", "true", "--", "-x.txt"])
    args = parser.parse_args(rest)
    assert (cfg.db.host, cfg.verbose) == ("db.local", True)
    assert (args.command, args.verbose, args.files) == ("build", True, ["-x.txt"])


def test_what_comes_back_is_one_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pipeline that read argv twice, or never, would hand back a list no reading made: it raises instead."""
    import confarg._api as api  # noqa: PLC0415  # the seam under test

    def twice(target: Any, parse_cli: Any, configs: Any, options: Any, *, reads: Any) -> dict[str, Any]:
        parse_cli({})
        return parse_cli({})

    monkeypatch.setattr(api, "_merge_sources", twice)
    options = _resolve_options("load_known", {"argv": ["x"], "env": {}, "cli_prefix": "cfg"})
    with pytest.raises(RuntimeError, match="read 2 times"):
        _merge_known(_Cfg, options, Reads())
    monkeypatch.setattr(api, "_merge_sources", lambda *_a, **_k: {})
    with pytest.raises(RuntimeError, match="read 0 times"):
        _merge_known(_Cfg, options, Reads())
