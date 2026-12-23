# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Lay a target's field defaults under a merged dict, as the base layer every source patches.

``build()``, ``resolve()`` and ``from_dict()`` lay the defaults a class declares as values
below the data they are given, through the merge's own combiner, so a pending list op or
index patch applies over a default as it would over a lower file holding it, and an
expression reads a default nobody set. A default nobody touched is recorded and taken out
again once expressions are resolved: construction applies it.

No layer lies below the defaults, so a pending op where no default is laid is applied over
nothing, wherever the type says the node is a list: an expression then reads the list
construction builds. A patch over an expression is left as the merge carried it, the
expression its base, and settles once resolution has resolved it (:func:`settle_pending`).

Dev Notes:
    docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer
"""

from __future__ import annotations

import dataclasses
import enum
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from confarg import _defaults
from confarg._depth import MAX_DEPTH
from confarg._dictexpr._expressions import contains_expression, escape_expressions
from confarg._listops import ListOp, _copied_if_changed, _holds_list_ops, _index_keys_over_nothing
from confarg._merge import (
    _MET_DELETE,
    _SET_DELETE,
    _SHAPE,
    DICT_DELETE,
    MergeAt,
    _apply_list_ops,
    _delete_indices,
    _DeleteSentinel,
    _is_pin_dict,
    _merge_existing_value,
    _replace_base,
    _replaces_what_lies_below,
    _unset_positions,
    _unsets_a_position,
)
from confarg._naming import _tag_bindings
from confarg._parse_cli import _locals_keys
from confarg._serialize import _class_path, _held_attribute, _serialize_leaf, struct_written_as
from confarg._typed_merge import TypedAt, merge_at, merge_root
from confarg._typedload._coerce import _registered_leaf_of, _type_kind, _TypeKind
from confarg._typedload._construct import _UNSET as _UNSET_POSITION
from confarg._typedload._construct import (
    MadeDefault,
    MadeMembers,
    TagReading,
    _is_typed_call,
    builds_from_nothing,
    construct,
    read_key,
    reads_as_new_value,
    spec_reading_variant,
    struct_variant_matched_before_resolution,
    tag_reading,
    unset_position,
)
from confarg._typedload._holding import _find_variant_type
from confarg._typedload._phase import two_phase
from confarg._types import (
    RootKind,
    _class_of,
    _demands_tag,
    _dict_kv,
    _elem_type,
    _fixed_position,
    _fixed_seq_types,
    _is_made_default,
    _is_seq_variant,
    _is_struct,
    _position_key,
    _position_type,
    _resolve_type,
    _root_kind,
    _spell_type,
    _spelled_position,
    _struct_default_makers,
    _struct_fields,
    _struct_required,
    _union_branches,
    _union_has_seq_variant,
)
from confarg.exceptions import ConfargError, TypeCoercionError, _spell_field_path

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Iterator, Sequence

    from confarg._dictexpr._expressions import Settler
    from confarg._merge import MergeDict
    from confarg.exceptions import MissingReferenceError

#: A position in the data, one segment per step: a dict key as the data holds it (a pending
#: op's marker included) or a list index.
DataPath = tuple["Hashable", ...]

# A default that is not laid: anything but a leaf value, a tuple of them, or None.
_NOT_LAID: Any = object()

# What reading a class's fields or defaults may raise; such a class is left to construction.
_INTROSPECTION_ERRORS = (ValueError, TypeError, NameError, AttributeError)

_SEQUENCE_KINDS = frozenset(
    {_TypeKind.LIST, _TypeKind.SET, _TypeKind.FROZENSET, _TypeKind.TUPLE, _TypeKind.NAMEDTUPLE},
)


class Undecided(NamedTuple):
    """A union's dict whose struct match picked no variant or several, no expression standing in its way.

    Construction will refuse it, or build it only by trying each struct; nothing is laid below it.
    """

    path: DataPath
    tp: Any
    node: MergeDict


class LaidDefaults(NamedTuple):
    """The data with the defaults laid under it, where it holds a default nobody touched, and its undecided unions.

    *made* holds, at each untouched path whose default a ``default_factory`` made, what
    construction takes there instead of making it again (:func:`drop_untouched`). *met_deletes*
    are the paths of the key deletes that removed a key or a position of a laid default.
    *undecided* is the run's one record of the undecided unions, and *counted_deletes* of the
    met key deletes a union's struct match counted, which construction counts again:
    :func:`settle_pending` keeps both up to date as resolution settles nodes, :func:`refusal_below`
    reads the first and :func:`drop_untouched` the second.
    """

    data: MergeDict
    untouched: tuple[DataPath, ...]
    made: dict[DataPath, MadeDefault]
    met_deletes: tuple[DataPath, ...]
    undecided: list[Undecided]
    counted_deletes: list[DataPath]


@dataclasses.dataclass
class _Walk:
    """What one laying walk carries: its mode, and the paths, made defaults and unions it records.

    *defaults* holds each field's default by its class and path, made once however often the
    walk passes it, as when it walks a root again over nothing (:func:`lay_defaults`).
    """

    for_resolution: bool
    untouched: list[DataPath] = dataclasses.field(default_factory=list)
    made: dict[DataPath, MadeDefault] = dataclasses.field(default_factory=dict)
    met_deletes: list[DataPath] = dataclasses.field(default_factory=list)
    undecided: list[Undecided] = dataclasses.field(default_factory=list)
    counted_deletes: list[DataPath] = dataclasses.field(default_factory=list)
    defaults: dict[tuple[Any, DataPath], _Default] = dataclasses.field(default_factory=dict)

    def default_at(self, cls: Any, path: DataPath, make: Callable[[], Any] | None, ft: Any) -> _Default:
        """Return the default *make* gives the field of *cls* at *path*, made once per walk."""
        key = (cls, path)
        if key not in self.defaults:
            self.defaults[key] = _Default(make, ft, self)
        return self.defaults[key]


def lay_defaults(target: Any, data: MergeDict, *, for_resolution: bool) -> LaidDefaults:
    """Lay *target*'s field defaults under *data*, never mutating it.

    A field the data holds is combined with its default where the default is a list base
    and the data a patch over it (:func:`~confarg._merge._merge_existing_value`); with
    *for_resolution*, a field the data omits gets its default, recorded as untouched, so
    an expression can read it, and a default string is laid escaped, so resolution gives
    the class's text back. Without it (``from_dict()``, which resolves nothing), only the
    patches are combined.

    A key delete no layer met is met by none here either, so it deletes nothing: it is
    dropped, and so is a dict it alone filled, before any default is laid where it stood
    (:func:`_kept`). Below a sequence, a bare delete at an index is left for construction to
    refuse, and a namedtuple field's beside a base is left as it is.

    A root *data* holds whole (:meth:`~confarg._types.RootKind.held_whole`), a non-struct one
    or a mixed one set whole, gets its value's defaults under ``__root__`` and no field's
    beside it; a mixed root set by field gets its fields', as a struct root does.

    Raises:
        TypeCoercionError: If *data* holds an op at its top and *target* is no struct root
            (:func:`_refuse_an_op_at_a_whole_root`).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-mixed-root-is-set-whole-or-by-field
    """
    walk = _Walk(for_resolution)
    target = _resolve_type(target)
    _refuse_an_op_at_a_whole_root(target, data)
    if not _root_kind(target).held_whole(data):
        laid = _node(target, data, (), walk)
        if laid is _PRUNED:
            laid = _node(target, {}, (), walk)
    elif _defaults.ROOT_KEY in data:
        root = _node(target, data[_defaults.ROOT_KEY], (_defaults.ROOT_KEY,), walk)
        if root is _PRUNED:
            laid = {k: v for k, v in data.items() if k != _defaults.ROOT_KEY}
        else:
            laid = data if root is data[_defaults.ROOT_KEY] else {**data, _defaults.ROOT_KEY: root}
        laid = _with_namespaces_applied(laid, _locals_keys(target), ())
    else:
        laid = data
    return LaidDefaults(
        laid,
        tuple(walk.untouched),
        walk.made,
        tuple(walk.met_deletes),
        walk.undecided,
        walk.counted_deletes,
    )


def refusal_below(laid: LaidDefaults, miss: MissingReferenceError) -> ConfargError | None:
    """Return what construction refuses at the undecided union *miss* reached below, None where there is none.

    A reference below a union whose struct match decided nothing misses the defaults no
    variant laid, before construction has refused the union: the refusal, the one it raises
    without the reference, is the cause to report. Construction's dry pass finds it, calling
    no constructor; a union it builds after all, by trying each struct, refuses nothing.

    The path the reference reached is named as the data names it where resolution missed
    (``MissingReferenceError.parts``), the way a recorded union's path is, so ``items[-1]``
    of a one-item list reaches ``items.0``, an expression's list once it resolved included.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-reference-below-an-undecided-union-reports-its-refusal
    """
    reached = tuple(str(p) for p in miss.parts)
    below = [u for u in laid.undecided if reached[: len(spelled := _segments(u.path))] == spelled]
    if not below:
        return None
    undecided = below[0]
    where = [s for s in undecided.path if not isinstance(s, ListOp)]
    if where[:1] == [_defaults.ROOT_KEY]:
        where = where[1:]
    field_path = tuple(s if isinstance(s, int) else str(s) for s in where)
    tp, node = undecided.tp, undecided.node
    try:
        two_phase(lambda: construct(tp, node, path=field_path), _spell_type(tp), real=False)
    except ConfargError as refusal:
        return refusal
    return None


def _segments(path: DataPath) -> tuple[str, ...]:
    """Spell a data path as a reference reaching it does, segment by segment: the pending ops left out."""
    return tuple(str(s) for s in path if not isinstance(s, ListOp))


def settle_pending(target: Any, laid: LaidDefaults) -> Settler:
    """Return what resolution settles a node of pending ops into, for data of type *target*.

    A node carrying a base, most often an expression the merge kept below a patch over it,
    combines the base resolution resolved with the patch, by the merge's own combiner, as a
    lower layer holding the value would have (:func:`~confarg._merge._merge_existing_value`).
    A dict the base resolved to was written, so a key delete it did not meet leaves it set
    (``_SET_DELETE``), as over a lower file's dict.
    What is left pending then, and a node of ops an expression stood in, is applied over
    nothing as before resolution. A node the type cannot read is left as it is.

    Each settle replaces what *laid* records below the node, its undecided unions and its
    counted deletes, by what its own walk records there, so the record holds them as the data
    finally does: an outer node settles after the inner ones, over what they became.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-reference-below-an-undecided-union-reports-its-refusal
    """
    root = merge_root(target)
    undecided, counted = laid.undecided, laid.counted_deletes
    walk = _Walk(for_resolution=False, undecided=undecided, counted_deletes=counted)

    def settle(data: MergeDict, path: Sequence[Hashable], node: MergeDict) -> Any:
        at = _at_path(root, data, path)
        where = _data_path(data, path)
        spelled = _spelled(tuple(path))
        if ListOp.BASE in node and not contains_expression(node[ListOp.BASE]):
            base = node[ListOp.BASE]
            rest = {k: v for k, v in node.items() if k is not ListOp.BASE}
            settled: Any = _merge_existing_value(base, rest, spelled, at) if rest else base
        else:
            settled = node
        tp = at.tp if isinstance(at, TypedAt) else Any
        undecided[:] = [u for u in undecided if u.path[: len(where)] != where]
        counted[:] = [p for p in counted if p[: len(where)] != where]
        laid = _node(tp, settled, where, walk)
        return settled if laid is _PRUNED else laid

    return settle


def _data_path(data: MergeDict, path: Sequence[Hashable]) -> DataPath:
    """Return a position resolution names, a list element by its position's text, as the laying walk names it."""
    where: list[Hashable] = []
    node: Any = data
    for part in path:
        step = int(cast("str", part)) if isinstance(node, list) else part
        where.append(step)
        node = node[step] if isinstance(node, dict | list) else None
    return tuple(where)


