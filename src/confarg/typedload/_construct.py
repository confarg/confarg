# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Value construction and union disambiguation.

Dev Notes:
    docs-dev/architecture/types/README.md
"""

from __future__ import annotations

import enum
import functools
import types
import warnings
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

from confarg import _defaults
from confarg._callable import (
    OPENERS,
    _import_class_by_path,
    _resolve_callable_spec,
    holds_an_opener,
    opens_a_call,
    resolve_held_spec,
    resolve_typed_call,
)
from confarg._cast import cast_name_for_type, holds_the_cast, type_for_cast_name
from confarg._conformance import class_conforms, instance_conforms, is_protocol, stub_constructor
from confarg._import import dotted_name, script_twin
from confarg._merge import (
    MERGE_OP_KEYS,
    ListOp,
    MergeAt,
    MergeDict,
    _apply_list_ops,
    _DeleteSentinel,
    _is_pin_dict,
    _key_index,
    _merge_existing_value,
    _replace_base,
)
from confarg._types import (
    _allows_none,
    _builtin_read_as,
    _class_of,
    _demands_tag,
    _dict_kv,
    _direct_struct_subclasses,
    _elem_type,
    _fixed_position,
    _fixed_seq_types,
    _generic_origin,
    _IllFormedJson,
    _init_params,
    _is_callable,
    _is_dict,
    _is_frozenset,
    _is_list,
    _is_literal,
    _is_namedtuple,
    _is_seq_variant,
    _is_set,
    _is_struct,
    _is_type_ref,
    _is_typeddict,
    _is_union,
    _is_varlen_collection,
    _KeywordOfAParameterError,
    _literal_values,
    _LoneRunText,
    _namedtuple_defaults,
    _namedtuple_fields,
    _position_key,
    _PositionalGapError,
    _reads_json_shape,
    _resolve_type,
    _scalar_read_as,
    _self_defaulting_descriptor,
    _spell_type,
    _spelled_position,
    _src_type,
    _StrToken,
    _struct_defaults,
    _struct_fields,
    _struct_member_names,
    _struct_omissible,
    _struct_required,
    _struct_subclasses,
    _tagged_struct,
    _tuple_types,
    _union_args,
    _union_args_no_none,
    _union_branches,
    _UnionSeqText,
    _var_params,
)
from confarg.dictexpr import contains_expression
from confarg.exceptions import (
    AmbiguousUnionError,
    ConfargError,
    FieldPath,
    FloatOverflowWarning,
    MissingFieldError,
    SymbolNotFoundError,
    TypeCoercionError,
    _spell_field_path,
    _spelled_where,
    _variant_reason,
)
from confarg.typedload._coerce import (
    _FALSY,
    _NONE_TOKENS,
    _TRUTHY,
    _coerce_leaf,
    _coerce_type_ref,
    _float_from_text,
    _held_by_any,
    _int_from_text,
    _is_coercible_leaf,
    _is_struct_variant,
    _is_taggable_leaf,
    _reads_as_a_key,
    _refuse_a_forbidden_literal,
    _steal_order,
    _steal_rank,
    _type_kind,
    _TypeKind,
    as_subclass,
)
from confarg.typedload._holding import _holds, _holds_anything, first_holding_variant, read_as, unheld_member
from confarg.typedload._phase import (
    ConstructorFailed,
    Phase,
    Unbuilt,
    decorating,
    each,
    failing_fast,
    holds_unbuilt,
    phase,
    read_once,
    unbuilt,
    user_code,
    user_code_failed,
)


def _call_constructor(cls: Any, args: Sequence[Any], kwargs: dict[str, Any], path: FieldPath) -> Any:
    """Return ``cls(*args, **kwargs)``, built at *path*: an :class:`Unbuilt` in the dry pass.

    In the real pass, what it raises passes every walk up to ``build()``, which raises it as
    :func:`~confarg.typedload._phase.user_code_failed` reads it. A TypedDict is a plain
    ``dict``, which runs no user code: it is built in both passes.
    """
    current = phase()
    if current is Phase.DRY:
        return cls(*args, **kwargs) if _is_typeddict(cls) else unbuilt(cls)
    if current is Phase.ONE_PASS or _is_typeddict(cls):
        return cls(*args, **kwargs)
    try:
        with user_code():
            return cls(*args, **kwargs)
    except Exception as e:  # noqa: BLE001  # the user's code: every exception leaves by one rule
        raise ConstructorFailed(e, user_code_failed(e, cls.__qualname__, "building", path)) from None


def _try_pinned_dict(data: Any) -> tuple[Any, Any] | None:
    """Return the type and the value the cast *data* pins, or ``None`` when *data* is no cast.

    Only a dict with exactly the ``__cast__`` and ``__value__`` keys is a cast, whichever
    channel wrote it: argv and the environment store theirs in the file's form. Text in
    ``__value__`` is read as a token, written or computed by an expression alike, so the cast
    parses it as the type it names.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#cast-pinning-in-files
    """
    if not _is_pin_dict(data):
        return None
    tp = type_for_cast_name(data[_defaults.CAST_KEY])
    raw = data[_defaults.VALUE_KEY]
    return tp, _StrToken(str(raw)) if isinstance(raw, str) else raw


def _refuse_unheld_cast(tp: Any, cast_tp: Any, path: FieldPath) -> None:
    """Refuse a pin whose type the field's type does not hold.

    The construction half of the cast-admission rule: the CLI asks it at parse, so
    only a pin the merge supplied by hand can reach it.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds
    """
    if not holds_the_cast(tp, cast_tp):
        raise TypeCoercionError.cast_not_held(cast_name_for_type(cast_tp), str(tp), _spell_field_path(path))


def _check_namedtuple_length(tp: Any, positions: Sequence[Any], path: FieldPath) -> None:
    """Refuse *positions* for a namedtuple that has fewer fields."""
    n = len(_namedtuple_fields(tp))
    if len(positions) > n:
        raise TypeCoercionError.wrong_length(_spell_type(tp), _spell_field_path(path), n, positions)


_LENGTH_OPS = (ListOp.APPEND, ListOp.DELETE, ListOp.DELETE_AFTER)


def _merge_at(tp: Any) -> MergeAt:
    """Return where the merge stands at a node of type *tp*, for a patch construction applies in its place."""
    from confarg._typed_merge import merge_at  # noqa: PLC0415  # import cycle: the typed merge asks this module

    return merge_at(tp)


def _apply_carried_ops(data: MergeDict, tp: Any, what: str, path: FieldPath) -> MergeDict | list[Any]:
    """Apply the list ops *data* carries over the ``ListOp.BASE`` beside them, for a fixed-arity sequence.

    A fixed tuple or a namedtuple (*what* names it for the message) has no length an op
    could grow or shrink, so an append with no base below it is refused, as the dict field
    refuses one; with a base it applies as the merge would have, and the list it leaves is
    checked against the arity like any other. A list delete is refused either way: a position
    is unset in place (BUG-243). A dict holding no op is returned unchanged.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#no-channel-types-an-op
    """
    op = next((k for k in _LENGTH_OPS if k in data), None)
    if op is None:
        return data
    spelled = _spell_field_path(path)
    if deleted := next((k for k in (ListOp.DELETE, ListOp.DELETE_AFTER) if k in data), None):
        raise TypeCoercionError.position_list_delete(str(deleted), _defaults.UNSET_KEY, what, spelled)
    if ListOp.BASE not in data:
        raise TypeCoercionError.list_op_on(str(op), what, spelled)
    return _apply_list_ops(_replace_base(data, spelled), data, spelled, _merge_at(tp))


def _lay_patch_over_positions(tp: Any, data: dict[Any, Any], path: FieldPath) -> dict[Any, Any]:
    """Key a namedtuple's ``ListOp.BASE`` base list by field name and lay the patch beside it over it.

    The merge carries a positional list under ``ListOp.BASE`` beside a patch it
    cannot apply without the type, and the CLI's arity flag leaves one under its sub-flags.
    Each patch key is laid at the field whose position it names
    (:func:`~confarg._types._fixed_position`), a name and an index alike (Q-1), two naming one
    position refused (BUG-312); a key naming no position is kept as spelled, for construction
    to refuse. A patch value refines what the base holds at its position, through the merge's
    own combiner.

    Dev Notes:
        docs-dev/architecture/design-decisions/namedtuple-arity-flag-argv-order.md#build-reconciles-the-positions-with-the-patch
    """
    field_names = list(_namedtuple_fields(tp))
    base = _replace_base(data, _spell_field_path(path))
    _check_namedtuple_length(tp, base, path)
    laid: dict[Any, Any] = dict(zip(field_names, base, strict=False))
    at = _merge_at(tp)
    patch = {k: v for k, v in data.items() if k is not ListOp.BASE}
    _refuse_a_position_spelled_twice(patch, tp.__name__, path, lambda k: _fixed_position(tp, k), field_names)
    for spelled, v in patch.items():
        position = _fixed_position(tp, spelled)
        k = spelled if position is None else _position_key(tp, position)
        if isinstance(v, _DeleteSentinel):
            laid.pop(k, None)  # the position is unset (BUG-243)
        elif k in laid:
            laid[k] = _merge_existing_value(laid[k], v, _spell_field_path((*path, k)), at.child(k, None, None))
        else:
            laid[k] = v
    return laid


def _construct_namedtuple(tp: Any, data: Any, path: FieldPath) -> Any:
    """Construct a namedtuple from a list (positional) or dict (by name or index).

    An index key counts from the end when negative, exactly as a fixed tuple's
    index patches do. A list shorter than the arity takes the defaults of the fields it
    stops before, and raises ``MissingFieldError`` for the first one that has none, as a
    dict omitting it does.

    Dev Notes:
        docs-dev/architecture/design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence
    """
    flds = _namedtuple_fields(tp)
    field_names = list(flds.keys())
    field_types = list(flds.values())

    if isinstance(data, dict):
        data = _apply_carried_ops(data, tp, f"namedtuple {tp.__name__}", path)
    if isinstance(data, dict) and ListOp.BASE in data:
        data = _lay_patch_over_positions(tp, data, path)

    if isinstance(data, list | tuple):
        _check_namedtuple_length(tp, data, path)
        data = dict(zip(field_names, data, strict=False))

    if isinstance(data, dict):
        # A name and an index each name a position, the fixed tuple's own resolver for both.
        positions = _indexed_dict_to_positions(tp, data, path, _spell_type(tp))
        set_at = {i: v for i, v in positions.items() if not isinstance(v, _DeleteSentinel)}  # a delete unsets (BUG-243)

        def position(i: int) -> Any:
            if i in set_at:
                return construct(field_types[i], set_at[i], path=(*path, field_names[i]))
            # An unset field is filled as construction fills it, or missing.
            if (value := unset_position(tp, i)) is _UNSET:
                raise MissingFieldError((*path, field_names[i]), _spell_type(field_types[i]))
            return value

        values = each(functools.partial(position, i) for i in range(len(field_names)))
        return _call_constructor(tp, (), dict(zip(field_names, values, strict=True)), path)

    raise TypeCoercionError.wrong_shape(
        _src_type(data),
        data,
        tp.__name__,
        "list, tuple, or dict",
        _spell_field_path(path),
    )


def _construct_struct_dispatch(tp: Any, data: Any, path: FieldPath) -> Any:
    """Dispatch struct construction: by the class key's class where the dict holds it, else from the fields.

    A value that is no dict is taken as it is when it is an instance of ``tp`` (:func:`_holds`),
    a subclass's included, before any class key or subclass is asked: its class answers what a
    class key would. Any other is refused, naming the member of a generic struct that does not hold.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-built-instance-is-taken-as-it-is
    """
    if not isinstance(data, dict):
        return _take_instance(tp, data, path)
    if _defaults.CLASS_KEY in data:
        return _construct_by_class_path(tp, data, path)
    if is_protocol(_class_of(tp)):
        examples = list(dict.fromkeys(dotted_name(_class_of(s)) for s in _struct_subclasses(tp)))
        raise TypeCoercionError.protocol_demands_tag(dotted_name(_class_of(tp)), _spell_field_path(path), examples)
    if _demands_tag(tp):
        sub_names = ", ".join(dotted_name(_class_of(s)) for s in _direct_struct_subclasses(tp))
        msg = (
            f"Cannot construct '{tp.__name__}' at {_spelled_where(path)}: it has subclasses ({sub_names})"
            f" but no {_defaults.CLASS_KEY!r} key was provided."
            f" Add a {_defaults.CLASS_KEY!r} key with the fully-qualified class name."
        )
        raise TypeCoercionError(msg)
    return _construct_struct(tp, data, path)


def _take_instance(tp: Any, data: Any, path: FieldPath) -> Any:
    """Return *data*, an instance of the struct *tp* that holds it; refuse anything else.

    Raises:
        TypeCoercionError: Naming the member of a generic struct whose value does not hold,
            else naming the value's class and *tp*.
    """
    if _holds(tp, data):
        return data
    spelled = _spell_type(tp)
    bound = read_as(tp, data) if _holds(_class_of(tp), data) else None
    if bound is not None and (unheld := unheld_member(bound, data)) is not None:
        name, member_type, value = unheld
        where = _spell_field_path(path)
        raise TypeCoercionError.unheld_member(
            spelled,
            where,
            _spell_field_path((*path, name)),
            value,
            _spell_type(member_type),
        )
    raise TypeCoercionError.no_instance_of(spelled, _src_type(data), data, _spell_field_path(path))


def _construct_taggable_leaf(tp: Any, data: MergeDict, path: FieldPath) -> Any:
    """Construct a struct-shaped registered leaf from the dict that tags it.

    Raises:
        TypeCoercionError: If the dict carries no class key naming the class.

    Dev Notes:
        docs-dev/architecture/design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in
    """
    if _defaults.CLASS_KEY in data:
        return _construct_struct_dispatch(tp, data, path)
    msg = (
        f"Cannot coerce dict {data!r} to {tp.__name__} at {_spelled_where(path)}."
        f" {tp.__name__} is a registered leaf type: pass a value it coerces from, or add a"
        f" {_defaults.CLASS_KEY!r} key naming {dotted_name(tp)} to build it from its fields."
    )
    raise TypeCoercionError(msg)


def _construct_collection(tp: Any, data: Any, path: FieldPath) -> Any:
    """Construct a list, set, or frozenset from raw data.

    Lists accept a list, a tuple or an index-keyed dict, the shapes that spell positions; sets
    and frozensets accept any sequence-like value ``_build_items`` handles. The result is
    wrapped with the constructor matching the type's origin.

    Dev Notes:
        docs-dev/architecture/types/construction.md#structs-collections-and-defaults
        docs-dev/architecture/types/construction.md#a-tuple-reads-where-a-list-reads
    """
    if _is_list(tp) and not isinstance(data, list | tuple | dict):
        raise TypeCoercionError.wrong_shape(
            _src_type(data),
            data,
            "list",
            "list, tuple, or dict with integer keys",
            _spell_field_path(path),
        )
    items = _build_items(_elem_type(tp), data, path)
    if _is_frozenset(tp):
        return frozenset(items)
    if _is_set(tp):
        return set(items)
    return items


def _construct_scalar(tp: Any, data: Any, path: FieldPath) -> Any:
    """Construct a type reference or leaf value.

    Raises:
        TypeCoercionError: If *data* is a dict carrying the class key on a leaf, which is
            built from one value, not from keys: the tag picks no class there, so the refusal
            names the key and the ``call:`` spec that computes a value the field accepts.

    Dev Notes:
        docs-dev/architecture/design-decisions/class-names-a-subclass-call-computes.md#class-names-a-subclass-call-computes
    """
    if _is_type_ref(tp):
        return _coerce_type_ref(tp, data, _spell_field_path(path))
    resolved = _resolve_type(tp)
    if _is_taggable_leaf(resolved) and isinstance(data, dict):
        return _construct_taggable_leaf(resolved, data, path)
    if isinstance(data, dict) and _defaults.CLASS_KEY in data:
        spelled = _spell_type(resolved)
        raise TypeCoercionError.leaf_takes_no_tag(data, spelled, _spell_field_path(path), _defaults.CALL_KEY)
    return read_once(_coerce_leaf, tp, data, _spell_field_path(path))


def _as_subclass(tp: Any, built: Any, path: FieldPath) -> Any:
    """Return :func:`as_subclass` of *built*, unless the dry pass holds an object in it, which it does not build.

    A builtin's subclass is the user's code, validating a value as a coercer does: called on
    plain values, it is called once, in the dry pass, its value kept for the real one
    (:func:`read_once`). What its call checks of an object it holds is checked once the
    object is, in the real pass.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#what-the-dry-pass-cannot-see
    """
    if _builtin_read_as(tp) is None:
        return built
    if phase() is Phase.DRY and holds_unbuilt(built):
        return built  # the plain builtin: a parent's ``*args`` or ``**kwargs`` still spreads it
    return read_once(as_subclass, tp, built, _spell_field_path(path))


def _construct_typed(tp: Any, data: Any, path: FieldPath) -> Any:  # noqa: PLR0911  # one return per kind
    """Dispatch construction on the shape :func:`_type_kind` names, after a pin and None are handled."""
    match _type_kind(tp):
        case _TypeKind.ANY:
            return _construct_any(data, path)
        case _TypeKind.UNION:
            return _construct_union(tp, data, path)
        case _TypeKind.NAMEDTUPLE:
            return _construct_namedtuple(tp, data, path)
        case _TypeKind.STRUCT:
            return _construct_struct_dispatch(tp, data, path)
        case _TypeKind.LIST | _TypeKind.SET | _TypeKind.FROZENSET:
            return _as_subclass(tp, _construct_collection(tp, data, path), path)
        case _TypeKind.TUPLE:
            return _as_subclass(tp, _construct_tuple(tp, data, path), path)
        case _TypeKind.DICT:
            return _as_subclass(tp, _construct_dict(tp, data, path), path)
        case _TypeKind.CALLABLE:
            return _resolve_callable_spec(data, tp, path=path, construct_fn=construct)
        case _TypeKind.TAGGABLE_LEAF | _TypeKind.LEAF:
            return _construct_scalar(tp, data, path)


def _construct_any(data: Any, path: FieldPath) -> Any:
    """Construct what an ``Any`` node holds of *data*: a spec's value, a container of ``Any`` nodes, or a leaf.

    A dict holding an opener, the class key among them, is a spec, read with every opener
    (:func:`resolve_held_spec`);
    any other dict is a ``dict[Any, Any]`` and a list a ``list[Any]``, so a spec at any depth
    is read too. A leaf is held as it is, a token as its text (:func:`_held_by_any`). A
    container in which nothing changed is returned as the very object given.

    Dev Notes:
        docs-dev/architecture/callables.md#an-any-node-reads-every-opener
    """
    if isinstance(data, dict):
        if holds_an_opener(data):
            return resolve_held_spec(data, path, construct)
        held = _construct_dict(dict[Any, Any], data, path)
        unchanged = all(
            type(hk) is type(k) and hk == k and hv is v
            for (hk, hv), (k, v) in zip(held.items(), data.items(), strict=True)
        )
        return data if unchanged else held
    if isinstance(data, list):
        items = [construct(Any, v, path=(*path, i)) for i, v in enumerate(data)]
        return data if all(h is v for h, v in zip(items, data, strict=True)) else items
    return _held_by_any(data)


def _is_typed_call(data: Any, tp: Any) -> bool:
    """True if *data* is a ``call:`` spec for a field of type *tp*, and that field is not a Callable.

    A ``call:`` key is a spec only where no member of the annotation could hold that key as data: a
    dict type and a Callable keep their own meaning, and a struct member named ``call``
    keeps the field's data. Beside an object opener, the class key or ``classfn``, the key is
    one of the fields of what that opener builds (:func:`~confarg._callable.opens_a_call`); a
    ``bind:`` beside ``call:`` is a second opener, which the call refuses.

    Dev Notes:
        docs-dev/architecture/callables.md#call-in-a-typed-field
    """
    return isinstance(data, dict) and opens_a_call(data) and _takes_typed_call(tp)


def is_a_call_at(data: Any, tp: Any) -> bool:
    """True if construction reads *data*, at a node of type *tp*, as a ``call:`` spec made there.

    A typed call (:func:`_is_typed_call`), or a Callable's own ``call:``: the one answer to
    whether a call's value is a call again at its node, a link of a chain made in its place.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own
    """
    if not isinstance(data, dict) or not opens_a_call(data):
        return False
    return _takes_typed_call(tp) or _type_kind(_resolve_type(tp)) is _TypeKind.CALLABLE


def _takes_typed_call(tp: Any, key: str = _defaults.CALL_KEY) -> bool:
    """True if a ``call:`` spec fills a field of type *tp*, its *key* (``call`` or ``args``) no member's.

    The type half of :func:`_is_typed_call`, which the CLI walk asks of a path, where there
    is no spec to read yet: no member of the annotation may hold ``call`` as data, nor *key*,
    which a member reached by that name keeps. A lone Callable has a ``call:`` of its own, and
    a dict type holds the key as data; in a union beside a member that reads specs, a Callable
    or ``Any``, neither does, and the call's value is the union's to take.

    Dev Notes:
        docs-dev/architecture/callables.md#call-in-a-typed-field
        docs-dev/architecture/callables.md#a-callable-beside-another-variant
    """
    tp = _resolve_type(tp)
    members = _union_branches(tp)
    reads_specs = len(members) > 1 and any(_reads_specs(m) for m in members)
    for member in members:
        if not reads_specs and _type_kind(member) in (_TypeKind.DICT, _TypeKind.CALLABLE):
            return False
        if _is_struct(member) and not {_defaults.CALL_KEY, key}.isdisjoint(_struct_member_names(member)):
            return False
    return True


def _reads_specs(tp: Any) -> bool:
    """True if a value of type *tp* is built from a callable spec it holds: a Callable or an ``Any``."""
    return _type_kind(_resolve_type(tp)) in (_TypeKind.CALLABLE, _TypeKind.ANY)


def spec_reading_variant(tp: Any, data: Any) -> Any:
    """Return the variant of the union *tp* that reads the dict *data* as a callable spec, None when none does.

    The one answer for construction and the merge. A union reads a dict holding an opener as
    its Callable variant's spec, or its ``Any`` variant's when it has no Callable, before any
    struct or dict variant tries it as data, unless a struct variant owns the key of an opener
    *data* holds. The class key is not an opener
    here: it selects a struct variant first, and only a class no struct variant holds is the
    spec (:func:`_construct_union_by_tag`). A ``call:`` is no variant's: the union takes its
    value (:func:`_takes_typed_call`).

    Dev Notes:
        docs-dev/architecture/callables.md#a-callable-beside-another-variant
    """
    if not isinstance(data, dict):
        return None
    present = {k for k in OPENERS if k in data} - {_defaults.CLASS_KEY, _defaults.CALL_KEY}
    return _opener_keys_reader(_union_args_no_none(tp), present) if present else None


def _opener_keys_reader(members: Sequence[Any], keys: set[str]) -> Any:
    """Return the variant among the union *members* that reads a spec holding the opener *keys*, None for none.

    The Callable, else the ``Any`` (:func:`_first_spec_reader`), unless a struct variant owns
    one of *keys*, which is then its data. The keys
    alone decide, so :func:`spec_reading_variant` asks it of a dict and :func:`opener_reader`
    of a key no value comes with.
    """
    if any(_is_struct_variant(rm := _resolve_type(m)) and keys & set(_struct_member_names(rm)) for m in members):
        return None
    return _first_spec_reader(members)


def opener_reader(tp: Any, opener: str) -> Any:
    """Return the type that reads the key *opener* at a node of type *tp* as a spec's, None when none does.

    The key's half of :func:`spec_reading_variant`, for registration, which has no value to
    read: a ``call:`` a field takes as a typed call is *tp*'s, which takes its value
    (:func:`_takes_typed_call`); any other opener is read by a Callable or an ``Any`` *tp* is,
    or in a union by the variant :func:`_opener_keys_reader` names; the class key selects a
    struct variant first (:func:`_construct_union_by_tag`), so it is the spec's only in a union
    holding none.

    Dev Notes:
        docs-dev/architecture/callables.md#a-callable-beside-another-variant
    """
    if opener == _defaults.CALL_KEY and _takes_typed_call(tp):
        return tp
    members = _union_branches(tp)
    if len(members) == 1:
        return members[0] if _reads_specs(members[0]) else None
    if opener != _defaults.CLASS_KEY:
        return _opener_keys_reader(members, {opener})
    if _holds_a_struct(members):
        return None
    return _first_spec_reader(members)


def _first_spec_reader(members: Sequence[Any]) -> Any:
    """Return the Callable among *members*, else the ``Any``, else None: the variant that builds what a spec names."""
    callables = [m for m in members if _type_kind(_resolve_type(m)) is _TypeKind.CALLABLE]
    return next(iter(callables), None) or next((m for m in members if _holds_anything(m)), None)


def _holds_a_struct(members: Sequence[Any]) -> bool:
    """True if one of the union's *members* is a struct, registered leaves included: a class a tag builds from keys."""
    return any(_is_struct(_resolve_type(m)) for m in members)


