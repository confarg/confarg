# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""The placeholders an object dump writes where nothing can write what the object holds.

Dev Notes:
    docs-dev/architecture/types/serialization.md#what-nothing-can-write-is-a-placeholder
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

from confarg import _defaults
from confarg.exceptions import ConfargError, ConfargWarning, FieldPath, _spelled_where

_OBJECT_OPENERS = (_defaults.CLASS_KEY, _defaults.CLASSFN_KEY)
_PACKAGE_DIR = str(Path(__file__).parent)


def unwritten_text(held: str) -> str:
    """Return the placeholder written where a value cannot be: ``<unwritten: complex>``."""
    return f"<unwritten: {held}>"


def is_unwritten_text(value: object) -> bool:
    """Return whether *value* is a placeholder :func:`unwritten_text` spells, which no dotted path is."""
    return isinstance(value, str) and value.startswith("<unwritten: ") and value.endswith(">")


def unwritten_key_text(spelled: str) -> str:
    """Return the placeholder key written for a key that cannot be: ``<unwritten key: (0, 1)>``."""
    return f"<unwritten key: {spelled}>"


def warn_unwritten(subject: str, placeholder: str, reason: str, written: str = "is written as") -> None:
    """Warn that *subject*, ``Value at 'x'`` or ``Key 1 at 'x'``, *written* *placeholder*, since *reason*."""
    # Placeholders are met at any depth of the walk: the warning names the caller's dump.
    message = f"{subject} {written} {placeholder!r}: {reason}."
    warnings.warn(message, ConfargWarning, skip_file_prefixes=(_PACKAGE_DIR,))


def spec_beside_fields(
    opener: str,
    target: str,
    fields: dict[str, Any],
    path: FieldPath,
    *,
    strict: bool,
) -> dict[str, Any]:
    """Return the spec *opener* opens on *target*, beside *fields*, the fields of the object at *path*.

    A field named like an object opener, ``class`` or ``classfn``, would be read as a second
    opener: it is written under a placeholder key carrying its name, with a
    :class:`ConfargWarning`, so it keeps its value beside the opener.

    Raises:
        ConfargError: If *strict* and a field is named like an object opener.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#an-any-node-dumps-the-spec-of-what-it-holds
    """
    clashing = [k for k in fields if k in _OBJECT_OPENERS]
    if not clashing:
        return {opener: target, **fields}
    where = _spelled_where(path)
    renamed: dict[str, str] = {}
    for name in clashing:
        reason = f"a spec reads {name!r} as an object opener beside {opener!r}"
        if strict:
            msg = f"Cannot write the field {name!r} at {where}: {reason}."
            raise ConfargError(msg)
        renamed[name] = unwritten_key_text(repr(name))
        warn_unwritten(f"Field {name!r} at {where}", renamed[name], reason)
    return {opener: target, **{renamed.get(k, k): v for k, v in fields.items()}}