def _at_path(root: MergeAt, data: MergeDict, path: Sequence[Hashable]) -> MergeAt:
    """Return where the merge stands at *path* of *data*, each node read as the data holds it.

    An op's own key names no field: an item it holds is typed as an element of the list.
    """
    at, node = root, data
    for part in path:
        child = node.get(part) if isinstance(node, dict) else None
        if not isinstance(part, ListOp):
            at = at.child(part, node, None)
        node = child
    return at


def drop_untouched(data: MergeDict, laid: LaidDefaults, *, for_construction: bool) -> MergeDict:
    """Return *data* without the untouched defaults :func:`lay_defaults` recorded, never mutating it.

    Resolution rewrites only expression strings, so every recorded path still leads where
    it did. Construction applies those defaults itself, as the class's own objects; with
    *for_construction*, a default a ``default_factory`` made is left in their place, which
    construction takes whole (:class:`~confarg._typedload._construct.MadeDefault`), so the
    field holds the object a reference read. Without it (``resolve()``), each delete that
    met a laid default is put back where it stood, so the dict reads back as the same build.
    Either way, each delete a union's struct match counted is put back met, which the layer
    took out so that resolution never reads it: construction's match counts it again. Where
    a made default stands in its place for construction, the default is left, marked as
    standing at a delete, so the match counts its key and the factory is not run again.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#untouched-defaults-are-taken-out-again
        docs-dev/architecture/design-decisions/a-key-delete-keeps-a-unions-variant.md#how-each-stage-carries-it
    """
    made = laid.made if for_construction else {}
    for path in laid.untouched:
        data = _at(data, path, made.get(path, _REMOVED))
    for path in laid.counted_deletes:
        data = _at(data, path, made[path].at_a_delete() if path in made else _MET_DELETE)
    if not for_construction:
        for path in laid.met_deletes:
            data = _at(data, path, DICT_DELETE)
    return data