def tag_selects_a_variant(members: Sequence[Any]) -> bool:
    """True if the class key can select one of the union's *members*: a struct, a registered leaf, or a spec reader.

    A tag names a class to build from the keys beside it, which a struct variant, registered
    leaves included, is built from; a class no such variant holds is the spec of the Callable
    or the ``Any`` (:func:`_construct_union_by_tag`).

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
    """
    return _holds_a_struct(members) or _first_spec_reader(members) is not None


def tag_selects_a_class(tp: Any) -> bool:
    """True if the class key on a node of type *tp* selects a class, which construction imports to build.

    The one answer for every kind (:func:`tag_selects_a_variant` of the node's branches): a
    struct, a registered leaf a tag opens, a Callable or an ``Any`` reading the spec, or a union
    holding one, where :func:`tag_reading` answers ``SELECTS``. Elsewhere the key is a dict's or
    a sequence's data, or a tag refused unimported, so no pre-reader imports what it names.

    Dev Notes:
        docs-dev/architecture/types/construction.md#where-no-tag-selects-a-variant-that-reads-a-dict-holds-the-key-as-data
    """
    return tag_selects_a_variant(_union_branches(tp))


class TagReading(enum.Enum):
    """What a union reads a dict's key spelled as its tag as (:func:`tag_reading`)."""

    DATA = enum.auto()
    """A variant that reads a dict holds it as data, where the tag can select no variant."""
    REFUSED = enum.auto()
    """The tag, which can select no variant: refused before it is imported."""
    SELECTS = enum.auto()
    """The tag, naming the class of the variant to build, imported to select it."""

    @property
    def is_the_tag(self) -> bool:
        """True if the key is the tag, which construction dispatches on rather than reading as data."""
        return self in {TagReading.REFUSED, TagReading.SELECTS}


