# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Serialization of dataclass instances to plain dicts: the state an object holds, as a record.

Dev Notes:
    docs-dev/architecture/types/serialization.md#serialization
"""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import inspect
import math
import warnings
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from confarg import _defaults
from confarg._callable import _serialize_callable, _SpecWriter, promote_bare_spec
from confarg._conformance import is_protocol
from confarg._depth import MAX_DEPTH
from confarg._import import dotted_name, imports_back, qualified_name
from confarg._listops import _copied_if_changed
from confarg._merge import ListOp, _DeleteSentinel
from confarg._typedload._coerce import (
    _LEAF_SERIALIZERS,
    _is_struct_variant,
    _registered_leaf_of,
    _type_kind,
    _TypeKind,
)
from confarg._typedload._construct import _spell_key, construct
from confarg._typedload._holding import ABSENT, _find_variant_type, _holds, member_value
from confarg._types import (
    _class_of,
    _ConfargStr,
    _demands_tag,
    _dict_kv,
    _elem_type,
    _init_params,
    _is_dc,
    _is_list,
    _is_struct,
    _is_typeddict,
    _namedtuple_fields,
    _registration_key,
    _resolve_type,
    _spell_type,
    _struct_state_fields,
    _tagged_struct,
    _tuple_types,
    _union_args_no_none,
)
from confarg._unwritten import (
    is_unwritten_text,
    spec_beside_fields,
    unwritten_key_text,
    unwritten_text,
    warn_unwritten,
)
from confarg.exceptions import ConfargError, ConfargWarning, FieldPath, _spell_field_path, _spelled_where

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Hashable, Iterable


@dataclass(frozen=True)
class _DumpOptions:
    """The options of one dump, which every serializer passes down as they are."""

    native_types: tuple[type, ...] = ()
    """The registered leaf types written as the objects they are, not as their serialized form."""
    action: str = "dump the value"
    """What the dump is, for a refusal: ``dump Config``."""
    strict: bool = False
    """Whether what nothing can write is refused rather than written as a placeholder: a configuration is written."""
    open_at: dict[int, FieldPath] = field(default_factory=dict, compare=False)
    """The id of each value being serialized, on the path to the one being serialized now, and its position."""


def _unwritten(held: str, path: FieldPath, opts: _DumpOptions, reason: str, refusal: ConfargError | None = None) -> str:
    """Return the placeholder naming *held* written at *path*, with a :class:`ConfargWarning` saying *reason*.

    Raises:
        ConfargError: If the dump is strict: *refusal*, or one saying *reason*.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#what-nothing-can-write-is-a-placeholder
    """
    where = _spelled_where(path)
    if opts.strict:
        raise refusal or ConfargError(f"Cannot {opts.action} at {where}: {reason}.")
    placeholder = unwritten_text(held)
    warn_unwritten(f"Value at {where}", placeholder, reason)
    return placeholder


def _unsupported_reason(cls: type) -> str:
    """Return why no configuration writes an instance of *cls*, naming what makes it one."""
    name = qualified_name(cls)
    return f"{name} is no leaf type confarg writes; confarg.register_leaf_type({cls.__name__}, ...) makes it one"


@contextlib.contextmanager
def _opened(instance: Any, path: FieldPath, opts: _DumpOptions) -> Generator[str | None]:
    """Hold *instance* open at *path* for the scope, yielding None, or the placeholder that stands for it.

    The depth is the length of *path*. Past the bound, or below itself, *instance* is written as
    a placeholder, and the walk stops there. The same instance entered again at its own position
    (a union serializing it as its variant) is no cycle, and was opened by the first entry.

    Raises:
        ConfargError: If the dump is strict and *path* is deeper than ``_depth.MAX_DEPTH``, or
            *instance* is a value being serialized above it, which contains itself.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-configuration-nests-at-most-64-levels
    """
    held = qualified_name(type(instance))
    if len(path) > MAX_DEPTH:
        refusal = ConfargError.too_deep(opts.action, path, MAX_DEPTH)
        yield _unwritten(held, path, opts, f"it nests deeper than {MAX_DEPTH} levels", refusal)
        return
    holder = opts.open_at.get(id(instance))
    if holder is not None:
        if len(holder) < len(path):
            refusal = ConfargError.holds_itself(opts.action, path, holder)
            above = _spelled_where(holder) if holder else "the configuration root"
            yield _unwritten(held, path, opts, f"it is {above}, a value that contains itself", refusal)
            return
        yield None
        return
    opts.open_at[id(instance)] = path
    try:
        yield None
    finally:
        del opts.open_at[id(instance)]


def _check_native_types(native_types: Iterable[type]) -> tuple[type, ...]:
    """Return *native_types* as a tuple of the registered leaf types they read through.

    A parameterized form names the class whose registration reads it (:func:`_registration_key`),
    so ``re.Pattern[str]`` keeps a pattern as ``re.Pattern`` does: the dump looks a value up by
    its class.

    Raises:
        TypeError: If one is no registered leaf type: nothing else is serialized to a form
            it could be kept from.
    """
    native = tuple(native_types)
    for tp in native:
        if _registration_key(tp) not in _LEAF_SERIALIZERS:
            msg = f"native_types names {_spell_type(tp, as_written=True)}, which is no registered leaf type"
            raise TypeError(msg)
    return tuple(_registration_key(tp) for tp in native)


def _serialize(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> Any:
    """Return *instance*, of the declared type *tp*, as dicts, lists and leaves, *path* its path below the instance.

    Each leaf is a value every config writer holds, an object whose registered type
    ``opts.native_types`` names, or a placeholder (:func:`_unwritten`). A value *tp* does not
    hold is written as an ``Any`` node writes it.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it
    """
    tp = _resolve_type(tp)
    if instance is None:
        return None
    if not _holds(tp, instance):
        return _serialize_any(instance, path, opts)
    with _opened(instance, path, opts) as cut:
        return cut if cut is not None else _serialize_by_type(tp, instance, path, opts)


def _serialize_by_type(  # noqa: PLR0911  # one return per kind
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> Any:
    """Dispatch serialization on the shape :func:`_type_kind` names, after None is handled."""
    match _type_kind(tp):
        case _TypeKind.UNION:
            return _serialize_union(tp, instance, path, opts)
        case _TypeKind.NAMEDTUPLE:
            return _serialize_namedtuple(tp, instance, path, opts)
        case _TypeKind.STRUCT:
            return _serialize_declared_struct(tp, instance, path, opts)
        case _TypeKind.LIST | _TypeKind.SET | _TypeKind.FROZENSET:
            return _serialize_collection(tp, instance, path, opts)
        case _TypeKind.TUPLE:
            return _serialize_tuple(tp, instance, path, opts)
        case _TypeKind.DICT:
            return _serialize_dict(tp, instance, path, opts)
        case _TypeKind.CALLABLE:
            return _serialize_callable(instance, path, _spec_writer(opts))
        case _TypeKind.ANY:
            return _serialize_any(instance, path, opts)
        case _TypeKind.TAGGABLE_LEAF | _TypeKind.LEAF:
            return _serialize_typed_leaf(tp, instance, path, opts)


def _serialize_typed_leaf(tp: Any, instance: Any, path: FieldPath, opts: _DumpOptions) -> Any:
    """Write the leaf *instance* where the leaf type *tp* is declared.

    A struct of another class than *tp*, such as a subclass of a registered leaf, is written as
    its class key beside its fields, which keeps the class its parent's form would lose; any
    other value, a class among them, as its form (:func:`_writable_leaf`).

    Dev Notes:
        docs-dev/architecture/types/serialization.md#a-leaf-is-written-as-its-form-a-struct-of-another-class-as-its-spec
    """
    cls = type(instance)
    if cls is not tp and not isinstance(instance, type) and _is_struct(cls):
        return _tagged_spec(cls, instance, path, opts)
    return _writable_leaf(tp, instance, path, opts)


def _writable_leaf(tp: Any, instance: Any, path: FieldPath, opts: _DumpOptions) -> Any:
    """Return the leaf *instance* as :func:`_serialize_leaf` writes it, or a placeholder when no writer holds that form.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#what-nothing-can-write-is-a-placeholder
    """
    form = _serialize_leaf(tp, instance, opts.native_types, checked=False)
    if form is None or isinstance(form, str | int | float | list | tuple | dict):
        return form
    if _registered_leaf_of(form) in opts.native_types:
        return form
    return _unwritten(qualified_name(type(instance)), path, opts, _unsupported_reason(type(instance)))


def _serialize_any(instance: Any, path: FieldPath, opts: _DumpOptions) -> Any:
    """Serialize what an ``Any`` node holds by its runtime type, as the spec of what it holds.

    A dict and a list are walked, each item an ``Any`` node in turn; a tuple or a set is
    written as the list a file holds. Any other value is written by :func:`_held_object_form`.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#an-any-node-dumps-the-spec-of-what-it-holds
    """
    if instance is None:
        return None

    def item(value: Any, key: str | int) -> Any:
        return _serialize_any(value, (*path, key), opts)

    with _opened(instance, path, opts) as cut:
        if cut is not None:
            return cut
        if isinstance(instance, dict):
            return _written_dict(Any, instance, path, opts, item)
        if isinstance(instance, list | tuple | set | frozenset):
            items = [item(v, i) for i, v in enumerate(instance)]
            if isinstance(instance, set | frozenset):
                items.sort(key=_sort_key)
            return items
        return _held_object_form(instance, path, opts)


def _held_object_form(instance: Any, path: FieldPath, opts: _DumpOptions) -> Any:
    """Return what an ``Any`` node writes *instance*, no container, as: a leaf's form, a callable's spec, a struct's.

    A registered leaf is written as its form, unless it is a struct of a subclass registered
    only through an ancestor, whose form would lose its class; a callable as a Callable field
    writes it, a bare path opened into its ``bind:`` form, since an ``Any`` node reads a bare
    string as text; a struct as the spec the class key opens beside its fields. Anything else
    is a placeholder.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#an-any-node-dumps-the-spec-of-what-it-holds
    """
    cls = type(instance)
    leaf_tp = _registered_leaf_of(instance)
    a_leaf = leaf_tp is not None and (leaf_tp is cls or callable(instance) or not _is_struct(cls))
    if a_leaf or isinstance(instance, str | int | float | enum.Enum):
        return _writable_leaf(None, instance, path, opts)
    if callable(instance):
        spec = _serialize_callable(instance, path, _spec_writer(opts))
        return promote_bare_spec(spec) if isinstance(spec, str) and not is_unwritten_text(spec) else spec
    if _is_struct(cls):
        return _tagged_spec(cls, instance, path, opts)
    return _unwritten(qualified_name(cls), path, opts, _unsupported_reason(cls))


def _spec_writer(opts: _DumpOptions) -> _SpecWriter:
    """Return how a callable's spec writes what it holds in this dump.

    A callable instance, or a method's owner, is a struct, its fields written as their types
    say; an argument is written as the parameter it fills is typed
    (:func:`~confarg._callable.argument_types`), as a field of that type is.

    Dev Notes:
        docs-dev/architecture/callables.md#round-trip
    """
    return _SpecWriter(
        fields=lambda owner, at: _serialize_struct(type(owner), owner, at, opts),
        argument=lambda tp, value, at: _serialize(tp, value, at, opts),
        unwritten=lambda at, held, reason: _unwritten(held, at, opts, reason),
        strict=opts.strict,
    )


def _tagged_spec(cls: type, instance: Any, path: FieldPath, opts: _DumpOptions) -> dict[str, Any]:
    """Return the struct *instance* of class *cls* as the class key beside its fields."""
    fields = _serialize_struct(cls, instance, path, opts)
    return spec_beside_fields(_defaults.CLASS_KEY, _class_path(cls, checked=False), fields, path, strict=opts.strict)


def _serialize_collection(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> list[Any]:
    """Serialize a list, set, or frozenset."""
    et = _elem_type(tp)
    if _is_list(tp):
        return [_serialize(et, v, (*path, i), opts) for i, v in enumerate(instance)]
    items = [_serialize(et, v, path, opts) for v in instance]
    return sorted(items, key=_sort_key)


def _serialize_namedtuple(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> dict[str, Any]:
    """Serialize a namedtuple instance to a dict keyed by field name."""
    flds = _namedtuple_fields(tp)
    out: dict[str, Any] = {}
    for name, ft in flds.items():
        value = getattr(instance, name)
        fp = (*path, name)
        out[name] = _serialize(ft, value, fp, opts)
    return out


def _untaggable_implementer(tp: Any, instance: Any) -> bool:
    """Return whether *instance* implements the Protocol *tp* without being a struct: a ``str``, a registered leaf.

    No class key names it under a Protocol, so the struct and a union's struct variant both
    write it as an ``Any`` node writes it.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-conforming-class-that-is-no-struct-is-built-as-under-any
    """
    struct_protocol = _type_kind(tp) is _TypeKind.STRUCT and is_protocol(_class_of(tp))
    return struct_protocol and _type_kind(type(instance)) is not _TypeKind.STRUCT


def _serialize_declared_struct(tp: Any, instance: Any, path: FieldPath, opts: _DumpOptions) -> Any:
    """Serialize a struct instance where *tp* is declared: the fields of the class it is written as, and its tag.

    It is tagged where the type alone does not name its class: an instance of a subclass, and
    any instance of a struct that demands its tag (:func:`_demands_tag`), its own class's included.

    A value no class key names (:func:`_untaggable_implementer`) is written as an ``Any`` node writes it.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#serialization
    """
    if _untaggable_implementer(tp, instance):
        return _serialize_any(instance, path, opts)
    written, tagged = _declared_struct_written_as(tp, instance)
    out = _serialize_struct(written, instance, path, opts)
    return _with_tag(written, out, path, opts) if tagged else out


def _declared_struct_written_as(tp: Any, instance: Any) -> tuple[Any, bool]:
    """Return the struct *instance* is written as where the struct *tp* is declared, and whether its class key is.

    The class key is written where the type alone does not name the class: for an instance of a
    subclass, and for any instance of a struct that demands it (:func:`_demands_tag`).
    """
    written = _written_struct(tp, instance)
    return written, written is not tp or _demands_tag(tp)


def struct_written_as(tp: Any, instance: Any) -> tuple[Any, bool] | None:
    """Return the struct *instance* is written as where *tp* is declared, and whether its class key is.

    As the dump writes it: a declared struct by :func:`_declared_struct_written_as`; a union's
    struct variant with its class key when another variant than None stands beside it, else as
    that variant declared; and, under ``Any`` or a union no variant of which holds it, any struct
    with its class key. None for a value written as no struct: one no struct holds, a Protocol's
    implementer that is no struct, or one at a type of another kind.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#a-union-writes-its-struct-variant-with-its-class-key
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#which-defaults-are-laid
    """
    tp = _resolve_type(tp)
    kind = _type_kind(tp)
    if kind is _TypeKind.UNION:
        variant = _find_variant_type(tp, instance)
        if variant is not None and _is_struct_variant(variant) and not _untaggable_implementer(variant, instance):
            if len(_union_args_no_none(tp)) == 1:
                return _declared_struct_written_as(variant, instance)
            return _written_struct(variant, instance), True
        kind = _TypeKind.ANY if variant is None or variant is Any else None
    elif kind is _TypeKind.STRUCT and _holds(tp, instance) and not _untaggable_implementer(tp, instance):
        return _declared_struct_written_as(tp, instance)
    cls = type(instance)
    if kind is _TypeKind.ANY and _is_struct(cls) and _registered_leaf_of(instance) is None and not callable(instance):
        return cls, True
    return None


def _serialize_struct(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> dict[str, Any]:
    """Serialize the members an instance holds as the struct *tp*, writing no tag.

    A TypedDict's value holds its members as keys, an absent one left out, as the value leaves
    it. A member the instance does not hold, or whose reading raises, is written as a placeholder
    (:func:`_unwritten`).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-typeddict-is-a-struct-of-its-keys.md#an-absent-key-stays-absent
        docs-dev/architecture/design-decisions/the-object-dump-writes-state.md#a-plain-class-dumps-the-parameters-it-holds
    """
    flds = _struct_state_fields(tp)
    out: dict[str, Any] = {}
    keyed = _is_typeddict(tp)
    for name, ft in flds.items():
        fp = (*path, name)
        try:
            value = member_value(tp, instance, name) if keyed else _held_attribute(instance, name)
        except _NotHeldError as e:
            reason = _unheld_member_reason(tp, instance, name, class_attribute=e.class_attribute)
            refusal = ConfargError(f"Cannot serialize {type(instance).__name__} at {_spelled_where(path)}: {reason}.")
            out[name] = _unwritten("not held", fp, opts, reason, refusal)
            continue
        except Exception as e:  # noqa: BLE001 # a property may raise anything; the dump records it
            reason = f"reading it raised {type(e).__name__}: {e}"
            refusal = ConfargError(f"Cannot serialize {type(instance).__name__} at {_spelled_where(path)}: {reason}.")
            out[name] = _unwritten("not held", fp, opts, reason, refusal)
            continue
        if value is ABSENT:
            continue
        out[name] = _serialize(ft, value, fp, opts)
    return out


def _written_struct(tp: Any, instance: Any) -> Any:
    """Return the struct *instance* is written as where *tp* is declared, *tp* itself or the instance's own class.

    Its own class, when a tag naming it builds where *tp* is declared, is written with that tag
    (:func:`_with_tag`), by the struct and by a union alike.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#serialization
    """
    actual_tp = type(instance)
    if actual_tp is _class_of(tp) or not _is_struct(actual_tp):
        return tp
    bound = _tagged_struct(actual_tp, tp)
    return tp if bound is None else bound


def _with_tag(written: Any, out: dict[str, Any], path: FieldPath, opts: _DumpOptions) -> dict[str, Any]:
    """Return *out*, the fields of an instance at *path*, followed by the class key naming *written*.

    A member spelled like an object opener goes under a placeholder key (:func:`spec_beside_fields`).

    Dev Notes:
        docs-dev/architecture/types/serialization.md#serialization
    """
    target = _class_path(_class_of(written), checked=False)
    tagged = spec_beside_fields(_defaults.CLASS_KEY, target, out, path, strict=opts.strict)
    del tagged[_defaults.CLASS_KEY]
    return {**tagged, _defaults.CLASS_KEY: target}


class _NotHeldError(AttributeError):
    """The instance holds no value under a member's name; *class_attribute* if only its class spells one."""

    def __init__(self, name: str, *, class_attribute: bool) -> None:
        super().__init__(name)
        self.class_attribute = class_attribute