# What :func:`_at` puts where the value goes.
_REMOVED: Any = object()


def _at(node: Any, path: DataPath, value: Any) -> Any:
    """Return *node* with *value* at what *path* reaches, removed for ``_REMOVED``, copying the containers along it.

    A path that leads nowhere leaves *node* as it is.
    """
    head, *rest = path
    if isinstance(node, dict):
        if not rest:
            if value is _REMOVED:
                return {k: v for k, v in node.items() if k != head} if head in node else node
            return {**node, head: value}
        if head not in node:
            return node
        return {**node, head: _at(node[head], tuple(rest), value)}
    if isinstance(node, list) and isinstance(head, int) and 0 <= head < len(node) and rest:
        copy = list(node)
        copy[head] = _at(node[head], tuple(rest), value)
        return copy
    return node


def _spelled(path: DataPath) -> str:
    """Spell a data path as a message names it: the root key and the pending ops left out."""
    segments = [s for s in path if not isinstance(s, ListOp)]
    if segments[:1] == [_defaults.ROOT_KEY]:
        segments = segments[1:]
    return _spell_field_path(tuple(str(s) if not isinstance(s, int) else s for s in segments))


def _node(tp: Any, node: Any, path: DataPath, walk: _Walk) -> Any:  # noqa: PLR0911  # one return per kind
    """Lay the defaults below *node*, which the data holds where the type is *tp*.

    ``_PRUNED`` when *node* is a dict its unmet deletes alone filled (:func:`_kept`).
    """
    tp = _resolve_type(tp)
    if not isinstance(node, dict | list) or _is_pin_dict(node) or _carries_an_expression(node):
        return node
    if _is_typed_call(node, tp):
        return _untyped(node)
    kind = _type_kind(tp)
    if kind is _TypeKind.STRUCT:
        cls = _struct_built_from(tp, node) if isinstance(node, dict) else None
        return _untyped(node) if cls is None else _struct(cls, node, path, walk)
    if kind is _TypeKind.UNION:
        return _union(tp, node, path, walk)
    if kind in _SEQUENCE_KINDS:
        return _sequence(tp, node, path, walk)
    if kind is _TypeKind.DICT and isinstance(node, dict):
        _, vt = _dict_kv(tp)
        return _kept(node, {k: v if isinstance(k, ListOp) else _node(vt, v, (*path, k), walk) for k, v in node.items()})
    return _untyped(node)


# What a node holding nothing but key deletes no layer met reads as: no node at all.
_PRUNED: Any = object()

# The ops whose value says what the list is, rather than what goes in it.
_STRUCTURAL_OPS = (ListOp.BASE, ListOp.DELETE, ListOp.DELETE_AFTER)


def _carries_an_expression(node: Any) -> bool:
    """Whether *node* is a node of ops one of whose structural values is an expression.

    Most often the base the merge carried below a patch over an expression: what lies below
    the patch is unknown until resolution resolves it, so no default is laid there and the
    ops wait for it (:func:`settle_pending`).

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value
    """
    return isinstance(node, dict) and any(op in node and contains_expression(node[op]) for op in _STRUCTURAL_OPS)


def _over_nothing(node: MergeDict, spelled: str, at: MergeAt) -> list[Any] | None:
    """Return the list the pending ops *node* holds make over what they carry or nothing, None if none.

    No layer lies below the defaults, so construction would build this list: an append, a
    base and its patch, and the deletes beside them. A delete with nothing to delete from is
    left for construction to refuse, and so is a node holding no op.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-pending-list-op-is-read-as-its-list
    """
    if ListOp.BASE not in node and ListOp.APPEND not in node:
        return None
    base = _replace_base(node, spelled) if ListOp.BASE in node else []
    return _apply_list_ops(base, node, spelled, at)


def _index_keyed(node: MergeDict) -> list[Any] | None:
    """Return the list an index-keyed dict with no gap spells, None for any other dict.

    Construction reads ``{"0": a, "1": b}`` as ``[a, b]``; one with a gap, a key no index
    spells or a bare delete is construction's to read or refuse.
    """
    if not node or any(isinstance(v, _DeleteSentinel) for v in node.values()):
        return None
    indices = {_spelled_position(k): v for k, v in node.items()}
    if set(indices) != set(range(len(node))):
        return None
    return [indices[i] for i in range(len(node))]


def _with_namespaces_applied(node: MergeDict, keys: Sequence[str], path: DataPath) -> MergeDict:
    """Return *node* with the pending ops below each local-variables namespace it holds applied over nothing.

    A local has no annotation, and an op only ever makes a list, so no type is needed to read
    one as the list it makes; nothing builds a namespace, so nothing else would.

    Dev Notes:
        docs-dev/architecture/locals.md#a-list-op-in-a-namespace-is-its-list
    """
    out = {k: _untyped_lists(v, (*path, k)) if k in keys else v for k, v in node.items()}
    return _copied_if_changed(node, out)


def _untyped_lists(value: Any, path: DataPath) -> Any:
    """Return *value* with each node of pending ops applied over nothing, at any depth, by the shape rule."""
    if isinstance(value, list):
        return _copied_if_changed(value, [_untyped_lists(v, (*path, i)) for i, v in enumerate(value)])
    if not isinstance(value, dict):
        return value
    if _holds_list_ops(value) and not _carries_an_expression(value):
        applied = _over_nothing(value, _spelled(path), _SHAPE)
        if applied is not None:
            return [_untyped_lists(v, (*path, i)) for i, v in enumerate(applied)]
    return _copied_if_changed(value, {k: _untyped_lists(v, (*path, k)) for k, v in value.items()})


def _is_gone(value: Any) -> bool:
    """Whether *value* is a key delete no layer met, or a dict holding nothing but such deletes."""
    return isinstance(value, _DeleteSentinel) or value is _PRUNED


def _kept(original: MergeDict, rebuilt: MergeDict) -> Any:
    """Return *rebuilt* without the keys whose value :func:`_is_gone`, ``_PRUNED`` if that empties it.

    A dict the data held empty stays: it was written so, not filled by a delete. So does one
    whose delete removed a key a layer set (``_MET_DELETE``), or met none in a dict a layer
    set (``_SET_DELETE``): a layer set the dict.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-delete-meets-the-defaults-last
    """
    kept = {k: v for k, v in rebuilt.items() if not _is_gone(v)}
    if original and not kept and not any(v is _MET_DELETE or v is _SET_DELETE for v in rebuilt.values()):
        return _PRUNED
    return _copied_if_changed(original, kept)


def _untyped(node: Any) -> Any:
    """Drop the unmet key deletes below a node no type settles, as :func:`_kept` does, at every depth."""
    if not isinstance(node, dict):
        return node
    return _kept(node, {k: _untyped(v) for k, v in node.items()})


