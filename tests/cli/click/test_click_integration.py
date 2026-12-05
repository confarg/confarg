# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for confarg.click — Click adapter."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple

import click
import pytest
from click.testing import CliRunner

import confarg
import confarg.cli.click as confargclick
from confarg.cli import FieldMeta, FlagSpec
from confarg.cli._build import build_static_flags
from confarg.cli.click._completion import setup_completion
from confarg.cli.click._register import load_flags_into_command, populate_command

if TYPE_CHECKING:
    from pathlib import Path

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@dataclass
class Simple:
    """Simple flat dataclass for testing basic flag registration."""

    host: str = "localhost"
    port: int = 8080


@dataclass
class Nested:
    """Dataclass with a nested struct field."""

    db: Simple = dataclasses.field(default_factory=Simple)
    debug: bool = False


@dataclass
class WithMeta:
    """Dataclass with FieldMeta annotations."""

    port: Annotated[int, FieldMeta(help="TCP port.", metavar="PORT")] = 8080


@dataclass
class _HostAndAny:
    """A scalar beside an ``Any`` a config file may name a class under."""

    host: str = "x"
    sub: Any = None


def _make_command() -> click.Command:
    @click.command()
    def cli(**kwargs: Any) -> None:
        pass

    return cli


# ---------------------------------------------------------------------------
# load_flags_into_command
# ---------------------------------------------------------------------------


class TestLoadFlagsIntoCommand:
    """Unit tests for load_flags_into_command."""

    def test_basic_flags_registered(self) -> None:
        """Flags from build_static_flags are added to command.params."""
        cmd = _make_command()
        flags = build_static_flags(Simple, config_flag="")
        load_flags_into_command(flags, cmd)
        names = {p.name for p in cmd.params}
        assert "host" in names
        assert "port" in names

    def test_duplicate_skipped(self) -> None:
        """Loading the same spec list twice does not create duplicate params."""
        cmd = _make_command()
        flags = build_static_flags(Simple, config_flag="")
        load_flags_into_command(flags, cmd)
        before = len(cmd.params)
        load_flags_into_command(flags, cmd)
        assert len(cmd.params) == before

    def test_nargs_scalar(self) -> None:
        """nargs=None maps to nargs=1 in Click."""
        cmd = _make_command()
        flags = [FlagSpec(name="host")]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "host")
        assert opt.nargs == 1

    def test_nargs_star_becomes_multiple(self) -> None:
        """nargs='*' maps to multiple=True because Click does not support nargs=-1 for options."""
        cmd = _make_command()
        flags = [FlagSpec(name="tags", nargs="*")]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "tags")
        assert opt.nargs == 1
        assert opt.multiple is True

    def test_nargs_int(self) -> None:
        """An integer nargs is passed through unchanged."""
        cmd = _make_command()
        flags = [FlagSpec(name="pair", nargs=2)]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "pair")
        assert opt.nargs == 2

    def test_choices(self) -> None:
        """FlagSpec.choices maps to click.Choice."""
        cmd = _make_command()
        flags = [FlagSpec(name="level", choices=["low", "high"])]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "level")
        assert isinstance(opt.type, click.Choice)
        assert list(opt.type.choices) == ["low", "high"]

    def test_choices_still_reject_a_plain_out_of_domain_value(self) -> None:
        """Widening Choice for ``${...}`` must not disable the check for ordinary values."""
        cmd = _make_command()
        load_flags_into_command([FlagSpec(name="level", choices=["low", "high"])], cmd)
        opt = next(p for p in cmd.params if p.name == "level")
        with pytest.raises(click.BadParameter):
            opt.type.convert("nope", opt, None)

    def test_choices_admit_an_unresolved_expression(self) -> None:
        """A ``${...}`` token converts to itself; its domain is checked in build()."""
        cmd = _make_command()
        load_flags_into_command([FlagSpec(name="level", choices=["low", "high"])], cmd)
        opt = next(p for p in cmd.params if p.name == "level")
        assert opt.type.convert("${other}", opt, None) == "${other}"

    def test_choices_still_render_natively_in_help(self) -> None:
        """The Choice subclass keeps click's own ``[low|high]`` rendering."""
        cmd = _make_command()
        load_flags_into_command([FlagSpec(name="level", choices=["low", "high"])], cmd)
        assert "[low|high]" in CliRunner().invoke(cmd, ["--help"]).output

    def test_help_and_metavar(self) -> None:
        """FlagSpec.help and metavar are forwarded to the Click option."""
        cmd = _make_command()
        flags = [FlagSpec(name="port", help="TCP port.", metavar="PORT")]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "port")
        assert isinstance(opt, click.Option)
        assert opt.help == "TCP port."
        assert opt.metavar == "PORT"

    def test_default_is_none_for_scalars(self) -> None:
        """Scalar options default to None (detection relies on get_parameter_source, not the value)."""
        cmd = _make_command()
        flags = [FlagSpec(name="host")]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "host")
        assert opt.default is None

    def test_default_is_empty_tuple_for_multiple(self) -> None:
        """multiple=True options default to () (required by Click; not used for detection)."""
        cmd = _make_command()
        flags = [FlagSpec(name="tags", nargs="*")]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "tags")
        assert opt.default == ()

    def test_completer_registered(self) -> None:
        """FlagSpec.completer is wired up as Click's shell_complete callback."""
        completer_called_with: list[str] = []

        def my_completer(prefix: str) -> list[str]:
            completer_called_with.append(prefix)
            return ["foo", "bar"]

        cmd = _make_command()
        flags = [FlagSpec(name="x", completer=my_completer)]
        load_flags_into_command(flags, cmd)
        opt = next(p for p in cmd.params if p.name == "x")
        ctx = click.Context(cmd)
        result = opt.shell_complete(ctx, "f")
        assert completer_called_with == ["f"]
        assert [item.value for item in result] == ["foo", "bar"]

    def test_group_field_silently_dropped(self) -> None:
        """FlagSpec.group has no equivalent in Click and is silently ignored."""
        cmd = _make_command()
        flags = [FlagSpec(name="host", group="Database")]
        load_flags_into_command(flags, cmd)
        assert any(p.name == "host" for p in cmd.params)

    def test_dotted_name_accepted(self) -> None:
        """Dotted flag names like 'db.host' are accepted by the Click adapter."""
        cmd = _make_command()
        flags = [FlagSpec(name="db.host")]
        load_flags_into_command(flags, cmd)
        assert any(p.name == "db.host" for p in cmd.params)


