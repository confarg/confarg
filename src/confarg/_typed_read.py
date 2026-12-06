# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""What a target's types make of its data: what an expression reads of it, and its numbers.

The merged dict holds such a leaf as it was written, on every channel. An expression reads
it as the object construction will build, wherever one type is certain, so ``RED``, ``red``
and a default's ``Color.RED`` are one member, and a path is a ``Path`` whichever channel set
it. The type at a position is the one the typed merge steps to (:class:`~confarg._typed_merge.TypedAt`),
reading the tag or the spec each node holds.

Dev Notes:
    docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
"""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING, Any, cast

from confarg import _defaults
from confarg._callable import _COMPUTATION_OPENERS
from confarg._merge import ListOp, _is_pin_dict
from confarg._tags import class_named
from confarg._typed_merge import TypedAt, merge_root
from confarg._types import _is_union, _resolve_type, _scalar_read_as, _union_args_no_none
from confarg.exceptions import ConfargWarning, TypeCoercionError, _spell_field_path
from confarg.typedload._coerce import _certain_leaf, _coerce_leaf, _is_registered_leaf, read_as_object
from confarg.typedload._construct import _float_matches_value, _int_matches_value, construct, read_union_leaf

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Sequence

    from confarg._merge import MergeAt, MergeDict
    from confarg.exceptions import FieldPath


class TypedReading:
    """The reading of a configuration of one target type that ``resolve_expressions`` reads its values through.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """

    __slots__ = ("_root",)

    def __init__(self, target: Any) -> None:
        self._root = merge_root(target)

    def __call__(self, data: MergeDict, path: Sequence[Hashable], value: Any) -> Any:
        """Return what an expression reads of *value*, which *data* holds at *path*.

        *path* is named as the data names it, a list element by its position, so each step
        reaches a node *data* holds.
        """
        at: MergeAt = self._root
        node: Any = data
        for segment in path:
            at = at.child(segment, node, None)
            # A list element is named by its position, never by an op.
            node = node[segment] if isinstance(node, dict) else node[int(cast("str", segment))]
        return _read(at, value)


# What a walk's dict reader returns for a dict the walk enters.
_ENTER: Any = object()


def _walk(
    at: MergeAt,
    value: Any,
    path: FieldPath,
    leaf: Callable[[Any, Any, FieldPath], Any],
    whole: Callable[[MergeAt, MergeDict], Any],
) -> Any:
    """Return *value*, held at *path* where the typed merge stands at *at*, each typed leaf replaced by *leaf*.

    The one walk of a target's data by its types, shared by what an expression reads and by
    :func:`type_numbers`. *whole* returns what a dict is replaced by as a whole, or ``_ENTER``
    for the walk to enter it. A container is copied only where something in it was replaced,
    so a reading shares what it leaves alone. A leaf no type is known for is kept.
    """
    if isinstance(value, dict):
        if (replaced := whole(at, value)) is not _ENTER:
            return replaced
        items = {k: _walk(at.child(k, value, None), v, (*path, str(k)), leaf, whole) for k, v in value.items()}
        return value if all(items[k] is v for k, v in value.items()) else items
    if isinstance(value, list):
        elements = [_walk(at.child(str(i), value, None), v, (*path, i), leaf, whole) for i, v in enumerate(value)]
        return value if all(a is b for a, b in zip(elements, value, strict=True)) else elements
    return leaf(at.tp, value, path) if isinstance(at, TypedAt) else value


def _read(at: MergeAt, value: Any) -> Any:
    """Return *value*, held where the typed merge stands at *at*, each leaf read by :func:`_read_leaf`.

    A cast is the value it pins (:func:`_read_cast`), and a dict whose class key builds a
    registered leaf is that leaf (:func:`_read_tagged_leaf`). Any other dict or a list is
    walked, and copied only where a leaf in it was read as an object. Every expression a read
    reaches has resolved, the dependency graph orders it first, so text spelling ``${...}`` is
    the literal an escape resolves to, read as any other text.
    """
    return _walk(at, value, (), lambda ft, leaf, _path: _read_leaf(ft, leaf), _read_whole)


def _read_whole(at: MergeAt, value: MergeDict) -> Any:
    """Return what an expression reads of the dict *value* whole, a cast's value or a tagged leaf; else ``_ENTER``."""
    if _is_pin_dict(value):
        return _read_cast(at.tp if isinstance(at, TypedAt) else Any, value)
    if isinstance(at, TypedAt) and (leaf := _read_tagged_leaf(at.tp, value)) is not value:
        return leaf
    return _ENTER