def _struct_built_from(tp: Any, node: MergeDict) -> Any:
    """Return the class construction builds *node* as at a field of struct type *tp*, None if unsure.

    Mirrors ``_construct_struct_dispatch``: the class key names the class, and with none a
    struct that demands one is refused, so nothing is laid below a node construction would
    not build as one class.
    """
    try:
        if _defaults.CLASS_KEY in node:
            bound = _tag_bindings(node[_defaults.CLASS_KEY], [tp])
            return bound[0] if bound else None
        return None if _demands_tag(tp) else tp
    except _INTROSPECTION_ERRORS:
        return None


def _union(tp: Any, node: Any, path: DataPath, walk: _Walk) -> Any:
    """Lay defaults below a union-typed node where one variant is certain, asked in construction's order.

    The only variant; a sequence variant taking a node of list ops; the struct a class key
    selects; else, unless a variant reads the node as a callable spec, the struct variant
    construction's struct match picks, over the node with its unmet deletes dropped, as
    construction reads it (:func:`~confarg._typedload._construct.struct_variant_matched_before_resolution`).
    A met delete is a key the match counts: it is taken out of the node, and recorded to be
    put back for construction (:func:`drop_untouched`).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid
        docs-dev/architecture/design-decisions/a-key-delete-keeps-a-unions-variant.md#how-each-stage-carries-it
    """
    variants = _union_branches(tp)
    if len(variants) == 1:
        return _node(variants[0], node, path, walk)
    if _holds_list_ops(node):
        sequence = _sequence_taking_ops(variants)
        if sequence is not None:
            return _sequence(sequence, node, path, walk)
    if not isinstance(node, dict):
        return _untyped(node)
    if _defaults.CLASS_KEY in node:
        return _tagged_variant(tp, variants, node, path, walk)
    kept = _untyped(node)
    if kept is _PRUNED or spec_reading_variant(tp, kept) is not None:
        return kept
    counted = {k: v for k, v in node.items() if v is _MET_DELETE}
    walk.counted_deletes.extend((*path, k) for k in counted)
    return _matched_variant(tp, kept, path, walk, {**kept, **counted})


def _matched_variant(tp: Any, node: MergeDict, path: DataPath, walk: _Walk, read: MergeDict) -> Any:
    """Lay the defaults of the struct variant the struct match picks for *node*; record it where it picks none.

    The match reads *read*, *node* with the met deletes it counts. A node no expression stands
    in is recorded as undecided, as construction reads it, for a reference missing below it to
    report construction's refusal there (:func:`refusal_below`).
    """
    try:
        match = struct_variant_matched_before_resolution(tp, read)
    except _INTROSPECTION_ERRORS:
        return node
    if match.variant is not None:
        return _struct(match.variant, node, path, walk)
    if not match.deferred and not _holds_an_expression(node):
        walk.undecided.append(Undecided(path, tp, read))
    return node


def _holds_an_expression(value: Any) -> bool:
    """Whether *value*, or anything at any depth below it, is a string resolution would rewrite."""
    if isinstance(value, dict):
        return any(_holds_an_expression(v) for v in value.values())
    if isinstance(value, list):
        return any(_holds_an_expression(v) for v in value)
    return contains_expression(value)


def _tagged_variant(tp: Any, variants: list[Any], node: MergeDict, path: DataPath, walk: _Walk) -> Any:
    """Lay the defaults of the struct variant the class key *node* holds selects, nothing where none is certain."""
    if tag_reading(tp) is not TagReading.SELECTS:
        return _untyped(node)
    # A generic parameterized apiece (Box[int] | Box[str]) matches once per binding, which only
    # construction picks, by the value: no binding is certain.
    matching = _tag_bindings(node[_defaults.CLASS_KEY], filter(_is_struct, variants))
    return _struct(matching[0], node, path, walk) if len(matching) == 1 else _untyped(node)


def _sequence_taking_ops(variants: list[Any]) -> Any:
    """Return the sequence type a union's variants build a node of list ops as, None where none is certain.

    Only a sequence variant takes a list op, and construction builds the list there; where
    each is variable-length, the list the ops make is the same whichever builds it, typed by
    the element type they share, untyped where they differ. A fixed-length variant has no
    length to grow, so a node it may take is construction's.
    """
    sequences = [v for v in variants if _type_kind(v) in _SEQUENCE_KINDS]
    if not sequences or any(_fixed_seq_types(v) is not None for v in sequences):
        return None
    elements = {_elem_type(v) for v in sequences}
    return sequences[0] if len(elements) == 1 else list[Any]


def _struct(cls: Any, node: MergeDict, path: DataPath, walk: _Walk) -> Any:
    """Lay the defaults *cls* declares at its fields under *node*.

    A field holding only an unmet key delete reads as one the data omits; ``_PRUNED`` when
    every key of *node* is such a field, before any default is laid (:func:`_kept`).
    """
    try:
        fields = _struct_fields(cls)
        defaults = _struct_default_makers(cls)
        required = _struct_required(cls)
    except _INTROSPECTION_ERRORS:
        return _untyped(node)
    given = {name: walk.default_at(cls, (*path, name), defaults.get(name), ft) for name, ft in fields.items()}
    held = {
        name: _held(node[name], ft, given[name], (*path, name), walk) for name, ft in fields.items() if name in node
    }
    kept = _kept(node, {**node, **held})
    if kept is _PRUNED:
        return kept
    out = _with_namespaces_applied(dict(kept), _namespace_keys(cls), path)
    for name, ft in fields.items():
        fpath = (*path, name)
        if name in out or not walk.for_resolution:
            continue
        default = given[name]
        if default.laid is not _NOT_LAID:
            out[name] = default.laid
            walk.untouched.append(fpath)
            if _is_made_default(cls, name):
                walk.made[fpath] = MadeDefault(default.value)
        elif default.value is not _NOT_LAID and _is_made_default(cls, name):
            # Made but not laid (a value no file writes in it): construction takes it all the same.
            walk.untouched.append(fpath)
            walk.made[fpath] = MadeDefault(default.value)
        elif name in required and builds_from_nothing(ft):
            # Construction builds such a field from {}: its class's defaults are what it will hold.
            inner = _Walk(for_resolution=True)
            out[name] = _struct(_resolve_type(ft), {}, fpath, inner)
            walk.untouched.append(fpath)
            if made := {p[-1]: m for p, m in inner.made.items() if p[:-1] == fpath}:
                walk.made[fpath] = MadeMembers(made)
    return _copied_if_changed(node, out)