# ---------------------------------------------------------------------------
# populate_command
# ---------------------------------------------------------------------------


class TestPopulateCommand:
    """Unit tests for populate_command."""

    def test_simple_fields(self) -> None:
        """Flat dataclass fields plus config flag are registered."""
        cmd = _make_command()
        populate_command(Simple, cmd)
        names = {p.name for p in cmd.params}
        assert {"host", "port", "config"} <= names

    def test_config_flag_suppressed(self) -> None:
        """Passing config_flag='' omits the --config option."""
        cmd = _make_command()
        populate_command(Simple, cmd, config_flag="")
        names = {p.name for p in cmd.params}
        assert "config" not in names

    def test_nested_fields(self) -> None:
        """Nested struct fields use dotted names."""
        cmd = _make_command()
        populate_command(Nested, cmd, config_flag="")
        names = {p.name for p in cmd.params}
        assert "db.host" in names
        assert "db.port" in names
        assert "debug" in names

    def test_registers_nothing_from_a_file_the_host_binds_as_its_positional(self, tmp_path: Path) -> None:
        """Click binds ``--config`` one path, so registration opens only that one, as the merge mounts it (BUG-332).

        The second path is the host's positional: a class it names below an ``Any`` is never
        imported, and registers no flag.
        """
        a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
        a.write_text("host: from-a\n")
        b.write_text(f"sub: {{class: {__name__}.Simple, port: 3}}\n")
        cmd = _make_command()
        populate_command(_HostAndAny, cmd, argv=["--config", str(a), str(b)])
        names = {p.name for p in cmd.params}
        assert "sub.port" not in names

    def test_strict_callback_not_called_with_confarg_kwargs(self) -> None:
        """Callback with a strict signature works after populate_command."""
        received: list[str] = []

        @click.command()
        @click.argument("cli_param")
        def cmd(cli_param: str) -> None:
            received.append(cli_param)

        populate_command(Simple, cmd, config_flag="")
        runner = CliRunner()
        runner.invoke(cmd, ["hello"], catch_exceptions=False)
        assert received == ["hello"]

    def test_help_visible_in_cli(self) -> None:
        """FieldMeta.help and metavar appear in the generated --help output."""
        cmd = _make_command()
        populate_command(WithMeta, cmd, config_flag="")
        runner = CliRunner()
        result = runner.invoke(cmd, ["--help"])
        assert "TCP port." in result.output
        assert "PORT" in result.output


