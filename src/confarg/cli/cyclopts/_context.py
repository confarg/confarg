# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Parse a cyclopts App invocation and construct a dataclass from all sources."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, Unpack

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import cyclopts

    from confarg._defaults import MergeOptions, _Options
    from confarg._merge import ListOp, MergeDict

from confarg._files import Reads
from confarg._parse_cli import _config_pairs_in, before_separator
from confarg.cli._argv import drop_bare_occurrences, refuse_bare_occurrences
from confarg.cli._merge_tail import _construct_from_merged, _merge_from_argv
from confarg.cli._prefix import PREFIX_ATTR, resolve_prefix
from confarg.cli._sources import REGISTRATION_ATTR, Registration, options_for
from confarg.cli.cyclopts._register import _app_meta, bound_count


def _before_eager_flag(tokens: Sequence[str], app: cyclopts.App) -> list[str]:
    """Return *tokens* up to, not including, the first of *app*'s help or version flags.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    eager = {*app.help_flags, *app.version_flags}
    return next((list(tokens[:i]) for i, tok in enumerate(tokens) if tok in eager), list(tokens))


def _run_command(command: Any, bound: Any) -> Any:
    """Call *command* with its bound arguments; return the result."""
    return command(*bound.args, **bound.kwargs) if bound is not None else command()


def merge_app(target: object, app: cyclopts.App, **opts: Unpack[MergeOptions]) -> dict[str | ListOp, Any]:
    """Collect and merge configuration from all sources into a raw dict.

    :func:`from_app` without the construction: ``${...}`` expressions stay as written, for
    :func:`confarg.resolve`, then :func:`confarg.build` or :func:`confarg.from_dict`. Like
    :func:`from_app`, it calls :meth:`~cyclopts.App.parse_args`, which exits on
    ``--help`` or ``--version``.

    Args:
        target: The dataclass type to construct.
        app: The cyclopts :class:`~cyclopts.App` :func:`populate_app` populated.
        **opts: The sources to read and how to read them, as for :func:`confarg.merge`; see
            :class:`confarg.MergeOptions`. ``argv`` is the token list *app* parses.
            An option omitted is the one ``populate_*`` read the sources by; one that
            differs from it is refused, the framework having split the command line by it.

    Returns:
        A plain dict of the merged configuration, with expression strings intact. A list
        operation that only ``build()`` can apply stays in it, keyed by a
        :class:`confarg.ListOp`.

    Config file loading order:
        Same as :func:`confarg.merge`.
    """
    return _merge_app(target, app, _app_options(app, "merge_app", opts), Reads())


def _app_registration(app: cyclopts.App) -> Registration | None:
    """Return what ``populate_app`` recorded for *app*, None for an app it did not populate."""
    meta = _app_meta.get(id(app))
    return meta.get(REGISTRATION_ATTR) if meta else None


def _app_options(app: cyclopts.App, caller: str, opts: Mapping[str, Any]) -> _Options:
    """Return *caller*'s options: what *app*'s registration read, with *opts* beside them (``options_for``)."""
    return options_for(_app_registration(app), caller, opts)


def _app_prefix(app: cyclopts.App, options: _Options) -> str:
    """Return the prefix *app*'s flags were registered under, reconciled with the one passed."""
    meta = _app_meta.get(id(app))
    return resolve_prefix(meta.get(PREFIX_ATTR) if meta else None, options.cli_prefix)


def _merge_app(target: object, app: cyclopts.App, options: _Options, reads: Reads) -> MergeDict:
    """Parse *app*'s argv and merge every source; :func:`merge_app` with its options resolved."""
    meta = _app_meta.get(id(app))

    # cyclopts exits on errors. It is handed the argv without the bare occurrences of a flag
    # taking zero or more items: it reads one as an implicit empty container, then asserts
    # when that meets a real token. A fixed-arity flag's bare occurrence is a missing value, so
    # it is refused before cyclopts parses, with confarg's own error. Both scans read the argv
    # the user typed up to a help or version flag, so an earlier --help still shows help, and
    # up to a bare `--`, after which no token is confarg's
    # (docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare).
    prefix = _app_prefix(app, options)
    tokens = options.argv
    scanned = _before_eager_flag(before_separator(tokens), app)
    if options.config_flag:
        # A bare --config[.subpath] is refused before cyclopts parses it, with confarg's own error.
        _config_pairs_in(scanned, target, prefix, options.config_flag)
    refuse_bare_occurrences(scanned, meta["refuses_bare"] if meta else {})
    command, bound, _ = app.parse_args(
        drop_bare_occurrences(tokens, meta["stands_bare"] if meta else ()),
    )

    confarg_fn = meta["command"] if meta else None
    if command is not confarg_fn:
        # --help, --version, or another special command: execute and exit.
        result = _run_command(command, bound)
        sys.exit(result if isinstance(result, int) else 0)

    # A parameter the command line does not spell is bound to None.
    name_map: dict[str, str] = meta["name_map"] if meta else {}
    raw: dict[str, Any] = {k: v for k, v in bound.arguments.items() if v is not None}
    flat: dict[str, Any] = {name_map.get(k, k): v for k, v in raw.items()}

    return _merge_from_argv(
        flat,
        target,
        options,
        cli_prefix=prefix,
        registration=_app_registration(app),
        count=bound_count,
        reads=reads,
    )


def from_app(target: object, app: cyclopts.App, **opts: Unpack[MergeOptions]) -> Any:
    """Parse CLI arguments and construct a dataclass from all sources.

    Calls :meth:`~cyclopts.App.parse_args` on *app* to parse *argv*, then merges the CLI values
    with the other sources :func:`confarg.load` reads, in its priority order. On ``--help`` or
    ``--version`` it prints the output and exits.

    Args:
        target: The dataclass type to construct.
        app: The cyclopts :class:`~cyclopts.App` :func:`populate_app` populated.
        **opts: The sources to read and how to read them, as for :func:`confarg.load`; see
            :class:`confarg.MergeOptions`. ``argv`` is the token list *app* parses.
            An option omitted is the one ``populate_*`` read the sources by; one that
            differs from it is refused, the framework having split the command line by it.

    Returns:
        An instance of *target* populated from all sources.
    """
    options = _app_options(app, "from_app", opts)
    reads = Reads()
    merged = _merge_app(target, app, options, reads)
    return _construct_from_merged(target, merged, _app_prefix(app, options), reads.copies)


__all__ = ["from_app", "merge_app"]