def tag_reading(tp: Any) -> TagReading:
    """Return what the union *tp* reads a dict's class key as: a variant's data, or the tag.

    The key is the tag where it can select a variant (:func:`tag_selects_a_variant`).
    Where it can select none, a variant that reads a dict, a ``dict``,
    a set, a sequence or a namedtuple, reads it as data, as it does alone; a union of variants
    that read no dict reads it as the tag, to refuse it as a leaf does. Construction, the
    merge's replace-or-refine reading and its walk, the tag pre-import and the default layer
    all ask it, so only a tag that selects a variant is ever imported.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
    """
    if tag_selects_a_class(tp):
        return TagReading.SELECTS
    # No Any variant is left: it reads specs, so the tag would have selected it.
    leaves = _leaf_variants(_union_args_no_none(tp))
    return TagReading.DATA if leaves.fixed or leaves.collections else TagReading.REFUSED


def reads_as_new_value(data: MergeDict, tp: Any) -> bool:  # noqa: PLR0911  # one return per kind
    """True if construction reads the dict *data*, at a field of type *tp*, as naming what it builds.

    So a key a lower layer set beside it cannot belong to it, and the merge lets *data* replace
    what lies below rather than refine it. It does where construction dispatches on a key
    rather than reading it as data: a typed call (:func:`_is_typed_call`), an opener on a
    Callable or an ``Any`` node, the class key on a struct or a leaf, and on a union of several
    members that reads it as the class key (:func:`tag_reading`). A union of several members
    reads an opener as its Callable or ``Any`` member would. An opener whose target is a dict
    holding no opener of its own (``{call: {k: 3}}``) refines the target below; a dict, a
    sequence, a struct owning the key and a union whose dict variant holds it hold it as data.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines
    """
    tp = _resolve_type(tp)
    if _is_typed_call(data, tp):
        return _names_a_target(data, (_defaults.CALL_KEY,))
    match _type_kind(tp):
        case _TypeKind.CALLABLE | _TypeKind.ANY:
            return _names_a_target(data, OPENERS)
        case _TypeKind.UNION:
            members = _union_branches(tp)
            if len(members) == 1:
                return reads_as_new_value(data, members[0])
            if _defaults.CLASS_KEY in data and tag_reading(tp).is_the_tag:
                return True
            reader = spec_reading_variant(tp, data)
            return reader is not None and reads_as_new_value(data, reader)
        case _TypeKind.STRUCT | _TypeKind.TAGGABLE_LEAF:
            return _defaults.CLASS_KEY in data
        case _TypeKind.LEAF:
            return _defaults.CLASS_KEY in data
        case _:
            return False


def _names_a_target(data: MergeDict, keys: Sequence[str]) -> bool:
    """True if *data* names a target under an opener of *keys*: anything but a delete or a dict holding no opener."""
    return any(
        k in data
        and not isinstance(data[k], _DeleteSentinel)
        and not (isinstance(data[k], dict) and not holds_an_opener(data[k]))
        for k in keys
    )


def construct(tp: Any, data: Any, *, path: FieldPath = ()) -> Any:
    """Construct a typed value from raw data.

    Dispatches to specialized constructors based on the target type.

    Args:
        tp: The target type to construct.
        data: The raw data to construct from.
        path: Where *data* sits below the target, one segment per step (a field or dict
            key by name, a sequence element by its integer index), which error messages
            name; ``()`` is the target itself.

    Returns:
        The constructed value matching the target type.

    Raises:
        MissingFieldError: If a required dataclass field is missing.
        TypeCoercionError: If a value cannot be coerced to the target type.
    """
    if isinstance(data, Unbuilt):
        return data  # a call's value in the dry pass: nothing to read until it is made
    tp = _resolve_type(tp)
    pinned = _try_pinned_dict(data)
    if pinned is not None:
        cast_tp, value = pinned
        _refuse_unheld_cast(tp, cast_tp, path)
        return read_once(_coerce_leaf, cast_tp, value, _spell_field_path(path))
    if _is_union(tp):
        # Before a None is taken and before any branch is tried: a branch refusing the value is
        # skipped, so an invalid Literal must not be left for the branch walk to meet.
        _refuse_a_forbidden_literal(tp, _spell_field_path(path))
    if data is None and _allows_none(tp):
        return None
    if _is_typed_call(data, tp):
        return resolve_typed_call(data, tp, path=path, construct_fn=construct)
    return _construct_typed(tp, data, path)


def _refuse_an_index_delete(data: dict[Any, Any], path: FieldPath) -> None:
    """Raise if an index of the index-keyed *data* holds a bare node delete.

    A file's ``"N": {__unset__: true}`` would leave nothing in the slot; a list deletes an
    index by ``__delete__``. Asked by both index readers of construction, which the merge's
    ``_apply_list_ops`` mirrors.

    Raises:
        TypeCoercionError: If a value of *data* is a delete.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning
    """
    for k, v in data.items():
        if isinstance(v, _DeleteSentinel):
            raise TypeCoercionError.index_unset(_defaults.UNSET_KEY, _defaults.DELETE_KEY, k, _spell_field_path(path))


def _indexed_dict_to_positions(
    tp: Any,
    data: dict[Any, Any],
    path: FieldPath,
    what: str,
) -> dict[int, Any]:
    """Map the keyed form of the fixed-length sequence *tp* to ``{position: value}``.

    Every key is read by :func:`~confarg._types._fixed_position`: an index as ``str()``
    writes one, or an integer, a negative one counting from the end, and a namedtuple's field
    name. Two keys naming one position are refused: one value spells each position once
    (BUG-312), a later write over another spelling being the merge's to reconcile (Q-1). A
    delete at a position is returned as it is, for the caller to read as the position unset
    (BUG-243).

    Args:
        tp: The fixed tuple or namedtuple type.
        data: The keyed dict to normalise.
        path: The construction path, which error messages name.
        what: Human-readable description of the target type for error messages.

    Raises:
        TypeCoercionError: on a key spelling one of the reserved list ops (``_merge.MERGE_OP_KEYS``
            — a marker, never the plain string, is the op), on an index out of range, or on a key
            naming no position (an unknown field of a namedtuple).

    Dev Notes:
        docs-dev/architecture/design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence
    """
    _refuse_a_position_spelled_twice(
        data,
        what,
        path,
        lambda k: _fixed_position(tp, k),
        list(_namedtuple_fields(tp)) if _is_namedtuple(tp) else None,
    )
    out, unknown = _read_index_keys(
        data,
        path,
        what,
        lambda k: _fixed_position(tp, k),
        len(_fixed_seq_types(tp) or ()),
    )
    if unknown and _is_namedtuple(tp):
        fields = list(_namedtuple_fields(tp))
        raise TypeCoercionError.unknown_fields(set(unknown), tp.__name__, _spell_field_path(path), fields)
    if unknown:
        raise TypeCoercionError.keys_not_indices(what, _spell_field_path(path), data)
    return out


