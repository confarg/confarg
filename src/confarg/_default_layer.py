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
from confarg._dictexpr._expressions import contains_expression, escape_expressions
from confarg._listops import ListOp, _copied_if_changed, _holds_list_ops
from confarg._merge import (
    _SHAPE,
    MergeAt,
    _apply_list_ops,
    _DeleteSentinel,
    _is_pin_dict,
    _merge_existing_value,
    _replace_base,
)
from confarg._naming import _tag_bindings
from confarg._parse_cli import _locals_keys
from confarg._typed_merge import TypedAt, merge_at, merge_root
from confarg._typedload._coerce import _registered_leaf_of, _type_kind, _TypeKind
from confarg._typedload._construct import _UNSET as _UNSET_POSITION
from confarg._typedload._construct import (
    TagReading,
    _is_typed_call,
    builds_from_nothing,
    construct,
    reads_as_new_value,
    spec_reading_variant,
    struct_variant_matched_before_resolution,
    tag_reading,
    unset_position,
)
from confarg._typedload._phase import two_phase
from confarg._types import (
    RootKind,
    _demands_tag,
    _dict_kv,
    _elem_type,
    _fixed_position,
    _fixed_seq_types,
    _is_seq_variant,
    _is_struct,
    _position_key,
    _position_type,
    _resolve_type,
    _root_kind,
    _spell_type,
    _spelled_position,
    _struct_declared_defaults,
    _struct_fields,
    _struct_required,
    _union_branches,
    _union_has_seq_variant,
)
from confarg.exceptions import ConfargError, TypeCoercionError, _spell_field_path

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Sequence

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

    *undecided* is the run's one record of them: :func:`settle_pending` keeps it up to date as
    resolution settles nodes, and :func:`refusal_below` reads it.
    """

    data: MergeDict
    untouched: tuple[DataPath, ...]
    undecided: list[Undecided]


@dataclasses.dataclass
class _Walk:
    """What one laying walk carries: its mode, and the untouched paths and undecided unions it records."""

    for_resolution: bool
    untouched: list[DataPath] = dataclasses.field(default_factory=list)
    undecided: list[Undecided] = dataclasses.field(default_factory=list)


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
    return LaidDefaults(laid, tuple(walk.untouched), walk.undecided)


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


def settle_pending(target: Any, undecided: list[Undecided]) -> Settler:
    """Return what resolution settles a node of pending ops into, for data of type *target*.

    A node carrying a base, most often an expression the merge kept below a patch over it,
    combines the base resolution resolved with the patch, by the merge's own combiner, as a
    lower layer holding the value would have (:func:`~confarg._merge._merge_existing_value`).
    What is left pending then, and a node of ops an expression stood in, is applied over
    nothing as before resolution. A node the type cannot read is left as it is.

    Each settle replaces what *undecided* records below the node by what its own walk records
    there, so the record holds the unions as the data finally does: an outer node settles after
    the inner ones, over what they became.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-reference-below-an-undecided-union-reports-its-refusal
    """
    root = merge_root(target)
    walk = _Walk(for_resolution=False, undecided=undecided)

    def settle(data: MergeDict, path: Sequence[Hashable], node: MergeDict) -> Any:
        at = _at_path(root, data, path)
        where = _data_path(data, path)
        spelled = _spelled(tuple(path))
        if ListOp.BASE in node and not contains_expression(node[ListOp.BASE]):
            rest = {k: v for k, v in node.items() if k is not ListOp.BASE}
            settled: Any = _merge_existing_value(node[ListOp.BASE], rest, spelled, at) if rest else node[ListOp.BASE]
        else:
            settled = node
        tp = at.tp if isinstance(at, TypedAt) else Any
        undecided[:] = [u for u in undecided if u.path[: len(where)] != where]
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


def drop_untouched(data: MergeDict, untouched: Sequence[DataPath]) -> MergeDict:
    """Return *data* without the untouched defaults :func:`lay_defaults` recorded, never mutating it.

    Resolution rewrites only expression strings, so every recorded path still leads where
    it did. Construction applies those defaults itself, as the class's own objects.
    """
    for path in untouched:
        data = _without(data, path)
    return data


def _without(node: Any, path: DataPath) -> Any:
    """Return *node* without what *path* reaches, copying only the containers along it."""
    head, *rest = path
    if isinstance(node, dict):
        if head not in node:
            return node
        if not rest:
            return {k: v for k, v in node.items() if k != head}
        return {**node, head: _without(node[head], tuple(rest))}
    if isinstance(node, list) and isinstance(head, int) and 0 <= head < len(node) and rest:
        copy = list(node)
        copy[head] = _without(node[head], tuple(rest))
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

    A dict the data held empty stays: it was written so, not filled by a delete.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-delete-meets-the-defaults-last
    """
    kept = {k: v for k, v in rebuilt.items() if not _is_gone(v)}
    if original and not kept:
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

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#tier-1-defaults-read-without-running-code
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
    return _matched_variant(tp, kept, path, walk)


