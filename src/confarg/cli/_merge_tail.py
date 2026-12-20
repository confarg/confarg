# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""The adapters' shared merge tail: the CLI channel written from argv by vanilla's own loop.

Backend-neutral: every CLI adapter (argparse, click, typer, cyclopts) lets its framework
parse argv -- validation, ``--help``, completion -- then hands the parse result and the
argv here.  The CLI channel is written by :func:`~confarg._parse_cli._parse_cli` over that
argv, the loop vanilla runs, so the merged dict equals vanilla's by construction: values,
patches, tags and key order alike.  The parse result is only checked against the argv.

Dev Notes:
    docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from confarg._defaults import _Options
    from confarg._depth import Copies
    from confarg._files import Reads
    from confarg._merge import MergeDict
    from confarg.cli._sources import Registration
    from confarg.cli._spec import FlagSpec

from confarg._api import _build_for_cli
from confarg._parse_cli import (
    _config_pairs_in,
    _parse_cli,
    _path_unknown,
    before_separator,
)
from confarg._pipeline import _merge_sources
from confarg.cli._argv import spelled_flag_names
from confarg.cli._prefix import in_prefix, strip_argv_prefix, strip_flat_prefix
from confarg.cli._sources import host_binds
from confarg.exceptions import ConfargError


def _require_argv_spells(
    flat: Mapping[str, Any],
    argv: Sequence[str],
    cli_prefix: str,
    target: object,
) -> None:
    """Raise unless *argv* spells every confarg flag the framework's parse result holds.

    The CLI channel is written from *argv* alone, so a parse result that holds a flag
    *argv* never spells means the two are not the same command line -- typically
    ``parse_args(custom)`` merged with *argv* left to default to ``sys.argv[1:]``.  The
    values would be lost without a word, so the mismatch is refused instead.  A key the
    target does not resolve is the host's own parameter and is not confarg's to judge.
    The bare ``--<cli_prefix>`` key, ``""`` once the prefix is stripped, is the root's,
    never the host's: it is spelled when argv spells the bare prefix flag, which the
    stripped argv drops, and it is no path below the root, which a dict root's walk
    would take for one of its keys.

    Only the part of *argv* before its first bare ``--`` spells a confarg flag
    (:func:`~confarg._parse_cli.before_separator`).  A flag the parse result holds that argv
    spells after it was bound by a framework that took the ``--`` as an option's value
    (click's ``--name -- --host y``), and is refused as that.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    own = before_separator(argv)
    spelled = spelled_flag_names(strip_argv_prefix(own, cli_prefix))
    if cli_prefix and cli_prefix in spelled_flag_names(own):
        spelled.add("")
    beyond = spelled_flag_names(strip_argv_prefix(argv[len(own) :], cli_prefix))
    for key, value in strip_flat_prefix(dict(flat), cli_prefix).items():
        if value is None or key in spelled or (key and _path_unknown(target, key.split("."))):
            continue
        flag = f"--{in_prefix(key, cli_prefix)}"
        if key in beyond:
            msg = (
                f"'{flag}' follows a bare '--', after which no token is a confarg flag, but the framework read it "
                "as one: it took the '--' as an option's value. Spell such a value with '=' (--name=--)"
            )
        else:
            msg = (
                f"The parse result holds '{flag}', which argv does not spell: pass argv= the list the framework "
                "parsed (it defaults to sys.argv[1:])"
            )
        raise ConfargError(msg)


def _merge_from_argv(  # noqa: PLR0913  # the parse result, then how the framework bound it
    flat: dict[str, Any],
    target: object,
    options: _Options,
    *,
    cli_prefix: str,
    registration: Registration | None,
    count: Callable[[FlagSpec], int | None],
    equals_ends_a_run: bool = False,
    reads: Reads,
) -> MergeDict:
    """Merge every source into a raw dict, the CLI channel written from ``options.argv``.

    The shared tail of ``merge_namespace`` / ``merge_context`` / ``merge_app``, so the
    four cannot drift.  The CLI channel and its ``--config`` files are what vanilla's
    loop (:func:`~confarg._parse_cli._parse_cli`) reads off the argv, in the mode that
    leaves the host's own tokens to the host, and reading each confarg flag by the tokens
    the framework bound to it (:func:`~confarg.cli._sources.host_binds`); the framework's parse result *flat*
    only has to agree with that argv (:func:`_require_argv_spells`).  Every reader stops
    at the first bare ``--``, after which the host's positionals start
    (:func:`~confarg._parse_cli.before_separator`).

    Args:
        flat: The adapter's parse result as ``{dotted.flag: value}``.
        target: The target type, used to guide the type walk.
        options: The caller's resolved options; ``argv`` is the list the framework parsed.
        cli_prefix: Namespace the flags were registered under, reconciled with
            ``options.cli_prefix`` by :func:`~confarg.cli._prefix.resolve_prefix`.
        registration: What ``populate_*`` recorded, the tokens the framework binds to each
            flag it registered among it; ``None`` on a parse result confarg registered nothing on.
        count: The adapter's own reading of a spec's token count (its ``bound_count``),
            which counts a flag registration did not record by the shape it would have had.
        equals_ends_a_run: The framework binds the value half of a ``--key=value`` and no
            more to a flag that otherwise takes a run (argparse).
        reads: What the configuration being read has read, and the copy budget every document read charges.

    Returns:
        A plain dict of the merged configuration, with expression strings intact. A list
        operation that only ``build()`` can apply stays in it, keyed by a
        :class:`confarg.ListOp`.

    Raises:
        ConfargError: If *flat* holds a confarg flag the argv does not spell.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    _require_argv_spells(flat, options.argv, cli_prefix, target)
    options = dataclasses.replace(options, argv=before_separator(options.argv))
    binds = host_binds(
        registration.counts if registration is not None else {},
        count,
        ends_run=registration.ends_run if registration is not None else None,
        equals_ends_a_run=equals_ends_a_run,
    )

    def parse_cli(below: MergeDict) -> MergeDict:
        return _parse_cli(
            options.argv,
            target,
            cli_prefix,
            options.config_flag,
            host_parsed=True,
            host_binds=binds,
            below=below,
        )

    configs = _config_pairs_in(options.argv, target, cli_prefix, options.config_flag, host_binds=binds)
    return _merge_sources(target, parse_cli, configs, options, reads=reads)


def _construct_from_merged(target: object, merged: MergeDict, cli_prefix: str, copies: Copies) -> Any:
    """Construct *target* from an already-merged dict; the shared tail of every ``from_*``.

    *cli_prefix* is the one the merge resolved, which a missing field's remedy is spelled under,
    and *copies* the budget the merge charged.
    """
    return _build_for_cli(target, merged, cli_prefix, copies)