def _read_index_keys(
    data: dict[Any, Any],
    path: FieldPath,
    what: str,
    position: Callable[[Any], int | None],
    length: int | None = None,
) -> tuple[dict[int, Any], list[Any]]:
    """Read the keys of the index-keyed *data* standing for the sequence *what*: ``({position: value}, unknown keys)``.

    The one reader of an index-keyed dict, for a list and a fixed-length sequence alike. A key
    is read by *position*, the kind's own rule: a fixed-length sequence's
    :func:`~confarg._types._fixed_position`, a list's :func:`~confarg._types._spelled_position`,
    which reads an index as ``str()`` writes one as the fixed-length rule does (Q-11).
    A key it reads as none is returned in the second list, for the caller to refuse in its own
    words. With a *length*, a key that spells an index past it is refused here.

    Raises:
        TypeCoercionError: On a key spelling one of the reserved list ops (``_merge.MERGE_OP_KEYS``
            -- a marker, never the plain string, is the op), or, with a *length*, on an index out
            of range.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#no-channel-types-an-op
    """
    out: dict[int, Any] = {}
    unknown: list[Any] = []
    for k, v in data.items():
        if isinstance(k, str) and k in MERGE_OP_KEYS:
            msg = (
                f"Cannot construct {what} at {_spelled_where(path)}:"
                f" {k!r} spells a list op, which only a configuration file writes"
            )
            raise TypeCoercionError(msg)
        if (read := position(k)) is not None:
            out[read] = v
        elif length is not None and (index := _spelled_position(k)) is not None:
            where = _spelled_where(_spell_field_path(path))
            msg = f"Cannot construct {what} at {where}: index {index} out of range for length {length}"
            raise TypeCoercionError(msg)
        else:
            unknown.append(k)
    return out, unknown


def _refuse_a_position_spelled_twice(
    data: dict[Any, Any],
    what: str,
    path: FieldPath,
    position: Callable[[Any], int | None],
    field_names: Sequence[str] | None = None,
) -> None:
    """Refuse *data*, the index-keyed form of the sequence *what*, if two of its keys name one position (BUG-312).

    A position is read by *position*, the kind's own rule (:func:`_fixed_position` for a
    fixed-length sequence, as the merge reads it; :func:`~confarg._types._spelled_position` for
    a list, where ``"-1"`` and ``"1"`` name two positions until a base resolves the negative
    one); a key it reads as none is left for the caller to refuse. With the *field_names* of a
    namedtuple, the message names the field a position is.
    """
    spellings: dict[Any, list[Any]] = {}
    for k in data:
        if (read := position(k)) is not None:
            spellings.setdefault(read, []).append(k)

    def reading(read: int, _: list[Any]) -> str:
        return f"name the field {field_names[read]}" if field_names is not None else f"name position {read}"

    _refuse_keys_read_as_one(lambda: what, spellings, path, reading)


def _call_struct(tp: Any, members: dict[str, Any], path: FieldPath) -> Any:
    """Call the struct *tp* at *path* with its *members*, keyed by parameter name.

    They are passed as :meth:`~confarg._types._CallShape.arguments` decides, as a ``bind:``
    or ``call:`` passes its arguments: a positional-only parameter by position (BUG-152), the
    ``*args`` list after the positional ones, the ``**kwargs`` mapping among the keywords.

    Raises:
        TypeCoercionError: If a positional parameter before the ``*args`` values is unset with
            no default, or a key under ``**kwargs`` names a parameter of its own.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
    """
    where = _spell_field_path(path)
    try:
        args, by_keyword = _init_params(tp).shape.arguments(members)
    except _PositionalGapError as e:
        raise TypeCoercionError.positional_gap(e.unset, e.later, _class_of(tp).__qualname__, where) from None
    except _KeywordOfAParameterError as e:
        leaf = _spell_field_path((*path, e.var, e.name))
        raise TypeCoercionError.keyword_of_a_parameter(e.name, e.var, _class_of(tp).__qualname__, leaf) from None
    # A parameterized generic is built by its class: calling the alias would stamp __orig_class__ on the instance.
    return _call_constructor(_class_of(tp), args, by_keyword, path)


def builds_from_nothing(tp: Any) -> bool:
    """Return whether construction builds a missing field typed *tp* from nothing, as it builds ``{}`` there.

    A struct does when every member it declares no default for builds from nothing in turn,
    at any depth; a registered leaf never does, nor a struct that demands its class key,
    which ``{}`` does not build either, nor a class reaching itself that way, whose build would
    not end. Construction builds such a field, the default layer lays its class's defaults
    there, and the union's struct match reads it as optional (:func:`_struct_needs`), so the
    three give one answer (BUG-304).

    It reads the constructor's defaults, which is a guess: a class whose empty call refuses
    all the same reads as missing once construction calls it (:func:`build_from_nothing`).

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-missing-field-built-from-nothing
    """
    return _builds_from_nothing(_resolve_type(tp), frozenset())


def _builds_from_nothing(tp: Any, reaching: frozenset[Any]) -> bool:
    """:func:`builds_from_nothing` of the resolved *tp*, which the classes in *reaching* hold a required field of."""
    if not _is_struct_variant(tp) or _demands_tag(tp) or tp in reaching:
        return False
    return not _struct_needs(tp, reaching | {tp})


def _struct_needs(tp: Any, reaching: frozenset[Any] = frozenset()) -> frozenset[str]:
    """Return the members of struct *tp* a value must give: those with no default that do not build from nothing.

    The union's struct match reads them as its required fields, and its ambiguity breakdown
    lists them so (:func:`builds_from_nothing`). *reaching* holds the classes whose required
    fields lead to *tp*, none of which builds from nothing below it.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-missing-field-built-from-nothing
    """
    flds = _struct_fields(tp)
    return frozenset(
        name
        for name in _struct_required(tp)
        if name not in flds or not _builds_from_nothing(_resolve_type(flds[name]), reaching)
    )


class _Naming(NamedTuple):
    """How the user named a class built from nothing: its name as written, and what its fields sit beside."""

    name: str
    beside: str


def build_from_nothing(build: Callable[[], Any], tp: Any, path: FieldPath, naming: _Naming | None = None) -> Any:
    """Return ``build()``, which builds *tp* from no key at all, reading a refused empty call.

    The one reader of "this class was asked to build from nothing, and refused": defaulting
    every ``__init__`` parameter does not promise that ``tp()`` works (``UUID``), so a
    ``TypeError`` out of the call means the guess was wrong. Where nothing was supplied (no
    *naming*: a defaulted field, the root), the value is missing, ``MissingFieldError``. Where
    a tag or an opener named the class, the user supplied it, so the refusal is a coercion
    naming the class and quoting Python's own text. Only an empty build is passed here, so a
    constructor's ``TypeError`` about supplied data still escapes as its own.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-class-built-from-nothing
    """
    try:
        return build()
    except (TypeError, ConstructorFailed) as raised:
        e = raised.error if isinstance(raised, ConstructorFailed) else raised
        if not isinstance(e, TypeError):
            raise
        if naming is None:
            raise MissingFieldError(path, _spell_type(tp)) from None
        raise TypeCoercionError.refused_empty_call(naming.name, _spell_field_path(path), str(e), naming.beside) from e


def _construct_named(cls: Any, data: MergeDict, path: FieldPath, naming: _Naming) -> Any:
    """Build exactly the class *cls* a tag or an opener named, from the keys *data* holds beside it.

    The one constructor of a named class. A Protocol class is refused before anything is called,
    since no key can make one buildable (BUG-296), and so is a class whose constructor is a
    Protocol's stub ``__init__``, which type checkers refuse to call. A class that is no struct is built as
    :func:`construct` builds it. A tag key in *data* would name a second class, so it is refused
    as an unknown field, unless *cls* declares a field of that spelling; a tag's own key never
    reaches here, its caller having taken it out. With no key, the class builds from nothing,
    and its refusal is a coercion naming it (:func:`build_from_nothing`, BUG-213, BUG-215).

    Dev Notes:
        docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#class-names-the-type-it-builds
        docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#a-protocol-class-is-refused-before-it-is-called
    """
    if is_protocol(_class_of(cls)):
        raise TypeCoercionError.names_a_protocol(naming.name, _spell_field_path(path))
    if isinstance(_class_of(cls), type) and (stub := stub_constructor(_class_of(cls))) is not None:
        raise TypeCoercionError.inherits_a_stub_constructor(naming.name, stub.__qualname__, _spell_field_path(path))
    if not _is_struct(cls):
        return construct(cls, data, path=path)
    flds = _struct_fields(cls)
    if _defaults.CLASS_KEY in data and _defaults.CLASS_KEY not in flds:
        raise TypeCoercionError.unknown_fields(
            [_defaults.CLASS_KEY],
            cls.__name__,
            _spell_field_path(path),
            sorted(flds),
        )
    if data:
        return _construct_struct(cls, data, path)
    return build_from_nothing(lambda: _construct_struct(cls, {}, path), cls, path, naming)


def _construct_struct(tp: Any, data: MergeDict, path: FieldPath) -> Any:
    """Construct a dataclass or plain-class instance from a dict of raw data.

    Every key of *data* is a field: a tag-shaped key *tp* declares no field for is refused as
    any unknown key is, its caller having taken out a key it read as the tag (BUG-303).
    """
    flds = _struct_fields(tp)
    defs = _struct_defaults(tp)
    omissible = _struct_omissible(tp)

    def refuse_unknown() -> Any:
        if extra := {k for k in data if k not in flds}:
            var = _var_params(tp).keyword
            raise TypeCoercionError.unknown_fields(extra, tp.__name__, _spell_field_path(path), sorted(flds), var)
        return _OMITTED

    def member(name: str, ft: Any) -> Any:
        fp = (*path, name)
        if name in data:
            return construct(ft, data[name], path=fp)
        if name in defs:
            return defs[name]
        if name in omissible:
            return _OMITTED
        if builds_from_nothing(ft):
            return build_from_nothing(lambda: _construct_struct(ft, {}, fp), ft, fp)
        raise MissingFieldError(fp, _spell_type(ft), descriptor=_self_defaulting_descriptor(tp, name))

    steps = [refuse_unknown, *(functools.partial(member, name, ft) for name, ft in flds.items())]
    _, *members = each(steps)
    kwargs = {name: value for name, value in zip(flds, members, strict=True) if value is not _OMITTED}
    return _call_struct(tp, kwargs, path)


#: What a step of :func:`each` returns for a member it leaves out.
_OMITTED: Any = object()


