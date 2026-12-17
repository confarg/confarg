# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""What a node names, and the type that gives each key below it.

A node names a class through an opener on a Callable, an ``Any`` or a typed call, or through
the class key on a struct, a taggable leaf or a union. Construction builds the keys below it
as that class reads them, so the type walk of a path (:mod:`confarg._parse_cli`) and the
typed merge (:mod:`confarg._typed_merge`) both ask :func:`named_variant` and
:func:`named_child` what a key is, and cannot drift from construction or from each other.

Dev Notes:
    docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#a-node-types-its-keys-by-the-class-it-names
"""

from __future__ import annotations

import dataclasses
import enum
import functools
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from confarg._merge import MergeAt, MergeDict

from confarg import _defaults
from confarg._callable import (
    _COMPUTATION_OPENERS,
    _instance_method_owner,
    _target_signature,
    holds_an_opener,
    spec_opener,
    target_parameter_types,
    yielded_callable_path,
)
from confarg._dictexpr._expressions import _list_index, contains_expression
from confarg._import import _import_dotted, ignoring_failures
from confarg._merge import _deep_merge, _peek_nested
from confarg._typedload._coerce import _type_kind, _TypeKind
from confarg._typedload._construct import (
    TagReading,
    _first_spec_reader,
    _is_typed_call,
    spec_reading_variant,
    tag_reading,
)
from confarg._types import (
    _class_of,
    _is_struct,
    _resolve_type,
    _struct_fields,
    _tagged_struct,
    _union_branches,
)
from confarg.exceptions import ConfargError


def class_named(path: Any) -> type | None:
    """Return the class a dotted *path* names, or ``None`` when it names none.

    The one reader of a class a configuration names by a tag or an opener before it is
    built. ``None`` covers a value that is no string, an expression, a path naming no class,
    and an import that fails, because every caller's response is the same: leave the value
    where its channel put it and move on. Construction imports it again and raises the error
    naming the path, so no caller reports the failure itself.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration
    """
    if not isinstance(path, str) or contains_expression(path):
        return None
    cls = None
    with ignoring_failures():
        cls = _import_dotted(path)
    return cls if isinstance(cls, type) else None


def _tag_bindings(class_tag: Any, declared: Iterable[Any]) -> list[Any]:
    """Return the struct a class tag builds at each type of *declared* where it builds one (:func:`_tagged_struct`).

    A tag naming no struct (:func:`class_named`) builds none anywhere. Construction refuses
    what a pre-reader binds wrongly, such as a tag naming a Protocol, so none is refused here.
    """
    cls = class_named(class_tag)
    if cls is None or not _is_struct(cls):
        return []
    return [bound for tp in declared if (bound := _tagged_struct(cls, tp)) is not None]


class Named(enum.Enum):
    """An answer of :func:`named_child` that is no type."""

    #: The node names nothing that types its keys: the type alone answers.
    NOTHING = enum.auto()
    #: The node names something, but not a class whose reading of the key is known: the key is untyped.
    UNTYPED = enum.auto()
    #: The node names a class that declares no such key.
    REFUSED = enum.auto()


#: The type of a nested target spec, under ``bind:`` or ``call:``.
TARGET = Callable[..., Any]

#: Set on the class :func:`arguments_of` builds: the arguments of a target, which no walk reads as a struct's.
ARGUMENTS = "__confarg_arguments__"

#: Set on the class :func:`arguments_of` builds: the names its target takes with no annotation.
UNTYPED_ARGUMENTS = "__confarg_untyped_arguments__"

#: What reading a class's members, a signature or its annotations may raise; the key is then untyped.
#: An import, which runs a module's top level, is read by :func:`class_named` instead.
UNREADABLE = (ConfargError, ImportError, ValueError, TypeError, NameError, AttributeError, KeyError)

#: What :func:`arguments_of` holds for a target whose import fails.
_UNIMPORTED = object()


class _Reading(NamedTuple):
    """What a node names: the key naming it, and how its other keys read."""

    #: The opener or the class key naming the node; its value is a dotted-path leaf, or a target spec.
    key: str
    #: The class whose members the node's other keys are; None for a computation, or a class no import reads.
    cls: type | None
    #: A ``bind:`` or ``call:``, whose other keys are a nested target and the target's ``args``.
    computation: bool = False


def _reading(tp: Any, node: Any) -> _Reading | None:  # noqa: PLR0911  # one return per kind
    """Return what the node of the non-union type *tp* holding *node* names, None when it names nothing.

    The one reading of a node :func:`named_child` types a key by and :func:`named_member_names`
    lists the keys of: a typed call, an opener on a Callable or an ``Any``, the class key on a
    struct or a taggable leaf naming a subclass of it.
    """
    if not isinstance(node, dict):
        return None
    if _is_typed_call(node, tp):
        return _Reading(_defaults.CALL_KEY, None, computation=True)
    match _type_kind(tp):
        case _TypeKind.CALLABLE | _TypeKind.ANY:
            opener = spec_opener(node) if holds_an_opener(node) else None
            if opener is None:
                return None
            if opener in _COMPUTATION_OPENERS:
                return _Reading(opener, None, computation=True)
            return _Reading(opener, _object_class(opener, node.get(opener)))
        case _TypeKind.STRUCT | _TypeKind.TAGGABLE_LEAF:
            if _defaults.CLASS_KEY not in node:
                return None
            bound = _tag_bindings(node[_defaults.CLASS_KEY], [tp])
            return _Reading(_defaults.CLASS_KEY, bound[0]) if bound else None
        case _:
            return None


def _object_class(opener: str, target: Any) -> type | None:
    """Return the class whose fields an object opener's spec holds: the one the tag names, ``classfn:``'s owner."""
    if opener != _defaults.CLASSFN_KEY:
        return class_named(target)
    if not isinstance(target, str) or contains_expression(target):
        return None
    with ignoring_failures():
        return _instance_method_owner(target)
    return None


def names_something(node: Any) -> bool:
    """Return whether the dict *node* holds a key that may name what it builds: an opener or the class key."""
    return isinstance(node, dict) and holds_an_opener(node)


def named_variant(tp: Any, node: MergeDict) -> Any:
    """Return the variant of the union *tp* that builds the dict *node*, None when *node* names none.

    The variant a tag names (a struct variant the class subclasses, else the variant that reads
    specs, as :func:`~confarg._typedload._construct._construct_union_by_tag` builds it), or the one
    that reads an opener *node* holds (:func:`~confarg._typedload._construct.spec_reading_variant`).
    A ``call:`` is the union's, no variant's. *tp* that is no union of several variants names none,
    and neither does a tag that selects no variant (:func:`tag_reading`), which is never
    imported.
    """
    members = _union_branches(tp)
    if len(members) < 2 or not isinstance(node, dict):  # noqa: PLR2004  # a union of several variants
        return None
    if _defaults.CLASS_KEY in node and tag_reading(tp) is TagReading.SELECTS:
        cls = class_named(node[_defaults.CLASS_KEY])
        if cls is None:
            return None
        matching = [m for m in members if _is_struct(m) and _tagged_struct(cls, m) is not None]
        if len({_class_of(m) for m in matching}) == 1:
            # One variant, or one generic parameterized apiece: the first binding types the keys,
            # as construction tries it first.
            return matching[0]
        return None if matching else _first_spec_reader(members)
    if _is_typed_call(node, tp):
        return None
    return spec_reading_variant(tp, node)


def tag_named_class(tp: Any, class_path: str | None) -> Any:
    """Return the class the class key *class_path* builds at a node of the non-union type *tp*, None when none.

    The reading :func:`named_child` types a key by, for a node holding the tag alone: a
    subclass of the struct or taggable leaf *tp*, or *tp* itself, bound as construction binds
    it. A tag naming no class registration can read (no import, no subclass, an expression)
    names none, and the node's keys are its type's.
    """
    if class_path is None:
        return None
    reading = _reading(tp, {_defaults.CLASS_KEY: class_path})
    return None if reading is None or reading.key != _defaults.CLASS_KEY else reading.cls


def named_child(tp: Any, key: str, node: MergeDict) -> Any:  # one return per kind
    """Return the type of *key* below a node of the non-union type *tp* holding *node*, or a :class:`Named`.

    The node names a class by an opener on a Callable, an ``Any`` or a typed call, or by the
    class key on a struct or a taggable leaf, and *key* is what that class reads it as: a
    field of the class an object opener or a tag names, a nested target below ``bind:`` or
    ``call:``, the arguments of the target under ``args``. The value of a tag or an object
    opener is a dotted path, so it is a ``str`` leaf.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#a-node-types-its-keys-by-the-class-it-names
    """
    reading = _reading(tp, node)
    if reading is None:
        return Named.NOTHING
    if reading.computation:
        return _computation_child(key, node.get(reading.key))
    if key == reading.key:
        return str
    return Named.UNTYPED if reading.cls is None else _member(reading.cls, key)


def _computation_child(key: str, target: Any) -> Any:
    """Return the type of *key* in a ``bind:`` or ``call:`` spec over *target*: a nested target, or its arguments."""
    if key in _COMPUTATION_OPENERS:
        return TARGET
    if key != _defaults.ARGS_KEY:
        return Named.REFUSED
    path = yielded_callable_path(target) if isinstance(target, dict) else target
    return Named.UNTYPED if path is None else arguments_of(path)


def _member(cls: type, key: str) -> Any:
    """Return the type the class *cls* builds its member *key* as, :attr:`Named.REFUSED` when it declares none.

    The members are the named class's own: construction builds that class, not a subclass of
    it, so a name only its subclasses declare is refused as a sibling's is.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone
    """
    try:
        tp = _struct_fields(cls).get(key)
    except UNREADABLE:
        return Named.UNTYPED
    return Named.REFUSED if tp is None else tp


def arguments_of(path: Any) -> Any:
    """Return a class whose fields are the parameters the target *path* takes, :attr:`Named.UNTYPED` when unreadable.

    A field per member construction fills, typed as construction reads it (a ``*args`` a list, a
    ``**kwargs`` a mapping, :func:`~confarg._callable.target_parameter_types`); a parameter with no
    annotation is listed in :data:`UNTYPED_ARGUMENTS`. The class stands for the mapping under
    ``args`` in the type walk only; nothing builds it.
    """
    if not isinstance(path, str) or contains_expression(path):
        return Named.UNTYPED
    obj = _UNIMPORTED
    with ignoring_failures():
        obj = _import_dotted(path)
    if obj is _UNIMPORTED:
        return Named.UNTYPED
    try:
        return _arguments_class(path, obj)
    except UNREADABLE:
        return Named.UNTYPED


@functools.lru_cache(maxsize=256)
def _arguments_class(path: str, obj: Any) -> type:
    """Build :func:`arguments_of`'s class for the target *path*, which imports as *obj*: one per target."""
    del obj  # the cache key: a path re-bound to another object is another class
    params = _target_signature(path).parameters
    members = target_parameter_types(path)
    fields = [(name, tp, dataclasses.field(default=None)) for name, tp in members.items()]
    untyped = frozenset(name for name in params if name not in members)
    namespace = {ARGUMENTS: True, UNTYPED_ARGUMENTS: untyped}
    return dataclasses.make_dataclass("_Arguments", fields, namespace=namespace)


