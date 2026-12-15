# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Typer-specific flag loading: load_flags_into_command and populate_command."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any, Literal, Unpack

import typer.core
from typer._coercion import resolve_type_descriptor
from typer.core import TyperOption
from typer.models import OptionInfo

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from typer._click import Command, Context

    from confarg._defaults import MergeOptions
    from confarg.cli._spec import FlagSpec

from confarg._dictexpr._expressions import contains_expression
from confarg.cli import _clicklike
from confarg.cli._markup import help_escape


def _choice_literal(choices: Sequence[str]) -> Any:
    """Return ``Literal[c1, c2, ...]``, the annotation typer reads a choice from."""
    return Literal[tuple(choices)]  # ty: ignore[invalid-type-form]  # dynamic Literal construction at runtime; equivalent to Literal[c1, c2, ...]


def _option_annotation(type_: Any, *, nargs: int, multiple: bool, is_flag: bool) -> Any:
    """Return the annotation typer types an option by, from click's ``type``/``nargs``/``multiple`` keywords."""
    if is_flag:
        return bool
    if multiple:
        return list[type_]
    if nargs > 1:
        return tuple.__class_getitem__((type_,) * nargs)
    return type_


class _TypedOption(TyperOption):
    """A TyperOption built from click's option keywords, which lets an unresolved ``${...}`` through.

    typer types an option by an annotation, which it validates every value against through
    pydantic; this builds that annotation from the ``type`` keyword
    :func:`~confarg.cli._clicklike.option_kwargs` passes, so the shared mapping stays click's.

    Dev Notes:
        docs-dev/architecture/cli-adapters/parity.md#expression-tolerant-choice-gates
    """

    def __init__(self, *, type: Any = str, nargs: int = 1, multiple: bool = False, **kwargs: Any) -> None:  # noqa: A002  # click's keyword
        annotation = _option_annotation(type, nargs=nargs, multiple=multiple, is_flag=bool(kwargs.get("is_flag")))
        super().__init__(
            type_descriptor=resolve_type_descriptor(annotation, OptionInfo()),
            nargs=nargs,
            multiple=multiple,
            **kwargs,
        )

    def process_value(self, ctx: Context, value: Any) -> Any:
        """Pass an expression token through untouched; validate anything else normally."""
        if contains_expression(value):
            return value
        return super().process_value(ctx, value)


class _ConfargOption(_clicklike.DottedNameMixin, _clicklike.StandsBareMixin, _TypedOption):
    """TyperOption subclass taking a dotted name, and a flag that may stand bare."""


def _completer_kwargs(completer: Callable[[str], list[str]]) -> dict[str, Any]:
    """Wrap a confarg completer as typer's ``autocompletion`` callback.

    Typer deprecates click's ``shell_complete`` in favour of ``autocompletion``, which returns
    bare strings typer wraps into completion items. Typer's own ``startswith(incomplete)``
    filter keeps them all: a confarg completer already filters by prefix.
    """

    def _autocompletion(_ctx: Context, _args: list[str], incomplete: str) -> list[str]:
        return completer(incomplete)

    return {"autocompletion": _autocompletion}


def _spec_to_option(spec: FlagSpec, *, help_escape: Callable[[str], str] | None = None) -> TyperOption:
    """Convert one FlagSpec to a TyperOption."""
    return _ConfargOption(
        confarg_name=spec.name,
        stands_bare=spec.stands_bare,
        **_clicklike.option_kwargs(
            spec,
            choice_type=_choice_literal,
            completer_kwargs=_completer_kwargs,
            help_escape=help_escape,
        ),
    )


def _option_factory(command: Command) -> Callable[[FlagSpec], TyperOption]:
    """Return the option factory for *command*, escaping confarg's help for the markup typer renders it in.

    typer reads an option's help as markup in the command's ``rich_markup_mode`` when
    rich is in use, and prints it as plain text otherwise.
    """
    mode = getattr(command, "rich_markup_mode", None) if typer.core.HAS_RICH else None
    return functools.partial(_spec_to_option, help_escape=help_escape(mode))


def load_flags_into_command(
    flags: list[FlagSpec],
    command: Command,
) -> None:
    """Load a list of :class:`~confarg.cli.FlagSpec` objects into a Typer command.

    Each spec becomes a :class:`typer.core.TyperOption` appended to ``command.params``,
    unless its ``name`` is already registered. Typer has no argument groups, so a spec's
    ``group`` goes unused.

    Args:
        flags: The specs to register, typically from :func:`~confarg.cli.build_static_flags`
            or :func:`~confarg.cli.build_dynamic_flags`.
        command: The command from :func:`typer.main.get_command` to populate.
    """
    _clicklike.load_flags_into_command(flags, command, _option_factory(command))


def populate_command(
    target: object,
    command: Command,
    *,
    config_subkeys: bool = True,
    **opts: Unpack[MergeOptions],
) -> None:
    """Register fields of a dataclass type as options on a Typer command.

    :func:`~confarg.cli.click.populate_command` for Typer. Typer builds its commands from a
    function signature, so pass the command :func:`typer.main.get_command` returns for the
    :class:`typer.Typer` app, not the app, and invoke that command::

        app = typer.Typer()

        @app.command()
        def main(ctx: typer.Context) -> None:
            print(from_context(Config, ctx))

        command = typer.main.get_command(app)
        populate_command(Config, command)
        command()

    The command function takes a :class:`typer.Context` parameter, through which
    :func:`from_context` reaches the parsed options. A ``--<config_flag>`` option
    (``--config`` by default) takes config files.

    Args:
        target: The dataclass type whose fields to register.
        command: The command from :func:`typer.main.get_command` to populate.
        config_subkeys: Whether to register ``--<config_flag>.<path>`` options for
            every mount point of the target, at any depth (default ``True``).
            Set to ``False`` to expose only the root ``--<config_flag>`` option.
        **opts: The sources the options are typed by and how to read them, as for
            :func:`confarg.load`; see :class:`confarg.MergeOptions`. They are recorded,
            so the merge reuses them, and refuses one passed to it that differs: the
            framework splits the command line by the types they give the options. The
            classes ``files``, the environment and the ``--config`` files name type the
            options below the nodes they name. ``argv`` is scanned to register the
            argv-derived dynamic options: ``--<field>.<param>`` for a callable spec,
            ``--<config_flag>.<subpath>[+]`` mounts, list-index / append / delete /
            dict-subkey patches; it defaults to ``sys.argv[1:]``. While typer completes a
            line, the words before the cursor are read in its place, so the fields of
            a class the line names are offered. ``cli_prefix`` is the namespace every
            confarg option lives under, so ``--<prefix>.<field>`` stays distinguishable
            from the host application's own; a non-struct (scalar) target is
            registered as the bare ``--<prefix>`` option, and has no CLI spelling
            without a prefix. ``config_flag`` names the config-file option (``""``
            registers none).
    """
    _clicklike.populate_command(
        target,
        command,
        _option_factory(command),
        "populate_command",
        opts,
        config_subkeys=config_subkeys,
    )
