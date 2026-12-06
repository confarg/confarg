# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Find the classes a configuration names by its class key, and import them.

The scans are framework-neutral: they read argv and the config files argv points at, never a
parse result, so vanilla, every adapter and shell completion share one answer.

Dev Notes:
    docs-dev/architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

from confarg import _defaults
from confarg._files import Reads, _load_file
from confarg._import import _import_dotted, ignoring_failures
from confarg._merge import MergeDict, _deep_merge, _set_nested
from confarg._types import _is_struct, _resolve_type
from confarg.dictexpr import contains_expression
from confarg.exceptions import ConfargError
from confarg.typedload._construct import tag_selects_a_class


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


def _tag_named_struct(class_tag: Any) -> Any:
    """Return the struct type a class tag names, or ``None`` when it names none (:func:`class_named`)."""
    cls = class_named(class_tag)
    return cls if cls is not None and _is_struct(_resolve_type(cls)) else None


def _partial_config_from_argv(argv: Sequence[str], config_flag: str) -> MergeDict:
    """Return the merged contents of the root ``--<config_flag>`` files named in argv.

    Only the root flag, not its ``--<config_flag>.<subpath>`` variants, each flag's paths the
    run vanilla's loop reads (:func:`~confarg._parse_cli._value_run`).  Missing files and
    parse failures are ignored: callers run before the pipeline has had its say, and the real
    error belongs to the pipeline. The scan reads with a :class:`~confarg._files.Reads` of its own, as the
    pipeline reads the files again.

    The fallback of registration and completion called with nothing below argv: a merge, and
    an adapter's ``populate_*``, read the layers below argv through the pipeline instead
    (:func:`~confarg._pipeline.below_argv`).
    """
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _looks_like_flag, _normalize_eq_args, _value_run  # noqa: PLC0415  # import cycle

    reads = Reads()
    merged: MergeDict = {}
    flag = f"--{config_flag}"
    args = _normalize_eq_args(argv)
    i = 0
    while i < len(args):
        # Both tests: the value half of `--name=--config` is an _EqValue, which equals "--config" as a
        # str does, and only _looks_like_flag tells it is no flag.
        if not (_looks_like_flag(args[i]) and args[i] == flag):
            i += 1
            continue
        paths, i = _value_run(args, i + 1)
        for path in paths:
            with ignoring_failures():
                merged = _deep_merge(merged, _load_file(path, reads=reads))
    return merged


def _tag_prefix(flag: str) -> str | None:
    """Return the field path a tag flag addresses, or None if it is not a tag flag.

    ``"db.class"`` -> ``"db"``; the bare ``"class"`` -> ``""``, the root target.
    """
    if flag == _defaults.CLASS_KEY:
        return ""
    suffix = f".{_defaults.CLASS_KEY}"
    return flag[: -len(suffix)] if flag.endswith(suffix) else None


def argv_key_values(argv: Sequence[str]) -> Iterator[tuple[str, str]]:
    """Yield ``(key, value)`` for each ``--<key> <value>`` and ``--<key>=<value>`` of argv, *key* undashed.

    The one lexical split of argv's flags the scans ahead of vanilla's loop share, over argv
    as the loop reads it: ``--key=value`` split as :func:`~confarg._parse_cli._normalize_eq_args`
    splits it, and a token a flag where :func:`~confarg._parse_cli._looks_like_flag` calls it
    one. A flag with no value after it (the last word of a partial command line, or one
    another flag follows) yields nothing; a flag's run yields its first value.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _looks_like_flag, _normalize_eq_args  # noqa: PLC0415  # import cycle

    args = _normalize_eq_args(argv)
    for flag, value in itertools.pairwise(args):
        if _looks_like_flag(flag) and not _looks_like_flag(value):
            # A plain str: an _EqValue's mark is the split's, and must not reach a scan's data.
            yield flag[2:], str(value)


class _ArgvNaming:
    """What argv names at each node, written as the scan reads argv, read as vanilla's loop reads it.

    A :data:`~confarg._parse_cli.NamingView`: the scan writes each value it reads where the
    loop would, through the loop's own writers -- a shorthand opened, a restated node
    restarted, the merge's identity of each key -- and the naming is read by
    :func:`~confarg._naming.argv_naming`, argv's own first, else what lies *below* it.
    """

    __slots__ = ("_argv_named", "_at", "_below", "_target", "doc")

    def __init__(self, argv: Sequence[str], target: Any, below: MergeDict, config_flag: str) -> None:
        # Imported here: _parse_cli imports this module.
        from confarg._parse_cli import _argv_named_nodes  # noqa: PLC0415  # import cycle
        from confarg._typed_merge import merge_root  # noqa: PLC0415  # import cycle: it reaches _parse_cli

        self._target, self._below = target, below
        #: What argv wrote so far, nested as the loop nests it.
        self.doc: MergeDict = {}
        self._at = merge_root(target)
        self._argv_named = _argv_named_nodes(argv, "", config_flag, target, below)

    def __call__(self, prefix: tuple[str, ...]) -> Any:
        """Return what the node at *prefix* names, None where it names nothing."""
        from confarg._naming import argv_naming  # noqa: PLC0415  # import cycle: _naming imports this module

        return argv_naming(prefix, (self.doc,), self._below, self._argv_named)

    def write(self, parts: list[str], value: Any) -> None:
        """Write *value* at *parts*, as the loop stores a flag's value."""
        # Imported here: _parse_cli imports this module.
        from confarg._parse_cli import _open_callable_shorthand, _restart_restated_node  # noqa: PLC0415  # cycle

        _open_callable_shorthand(self.doc, parts, self._target, self)
        _restart_restated_node(self.doc, parts, self._target)
        _set_nested(self.doc, parts, value, self._at)