def _held_attribute(instance: Any, name: str) -> Any:
    """Return the value *instance* holds as *name*: an instance attribute, a slot, a descriptor's or ``__getattr__``'s.

    A plain class attribute is the class's value, not the instance's, so it is not held, unless
    *name* is a dataclass field, which reads it as the instance's value (:func:`_reads_as_field`).

    Raises:
        _NotHeldError: If the instance holds nothing under *name*.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-object-dump-writes-state.md#a-plain-class-dumps-the-parameters-it-holds
    """
    try:
        static = inspect.getattr_static(instance, name)
    except AttributeError:
        # Nothing static spells it, so only the instance's own __getattr__ can answer.
        try:
            return getattr(instance, name)
        except AttributeError:
            raise _NotHeldError(name, class_attribute=False) from None
    own = getattr(instance, "__dict__", None)
    if (
        not (isinstance(own, dict) and name in own)
        and not hasattr(type(static), "__get__")
        and not _reads_as_field(instance, name, static)
    ):
        raise _NotHeldError(name, class_attribute=True)
    try:
        return getattr(instance, name)
    except AttributeError:
        raise _NotHeldError(name, class_attribute=False) from None


def _reads_as_field(instance: Any, name: str, attribute: Any) -> bool:
    """Return whether the class attribute *attribute* is the value of *instance*'s dataclass field *name*.

    A dataclass field reads a class attribute as the instance's value, its declared default or a
    subclass's override; a descriptor with a ``__set__`` is no value, it is what the field is set through.
    An ``InitVar`` or a ``ClassVar`` is no field: its class attribute is the class's default, which
    the instance does not hold.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-object-dump-writes-state.md#a-dataclass-dumps-the-fields-it-stores
    """
    cls = type(instance)
    is_field = dataclasses.is_dataclass(cls) and any(f.name == name for f in dataclasses.fields(cls))
    return is_field and not hasattr(type(attribute), "__set__")