def _build_items(et: Any, data: Any, path: FieldPath) -> list[Any]:
    """Build a list of constructed items from sequence-like raw data.

    Args:
        et: The element type to construct each item as.
        data: The raw data (list, set, frozenset, tuple, or dict with integer keys).
        path: The construction path, which error messages name.

    Returns:
        A list of constructed items.

    Raises:
        TypeCoercionError: If data is not a sequence or dict with integer keys.
    """
    if isinstance(data, list | set | frozenset | tuple):
        return _each_item(et, data, path)
    if isinstance(data, dict):
        if ListOp.BASE in data:
            # CLI-produced dict with an explicit base list; apply ops in order.
            at = _merge_at(list[et])
            working = _apply_list_ops(_replace_base(data, _spell_field_path(path)), data, _spell_field_path(path), at)
            return _each_item(et, working, path)
        if ListOp.APPEND in data:
            # Append-only dict: apply all list ops (appends, deletions, index patches) against an empty base.
            working = _apply_list_ops([], data, _spell_field_path(path), _merge_at(list[et]))
            return _each_item(et, working, path)
        if ListOp.DELETE in data or ListOp.DELETE_AFTER in data:
            msg = (
                f"List deletion (the '-' operator) at {_spelled_where(path)} requires a base list to delete from,"
                " but no base list was provided. Supply the full list via a config file or other source."
            )
            raise TypeCoercionError(msg)
        if not data:
            return []
        what = "collection"  # a list, a set or a variable-length tuple
        positions, unknown = _read_index_keys(data, path, what, _spelled_position)
        if unknown:
            raise TypeCoercionError.keys_not_indices(what, _spell_field_path(path), data)
        _refuse_a_position_spelled_twice(data, what, path, _spelled_position)
        _refuse_an_index_delete(positions, path)
        neg = [k for k in positions if k < 0]
        if neg:
            msg = (
                f"Negative index/indices {sorted(neg)} at {_spelled_where(path)} require a base list to"
                " resolve against, but no base list was provided. Supply the full list via"
                " a config file or other source."
            )
            raise TypeCoercionError(msg)
        max_idx = max(positions)
        gaps = [i for i in range(max_idx + 1) if i not in positions]
        if gaps and not _allows_none(et):
            msg = (
                f"List at {_spelled_where(path)} has gap(s) at index/indices {gaps}:"
                f" when using index-keyed form, all indices 0-{max_idx} must be provided,"
                f" or the element type must be Optional."
            )
            raise TypeCoercionError(msg)
        return _each_item(et, [positions.get(i) for i in range(max_idx + 1)], path)
    raise TypeCoercionError.wrong_shape(
        _src_type(data),
        data,
        "collection",
        "sequence or dict with integer keys",
        _spell_field_path(path),
    )


def _each_item(et: Any, values: Iterable[Any], path: FieldPath) -> list[Any]:
    """Return each of *values* built as *et*, at its index below *path*: every refusal, where the dry pass collects."""
    return each(functools.partial(construct, et, v, path=(*path, i)) for i, v in enumerate(values))


def _construct_tuple(tp: Any, data: Any, path: FieldPath) -> tuple[Any, ...]:
    """Construct a tuple from raw data.

    Handles both fixed-length and variable-length (tuple[X, ...]) tuples.

    Args:
        tp: The tuple type.
        data: The raw data (list, tuple, or dict with integer keys).
        path: The construction path, which error messages name.

    Returns:
        The constructed tuple.

    Raises:
        TypeCoercionError: If data cannot be interpreted as a sequence.
    """
    tt = _tuple_types(tp)
    if tt is None:
        # variable length
        et = _elem_type(tp)
        return tuple(_build_items(et, data, path))

    if not isinstance(data, list | tuple | dict):
        raise TypeCoercionError.wrong_shape(
            _src_type(data),
            data,
            "tuple",
            "list, tuple, or dict with integer keys",
            _spell_field_path(path),
        )
    if isinstance(data, dict):
        data = _apply_carried_ops(data, tp, f"{tp}", path)
    if isinstance(data, list | tuple):
        # Too many positions, or too few where one left out holds no None.
        if len(data) > len(tt) or any(not _allows_none(t) for t in tt[len(data) :]):
            raise TypeCoercionError.wrong_length(_spell_type(tp), _spell_field_path(path), len(tt), data)
        seq = list(data)
    else:
        seq = _patched_positions(tp, tt, data, path)
    return tuple(
        each(
            functools.partial(_construct_position, tp, i, seq[i] if i < len(seq) else None, (*path, i))
            for i in range(len(tt))
        ),
    )


def _patched_positions(tp: Any, tt: Sequence[Any], data: MergeDict, path: FieldPath) -> list[Any]:
    """Lay a fixed tuple's index patch over the base it carries, ``_UNSET`` where neither fills a position."""
    base_seq: list[Any] = []
    patches = data
    if ListOp.BASE in data:
        # A deferred index patch carrying a base (e.g. a config list completed by --field.N).
        base_seq = _replace_base(data, _spell_field_path(path))
        if len(base_seq) > len(tt):
            raise TypeCoercionError.wrong_length(_spell_type(tp), _spell_field_path(path), len(tt), base_seq)
        patches = {k: v for k, v in data.items() if k != ListOp.BASE}
    seq = [base_seq[i] if i < len(base_seq) else _UNSET for i in range(len(tt))]
    # A patch refines what the base holds at its position, as the merge would have.
    at = _merge_at(tp)
    for i, v in _indexed_dict_to_positions(tp, patches, path, _spell_type(tp)).items():
        if isinstance(v, _DeleteSentinel):
            seq[i] = _UNSET  # the position is unset (BUG-243)
        elif i < len(base_seq):
            seq[i] = _merge_existing_value(seq[i], v, _spell_field_path((*path, i)), at.child(str(i), None, None))
        else:
            seq[i] = v
    return seq


# A fixed tuple's position that neither a base nor a patch filled.
_UNSET: Any = object()


def _construct_position(tp: Any, i: int, value: Any, path: FieldPath) -> Any:
    """Construct the position *i* of the fixed tuple *tp*, an unset one as :func:`unset_position` fills it."""
    et = (_tuple_types(tp) or [])[i]
    if value is _UNSET and (value := unset_position(tp, i)) is _UNSET:
        raise MissingFieldError(path, _spell_type(et))
    return construct(et, value, path=path)


def unset_position(tp: Any, i: int) -> Any:
    """Return what construction fills position *i* of the fixed-length *tp* with when unset, ``_UNSET`` if nothing.

    A namedtuple field's class default, and a fixed tuple's ``None`` where its type takes
    ``None``; elsewhere the position is a missing field. The one answer construction and the
    default layer share, which lays it so that a reference reads what the field builds to
    (BUG-243).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-fixed-length-delete-unsets-a-position.md#a-fixed-length-delete-unsets-a-position
    """
    if _is_namedtuple(tp):
        return _namedtuple_defaults(tp).get(list(_namedtuple_fields(tp))[i], _UNSET)
    positions = _fixed_seq_types(tp) or []
    return None if i < len(positions) and _allows_none(positions[i]) else _UNSET


def _construct_dict(tp: Any, data: Any, path: FieldPath) -> dict[Any, Any]:
    """Construct a typed dict from raw data.

    Args:
        tp: The dict type (e.g. dict[str, int]).
        data: The raw data dict.
        path: The construction path, which error messages name.

    Returns:
        The constructed dict with coerced keys and constructed values.

    Raises:
        TypeCoercionError: If data is not a dict, holds a list op the merge recorded, or holds
            two keys the dict reads as one (:meth:`~confarg._merge.MergeAt.key_identity`, BUG-312).

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#one-value-holds-each-key-once
    """
    kt, vt = _dict_kv(tp)
    if not isinstance(data, dict):
        raise TypeCoercionError.wrong_shape(_src_type(data), data, "dict", "dict", _spell_field_path(path))
    if op := next((k for k in data if isinstance(k, ListOp)), None):
        raise TypeCoercionError.list_op_on(str(op), "dict", _spell_field_path(path))

    def reading(identity: Any, keys: list[Any]) -> str:
        if _type_kind(_resolve_type(kt)) is _TypeKind.ANY:
            return f'read as the key "{identity}"'  # JSON's spelling, as the merge reads it
        return f"read as the key {_spell_key(read_key(kt, keys[0], path))}"  # a key it refuses is refused as such

    _refuse_keys_read_as_one(lambda: _spell_type(tp), _key_index(data, _merge_at(tp)), path, reading)
    # A key and its value are refused apart, each entry's key first.
    steps = [
        step
        for k, v in data.items()
        for step in (
            functools.partial(read_key, kt, k, path),
            functools.partial(construct, vt, v, path=(*path, str(k))),
        )
    ]
    built = each(steps)
    return dict(zip(built[::2], built[1::2], strict=True))


def _refuse_keys_read_as_one(
    what: Callable[[], str],
    index: dict[Any, list[Any]],
    path: FieldPath,
    reading: Callable[[Any, list[Any]], str],
) -> None:
    """Refuse the value *what* names at *path* if *index* files two of its keys under one identity.

    *index* holds each key the value spells under what its type reads it as, a dict's by
    :meth:`~confarg._merge.MergeAt.key_identity`, a fixed-length sequence's by its position;
    *reading* says what the first such keys are, for the message, and *what* spells the type,
    asked only for one. One value holds each key once: the merge carries every spelling a
    source wrote, and only construction would keep one of them, so no entry is dropped for
    another (BUG-312).

    Raises:
        TypeCoercionError: Naming every spelling of the first key spelled twice.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#one-value-holds-each-key-once
    """
    for identity, keys in index.items():
        if len(keys) > 1:
            raise TypeCoercionError.keys_read_as_one(what(), _spell_field_path(path), keys, reading(identity, keys))


def _spell_key(key: Any) -> str:
    """Spell a key as a message names what a dict reads it as: text quoted, a member by its class and name."""
    if isinstance(key, enum.Enum):
        return f"{type(key).__name__}.{key.name}"
    return repr(key) if isinstance(key, str) else str(key)


def read_key(kt: Any, key: Any, path: FieldPath) -> Any:
    """Return the key *key* of a dict at *path* as its key type *kt* reads it.

    Every channel spells a key as text, a file's included, so a string key is read as a token:
    converted as a flag's value is. A union reads it as it reads a token value, each variant in
    stealing rank, so ``dict[int | str, V]`` reads ``1`` as the int and ``a`` as the text, and
    ``dict[int | None, V]`` reads ``null`` as ``None``; a union holding a variant no key is read
    as, ``int | tuple[int, int]``, is refused as such a key type alone is, as ``dump()`` refuses
    it. Construction and the merge's key identity both read a key through it.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#which-keys-are-one-key
    """
    token = _StrToken(key) if isinstance(key, str) else key
    union = _is_union(rkt := _resolve_type(kt))
    if not _reads_as_a_key(rkt):
        raise TypeCoercionError.unsupported_leaf(_spell_type(kt), _spell_field_path(path))
    try:
        if union or _is_type_ref(rkt):
            return construct(kt, token, path=path)
        return read_once(_coerce_leaf, kt, token, _spell_field_path(path))
    except TypeCoercionError as e:
        where = _spell_field_path(path)
        # A key has no position of its own: the refusal names it as a key of the dict, with the reason a leaf gives
        # beyond the key being no value of it, and the reasons of a union's variants, as a value's refusal does.
        because = None if union else _variant_reason(e, where, token)
        raise TypeCoercionError.cannot_read_key(
            key,
            _spell_type(kt),
            where,
            because,
            refused=e if union else None,
        ) from None


_UNION_NO_MATCH: object = object()

#: Each variant a union tried and the refusal it raised, in the order tried.
type _Refusals = list[tuple[Any, BaseException]]

#: The kinds of variant read from one value, a tag opening a registered leaf aside: a dict, a list
#: or a tuple handed to one is no shape of it, whatever its refusal says (:func:`_variant_reasons`).
_READ_FROM_ONE_VALUE = frozenset({_TypeKind.LEAF, _TypeKind.TAGGABLE_LEAF})


