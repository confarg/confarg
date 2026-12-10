# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""The argv a host framework parses, which is not always the argv the user typed.

Vanilla reads argv itself, so it honors every spelling the CLI grammar allows. A framework
refuses what its option model cannot express, so such a token is dropped before the framework
sees it, and the scans that need it keep reading the original argv. What a dropped token meant
is read back off that argv here too, so the drop and its meaning stay one decision.

Dev Notes:
    docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from confarg._parse_cli import before_separator
from confarg.exceptions import ConfargError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence


def _bare_occurrence(argv: Sequence[str], i: int) -> bool:
    """Return whether the token at *i* is a flag occurrence carrying no item.

    An occurrence carries an item when a token follows it that
    :func:`~confarg._parse_cli._looks_like_flag` calls a value: vanilla's own split, so the
    frameworks consume the tokens vanilla consumes, a dash-prefixed item (``--tags+ -8``)
    included. *argv* is confarg's part only, cut at the first bare ``--``
    (:func:`~confarg._parse_cli.before_separator`), so an occurrence right before that ``--``
    is its last token, and bare. A ``--<flag>=<value>`` token carries its item, yet reads as
    bare here: it names ``<flag>=<value>``, which matches no flag name, so nothing acts on it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    # Imported here: a module-level import would create a load-time import cycle.
    from confarg._parse_cli import _looks_like_flag  # noqa: PLC0415

    return _looks_like_flag(argv[i]) and (i + 1 == len(argv) or _looks_like_flag(argv[i + 1]))


def drop_bare_occurrences(argv: Sequence[str], stands_bare: Collection[str]) -> list[str]:
    """Return the tokens of *argv* the framework parses: without a bare occurrence of a *stands_bare* flag.

    *stands_bare* holds the dotted names, without ``--``, of the flags whose specs set
    :attr:`~confarg.cli.FlagSpec.stands_bare`. Only the tokens before the first bare ``--``
    are confarg's; the ones after it reach the framework as typed, a flag-shaped positional
    included.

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

    The refusing counterpart of :func:`drop_bare_occurrences`, for a flag whose bare
    occurrence is a missing value: it cannot be dropped, and a framework reading it as an
    implicit value asserts the moment it meets a real token. So the occurrence is refused off
    the argv the user typed, before the framework parses, with the missing-value error
    vanilla's own scan raises. *refuses_bare* maps the dotted name of each flag whose spec
    sets :attr:`~confarg.cli.FlagSpec.refuses_bare` to its
    :meth:`~confarg.cli.FlagSpec.bare_refusal`. A flag-shaped token after the first bare
    ``--`` is the application's positional, and is refused nothing.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    own = before_separator(argv)
    for i, tok in enumerate(own):
        if _bare_occurrence(own, i) and tok[2:] in refuses_bare:
            raise ConfargError(refuses_bare[tok[2:]])


def spelled_flag_names(argv: Sequence[str]) -> set[str]:
    """Return the dotted names, without ``--``, of the flags *argv* spells, ``--k=v`` and ``--k v`` alike.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    # Imported here: a module-level import would create a load-time import cycle.
    from confarg._parse_cli import _looks_like_flag, _normalize_eq_args  # noqa: PLC0415

    return {tok[2:] for tok in _normalize_eq_args(argv) if _looks_like_flag(tok)}
