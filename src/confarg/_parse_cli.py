# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Vanilla command-line parsing, shaped by the target type.

Also hosts helpers shared with the env parser and the CLI adapters: the type walk,
force-cast detection, the local-variables name derivation and the ``--config`` scan.

Dev Notes:
    docs-dev/architecture/cli-parsing/README.md
"""

from __future__ import annotations

import dataclasses
import enum
import functools
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple, NoReturn, Union

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from confarg._types import RootKind

from confarg import _defaults
from confarg._callable import (
    _COMPUTATION_OPENERS,
    OBJECT_OPENERS,
    OPENERS,
    _competing_openers,
    names_an_opener,
    opens_a_subtree,
    promote_bare_spec,
)
from confarg._cast import (
    FORCE_CAST_NAMES,
    JSON_CAST_NAME,
    SCALAR_CAST_TYPES,
    decode_json,
    fold_root_json,
    holds_the_cast,
    resolve_forced_value,
    root_cast_folds,
)
from confarg._conformance import is_protocol
from confarg._depth import refuse_long_path
from confarg._dictexpr._expressions import _list_index, is_whole_expression
from confarg._merge import (
    APPEND_SUFFIX,
    DELETE_SUFFIX,
    DICT_DELETE,
    ListOp,
    MergeAt,
    MergeDict,
    _accumulate_list_delete,
    _open_for_ops,
    _peek,
    _peek_nested,
    _set_nested,
)
from confarg._naming import (
    TARGET,
    Named,
    argv_naming,
    is_arguments,
    named_child,
    named_member_names,
    named_variant,
    names_something,
    node_at,
    takes_untyped_argument,
)
from confarg._typedload._coerce import _try_coerce, _type_kind, _TypeKind
from confarg._typedload._construct import _is_typed_call, _reads_specs, _selects_none, _takes_typed_call, opener_reader
from confarg._types import (
    _class_of,
    _dict_kv,
    _elem_type,
    _fixed_seq_types,
    _IllFormedJson,
    _is_callable,
    _is_dict,
    _is_namedtuple,
    _is_struct,
    _is_struct_like,
    _is_type_ref,
    _is_union,
    _is_varlen_collection,
    _json_shape_readers,
    _LoneRunItem,
    _namedtuple_fields,
    _position_type,
    _resolve_type,
    _root_kind,
    _spell_type,
    _StrToken,
    _struct_fields,
    _struct_member_names,
    _struct_member_type,
    _union_args,
    _union_args_no_none,
    _union_branches,
    _union_has_scalar_variant,
    _union_has_seq_variant,
    _union_has_varlen_variant,
    _UnionSeqToken,
)
from confarg.exceptions import (
    ConfargError,
    UnknownArgumentError,
    _bare_value_on_a_struct_root,
    _capitalized,
    _field_not_found,
    _help_hint,
    _keyed_by_classes,
    _merge_suffix_on_the_root,
    _missing_field_name,
    _no_element,
)

#: What the data a path is typed against names at a node, by the node's path: the dict the
#: node holds, or None where nothing names it (:func:`_walk_path`).
NamingView = Callable[[tuple[str, ...]], Any]


def _advance_field_type(tp: Any, part: str) -> Any | None:  # noqa: PLR0911  # one return per kind
    """Return the type one step into *tp* along the segment *part* reaches, or None.

    Dispatches on :func:`~confarg._typedload._coerce._type_kind`, as construction does. A
    registered leaf with ``__init__`` parameters is walked as a struct: an explicit class
    tag may still open it. An open-ended sequence is entered only by an index as ``str()``
    writes one (:func:`~confarg._dictexpr._expressions._list_index`): any other key below it
    would reach the merge as one of its own list-patch keys.

    Dev Notes:
        docs-dev/architecture/cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index
    """
    match _type_kind(tp):
        case _TypeKind.NAMEDTUPLE:
            return _position_type(tp, part)
        case _TypeKind.TUPLE if _fixed_seq_types(tp) is not None:
            return _position_type(tp, part)
        case _TypeKind.STRUCT | _TypeKind.TAGGABLE_LEAF:
            return _struct_member_type(tp, part)
        case _TypeKind.LIST | _TypeKind.SET | _TypeKind.FROZENSET | _TypeKind.TUPLE:
            return _elem_type(tp) if _list_index(part) is not None else None
        case _TypeKind.DICT:
            _, vt = _dict_kv(tp)
            return vt
        case _TypeKind.CALLABLE:
            # The openers ("bind", "class", "call", "classfn") and flat kwargs alike
            return str
        case _TypeKind.ANY:
            # A keyed Any is a dict[Any, Any]: an opener, a field of the class it names, an
            # argument under args or a plain key, each an Any node in turn.
            return Any
        case _TypeKind.UNION | _TypeKind.LEAF:
            return None


class _Stone(NamedTuple):
    """Where a way of the walk (:func:`_walk_path`) stands to step along one path segment."""

    #: The type the walk reached here, a union unexpanded: what a walk of the path so far answers.
    reached: Any
    #: The resolved, non-union type this way takes ``reached`` as.
    node: Any


class _Edge(NamedTuple):
    """One way the walk steps along a path segment: from a state, standing on a stone, to where it lands."""

    #: The state the walk stood in before the segment.
    before: _WalkState
    #: Where it stood to step: the type reached, and the variant this way takes it as.
    stone: _Stone
    #: The state it lands on; None when this way refuses the segment.
    after: _WalkState | None


class _Walk(NamedTuple):
    """The walk of a path (:func:`_walk_path`): each way it steps along each segment, from each state once."""

    #: The state the walk starts in, at the root.
    start: _WalkState
    #: ``layers[k]``: the edges stepping along ``parts[k]`` from each state the walk reached before it.
    layers: list[list[_Edge]]

    def edges(self) -> Iterator[tuple[int, _Edge]]:
        """Yield each edge with the position of the segment it steps along, segment by segment."""
        for k, layer in enumerate(self.layers):
            for edge in layer:
                yield k, edge

    def end_states(self) -> list[_WalkState]:
        """Return the state each way accepting the whole path ends in, each once; [] where no way does."""
        return _landed(self.layers[-1]) if self.layers else [self.start]

    def ends(self) -> list[Any]:
        """Return the type each way accepting the whole path reaches, a union unexpanded, each once."""
        return [state.reached for state in self.end_states()]

    def edges_on_ways(self, counted: Callable[[_Edge], bool]) -> Iterator[tuple[int, _Edge]]:
        """Yield each edge on a way that accepts the whole path or ends on a refusal *counted* accepts.

        The questions that read a way's history ask it: what a way stood on before its end
        counts only if the end does. Walked back from the last segment, keeping the states
        from which the rest of the path reaches such an end.
        """
        kept: list[list[_Edge]] = []
        leading: list[_WalkState] | None = None  # past the last segment, every state is an end
        for layer in reversed(self.layers):
            on_way = [e for e in layer if (counted(e) if e.after is None else leading is None or e.after in leading)]
            kept.append(on_way)
            leading = _distinct(e.before for e in on_way)
        for k, layer in enumerate(reversed(kept)):
            for edge in layer:
                yield k, edge


#: The kinds whose patch is a list patch: the merge reads every key below one as an index or as
#: one of its own list-patch keys, a namedtuple's field names aside.
_SEQUENCE_KINDS = frozenset(
    {_TypeKind.LIST, _TypeKind.SET, _TypeKind.FROZENSET, _TypeKind.TUPLE, _TypeKind.NAMEDTUPLE},
)

#: The kinds a collection patch stands on: the merge reads every key below one as an index,
#: an op or a dict key. A namedtuple is none of them: the static walk lists its own fields
#: and indices. A keyed ``Any`` is a ``dict[Any, Any]``, whose keys no walk lists.
_COLLECTION_KINDS = frozenset(
    {_TypeKind.LIST, _TypeKind.SET, _TypeKind.FROZENSET, _TypeKind.TUPLE, _TypeKind.DICT, _TypeKind.ANY},
)


def _refuses_at_a_sequence(edge: _Edge) -> bool:
    """Return True if *edge* refuses its segment standing on a sequence, the segment naming no element of it.

    Dev Notes:
        docs-dev/architecture/cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index
    """
    return edge.after is None and _type_kind(edge.stone.node) in _SEQUENCE_KINDS


def _is_keyed_by_classes(node: Any) -> bool:
    """Return True if *node* is a dict whose every key is a class, read from its dotted path.

    Every variant of its key type is a ``type[X]``, so no key is one segment: a bare word is
    never imported, and a dotted path is several segments on argv.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#a-dict-keyed-by-classes-is-set-whole
    """
    if _type_kind(node) is not _TypeKind.DICT:
        return False
    kt = _resolve_type(_dict_kv(node)[0])
    return all(_is_type_ref(v) for v in (_union_args(kt) if _is_union(kt) else [kt]))


def _class_key_at(target: Any, parts: list[str], named: NamingView | None = None) -> int | None:
    """Return the position of the segment of *parts* that would key a dict keyed by classes, None if none does.

    The one answer to "does this flag or variable spell a class key segment by segment?":
    the first segment below the root at which every way of the walk stands on such a dict
    (:func:`_is_keyed_by_classes`). A flag and a variable of that path are refused at parse,
    the dict set whole instead; a file's key is the whole dotted path, which the walk over
    its data steps into.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#a-dict-keyed-by-classes-is-set-whole
    """
    if len(parts) < 2:  # noqa: PLR2004  # a field, and a key below it
        return None
    for k, layer in enumerate(_walk_path(target, parts, named=named).layers):
        if k >= 1 and layer and all(_is_keyed_by_classes(e.stone.node) for e in layer):
            return k
    return None


def _opens_spec_subtree(stone: _Stone, part: str, depth: int) -> bool:
    """Return True if *part*, met at *stone*, holds a subtree of a computation's spec.

    A ``bind`` or ``call`` target is a dotted path (``--f.call pkg.g``) or a callable spec of
    its own, addressable key by key (``--f.call.classfn pkg.C.m``), and ``args`` holds the
    target's arguments by name (``--f.args.sep -``), whatever their names
    (:func:`~confarg._callable.opens_a_subtree`). All three open one below a callable field;
    ``call`` and ``args`` below a field that takes a typed call, unless a member holds the
    name (:func:`~confarg._typedload._construct._takes_typed_call`), so ``--n.args.x`` needs
    no opener on the command line. The root (*depth* 0) holds no typed call: its flags share
    the namespace with a host framework's own, and nor does the mapping under ``args``,
    whose keys are a target's parameters.

    Dev Notes:
        docs-dev/architecture/callables.md#cli
    """
    if _is_callable(stone.node):
        return opens_a_subtree(part)
    return (
        depth > 0
        and part in (_defaults.CALL_KEY, _defaults.ARGS_KEY)
        and not is_arguments(stone.node)
        and _takes_typed_call(stone.reached, part)
    )


def _unnamed_spec_step(stone: _Stone, part: str, depth: int) -> Any:
    """Return the type of *part* below a spec node that names nothing yet, or :attr:`Named.NOTHING` for no spec node.

    Below a Callable or an ``Any``, an object opener's value is a dotted-path leaf, a
    computation opener's a target spec of its own, and ``args`` the arguments of a target no
    opener names, untyped at any depth. Any other key below a Callable is a field of a class
    no opener names yet, untyped at any depth too; below an ``Any`` it is an ``Any``
    node. Below a field that takes a typed call (:func:`_opens_spec_subtree`), ``call`` is a
    target and ``args`` untyped.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#no-naming-known
    """
    kind = _type_kind(stone.node)
    if kind in (_TypeKind.CALLABLE, _TypeKind.ANY):
        if part in OBJECT_OPENERS:
            return str
        if part in _COMPUTATION_OPENERS:
            return TARGET
        return Named.UNTYPED if kind is _TypeKind.CALLABLE or part == _defaults.ARGS_KEY else Named.NOTHING
    if _opens_spec_subtree(stone, part, depth):
        return TARGET if part == _defaults.CALL_KEY else Named.UNTYPED
    return Named.NOTHING


def _opens_a_spec(node: Any, naming: Any) -> bool:
    """Return whether a key below the node *node*, holding *naming*, is read by a spec: no namespace lies below it."""
    if _type_kind(node) in (_TypeKind.CALLABLE, _TypeKind.ANY) or is_arguments(node):
        return True
    return naming is not None and _is_typed_call(naming, node)


def _walk_path(
    target: Any,
    parts: list[str],
    *,
    tag_fallback: bool = True,
    named: NamingView | None = None,
) -> _Walk:
    """Walk the type tree along *parts*, segment by segment, each state the walk reaches stepped once.

    The one type walk. A union met before the path ends is stepped once per non-None
    variant, so the walk forks there, in variant order; but the ways that land on the same
    state go on as one, so a union met at every level costs the walk a step per variant, not
    a branch per choice of variants. A way that refuses a segment ends there, and a path
    ending on a union-typed node ends on that union, unexpanded. Every question about a
    path is asked of the walk.

    A node whose data names a class (*named*, None to type the path by the declared types
    alone) types the segment below it by that class
    (:func:`~confarg._naming.named_child`), and a union naming one of its variants walks
    that variant alone (:func:`~confarg._naming.named_variant`). A segment names the union
    tag only when no real member of that exact spelling exists at its position; a field
    named like the tag is that field, and the tag's value is a leaf. With *tag_fallback*
    off, no segment names the tag: the walk answers members only, which is how
    :func:`_names_class_key_by_fallback` tells the two apart.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#one-walk-many-questions
    """
    start = _walk_start(target)
    states, layers = [start], []
    for k, part in enumerate(parts):
        naming = None if named is None or not states else named(tuple(parts[:k]))
        layer = _step_edges(states, part, k, naming, tag_fallback=tag_fallback)
        layers.append(layer)
        states = _landed(layer)
    return _Walk(start, layers)


class _WalkState(NamedTuple):
    """Where the walk stands between two segments: all that the next step reads of what came before."""

    #: The type reached so far, a union unexpanded.
    reached: Any
    #: Whether every segment from here on is an untyped token: the walk is below one no type describes.
    str_subtree: bool
    #: Whether the walk is below a spec, where no ``locals`` namespace lies.
    in_spec: bool


def _walk_start(target: Any) -> _WalkState:
    """Return the state the walk of a path from *target*'s root starts in."""
    return _WalkState(_resolve_type(target), str_subtree=False, in_spec=False)