def _first_that_builds(candidates: Sequence[Any], build: Callable[[Any], Any], refusals: _Refusals) -> Any:
    """Return what *build* builds of the first of *candidates* it builds, or _UNION_NO_MATCH.

    The one walk that tries candidates in turn: a candidate's refusal is kept in *refusals*
    and the next is tried, but an ambiguity met building one ends the walk, raised as itself,
    as the union's own position raises it, so no later candidate takes a value an earlier one
    could not tell apart (BUG-288).

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-ambiguity-met-inside-a-variant-ends-the-walk
    """
    for candidate in candidates:
        try:
            with failing_fast():
                return build(candidate)
        except AmbiguousUnionError:
            raise
        except (ConfargError, TypeError) as e:
            refusals.append((candidate, e))
    return _UNION_NO_MATCH


def _first_constructible(variants: list[Any], data: Any, path: FieldPath, refusals: _Refusals) -> Any:
    """Construct *data* as the first of *variants* that accepts it, or return _UNION_NO_MATCH.

    Each variant that refuses it is kept in *refusals* with its refusal, which the union's own
    refusal gives the reason of; an ambiguity ends the walk (:func:`_first_that_builds`).
    """
    return _first_that_builds(variants, lambda var: construct(var, data, path=path), refusals)


def _reads_none_word(all_args: list[Any], data: Any) -> bool:
    """Return whether a union of *all_args* could have read *data* as a none word, so its failure offers the remedy.

    Only a token is read as one, and only for a union counting ``None`` among its variants: a
    file writes ``None`` as its own null, and its ``"none"`` stays a string. A lone value the
    parser shaped — a ``_UnionSeqText``, or the one-item list holding a ``_LoneRunText`` — is
    read as the lone token it was written as, which could have spelled ``None``, even when
    resolution computed its text; :func:`_selects_none` selects ``None`` off a token alone.

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
    """
    lone_run = isinstance(data, list) and len(data) == 1 and isinstance(data[0], _LoneRunText)
    return types.NoneType in all_args and (isinstance(data, (_StrToken, _UnionSeqText)) or lone_run)


def _selects_none(all_args: list[Any], data: Any) -> bool:
    """Return whether a union of *all_args* reads *data* as ``None``: a token spelling a none word.

    The one test for selecting ``None`` off a value; computed text spelling ``none`` is a
    value, as a file's is. The CLI parser asks it too, to store a lone none-word run bare, as
    the environment stores it, rather than as a one-item list.

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
    """
    return types.NoneType in all_args and isinstance(data, _StrToken) and data.lower() in _NONE_TOKENS


def _construct_single_variant_union(
    all_args: list[Any],
    non_none: list[Any],
    data: Any,
    path: FieldPath,
) -> Any:
    """Construct a union that has exactly one non-None variant.

    A token spelling a none word is ``None``. Any other value is the variant's, and fails with
    the variant's own error; for a token, that error also says how to pass ``None``.

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
    """
    if _selects_none(all_args, data):
        return None
    if not _reads_none_word(all_args, data):
        return construct(non_none[0], data, path=path)
    with decorating((TypeCoercionError, MissingFieldError), lambda e: e._with_none_remedy()):
        return construct(non_none[0], data, path=path)


def _construct_union_by_tag(tp: Any, non_none: list[Any], data: MergeDict, path: FieldPath) -> Any:
    """Construct a value of the union *tp*, whose variants other than None are *non_none*, using its class tag field.

    The candidates are every ``_is_struct`` variant, registered leaves included: a tag names a
    class to build from fields, which is the one thing a leaf stays open to. A class no
    candidate holds is the spec of the variant that reads specs, a Callable or else an ``Any``,
    when the union has one; a tag that does not import is refused either way.

    A union with no such candidate and no such variant refuses the tag as a leaf does, before
    importing it: no class it could name would be taken. Such a union reaches the refusal only
    when no variant reads a dict either, which would hold the key as data (:func:`tag_reading`).

    Dev Notes:
        docs-dev/architecture/design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in
        docs-dev/architecture/callables.md#an-any-node-reads-every-opener
        docs-dev/architecture/types/construction.md#a-tag-no-variant-takes
    """
    reader = _first_spec_reader(non_none)
    structs = [rv for v in non_none if _is_struct(rv := _resolve_type(v))]
    if reader is None and not structs:
        spelled = _spell_type(tp)
        raise TypeCoercionError.union_takes_no_tag(data, spelled, _spell_field_path(path), _defaults.CALL_KEY)
    tag = data[_defaults.CLASS_KEY]
    cls = _import_class_by_path(tag, _spell_field_path(path))
    if is_protocol(cls):
        raise TypeCoercionError.names_a_protocol(tag, _spell_field_path(path))
    # Each variant the tagged class is a subclass of, by its class, with the class bound as it binds it.
    matching = [(_class_of(rv), b) for rv in structs if (b := _tagged_struct(cls, rv)) is not None]
    variant_classes = list(dict.fromkeys(c for c, _ in matching))
    if len(variant_classes) > 1:
        raise AmbiguousUnionError(
            f"Class {tag!r} at {_spelled_where(path)} matches multiple union variants: "
            + ", ".join(dotted_name(c) for c in variant_classes),
        )
    if matching:
        cleaned = {k: v2 for k, v2 in data.items() if k != _defaults.CLASS_KEY}
        built = _construct_bound_tag([b for _, b in matching], cleaned, path, _Naming(tag, "class key"))
        return _implementing(variant_classes[0], built, tag, path)
    if reader is not None:
        # A class no variant holds is the spec of the variant that reads one, which builds the class it names.
        return construct(reader, data, path=path)
    valid_variants = sorted(dotted_name(rv) for rv in structs)
    twin = script_twin(cls, lambda c: any(_tagged_struct(c, rv) is not None for rv in structs))
    raise TypeCoercionError.tag_fits_no_variant(tag, valid_variants, _spell_field_path(path), twin=twin)


def _try_construct_union_struct(dc_vars: list[Any], data: MergeDict, path: FieldPath, refusals: _Refusals) -> Any:
    """Try structural disambiguation then fallback for struct variants.

    Returns _UNION_NO_MATCH if no struct variant accepts the data, each refusal kept in *refusals*.
    """
    matches = _disambiguate_struct(dc_vars, data)
    if len(matches) == 1:
        return construct(matches[0], data, path=path)
    if len(matches) > 1:
        raise AmbiguousUnionError(_ambiguous_union_msg(matches, data, path))
    return _first_constructible(dc_vars, data, path, refusals)


def _try_fixed_seq_variants(fixed_vars: list[Any], data: Any, path: FieldPath, refusals: _Refusals) -> Any:
    """Try the fixed-arity sequence variants; returns _UNION_NO_MATCH if none accept data.

    A namedtuple variant belongs here beside ``tuple[X, Y]``: both take exactly their arity
    of positional values, so both are filtered on the arity ``_fixed_seq_types`` reports.

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#leaf-coercion
    """
    if not (fixed_vars and isinstance(data, list | tuple | dict)):
        return _UNION_NO_MATCH
    if isinstance(data, list | tuple):
        data_len = len(data)
    else:
        indices = [_spelled_position(k) for k in data]
        # A key spelling no index, or a pending list op, leaves the arity unknown.
        data_len = -1 if None in indices else max((i for i in indices if i is not None), default=-1) + 1
    candidates = (
        [v for v in fixed_vars if len(_fixed_seq_types(_resolve_type(v)) or ()) == data_len] if data_len >= 0 else []
    ) or fixed_vars
    return _first_constructible(candidates, data, path, refusals)


def _try_coll_variants(coll_vars: list[Any], data: Any, path: FieldPath, refusals: _Refusals) -> Any:
    """Try constructing from collection variants; returns _UNION_NO_MATCH if none accept data."""
    if not (coll_vars and isinstance(data, dict | list | tuple | set | frozenset)):
        return _UNION_NO_MATCH
    return _first_constructible(coll_vars, data, path, refusals)


class _LeafVariants(NamedTuple):
    """A union's variants that are no struct, by the rung of ``_construct_union_leaf`` that tries them."""

    fixed: list[Any]
    collections: list[Any]
    scalars: list[Any]
    anything: list[Any]


def _leaf_variants(non_none: list[Any]) -> _LeafVariants:
    """Sort the non-``None`` variants *non_none* of a union into the rungs a value meets them on."""
    anything = [v for v in non_none if _holds_anything(v)]
    leaf_vars = [v for v in non_none if not _is_struct_variant(_resolve_type(v)) and v not in anything]
    fixed = [v for v in leaf_vars if _fixed_seq_types(_resolve_type(v)) is not None]
    collections = [
        v
        for v in leaf_vars
        if v not in fixed and (_is_dict(_resolve_type(v)) or _is_varlen_collection(_resolve_type(v)))
    ]
    scalars = [v for v in leaf_vars if v not in fixed and v not in collections]
    return _LeafVariants(fixed, collections, scalars, anything)


def _ranked_scalar_variants(all_args: list[Any], scalar_leaf_vars: list[Any], data: Any) -> list[Any]:
    """Return the scalar variants *data* is offered to, in stealing rank, ``None`` among them for a none word.

    Every value is ranked, a token and a file's value alike: only a token is converted, but any
    value is recognized by a variant that names it. ``None`` is ranked among the variants rather
    than taken first, and only a token's none word brings it in.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    with_none = scalar_leaf_vars + ([types.NoneType] if _reads_none_word(all_args, data) else [])
    return _steal_order(with_none, key=_resolve_type)


def _first_scalar_variant_taking(
    ordered: list[Any],
    all_args: list[Any],
    data: Any,
    path: FieldPath,
    *,
    refusals: _Refusals | None = None,
) -> tuple[Any, Any] | None:
    """Return the first variant of *ordered* that takes *data* with the value it builds, None when none does.

    The one walk of a union's scalar variants, for construction and for what an expression
    reads. ``None`` is the one variant not built by ``_construct_scalar``: only a none word
    selects it, never the empty token ``_coerce_leaf`` accepts for a bare ``None`` target. A
    module that fails while a type reference imports it is not a refusal, and stops the union.
    Each refusal is kept in *refusals*, where construction gives one.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    for var in ordered:
        vr = _resolve_type(var)
        if vr is types.NoneType:
            if _selects_none(all_args, data):
                return var, None
            continue
        try:
            return var, _construct_scalar_variant(var, data, path)
        except (TypeCoercionError, SymbolNotFoundError, ValueError, TypeError) as e:
            if refusals is not None:
                refusals.append((var, e))
    return None


def _construct_scalar_variant(var: Any, data: Any, path: FieldPath) -> Any:
    """Build *data* as the scalar variant *var*: a Callable from the spec it names, any other leaf as one.

    Raises:
        SymbolNotFoundError: If a Callable's path names nothing, which the walk reads as a refusal.
        SymbolImportError: If a module on a path exists but fails while it is imported.
    """
    if _type_kind(_resolve_type(var)) is _TypeKind.CALLABLE:
        return _resolve_callable_spec(data, var, path=path, construct_fn=construct)
    # Not _coerce_leaf: it cannot build type refs (`type`, `type[X]`).
    # See docs-dev/architecture/types/stealing-rule.md#stealing-rule.
    return _construct_scalar(var, data, path)