def argv_positions(
    argv: Sequence[str],
    target: Any,
    *,
    below: MergeDict,
    config_flag: str,
) -> Iterator[tuple[tuple[str, ...], tuple[Any, ...], Any]]:
    """Yield ``(path, types, value)`` for each value argv writes, flag by flag, as :func:`config_positions` does.

    Each flag's value is read as :func:`_argv_writes` reads it, then every position inside it
    follows it, so a whole value restating a node argv named before is read apart from the
    first: each class argv names there is yielded.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#what-a-tag-names
    """
    naming = _ArgvNaming(argv, target, below, config_flag)
    for parts, states, value in _argv_writes(argv, target, naming):
        yield from _positions(value, states, parts, naming)


def argv_document_positions(
    argv: Sequence[str],
    target: Any,
    *,
    below: MergeDict,
    config_flag: str,
) -> Iterator[tuple[tuple[str, ...], tuple[Any, ...], Any]]:
    """Yield the positions of the document argv writes, once every flag is written, as :func:`config_positions` does.

    The values :func:`_argv_writes` reads, nested as the loop nests them, so a spec its flags
    spell key by key (``--fn.bind.class X``) is read whole at its node, as a file holding it.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _walk_start  # noqa: PLC0415  # import cycle: _parse_cli imports this module

    naming = _ArgvNaming(argv, target, below, config_flag)
    for _ in _argv_writes(argv, target, naming):
        pass
    yield from _positions(naming.doc, [_walk_start(target)], [], naming)


def _argv_writes(argv: Sequence[str], target: Any, naming: _ArgvNaming) -> Iterator[tuple[list[str], list[Any], Any]]:
    """Yield ``(path, states, value)`` for each value argv writes, after writing it into *naming*.

    Each flag's value is typed by the walk vanilla's loop types it by: what argv named before
    it, else what lies below argv (:class:`_ArgvNaming`); *states* are the ways that walk ends
    on. A ``{``-led value is decoded where that walk finds a field that reads it whole
    (:func:`~confarg._parse_cli._takes_whole_value`), as the loop decodes it
    (:func:`~confarg._cast.decode_json`); elsewhere it is text, and skipped. A value the decoder
    refuses, or that decodes to no mapping, is skipped too: the parse raises the error. Any
    other value is read as its text. A flag no way of the walk reaches is skipped, as the loop
    refuses it.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._cast import decode_json  # noqa: PLC0415  # import cycle: _cast's imports reach this module
    from confarg._parse_cli import _common_type, _takes_whole_value, _walk_path  # noqa: PLC0415  # import cycle

    for key, val in argv_key_values(argv):
        parts = key.split(".")
        walk = _walk_path(target, parts, named=naming)
        ft = _common_type(walk.ends())
        if ft is None:
            continue
        value: Any = val
        if val.startswith("{"):
            if not _takes_whole_value(ft, val):
                continue
            try:
                value = decode_json(val, f"--{key}", parts)
            except (ValueError, ConfargError):
                continue
            if not isinstance(value, dict):
                continue
        naming.write(parts, value)
        yield parts, walk.end_states(), value


def _tags_from_argv(argv: Sequence[str]) -> dict[str, list[str]]:
    """Scan argv for ``--<path>.class VALUE`` and the bare root ``--class VALUE``.

    Returns ``{field_path: [class_path_string, ...]}``, the root keyed by ``""``, each value
    argv writes at a path: argv restating a tag types the flags between by each.
    """
    tags: dict[str, list[str]] = {}
    for key, val in argv_key_values(argv):
        prefix = _tag_prefix(key)
        if prefix is not None:
            tags.setdefault(prefix, []).append(val)
    return tags


def config_positions(data: MergeDict, target: Any) -> Iterator[tuple[tuple[str, ...], tuple[Any, ...], Any]]:
    """Yield ``(path, types, value)`` for each position of *data* the type walk reaches, *target* at its root.

    *path* is the position's segments, never spelled: a dict key may hold a dot, which a
    dotted path would read as two segments, so each consumer spells it as its channel can.

    The walk vanilla's loop types a flag by (:func:`~confarg._parse_cli._step_states`), each
    node typing its keys by what *data* names there: the root comes first, then each key of a
    mapping and each item of a list the walk accepts, each followed by the positions below it
    (pre-order). A node's members come in the order the class it is walked as declares them,
    the keys it declares none for after them, an item or an entry in the data's order, so the
    argument flags a configuration buys are listed in a stable order, whatever order it wrote
    them in. A node a tag or an opener names is walked as the class
    or the variant it names, so a key is reached below a named variant or subclass, in a list
    item, in a dict entry, and at a union root, wherever construction reads one. A position is
    yielded once, with the type each way of the walk reaches it as, each once, in variant
    order. A spec's keys are its opener's, which reads them (``bind``, ``args``, a typed
    ``call:``'s), so nothing below a spec is a position.

    The data says where to look: a key it does not hold is entered nowhere, so a type that
    holds itself is walked as deep as the data goes.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#what-a-tag-names
    """
    # Imported here: _parse_cli imports this module.
    from confarg._naming import names_something, node_at  # noqa: PLC0415  # import cycle: _naming imports this module
    from confarg._parse_cli import _walk_start  # noqa: PLC0415  # import cycle: _parse_cli imports this module

    def named(prefix: tuple[str, ...]) -> Any:
        node = node_at(data, prefix)
        return node if names_something(node) else None

    yield from _positions(data, [_walk_start(target)], [], named)


def _positions(
    value: Any,
    states: Sequence[Any],
    parts: list[str],
    named: Any,
) -> Iterator[tuple[tuple[str, ...], tuple[Any, ...], Any]]:
    """Yield the positions of *value*, reached at *parts* in *states*, typed by *named* (:func:`config_positions`)."""
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _names_at, _step_states  # noqa: PLC0415  # import cycle

    typed = [state for state in states if not (state.str_subtree or state.in_spec)]
    if not typed:
        return
    types: list[Any] = []
    for state in typed:
        if state.reached not in types:
            types.append(state.reached)
    yield tuple(parts), tuple(types), value
    if isinstance(value, dict):
        children = [(key, child) for key, child in value.items() if isinstance(key, str)]
    elif isinstance(value, list):
        children = [(str(index), child) for index, child in enumerate(value)]
    else:
        return
    naming = named(tuple(parts))
    # A node's members in the order the class it is walked as declares them, as --help lists
    # its static flags, whatever order the configuration wrote them in; other keys after.
    declared = {name: index for index, name in enumerate(_names_at(types, naming))}
    children.sort(key=lambda item: declared.get(item[0], len(declared)))
    for key, child in children:
        below = _step_states(typed, key, len(parts), naming)
        if below:
            yield from _positions(child, below, [*parts, key], named)


def _tags_from_config(merged: MergeDict, target: Any) -> dict[str, list[str]]:
    """Return ``{field_path: [class_path]}`` for the class keys *merged* holds where *target* reads them as one.

    At each position :func:`config_positions` walks, where the key selects a class, as
    construction reads it there (:func:`tag_selects_a_class`), on any way the walk reaches it:
    a struct's, the root's included, a Callable's or an ``Any``'s spec, a registered leaf's, or
    a union's holding one. Elsewhere it is a dict's or a sequence's data, or a tag refused
    unimported.
    """
    return _tags_at(config_positions(merged, target))


def _tags_at(positions: Iterable[tuple[tuple[str, ...], tuple[Any, ...], Any]]) -> dict[str, list[str]]:
    """Return ``{field_path: [class_path, ...]}`` for the class keys held at *positions* that select a class there.

    A position below a dict key holding a dot is kept: its class is imported, and the
    registration walk reaches no flag at the path it spells.
    """
    tags: dict[str, list[str]] = {}
    for path, types, value in positions:
        if (
            isinstance(value, dict)
            and isinstance(tag := value.get(_defaults.CLASS_KEY), str)
            and any(tag_selects_a_class(tp) for tp in types)
        ):
            tags.setdefault(".".join(path), []).append(tag)
    return tags


def collect_tags(
    argv: Sequence[str],
    target: Any,
    *,
    config_flag: str,
    below: MergeDict | None = None,
    cli_prefix: str = "",
) -> dict[str, list[str]]:
    """Return ``{field_path: [class_path, ...]}`` for every class key argv names, directly or in a file.

    argv wins over a config file for the same field path, as everywhere else, and lists every
    class it names there, by a ``--<path>.class`` or inside a whole value: any may type a flag. *below*, what
    the layers below argv hold, stands for its ``--config`` files when given: it holds them.
    argv's flags are read below *cli_prefix*, which is stripped first; a flag outside it is
    the host's, and names nothing.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _strip_argv_prefix  # noqa: PLC0415  # import cycle: _parse_cli imports this module

    argv = _strip_argv_prefix(argv, cli_prefix)
    if below is None:
        below = _partial_config_from_argv(argv, config_flag) if config_flag else {}
    config_tags = _tags_from_config(below, target)
    argv_tags = {
        field_path: class_paths
        for field_path, class_paths in _tags_from_argv(argv).items()
        if _argv_tag_may_select_a_class(target, field_path)
    }
    # Each whole value argv writes is read at the positions a file's class keys are read, typed
    # as the loop types it: a value restating a tag argv's ``--<path>.class`` gave names a class
    # as that flag does.
    for field_path, class_paths in _tags_at(argv_positions(argv, target, below=below, config_flag=config_flag)).items():
        argv_tags.setdefault(field_path, []).extend(class_paths)
    return {**config_tags, **argv_tags}


def _argv_tag_may_select_a_class(target: Any, field_path: str) -> bool:
    """Return True unless every way the type walk reaches *field_path* holds its class flag as no class's tag.

    The argv scan is lexical, so it cannot tell a class key from a dict's entry or a leaf's
    refused tag spelled like it; the type walk can, and asks :func:`tag_selects_a_class` of
    each way, as construction asks it of the node it builds. Each way is asked apart, never
    their common type: a union whose variants type the path apart builds the one the data
    picks, so a tag any of them reads as a class may select one. A way below an untyped spec,
    and a path no way reaches, which a subclass nobody imported yet may declare, keep the tag.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._parse_cli import _walk_path  # noqa: PLC0415  # import cycle: _parse_cli imports this module

    parts = field_path.split(".") if field_path else []
    states = _walk_path(target, parts).end_states()
    return not states or any(state.str_subtree or tag_selects_a_class(state.reached) for state in states)


def import_tagged_classes(
    argv: Sequence[str],
    target: Any,
    *,
    config_flag: str,
    below: MergeDict | None = None,
    cli_prefix: str = "",
) -> dict[str, list[str]]:
    """Import every class the configuration names by its class key, ignoring failures, and return the tags.

    Call before anything reads ``__subclasses__()``: a subclass is invisible to the type walk
    and to CLI path resolution until its module has run, and the tag is the only thing that
    says which module that is.  A bad class path is *not* reported here — the authoritative
    import happens later in ``construct``, which raises
    :class:`~confarg.exceptions.SymbolImportError` naming it. The tags are returned as
    :func:`collect_tags` answers them, for registration to find a class no subclass scan finds.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration
    """
    tags = collect_tags(argv, target, config_flag=config_flag, below=below, cli_prefix=cli_prefix)
    for class_path in (path for paths in tags.values() for path in paths):
        # Importing an arbitrary module runs its top level, which can raise anything at all.
        with ignoring_failures():
            _import_dotted(class_path)
    return tags