def type_numbers(target: Any, data: MergeDict) -> MergeDict:
    """Return the resolved *data* of *target* with each number as the ``int`` or ``float`` its field builds.

    Only a native number or a token that spells one is typed, so no other value reaches a
    variant's coercer, constructor or import. A field of a builtin's subclass, alone or picked in
    a union, holds the builtin, as the merged dict does: the value is checked as the builtin
    only. Anything else is kept as written: a value its field refuses, for construction to
    refuse, a cast, which construction pins, and a node no type is known for. Only a container
    holding a number that changed is copied. A number too large for a float warns here, naming
    its path, construction then meeting the infinity.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type
    """
    return _walk(merge_root(target), data, (), _type_number, _numbers_whole)


def _numbers_whole(_at: MergeAt, value: MergeDict) -> Any:
    """Return the dict *value* that :func:`type_numbers` keeps whole, a cast or a pending list op; else ``_ENTER``."""
    return value if _is_pin_dict(value) or any(isinstance(k, ListOp) for k in value) else _ENTER


def _type_number(ft: Any, value: Any, path: FieldPath) -> Any:
    """Return the leaf *value* as the number a field of type *ft* builds of it, or *value* where it builds none.

    The number's type is the builtin the field reads as or, at a union, the builtin the variant
    construction picks reads as. The pick warns of no overflow and raises nothing: construction
    reports what a variant raises, at the value's own position, and the coercion to the builtin
    warns of the overflow.
    """
    if not (_int_matches_value(value) or _float_matches_value(value)):
        return value
    tp = _resolve_type(ft)
    if _is_union(tp) and len(_union_args_no_none(tp)) > 1:
        try:
            picked = read_union_leaf(tp, value)
        except Exception:  # noqa: BLE001  # a variant's coercer or constructor may raise anything (BUG-269)
            return value
        number_type = type(picked) if type(picked) in (int, float) else _scalar_read_as(type(picked))
    else:
        leaf = _certain_leaf(tp)
        number_type = leaf if leaf in (int, float) else _scalar_read_as(leaf)
    if number_type not in (int, float):
        return value
    try:
        return _coerce_leaf(number_type, value, _spell_field_path(path))
    except TypeCoercionError:
        return value


def _read_leaf(ft: Any, value: Any) -> Any:
    """Return what an expression reads of the resolved leaf *value* at a field of type *ft*: the object it builds.

    A union of several variants reads it as the variant construction picks
    (:func:`read_union_leaf`); one type, an optional included, by :func:`read_as_object`, whose
    leaf coercion reads no tag.
    """
    tp = _resolve_type(ft)
    if _is_union(tp) and len(_union_args_no_none(tp)) > 1:
        return read_union_leaf(tp, value)
    return read_as_object(tp, value)


def _read_cast(tp: Any, value: MergeDict) -> Any:
    """Return what an expression reads of the cast *value* at a node of type *tp*: the value construction pins.

    ``{__cast__: int, __value__: '5'}`` reads as ``5`` on every channel, argv and the
    environment storing their casts in the file's form, by :func:`_read_built`.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-cast-reads-as-the-value-it-pins
    """
    return _read_built(tp, value)


def _read_tagged_leaf(tp: Any, value: MergeDict) -> Any:
    """Return what an expression reads of the dict *value* at a node of type *tp*: the leaf its class key builds.

    A class key naming a registered leaf builds it from its fields wherever construction takes
    the tag, at the leaf, a struct it subclasses, a union, an ``Any`` or a Callable alike, so
    *value* reads as what :func:`construct` builds there, as does a class key naming a subclass
    of a registered leaf. *value* reads as written where it names neither, where construction
    refuses it (:func:`_read_built`), and where it holds what construction has yet to compute
    (:func:`_computes`): text spelling ``${...}`` is a literal, resolution having resolved every
    expression the read reaches, which builds as any other text.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    if _defaults.CLASS_KEY not in value or _computes(value):
        return value
    cls = class_named(value[_defaults.CLASS_KEY])
    if cls is None or not any(_is_registered_leaf(c) for c in cls.__mro__):
        return value
    return _read_built(tp, value)


def _read_built(tp: Any, value: MergeDict) -> Any:
    """Return what :func:`construct` builds of the dict *value* at a node of type *tp*, or *value* where it refuses.

    The reading never warns, construction warning of what it builds at the value's own
    position, and a refusal is construction's to report there too.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConfargWarning)
            return construct(tp, value)
    except Exception:  # noqa: BLE001  # a constructor may raise anything (BUG-269); construction reports it
        return value


def _computes(value: Any) -> bool:
    """Return whether *value* holds, at any depth, a ``call:`` or a ``bind:``: a value no reading has.

    A call's result is construction's, which an expression reads none of.
    """
    if isinstance(value, dict):
        return any(k in _COMPUTATION_OPENERS for k in value) or any(_computes(v) for v in value.values())
    if isinstance(value, list):
        return any(_computes(v) for v in value)
    return False