def _coerce_scalar_variants(
    all_args: list[Any],
    scalar_leaf_vars: list[Any],
    data: Any,
    path: FieldPath,
    *,
    refusals: _Refusals,
) -> Any:
    """Coerce data to one of the scalar leaf variants, in stealing rank; returns _UNION_NO_MATCH on failure.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    ordered = _ranked_scalar_variants(all_args, scalar_leaf_vars, data)
    taken = _first_scalar_variant_taking(ordered, all_args, data, path, refusals=refusals)
    return _UNION_NO_MATCH if taken is None else taken[1]


def read_union_leaf(tp: Any, value: Any) -> Any:
    """Return what an expression reads of the leaf *value* at the union *tp*: the value a variant builds, or *value*.

    The variant is the one construction picks, through the same walk: *value*
    reads as the object, the number or the bool that variant builds, so a token ``5`` at
    ``int | str`` reads ``5`` and a file's ``1`` at ``float | str`` reads ``1.0``. Text, which
    the ``str`` variant takes, reads as written, and so does a value no variant takes, for
    construction to refuse.
    A Callable variant is skipped, so the reading builds no callable, and the reading never
    warns: construction warns of what it builds.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    all_args = _union_args(tp)
    scalars = _leaf_variants(_union_args_no_none(tp)).scalars
    ordered = [v for v in _ranked_scalar_variants(all_args, scalars, value) if not _is_callable(_resolve_type(v))]
    taken = _quietly_taking(ordered, all_args, value)
    if taken is None or _resolve_type(taken[0]) is str:
        return value
    return taken[1]


def _quietly_taking(ordered: list[Any], all_args: list[Any], value: Any) -> tuple[Any, Any] | None:
    """Return the first variant of *ordered* that takes *value* with what it builds, as a reading that warns of nothing.

    The walk of :func:`_first_scalar_variant_taking`, for a caller that reads which variant a
    value would build and builds nothing itself: construction warns of what it builds, so a
    float overflow met while reading is silenced.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FloatOverflowWarning)
        return _first_scalar_variant_taking(ordered, all_args, value, ())


def _construct_union_leaf(
    all_args: list[Any],
    non_none: list[Any],
    data: Any,
    path: FieldPath,
    *,
    refusals: _Refusals,
) -> Any:
    """Construct a union value by trying leaf variants in priority order.

    A built instance of a struct or an unsupported-leaf variant is first taken by that variant
    (:func:`_instance_variant`).
    An ``Any`` variant is the last rung: it takes what every other variant refused. A value no
    variant accepts fails naming the whole union and, on a line each, the reason of each variant
    that says more than that (FEAT-46), the struct variants' already in *refusals*; for a
    token, the refusal also says how to pass ``None`` (BUG-162).

    Dev Notes:
        docs-dev/architecture/types/construction.md#an-optional-field-fails-as-its-variant
        docs-dev/architecture/types/construction.md#an-any-variant-is-tried-last
        docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
    """
    instance_of = _instance_variant(non_none, data)
    if instance_of is not None:
        return construct(instance_of, data, path=path)

    fixed_vars, coll_vars, scalar_leaf_vars, any_vars = _leaf_variants(non_none)

    result = _try_fixed_seq_variants(fixed_vars, data, path, refusals)
    if result is not _UNION_NO_MATCH:
        return result

    result = _try_coll_variants(coll_vars, data, path, refusals)
    if result is not _UNION_NO_MATCH:
        return result

    result = _coerce_scalar_variants(all_args, scalar_leaf_vars, data, path, refusals=refusals)
    if result is not _UNION_NO_MATCH:
        return result

    # A lone value (e.g. `--input hello` for `bool | list[str]`) that no scalar variant
    # accepts becomes a one-element list. Only a _UnionSeqText gets this fallback: its item is
    # a token when the value is one, and the value resolution computed otherwise (BUG-366).
    if isinstance(data, _UnionSeqText):
        item = _StrToken(data) if isinstance(data, _StrToken) else str(data)
        result = _try_coll_variants(coll_vars, [item], path, refusals)
        if result is not _UNION_NO_MATCH:
            return result

    if any_vars:
        return construct(any_vars[0], data, path=path)

    variant_names = " | ".join(_spell_type(v) for v in all_args)
    if isinstance(data, dict) and ListOp.BASE in data:
        # A patch the merge deferred with its base ({__base__: base, **patch}) is a sequence
        # patch; every variant refused it above, so the first sequence variant tried has its
        # own refusal name the key it cannot place, where printing *data* would show the
        # merge's internal base key (BUG-200).
        seq_var = next((v for v in (*fixed_vars, *coll_vars) if _is_seq_variant(v)), None)
        if seq_var is not None:
            construct(seq_var, data, path=path)
    raise TypeCoercionError.cannot_coerce_to_union(
        _src_type(data),
        data,
        variant_names,
        _spell_field_path(path),
        reasons=_variant_reasons(non_none, refusals, data, path),
        none_sentinel=_reads_none_word(all_args, data),
    )


def _variant_reasons(non_none: list[Any], refusals: _Refusals, data: Any, path: FieldPath) -> list[tuple[str, str]]:
    """Return each variant of *non_none* that refused *data* with a reason saying more than the union's, spelled.

    In the union's order, each by the last refusal *refusals* keeps for it, which
    :func:`~confarg.exceptions._variant_reason` reads: a refusal saying only that *data* is no
    value of the variant, or not of its shape, gives none. A scalar leaf refuses a dict, a list
    or a tuple on its shape whatever it says, a format hint, a tag it cannot take or, for a leaf a tag
    opens, the tag the dict lacks, so it gives none there either. Text a channel meant as JSON,
    which is none, is refused by a variant reading the shape it opens for the decode error.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-union-refusal-names-each-variants-reason
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    spelled = _spell_field_path(path)
    container = isinstance(data, dict | list | tuple)
    reasons = []
    for variant in non_none:
        if isinstance(data, _IllFormedJson) and _reads_json_shape(variant, data[0]):
            reasons.append((_spell_type(variant), f"invalid JSON: {data.decode_error()}"))
            continue
        if container and _type_kind(_resolve_type(variant)) in _READ_FROM_ONE_VALUE:
            continue
        refused = [e for v, e in refusals if v is variant]
        if refused and (reason := _variant_reason(refused[-1], spelled, data)) is not None:
            reasons.append((_spell_type(variant), reason))
    return reasons


def _construct_union(tp: Any, data: Any, path: FieldPath) -> Any:
    """Construct a value for a Union type.

    Tries tag-based disambiguation, structural disambiguation for struct
    (dataclass or plain-class) variants, and finally leaf coercion in order.
    A tag-shaped key is the tag only where the union reads it as one
    (:func:`tag_reading`): not where a variant that reads a dict holds it as
    data. A ``None`` reaching here is no
    value the union holds outright, :func:`construct` having taken it where the
    union counts ``None``, so it meets the variants as any value does (BUG-298).

    Args:
        tp: The Union type.
        data: The raw data.
        path: The construction path, which error messages name.

    Returns:
        The constructed value matching one of the Union variants.

    Raises:
        AmbiguousUnionError: If multiple dataclass variants match structurally.
        TypeCoercionError: If no variant can accept the data.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-union-without-none-takes-no-none
    """
    all_args = _union_args(tp)
    non_none = _union_args_no_none(tp)

    if len(non_none) == 1:
        return _construct_single_variant_union(all_args, non_none, data, path)

    refusals: _Refusals = []
    if isinstance(data, dict) and _defaults.CLASS_KEY in data and tag_reading(tp).is_the_tag:
        return _construct_union_by_tag(tp, non_none, data, path)

    reader = spec_reading_variant(tp, data)
    if reader is not None:
        return construct(reader, data, path=path)

    dc_vars = [v for v in non_none if _is_struct_variant(_resolve_type(v))]
    if isinstance(data, dict) and dc_vars:
        result = _try_construct_union_struct(dc_vars, data, path, refusals)
        if result is not _UNION_NO_MATCH:
            return result

    return _construct_union_leaf(all_args, non_none, data, path, refusals=refusals)


def _instance_variant(non_none: list[Any], data: Any) -> Any:
    """Return the struct or unsupported-leaf variant among *non_none* that holds the built instance *data*, or None.

    The variant the dump picks (:func:`first_holding_variant`), so a value is read by
    the variant it is written by; a dict, a list or a tuple is read by shape instead, and a
    variant with a coercion takes what its coercion takes, in the leaf walk.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-built-instance-is-taken-as-it-is
    """
    if isinstance(data, dict | list | tuple):
        return None
    variant = first_holding_variant([_resolve_type(v) for v in non_none], data)
    match None if variant is None else _type_kind(variant):
        case _TypeKind.STRUCT:
            return variant
        case _TypeKind.LEAF if not _is_coercible_leaf(variant):
            return variant
        case _:
            return None


def _struct_matches_value(tp: Any, value: Any) -> bool:
    """Check if value could be a valid dict for struct tp."""
    return isinstance(value, dict) and _builds_by_fields(tp, value, _field_keys(value))


def _bool_matches_value(value: Any) -> bool:
    """Check if value is compatible with bool."""
    if isinstance(value, bool):
        return True
    if isinstance(value, _StrToken):
        return value.lower() in (_TRUTHY | _FALSY)
    return False


def _int_matches_value(value: Any) -> bool:
    """Check if value is compatible with int: a native int, or a token the int coercion reads, ``0x10``, not ``017``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return True
    return isinstance(value, _StrToken) and _int_from_text(value) is not None


def _float_matches_value(value: Any) -> bool:
    """Check if value is compatible with float: a native float, or a token the float coercion reads (``0x10`` too)."""
    if isinstance(value, float) and not isinstance(value, bool):
        return True
    return isinstance(value, _StrToken) and _float_from_text(value) is not None


def _literal_matches_value(tp: Any, value: Any) -> bool:
    """Check if value matches any member of a Literal type."""
    vals = _literal_values(tp)
    if isinstance(value, _StrToken):
        s = str(value)
        return any(str(v) == s for v in vals)
    return any(type(v) is type(value) and v == value for v in vals)


_SCALAR_MATCHES: dict[type, Any] = {
    bool: _bool_matches_value,
    int: _int_matches_value,
    float: _float_matches_value,
    str: lambda v: isinstance(v, str),
}


def _value_matches_type(value: Any, tp: Any) -> bool:
    """Check if a raw value could match the target type structurally.

    Used during union disambiguation to test whether a value is compatible
    with a candidate type.

    Args:
        value: The raw value to check.
        tp: The candidate type.

    Returns:
        True if the value could plausibly be coerced to the target type.
    """
    tp = _resolve_type(tp)
    if value is None:
        return _allows_none(tp)
    if _is_struct_variant(tp):
        return _struct_matches_value(tp, value)
    if (scalar := _scalar_read_as(tp) or tp) in _SCALAR_MATCHES:
        return _SCALAR_MATCHES[scalar](value)
    if _is_literal(tp):
        return _literal_matches_value(tp, value)
    return True


def _ambiguous_union_msg(matches: list[Any], data: MergeDict, path: FieldPath) -> str:
    """Build a diagnostic AmbiguousUnionError message with per-variant field breakdowns.

    A field is listed as required where the struct match reads it so (:func:`_struct_needs`),
    so the breakdown says why the value matched: a field built from nothing is optional. The
    remedy offers the class key, naming the first match by the dotted path it imports by.
    """
    lines = [
        f"Ambiguous union at {_spelled_where(path)}: cannot distinguish between "
        + ", ".join(m.__name__ for m in matches)
        + ".",
    ]
    for var in matches:
        required = _struct_needs(var)
        optional = sorted(n for n in _struct_fields(var) if n not in required)
        parts = []
        if required:
            parts.append("required: " + ", ".join(sorted(required)))
        if optional:
            parts.append("optional: " + ", ".join(optional))
        lines.append(f"  {var.__name__}: {'; '.join(parts) if parts else '(no fields)'}")
    provided = _field_keys(data)
    lines.append(f"Provided fields: {sorted(str(k) for k in provided) if provided else '(none)'}")
    example = dotted_name(_class_of(matches[0]))
    lines.append(f"To select a variant add a {_defaults.CLASS_KEY!r} key, e.g. {_defaults.CLASS_KEY!r}: {example!r}.")
    return "\n".join(lines)


def _structurally_matches(var: Any, keys: set[str | ListOp]) -> bool:
    """Return True if var's fields cover keys and every field it needs is among them (:func:`_struct_needs`)."""
    return _struct_needs(var).issubset(keys) and keys.issubset(_struct_fields(var))