# ---------------------------------------------------------------------------
# Index spellings are accepted but hidden from --help
# ---------------------------------------------------------------------------


class _HelpPoint(NamedTuple):
    """Namedtuple whose index spellings stay out of --help (BUG-80)."""

    x: int = 0
    y: int = 0


@dataclass
class _WithHelpPoint:
    pt: _HelpPoint = dataclasses.field(default_factory=_HelpPoint)


@dataclass
class _WithHelpPatches:
    pair: tuple[str, str] = ("left", "right")
    items: list[int] = dataclasses.field(default_factory=lambda: [1, 2, 3])
    tags: dict[str, int] = dataclasses.field(default_factory=dict)


# Every kind of collection-patch flag argv registers: a fixed tuple's and a list's element,
# a delete, an append, a dict key and a cast (Q-2).
_PATCH_ARGV = ["--pair.0", "a", "--items.0", "5", "--items.1-", "--items+", "4", "--tags.k", "3", "--items.json", "[1]"]
_PATCH_FLAGS = ["--pair.0", "--items.0", "--items.1-", "--items+", "--tags.k", "--items.json"]


class TestHelpHidesIndexSpellings:
    """Index spellings patch a position; --help advertises the name spellings (BUG-80)."""

    def test_namedtuple_index_flags_hidden(self) -> None:
        """A namedtuple's per-index flags are accepted but absent from --help."""
        cmd = _make_command()
        populate_command(_WithHelpPoint, cmd, config_flag="")
        names = {opt for p in cmd.params for opt in p.opts}
        assert "--pt.x" in names
        assert "--pt.0" in names
        assert "--pt.-1" in names
        result = CliRunner().invoke(cmd, ["--help"])
        assert "--pt.x" in result.output
        assert "--pt.0" not in result.output
        assert "--pt.-1" not in result.output

    def test_patch_flags_hidden_when_typed(self) -> None:
        """Every collection-patch flag argv registers is accepted but kept out of --help (Q-2)."""
        cmd = _make_command()
        populate_command(_WithHelpPatches, cmd, config_flag="", argv=_PATCH_ARGV)
        names = {opt for p in cmd.params for opt in p.opts}
        output = CliRunner().invoke(cmd, ["--help"]).output
        assert "--items" in output
        assert [f for f in _PATCH_FLAGS if f not in names or f in output] == []


# ---------------------------------------------------------------------------
# Bool convention
# ---------------------------------------------------------------------------


class TestBoolConvention:
    """Verify the explicit --flag true/false convention for bool fields in Click."""

    def test_bool_requires_value(self) -> None:
        """--debug without a value fails — the convention requires --debug true/false."""
        cmd = _make_command()
        populate_command(Nested, cmd, config_flag="")
        real_cmd = click.Command(name="cli", callback=(lambda **kwargs: None), params=cmd.params)
        result = CliRunner().invoke(real_cmd, ["--debug"])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# setup_completion
# ---------------------------------------------------------------------------


@dataclass
class _Patched:
    """A list field whose element patch (``--items.0 5``) is a flag only the typed argv produces."""

    items: list[int] = dataclasses.field(default_factory=list)


