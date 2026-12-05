# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""FlagSpec-to-option translation shared by the click and typer adapters.

Both frameworks expose the same option-construction keywords, so the mapping from
:class:`~confarg.cli.FlagSpec` lives here once and each adapter supplies only what its
framework spells differently: the option class, the choice type and the completion keyword.

Dev Notes:
    docs-dev/architecture/cli-adapters/clicklike-seam.md#the-clicklike-seam
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from confarg.cli._spec import FlagSpec

from confarg.cli._argv import drop_bare_occurrences

#: Attribute under which a parser instance carries the stands-bare flag names its
#: options installed, and which marks its ``parse_args`` as already wrapped.
_BARE_ATTR = "__confarg_stands_bare__"


def _install_bare_filter(parser: Any, name: str) -> None:
    """Record *name* as standing bare on *parser*, wrapping its ``parse_args`` once.

    Both frameworks build a fresh parser per parse and hand it the raw argv, so this is
    where the bare occurrences an option cannot express are dropped.  ``make_parser``
    adds every parameter before the parse runs, so the name set is complete by the time
    the wrapper reads it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    names: set[str] | None = getattr(parser, _BARE_ATTR, None)
    if names is None:
        names = set()
        setattr(parser, _BARE_ATTR, names)
        original = parser.parse_args

        def parse_args(args: Sequence[str]) -> Any:
            # Read back off the parser, so every option that armed it is accounted for.
            return original(args=drop_bare_occurrences(args, getattr(parser, _BARE_ATTR)))

        parser.parse_args = parse_args
    names.add(name)


class StandsBareMixin:
    """Let an option's flag stand with no value token, whatever its ``nargs`` says.

    Mixed in ahead of the framework's own option class.  The option keeps its
    multi-token shape; the bare occurrences are dropped from the argv the parser sees.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """

    def __init__(self, *, stands_bare: bool = False, **kwargs: Any) -> None:
        self._stands_bare = stands_bare
        super().__init__(**kwargs)

    def add_to_parser(self, parser: Any, ctx: Any) -> None:
        """Register the option as usual, then arm the parser's bare-occurrence filter."""
        super().add_to_parser(parser, ctx)  # ty: ignore[unresolved-attribute]  # the option base's
        if self._stands_bare:
            _install_bare_filter(parser, self._confarg_name)  # ty: ignore[unresolved-attribute]  # DottedNameMixin's


class DottedNameMixin:
    """Allow an option name that is not a valid Python identifier (``--db.host``).

    Mixed in ahead of the framework's own option class.  Both frameworks derive the
    parameter name from its declarations and fall back to ``None`` when the result is
    not an identifier; confarg's names are dotted, so the name is supplied directly
    instead and the declarations are treated as option strings only.
    """

    def __init__(self, confarg_name: str, **kwargs: Any) -> None:
        self._confarg_name = confarg_name
        super().__init__(**kwargs)

    def _parse_decls(self, decls: Sequence[str], expose_value: bool) -> tuple[str, list[str], list[str]]:  # noqa: ARG002, FBT001  # name/type must match the framework's override
        """Return the confarg name verbatim, with every dash-prefixed decl as an opt."""
        return self._confarg_name, [d for d in decls if d.startswith("-")], []


def _nargs(spec: FlagSpec) -> int:
    """Return the ``nargs`` a value-taking *spec*'s option gets: neither framework varies an option's count.

    A run is one token per occurrence, with ``multiple=True`` repeating the option
    (``click.Option`` refuses ``nargs=-1``); a fixed-arity flag takes its exact count and
    declines the whole-value token (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).
    """
    return 1 if (spec.nargs is None or spec.nargs == "*") else int(spec.nargs)


def bound_count(spec: FlagSpec) -> int:
    """Return how many tokens click and typer bind to one occurrence of *spec*'s flag.

    Read off the option :func:`option_kwargs` registers: an exact count on every flag, none for
    a value-less switch, else the option's ``nargs``, whatever the tokens look like.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    return 0 if spec.value_less else _nargs(spec)


def option_kwargs(
    spec: FlagSpec,
    *,
    choice_type: Callable[[Sequence[str]], Any],
    completer_kwargs: Callable[[Callable[[str], list[str]]], dict[str, Any]],
    help_escape: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Return the framework-agnostic option keywords for one :class:`FlagSpec`.

    The ``group`` field is not used — neither framework has an argument-group concept.

    Args:
        spec: The spec to translate.
        choice_type: Builds the ``type`` keyword from the spec's choices: click's
            expression-tolerant choice type, or the ``Literal`` typer reads a choice from.
        completer_kwargs: Builds the framework's completion keyword from the spec's
            completer.  The two frameworks disagree here — click takes a
            ``shell_complete`` returning its own completion items, typer takes an
            ``autocompletion`` returning bare strings and deprecates the other — so
            each adapter supplies its own.
        help_escape: Turns plain text into the format the framework renders help in, for
            the spec's :attr:`~confarg.cli.FlagSpec.note` (``None`` for plain text).

    Returns:
        ``click.Option`` keywords, excluding ``confarg_name``; the typer adapter's option
        class turns ``type``, ``nargs`` and ``multiple`` into the annotation typer reads.
    """
    if spec.value_less:
        # Value-less flag (e.g. a list/dict delete --field.N-): a boolean switch.
        return {
            "param_decls": [f"--{spec.name}"],
            "is_flag": True,
            "default": False,
            "required": False,
            "help": spec.rendered_help(help_escape) or None,
            "allow_from_autoenv": False,
            # A hidden flag is accepted but kept out of --help (BUG-80).
            "hidden": spec.hidden,
        }

    # Neither framework supports nargs=-1 for options; use multiple=True instead.
    multiple = spec.takes_a_run
    kwargs: dict[str, Any] = {
        "param_decls": [f"--{spec.name}"],
        "type": choice_type(spec.choices) if spec.choices else str,
        "nargs": _nargs(spec),
        "multiple": multiple,
        "default": () if multiple else None,
        "required": False,
        "help": spec.rendered_help(help_escape) or None,
        "metavar": spec.metavar,
        # confarg handles env vars itself via _parse_env; prevent the framework from
        # also reading them via its auto-envvar prefix.
        "allow_from_autoenv": False,
        # A hidden flag is accepted but kept out of --help (BUG-80).
        "hidden": spec.hidden,
    }

    if spec.completer is not None:
        kwargs |= completer_kwargs(spec.completer)

    return kwargs