def _field_keys(data: MergeDict) -> set[str | ListOp]:
    """Return the keys of *data* a struct would read as fields: all but the class key, which no member spells."""
    return set(data) - {_defaults.CLASS_KEY}


def _disambiguate_struct(variants: list[Any], data: MergeDict) -> list[Any]:
    """Filter struct union variants to those construction builds *data* as by its fields (:func:`_builds_by_fields`).

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-variant-that-demands-its-tag-takes-no-untagged-value
    """
    keys = _field_keys(data)
    return _refined(_built_by_fields(variants, data, keys), data, keys)


def _built_by_fields(variants: list[Any], data: MergeDict, keys: set[str | ListOp]) -> list[Any]:
    """Return the struct *variants*, resolved, that construction builds *data*, whose fields are *keys*, as."""
    return [rv for var in variants if _builds_by_fields(rv := _resolve_type(var), data, keys)]


class StructMatch(NamedTuple):
    """What construction's struct match makes of a union's dict before resolution.

    Attributes:
        variant: The one struct variant it picks, None where it picks none or several.
        deferred: Whether it decided nothing because a value it would read is an expression.
    """

    variant: Any
    deferred: bool = False


def struct_variant_matched_before_resolution(tp: Any, data: MergeDict) -> StructMatch:
    """Return the struct variant of the union *tp* that construction's struct match builds *data* as, if one.

    The match :func:`_disambiguate_struct` makes, asked before resolution, by the default
    layer: one variant when the match picks one, none when it picks none or several. Where
    the keys leave several and a value it would read is an expression, it is deferred
    (:func:`~confarg.dictexpr.contains_expression`): the value step would read the text
    where construction reads what it resolves to. A variant only the fallback that tries
    each struct would build is none too, as finding it runs the class.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#tier-1-defaults-read-without-running-code
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
    """
    variants = [v for v in _union_args_no_none(tp) if _is_struct_variant(_resolve_type(v))]
    keys = _field_keys(data)
    candidates = _built_by_fields(variants, data, keys)
    if len(candidates) > 1 and any(contains_expression(data[k]) for k in keys if isinstance(k, str)):
        return StructMatch(None, deferred=True)
    matches = _refined(candidates, data, keys)
    return StructMatch(matches[0] if len(matches) == 1 else None)


def _refined(candidates: list[Any], data: MergeDict, keys: set[str | ListOp]) -> list[Any]:
    """Keep the struct *candidates* *data*'s values tell apart, all of them where they tell none apart.

    Two steps, each key's value read by :class:`_ValueReading`: the candidates whose field types
    take every value, then, among them, those whose field type steals each value at its first
    rank. Each key ranks among the same candidates, so two keys ranking different candidates
    first keep them all, and the match stays ambiguous whatever order the keys come in.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-struct-match-reads-a-value-as-its-field-types-union.md#a-struct-match-reads-a-value-as-the-union-of-its-field-types
    """
    if len(candidates) <= 1:
        return candidates
    readings = [_ValueReading.of(candidates, key, data[key]) for key in keys if isinstance(key, str)]
    taking = [i for i in range(len(candidates)) if all(r.takes(i) for r in readings)]
    if not taking:
        return candidates
    first = [i for i in taking if all(i in r.first_among(taking) for r in readings)]
    return [candidates[i] for i in first or taking]


class _ValueReading(NamedTuple):
    """How one key's value meets the struct candidates of a union, by the field type each declares at the key.

    The value meets the scalar variants of every candidate's field type, a union's spread into
    its own, as a union of leaves reads a value (:func:`_first_scalar_variant_taking`); the
    variants that take it are kept in stealing rank.
    """

    variants: list[list[Any]]
    unread: list[list[Any]]
    taking: list[Any]
    value: Any

    @classmethod
    def of(cls, candidates: list[Any], key: str, value: Any) -> _ValueReading:
        """Read *value* at *key* of each of *candidates*."""
        variants = [
            [_resolve_type(v) for v in (_union_args(ft) if _is_union(ft) else [ft])]
            for ft in (_struct_fields(var)[key] for var in candidates)
        ]
        all_args = list(dict.fromkeys(v for vs in variants for v in vs))
        scalars = _leaf_variants([v for v in all_args if v is not types.NoneType]).scalars
        ordered = _ranked_scalar_variants(all_args, scalars, value)
        taking = [v for v in ordered if _quietly_taking([v], all_args, value) is not None]
        # What the walk does not read: a struct, a collection, ``Any``, and ``None`` for a ``None`` value.
        unread = [[v for v in vs if v not in scalars and (v is not types.NoneType or value is None)] for vs in variants]
        return cls(variants, unread, taking, value)

    def takes(self, i: int) -> bool:
        """Return whether candidate *i*'s field type takes the value: a variant of it does, in the walk or by its match.

        The match (:func:`_value_matches_type`) is asked only of the variants the walk does not
        read: ``None``, a nested struct, a collection, ``Any``. A scalar variant the walk refused
        takes nothing, though the match answers ``True`` for a type it does not know, an
        ``Enum`` among them.
        """
        return any(v in self.variants[i] for v in self.taking) or any(
            _value_matches_type(self.value, v) for v in self.unread[i]
        )

    def first_among(self, candidates: list[int]) -> set[int]:
        """Return the *candidates* holding a variant that takes the value at the first rank any of theirs takes it at.

        A tie within that rank keeps every candidate holding a taker: declaration order tells
        no struct apart. Where no variant of theirs takes the value, it ranks none of them first.

        Dev Notes:
            docs-dev/architecture/types/stealing-rule.md#stealing-rule
        """
        ranks = {i: [_steal_rank(v) for v in self.taking if v in self.variants[i]] for i in candidates}
        held = [r for rs in ranks.values() for r in rs]
        if not held:
            return set(candidates)
        return {i for i, rs in ranks.items() if min(held) in rs}


def _builds_by_fields(var: Any, data: MergeDict, keys: set[str | ListOp]) -> bool:
    """Return whether construction builds struct *var* from *data*, whose fields are *keys*, by those fields.

    As :func:`_construct_struct_dispatch` builds it: a struct that demands its class key
    (:func:`_demands_tag`) builds nothing from a value carrying none; any struct by its fields
    covering *keys*.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-variant-that-demands-its-tag-takes-no-untagged-value
    """
    if _demands_tag(var) and _defaults.CLASS_KEY not in data:
        return False
    return _structurally_matches(var, keys)


def _construct_by_class_path(tp: type, data: MergeDict, path: FieldPath) -> Any:
    """Import the class the class key names, validate it is a subclass of tp, and construct it."""
    tag = data[_defaults.CLASS_KEY]
    cls = _import_class_by_path(tag, _spell_field_path(path))
    if is_protocol(cls):
        # A sub-Protocol inherits its parent's stubs, so it would read as one that does not implement it.
        raise TypeCoercionError.names_a_protocol(tag, _spell_field_path(path))
    bound = _tagged_struct(cls, tp)
    if bound is None and _is_typeddict(tp):
        raise TypeCoercionError.tag_names_another_than_the_typeddict(
            tag,
            dotted_name(_class_of(tp)),
            _spell_field_path(path),
        )
    if bound is None:
        call = _defaults.CALL_KEY
        # A parameterized field names its arguments: the class may subclass its class, but never be one bound so.
        parent = repr(tp) if _generic_origin(tp) is not None else dotted_name(tp)
        twin = script_twin(cls, lambda c: _tagged_struct(c, tp) is not None)
        target = _class_of(tp)
        if is_protocol(target) and isinstance(cls, type) and (reason := class_conforms(cls, target)) is not None:
            protocol = dotted_name(target) if _generic_origin(tp) is None else repr(tp)
            raise TypeCoercionError.tag_does_not_implement(tag, protocol, reason, _spell_field_path(path), twin=twin)
        raise TypeCoercionError.tag_not_a_subclass(tag, parent, _spell_field_path(path), call, twin=twin)
    cleaned = {k: v for k, v in data.items() if k != _defaults.CLASS_KEY}
    return _implementing(_class_of(tp), _construct_named(bound, cleaned, path, _Naming(tag, "class key")), tag, path)


def _implementing(target: Any, built: Any, tag: Any, path: FieldPath) -> Any:
    """Return *built*, which a class tag under *target* named; refuse it where it leaves a Protocol's data member out.

    A data member often exists only once the instance is built, so it is checked on the
    instance, after the methods were checked on the class at the tag.

    Raises:
        TypeCoercionError: If *target* is a Protocol and *built* lacks one of its data members.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#data-members-are-checked-on-the-built-instance
    """
    if isinstance(built, Unbuilt):
        return built  # checked on the instance, which the dry pass does not build
    if is_protocol(target) and (reason := instance_conforms(built, target)) is not None:
        raise TypeCoercionError.tag_does_not_implement(tag, dotted_name(target), reason, _spell_field_path(path))
    return built


def _construct_bound_tag(bound: list[Any], data: MergeDict, path: FieldPath, naming: _Naming) -> Any:
    """Build the class a union's tag names, bound as each variant of its class binds it, the first that builds.

    Several variants share the class only when they are one generic parameterized apiece
    (``Box[int] | Box[str]``): the tag names the class, and the value picks the binding, in
    declaration order, an ambiguity met in one ending the walk (:func:`_first_that_builds`).
    The last binding refuses as itself.

    Dev Notes:
        docs-dev/architecture/types/introspection.md#a-tag-binds-the-class-it-names-through-its-bases
        docs-dev/architecture/types/construction.md#an-ambiguity-met-inside-a-variant-ends-the-walk
    """
    built = _first_that_builds(bound[:-1], lambda candidate: _construct_named(candidate, data, path, naming), [])
    return _construct_named(bound[-1], data, path, naming) if built is _UNION_NO_MATCH else built


def construct_named_class(
    cls: type,
    data: MergeDict,
    *,
    path: FieldPath,
    name: str,
    opener: str,
) -> Any:
    """Build exactly *cls* from *data*, whatever subclasses it has.

    *cls* is the class a callable spec names: the one the class key names, or the owner a
    ``classfn:`` path names. Subclass dispatch has nothing left to choose, as after a class
    key selected the class, and both are built by one constructor, :func:`_construct_named`.
    *name* is the class as the spec wrote it and *opener* the key that named it, which a
    refusal quotes.

    Dev Notes:
        docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#class-names-the-type-it-builds
    """
    return _construct_named(cls, data, path, _Naming(name, f"{opener!r} opener"))
