# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""The list-op markers a merge leaves pending, and the one reading of an index segment.

A leaf: it imports nothing of confarg but ``_defaults``, so the merge, the type machinery and
the expression engine all read these without importing each other.

Dev Notes:
    docs-dev/architecture/pipeline/deep-merge.md#no-channel-types-an-op
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Any

from confarg import _defaults

if TYPE_CHECKING:
    from collections.abc import Hashable


class ListOp(enum.Enum):
    """A list operation that `merge()` leaves pending in the dict it returns, for `build()` to apply.

    A dict `merge()` returns may hold one of these as a key, beside or instead of the list it
    patches: an append with no base list below it yet, or an index patch that needs the
    field's type to apply. No string equals one, so a key a file, a variable or a flag spells
    the same way is always data. `str()` gives the reserved key a configuration file writes
    the op with, which is how `dump_file()` writes it and how `merge(files=[...])` reads it back.

    Example::

        raw = confarg.merge(Config, argv=["--tags+", "x"])
        # {'tags': {ListOp.APPEND: ['x']}}
        str(confarg.ListOp.APPEND)  # '__append__'

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#no-channel-types-an-op
    """

    #: Append these items to the list. The value is a list or a scalar (single-value append);
    #: every producer stores one of those two shapes.
    APPEND = _defaults.APPEND_KEY

    #: Delete these indices from the list. The value is a sorted list of integers (original
    #: indices before deletion).
    DELETE = _defaults.DELETE_KEY

    #: Replace the base with this value before applying the other operations. Produced when a
    #: whole-list value is followed by a patch or append; the value is the replacement list.
    #: Also produced when a whole-field delete is followed by an op at or below its path; the
    #: value is then ``DICT_DELETE``: nothing lies below the ops. And when a patch of any kind
    #: is written over an expression that stands for a whole value: the value is then that
    #: expression, which ``build()`` resolves before it applies the patch beside it.
    BASE = _defaults.BASE_KEY

    #: Delete these indices after the appends have been applied. Produced by the CLI parser when
    #: ``--field.N-`` appears after ``--field+``. The value is a sorted list of post-append indices.
    DELETE_AFTER = _defaults.DELETE_AFTER_KEY

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"ListOp.{self.name}"


#: A dict the merge produces or reads: data keyed by name, and the list ops pending on it.
type MergeDict = dict[str | ListOp, Any]

#: Every list op, keyed by the reserved key a file writes it with.
MERGE_OP_KEYS: dict[str, ListOp] = {op.value: op for op in ListOp}

_LIST_OPS: frozenset[ListOp] = frozenset(ListOp)


class SetItems(list[Any]):
    """The items of a set default as the merged data holds them, in the set's own order, which changes from run to run.

    The default layer lays them, and the marker stays until resolution is done, through an append
    and every copy, so that neither a patch nor an expression names a position of them.
    :func:`without_set_marks` then leaves plain lists.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-set-default-has-no-position
    """

    def __add__(self, appended: list[Any]) -> SetItems:
        return SetItems([*self, *appended])


def _copied_list(original: list[Any], items: list[Any]) -> list[Any]:
    """Return *items*, which stand for those of *original*, as a new list, marked as a set default's where it is."""
    return SetItems(items) if isinstance(original, SetItems) else list(items)


def without_set_marks(data: Any) -> Any:
    """Return *data* with each :class:`SetItems` in it as a plain list, itself where it holds none."""
    if isinstance(data, dict):
        return _copied_if_changed(data, {k: without_set_marks(v) for k, v in data.items()})
    if isinstance(data, list):
        items = [without_set_marks(v) for v in data]
        return items if isinstance(data, SetItems) else _copied_if_changed(data, items)
    return data


def _copied_if_changed(original: Any, rebuilt: Any) -> Any:
    """Return *original*, a dict or a list, when *rebuilt* holds the very same values, else *rebuilt*.

    The one test of the walks that copy a node only where something below it changed, so an
    untouched node stays shared. A set default's items stay marked as such (:class:`SetItems`).
    """
    if isinstance(original, dict):
        same = original.keys() == rebuilt.keys() and all(rebuilt[k] is v for k, v in original.items())
    else:
        same = len(original) == len(rebuilt) and all(a is b for a, b in zip(original, rebuilt, strict=True))
    if same:
        return original
    return _copied_list(original, rebuilt) if isinstance(original, list) else rebuilt


def _holds_list_ops(node: Any) -> bool:
    """Return whether *node* is a dict holding a pending list op, which only the list it makes means anything as.

    Answered in constant time whatever else the dict holds, by looking the few ops up in it, so
    asking it of every node a path crosses costs nothing per sibling.
    """
    return isinstance(node, dict) and not node.keys().isdisjoint(_LIST_OPS)


def _index_keys_over_nothing(node: Any) -> Any:
    """Return *node* without its base where the base is an empty list and every other key an index, else *node*.

    An empty list has no position to patch, so index keys over it spell the list, as they do
    over nothing: ``{__base__: [], "0": 5}`` reads as ``{"0": 5}``, gaps included. The base
    the merge keeps cuts the layers below off; the default layer and construction, below
    which nothing lies, read the node by its index keys.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#an-empty-list-is-no-base
    """
    if not isinstance(node, dict) or node.get(ListOp.BASE) != [] or len(node) < 2:  # noqa: PLR2004  # the base and an index
        return node
    if not all(_is_an_index(k) for k in node if k is not ListOp.BASE):
        return node
    return {k: v for k, v in node.items() if k is not ListOp.BASE}


def _is_an_index(key: Any) -> bool:
    """Whether *key* spells a position as ``_types._spelled_position`` reads one, which imports this module."""
    return (isinstance(key, int) and not isinstance(key, bool)) or _list_index(key) is not None


def _list_index(segment: Hashable) -> int | None:
    """Return the list index *segment* spells, or ``None`` when it spells none.

    Only the spelling ``str()`` gives an integer is an index — ``0``, ``1``, ``-1`` — so a
    string subscript ``['1']`` reads what the integer subscript ``[1]`` does, and nothing
    else :func:`int` happens to parse does: ``+1``, `` 1``, ``1_0``, ``01``, ``-0`` or a
    non-ASCII digit spell no index. Only text spells one: a pending list op names no element,
    and a dict key the data holds as no text (``0``, a date) is named as itself. The one answer
    for the walk (:func:`_step`) and for the spelling of a path (:func:`_segment_link`), which
    writes an index as the integer.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    if not isinstance(segment, str):
        return None
    try:
        index = int(segment)
    except ValueError:
        return None
    return index if str(index) == segment else None