class _Default:
    """A member's default, made the first time it is asked for: a ``default_factory`` is called once at most.

    *value* is the object the class gives, *laid* its merged form, ``_NOT_LAID`` where there is
    none, it is not laid (:func:`_merged_form`), or the factory raised: construction then calls
    it and reports what it raises.
    """

    __slots__ = ("_ft", "_make", "_value", "_walk")

    def __init__(self, make: Callable[[], Any] | None, ft: Any, walk: _Walk) -> None:
        self._make, self._ft, self._walk = make, ft, walk
        self._value: Any = _UNMADE

    @property
    def value(self) -> Any:
        """The default as the class gives it, ``_NOT_LAID`` where it has none or making it raised."""
        if self._value is _UNMADE:
            self._value = _NOT_LAID
            if self._make is not None:
                try:
                    self._value = self._make()
                except Exception:  # noqa: BLE001  # construction calls it again, and reports it
                    self._value = _NOT_LAID
        return self._value

    @property
    def laid(self) -> Any:
        """The default in its merged form, ``_NOT_LAID`` where it is not laid."""
        return _plain(self.form)

    @property
    def form(self) -> Any:
        """The default as :attr:`laid`, each set in it held as :class:`_SetItems`."""
        value = self.value
        return _NOT_LAID if value is _NOT_LAID else _merged_form(value, self._ft, self._walk)


class _SetItems(list[Any]):
    """The items of a set default in its merged form, in the set's own order, which no source may name a position by.

    Only between the default's form and the merge: a list the layer lays is a plain one (:func:`_plain`).
    """


def _plain(form: Any) -> Any:
    """Return the merged form *form* with each :class:`_SetItems` in it as a plain list, itself where it holds none."""
    if isinstance(form, dict):
        return _copied_if_changed(form, {k: _plain(v) for k, v in form.items()})
    if isinstance(form, list):
        items = [_plain(v) for v in form]
        return items if isinstance(form, _SetItems) else _copied_if_changed(form, items)
    return form


# A default not made yet.
_UNMADE: Any = object()


def _namespace_keys(cls: Any) -> tuple[str, ...]:
    """Return the names of the local-variables namespace *cls* holds, none where its members cannot be read."""
    try:
        return _locals_keys(cls)
    except _INTROSPECTION_ERRORS:
        return ()


def _held(value: Any, ft: Any, default: _Default, fpath: DataPath, walk: _Walk) -> Any:
    """Return what a field the data sets holds with the defaults laid below it, a bare delete as it is.

    A dict refines a dict default and patches a list one, as over a lower file holding it;
    over an empty default it applies as over nothing, an empty list being no base
    (:func:`~confarg._listops._index_keys_over_nothing`) and an empty dict changing nothing.
    A key delete that meets the default removes its key, or unsets its position, and is
    recorded as met (:func:`_met_deletes`): the merge keeps such a delete for the default
    (:meth:`~confarg._merge.MergeAt.keeps_key_delete`), and a fixed-length node keeps it in
    the keyed form it leaves (:func:`~confarg._merge._unset_positions`), the position left for
    construction to fill as it fills an unset one.

    Raises:
        TypeCoercionError: If *value* names a position of a set the default holds
            (:func:`_refuse_a_position_in_a_set`).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-delete-meets-the-defaults-last
    """
    if isinstance(value, _DeleteSentinel) or not _patches_a_default(value, ft):
        return _node(ft, value, fpath, walk)
    form = _left_by(ft, value, default.form)
    if form is _NOT_LAID:
        return _node(ft, value, fpath, walk)
    at = merge_at(ft)
    _refuse_a_position_in_a_set(form, value, at, fpath)
    laid = _plain(form)
    if laid and (
        isinstance(laid, dict) or (isinstance(laid, list) and (_is_seq_variant(ft) or _union_has_seq_variant(ft)))
    ):
        if _untyped(value) is _PRUNED and not _a_delete_meets(laid, value, at):
            # Nothing but deletes no layer met: the field reads as one the data omits (_kept).
            return _node(ft, value, fpath, walk)
        walk.met_deletes.extend(_met_deletes(laid, value, at, fpath))
        merged = _merge_existing_value(laid, value, _spelled(fpath), at)
        if isinstance(merged, dict) and ListOp.BASE not in merged:
            # A met delete stays for a union's struct match to count (_union); a dict drops it (_kept).
            merged = {k: v for k, v in merged.items() if v is _MET_DELETE or not isinstance(v, _DeleteSentinel)}
            # A source holding every key of the default is still the caller's own.
            merged = _copied_if_changed(value, merged)
        value = merged
    return _node(ft, value, fpath, walk)


def _refuse_a_position_in_a_set(form: Any, value: Any, at: MergeAt, path: DataPath) -> None:
    """Refuse the patch *value* where it names a position of a set the default *form* holds, at any depth.

    A set's order changes with the run's hash seed, so an index or an index delete would reach
    another element on each run. An empty set has none to reach: index keys over it spell the list.
    A patch carrying its own base, or reading as a value of its own, replaces the set.

    Raises:
        TypeCoercionError: Naming the positions, if *value* names one.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-set-default-has-no-position
    """
    if not isinstance(value, dict) or ListOp.BASE in value or _replaces_what_lies_below(form, value, at):
        return
    if isinstance(form, _SetItems):
        ops = [op for op in (ListOp.DELETE, ListOp.DELETE_AFTER) if op in value]
        deleted = [i for op in ops for i in _delete_indices(value, op, _spelled(path))]
        if form and (named := [*deleted, *(_named_position(k) for k in value if not isinstance(k, ListOp))]):
            raise TypeCoercionError.position_in_a_set(named, _spelled(path))
    elif isinstance(form, list):
        fixed = at.fixed_length()
        for k, v in value.items():
            i = _spelled_position(k) if fixed is None else _fixed_position(fixed, k)
            if i is not None and -len(form) <= i < len(form):
                _refuse_a_position_in_a_set(form[i], v, at.child(k, None, None), (*path, k))
    else:
        for k, v, below, child in _keys_met(form, value, at):
            _refuse_a_position_in_a_set(form[below], v, child, (*path, k))


def _named_position(key: Any) -> Any:
    """Return the index *key* spells, or *key* itself where it spells none."""
    return key if (i := _spelled_position(key)) is None else i


def _left_by(tp: Any, value: Any, laid: Any) -> Any:
    """Return the laid default *laid*, of type *tp*, without each union node whose variant the patch *value* leaves not.

    Asked at *laid* and at every node below it the patch reaches (:func:`_variant_left_for`):
    a struct's member or a dict's entry is taken out alone, the patch alone building it; a
    sequence, laid whole or not at all, is ``_NOT_LAID`` whole, and so is *laid* itself.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-unions-instance-default-is-the-base-of-the-variant-it-is
    """
    if not isinstance(laid, dict | list) or not isinstance(value, dict) or not _patches_a_default(value, tp):
        return laid
    if not _variant_left_for(tp, value, laid):
        return _NOT_LAID
    held = _laid_member_type(tp, laid)
    if held is None:
        return laid
    if isinstance(laid, list):
        return _positions_left_by(tp, value, laid, held)
    keys = {merge_at(tp).key_identity(k): k for k in laid}
    out = dict(laid)
    for k, v in value.items():
        if isinstance(k, ListOp) or (key := keys.get(merge_at(tp).key_identity(k), _UNMADE)) is _UNMADE:
            continue
        if (below := _left_by(held(key), v, laid[key])) is _NOT_LAID:
            del out[key]
        else:
            out[key] = below
    return _copied_if_changed(laid, out)


