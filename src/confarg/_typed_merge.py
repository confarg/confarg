# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""The typed reading of the merge: whether a value replaces what lies below or refines it is the type's to say.

The merge itself stays shape-driven (:mod:`confarg._merge`): at each node it asks a
:class:`~confarg._merge.MergeAt` whether a dict is a value of its own, and what a scalar below
a refining dict means. :class:`TypedAt` answers by the type at that node, as construction will
read the value, and steps into a child by the rules the type walk steps by, reading the spec or
the tag the node holds. Where it cannot type a node it falls back to the shape rule.

Dev Notes:
    docs-dev/architecture/design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines
"""

from __future__ import annotations

import dataclasses
import enum
from typing import TYPE_CHECKING, Any, NamedTuple

from confarg import _defaults
from confarg._callable import promote_bare_spec
from confarg._merge import ListOp, MergeAt, MergeDict, _key_spelling
from confarg._naming import UNREADABLE, Named, is_arguments, named_child, named_variant
from confarg._parse_cli import _advance_field_type, _takes_callable_shorthand
from confarg._typedload._coerce import _type_kind, _TypeKind
from confarg._typedload._construct import read_key, reads_as_new_value, tag_reading
from confarg._types import (
    RootKind,
    _dict_kv,
    _fixed_position,
    _fixed_seq_types,
    _resolve_type,
    _root_kind,
    _struct_member_type,
    _union_branches,
)
from confarg.exceptions import ConfargError

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable


def merge_root(target: Any) -> MergeAt:
    """Return where the merge stands at the root of a configuration of type *target*.

    A struct-like target is the root itself; any other is held under the root key; a mixed
    root, a union of a struct and another variant, is either (:class:`_MixedRootAt`).
    """
    target = _resolve_type(target)
    match _root_kind(target):
        case RootKind.WHOLE:
            return _RootAt(target)
        case RootKind.MIXED:
            return _MixedRootAt(target)
        case RootKind.STRUCT:
            return TypedAt(target)


def merge_at(tp: Any) -> MergeAt:
    """Return where the merge stands at a node of type *tp*, the shape rule when *tp* is None."""
    return MergeAt() if tp is None else TypedAt(tp)


class TypedAt(MergeAt):
    """Where the merge stands at a node of a known type.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines
    """

    __slots__ = ("_keeps", "_reading", "tp")

    def __init__(self, tp: Any) -> None:
        super().__init__()
        self.tp = _resolve_type(tp)
        self._reading: _KeyReading | None = None
        self._keeps: _Keeps | None = None

    def replaces(self, override: MergeDict) -> bool:
        """Return whether construction reads *override* as naming what it builds (:func:`reads_as_new_value`)."""
        return reads_as_new_value(override, self.tp)

    def opened(self, below: Any) -> Any:
        """Return a bare string a Callable reads as its spec in the dict form a refining dict merges into.

        An expression is opened too: ``{bind: X}`` with no argument is ``X``, whatever ``X``
        resolves to.
        """
        if isinstance(below, str) and _takes_callable_shorthand(self.tp):
            return promote_bare_spec(below)
        return below

    def child(self, key: Hashable, below: Any, over: Any) -> MergeAt:
        """Return where the merge stands at *key*, read from the spec or the tag *below* and *over* hold."""
        return _child(self.tp, str(key), _node_view(below, over))

    def fixed_length(self) -> Any:
        """Return the fixed tuple or namedtuple every branch of the node is, None where they are not one such type."""
        branches = _union_branches(self.tp)
        first = branches[0] if branches else None
        if first is None or any(b != first for b in branches[1:]) or _fixed_seq_types(first) is None:
            return None
        return first

    def keeps_key_delete(self, key: Any) -> bool:
        """Return whether a delete of *key* is kept after it met a key below, by what the node's branches read.

        A fixed-length node keeps every one; a dict, or a union with a dict variant, or one of
        several variants a struct is among, keeps a delete of each key it may read as data:
        the dict's key stays gone, and the struct match still counts it. A delete of a key a
        union reads as naming what it builds, its tag or a ``call:``, is spent: the tag is no
        data, so a deleted tag removes the choice it made and nothing more.

        Dev Notes:
            docs-dev/architecture/design-decisions/a-key-delete-keeps-a-unions-variant.md#a-key-delete-keeps-a-unions-variant
        """
        if self._keeps is None:
            self._keeps = _keeps(self.tp, fixed=self.fixed_length() is not None)
        keeps = self._keeps
        if keeps is _Keeps.NONE:
            return False
        if keeps is _Keeps.DATA_KEYS and not isinstance(key, ListOp):
            return not reads_as_new_value({key: ""}, self.tp)
        return True

    def key_identity(self, key: Any) -> Any:
        """Return what *key* is to the node's type, so two keys with one identity are one key.

        A dict's key is the key type construction coerces it to, a fixed-length sequence's the
        position it names (:func:`~confarg._types._fixed_position`); a key neither reads, and
        any key of a node whose branches disagree on how to read one, is its spelling
        (:func:`~confarg._merge._key_spelling`).

        Dev Notes:
            docs-dev/architecture/pipeline/deep-merge.md#which-keys-are-one-key
        """
        if isinstance(key, ListOp):
            return key
        if self._reading is None:
            self._reading = _key_reading(self.tp)
        reading = self._reading
        if reading.kind is _KeyKind.KEY:
            try:
                value = read_key(reading.tp, key, ())
                hash(value)
            except (ConfargError, TypeError, ValueError):
                return _key_spelling(key)
            return (_KeyKind.KEY, value)
        if reading.kind is _KeyKind.POSITION and (position := _fixed_position(reading.tp, key)) is not None:
            return (_KeyKind.POSITION, position)
        return _key_spelling(key)


class _Keeps(enum.Enum):
    """Which key deletes a node keeps after they met a key below (:meth:`TypedAt.keeps_key_delete`)."""

    NONE = enum.auto()
    ALL = enum.auto()
    DATA_KEYS = enum.auto()


def _keeps(tp: Any, *, fixed: bool) -> _Keeps:
    """Return which key deletes a node of type *tp* keeps: all at a fixed-length node or a dict, else its data keys'.

    A struct, and a union where a dict or a struct is among the variants, keeps those of the
    keys it reads as data: an instance default below holds the field too, and a union's struct
    match reads the keys the sources wrote. Its class key's delete is spent.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-dicts-deleted-key-stays-gone
    """
    kinds = {_type_kind(b) for b in _union_branches(tp)}
    if fixed or kinds == {_TypeKind.DICT}:
        return _Keeps.ALL
    if kinds & {_TypeKind.DICT, _TypeKind.STRUCT}:
        return _Keeps.DATA_KEYS
    return _Keeps.NONE


class _KeyKind(enum.Enum):
    """What a node reads its keys by."""

    KEY = enum.auto()
    POSITION = enum.auto()
    SPELLING = enum.auto()


class _KeyReading(NamedTuple):
    """How a node reads its keys: its kind, and the key type or the fixed-length type it reads them by."""

    kind: _KeyKind
    tp: Any = None


_BY_SPELLING = _KeyReading(_KeyKind.SPELLING)


def _key_reading(tp: Any) -> _KeyReading:
    """Return how a node of type *tp* reads its keys: as every branch reads them, by spelling where they disagree."""
    try:
        readings = [_branch_key_reading(b) for b in _union_branches(tp)]
    except UNREADABLE:
        return _BY_SPELLING
    first = readings[0] if readings else _BY_SPELLING
    return first if all(r == first for r in readings[1:]) else _BY_SPELLING


def _branch_key_reading(tp: Any) -> _KeyReading:
    """Return how one non-union type reads its keys: a dict by a key type, a fixed-length sequence by position."""
    if _type_kind(tp) is _TypeKind.DICT:
        kt = _resolve_type(_dict_kv(tp)[0])
        return _BY_SPELLING if _type_kind(kt) is _TypeKind.ANY else _KeyReading(_KeyKind.KEY, kt)
    if _fixed_seq_types(tp) is not None:
        return _KeyReading(_KeyKind.POSITION, tp)
    return _BY_SPELLING


class _RootAt(MergeAt):
    """Where the merge stands at the root of a target that is no struct, which the root key holds."""

    __slots__ = ("tp",)

    def __init__(self, tp: Any) -> None:
        super().__init__()
        self.tp = tp

    def replaces(self, override: MergeDict) -> bool:  # noqa: ARG002  # the root key's holder is no value
        """Return False: the dict holding the root key is no value of the target's."""
        return False

    def child(self, key: Hashable, below: Any, over: Any) -> MergeAt:  # noqa: ARG002  # the root key only
        """Return the target's node under the root key, the shape rule elsewhere."""
        return TypedAt(self.tp) if key == _defaults.ROOT_KEY else MergeAt()


