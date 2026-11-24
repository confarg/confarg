# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""The argv a host framework parses, which is not always the argv the user typed.

Vanilla reads argv itself, so it honors every spelling the CLI grammar allows.  A
framework parses on its own terms and rejects what its option model cannot express, so
the token is dropped before the framework sees it and the scans that *do* need it keep
reading the original argv.  What a dropped token meant is read back off that argv here
too, so the drop and its meaning stay one decision.

Dev Notes:
    docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from confarg.exceptions import ConfargError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence


#: The end-of-options separator every host honors: what follows it is the host application's
#: positionals, never a confarg flag.
SEPARATOR = "--"


def before_separator(argv: Sequence[str]) -> list[str]:
    """Return the tokens of *argv* before its first bare ``--``, the part confarg reads on an adapter.

    argparse, click, typer and cyclopts give what follows a bare ``--`` to the application's
    positionals, so every reader of argv on an adapter -- registration's scans, the ``--config``
    scan, vanilla's loop and the check of the parse result -- stops there.  A ``--`` that is the
    value half of ``--key=--`` is one token, never the separator.  A host that took the ``--``
    as an option's value (click's ``--host --``) is not followed: confarg reads the option with
    no value, and refuses a confarg flag so spelled.

    Args:
        argv: The tokens the user typed, in order.

    Returns:
        The tokens before the first bare ``--``; all of *argv* when it holds none.

    Dev Notes:
        docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning
    """
    argv = list(argv)
    return argv[: argv.index(SEPARATOR)] if SEPARATOR in argv else argv


def _bare_occurrence(argv: Sequence[str], i: int) -> bool:
    """Return whether the token at *i* is a flag occurrence carrying no item.

    An occurrence carries an item when a token follows it that
    :func:`~confarg._parse_cli._looks_like_flag` calls a value -- vanilla's own split, so
    the frameworks consume exactly the tokens vanilla consumes, a dash-prefixed item
    (``--tags+ -8``) included.  *argv* is confarg's part only, cut at the first bare ``--``
    (:func:`before_separator`), so an occurrence right before that ``--`` is its last token,
    and bare.  A ``--<flag>=<value>`` token carries its item by construction; it reads as
    bare here but names ``<flag>=<value>``, which matches no flag name, so nothing acts on it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    # Imported here: a module-level import would create a load-time import cycle.
    from confarg._parse_cli import _looks_like_flag  # noqa: PLC0415

    return _looks_like_flag(argv[i]) and (i + 1 == len(argv) or _looks_like_flag(argv[i + 1]))


def drop_bare_occurrences(argv: Sequence[str], stands_bare: Collection[str]) -> list[str]:
    """Return *argv* without the occurrences of a stands-bare flag that carry no item.

    Only the tokens before the first bare ``--`` are confarg's; the ones after it reach the
    framework as typed, a flag-shaped positional included.

    Args:
        argv: The tokens the user typed, in order.
        stands_bare: Dotted flag names (no ``--``) whose specs set
            :attr:`~confarg.cli.FlagSpec.stands_bare`.

    Returns:
        A new list of tokens for the framework to parse.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    if not stands_bare:
        return list(argv)
    own = before_separator(argv)
    kept = [tok for i, tok in enumerate(own) if not (_bare_occurrence(own, i) and tok[2:] in stands_bare)]
    return [*kept, *argv[len(own) :]]


def refuse_bare_occurrences(argv: Sequence[str], refuses_bare: Mapping[str, str]) -> None:
    """Raise :class:`~confarg.exceptions.ConfargError` on a bare occurrence of a flag in *refuses_bare*.

    The refusing counterpart of :func:`drop_bare_occurrences`: a flag whose bare
    occurrence is a missing value is dropped from no argv, so a framework that reads
    one as an implicit value asserts the moment it meets a real token. The occurrence
    is refused off the argv the user typed, before the framework parses -- raising
    the missing-value error vanilla's own scan raises.  A flag-shaped token after the first
    bare ``--`` is the application's positional, and is refused nothing.

    Args:
        argv: The tokens the user typed, in order.
        refuses_bare: Dotted flag names (no ``--``) whose specs set
            :attr:`~confarg.cli.FlagSpec.refuses_bare`, each mapped to its spec's
            :meth:`~confarg.cli.FlagSpec.bare_refusal`.

    Raises:
        ConfargError: If *argv* spells a bare occurrence of one of those flags.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    own = before_separator(argv)
    for i, tok in enumerate(own):
        if _bare_occurrence(own, i) and tok[2:] in refuses_bare:
            raise ConfargError(refuses_bare[tok[2:]])


def spelled_flag_names(argv: Sequence[str]) -> set[str]:
    """Return the names of the flags *argv* spells, ``--k=v`` and ``--k v`` alike.

    Args:
        argv: The tokens the user typed, in order.

    Returns:
        Dotted flag names (no ``--``), each spelled at least once.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    # Imported here: a module-level import would create a load-time import cycle.
    from confarg._parse_cli import _looks_like_flag, _normalize_eq_args  # noqa: PLC0415

    return {tok[2:] for tok in _normalize_eq_args(argv) if _looks_like_flag(tok)}