def _positions_left_by(tp: Any, value: MergeDict, laid: list[Any], held: Callable[[Any], Any]) -> Any:
    """Return the laid sequence *laid*, each position the patch *value* reaches left by :func:`_left_by`."""
    if isinstance(laid, _SetItems):
        return laid  # refused whole: a set has no position (_refuse_a_position_in_a_set)
    items = list(laid)
    for k, v in value.items():
        i = None if isinstance(k, ListOp) else _laid_position(tp, k)
        if i is None or not 0 <= i < len(items):
            continue
        items[i] = _left_by(held(k), v, items[i])
        if items[i] is _NOT_LAID:
            return _NOT_LAID
    return _copied_if_changed(laid, items)


def _laid_member_type(tp: Any, laid: Any) -> Callable[[Any], Any] | None:
    """Return the type the laid node *laid*, of type *tp*, holds at a key, None where no type is certain.

    A union's is its only variant than None, or the struct variant the class key *laid* holds
    names; a node no type settles, as under ``Any``, holds nothing typed (:func:`_node`).
    """
    tp = _resolve_type(tp)
    if _type_kind(tp) is _TypeKind.UNION:
        variants = [v for v in _union_branches(tp) if v is not type(None)]
        if isinstance(laid, dict) and _defaults.CLASS_KEY in laid:
            variants = _tag_bindings(laid[_defaults.CLASS_KEY], filter(_is_struct, variants))
        if len(variants) != 1:
            return None
        tp = _resolve_type(variants[0])
    kind = _type_kind(tp)
    if kind in _SEQUENCE_KINDS and isinstance(laid, list):
        return _element_type(tp)
    if kind is _TypeKind.DICT and isinstance(laid, dict):
        _, vt = _dict_kv(tp)
        return lambda _: vt
    cls = _struct_built_from(tp, laid) if kind is _TypeKind.STRUCT and isinstance(laid, dict) else None
    if cls is None:
        return None
    fields = _struct_fields(cls)
    return lambda name: fields.get(name, Any)


def _laid_position(tp: Any, key: Any) -> int | None:
    """Return the position a patch's *key* reaches in a sequence of type *tp*, None for none."""
    tp = _resolve_type(tp)
    if _type_kind(tp) is _TypeKind.UNION:
        sequences = [v for v in _union_branches(tp) if _type_kind(v) in _SEQUENCE_KINDS]
        if len(sequences) != 1:
            return None
        tp = sequences[0]
    return _spelled_position(key) if _fixed_seq_types(tp) is None else _fixed_position(tp, key)


def _variant_left_for(ft: Any, value: MergeDict, laid: Any) -> bool:
    """Whether the instance default *laid*, tagged at a union, is a variant the source *value* leaves.

    A source with no class key picks its variant by construction's struct match. Asked over the
    keys the source writes, its deletes aside and a field a variant needs counted as given, the
    match picking another variant replaces the default, as a class key naming it would, and so
    does one deferring, by the deferral rule. A source writing no key picks nothing. The match
    is then asked over the default's members with the source over them, its deletes counted as
    :func:`_union` counts them: the default is the base where its class is among the variants
    left, the one picked or several the match cannot tell apart, and not where no variant takes
    the keys, which construction refuses as written: a variant that is no struct, such as a dict,
    builds them then. Any other default, or any other type, is laid.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-unions-instance-default-is-the-base-of-the-variant-it-is
    """
    tp = _resolve_type(ft)
    if not (isinstance(laid, dict) and _defaults.CLASS_KEY in laid and _type_kind(tp) is _TypeKind.UNION):
        return True
    tag = laid[_defaults.CLASS_KEY]
    kept = _untyped(value)
    written = {} if kept is _PRUNED else kept
    read = {**written, **{k: v for k, v in value.items() if v is _MET_DELETE}}
    members = {k: v for k, v in laid.items() if k != _defaults.CLASS_KEY}
    try:
        if written:
            alone = struct_variant_matched_before_resolution(tp, written, needs_given=True)
            if alone.deferred or (alone.variant is not None and not _tag_bindings(tag, [alone.variant])):
                return False
        return bool(_tag_bindings(tag, struct_variant_matched_before_resolution(tp, {**members, **read}).left))
    except _INTROSPECTION_ERRORS:
        return False


def _patches_a_default(value: Any, ft: Any) -> bool:
    """Whether *value*, at a field of type *ft*, is a patch the field's default is the base of, should it be laid.

    A dict carrying its own base, a cast pin, or one construction reads as a value of its own
    (a tag, a typed call: :func:`~confarg._typedload._construct.reads_as_new_value`) replaces
    what lies below rather than patching it, so the default is not laid under it.
    """
    return (
        isinstance(value, dict)
        and ListOp.BASE not in value
        and not _is_pin_dict(value)
        and not reads_as_new_value(value, ft)
    )


def _a_delete_meets(laid: Any, value: MergeDict, at: MergeAt) -> bool:
    """Whether a delete of *value*, a patch holding nothing but key deletes, meets what *laid* holds, at any depth.

    A key is met as the merge meets it (:meth:`~confarg._merge.MergeAt.key_identity`), so
    ``"1"`` meets the ``1`` of a ``dict[int, str]`` default. Every key of a patch meets a
    sequence that is not empty: the merge applies it to the position, or refuses a position
    that is not there, as over a file's list.
    """
    if isinstance(laid, list):
        return bool(laid and value)
    return any(
        isinstance(v, _DeleteSentinel) or (isinstance(v, dict) and _a_delete_meets(laid[below], v, child))
        for _, v, below, child in _keys_met(laid, value, at)
    )


def _met_deletes(laid: Any, value: MergeDict, at: MergeAt, path: DataPath) -> list[DataPath]:
    """Return the paths, in the merged data, of the deletes in *value* that a dict read back needs to stay deleted.

    Those that meet a key or a position *laid* holds, at any depth, as :func:`_a_delete_meets`
    reads one. None below a sequence the merge writes as a list, which replaces the default
    whole when read back: a fixed-length one is written by position, and refines the default,
    only where the patch unsets a position (:func:`~confarg._merge._merge_list_base`).
    """
    met: list[DataPath] = []
    if isinstance(laid, list):
        fixed = at.fixed_length()
        if fixed is None or not _unsets_a_position(value):
            return []
        met = [(*path, k) for k, v in value.items() if isinstance(v, _DeleteSentinel) and not isinstance(k, ListOp)]
        for k, v in value.items():
            i = _fixed_position(fixed, k) if isinstance(v, dict) else None
            if i is not None and i < len(laid):
                met.extend(_met_deletes(laid[i], v, at.child(k, None, None), (*path, _position_key(fixed, i))))
        return met
    for k, v, below, child in _keys_met(laid, value, at):
        if isinstance(v, _DeleteSentinel):
            met.append((*path, k))
        elif isinstance(v, dict):
            met.extend(_met_deletes(laid[below], v, child, (*path, below)))
    return met