def _step(  # noqa: C901  # one answer per kind of step
    state: _WalkState,
    part: str,
    depth: int,
    naming: Any,
    *,
    tag_fallback: bool = True,
) -> Iterator[tuple[_Stone, _WalkState | None]]:
    """Step the walk along *part*, met at *depth*, yielding where it stands and where it lands, per way it can.

    The one step of the walk (:func:`_walk_path`): a union is taken once per non-None variant,
    or as the one variant *naming* names; a way that refuses *part* lands on None.
    *naming* is the dict the node at that position holds, or None where the data names nothing.
    A segment addressing a ``locals`` namespace (:func:`_locals_keys_nested`, of the type
    reached, whatever variant a way takes) lands on ``dict[str, Any]``.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#one-walk-many-questions
    """
    naming = None if state.str_subtree else _naming_read_at(naming, depth)
    variant = None if naming is None else named_variant(state.reached, naming)
    names = () if state.in_spec or state.str_subtree else _locals_keys_nested(state.reached)
    for node in [variant] if variant is not None else _union_branches(state.reached):
        stone = _Stone(state.reached, node)
        if state.str_subtree:
            yield stone, _WalkState(str, str_subtree=True, in_spec=True)
            continue
        if part in names:
            yield stone, _WalkState(dict[str, Any], str_subtree=False, in_spec=False)
            continue
        answer = Named.NOTHING if naming is None else named_child(node, part, naming)
        if answer is Named.NOTHING:
            answer = _unnamed_spec_step(stone, part, depth)
        below_spec = state.in_spec or _opens_a_spec(node, naming)
        if answer is Named.REFUSED:
            yield stone, None
        elif answer is Named.UNTYPED:
            yield stone, _WalkState(str, str_subtree=True, in_spec=True)
        elif answer is not Named.NOTHING:
            yield stone, _WalkState(answer, str_subtree=False, in_spec=below_spec)
        elif (advanced := _advance_field_type(node, part)) is not None:
            yield stone, _WalkState(advanced, str_subtree=False, in_spec=below_spec)
        elif tag_fallback and part == _defaults.CLASS_KEY and not _synthesized(node):
            # The tag is the fallback, so it resolves only at a position no member of its
            # exact spelling reaches; its value is a class path, below which nothing lies.
            yield stone, _WalkState(str, str_subtree=False, in_spec=below_spec)
        elif _is_protocol_node(node):
            # Its implementer is known only once a class key, or a default's, names it: as below
            # an Any, the key is an Any node, and construction reads it by that class.
            yield stone, _WalkState(Any, str_subtree=False, in_spec=below_spec)
        elif takes_untyped_argument(node, part):
            # Construction reads an argument no annotation types as Any (_callable.argument_types).
            yield stone, _WalkState(Any, str_subtree=False, in_spec=True)
        else:
            yield stone, None


def _is_protocol_node(node: Any) -> bool:
    """Return whether *node* is a Protocol: its members are those of a class only a naming knows.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#no-naming-known
    """
    return _type_kind(node) is _TypeKind.STRUCT and is_protocol(_class_of(_resolve_type(node)))


def _naming_read_at(naming: Any, depth: int) -> MergeDict | None:
    """Return what of *naming*, the data at a node *depth* below the root, may name what it builds; None for no dict."""
    if not isinstance(naming, dict):
        return None
    if depth == 0:
        # The root holds no typed call: its flags share the namespace with a host's own.
        return {key: v for key, v in naming.items() if key not in (_defaults.CALL_KEY, _defaults.ARGS_KEY)}
    return naming


def _synthesized(node: Any) -> bool:
    """Return whether *node* is a class confarg builds for the walk alone, which no tag dispatches on."""
    return bool(getattr(node, _LOCALS_GRAFT, False)) or is_arguments(node)


def _field_types(
    target: Any,
    parts: list[str],
    *,
    tag_fallback: bool = True,
    named: NamingView | None = None,
) -> list[Any]:
    """Return the type each branch of the walk along *parts* reaches at its end.

    One type per way of :func:`_walk_path` that accepts the whole path, each type once, in
    variant order; an empty list means no way accepts it. :func:`_resolve_field_type` folds
    the list into the single type a value is coerced by; the environment, spelling the next
    segment, reads it whole. *tag_fallback* and *named* are :func:`_walk_path`'s.
    """
    return _walk_path(target, parts, tag_fallback=tag_fallback, named=named).ends()


def _common_type(found: list[Any]) -> Any | None:
    """Fold the types the branches reach at one path into the type a value there is coerced by.

    Their common type when they all agree, ``str`` -- the raw token, left for construction
    to read by the variant it picks -- when they do not, and None when there is none.
    """
    if not found:
        return None
    first = found[0]
    return first if all(t == first for t in found[1:]) else str


def _resolve_field_type(
    target: Any,
    parts: list[str],
    *,
    tag_fallback: bool = True,
    named: NamingView | None = None,
) -> Any | None:
    """Return the type a value at the dotted path *parts* is coerced by, None if no branch accepts it.

    The fold (:func:`_common_type`) of :func:`_field_types`, whose arguments it takes.
    """
    return _common_type(_field_types(target, parts, tag_fallback=tag_fallback, named=named))