class TestSetupCompletion:
    """Tests for click's setup_completion wrapper."""

    def test_noop_outside_completion(self) -> None:
        """setup_completion is a no-op when _PROGNAME_COMPLETE is not set."""
        cmd = _make_command()
        before = len(cmd.params)
        setup_completion(cmd, Simple)
        assert len(cmd.params) == before

    def test_completion_mode_extends_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When _PROGNAME_COMPLETE is set, the dynamic flags the typed words call for are added."""
        monkeypatch.setenv("_CLI_COMPLETE", "bash_complete")
        monkeypatch.setenv("COMP_WORDS", "cli --items.0 5 ")
        monkeypatch.setenv("COMP_CWORD", "3")

        cmd = click.Command(name="cli", callback=lambda: None, params=[])
        populate_command(_Patched, cmd, config_flag="")
        assert "items.0" not in [p.name for p in cmd.params]
        setup_completion(cmd, _Patched)
        assert "items.0" in [p.name for p in cmd.params]

    def test_completion_exception_is_swallowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Errors during completion extension must not propagate to the user."""
        monkeypatch.setenv("_CLI_COMPLETE", "bash_complete")
        monkeypatch.setenv("COMP_WORDS", "cli ")
        monkeypatch.setenv("COMP_CWORD", "bad_int")  # will cause int() to fail

        cmd = click.Command(name="cli", callback=lambda: None, params=[])
        setup_completion(cmd, Simple)  # must not raise


# ---------------------------------------------------------------------------
# Public API surface
# ---------------------------------------------------------------------------


def test_public_api() -> None:
    """confarg.click exports exactly the five documented public functions."""
    assert set(confargclick.__all__) == {
        "from_context",
        "load_flags_into_command",
        "merge_context",
        "populate_command",
        "setup_completion",
    }
    for name in confargclick.__all__:
        assert hasattr(confargclick, name)


# ---------------------------------------------------------------------------
# cli_prefix (click-specific: recovery off the options, which travel with params)
# ---------------------------------------------------------------------------


class TestCliPrefixClick:
    """The prefix registered by populate_command reaches from_context on its own."""

    @staticmethod
    def _run(argv: list[str], *, cli_prefix: str | None = None) -> Any:
        holder: list[Any] = []
        base = click.command()(lambda **kwargs: None)
        populate_command(Simple, base, cli_prefix="app", config_flag="", argv=argv)

        @click.command()
        def _inner(**kwargs: Any) -> None:
            ctx = click.get_current_context()
            kw = {} if cli_prefix is None else {"cli_prefix": cli_prefix}
            holder.append(confargclick.from_context(Simple, ctx, argv=argv, env={}, config_flag="", **kw))

        # Params are transplanted onto a different Command, as click apps routinely do.
        cmd = click.Command(name="cli", callback=_inner.callback, params=base.params)
        CliRunner().invoke(cmd, argv, catch_exceptions=False)
        return holder[0]

    def test_prefix_recovered_from_options(self) -> None:
        """from_context needs no cli_prefix, even after params moved to another Command."""
        assert self._run(["--app.host", "h"]).host == "h"

    def test_matching_prefix_accepted(self) -> None:
        """Repeating the registered prefix is allowed."""
        assert self._run(["--app.host", "h"], cli_prefix="app").host == "h"

    def test_mismatched_prefix_raises(self) -> None:
        """A prefix disagreeing with the registered one fails loudly, not silently."""
        with pytest.raises(confarg.exceptions.ConfargError, match="cli_prefix mismatch"):
            self._run(["--app.host", "h"], cli_prefix="cfg")


class TestArgvIsTheParsedArgvClick:
    """The CLI channel is read off argv, so a context argv does not spell is refused."""

    def test_context_argv_does_not_spell_raises(self) -> None:
        """CliRunner's args are not sys.argv: a merge left to default names the flag it would lose."""
        errors: list[Exception] = []

        @click.command()
        def cmd(**kwargs: Any) -> None:
            try:
                confargclick.from_context(Simple, click.get_current_context(), argv=[], env={}, config_flag="")
            except confarg.exceptions.ConfargError as exc:
                errors.append(exc)

        populate_command(Simple, cmd, config_flag="", argv=["--host", "h"])
        CliRunner().invoke(cmd, ["--host", "h"], catch_exceptions=False)
        assert len(errors) == 1
        assert "holds '--host', which argv does not spell" in str(errors[0])