class _MixedRootAt(TypedAt):
    """Where the merge stands at the root of a union of a struct and another variant: its fields, or the root key.

    The root key holds the whole value, which a struct variant's fields replace, as a field's
    subkey replaces a whole value written before it, and which replaces them in turn: within a
    source the last written wins, across layers the higher one. The locals namespace stands
    beside either.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-mixed-root-is-set-whole-or-by-field
    """

    __slots__ = ()

    def child(self, key: Hashable, below: Any, over: Any) -> MergeAt:
        """Return the whole value's node under the root key, else a field's as the struct-like root types it."""
        return TypedAt(self.tp) if key == _defaults.ROOT_KEY else super().child(key, below, over)

    def left_beside(self, node: MergeDict, keys: Iterable[Any]) -> MergeDict:
        """Return *node* without its fields where *keys* holds the root key, without the root key where a field.

        An op stands beside either, as the locals do: it is no field, and the default layer
        refuses it at the top of the root whichever layer wrote it.
        """
        written = {k for k in keys if k not in _defaults.LOCALS_KEYS and not isinstance(k, ListOp)}
        if not written:
            return node
        whole = _defaults.ROOT_KEY in written

        def stays(key: Any) -> bool:
            if whole:
                return key == _defaults.ROOT_KEY or key in _defaults.LOCALS_KEYS or isinstance(key, ListOp)
            return key != _defaults.ROOT_KEY

        return node if all(stays(k) for k in node) else {k: v for k, v in node.items() if stays(k)}