def _unheld_member_reason(tp: Any, instance: Any, name: str, *, class_attribute: bool) -> str:
    """Return why *instance* writes no value for its member *name*, which it does not hold.

    A dataclass field set through a descriptor with no ``__get__`` is named as such: it was
    set, and nothing reads it back.

    Dev Notes:
        docs-dev/architecture/types/introspection.md#a-descriptor-typed-field-takes-what-its-__set__-takes
    """
    cls_name = type(instance).__name__
    if _is_dc(tp):
        static = type(inspect.getattr_static(type(instance), name, None))
        if hasattr(static, "__set__") and not hasattr(static, "__get__"):
            return (
                f"field '{name}' of {cls_name} is set through its descriptor {static.__name__},"
                " which has no __get__ to read it back"
            )
        return f"field '{name}' of {cls_name} is not set on the instance"
    constructor = getattr(_init_params(tp).constructor, "__name__", "__init__")
    held = (
        f"only the class attribute {cls_name}.{name} is set, not one on the instance"
        if class_attribute
        else f"not accessible on the instance as self.{name}"
    )
    return f"field '{name}' is declared in {cls_name}.{constructor} but {held}"


def _serialize_union(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> Any:
    """Serialize a Union value as the variant that holds it.

    A struct variant is written with its class key when another variant than None stands beside
    it; alone beside None, it is written as a field of its type would be. A leaf variant is
    written bare, its type visible from its value and its field.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#a-union-writes-its-struct-variant-with-its-class-key
    """
    variant_tp = _find_variant_type(tp, instance)
    if variant_tp is None or _untaggable_implementer(variant_tp, instance):
        return _serialize_any(instance, path, opts)
    if not _is_struct_variant(variant_tp):
        return _serialize(variant_tp, instance, path, opts)
    if len(_union_args_no_none(tp)) == 1:
        return _serialize_declared_struct(variant_tp, instance, path, opts)
    written = _written_struct(variant_tp, instance)
    return _with_tag(written, _serialize_struct(written, instance, path, opts), path, opts)


def _serialize_tuple(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> list[Any]:
    """Serialize a tuple to a list."""
    tt = _tuple_types(tp)
    if tt is None:
        et = _elem_type(tp)
        return [_serialize(et, v, (*path, i), opts) for i, v in enumerate(instance)]
    return [_serialize(et, v, (*path, i), opts) for i, (et, v) in enumerate(zip(tt, instance, strict=False))]


def _serialize_dict(
    tp: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
) -> dict[Any, Any]:
    """Serialize a typed dict, each value as its value type says (:func:`_written_dict`)."""
    kt, vt = _dict_kv(tp)
    return _written_dict(kt, instance, path, opts, lambda v, k: _serialize(vt, v, (*path, k), opts))


def _written_dict(
    kt: Any,
    instance: Any,
    path: FieldPath,
    opts: _DumpOptions,
    item: Callable[[Any, str], Any],
) -> dict[Any, Any]:
    """Return *instance*, a dict keyed by *kt*, as the dict ``dump()`` writes, each value written by *item*.

    A key written alike to one before it is written as a placeholder key carrying its ``repr``
    (:func:`unwritten_key_text`), with a :class:`ConfargWarning`, so its value is kept.

    Raises:
        ConfargError: If the dump is strict and two keys are written alike.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#a-key-written-as-another-is-a-placeholder-key
    """
    written: dict[Any, Any] = {}
    spelled_by: dict[Any, Any] = {}
    where = _spelled_where(path)
    for k, v in instance.items():
        key = _serialize_leaf(kt, k, opts.native_types, checked=False)
        if key in spelled_by:
            if opts.strict:
                raise ConfargError.keys_written_alike(spelled_by[key], k, key, _spell_field_path(path))
            first, key = spelled_by[key], unwritten_key_text(repr(k))
            warn_unwritten(
                f"Key {k!r} at {where}",
                key,
                f"the key {first!r} is written {_serialize_leaf(kt, first, checked=False)!r} too",
            )
        spelled_by[key] = k
        written[key] = item(v, str(k))
    return written


def left_form(value: Any, path: tuple[Hashable, ...]) -> Any:
    """Return *value* as a whole expression at *path* leaves it in the data.

    As :func:`written_form` writes it, but for an unregistered subclass of a registered leaf,
    left as its class tag: its parent's form would rebuild the parent. One no tag reads back
    keeps that form, with a :class:`ConfargWarning` naming *path*.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-whole-expression-leaves-a-subclass-as-its-tag
    """

    def leaf_form(leaf: Any, at: FieldPath) -> Any:
        if _is_a_registered_leafs_subclass(leaf):
            return _left_leaf_form(_registered_leaf_of(leaf), leaf, at)
        return _object_form(leaf)

    return _walk_written(value, tuple(s if isinstance(s, str | int) else str(s) for s in path), leaf_form)


def _is_a_registered_leafs_subclass(value: Any) -> bool:
    """Return whether *value* is registered only through an ancestor, whose serializer would write it."""
    leaf_tp = _registered_leaf_of(value)
    return leaf_tp is not None and leaf_tp is not type(value)


def _left_leaf_form(tp: Any, instance: Any, path: FieldPath) -> Any:
    """Return the subclass *instance* of the registered leaf *tp* as its class tag when that reads back, else its form.

    A resolved configuration is read back right away, so the tag is kept only when *tp* reads
    it back as the value, and the form warns when it does not.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-whole-expression-leaves-a-subclass-as-its-tag
    """
    opts = _DumpOptions(action="leave the value", strict=True)
    tag = _reading_tag(tp, instance, path, opts)
    if tag is not None:
        return tag
    written = _serialize_leaf(tp, instance, where=f" at {_spelled_where(path)}")
    reading = _what_reading_answers(
        lambda: construct(tp, written),
        instance,
        written,
        lambda back: _serialize_leaf(tp, back),
    )
    if reading is not None:
        warnings.warn(
            f"Value at {_spelled_where(path)} will not read back as"
            f" {_spell_type(type(instance))}: {_spell_type(tp)} {reading}.",
            ConfargWarning,
            stacklevel=2,
        )
    return written


def _reading_tag(tp: Any, instance: Any, path: FieldPath, opts: _DumpOptions) -> dict[str, Any] | None:
    """Return *instance* as its class tag when a *tp* position reads the tag back as it, None otherwise.

    A class whose state cannot be written has no tag.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-whole-expression-leaves-a-subclass-as-its-tag
    """
    cls = type(instance)
    if not _is_struct(cls):
        return None
    try:
        tag = _tagged_spec(cls, instance, path, opts)
    except Exception:  # noqa: BLE001  # a class's state may raise anything: its form is what is left
        return None
    if not _reads_back(tp, instance, tag, dumps_as=lambda back: _tagged_spec(cls, back, path, opts)):
        return None
    return tag


def _reads_back(tp: Any, expected: Any, data: Any, *, dumps_as: Callable[[Any], Any]) -> bool:
    """Check that reading *data* back as *tp* produces *expected*, a value of the same class.

    Returns:
        True if construction yields a value of *expected*'s class that compares equal, or that
        *dumps_as* writes as *data*. False when reading *data* raises anything.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-whole-expression-leaves-a-subclass-as-its-tag
    """
    try:
        back = _read_quietly(lambda: construct(tp, data))
    except Exception:  # noqa: BLE001  # a reader may raise anything: the resolution finishes
        return False
    return type(back) is type(expected) and _same_value(back, expected, data, dumps_as)


def _read_quietly(read: Callable[[], Any]) -> Any:
    """Return what *read* reads, without the warnings construction gives of what it builds."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConfargWarning)
        return read()


def _same_value(back: Any, expected: Any, data: Any, dumps_as: Callable[[Any], Any] | None) -> bool:
    """Return whether *back*, read back from *data*, is the value *expected* (:func:`_reads_back`).

    It is when the two compare equal, or are both a float NaN. Otherwise, a value of *expected*'s
    class is when *dumps_as* writes it as *data*; an ``==`` that raises answers nothing, and
    leaves this to decide.
    """
    # `is` first: a value that passes through unchanged round-trips even when it does not
    # compare equal to itself.
    with contextlib.suppress(Exception):
        if back is expected or back == expected:
            return True
    if _is_nan(back) and _is_nan(expected):
        return True
    if dumps_as is None or type(back) is not type(expected):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConfargWarning)
            return bool(dumps_as(back) == data)
    except Exception:  # noqa: BLE001  # a value's own == may raise anything: the resolution finishes
        return False


def _equality_answers(value: Any) -> bool:
    """Return whether ``==`` tells *value* from another: its class defines it, and it equals itself without raising."""
    try:
        return type(value).__eq__ is not object.__eq__ and bool(value == value)  # noqa: PLR0124  # NaN is the question
    except Exception:  # noqa: BLE001  # a value's own == may raise anything: the resolution finishes
        return False


def _what_reading_answers(read: Callable[[], Any], value: Any, data: Any, dumps_as: Callable[[Any], Any]) -> str | None:
    """Return what reading *data* back answers, in the words of a warning, or None if it is *value* again.

    Args:
        read: Reads *data* back.
        value: What the reading must give (:func:`_same_value`).
        data: The written form.
        dumps_as: Serializes what is read back.
    """
    try:
        back = _read_quietly(read)
    except (ConfargError, TypeError, ValueError):
        return "refuses it"
    except Exception as e:  # noqa: BLE001  # a reader may raise anything: the resolution finishes, and says what it was
        return f"refuses it ({type(e).__name__}: {e})"
    if _same_value(back, value, data, None if _equality_answers(value) else dumps_as):
        return None
    return f"reads it as {_spell_key(back)}"


def _is_nan(value: Any) -> bool:
    """Return whether *value* is a float NaN, which compares equal to nothing it reads back as."""
    return isinstance(value, float) and math.isnan(value)


def _serialize_leaf(
    tp: Any,
    value: Any,
    native_types: tuple[type, ...] = (),
    where: str = "",
    *,
    checked: bool = True,
) -> Any:
    """Serialize a leaf value: Enum → .value, registered leaf → its serializer, else passthrough.

    A registered leaf whose type *native_types* names is kept as the object it is. A class is
    written as its dotted path, *checked* asking that it import back (:func:`_class_path`), and
    *where* saying where it is written, for that refusal.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#serialization
    """
    if isinstance(value, _ConfargStr):
        return str(value)
    if (form := _object_form(value, native_types)) is not value:
        return form
    if tp is float and isinstance(value, int) and not isinstance(value, bool):
        with contextlib.suppress(OverflowError):  # no float holds it: the dump records the int
            return float(value)
    if (builtin := _subclassed_scalar(value)) is not None:
        return builtin(value)  # the builtin a writer holds, which reads back as the subclass
    if isinstance(value, type):
        return _class_path(value, where, checked=checked)
    return value


def _subclassed_scalar(value: Any) -> type | None:
    """Return str, int or float when *value* is an instance of a subclass of one, None otherwise.

    Asked of the value, not the declared type, so a subclass instance in a ``str`` or an ``Any``
    field leaves as the builtin too: PyYAML's writer refuses a subclass it has no representer
    for. A bool is no subclass here, and an Enum member and a token are written before.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor
    """
    if type(value) is bool:
        return None
    return next((b for b in (str, int, float) if isinstance(value, b) and type(value) is not b), None)


def _object_form(value: Any, native_types: tuple[type, ...] = ()) -> Any:
    """Return the form a file holds an object in: an Enum member's value, a registered leaf's serialized form.

    A registered leaf is written by the serializer of its most specific registered type
    (:func:`_registered_leaf_of`), so a ``datetime`` by its own, not ``date``'s, and kept as
    it is when *native_types* names that type. Any other value is returned as it is, and so is
    a token of any token class: a token is a str subclass, and registering ``str`` must not
    let one leak out. A caller's own str subclass is no token, which only a private class is.

    Dev Notes:
        docs-dev/architecture/invariants.md#tokens-mean-untyped-text
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-writer-may-hold-a-date-natively
    """
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, _ConfargStr):
        return value
    leaf_tp = _registered_leaf_of(value)
    if leaf_tp is None or (leaf_tp in native_types and _a_writer_holds(value)):
        return value
    return _LEAF_SERIALIZERS[leaf_tp](value)


def _a_writer_holds(value: Any) -> bool:
    """Return whether a writer holding *value*'s type reads *value* back: no offset with seconds.

    PyYAML and ``tomli_w`` write a datetime whose UTC offset is no whole number of minutes
    (``+00:09:21``, Paris' mean time) as text neither reads back, so such a value is
    written as its ISO text, which does.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-writer-may-hold-a-date-natively
    """
    offset = value.utcoffset() if isinstance(value, datetime | time) else None
    return offset is None or offset % timedelta(minutes=1) == timedelta(0)


def written_form(value: Any) -> Any:
    """Return *value* as an expression writes it into text: each Enum member and registered leaf in its dump form.

    What an interpolation stringifies and a computed key spells: the form :func:`_serialize_leaf`
    dumps such an object in, never its ``str()``, so ``${c}`` writes ``red`` and a path its
    forward slashes. A dict or a list is walked, and copied only where something in it changed;
    anything else is returned as it is.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    return _walk_written(value, (), lambda leaf, _: _object_form(leaf))


def _walk_written(value: Any, path: FieldPath, leaf_form: Callable[[Any, FieldPath], Any]) -> Any:
    """Return *value* with *leaf_form* applied to what it holds, copying only where something changed."""
    if isinstance(value, dict):
        items = {k: _walk_written(v, (*path, str(k)), leaf_form) for k, v in value.items()}
        return _copied_if_changed(value, items)
    if isinstance(value, list):
        elements = [_walk_written(v, (*path, i), leaf_form) for i, v in enumerate(value)]
        return _copied_if_changed(value, elements)
    return leaf_form(value, path)


def _class_path(cls: type, where: str = "", *, checked: bool = True) -> str:
    """Return the dotted path a class is written as, a class tag, a type leaf or a dict's key.

    *checked*, the path must import back as *cls*: a configuration is being written. An object
    dump writes the path as it is, which a class defined in a function does not import back from.
    *where* says where the dump writes it, `` at 'x'``, which the refusal names; empty for a
    writer that knows no position.

    Raises:
        ConfargError: If *checked* and the path does not import back as *cls* (:func:`imports_back`),
            as for a class defined in a function or a name its module rebinds.

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#a-dotted-path-is-written-only-when-it-imports-back
    """
    path = dotted_name(cls)
    if checked and not imports_back(path, cls):
        msg = (
            f"Cannot serialize class {cls!r}{where}: {path!r} does not import back as it. A class defined"
            " in a function, or one its module no longer holds under that name, has no dotted path."
        )
        raise ConfargError(msg)
    return path


def _serialize_untyped(value: Any, native_types: tuple[type, ...] = ()) -> Any:
    """Serialize a raw merged dict: containers recursed, leaves through _serialize_leaf.

    The counterpart of :func:`_serialize` for data that carries no declared types
    (the dict accepted by ``dump_file``), so only the type-less leaf rules apply:
    ``Enum`` becomes its value, ``Path`` a string, a token a plain ``str``.
    An ``int`` is never widened to ``float`` — nothing here says it should be one.

    A force-cast is kept as the ``{__cast__, __value__}`` dict every channel stores it as,
    its value walked like any other, rather than written as the value it pins: nothing here
    knows the declared type, and a bare scalar is re-read by declaration order. A list op
    the merge still holds is written as the plain reserved key a file writes it with
    (``__append__``, ``__base__``, ...), and a delete as the file's node delete: a key
    delete as ``{__unset__: true}``, a deleted base (``{ListOp.BASE: DICT_DELETE}``) as
    ``__unset__: true`` beside the node's other keys.
    A registered leaf whose type *native_types* names is kept as the object it is.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#serialization
    """
    if isinstance(value, _DeleteSentinel):
        return {_defaults.UNSET_KEY: True}
    if isinstance(value, dict) and isinstance(value.get(ListOp.BASE), _DeleteSentinel):
        rest = {k: v for k, v in value.items() if k is not ListOp.BASE}
        return {_defaults.UNSET_KEY: True, **_serialize_untyped(rest, native_types)}
    if isinstance(value, dict):
        return {(str(k) if isinstance(k, ListOp) else k): _serialize_untyped(v, native_types) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize_untyped(v, native_types) for v in value]
    return _serialize_leaf(None, value, native_types)


def _sort_key(value: Any) -> tuple[str, str]:
    """Sort key for heterogeneous set/frozenset serialization."""
    return (type(value).__name__, str(value))