def is_arguments(tp: Any) -> bool:
    """Return whether *tp* is a class :func:`arguments_of` built."""
    return bool(getattr(_resolve_type(tp), ARGUMENTS, False))


def takes_untyped_argument(tp: Any, key: str) -> bool:
    """Return whether the arguments class *tp* takes *key* untyped: a parameter with no annotation."""
    return is_arguments(tp) and key in getattr(tp, UNTYPED_ARGUMENTS)


def node_at(data: Any, prefix: Sequence[str]) -> Any:
    """Return the node at *prefix* in *data*, stepping a dict by its key and a list by an index; None where absent.

    An index is a segment as ``str()`` writes one (:func:`~confarg._dictexpr._expressions._list_index`),
    so a naming inside a list is read where a flag or a variable addresses it (``fs.0``).
    """
    node = data
    for part in prefix:
        if isinstance(node, dict):
            node = _peek_nested(node, [part])
        elif isinstance(node, list) and (index := _list_index(part)) is not None and -len(node) <= index < len(node):
            node = node[index]
        else:
            return None
    return node


def argv_naming(
    prefix: tuple[str, ...],
    written: Iterable[Any],
    below: MergeDict,
    argv_named: frozenset[tuple[str, ...]],
) -> Any:
    """Return what the node at *prefix* names for an argv flag being typed, None where it names nothing.

    What argv wrote so far names it first, each source of *written* in turn, else, where argv
    names neither the node nor an ancestor of it (*argv_named*), what lies *below* argv names
    there: a node argv names, deletes or writes replaces what a lower layer named at and below
    it, as the merge replaces it. The one reading of vanilla's loop and of the adapters' scan of
    argv ahead of it (``_tags.argv_positions``).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key
    """
    for source in written:
        node = node_at(source, prefix)
        if names_something(node):
            return node
    if any(prefix[:depth] in argv_named for depth in range(len(prefix) + 1)):
        return None
    node = node_at(below, prefix)
    return node if names_something(node) else None


