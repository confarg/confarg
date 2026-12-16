# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Apply and strip ``cli_prefix`` at the two adapter boundaries.

The prefix is a naming convention, not a parsing mode: it is added to every ``FlagSpec.name``
when flags are registered, and removed where registration, completion and the argv check read
argv and the parse result back. The adapters' CLI channel is written by vanilla's loop, which
strips the prefix itself (:func:`~confarg._parse_cli._strip_cli_prefix`). Like it, the
strippers here skip a flag outside the prefix: it is the host's, not a typo.

Dev Notes:
    docs-dev/architecture/cli-parsing/cli-prefix.md#cli_prefix
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from confarg.cli._spec import FlagSpec

from confarg._parse_cli import _in_cli_prefix
from confarg.exceptions import ConfargError

#: Name under which ``populate_*`` records the prefix it registered with, so ``merge_*``
#: recovers it. It is stored on what reaches the merge step: the argparse Namespace (through
#: ``set_defaults``), the click and typer options, whose ``params`` get copied onto other
#: commands, and the cyclopts adapter's ``_app_meta`` entry. Set only when a prefix is in use.
PREFIX_ATTR = "__confarg_cli_prefix__"


def resolve_prefix(registered: str | None, given: str | None) -> str:
    """Return the prefix to strip with, ``""`` for none: the registered one, reconciled with *given*.

    *registered* is ``None`` when ``populate_*`` recorded none, and *given* when the caller of
    ``merge_*`` passed none, which reuses the recorded one. A *given* prefix that differs from
    the registered one is refused: the flags would never be found, and the fields would come
    back missing.

    Raises:
        ConfargError: If *given* and *registered* are both set and differ.
    """
    if given is None:
        return registered or ""
    if registered is not None and registered != given:
        msg = (
            f"cli_prefix mismatch: flags were registered with cli_prefix={registered!r},"
            f" but {given!r} was passed here. Pass the same value to populate_*() and to"
            f" merge_*()/from_*(), or omit it here to reuse the registered one."
        )
        raise ConfargError(msg)
    return given


def in_prefix(name: str, cli_prefix: str) -> str:
    """Return the flag name *name* takes in the *cli_prefix* namespace.

    The empty name is the scalar root, which takes the bare prefix.
    """
    if not cli_prefix:
        return name
    return f"{cli_prefix}.{name}" if name else cli_prefix


def apply_prefix(specs: list[FlagSpec], cli_prefix: str) -> list[FlagSpec]:
    """Return *specs* renamed into the *cli_prefix* namespace.

    A spec with an empty name is the scalar root (``--<prefix> VALUE``): it becomes the bare
    prefix flag. Without a prefix it has no spelling, as in vanilla, whose loop reads the
    root's value only after the bare ``--<prefix>`` token, so it is dropped.
    """
    if not cli_prefix:
        return [spec for spec in specs if spec.name]
    return [dataclasses.replace(spec, name=in_prefix(spec.name, cli_prefix)) for spec in specs]


def strip_flat_prefix(flat: dict[str, Any], cli_prefix: str) -> dict[str, Any]:
    """Return *flat* with *cli_prefix* removed from its keys, dropping foreign entries.

    The bare prefix key becomes ``""``, the empty path of the scalar root.
    """
    if not cli_prefix:
        return {k: v for k, v in flat.items() if k != PREFIX_ATTR}
    return {
        "" if key == cli_prefix else key.removeprefix(f"{cli_prefix}."): value
        for key, value in flat.items()
        if _in_cli_prefix(key, cli_prefix)
    }