def _names_class_key_by_fallback(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True if the path's last segment is the class key, reached by the walk's fallback.

    The walk's own answer: the path resolves with the tag rule and does not without it,
    so a member spelled like the tag -- a field, a subclass-only field, a callable's
    directive -- is never mistaken for the tag.
    """
    return (
        bool(parts)
        and parts[-1] == _defaults.CLASS_KEY
        and _resolve_field_type(target, parts, named=named) is not None
        and _resolve_field_type(target, parts, tag_fallback=False, named=named) is None
    )


def _walk_addresses_callable_key(walk: _Walk, parts: list[str]) -> bool:
    """Return True if *walk*, the walk of the dotted path *parts*, names a key inside a callable spec.

    Below a ``Callable`` field, everything is one answer, because everything below it is
    one dict the parser writes verbatim: an opener, a key of a nested target spec, an
    argument under ``args``, or a field of a ``class`` no signature names. Which of those a
    key is, and whether it is acceptable, the opener decides at construction, and a path
    does not see the opener. Below a field of any other type, the spec is a typed call: its
    ``call`` and ``args`` keys and what is below them (:func:`_opens_spec_subtree`).

    The adapters register a flag on this answer alone, so the caller must strip an
    append/delete suffix first: those flags are registered when typed, in the shape
    their mode demands.

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    return any(_is_callable(e.stone.node) or _opens_spec_subtree(e.stone, parts[k], k) for k, e in walk.edges())


def _opener_at(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True if the last segment of *parts* opens a spec at the path before it (:func:`_opener_reader_at`)."""
    return _opener_reader_at(target, parts, named) is not None


def _opener_reader_at(target: Any, parts: list[str], named: NamingView | None = None) -> Any:
    """Return the type reading the last segment of *parts* as an opener of a spec at the path before it, or None.

    What reads it is :func:`~confarg._typedload._construct.opener_reader`'s answer for the
    type the walk reached there, so a struct variant owning the key keeps it, and a Callable
    reads it before an ``Any`` whatever their order. The walk only says where a spec can be
    opened: below a node that reads specs, or a field that takes a typed call
    (:func:`_opens_spec_subtree`), never at the root for a typed call, nor in a subtree whose
    keys it reads as written, the arguments of a target no opener names. A field named like
    an opener is no opener of its parent.

    Dev Notes:
        docs-dev/architecture/callables.md#cli
    """
    if not parts or not names_an_opener(parts[-1]):
        return None
    return _walk_opener_reader(_walk_path(target, parts, named=named), parts)


def _walk_opener_reader(walk: _Walk, parts: list[str]) -> Any:
    """Return :func:`_opener_reader_at`'s answer from *walk*, the walk of *parts*."""
    k = len(parts) - 1
    if k < 0 or not names_an_opener(parts[k]):
        return None
    for e in walk.layers[k]:
        if e.before.str_subtree or not (_reads_specs(e.stone.node) or _opens_spec_subtree(e.stone, parts[k], k)):
            continue
        if (reader := opener_reader(e.stone.reached, parts[k])) is not None:
            return reader
    return None


def _is_collection_patch_path(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True if the dotted path indexes a list/tuple/set or keys a dict.

    Such paths (e.g. ``users.0``, ``dbs.1.port``, ``foo.bar``) are open-ended, so no
    static walk can list them: the adapters register their flags when argv types them.
    A key below a Protocol is one too, its implementer's members known to no static walk.
    Pure struct-field, namedtuple, and callable paths return False; a collection or a
    namespace below a namedtuple's field is a patch, as one below a struct's is.

    Dev Notes:
        docs-dev/architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity
    """
    return any(
        _type_kind(e.stone.node) in _COLLECTION_KINDS
        or _is_protocol_node(e.stone.node)
        or parts[k] in _locals_keys_nested(e.stone.reached)
        for k, e in _walk_path(target, parts, named=named).edges()
    )


def _registered_when_typed(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True if the adapters register this path's flag only when argv types it.

    A collection patch (:func:`_is_collection_patch_path`), or a class key the walk
    reaches by its fallback (:func:`_names_class_key_by_fallback`) -- whatever the parent, as
    vanilla's tag rule answers whatever the parent. The static walk lists neither, so
    the argv scan registers them, and the loop that writes the adapters' CLI channel
    writes them as it writes any flag, in the order argv spells it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity
    """
    return _is_collection_patch_path(target, parts, named) or _names_class_key_by_fallback(
        target,
        parts,
        named,
    )


def _path_unknown(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True when *parts* names no node a flag can write: vanilla refuses it as unknown.

    A path the walk resolves is a member; a path below a dict-typed node is a key the dict
    takes, whatever it spells.
    """
    return _resolve_field_type(target, parts, named=named) is None and not _is_dict_at_path(
        target,
        parts,
        named,
    )


def _is_dict_at_path(target: Any, parts: list[str], named: NamingView | None = None) -> bool:
    """Return True if any way of the walk stands on a dict at a non-empty proper prefix of *parts*.

    The node a way stands on, not the type the prefix reaches: a field typed
    ``dict[str, Any] | None`` or ``dict[str, Any] | Inner`` reaches the union, and its dict
    variant takes what is below as a key, as a plain dict field and the environment do. A
    way that refuses the path at a sequence below the dict takes nothing
    (:func:`_refuses_at_a_sequence`): its segment is no key of the dict but a patch key of
    the sequence, which the merge would read as its own. *named* is :func:`_walk_path`'s.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#one-walk-many-questions
    """
    walk = _walk_path(target, parts, named=named)
    return any(
        k >= 1 and _is_dict(e.stone.node)
        for k, e in walk.edges_on_ways(lambda refusal: not _refuses_at_a_sequence(refusal))
    )


class _Unreached(enum.Enum):
    """Why a path names nothing a flag writes: the cause both channels spell their refusal of it by."""

    NAMELESS = enum.auto()  # it ends in no name: nothing, ``+`` or ``-`` after its last separator
    NO_ELEMENT = enum.auto()  # a segment below a sequence names no element of it
    NOT_FOUND = enum.auto()  # any other segment names no member


#: The last segments that name nothing: a path ending in its separator, or in a suffix with no name before it.
_NAMELESS_SEGMENTS = frozenset({"", APPEND_SUFFIX, DELETE_SUFFIX})


def _unreached(
    target: Any,
    parts: list[str],
    named: NamingView | None = None,
) -> tuple[_Unreached, int] | None:
    """Return why *parts* names nothing a flag writes and the position of its segment at fault, None if it names one.

    Asked only when vanilla's loop refuses the path (:func:`_path_unknown`): by that loop for
    an unknown flag, and by the environment for a variable below its first segment, so a
    flag and a variable of one path are refused for one cause. A last segment
    naming nothing (:data:`_NAMELESS_SEGMENTS`) is a missing name; a segment a way of the walk
    refuses standing on a sequence (:func:`_refuses_at_a_sequence`) names no element, which
    stored would reach the merge as a list-patch key, the shallowest one where
    several ways refuse so; any other path names no member, its last segment at fault.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#a-path-no-flag-reaches-is-refused-below-the-first-segment
        docs-dev/architecture/cli-parsing/collection-patches.md#a-segment-below-a-sequence-is-an-index
    """
    if not _path_unknown(target, parts, named):
        return None
    if len(parts) > 1 and parts[-1] in _NAMELESS_SEGMENTS:
        return _Unreached.NAMELESS, len(parts) - 1
    walk = _walk_path(target, parts, named=named)
    at = next((k for k, e in walk.edges() if _refuses_at_a_sequence(e)), None)
    return (_Unreached.NOT_FOUND, len(parts) - 1) if at is None else (_Unreached.NO_ELEMENT, at)


def _refuse_unreached_flag(token: str, path: list[str], unreached: tuple[_Unreached, int] | None) -> NoReturn:
    """Refuse the flag *token*, whose *path* names nothing a flag writes, for the cause :func:`_unreached` gave.

    Raises:
        UnknownArgumentError: Always.
    """
    cause, at = unreached or (_Unreached.NOT_FOUND, len(path) - 1)
    if cause is _Unreached.NAMELESS:
        raise UnknownArgumentError(_capitalized(_missing_field_name(token[: token.rfind(".") + 1])))
    if cause is _Unreached.NO_ELEMENT:
        msg = f"Unknown argument: {token!r} ({_no_element(path[at], '.'.join(path[:at]))})"
        raise UnknownArgumentError(msg)
    hint = _help_hint(token)
    msg = f"Unknown argument: {token!r} ({_field_not_found('.'.join(path))})" + (f".{hint}" if hint else "")
    raise UnknownArgumentError(msg)


def _refuse_a_class_key(token: str, key: str, path: list[str], at: int) -> NoReturn:
    """Refuse the flag *token*, whose *path* keys the dict keyed by classes at ``path[:at]`` segment by segment.

    *key* is the token's path as spelled after the ``cli_prefix``, so the dict's own flag is
    the token cut after its ``at``-th segment.

    Raises:
        UnknownArgumentError: Always, showing the flag that sets the dict whole.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#a-dict-keyed-by-classes-is-set-whole
    """
    flag = token[: len(token) - len(key)] + ".".join(key.split(".")[:at])
    msg = f"Unknown argument: {token!r} ({_keyed_by_classes('.'.join(path[:at]), f'{flag} ')})"
    raise UnknownArgumentError(msg)


#: The kinds whose members are named: a segment below one names a key, never an index.
_KEYED_KINDS = frozenset({_TypeKind.DICT, _TypeKind.STRUCT, _TypeKind.TAGGABLE_LEAF})


def _delete_index(target: Any, parts: list[str], named: NamingView | None = None) -> int | None:
    """Return the index a delete at *parts* removes, None when it removes the key its last segment names.

    The one decoder of a delete's last segment, for a flag (``--xs.1-``) and a variable
    (``XS__1-``) alike. A segment spelling no index as ``str()`` writes one
    (:func:`~confarg._dictexpr._expressions._list_index`) is a key. One spelling an index is a
    key where every branch of the walk taking the path stands on a dict, a struct or a
    fixed-length sequence, whose position a delete unsets in place, and an index
    anywhere else: a list, a set or a variadic tuple, a node no type describes (an ``Any``, a
    callable's spec), or a union whose branches disagree.

    Dev Notes:
        docs-dev/architecture/cli-parsing/collection-patches.md#the-type-decides-what-a-delete-removes
    """
    index = _list_index(parts[-1])
    if index is None:
        return None
    last = _walk_path(target, parts, named=named).layers[-1]
    stands_on = [e.stone.node for e in last if e.after is not None]
    keyed = all(_type_kind(node) in _KEYED_KINDS or _fixed_seq_types(node) is not None for node in stands_on)
    return None if stands_on and keyed else index


def _member_names(pt: Any) -> list[str]:
    """Return the exact spellings of the named members of container type ``pt``.

    A struct's members (:func:`~confarg._types._struct_member_names`, subclass-only names
    included), a namedtuple's fields, and either across a union's variants: the names
    :func:`_segment_names_real_field` answers by declaration. A position counts nothing
    here -- a namedtuple index, a sequence index, a dict key -- and neither does a
    callable's sub-key, for none of those is a declared name.
    """
    match _type_kind(pt):
        case _TypeKind.UNION:
            return list(dict.fromkeys(n for v in _union_branches(pt) for n in _member_names(v)))
        case _TypeKind.NAMEDTUPLE:
            return list(_namedtuple_fields(_resolve_type(pt)))
        case _TypeKind.STRUCT | _TypeKind.TAGGABLE_LEAF:
            return _struct_member_names(_resolve_type(pt))
        case _:
            return []


def _names_at(types: Iterable[Any], naming: Any = None) -> list[str]:
    """Return the names a node that may be any of *types*, holding *naming*, reads as its members.

    The :func:`_member_names` each type declares, then, where the node names a class, the
    members of that class (:func:`~confarg._naming.named_member_names`): below a Callable or
    an ``Any`` its opener's class, whose keys the walk types by its parameters.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key
    """
    types = list(types)
    declared = [n for tp in types for n in _member_names(tp)]
    named = [] if naming is None else [n for tp in types for n in named_member_names(tp, naming)]
    return list(dict.fromkeys([*declared, *named]))


def _segment_names_real_field(pt: Any, seg: str, naming: Any = None) -> bool:
    """Return True if ``seg`` names a real member of container type ``pt``, holding *naming*.

    Decides "field or reserved word?" for force casts and the locals namespace: a real
    field of that name always wins. A name :func:`_names_at` lists is one, and every
    segment is a real key of a dict, or of a union holding one; lists, sets, tuples,
    callables, and scalars have no named members (False) unless they name a class that has.

    Dev Notes:
        docs-dev/architecture/cli-parsing/casts-and-reserved-words.md#real-field-wins
    """
    if any(_type_kind(branch) is _TypeKind.DICT for branch in _union_branches(pt)):
        return True
    return seg in _names_at([pt], naming)


def _locals_keys(target: Any) -> tuple[str, ...]:
    """Return the names that address the local-variables namespace for *target*.

    Each candidate from :data:`~confarg._defaults.LOCALS_KEYS` survives unless
    :func:`_segment_names_real_field` says it names a real member of what stands beside the
    namespace at the top of the configuration. An empty result means the target has no
    namespace (it owns both names). A root set whole holds its value under ``__root__``, so
    only a struct variant's fields stand there: a scalar, dict or namedtuple root keeps both
    names, and a mixed root those its struct variants leave. Must depend on *target*
    only.

    Dev Notes:
        docs-dev/architecture/locals.md#derived-name
    """
    tp = _resolve_type(target)
    beside = [b for b in _union_branches(tp) if _is_struct(b)] if _root_kind(tp).sets_whole else [tp]
    return tuple(key for key in _defaults.LOCALS_KEYS if not any(_segment_names_real_field(b, key) for b in beside))


def _locals_keys_nested(*types: Any) -> tuple[str, ...]:
    """Names addressing a local-variables namespace at a node inside the target, which may be any of *types*.

    A name no class the node may build claims as a real member
    (:func:`_segment_names_real_field`), whatever class its tag names: every variant of a
    union counts, as every subclass of a struct does, and a dict claims every name. Only a
    node that may be struct-like (a struct, a namedtuple, a union holding one) holds a
    namespace. The classes the walk builds for itself (:func:`_synthesized`) build nothing.
    Use :func:`_locals_keys` for the root, where a scalar root also keeps the namespace.

    Dev Notes:
        docs-dev/architecture/cli-parsing/casts-and-reserved-words.md#every-class-a-node-may-build-counts
    """
    resolved = [_resolve_type(tp) for tp in types]
    members = [m for r in resolved for m in (_union_args_no_none(r) if _is_union(r) else [r]) if not _synthesized(m)]
    if not any(_is_struct(m) or _is_namedtuple(m) for m in members):
        return ()
    return tuple(key for key in _defaults.LOCALS_KEYS if not any(_segment_names_real_field(m, key) for m in members))


def _step_edges(
    states: list[_WalkState],
    part: str,
    depth: int,
    naming: Any,
    *,
    tag_fallback: bool = True,
) -> list[_Edge]:
    """Step every state in *states* along *part* (:func:`_step`), each way it can, in order.

    The one step of every walk: the path walk keeps the edges (:func:`_walk_path`), a walker
    over data the states they land on (:func:`_step_states`).
    """
    return [
        _Edge(state, stone, after)
        for state in states
        for stone, after in _step(state, part, depth, naming, tag_fallback=tag_fallback)
    ]


def _distinct(states: Iterable[_WalkState]) -> list[_WalkState]:
    """Return *states* each once, in order, compared by equality: a type need not hash."""
    kept: list[_WalkState] = []
    for state in states:
        if state not in kept:
            kept.append(state)
    return kept


def _landed(edges: list[_Edge]) -> list[_WalkState]:
    """Return the states *edges* land on, each once, in order."""
    return _distinct(e.after for e in edges if e.after is not None)


def _step_states(states: list[_WalkState], part: str, depth: int, naming: Any) -> list[_WalkState]:
    """Step every state in *states* along *part* (:func:`_step_edges`), keeping each state it lands on once.

    What a walker over data carries from a node to its child: the ways the walk reaches the
    child, each once, so a union met at every level never forks the walk again.
    """
    return _landed(_step_edges(states, part, depth, naming))


def _locals_keys_reached(states: list[_WalkState], target: Any, *, depth: int) -> tuple[str, ...]:
    """Names addressing a namespace at a node the walk reaches in *states*, at *depth* below *target*'s root.

    The one question asked at a node, carrying the walk down to it by :func:`_step_states`. The root's are
    :func:`_locals_keys`. Below it, the names no type a state reaches claims
    (:func:`_locals_keys_nested`); none where the node is no position of the target, or where
    a way reaches it below a spec or an untyped token, which holds no namespace.
    """
    if depth == 0:
        return _locals_keys(target)
    if not states or any(s.in_spec or s.str_subtree for s in states):
        return ()
    return _locals_keys_nested(*(s.reached for s in states))


def _locals_segment_index(target: Any, parts: list[str]) -> int | None:
    """Index of the segment at which *parts* enters a namespace, or None.

    Dev Notes:
        docs-dev/architecture/locals.md#per-node-namespaces
    """
    states = [_walk_start(target)]
    for i, part in enumerate(parts):
        if part in _locals_keys_reached(states, target, depth=i):
            return i
        states = _step_states(states, part, i, None)
    return None


def detect_force_cast(
    path: list[str],
    target: Any,
    named: NamingView | None = None,
) -> tuple[list[str], str | None]:
    """Decide whether ``path``'s trailing segment is a force-cast suffix.

    Returns ``(path_without_cast, cast_name)`` when the last segment is one of
    :data:`~confarg._cast.FORCE_CAST_NAMES`, it names no real field or key of the parent
    (real field wins), and, for a scalar cast, a branch of the parent's type holds the
    cast's type: a cast naming anything else would place a value the field does not
    accept, so the key keeps its path and the walk refuses it as unknown, as the adapters'
    registration never offers it. Otherwise ``(path, None)``. At the root only ``json`` is
    a cast, injecting the whole configuration (empty path returned); a scalar cast word
    there keeps its path.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds
    """
    if not path or path[-1] not in FORCE_CAST_NAMES:
        return path, None
    parent = path[:-1]
    if not parent:
        # A real root field named `json` wins, as a nested one does.
        root_naming = None if named is None else named(())
        if path[-1] == JSON_CAST_NAME and not _segment_names_real_field(target, path[-1], root_naming):
            return [], path[-1]
        return path, None
    branch_types = _field_types(target, parent, named=named)
    parent_type = _common_type(branch_types)
    naming = None if named is None else named(tuple(parent))
    if parent_type is None or _segment_names_real_field(parent_type, path[-1], naming):
        return path, None
    # Each branch is asked what it holds, never the fold: branches that disagree fold to
    # `str`, which holds no other cast, where the variant construction picks may.
    cast_tp = SCALAR_CAST_TYPES.get(path[-1])
    if cast_tp is not None and not any(holds_the_cast(t, cast_tp) for t in branch_types):
        return path, None
    return parent, path[-1]


def _takes_json(tp: Any, value: str) -> bool:
    """Return whether the value *value*, at a position of type *tp*, is decoded as JSON.

    A ``{``- or ``[``-led value is, where a variant of *tp* reads the object or the array it
    opens (:func:`~confarg._types._reads_json_shape`); anywhere else it is text, as any value
    is. The one answer for a whole value and an item, on argv and in the environment alike;
    *tp* is None at a position no type describes.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    return value.startswith(("{", "[")) and tp is not None and _json_shape_readers(tp, value[0])[0]


def _read_json(value: str, tp: Any, spelling: str, at: Sequence[str | int]) -> Any:
    """Read the value *value* a position of type *tp* takes as JSON (:func:`_takes_json`), as data.

    Text that is no JSON is refused, naming *spelling*, where every variant of *tp* reads the
    shape it opens: no reading of it builds the position. Where a variant may take it as
    text, it is that text, marked :class:`~confarg._types._IllFormedJson` so construction
    gives the decode error should no variant take it.

    Args:
        value: The ``{``- or ``[``-led text.
        tp: The type of the position it lands at.
        spelling: The flag or the variable as its channel writes it, for a refusal.
        at: The position it lands at, from the configuration root.

    Returns:
        The decoded value, or the text marked as no JSON.

    Raises:
        ConfargError: If *value* is no JSON and every variant of *tp* reads its shape, or
            :func:`~confarg._cast.decode_json` refuses the decoded value.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    try:
        return decode_json(value, spelling, at)
    except json.JSONDecodeError as e:
        if _json_shape_readers(tp, value[0])[1]:
            raise ConfargError.invalid_json(spelling, e) from e
        return _IllFormedJson(value)


def _read_item(et: Any, token: str, spelling: str, at: Sequence[str | int]) -> Any:
    """Read the item *token* of a collection whose items are of type *et*, as a whole value of *et* is read.

    JSON where *et* reads the shape it opens (:func:`_read_json`), else a token coerced as
    the merged dict holds it (:func:`~confarg._typedload._coerce._try_coerce`); *at* is the
    item's own position.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    if _takes_json(et, token):
        return _read_json(token, et, spelling, at)
    return _try_coerce(et, _StrToken(token), spelling)


class _EqValue(str):
    """The value half of a ``--key=value`` token: a value whatever it looks like.

    Shape alone cannot tell ``--x`` the value from ``--x`` the flag, so the one token
    whose position already proved it is a value carries that proof forward.
    :func:`_looks_like_flag` reads it, and so does :func:`_parse_cli`'s host mode, which
    never leaves one to the host as a positional; every consumption site rewraps the
    token (``_StrToken``, ``json.loads``, ``Path``), so the marker never reaches a
    merged dict.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """

    __slots__ = ()


@dataclass(frozen=True)
class HostBound:
    """What a host framework bound to one occurrence of a confarg flag, on an adapter.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """

    #: The index after the last token the host bound to the occurrence.
    end: int
    #: The host bound an exact count of several tokens: a fixed-arity flag's positions, read one
    #: by one, never as a whole value.
    positions: bool = False


#: Asked of the argv, the index of the first token after a confarg flag, the flag's name as
#: registration names it, and the type vanilla's loop consumes for: what the host bound to it.
type HostBinds = Callable[[Sequence[str], int, str, Any], HostBound]


def _looks_like_flag(token: str) -> bool:
    """True if *token* looks like a CLI flag: ``--`` followed by a letter or underscore.

    A bare ``--``, ``--:`` or ``--3`` is no flag, and neither is the value half of
    ``--key=value``, however it is spelled.
    """
    if isinstance(token, _EqValue):
        return False
    return token.startswith("--") and len(token) > 2 and (token[2].isalpha() or token[2] == "_")  # noqa: PLR2004  # length of the "--" prefix


def looks_like_short_option(token: str) -> bool:
    """True if *token* looks like a short option: ``-`` followed by a letter, and no number.

    Vanilla has no short option, so it reads such a token as a value; beside a host, which may
    have one, it ends a run (:func:`_value_run`). A negative number, ``-inf`` and ``-nan``
    included, a lone ``-`` and the value half of ``--key=value`` are none.

    Dev Notes:
        docs-dev/architecture/cli-parsing/reading-beside-a-host.md#what-is-settled
    """
    if isinstance(token, _EqValue) or len(token) < 2 or token[0] != "-" or not token[1].isalpha():  # noqa: PLR2004  # "-" and one letter
        return False
    try:
        float(token)
    except ValueError:
        return True
    return False


def _value_usage() -> tuple[str, ...]:
    """Return the usage of a flag whose value is one token of no shape more particular."""
    return (_defaults.VALUE_PLACEHOLDER,)


def _json_usage() -> tuple[str, ...]:
    """Return the usage of a flag only a JSON token fills, a ``.json`` cast's among them."""
    return (_defaults.JSON_PLACEHOLDER,)


def _require_value(
    args: Sequence[str],
    i: int,
    token: str,
    usage: Callable[[], tuple[str, ...]] = _value_usage,
) -> None:
    """Raise unless *args* holds a value for *token* at *i*.

    The one guard behind "a value-taking flag always needs its value": argv running out
    and the next token being another flag are the same failure, so every value-consuming
    branch asks it here instead of spelling the test again -- including the fixed-arity
    branch, which asks it once per positional token
    (:func:`_consume_fixed_tuple_args`). *usage* returns the shapes
    :meth:`ConfargError.missing_value` spells; it is called only on the refusal, since every
    scalar token passes through here and the spelling costs thirty times the test.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    if i >= len(args) or _looks_like_flag(args[i]):
        raise ConfargError.missing_value(token, usage())


def _value_run(args: Sequence[str], i: int, ends_run: Callable[[str], bool] | None = None) -> tuple[list[str], int]:
    """Return the value run starting at *i* in *args*, and the index after it.

    The run is every token from *i* up to the first one :func:`_looks_like_flag` calls a
    flag, or *ends_run* ends, or to the end of *args*; it may be empty. The index returned
    is never below *i*, and the scan is bounded by ``len(args)``, so a caller advancing by
    it always terminates.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """

    def ends(token: str) -> bool:
        return _looks_like_flag(token) or (ends_run is not None and ends_run(token))

    end = next((j for j in range(i, len(args)) if ends(args[j])), max(i, len(args)))
    return list(args[i:end]), end


def _usage_shapes(tp: Any) -> tuple[str, ...]:
    """Return the shapes a missing value's usage spells for a flag of type *tp*, one per alternative.

    A union spells each of its variants but ``None``, in their order and once each; any
    other type is its own one variant. A fixed arity spells one placeholder per position, a
    namedtuple's named by its field as its ``--<flag>.<field>`` sub-flag names it
    (``<x> <y>``) and a ``tuple[X, Y]``'s ``<value>``; a struct or a dict, which only a
    JSON token fills, ``<json>``; anything else ``<value>``, a callable and a registered
    leaf included, whose ordinary spelling is one plain token. The one spelling, for
    vanilla's loop and for the spec a front-end refuses a bare occurrence from
    (:attr:`~confarg.cli.FlagSpec.usage`), so the two cannot disagree.

    Args:
        tp: The type the flag sets, as resolved, ``Optional`` kept.

    Returns:
        The shapes, each its placeholders space-separated, for
        :meth:`~confarg.exceptions.ConfargError.missing_value` to lay out.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    tp = _resolve_type(tp)
    variants = _union_args_no_none(tp) if _is_union(tp) else [tp]
    return tuple(dict.fromkeys(_variant_usage(v) for v in variants))


def _variant_usage(tp: Any) -> str:
    """Return the one shape :func:`_usage_shapes` spells for the type *tp*, no union."""
    kind = _type_kind(tp)
    if kind == _TypeKind.NAMEDTUPLE:
        return " ".join(f"<{name}>" for name in _namedtuple_fields(_resolve_type(tp)))
    if kind == _TypeKind.TUPLE and (positions := _fixed_seq_types(tp)) is not None:
        return " ".join(_defaults.VALUE_PLACEHOLDER for _ in positions)
    if kind in {_TypeKind.STRUCT, _TypeKind.DICT}:
        return _defaults.JSON_PLACEHOLDER
    return _defaults.VALUE_PLACEHOLDER


def _check_reserved_key_conflict(target: Any, name: str, detail: str) -> None:
    """Raise ConfargError if the reserved name *name* is also a top-level field of *target*.

    *detail* supplies the name-specific explanation and remedy. A falsy *name* means the
    feature is disabled.
    """
    if not name:
        return

    def _check_struct(tp: Any) -> None:
        if name in _struct_fields(tp):
            msg = f"{name!r} is a reserved name but {_spell_type(tp)} has a field named {name!r}. {detail}"
            raise ConfargError(msg)

    tp = _resolve_type(target)
    if _is_struct(tp):
        _check_struct(tp)
    elif _is_union(tp):
        for variant in _union_args_no_none(tp):
            v = _resolve_type(variant)
            if _is_struct(v):
                _check_struct(v)


def _reserved_segment(path: Sequence[str]) -> str | None:
    """Return the first segment of *path* spelling a key confarg reserves, or ``None``.

    The one test a flag's path, an environment variable's and a mount point's are put to: none
    of them may write a key the merge or ``build()`` reads as its own
    (``_defaults.RESERVED_KEYS``), which only a configuration file writes.

    Dev Notes:
        docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
    """
    return next((seg for seg in path if seg in _defaults.RESERVED_KEYS), None)


def _check_config_flag_conflict(target: Any, config_flag: str, cli_prefix: str) -> None:
    """Raise ConfargError if *config_flag* is also a top-level field name of *target*.

    The parser intercepts ``--<config_flag>`` as a file path, so no flag could set that field.
    """
    flag_display = f"--{cli_prefix}.{config_flag}" if cli_prefix else f"--{config_flag}"
    _check_reserved_key_conflict(
        target,
        config_flag,
        f"It names the config-file flag ({flag_display}), so the field cannot be set via CLI:"
        f" the flag is intercepted before field lookup."
        f" Pass a different config_flag to merge()/load(), e.g. config_flag='conf'.",
    )


# ---------------------------------------------------------------------------
# Helpers for the main parse loop
# ---------------------------------------------------------------------------


def _normalize_eq_args(args: Sequence[str]) -> list[str]:
    """Split --key=value tokens into --key value pairs.

    The value half comes back as an :class:`_EqValue`, so a value that itself looks
    like a flag (``--key=--value``) survives every later flag-check, and re-running
    this over a split argv splits it no further.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    normalized: list[str] = []
    for tok in args:
        if not isinstance(tok, _EqValue) and tok.startswith("--") and "=" in tok:
            flag, _, val = tok.partition("=")
            normalized.append(flag)
            normalized.append(_EqValue(val))
        else:
            normalized.append(tok)
    return normalized


def _in_cli_prefix(raw_key: str, cli_prefix: str) -> bool:
    """Return True when the flag *raw_key* spells lives in the *cli_prefix* namespace."""
    return not cli_prefix or raw_key == cli_prefix or raw_key.startswith(f"{cli_prefix}.")


def _strip_cli_prefix(raw_key: str, cli_prefix: str, token: str) -> str:
    """Return raw_key with cli_prefix stripped, or raise UnknownArgumentError.

    The bare prefix with a merge suffix (``app+``) is no flag of the namespace, but the
    mistake is about the root, not about the prefix: it strips to the suffix alone, which
    :func:`_merge_suffix_on_root` tells the caller to refuse as such.
    """
    if not cli_prefix:
        return raw_key
    if not _in_cli_prefix(raw_key, cli_prefix):
        if raw_key.startswith(cli_prefix) and _merge_suffix_on_root(suffix := raw_key.removeprefix(cli_prefix)):
            return suffix
        msg = f"Unknown argument: {token!r}. Expected arguments to start with --{cli_prefix}.{_help_hint(token)}"
        raise UnknownArgumentError(msg)
    return "" if raw_key == cli_prefix else raw_key.removeprefix(f"{cli_prefix}.")


def _merge_suffix_on_root(key: str) -> str | None:
    """Return the merge suffix *key* spells on the root, or None: a suffix with no path before it.

    ``--<prefix>+`` strips to that key, as ``<PREFIX>+`` does, and no flag or variable
    patches the root: a struct-like root is patched one field at a time, any other is set
    whole. The CLI refuses it and the environment warns about it, both with the cause.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#the-bare-prefix-names-the-root
    """
    return key if key in {APPEND_SUFFIX, DELETE_SUFFIX} else None


def strip_argv_prefix(argv: Sequence[str], cli_prefix: str) -> list[str]:
    """Return *argv* with *cli_prefix* removed from its flags, dropping foreign tokens.

    ``--k=v`` is normalized first, so both spellings strip alike. A flag outside the namespace
    is dropped with its value tokens, so what remains keeps its order, which the argv scans of
    registration and completion read. The bare ``--<prefix>`` is dropped too: a scalar root's
    flag carries no config file and names no path below the root.
    """
    if not cli_prefix:
        return list(argv)
    args = _normalize_eq_args(list(argv))
    dot_pfx = f"{cli_prefix}."
    out: list[str] = []
    i = 0
    while i < len(args):
        token = args[i]
        if not _looks_like_flag(token) or not token[2:].startswith(dot_pfx):
            i = _skip_flag_values(args, i) if _looks_like_flag(token) else i + 1
            continue
        out.append(f"--{token[2:].removeprefix(dot_pfx)}")
        run, i = _value_run(args, i + 1)
        out.extend(run)
    return out


_LOCALS_GRAFT = "_confarg_locals_graft"


@functools.cache
def _locals_walk_root(locals_keys: tuple[str, ...]) -> Any:
    """Return a dataclass with one ``dict[str, Any]`` field per local-variables key.

    Grafted onto the walk target by :func:`_walk_target` so ``--<key>.<name>`` paths
    resolve like a real dict field. It answers those keys and nothing else: no class is
    dispatched on it, so :func:`_walk_path` never answers the class key at it.
    Validation happens in the pipeline, not here.

    Dev Notes:
        docs-dev/architecture/locals.md#walk-target-graft
    """
    name = "_LocalsRoot_" + "_".join(locals_keys)
    fields = [(key, dict[str, Any]) for key in locals_keys]
    return dataclasses.make_dataclass(name, fields, namespace={_LOCALS_GRAFT: True})


def _walk_target(target: Any, locals_keys: tuple[str, ...]) -> Any:
    """Return the target to resolve dotted paths against, with the locals namespace grafted on.

    A non-struct root is set whole, from ``__root__``, so no dotted path reaches into its
    value: its walk target is the locals namespace beside it, alone. Use the result only
    for path resolution; classify the root (scalar vs struct) and check config-flag
    conflicts against the real ``target``. *locals_keys* must come from
    :func:`_locals_keys`: grafting a name that is also a real field silently routes
    ``--<name>.x`` away from that field. Nested namespaces are handled by
    :func:`_resolve_field_type` itself.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-non-struct-root-is-set-whole
    """
    if not _is_struct_like(_resolve_type(target)):
        return _locals_walk_root(locals_keys)
    if not locals_keys:
        return target
    return target | _locals_walk_root(locals_keys)


def _addresses_key(key: str, reserved: str) -> bool:
    """Return True when a dotted flag/env path addresses the reserved name *reserved*.

    That is, the bare name or any dotted path beneath it, with or without a trailing merge
    suffix: ``--config``, ``--config.db``, ``--config.dbs+`` and a bare ``--config+`` all
    address the config flag. The last of them is a mistake, but it is a mistake about this
    flag, so it is intercepted here and reported by the one error that explains it rather
    than looking like an unknown flag. A falsy *reserved* never matches.
    """
    if not reserved:
        return False
    key = key.removesuffix(APPEND_SUFFIX)
    return key == reserved or key.startswith(reserved + ".")


def _config_subpath(key: str, config_flag: str) -> str:
    """Return the mount subpath a ``--<config_flag>…`` flag key addresses.

    ``config`` and ``config+`` address the root (``""`` and ``"+"``), ``config.db`` addresses
    ``db``, ``config.dbs+`` addresses ``dbs+``. A trailing merge suffix is carried through
    rather than stripped, because what appending means is the pipeline's call, not the scan's.
    Both vanilla's scan and the adapters' re-scan read it from here, so they cannot
    disagree.
    """
    if key.startswith(config_flag + "."):
        return key.removeprefix(f"{config_flag}.")
    return key[len(config_flag) :]


def _mount_owner(tp: Any) -> tuple[str, Sequence[str] | None]:
    """Return the type name and field names of the node a mount check fails in.

    A union gathers the field names of its struct-like variants, so a subpath that misses
    every variant at once is told what any of them would have accepted; ``None`` means the
    node holds no named fields at all (a scalar, a collection).
    """
    tp = _resolve_type(tp)
    if _is_struct(tp):
        return _spell_type(tp), tuple(_struct_fields(tp))
    if _is_namedtuple(tp):
        return _spell_type(tp), tuple(_namedtuple_fields(tp))
    if _is_union(tp):
        names = sorted({n for v in _union_args_no_none(tp) for n in (_mount_owner(v)[1] or ())})
        return _spell_type(tp), tuple(names) or None
    return _spell_type(tp), None


def _check_mount_subpath(target: Any, subpath: str, spelling: str) -> None:
    """Raise when a config-flag mount subpath names no node of *target*.

    The check the flag's interception runs once the type walk is available: the flag is
    intercepted before field lookup, so a misspelled subpath would otherwise mount a whole
    file at a key nobody declared and surface much later as an unknown-field error from
    ``build()``. A trailing merge suffix is stripped first; the empty subpath is the root and
    always valid. A path is accepted at whatever depth it resolves — dict keys and sequence
    indices included — because whether the node it names can hold the fragment is the mount's
    call, not the scan's.

    *spelling* is the flag as its own channel writes it (``--config.dbb``,
    ``CONFARG_CONFIG__DBB``), passed in because the walk that decides cannot know it. The
    environment passes an already-resolved subpath, because its match is case-insensitive
    and this walk is exact.

    Raises:
        ConfargError: When the subpath names no field of the node it descends to, a
            segment spells a key confarg reserves (:func:`_reserved_segment`), or it is
            deeper than a configuration nests.

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#type-guided-parsing
    """
    path = subpath.removesuffix(APPEND_SUFFIX)
    if not path:
        return
    parts = path.split(".")
    refuse_long_path(parts, spelling)
    if (reserved := _reserved_segment(parts)) is not None:
        raise ConfargError.reserved_key(spelling, reserved)
    walk_target = _walk_target(target, _locals_keys(target))
    for j in range(1, len(parts) + 1):
        if _resolve_field_type(walk_target, parts[:j]) is not None:
            continue
        if j == 1 and not _is_struct_like(_resolve_type(target)):
            msg = (
                f"{spelling} mounts a config file below the {_mount_owner(target)[0]} root, which is set whole: "
                f"write its value under {_defaults.ROOT_KEY!r} in a root config file instead."
            )
            raise ConfargError(msg)
        name, valid = _mount_owner(_resolve_field_type(target, parts[: j - 1]))
        held = ": it holds no nested fields." if valid is None else f". Valid fields: {list(valid)}."
        msg = f"{spelling} names no field of {name} to mount a config file at{held}"
        raise ConfargError(msg)


def _consume_config_paths(
    args: Sequence[str],
    i: int,
    key: str,
    config_flag: str,
    ends_run: Callable[[str], bool] | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Consume config-location tokens for a --config[.subpath] flag, a run *ends_run* may end (:func:`_value_run`).

    Returns (new_i, [(subpath, mount value)]); the value is the raw token -- a local path, a
    URL, or a JSON fragment -- read as an ``__include__`` value by the pipeline
    (docs-dev/architecture/config-files/mounting.md#mounting).

    Raises:
        ConfargError: When no path follows the flag, or the flag is a ``+`` naming no field
            (``--config.+``, ``--config.db.+``), refused in the spelling typed: the scan
            holds *key*, where the mount subpath cannot tell ``--config+`` from ``--config.+``.
    """
    subpath = _config_subpath(key, config_flag)
    typed = args[i]
    paths, end = _value_run(args, i + 1, ends_run)
    if not paths:
        raise ConfargError.missing_config_path(typed)
    field = subpath.removesuffix(APPEND_SUFFIX)
    if field != subpath and (not field or field.endswith(".")):
        remedy = f"{typed.removesuffix(key)}{config_flag}.fieldname{APPEND_SUFFIX} /path/to/file"
        raise ConfargError.append_names_no_field(typed, remedy)
    return end, [(subpath, path) for path in paths]


def _parse_flag_mode(key: str) -> tuple[list[str], bool, bool]:
    """Decode append/delete mode flags from a flag key.

    Returns ``(path, append_mode, delete_mode)``, the suffix dropped from *path*. Whether a
    delete removes an index or a key is the type's to say (:func:`_delete_index`), and a
    force-cast suffix is :func:`detect_force_cast`'s to decode.
    """
    path = key.split(".") if key else []

    append_mode = bool(path) and path[-1].endswith(APPEND_SUFFIX) and len(path[-1]) > 1
    delete_mode = not append_mode and bool(path) and path[-1].endswith(DELETE_SUFFIX) and len(path[-1]) > 1
    if append_mode or delete_mode:
        path[-1] = path[-1][:-1]

    return path, append_mode, delete_mode


def argv_flags(argv: Sequence[str]) -> Iterator[tuple[str, list[str], bool, bool]]:
    """Yield ``(key, path, append_mode, delete_mode)`` for each flag of *argv*, *key* undashed.

    *argv* is split as the loop splits it (:func:`_normalize_eq_args`), afresh on each call,
    and the rest is :func:`_parse_flag_mode`'s.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    for tok in _normalize_eq_args(argv):
        if _looks_like_flag(tok):
            yield (tok[2:], *_parse_flag_mode(tok[2:]))


@dataclass
class _ParseCtx:
    """Shared parse-loop state threaded through token handlers."""

    argv: Sequence[str]
    target: Any
    #: Where ``data`` stands, which reads the identity of each key a flag writes.
    at: MergeAt = field(default_factory=MergeAt)
    #: Where the merge stands at the root of the real target, whose whole value the bare flag writes.
    root_at: MergeAt = field(default_factory=MergeAt)
    data: MergeDict = field(default_factory=dict)
    multi_tokens: dict[tuple[Any, ...], list[str]] = field(default_factory=dict)
    """Tokens every plain multi-token occurrence contributed, keyed by the node they are written to (:meth:`place`).

    Repeating such a flag is a second spelling of listing its tokens in one go, so the
    accumulated list — not the newest occurrence alone — is what gets shaped into the
    stored value.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    refused_runs: dict[tuple[Any, ...], ConfargError] = field(default_factory=dict)
    """The refusal of each run whose one token was refused as a whole value, keyed by the node (:meth:`place`).

    A later occurrence of its flag makes that token an item, so the refusal waits for the
    end of argv, where it is raised if the run never grew (:meth:`write_run`).

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    #: What the layers below argv hold: the config files, then the environment.
    below: MergeDict = field(default_factory=dict)
    #: The nodes argv names anywhere (:func:`_argv_named_nodes`): a lower layer's naming types none of them.
    argv_named: frozenset[tuple[str, ...]] = frozenset()
    #: The objects of a root ``--json``, which lie below the flags.
    root_json: list[MergeDict] = field(default_factory=list)
    #: The tokens the flag being read takes are its positions, never a whole value: the host
    #: bound it an exact count of several (:attr:`HostBound.positions`).
    positions: bool = False
    #: Ends a run beyond a flag's shape, :func:`_parse_cli`'s *ends_run*; a fixed arity's run is never ended by it.
    ends_run: Callable[[str], bool] | None = None

    def write(self, path: list[str], value: Any) -> None:
        """Write *value* at *path*; the empty path is a root set whole, whose value ``__root__`` holds.

        The bare flag of a root set whole, a non-struct or a mixed one (:class:`RootKind`),
        consumes its value as a field flag of its type does, through the same
        handlers, so the one write they make lands it there.

        Dev Notes:
            docs-dev/architecture/cli-parsing/cli-prefix.md#cli_prefix
        """
        if path:
            _set_nested(self.data, path, value, self.at)
        else:
            _set_nested(self.data, [_defaults.ROOT_KEY], value, self.root_at)

    def write_run(self, path: list[str], tokens: list[str], shape: Callable[[], Any]) -> None:
        """Write what *shape* makes of the run *tokens* a multi-token flag accumulated at *path*.

        A run of one token is a whole value, which a later occurrence turns into an item: its
        refusal is kept in :attr:`refused_runs` until then, and the run writes nothing.

        Dev Notes:
            docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
        """
        place = self.place(path)
        self.refused_runs.pop(place, None)
        try:
            value = shape()
        except ConfargError as e:
            if len(tokens) != 1:
                raise
            self.refused_runs[place] = e
            return
        self.write(path, value)

    def place(self, path: list[str]) -> tuple[Any, ...]:
        """Return the node a write at *path* reaches, the same for every spelling of it (:func:`~confarg._merge._peek`).

        The empty path is the root's own value.
        """
        return _peek(self.data, path, self.at).place if path else ()

    def naming(self, prefix: tuple[str, ...]) -> Any:
        """Return what the node at *prefix* names for the flag being typed (:data:`NamingView`).

        argv's own naming written so far, the flags' before the root ``--json`` objects', else
        what lies below argv (:func:`~confarg._naming.argv_naming`): a key written before
        argv's opener is typed by none.
        """
        return argv_naming(prefix, (self.data, *reversed(self.root_json)), self.below, self.argv_named)


def _handle_delete_token(ctx: _ParseCtx, token: str, path: list[str]) -> None:
    """Apply a delete-mode flag (--foo.1- or --foo.bar-) to data, an index or a key delete (:func:`_delete_index`).

    An index delete that follows an append in the node it is written into, as the writes reach
    it (:func:`_peek_nested`), counts the positions after that append.

    Dev Notes:
        docs-dev/architecture/design-decisions/an-argv-delete-is-shaped-by-the-type.md#why-two-shapes
    """
    if (unreached := _unreached(ctx.target, path, ctx.naming)) is not None:
        if unreached[0] is _Unreached.NOT_FOUND and _list_index(path[-1]) is not None:
            msg = f"Unknown argument: {token!r} (field '{'.'.join(path[:-1])}' not found or not indexable)"
            raise UnknownArgumentError(msg)
        _refuse_unreached_flag(token, path, unreached)
    delete_idx = _delete_index(ctx.target, path, ctx.naming)
    if delete_idx is not None:
        parent_path = path[:-1]
        node = _peek_nested(ctx.data, parent_path, ctx.at)
        del_key = ListOp.DELETE_AFTER if isinstance(node, dict) and ListOp.APPEND in node else ListOp.DELETE
        _accumulate_list_delete(ctx.data, parent_path, delete_idx, token, delete_key=del_key, at=ctx.at)
    else:
        # A whole-field delete ends the value at this path, so a later multi-token occurrence
        # starts a new list rather than extending the one the delete just discarded. An index
        # delete is a patch within the list and leaves the accumulation alone.
        _forget_tokens_below(ctx, ctx.place(path))
        ctx.write(path, DICT_DELETE)


def _collect_append_items(  # noqa: PLR0913  # spelling and path name the flag in a refusal; ends_run, a host's run end
    args: Sequence[str],
    i: int,
    et: Any,
    spelling: str,
    at: Sequence[str | int],
    *,
    ends_run: Callable[[str], bool] | None = None,
) -> tuple[list[Any], int]:
    """Collect append-mode values from args, returning (items, new_i).

    Accepts a JSON array literal as a single token, otherwise consumes space-separated
    tokens until the next flag or a token *ends_run* ends a run at (:func:`_value_run`),
    each read as a whole value of *et* is (:func:`_read_item`): a ``[``-led token that is
    no JSON is an item. A JSON value is data
    (:func:`~confarg._cast.decode_json`); *spelling* names the flag or the variable that
    refuses one, and *at* the path of the list the items are appended to, which an item is
    counted from.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    run, end = _value_run(args, i, ends_run)
    if run and run[0].startswith("["):
        parsed = _try_parse_json_list(run[0], spelling, at)
        if parsed is not None:
            return parsed, i + 1  # the array is the one token: the rest of the run is no item

    return [_read_item(et, token, spelling, (*at, n)) for n, token in enumerate(run)], end


def _merge_append_ops(existing: Any, append_items: list[Any]) -> MergeDict:
    """Combine append_items with what the path holds, opened as any op below it opens it.

    So an append after a whole value extends that value, and one after a whole-field delete
    extends nothing (:func:`~confarg._merge._open_for_ops`).
    """
    node = _open_for_ops(existing)
    return {**node, ListOp.APPEND: node.get(ListOp.APPEND, []) + append_items}


def _append_element_type(ends: list[Any]) -> Any | None:
    """Return the type an item appended at a path is coerced by, None where nothing there takes an append.

    Asked of each type the walk reaches at the path (:func:`_field_types`), each union spread
    into its variants, never of their fold: a ``+`` appends wherever a branch holds a list, a
    set or a variadic tuple, as ``--xs.<i>`` patches wherever a branch holds a sequence, so
    ``list[int] | None`` and ``list[int] | str`` take ``--xs+`` as a file's ``__append__``
    does. The items are coerced by the fold of those branches' element types.

    Dev Notes:
        docs-dev/architecture/cli-parsing/collection-patches.md#an-append-reaches-every-sequence-variant
    """
    elements = [_elem_type(node) for end in ends for node in _union_branches(end) if _is_varlen_collection(node)]
    return _common_type(elements)


def _appended_element_type(
    target: Any,
    path: list[str],
    spelling: str,
    ft: Any,
    *,
    named: NamingView | None = None,
) -> Any:
    """Return the type an item appended at *path* is coerced by, or refuse the append.

    The one check of an append's path, for a flag and a variable alike. *spelling*
    is the flag or the variable as its channel writes it, and *ft* the field's type, as the
    message names them; what the append reaches is asked of the walk
    (:func:`_append_element_type`).

    Raises:
        ConfargError: If nothing at *path* holds a list, a set or a variadic tuple.
    """
    et = _append_element_type(_field_types(target, path, named=named))
    if et is None:
        msg = (
            f"Cannot use + (append) syntax on {spelling!r}:"
            f" field '{'.'.join(path)}' has type {_spell_type(ft)}, which is not a list, set, or frozenset."
        )
        raise ConfargError(msg)
    return et


def _write_append(data: MergeDict, path: list[str], items: list[Any], at: MergeAt) -> None:
    """Append *items* at *path* of *data*, after whatever the path already holds there, *at* where *data* stands."""
    existing = _peek_nested(data, path, at) if path else None
    _set_nested(data, path, _merge_append_ops(existing, items), at)


def _handle_append_token(
    ctx: _ParseCtx,
    i: int,
    token: str,
    ft: Any,
    path: list[str],
) -> int:
    """Process an append-mode flag (--foo+ items...) and return the new arg index."""
    et = _appended_element_type(ctx.target, path, token, ft, named=ctx.naming)
    append_items, i = _collect_append_items(ctx.argv, i, et, token, path, ends_run=ctx.ends_run)
    _write_append(ctx.data, path, append_items, ctx.at)
    return i


def _consume_fixed_tuple_args(  # noqa: PLR0913, PLR0917  # token only names the flag in the error
    args: Sequence[str],
    i: int,
    token: str,
    ft: Any,
    path: list[str],
    ctx: _ParseCtx,
) -> int:
    """Consume exactly one argument per position of the fixed-length sequence *ft*.

    Every one of them is required: a fixed arity is not a shape a bare flag is reserved
    for, so argv running short -- or reaching the next flag -- is a missing value and not
    a shorter tuple, whose usage spells every position.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    tokens: list[str] = []
    for _ in _fixed_seq_types(ft) or ():
        _require_value(args, i, token, lambda: _usage_shapes(ft))
        tokens.append(args[i])
        i += 1
    ctx.write(path, _positions_value(ft, tokens, token, path))
    return i


def _takes_a_run(ft: Any) -> bool:
    """Return whether a value of *ft* is spelled as a run of tokens: a collection, a fixed arity, or a union with one.

    The types whose flag :func:`_consume_collection_or_scalar` reads as a run, and whose
    variable the environment reads as a run of one token (:func:`_run_value`).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token
    """
    return _is_varlen_collection(ft) or _fixed_seq_types(ft) is not None or _union_has_seq_variant(ft)


def _variable_run(ft: Any, text: str) -> list[str]:
    """Return the run of tokens a variable's *text* spells at *ft*, a type :func:`_takes_a_run` admits.

    A variable is one token, as ``--tags a`` is. An empty one is no token, the bare flag
    (``APP_TAGS=`` builds ``[]``), unless a scalar variant would read it as ``--p ''`` gives
    it, so ``str | list[str]`` keeps reading ``''``. Where the bare flag needs a value, argv
    refuses it as a missing value; a variable has no flag to complete, so its run of no
    positions is refused by construction.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token
    """
    return [text] if text or _union_has_scalar_variant(ft) else []


def _run_value(ft: Any, tokens: Sequence[str], spelling: str, at: Sequence[str | int]) -> Any:
    """Shape the run *tokens* into the value of *ft*, a type :func:`_takes_a_run` admits.

    The one answer for a flag's accumulated run and for a variable, which is a run of one
    token, or of none when it is empty and no scalar variant would read it. One whole-value
    token standing alone is the whole value (:func:`_lone_whole_value`). Otherwise:

    - a variable-length collection makes every token an element, read as a whole value of
      the element type is (:func:`_read_item`), so the merged dict carries the same types
      whichever channel supplied them, and an appended item reads as this one does;
    - a fixed-length sequence makes every token a position (:func:`_positions_value`), and
      construction refuses a run of the wrong length;
    - a union with a sequence variant stores a single token as a bare scalar when the union
      also has a scalar variant (so ``--input foo`` stays ``'foo'``), marked with
      ``_UnionSeqToken`` so that, if every scalar variant rejects it, ``construct`` can still
      fall back to filling the sequence variant as a one-element list (so ``--input hello``
      for ``bool | list[str]`` becomes ``['hello']``). A single none word the union reads as
      ``None`` is stored bare too, so ``--xs none`` nulls a ``list[int] | None``.
      Otherwise the tokens form a list and tuple/list/set disambiguation is deferred to
      ``construct``, each item read as JSON where a type the sequence variants hold at its
      position reads the shape it opens (:func:`_union_item_type`), as a list's item is.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
        docs-dev/architecture/cli-parsing/token-consumption.md#unions-with-sequence-variants
    """
    parsed = _lone_whole_value(ft, tokens, spelling, at)
    if parsed is not None:
        return parsed
    if _is_varlen_collection(ft):
        et = _elem_type(ft)
        return [_read_item(et, t, spelling, (*at, n)) for n, t in enumerate(tokens)]
    if _fixed_seq_types(ft) is not None:
        return _positions_value(ft, tokens, spelling, at)
    if len(tokens) == 1 and _union_has_scalar_variant(ft):
        return _UnionSeqToken(_StrToken(tokens[0]))
    if len(tokens) == 1 and _selects_none(_union_args(ft), _StrToken(tokens[0])):
        return _StrToken(tokens[0])
    # A lone token could have been a none word, so its item keeps saying so (_LoneRunItem).
    token_type = _LoneRunItem if len(tokens) == 1 else _StrToken
    items: list[Any] = []
    for n, t in enumerate(tokens):
        it = _union_item_type(ft, n)
        items.append(_read_json(t, it, spelling, (*at, n)) if _takes_json(it, t) else token_type(t))
    return items


def _positions_value(ft: Any, tokens: Sequence[str], spelling: str, at: Sequence[str | int]) -> list[Any]:
    """Read each of *tokens* as the position of the fixed-length sequence *ft* it stands at, never as a whole value.

    The tokens a host bound to a fixed-arity flag are its positions, so this asks
    no whole-value question; a run shorter than the arity reads the positions it has.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    positions = zip(_fixed_seq_types(ft) or (), tokens, strict=False)
    return [_read_item(et, t, spelling, (*at, n)) for n, (et, t) in enumerate(positions)]


def _union_seq_value(ft: Any, tokens: list[str], token: str, at: Sequence[str | int]) -> Any:
    """Shape a union-with-sequence-variant flag's accumulated tokens into its value (:func:`_run_value`).

    No tokens builds the empty list when the union has a varlen variant (e.g. ``int |
    list[int]`` → ``[]``); otherwise the flag stands bare where it needs a value, a
    missing-value error spelling every shape it takes.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#unions-with-sequence-variants
    """
    if not tokens and not _union_has_varlen_variant(ft):
        raise ConfargError.missing_value(token, _usage_shapes(ft))
    return _run_value(ft, tokens, token, at)


def _union_item_type(ft: Any, n: int) -> Any:
    """Return the type the sequence variants of the union *ft* hold at the position *n*, or None if none holds one.

    One type where they agree, else their union, so an item is decoded as JSON where any of
    them reads the shape it opens and refused as no JSON only where every one does
    (:func:`_read_json`), whether the union is an optional list or holds a scalar too.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    held: list[Any] = []
    for variant in _union_args_no_none(ft):
        if (tt := _fixed_seq_types(variant)) is not None:
            held.extend(tt[n : n + 1])
        elif _is_varlen_collection(variant):
            held.append(_elem_type(variant))
    if not held:
        return None
    return held[0] if len(held) == 1 else Union[tuple(held)]  # noqa: UP007  # a union built at runtime


def _handle_root_cast(ctx: _ParseCtx, i: int, token: str, *, kind: RootKind, cast_name: str) -> int:
    """Consume the value for a root-level ``--json`` cast. Returns new arg index.

    Where the decoded value goes at a root of *kind* is :func:`~confarg._cast.root_cast_folds`'s
    to answer. An object it folds is collected into ``root_json`` and folded in as a base (so
    per-field CLI flags win) once the whole argv is parsed by :func:`~confarg._cast.fold_root_json`.
    A value that sets the root whole is stored under ``__root__``, written in argv order like
    the bare ``--<cli_prefix>`` flag, so of the two the last typed wins: it ends the run the
    bare flag accumulated, as a field's cast ends its flag's. Invalid JSON raises via
    :func:`resolve_forced_value`.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-mixed-root-is-set-whole-or-by-field
    """
    args = ctx.argv
    i += 1
    _require_value(args, i, token, _json_usage)
    value = resolve_forced_value(cast_name, args[i], flag=token)
    if root_cast_folds(kind, value, token):
        ctx.root_json.append(value)
    else:
        ctx.multi_tokens.pop((), None)  # the root's own run; the locals beside it are no part of its value
        ctx.write([], value)
    return i + 1


def _handle_force_cast(  # noqa: PLR0913, PLR0917  # cast_name is a necessary discriminator, not incidental
    args: Sequence[str],
    i: int,
    token: str,
    ctx: _ParseCtx,
    path: list[str],
    cast_name: str,
) -> int:
    """Consume the value for a ``.<cast>`` flag and store the forced value. Returns new arg index.

    Scalar casts store the file's ``{__cast__, __value__}`` dict; ``.json`` stores the decoded structure and
    raises ``ConfargError`` on invalid JSON (via :func:`resolve_forced_value`). Either replaces
    the value at *path*, so it ends the runs multi-token flags accumulated at or below it.
    """
    _require_value(args, i, token, _json_usage if cast_name == JSON_CAST_NAME else _value_usage)
    _forget_tokens_below(ctx, ctx.place(path))
    ctx.write(path, resolve_forced_value(cast_name, args[i], flag=token, at=path))
    return i + 1


def _handle_unknown_field(
    ctx: _ParseCtx,
    i: int,
    token: str,
    path: list[str],
    *,
    append_mode: bool,
) -> int:
    """Handle a flag whose field path could not be resolved.

    A path below a dict is a key, which takes its value as any value-taking flag does
    (:func:`_require_value`); the new index is returned. No declaration types the
    key, so its append is :func:`_handle_append_token`'s to refuse, as for an ``Any`` value
    one segment up. Otherwise always raises UnknownArgumentError, for the cause
    :func:`_unreached` gives, which the environment refuses the variable of that path for.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    if _is_dict_at_path(ctx.target, path, ctx.naming):
        if append_mode:
            return _handle_append_token(ctx, i + 1, token, Any, path)
        _require_value(ctx.argv, i + 1, token)
        ctx.write(path, _StrToken(ctx.argv[i + 1]))
        return i + 2
    _refuse_unreached_flag(token, path, _unreached(ctx.target, path, ctx.naming))


def _try_parse_json_list(arg: str, spelling: str, at: Sequence[str | int]) -> list[Any] | None:
    """Parse arg as a JSON array and return it, or None if not valid JSON or not a list.

    The array is data (:func:`~confarg._cast.decode_json`); *spelling* names the flag that
    refuses a reserved key in it, and *at* the path it lands at, which it is counted from.
    """
    try:
        parsed = decode_json(arg, spelling, at)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, list) else None


def _lone_whole_value(ft: Any, tokens: Sequence[str], spelling: str, at: Sequence[str | int]) -> Any:
    """Return what *tokens* are as the whole value of *ft* when they are one whole-value token, else None.

    A whole-value token is a ``[``-led one, or one ``${...}`` and nothing around it
    (:func:`~confarg._dictexpr._expressions.is_whole_expression`), which resolves to whatever
    it reads and so may stand for the whole collection; an interpolation resolves to a
    string and an escape to its text, so each stays an item. Either is a whole value only
    when it stands alone: a second token — from the same occurrence or a later one — makes
    every token an ordinary item instead. Standing alone, an expression is kept as text for
    resolution, and an inline array is read as any JSON-led value is (:func:`_read_json`):
    decoded, refused if it is no JSON where *ft* reads nothing but an array, else text for
    the variant that takes it. Elements are returned raw (plain values, not ``_StrToken``),
    which is what exempts them from the stealing rule and makes ``null`` expressible.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
    """
    if len(tokens) != 1:
        return None
    if is_whole_expression(tokens[0]):
        return _StrToken(tokens[0])
    if tokens[0].startswith("["):
        return _read_json(tokens[0], ft, spelling, at)
    return None


def _consume_multi_tokens(ctx: _ParseCtx, i: int, path: list[str]) -> tuple[list[str], int]:
    """Consume this occurrence's tokens and return every occurrence's, plus the new index.

    Values run until the next flag. A repeated multi-token flag is a second spelling of
    one carrying every token, so the occurrences are joined in argv order rather than the
    newest replacing the rest.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    tokens = ctx.multi_tokens.setdefault(ctx.place(path), [])
    run, i = _value_run(ctx.argv, i, ctx.ends_run)
    tokens.extend(run)
    return tokens, i


def _consume_collection_or_scalar(
    ctx: _ParseCtx,
    i: int,
    token: str,
    ft: Any,
    path: list[str],
) -> int:
    """Consume collection (array/tuple/varlen) or scalar value; return new arg index."""
    args = ctx.argv
    # Fixed-length sequence: one whole-value token in place of its positional tokens, a
    # `[`-led token that is no JSON or a `${...}` being one only where it stands alone before
    # the next flag. The multi-token families below decide the same thing on their
    # accumulated tokens.
    tt = _fixed_seq_types(ft)
    run = _value_run(args, i)[0] if tt is not None and not ctx.positions else []
    if run:
        parsed = None
        if len(run) == 1:
            parsed = _lone_whole_value(ft, run, token, path)
        elif run[0].startswith("["):
            parsed = _try_parse_json_list(run[0], token, path)
        if parsed is not None:
            ctx.write(path, parsed)
            return i + 1

    # Variable-length collection → consume until the next flag, extending a prior occurrence
    if _is_varlen_collection(ft):
        tokens, i = _consume_multi_tokens(ctx, i, path)
        ctx.write_run(path, tokens, lambda: _run_value(ft, tokens, token, path))
        return i

    # Fixed-length sequence (tuple[X, Y] or a namedtuple) → consume exact count
    if tt is not None:
        return _consume_fixed_tuple_args(args, i, token, ft, path, ctx)

    # Union with a sequence variant → consume greedily (disambiguation deferred to construct)
    if _union_has_seq_variant(ft):
        tokens, i = _consume_multi_tokens(ctx, i, path)
        ctx.write_run(path, tokens, lambda: _union_seq_value(ft, tokens, token, path))
        return i

    # Default: consume one scalar value
    _require_value(args, i, token, lambda: _usage_shapes(ft))
    ctx.write(path, _try_coerce(ft, _StrToken(args[i]), token))
    return i + 1


def _accepts_object_value(ft: Any) -> bool:
    """Return whether a field of type *ft* takes a whole ``{...}`` JSON token as its value.

    The one test behind every whole-value flag, and behind the env channel's ``{``-led
    value: it decides what the vanilla parser decodes, which bare ``--<field>`` flags the
    CLI adapters register and decode, and which environment variable holds a blob, so the
    four can never disagree. Pass the field type as resolved, without unwrapping
    ``Optional``: the union arm answers for the optional spellings, so ``dict[str, str]``
    and ``dict[str, str] | None`` take the same token, and so do ``Callable[..., T]``
    and ``Callable[..., T] | None``.

    A struct is either spelling of one -- a dataclass or a plain class -- because the
    blob is taken apart into fields, and construction takes both apart the same way.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    return _json_shape_readers(ft, "{")[0]


def _takes_whole_value(ft: Any | None, value: str) -> bool:
    """Return whether the token *value*, typed after a flag whose field is *ft*, is decoded as a whole ``{...}`` value.

    The one answer for the loop that decodes it and for the scan that reads argv ahead of
    it, the adapters' whole-value scan (``_tags._argv_writes``). A
    ``{``-led value at a field :func:`_accepts_object_value` refuses is text, as the loop
    stores it, so it opens nothing. *ft* is None at a path no branch accepts.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    return not _looks_like_flag(value) and value.startswith("{") and ft is not None and _accepts_object_value(ft)


def _takes_callable_shorthand(ft: Any) -> bool:
    """Return whether a bare string at a field of type *ft* is a callable spec shorthand.

    Mirrors the union handling of :func:`_accepts_object_value`: the union arm answers for
    the optional spellings, so ``Callable[..., T] | None`` reads a bare string the same way
    ``Callable[..., T]`` does.
    """

    def is_callable_variant(v: Any) -> bool:
        return _is_callable(_resolve_type(v))

    return is_callable_variant(ft) or (_is_union(ft) and any(is_callable_variant(v) for v in _union_args_no_none(ft)))


def _open_callable_shorthand(
    data: MergeDict,
    path: list[str],
    target: Any,
    named: NamingView | None = None,
) -> None:
    """Open a bare-string callable value into its dict form before *path* descends into it.

    ``--fn pkg.func`` is the shorthand for ``--fn.bind pkg.func``, so a later
    ``--fn.<param>`` must refine the target the shorthand named, not erase it. This is
    the one place that decides it, for every channel: the CLI parse loop and the env parse
    loop both call it before they store, so ``FN=pkg.func`` plus ``FN__SEP=-`` reads
    the same as the two flags.

    A segment that names an opener is not a refinement but a second spelling of the
    target, so it replaces the shorthand rather than joining it, the rule that also
    makes an opener flag beat the whole-value blob it sits next to. A field with no such
    shorthand is left alone: its scalar means nothing, and :func:`~confarg._merge._set_nested`
    replaces it.

    Args:
        data: The dict being built, modified in place.
        path: Path segments of the flag or variable about to be stored.
        target: The type paths resolve against (locals-grafted, where that applies).
        named: What the data the path is typed against names at each node (:func:`_walk_path`).

    Dev Notes:
        docs-dev/architecture/callables.md#cli
    """
    for n in range(1, len(path)):
        if names_an_opener(path[n]):
            continue
        existing = _peek_nested(data, path[:n])
        if not isinstance(existing, str):
            continue
        ft = _resolve_field_type(target, path[:n], named=named)
        if ft is not None and _takes_callable_shorthand(_resolve_type(ft)):
            _set_nested(data, path[:n], promote_bare_spec(existing))


def _restart_restated_node(data: MergeDict, path: list[str], target: Any) -> tuple[Any, ...] | None:
    """Empty the node whose opener or tag the value about to be stored at *path* restates.

    A node that already names what it builds (an opener's target, the class key's class:
    :func:`~confarg._typedload._construct.reads_as_new_value`) and gets a second one starts
    afresh, as it does when a higher layer names one: what it held was written for the first.
    The first opener restates nothing, so the keys written before it stay, in any order; nor
    does an object opener (``class``, ``classfn``) written beside a computation word, which it
    reads as a field, as one dict holding both would. A whole-field delete the node carries
    stays, as it cuts the layers below off either way. The CLI and the environment loop both
    ask it before they store a value. Returns the node it emptied (:func:`~confarg._merge._peek`),
    so the CLI loop drops the tokens it accumulated below it too, else None.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines
    """
    from confarg._typed_merge import merge_root  # noqa: PLC0415  # import cycle: it walks types with this module

    if not path:
        return None
    node, at, place = _peek(data, path[:-1], merge_root(target))
    # A key naming a target ("" stands for whatever is written) restates a node naming one.
    key = path[-1]
    if not isinstance(node, dict) or not at.replaces({key: ""}) or not at.replaces(node):
        return None
    # Among the openers, it restates one that still competes beside it: an object opener
    # takes a computation word as a field, whichever was written first.
    after = _competing_openers({**node, key: ""})
    if names_an_opener(key) and (key not in after or not set(_competing_openers(node)) & set(after)):
        return None
    kept: MergeDict = {ListOp.BASE: DICT_DELETE} if node.get(ListOp.BASE) is DICT_DELETE else {}
    node.clear()
    node.update(kept)
    return place


def _forget_tokens_below(ctx: _ParseCtx, node: tuple[Any, ...]) -> None:
    """Drop the tokens multi-token flags accumulated at or below *node* (:meth:`_ParseCtx.place`), whose value ends.

    A later occurrence then starts afresh, as one in a higher layer would.
    """
    for key in [k for k in ctx.multi_tokens if k[: len(node)] == node]:
        del ctx.multi_tokens[key]


def _argv_named_nodes(  # noqa: C901  # one lexical scan of argv, per spelling of a naming
    argv: Sequence[str],
    cli_prefix: str,
    config_flag: str,
    target: Any,
    below: MergeDict,
) -> frozenset[tuple[str, ...]]:
    """Return the path of every node argv names, deletes or writes a value at, read as written.

    A node is named by an opener or a tag flag (``--f.class X``) and by a whole ``{…}`` or
    ``[…]`` value holding one at any depth, a list item by its index; a whole-field delete and
    a bare value written at the node itself (the callable shorthand among them) replace it.
    A lower layer's naming types nothing at or below any of them
    (:meth:`_ParseCtx.naming`). Lexical, so it marks every node a flag writes a value at,
    more than construction reads as named: a lower layer's naming is then only left unused
    below a node argv writes anyway. A flag outside *cli_prefix* is the host's, or refused
    by the loop: it marks nothing. A value is decoded as the loop decodes it
    (:func:`~confarg._cast.decode_json`); one it would refuse marks its node alone, the
    refusal being the loop's. A trailing cast word writes its node whole only where
    :func:`detect_force_cast` reads it as a cast at *target*, typed by what *below* names:
    a member of the class a lower layer names there is a key below the node.
    *argv* is split as the loop splits it (:func:`_normalize_eq_args`), whether or not its
    caller split it already.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    argv = _normalize_eq_args(argv)
    words = OPENERS
    found: set[tuple[str, ...]] = set()

    def named_below(prefix: tuple[str, ...]) -> Any:
        node = node_at(below, prefix)
        return node if names_something(node) else None

    def nested(prefix: tuple[str, ...], value: Any) -> None:
        if isinstance(value, list):
            for index, item in enumerate(value):
                nested((*prefix, str(index)), item)
            return
        if not isinstance(value, dict):
            return
        if names_something(value):
            found.add(prefix)
        for k, v in value.items():
            if isinstance(k, str):
                nested((*prefix, k), v)

    i = 0
    while i < len(argv):
        token = argv[i]
        i += 1
        if not _looks_like_flag(token) or not _in_cli_prefix(token[2:], cli_prefix):
            continue
        key = _strip_cli_prefix(token[2:], cli_prefix, token)
        if _addresses_key(key, config_flag):
            continue
        path, append_mode, delete_mode = _parse_flag_mode(key)
        value = argv[i] if i < len(argv) and not _looks_like_flag(argv[i]) else None
        if delete_mode or append_mode:
            if delete_mode:
                found.add(tuple(path))
            continue
        if path and path[-1] in words:
            found.add(tuple(path[:-1]))
            continue
        if value is None:
            continue
        cast = detect_force_cast(path, target, named_below)[1] if path and path[-1] in FORCE_CAST_NAMES else None
        written = tuple(path[:-1] if cast else path)
        if value.startswith(("{", "[")) or cast == JSON_CAST_NAME:
            try:
                nested(written, decode_json(value, token, written))
            except (json.JSONDecodeError, ConfargError):
                found.add(written)
        else:
            found.add(written)
    return frozenset(found)


def _consume_typed_arg(
    ctx: _ParseCtx,
    i: int,
    token: str,
    ft: Any,
    path: list[str],
) -> int:
    """Consume the value(s) for a resolved, non-append field type and return the new arg index.

    A whole-value flag needs its value: the bare ``--<struct>`` form falls through to the
    missing-value error every other value-taking flag raises. Its value replaces the node,
    so it ends the runs multi-token flags accumulated below it.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption
    """
    args = ctx.argv
    # JSON object → dataclass / dict / callable / union-with-dc; a namedtuple's not where the
    # host bound its positions.
    if i < len(args) and not ctx.positions and _takes_whole_value(ft, args[i]):
        _forget_tokens_below(ctx, ctx.place(path))
        ctx.write(path, _read_json(args[i], ft, token, path))
        return i + 1

    return _consume_collection_or_scalar(ctx, i, token, ft, path)


def _config_pairs_in(  # noqa: PLR0913  # a host's binds or, beside one that bound none, its run end
    argv: Sequence[str],
    target: Any,
    cli_prefix: str,
    config_flag: str,
    *,
    host_binds: HostBinds | None = None,
    ends_run: Callable[[str], bool] | None = None,
) -> list[tuple[str, str]]:
    """Return the (subpath, mount value) pairs argv's ``--config`` flags name, in argv order, before any value is typed.

    Also cyclopts' pre-parse refusal: cyclopts asserts on a ``nargs="*"`` flag with zero tokens
    before confarg's loop reads argv, so a bare ``--config[.subpath]`` is refused here first.

    The files they mount are part of the config level, which types the flags below a node it
    names, so the pipeline loads them before vanilla's loop runs; the loop reads the same
    pairs as it meets them. A flag outside *cli_prefix* is no confarg flag, and a token that
    is no flag is a value or the host's: neither mounts anything. Each subpath is checked
    against *target*, raising what the loop raises. On an adapter, *host_binds* says which
    of the tokens after the flag the host bound to it, as it says to the loop (:func:`_parse_cli`);
    beside a host that bound none, *ends_run* ends the run of paths, as it ends the loop's.

    Raises:
        ConfargError: A ``--config[.subpath]`` with no path after it, or a subpath that
            names no node of *target*.
    """
    args = _normalize_eq_args(argv)
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(args):
        token = args[i]
        if not _looks_like_flag(token) or not _in_cli_prefix(token[2:], cli_prefix):
            i += 1
            continue
        key = _strip_cli_prefix(token[2:], cli_prefix, token)
        if not _addresses_key(key, config_flag):
            i += 1
            continue
        _check_mount_subpath(target, _config_subpath(key, config_flag), token)
        end = host_binds(args, i + 1, key, list[str]).end if host_binds is not None else len(args)
        i, found = _consume_config_paths(args[:end], i, key, config_flag, ends_run)
        pairs.extend(found)
    return pairs


def _skip_flag_values(argv: Sequence[str], i: int) -> int:
    """Advance past a flag token at *i* and its value run (:func:`_value_run`)."""
    return _value_run(argv, i + 1)[1]


def _hand_back_flag(argv: Sequence[str], i: int, handed_back: list[int] | None) -> int:
    """Skip the host's flag at *i* and its value run, their indices recorded in *handed_back*; return the next index."""
    end = _skip_flag_values(argv, i)
    if handed_back is not None:
        handed_back.extend(range(i, end))
    return end


def _suffixes_the_prefix(token: str, cli_prefix: str) -> bool:
    """Return whether *token* is the bare prefix with a merge suffix, ``--<prefix>+`` or ``--<prefix>-``.

    It lies outside the namespace (:func:`_in_cli_prefix`), but names the root: the loop
    refuses it as vanilla does (:func:`_merge_suffix_on_root`), on a command line it shares
    with a host too, rather than leaving the host a token it can only call unknown.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#the-bare-prefix-names-the-root
    """
    raw = token[2:]
    return bool(cli_prefix) and raw.startswith(cli_prefix) and _merge_suffix_on_root(raw[len(cli_prefix) :]) is not None


#: The end-of-options separator: what follows it is the host application's positionals,
#: never a confarg flag.
SEPARATOR = "--"


def before_separator(argv: Sequence[str]) -> list[str]:
    """Return the tokens of *argv* before its first bare ``--``, the part confarg reads beside a host.

    argparse, click, typer and cyclopts give what follows a bare ``--`` to the application's
    positionals, so every reader of argv on an adapter -- registration's scans, the ``--config``
    scan, vanilla's loop and the check of the parse result -- stops there, and so does
    :func:`confarg.load_known`, which hands the ``--`` and what follows back. A ``--`` that is
    the value half of ``--key=--`` is one token, never the separator. A host that took the
    ``--`` as an option's value (click's ``--host --``) is not followed: confarg reads the
    option with no value, and refuses a confarg flag so spelled. All of *argv* is returned
    when it holds no bare ``--``.

    Dev Notes:
        docs-dev/architecture/design-decisions/front-ends-converge-in-three-layers.md#meaning
    """
    argv = list(argv)
    return argv[: argv.index(SEPARATOR)] if SEPARATOR in argv else argv


def tokens_as_typed(argv: Sequence[str], indices: Iterable[int]) -> list[str]:
    """Return the tokens of *argv*, as typed, that the split argv's *indices* fall in, in argv order.

    The loop reads *argv* split (:func:`_normalize_eq_args`), a ``--key=value`` as two tokens;
    a token is returned whole, as typed, when any of its halves is at one of *indices*.
    """
    origin = [k for k, token in enumerate(argv) for _ in _normalize_eq_args([token])]
    return [argv[k] for k in sorted({origin[j] for j in indices})]


def _parse_cli(  # noqa: C901, PLR0912, PLR0913, PLR0915  # single argv parse loop, vanilla's and the adapters'
    argv: Sequence[str],
    target: Any,
    cli_prefix: str,
    config_flag: str,
    *,
    host_parsed: bool = False,
    host_binds: HostBinds | None = None,
    ends_run: Callable[[str], bool] | None = None,
    below: MergeDict | None = None,
    observe: Callable[[list[str], Any], None] | None = None,
    handed_back: list[int] | None = None,
) -> MergeDict:
    """Parse CLI arguments into a nested dict.

    Args:
        argv: The CLI argument sequence to parse.
        target: The target type, used for type-aware parsing decisions.
        cli_prefix: Required prefix for CLI flags (empty string for no prefix).
        config_flag: The flag name used to specify config files.
        host_parsed: The argv holds a host framework's parameters beside confarg's flags:
            one the host already parsed for an adapter, or one :func:`confarg.load_known`
            reads ahead of the application's own parser. A token the host owns -- a
            positional or subcommand token no flag consumes, a flag outside *cli_prefix*,
            or, with no prefix, a flag whose first segment names no member of *target* --
            is skipped with its values instead of refused. The value half of a confarg
            flag's ``--key=value`` is that flag's, never the host's, so one the flag
            does not take is refused as in vanilla, and so is a merge suffix on the bare
            prefix (``--<prefix>+``), which names the root. Everything in confarg's
            namespace is parsed exactly as vanilla parses it, so the adapters' CLI
            channel is this loop's own output.
        host_binds: Asked, for each confarg flag, what the host bound to it: the flag's
            name as typed, its ``+``, ``-`` or cast suffix and no *cli_prefix* (the name
            registration records), and the type the loop consumes for. The flag is read
            from those tokens alone, so one the host gave to its own parameter is never
            read as the flag's value, one the host bound to the flag and the
            loop leaves is the stray vanilla refuses, and an exact count of several tokens
            is a fixed-arity flag's positions. ``None`` for vanilla, whose own
            loop refuses every stray at the top.
        ends_run: Ends a run beyond a flag's shape, where no host bound the flags: a list's
            items and a ``--config`` flag's paths stop at a token it ends. A fixed arity's
            positions and a one-value flag's value are read whatever they look like.
            :func:`confarg.load_known` gives :func:`looks_like_short_option`, the
            application's ``-v``; ``None`` for vanilla, which has no short option.
        below: What the layers below argv hold, merged: a node argv names nowhere is
            typed by the class they name there (:meth:`_ParseCtx.naming`).
        observe: Told the path and the type of every value flag as the loop types it,
            in argv order: how registration learns what vanilla's loop consumes.
        handed_back: With *host_parsed*, given the index in the split argv
            (:func:`_normalize_eq_args`) of every token the loop skips as the host's, in
            argv order: what :func:`confarg.load_known` hands back.

    Returns:
        The parsed argument data. The ``--config`` flags are consumed and checked, never
        collected: their pairs are :func:`_config_pairs_in`'s, read before the loop, as the
        config level they mount types the flags below a node it names.

    Raises:
        UnknownArgumentError: If an unrecognized argument is encountered.
        ConfargError: If a flag's value is missing or refused, or a config flag is missing its
            path or conflicts with a field name.
    """
    _check_config_flag_conflict(target, config_flag, cli_prefix)
    argv = _normalize_eq_args(argv)
    from confarg._tags import import_tagged_classes  # noqa: PLC0415  # import cycle: its scans walk argv with this module

    # Before any path resolves: a subclass named by the tag is invisible to
    # _struct_member_type until its module has run.
    import_tagged_classes(argv, target, config_flag=config_flag, below=below, cli_prefix=cli_prefix)

    # Paths resolve against the locals-grafted target; root classification keeps `target`.
    walk_target = _walk_target(target, _locals_keys(target))
    from confarg._typed_merge import merge_root  # noqa: PLC0415  # import cycle: it walks types with this module

    ctx = _ParseCtx(
        argv=argv,
        target=walk_target,
        at=merge_root(walk_target),
        root_at=merge_root(target),
        below=below or {},
        argv_named=_argv_named_nodes(argv, cli_prefix, config_flag, walk_target, below or {}),
        ends_run=ends_run,
    )
    root_json = ctx.root_json  # objects from root `--json`, folded in below fields
    target_r = _resolve_type(target)
    kind = _root_kind(target_r)
    i = 0

    def fence(start: int, name: str, tp: Any) -> HostBound | None:
        """Show the handlers only the tokens from *start* the host bound to the flag *name*."""
        if host_binds is None:
            return None
        bound = host_binds(argv, start, name, tp)
        ctx.argv, ctx.positions = argv[: bound.end], bound.positions
        return bound

    def unfence(at: int, bound: HostBound | None) -> None:
        """Show the handlers all of argv again, refusing a value the host bound to the flag and the flag left."""
        ctx.argv, ctx.positions = argv, False
        if bound is not None and at < bound.end and not _looks_like_flag(argv[at]):
            # No positional of the host's: the stray vanilla refuses.
            raise UnknownArgumentError.unexpected_positional(argv[at])

    while i < len(argv):
        token = argv[i]
        if not _looks_like_flag(token):
            # The value half of a `--key=value` is that flag's by construction, never the host's:
            # left over, it is the stray vanilla refuses.
            if host_parsed and not (isinstance(token, _EqValue) and i and _looks_like_flag(argv[i - 1])):
                if handed_back is not None:
                    handed_back.append(i)
                i += 1  # a positional or subcommand token of the host's own
                continue
            raise UnknownArgumentError.unexpected_positional(token)

        if host_parsed and not _in_cli_prefix(token[2:], cli_prefix) and not _suffixes_the_prefix(token, cli_prefix):
            # A flag the host registered outside the namespace.
            i = _hand_back_flag(argv, i, handed_back)
            continue
        key = _strip_cli_prefix(token[2:], cli_prefix, token)
        if (suffix := _merge_suffix_on_root(key)) is not None:
            reason = _merge_suffix_on_the_root(
                suffix,
                deletes=suffix == DELETE_SUFFIX,
                kind=kind,
                field=f"--{cli_prefix}.<field>",
                whole=f"--{cli_prefix}.{JSON_CAST_NAME} {_defaults.JSON_PLACEHOLDER}",
            )
            msg = f"Unknown argument: {token!r}. {_capitalized(reason)}."
            raise UnknownArgumentError(msg)

        if _addresses_key(key, config_flag):
            _check_mount_subpath(target, _config_subpath(key, config_flag), token)
            bound = fence(i + 1, key, list[str])
            # Consumed and checked only: the pairs are _config_pairs_in's, the config level loaded before this loop.
            i, _ = _consume_config_paths(ctx.argv, i, key, config_flag, ends_run)
            unfence(i, bound)
            continue

        path, append_mode, delete_mode = _parse_flag_mode(key)
        refuse_long_path(path, token, slack=1)  # before the walk types it; its last segment may be a cast

        force_cast: str | None = None
        if not append_mode and not delete_mode:
            path, force_cast = detect_force_cast(path, walk_target, ctx.naming)
        refuse_long_path(path, token)

        if host_parsed and not cli_prefix and path and _path_unknown(walk_target, path[:1]):
            i = _hand_back_flag(argv, i, handed_back)  # a flag the host registered beside the confarg ones
            continue

        if (reserved := _reserved_segment(path)) is not None:
            raise ConfargError.reserved_key(token, reserved)
        if (class_key := _class_key_at(walk_target, path, ctx.naming)) is not None:
            _refuse_a_class_key(token, key, path, class_key)

        # A bare callable shorthand already stored at a prefix of this path is a spec, not
        # a stale scalar: open it so this flag refines it
        # (docs-dev/architecture/cli-parsing/token-consumption.md#token-consumption).
        _open_callable_shorthand(ctx.data, path, walk_target, ctx.naming)

        if delete_mode:
            _handle_delete_token(ctx, token, path)
            i += 1
            continue

        # A second opener or tag at a node names a new target, which the first one's keys
        # are not written for.
        if (emptied := _restart_restated_node(ctx.data, path, walk_target)) is not None:
            _forget_tokens_below(ctx, emptied)

        if force_cast is not None and not path:  # root-level `--json`: inject the whole config
            bound = fence(i + 1, key, str)
            i = _handle_root_cast(ctx, i, token, kind=kind, cast_name=force_cast)
            unfence(i, bound)
            continue

        if not kind.sets_whole and not path:
            # The bare --<prefix> flag sets a root whole; a struct root is set field by field.
            reason = _bare_value_on_a_struct_root(f"--{cli_prefix} flag", f"--{cli_prefix}.<field>")
            msg = f"Unknown argument: {token!r}. {_capitalized(reason)}."
            raise UnknownArgumentError(msg)

        if path:
            ft = _resolve_field_type(walk_target, path, named=ctx.naming)
            if ft is None:
                # A dict's key, whose append takes a run and whose value one token.
                bound = fence(i + 1, key, list[str] if append_mode else str)
                i = _handle_unknown_field(ctx, i, token, path, append_mode=append_mode)
                unfence(i, bound)
                continue
            ft = _resolve_type(ft)
        else:
            # A root set whole takes what a field flag of its type takes.
            ft = target_r
        i += 1

        bound = fence(i, key, str if force_cast else ft)  # a cast takes one token
        if force_cast:
            i = _handle_force_cast(ctx.argv, i, token, ctx, path, force_cast)
        elif append_mode:
            i = _handle_append_token(ctx, i, token, ft, path)
        else:
            # A value flag only: a delete, an append and a cast are registered by the argv scans,
            # whose shape no naming changes; a family a naming does change is observed here too.
            if observe is not None and path:
                observe(path, ft)
            i = _consume_typed_arg(ctx, i, token, ft, path)
        unfence(i, bound)

    if ctx.refused_runs:  # a lone token no later occurrence made an item
        raise next(iter(ctx.refused_runs.values()))
    return fold_root_json(ctx.data, root_json, merge_root(target))