class MergedNaming:
    """The naming view of a layer merged over what lies below it, as the merge merges them.

    A naming the layer holds at a node or an ancestor replaces what lies below there, and its
    delete drops it (:func:`~confarg._merge._deep_merge`, typed by *at*), so a lower layer's
    naming types only what the layer leaves standing. The layer may grow while it is read:
    :meth:`changed` merges it again at the next look-up.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key
    """

    __slots__ = ("_at", "_below", "_layer", "_merged")

    def __init__(self, below: MergeDict, layer: MergeDict, at: MergeAt) -> None:
        self._below, self._layer, self._at = below, layer, at
        self._merged: MergeDict | None = None

    def changed(self) -> None:
        """Merge the layer again at the next look-up: it was written to."""
        self._merged = None

    def __call__(self, prefix: tuple[str, ...]) -> Any:
        """Return what the node at *prefix* names in the merged layers, None where it names nothing."""
        if self._merged is None:
            self._merged = _deep_merge(self._below, self._layer, at=self._at)
        node = node_at(self._merged, prefix)
        return node if names_something(node) else None


def named_member_names(tp: Any, node: MergeDict) -> list[str]:
    """Return the names the class a node of type *tp* holding *node* names reads as its keys, [] for none.

    The listing view of :func:`named_child`, for the environment, which matches a segment's
    spelling against the names rather than looks one up.
    """
    if not isinstance(node, dict):
        return []
    variant = named_variant(tp, node)
    if variant is None and len(_union_branches(tp)) > 1:  # a union naming no variant
        return []
    reading = _reading(_union_branches(variant if variant is not None else tp)[0], node)
    if reading is None or reading.cls is None or not _is_struct(reading.cls):
        return []
    try:
        return list(_struct_fields(reading.cls))
    except UNREADABLE:
        return []