class _ArgsAt(MergeAt):
    """Where the merge stands at the ``args`` of a target: a mapping typed by the target's parameters."""

    __slots__ = ("params",)

    def __init__(self, params: dict[str, Any]) -> None:
        super().__init__()
        self.params = params

    def replaces(self, override: MergeDict) -> bool:  # noqa: ARG002  # its keys are parameter names
        """Return False: the mapping's keys are the target's parameters, never an opener."""
        return False

    def child(self, key: Hashable, below: Any, over: Any) -> MergeAt:  # noqa: ARG002  # one parameter each
        """Return the node of the parameter *key*: ``Any`` for one no annotation types, as construction reads it.

        Dev Notes:
            docs-dev/architecture/callables.md#an-argument-dumps-as-its-parameter-is-typed
        """
        return TypedAt(self.params.get(str(key), Any))


def _node_view(below: Any, over: Any) -> MergeDict:
    """The keys of a node that say what it is: *over*'s, and *below*'s where *over* is silent."""
    out: MergeDict = dict(below) if isinstance(below, dict) else {}
    if isinstance(over, dict):
        out.update(over)
    return out


def _child(tp: Any, key: str, node: MergeDict) -> MergeAt:
    """Return where the merge stands at *key* of a node of type *tp* holding *node*.

    What the node names types the key (:func:`~confarg._naming.named_child`); a node naming
    nothing is typed by *tp* alone.
    """
    answer = named_child(tp, key, node)
    if answer is Named.NOTHING:
        return _unnamed_child(tp, key, node)
    if isinstance(answer, Named):
        return MergeAt()
    if is_arguments(answer):
        return _ArgsAt({f.name: f.type for f in dataclasses.fields(answer)})
    return TypedAt(answer)


def _unnamed_child(tp: Any, key: str, node: MergeDict) -> MergeAt:
    """Return where the merge stands at *key* of a node of type *tp* whose *node* names nothing that types it."""
    match _type_kind(tp):
        case _TypeKind.CALLABLE:
            return MergeAt()
        case _TypeKind.ANY:
            return TypedAt(Any)
        case _TypeKind.UNION:
            return _union_child(tp, key, node)
        case _TypeKind.STRUCT | _TypeKind.TAGGABLE_LEAF:
            # A class key naming no subclass types nothing; no class key, the struct itself.
            if _defaults.CLASS_KEY in node:
                return MergeAt()
            return _member(tp, key)
        case _:
            return merge_at(_advance_field_type(tp, key))


def _member(cls: Any, key: str) -> MergeAt:
    """Return the node of the member *key* of the class *cls*, the shape rule when it names nothing."""
    try:
        return merge_at(_struct_member_type(cls, key))
    except UNREADABLE:
        return MergeAt()


def _union_child(tp: Any, key: str, node: MergeDict) -> MergeAt:
    """Return the node at *key* of a union: the named variant's, else what every member knowing *key* agrees on."""
    members = _union_branches(tp)
    if len(members) == 1:
        return _child(members[0], key, node)
    variant = named_variant(tp, node)
    if variant is not None:
        return _child(variant, key, node)
    if _defaults.CLASS_KEY in node and tag_reading(tp).is_the_tag:
        return MergeAt()
    found = [at for m in members if isinstance(at := _child(m, key, node), TypedAt)]
    return found[0] if found and all(at.tp == found[0].tp for at in found[1:]) else MergeAt()