def _matched_variant(tp: Any, node: MergeDict, path: DataPath, walk: _Walk) -> Any:
    """Lay the defaults of the struct variant the struct match picks for *node*; record it where it picks none.

    A node no expression stands in is recorded as undecided, for a reference missing below it
    to report construction's refusal there (:func:`refusal_below`).
    """
    try:
        match = struct_variant_matched_before_resolution(tp, node)
    except _INTROSPECTION_ERRORS:
        return node
    if match.variant is not None:
        return _struct(match.variant, node, path, walk)
    if not match.deferred and not _holds_an_expression(node):
        walk.undecided.append(Undecided(path, tp, node))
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
        defaults = _struct_declared_defaults(cls)
        required = _struct_required(cls)
    except _INTROSPECTION_ERRORS:
        return _untyped(node)
    laid_at = {
        name: _merged_form(defaults[name], ft, walk) if name in defaults else _NOT_LAID for name, ft in fields.items()
    }
    held = {
        name: _held(node[name], ft, laid_at[name], (*path, name), walk) for name, ft in fields.items() if name in node
    }
    kept = _kept(node, {**node, **held})
    if kept is _PRUNED:
        return kept
    out = _with_namespaces_applied(dict(kept), _namespace_keys(cls), path)
    for name, ft in fields.items():
        fpath = (*path, name)
        laid = laid_at[name]
        if name in out or not walk.for_resolution:
            continue
        if laid is not _NOT_LAID:
            out[name] = laid
            walk.untouched.append(fpath)
        elif name in required and builds_from_nothing(ft):
            # Construction builds such a field from {}: its class's defaults are what it will hold.
            out[name] = _struct(_resolve_type(ft), {}, fpath, _Walk(for_resolution=True))
            walk.untouched.append(fpath)
    return _copied_if_changed(node, out)


def _namespace_keys(cls: Any) -> tuple[str, ...]:
    """Return the names of the local-variables namespace *cls* holds, none where its members cannot be read."""
    try:
        return _locals_keys(cls)
    except _INTROSPECTION_ERRORS:
        return ()


def _held(value: Any, ft: Any, laid: Any, fpath: DataPath, walk: _Walk) -> Any:
    """Return what a field the data sets holds with the defaults laid below it, a bare delete as it is.

    A fixed-length position a delete unsets is taken out of the default too: the merge keeps
    the delete in the keyed form it leaves (:func:`~confarg._merge._unset_positions`), and,
    having met the default, it is dropped here, the position left for construction to fill
    as it fills an unset one.
    """
    if isinstance(value, _DeleteSentinel):
        return value
    if isinstance(laid, list) and _patches_a_list(value, ft):
        value = _merge_existing_value(laid, value, _spelled(fpath), merge_at(ft))
        if isinstance(value, dict) and ListOp.BASE not in value:
            value = {k: v for k, v in value.items() if not isinstance(v, _DeleteSentinel)}
    return _node(ft, value, fpath, walk)


def _patches_a_list(value: Any, ft: Any) -> bool:
    """Whether *value*, at a field of type *ft*, is a patch the field's list default is the base of.

    A dict carrying its own base, a cast pin, or one construction reads as a value of its own
    (a tag, a typed call: :func:`~confarg._typedload._construct.reads_as_new_value`) replaces
    what lies below rather than patching it, so the default is not laid under it.
    """
    return (
        isinstance(value, dict)
        and (_is_seq_variant(ft) or _union_has_seq_variant(ft))
        and ListOp.BASE not in value
        and not _is_pin_dict(value)
        and not reads_as_new_value(value, ft)
    )


def _sequence(tp: Any, node: Any, path: DataPath, walk: _Walk) -> Any:
    """Lay defaults below each element a sequence node holds: a list's items, a patch's values.

    ``_PRUNED`` when, with no base, its index patches held nothing but unmet deletes
    (:func:`_lay_index_patches`).
    """
    element = _element_type(tp)
    if isinstance(node, list):
        return _items(node, element, path, walk)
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


def _merged_form(value: Any, ft: Any, walk: _Walk) -> Any:
    """Return a default as the merged dict holds such a value, or ``_NOT_LAID`` when it is not laid.

    Only what the class declares as a value is laid (tier 1): a leaf, ``None``, or a tuple
    of them at a sequence-typed field, as the positional list a file would write. A list, a
    dict, a set and a struct instance are not.
    """
    if isinstance(value, list | dict | set | frozenset):
        return _NOT_LAID
    if isinstance(value, tuple) and not (_is_seq_variant(ft) or _union_has_seq_variant(ft)):
        return _NOT_LAID
    return _element_form(value, walk)


def _element_form(value: Any, walk: _Walk) -> Any:
    """Return a leaf, or a tuple's element, in its merged form; ``_NOT_LAID`` for anything else."""
    if isinstance(value, enum.Enum):
        return value
    if isinstance(value, str):
        return escape_expressions(value) if walk.for_resolution else value
    if value is None or isinstance(value, (bool, int, float)) or _registered_leaf_of(value) is not None:
        return value
    if isinstance(value, tuple | list):
        items = [_element_form(v, walk) for v in value]
        return _NOT_LAID if any(i is _NOT_LAID for i in items) else items
    if isinstance(value, dict):
        entries = {k: _element_form(v, walk) for k, v in value.items()}
        return _NOT_LAID if any(v is _NOT_LAID for v in entries.values()) else entries
    return _NOT_LAID
