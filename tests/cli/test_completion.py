# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Shell completion through each framework's own protocol: the line being completed is what registration reads.

Each test sets the environment a shell's completion script sets, runs the framework's completion
entry, and reads the words it offers, as the shell would. The argparse case runs argcomplete; the
click and typer cases run the command's ``main``.
"""

from __future__ import annotations

import io
import re
import sys
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import argcomplete
import click
import pytest
import typer
from typer.main import get_command

from confarg.cli import _build, _sources
from confarg.cli._spec import FlagSpec
from confarg.cli.argparse import make_parser
from confarg.cli.argparse._completion import completion_line
from confarg.cli.click import load_flags_into_command as load_flags_into_click_command
from confarg.cli.click import populate_command as populate_click_command
from confarg.cli.typer import load_flags_into_command as load_flags_into_typer_command
from confarg.cli.typer import populate_command as populate_typer_command
from confarg.exceptions import ConfargWarning

if TYPE_CHECKING:
    from pathlib import Path

#: The program name the shell completes; the click command and the typer function are named otherwise.
_PROG = "myapp"


@dataclass
class _Base:
    """A base its subclasses type apart."""


@dataclass
class _S1(_Base):
    """A subclass the line may name."""

    one: int = 1


@dataclass
class _S2(_Base):
    """Its sibling, whose field is offered only unnamed."""

    two: int = 2


@dataclass
class _Plugin(_Base):
    """A plugin's class, imported by the tag naming it."""

    three: int = 3


@dataclass
class _Cfg:
    """A node its class key names."""

    item: _Base = field(default_factory=_Base)


def _scale(x: int, factor: float = 2.0) -> float:
    """A function a callable field binds."""
    return x * factor


@dataclass
class _WithFn:
    """A callable field a bind spec fills."""

    fn: Callable[..., float] = _scale


_MOD = __name__


@pytest.fixture(autouse=True)
def _run_as_a_shell_does(monkeypatch: pytest.MonkeyPatch) -> None:
    """A shell runs the program with no argument while completing: the line travels in the environment."""
    monkeypatch.setattr(sys, "argv", [_PROG])


class _Done(Exception):
    """Raised in place of argcomplete's exit."""


def _argparse_offered(monkeypatch: pytest.MonkeyPatch, target: Any, line: str, **opts: Any) -> set[str]:
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    parser = make_parser(target, prog=_PROG, **opts)
    out = io.StringIO()

    def leave(_code: int = 0) -> None:
        raise _Done

    finder = argcomplete.CompletionFinder()
    # Its debug stream is file descriptor 9, which pytest's capture does not hold: the documented hook replaces it.
    quiet = io.StringIO()

    def quieted() -> None:
        monkeypatch.setattr(argcomplete.io, "debug_stream", quiet)

    monkeypatch.setattr(finder, "_init_debug_stream", quieted)
    with pytest.raises(_Done):
        finder(parser, output_stream=out, exit_method=leave)
    return {word.strip() for word in out.getvalue().split("\013")}


def _clicklike_offered(  # noqa: PLR0913, PLR0917  # two fixtures, the command, the shell's protocol
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: Any,
    line: str,
    shell: str,
    instruction: str,
) -> set[str]:
    words = line.split(" ")
    monkeypatch.setenv(f"_{_PROG.upper()}_COMPLETE", instruction)
    if instruction.startswith("complete_") and shell != "bash":
        # typer's own zsh, fish and PowerShell scripts hand over the whole line, PowerShell its last word apart.
        monkeypatch.setenv("_TYPER_COMPLETE_ARGS", line)
        monkeypatch.setenv("_TYPER_COMPLETE_FISH_ACTION", "get-args")
        monkeypatch.setenv("_TYPER_COMPLETE_WORD_TO_COMPLETE", words[-1])
    elif shell == "fish":
        # click's fish script hands over the words before the cursor and the incomplete word itself.
        monkeypatch.setenv("COMP_WORDS", " ".join(words[:-1]))
        monkeypatch.setenv("COMP_CWORD", words[-1])
    else:
        monkeypatch.setenv("COMP_WORDS", line)
        monkeypatch.setenv("COMP_CWORD", str(len(words) - 1))
    capsys.readouterr()
    with pytest.raises(SystemExit):
        command.main(args=[], prog_name=_PROG)
    # A value opens its line (after click's type column), or a quoted zsh item; help text never does.
    return set(re.findall(r'(?:^(?:plain,)?"?|\(\(")(--[\w.\[\]+-]+)', capsys.readouterr().out, re.MULTILINE))