def _keys_met(laid: Any, value: MergeDict, at: MergeAt) -> Iterator[tuple[Any, Any, Any, MergeAt]]:
    """Yield each key of the patch *value* the dict *laid* holds, its value, *laid*'s key for it, and where it is."""
    if not isinstance(laid, dict):
        return
    held = {at.key_identity(k): k for k in laid}
    for k, v in value.items():
        if not isinstance(k, ListOp) and (below := held.get(at.key_identity(k), _UNMADE)) is not _UNMADE:
            yield k, v, below, at.child(k, laid, value)


def _sequence(tp: Any, node: Any, path: DataPath, walk: _Walk) -> Any:
    """Lay defaults below each element a sequence node holds: a list's items, a patch's values.

    ``_PRUNED`` when, with no base, its index patches held nothing but unmet deletes
    (:func:`_lay_index_patches`).
    """
    element = _element_type(tp)
    if isinstance(node, list):
        return _items(node, element, path, walk)
    node = _keyed_over_its_base(tp, _index_keys_over_nothing(node))
    variable = _fixed_seq_types(tp) is None
    if variable and (applied := _applied_over_nothing(tp, node, path)) is not None:
        return _items(applied, element, path, walk)
    out = dict(node)
    base = node.get(ListOp.BASE)
    if isinstance(base, list):
        out[ListOp.BASE] = _items(base, element, (*path, ListOp.BASE), walk)
    appended = node.get(ListOp.APPEND)
    if isinstance(appended, list):
        out[ListOp.APPEND] = _items(appended, lambda _: element(None), (*path, ListOp.APPEND), walk)
    elif isinstance(appended, dict):
        out[ListOp.APPEND] = _item(element(None), appended, (*path, ListOp.APPEND), walk)
    if isinstance(base, list):
        # Beside a base, an index value refines the element it reaches, which holds its own.
        return _copied_if_changed(node, out)
    fixed = not variable
    _lay_index_patches(out, element, path, walk, fixed=fixed)
    if node and not out:
        return _PRUNED
    if fixed:
        _lay_unset_positions(tp, out, path, walk)
    elif (positions := _index_keyed(out)) is not None:
        return positions
    return _copied_if_changed(node, out)


def _keyed_over_its_base(tp: Any, node: MergeDict) -> MergeDict:
    """Return the fixed-length *node*, a base beside patches naming positions, in the keyed form construction reads.

    The merge carries the base for construction, which alone knows the type there; here the
    type is known, so the base is keyed and the patches merged over it, as the merge keys a
    base a delete unsets a position of (:func:`~confarg._merge._unset_positions`), and an
    expression reads each position: ``${pair.y}`` under ``--pair.y 9`` over ``pair: P = P(0, 0)``.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer
    """
    base = node.get(ListOp.BASE)
    if not isinstance(base, list) or any(op in node for op in (ListOp.APPEND, ListOp.DELETE, ListOp.DELETE_AFTER)):
        return node
    at = merge_at(tp)
    fixed = at.fixed_length()
    patches = [(k, v) for k, v in node.items() if k is not ListOp.BASE]
    # A base of another length, a delete and a key naming no position are construction's to read or refuse.
    if fixed is None or len(base) != len(_fixed_seq_types(fixed) or ()):
        return node
    if any(isinstance(v, _DeleteSentinel) or _fixed_position(fixed, k) is None for k, v in patches):
        return node
    return _unset_positions(fixed, base, node, at)


def _refuse_an_op_at_a_whole_root(target: Any, data: MergeDict) -> None:
    """Refuse a pending op at the top of *data*, the configuration of a root that is no struct or a mixed one.

    The top of a configuration is a mapping beside the root's value, which ``__root__`` holds,
    so an op there names no list: the op on the value is written under ``__root__``. Asked
    before any default is laid, which would apply it over nothing, so ``build()``,
    ``resolve()`` and ``from_dict()`` refuse it alike. A struct root's construction refuses
    such a key as an unknown field.

    Raises:
        TypeCoercionError: If *data* holds an op at its top and *target* is no struct root.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-root-set-whole-reads-no-key-beside-its-root
    """
    if _root_kind(target) is RootKind.STRUCT:
        return
    if ops := [k for k in data if isinstance(k, ListOp)]:
        spelled, root_key = sorted(map(str, ops)), _defaults.ROOT_KEY
        msg = (
            f"Cannot build {_spell_type(target)} at the root from the op(s) {spelled}: the root's value is held under"
            f" {root_key!r}, so an op on it is written there ('{root_key}: {{{spelled[0]}: ...}}')."
        )
        raise TypeCoercionError(msg)


def _applied_over_nothing(tp: Any, node: MergeDict, path: DataPath) -> list[Any] | None:
    """Return the list the ops a variable-length sequence node of type *tp* holds make, None if it holds none."""
    if not _holds_list_ops(node):
        return None
    return _over_nothing(node, _spelled(path), merge_at(tp))


def _lay_unset_positions(tp: Any, out: MergeDict, path: DataPath, walk: _Walk) -> None:
    """Lay, at each position the keyed fixed-length node *out* leaves unset, what construction fills it with, in place.

    So a reference reads what the field builds to (:func:`~confarg._typedload._construct.unset_position`):
    a namedtuple field's class default, a fixed tuple's ``None`` where its type takes it. Each
    is recorded as untouched, and taken out again before construction, which fills it itself.
    Only for resolution, and only on a node holding no pending op.
    """
    if not walk.for_resolution or _holds_list_ops(out):
        return
    held = {_fixed_position(tp, k) for k in out}
    for i, et in enumerate(_fixed_seq_types(tp) or ()):
        if i in held or (value := unset_position(tp, i)) is _UNSET_POSITION:
            continue
        laid = _merged_form(value, et, walk)
        if laid is _NOT_LAID:
            continue
        key = _position_key(tp, i)
        out[key] = laid
        walk.untouched.append((*path, key))


def _lay_index_patches(
    out: MergeDict,
    element: Callable[[Any], Any],
    path: DataPath,
    walk: _Walk,
    *,
    fixed: bool,
) -> None:
    """Lay defaults below each index patch of *out*, a sequence node with no base, in place.

    A patch its unmet deletes alone filled is removed, and so is a fixed-length position's
    bare delete that met nothing, which reads as a position the data omits;
    a list index's bare delete stays for construction to refuse.
    """
    for k, v in list(out.items()):
        if isinstance(k, ListOp):
            continue
        if isinstance(v, _DeleteSentinel):
            if fixed:
                del out[k]
            continue
        laid = _node(element(k), v, (*path, k), walk)
        if laid is _PRUNED:
            del out[k]
        else:
            out[k] = laid


def _items(items: list[Any], element: Callable[[Any], Any], path: DataPath, walk: _Walk) -> list[Any]:
    """Lay defaults below each item of *items*, typed by its position."""
    return _copied_if_changed(items, [_item(element(i), v, (*path, i), walk) for i, v in enumerate(items)])


def _item(tp: Any, item: Any, path: DataPath, walk: _Walk) -> Any:
    """Lay defaults below one item, which keeps its place: an item has no layer below for a delete to meet."""
    laid = _node(tp, item, path, walk)
    return item if laid is _PRUNED else laid


def _element_type(tp: Any) -> Callable[[Any], Any]:
    """Return what a sequence of type *tp* holds at a key: a position, or a namedtuple's field name.

    A fixed-length sequence reads the key by :func:`~confarg._types._fixed_position`, as
    construction does; a key naming no position holds ``Any``.
    """
    positions = _fixed_seq_types(tp)

    def element(key: Any) -> Any:
        if positions is None:
            return _elem_type(tp)
        return Any if (et := _position_type(tp, key)) is None else et

    return element


def _merged_form(value: Any, ft: Any, walk: _Walk, holders: tuple[int, ...] = ()) -> Any:
    """Return the default *value* of a field of type *ft* as the merged dict holds it, or ``_NOT_LAID``.

    A leaf, ``None``, a struct instance, and a list, a dict, a set or a tuple of them at any
    depth are laid as a file would write them: a sequence as the positional list, a tuple only
    at a sequence-typed field, an instance as the members it holds (:func:`_instance_form`).
    A value holding anything else, at any depth, is not laid, nor one that holds itself or nests
    deeper than a configuration may (:data:`~confarg._depth.MAX_DEPTH`). *holders* are the ids of
    the containers and instances being laid above *value*.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid
    """
    if isinstance(value, tuple) and not (_is_seq_variant(ft) or _union_has_seq_variant(ft)):
        return _NOT_LAID
    return _element_form(value, ft, walk, holders)


def _element_form(value: Any, tp: Any, walk: _Walk, holders: tuple[int, ...]) -> Any:
    """Return a value of type *tp*, a container's element too, in its merged form; else ``_NOT_LAID``."""
    if isinstance(value, str) and not isinstance(value, enum.Enum):
        return escape_expressions(value) if walk.for_resolution else value
    if value is None or isinstance(value, (enum.Enum, bool, int, float)) or _registered_leaf_of(value) is not None:
        return value
    if len(holders) >= MAX_DEPTH or id(value) in holders:
        return _NOT_LAID
    holders = (*holders, id(value))
    container = _holding_container(tp, value)
    if isinstance(value, tuple | list | set | frozenset):
        return _items_form(value, container, walk, holders)
    if isinstance(value, dict):
        return _dict_form(value, container, walk, holders)
    return _instance_form(value, tp, walk, holders)


def _items_form(
    value: tuple[Any, ...] | list[Any] | set[Any] | frozenset[Any],
    container: Any,
    walk: _Walk,
    holders: tuple[int, ...],
) -> Any:
    """Return the items of *value*, held as *container*, in their merged form, a set's as :class:`_SetItems`.

    ``_NOT_LAID`` where an item is not laid.
    """
    element = _element_type(container) if _type_kind(container) in _SEQUENCE_KINDS else lambda _: Any
    items = [_element_form(v, element(i), walk, holders) for i, v in enumerate(value)]
    if any(i is _NOT_LAID for i in items):
        return _NOT_LAID
    return _SetItems(items) if isinstance(value, set | frozenset) else items


def _dict_form(value: dict[Any, Any], container: Any, walk: _Walk, holders: tuple[int, ...]) -> Any:
    """Return the dict *value*, held as *container*, in its merged form, each key by :func:`_laid_key`.

    Where two keys would be laid alike, every key is laid as the object it is, so no entry is
    lost. ``_NOT_LAID`` where a value is not laid.
    """
    kt, vt = _dict_kv(container) if _type_kind(container) is _TypeKind.DICT else (Any, Any)
    forms = [_element_form(v, vt, walk, holders) for v in value.values()]
    if any(form is _NOT_LAID for form in forms):
        return _NOT_LAID
    entries = dict(zip((_laid_key(kt, k) for k in value), forms, strict=True))
    return entries if len(entries) == len(value) else dict(zip(value, forms, strict=True))


def _laid_key(kt: Any, key: Any) -> Any:
    """Return the dict key *key* of type *kt* as a file writes it where that reads back as it, else *key* itself.

    An enum member is its value, a registered leaf its text, a class the dotted path that
    imports back as it, so a source's spelling of the key meets it and ``resolve()`` returns a
    key every writer spells. A form that is no key, or that *kt* reads as another key, as
    ``Any`` reads every text, would build a key the default does not hold.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid
    """
    try:
        written = _serialize_leaf(kt, key)
        hash(written)
        read = read_key(kt, written, ())
        reads_back = type(read) is type(key) and bool(read == key)
    except Exception:  # noqa: BLE001  # a registered leaf's serializer, reader or __eq__ may raise anything
        return key
    return written if reads_back else key


def _holding_container(tp: Any, value: Any) -> Any:
    """Return the type a container *value* of type *tp* is held as: at a union, the variant the dump finds."""
    tp = _resolve_type(tp)
    if _type_kind(tp) is not _TypeKind.UNION:
        return tp
    variant = _find_variant_type(tp, value)
    return Any if variant is None else _resolve_type(variant)


def _instance_form(value: Any, tp: Any, walk: _Walk, holders: tuple[int, ...]) -> Any:
    """Return the struct instance *value*, of type *tp*, as the members it holds, or ``_NOT_LAID``.

    Its members are its constructor's parameters, each read off the instance as the dump reads
    a plain class's (:func:`~confarg._serialize._held_attribute`), and the class key is written
    where the dump writes it (:func:`~confarg._serialize.struct_written_as`), naming a class by
    a path that imports back. So a source refining it builds the class the default is, over the
    values it holds, as over a lower file holding it.

    Not laid: a value of no struct, one not holding a member or whose
    reading raises, one holding a value not laid, and one whose class key does not import back
    or that has a member spelled like it.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#an-instance-default-is-laid-as-its-members
    """
    written = struct_written_as(tp, value)
    if written is None:
        return _NOT_LAID
    cls, tagged = written
    try:
        members = _struct_fields(cls)
    except _INTROSPECTION_ERRORS:
        return _NOT_LAID
    out: dict[str, Any] = {}
    for name, mt in members.items():
        try:
            member = _held_attribute(value, name)
        except Exception:  # noqa: BLE001  # a property may raise anything; such an instance is not laid
            return _NOT_LAID
        laid = _merged_form(member, mt, walk, holders)
        if laid is _NOT_LAID:
            return _NOT_LAID
        out[name] = laid
    if tagged:
        key = None if _defaults.CLASS_KEY in out else _importable_path(cls)
        if key is None:
            return _NOT_LAID
        out[_defaults.CLASS_KEY] = key
    return out


def _importable_path(cls: Any) -> str | None:
    """Return the dotted path a class key names *cls* by, None where it does not import back."""
    try:
        return _class_path(_class_of(cls))
    except ConfargError:
        return None