def _click_command(target: Any, **opts: Any) -> Any:
    @click.command()
    def run(**_: Any) -> None:  # named "run", completed as "myapp"
        pass

    populate_click_command(target, run, **opts)
    return run


def _typer_command(target: Any, **opts: Any) -> Any:
    app = typer.Typer()

    @app.command()
    def run(ctx: typer.Context) -> None:
        pass

    command = get_command(app)
    populate_typer_command(target, command, **opts)
    return command


Offered = Callable[..., set[str]]


_SHELLS = [
    "argparse",
    "click-bash",
    "click-zsh",
    "click-fish",
    "typer-bash",
    "typer-zsh",
    "typer-fish",
    "typer-powershell",
]


@pytest.fixture(params=_SHELLS)
def offered(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Offered:
    """Return what the front-end and shell offer for a line ``myapp ...``, its last word being completed."""
    front, _, shell = request.param.partition("-")

    def run(target: Any, line: str, **opts: Any) -> set[str]:
        if front == "argparse":
            return _argparse_offered(monkeypatch, target, line, **opts)
        command = (_click_command if front == "click" else _typer_command)(target, **opts)
        instruction = f"{shell}_complete" if front == "click" else f"complete_{shell}"
        return _clicklike_offered(monkeypatch, capsys, command, line, shell, instruction)

    return run


class TestTheLineBeingCompletedIsRegistered:
    """Registration reads the words before the cursor as its argv (BUG-359)."""

    def test_a_named_class_offers_its_fields_alone(self, offered: Offered) -> None:
        """The class the line names is the one offered, as on a run (the ticket's case)."""
        got = offered(_Cfg, f"{_PROG} --item.class {_MOD}._Plugin --item.")
        assert "--item.three" in got
        assert not {"--item.one", "--item.two"} & got

    def test_a_named_class_under_a_prefix(self, offered: Offered) -> None:
        """The line's prefix is stripped and put back as on a run."""
        got = offered(_Cfg, f"{_PROG} --cfg.item.class {_MOD}._S1 --cfg.item.", cli_prefix="cfg")
        assert "--cfg.item.one" in got
        assert not {"--cfg.item.two", "--cfg.item.three"} & got

    def test_a_bound_function_offers_its_arguments(self, offered: Offered) -> None:
        """A spec the line binds offers its target's arguments."""
        got = offered(_WithFn, f"{_PROG} --fn.bind {_MOD}._scale --fn.")
        assert {"--fn.args.x", "--fn.args.factor"} <= got

    def test_a_class_files_name_types_an_empty_line(self, offered: Offered, tmp_path: Path) -> None:
        """With nothing typed yet, a class a layer below names narrows the node."""
        named = tmp_path / "named.yaml"
        named.write_text(f"item:\n  class: {_MOD}._Plugin\n", encoding="utf-8")
        got = offered(_Cfg, f"{_PROG} --item.", files=[named])
        assert "--item.three" in got
        assert not {"--item.one", "--item.two"} & got

    def test_a_missing_config_file_degrades_to_the_static_flags(self, offered: Offered) -> None:
        """A path still being typed opens nothing and fails nothing."""
        got = offered(_Cfg, f"{_PROG} --config no-such-file.yaml --item.class {_MOD}._S1 --item.")
        assert "--item.one" in got

    @pytest.mark.parametrize("error", [RuntimeError, TypeError])
    def test_a_registration_that_raises_degrades_to_the_static_flags(
        self,
        offered: Offered,
        monkeypatch: pytest.MonkeyPatch,
        error: type[Exception],
    ) -> None:
        """Completion never fails the shell: a registration raising on the line, even a TypeError, degrades."""
        registered = _sources.registered_flags

        def failing_on_the_line(target: Any, options: Any, *args: Any, **kwargs: Any) -> Any:
            if "--boom" in options.argv:
                msg = "deliberate"
                raise error(msg)
            return registered(target, options, *args, **kwargs)

        monkeypatch.setattr(_sources, "registered_flags", failing_on_the_line)
        assert {"--item.one", "--item.two"} <= offered(_Cfg, f"{_PROG} --boom --item.")

    def test_a_failing_dynamic_scan_warns_nothing_on_the_terminal(
        self,
        offered: Offered,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A dynamic scan failing on the line is logged, not warned mid-line; the line's narrowing stands."""
        scan = _build._collect_patch_argv_specs

        def failing_on_the_line(target: Any, argv: Any, *args: Any) -> Any:
            if "--item.class" in argv:
                msg = "deliberate"
                raise RuntimeError(msg)
            return scan(target, argv, *args)

        monkeypatch.setattr(_build, "_collect_patch_argv_specs", failing_on_the_line)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            got = offered(_Cfg, f"{_PROG} --item.class {_MOD}._S1 --item.")
        assert not [w for w in caught if issubclass(w.category, ConfargWarning)]
        assert "--item.one" in got
        assert "--item.two" not in got

    def test_an_unknown_keyword_is_refused_while_completing(self, offered: Offered) -> None:
        """An unknown keyword is the application's error, refused on every run, completion's included."""
        with pytest.raises(TypeError, match="no_such_option"):
            offered(_Cfg, f"{_PROG} --item.", no_such_option=1)

    def test_a_tag_with_no_value_yet_raises_nothing(self, offered: Offered) -> None:
        """A tag with no value names nothing: the node stays unnamed."""
        assert "--item.one" in offered(_Cfg, f"{_PROG} --item.class --item.")


def test_argparse_reads_the_line_over_an_explicit_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """While completing, the line wins over the ``argv=`` given to ``populate_parser``, as argcomplete reads it."""
    got = _argparse_offered(monkeypatch, _Cfg, f"{_PROG} --item.class {_MOD}._Plugin --item.", argv=[])
    assert "--item.three" in got
    assert not {"--item.one", "--item.two"} & got


def test_argparse_skips_the_interpreter_words_argcomplete_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    """``_ARGCOMPLETE=2`` is ``python <script> ...``: the words start one later, as argcomplete reads them."""
    line = f"python {_PROG}.py --item.class {_MOD}._Plugin --item."
    monkeypatch.setenv("_ARGCOMPLETE", "2")
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    parser = make_parser(_Cfg, prog=_PROG)
    flags = {s for a in parser._actions for s in a.option_strings}
    assert "--item.three" in flags
    assert "--item.one" not in flags


def test_argparse_hands_the_option_of_a_partial_value_to_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``--flag=PARTIAL`` word being completed hands its option over, as argcomplete gives it to the parser."""
    line = f"{_PROG} --item.class={_MOD}._Plu"
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    assert completion_line("-") == ["--item.class"]


def test_argparse_reads_an_unreadable_line_as_an_empty_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``COMP_POINT`` that is no offset leaves the line empty: registration reads the layers below alone."""
    monkeypatch.setenv("_ARGCOMPLETE", "1")
    monkeypatch.setenv("COMP_LINE", f"{_PROG} --item.")
    monkeypatch.setenv("COMP_POINT", "not-an-offset")
    assert completion_line("-") == []


def test_outside_completion_the_line_in_the_environment_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside a completion run, ``populate_parser`` reads ``argv`` alone: the node stays unnamed, folded."""
    line = f"{_PROG} --item.class {_MOD}._Plugin --item."
    monkeypatch.setenv("COMP_LINE", line)
    monkeypatch.setenv("COMP_POINT", str(len(line)))
    monkeypatch.delenv("_ARGCOMPLETE", raising=False)
    parser = make_parser(_Cfg, prog=_PROG, argv=[])
    assert {"--item.one", "--item.two"} <= {s for a in parser._actions for s in a.option_strings}


@pytest.mark.parametrize("make", [_click_command, _typer_command], ids=["click", "typer"])
class TestACompletionParseInProcess:
    """A completion parse in a process that lives on (a REPL, a test) leaves the command as a run registered it."""

    def test_a_later_run_accepts_a_sibling_again(self, make: Callable[..., Any]) -> None:
        """After completing a line naming ``S1``, a run naming ``S2`` still takes ``--item.two``."""
        command = make(_Cfg, argv=[])
        command.make_context(_PROG, ["--item.class", f"{_MOD}._S1"], resilient_parsing=True)
        assert "item.two" not in {p.name for p in command.params}
        ctx = command.make_context(_PROG, ["--item.class", f"{_MOD}._S2", "--item.two", "5"])
        assert ctx.params["item.two"] is not None

    def test_an_option_the_application_loaded_survives(self, make: Callable[..., Any]) -> None:
        """A completion parse replaces the options its registration added, and none the application loaded."""
        command = make(_Cfg, argv=[])
        extra = FlagSpec(name="extra.flag")
        if make is _click_command:
            load_flags_into_click_command([extra], command)
        else:
            load_flags_into_typer_command([extra], command)
        command.make_context(_PROG, ["--item.class", f"{_MOD}._S1"], resilient_parsing=True)
        assert "extra.flag" in {p.name for p in command.params}
