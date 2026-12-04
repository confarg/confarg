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

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

from confarg import _defaults
from confarg._files import Reads, _load_file
from confarg._import import _import_dotted, ignoring_failures
from confarg._merge import MergeDict, _deep_merge, _set_nested
from confarg._types import (
    _is_struct,
    _resolve_type,
    _struct_fields,
    _unwrap_optional,
)
from confarg.dictexpr import contains_expression
from confarg.exceptions import ConfargError
from confarg.typedload._construct import _is_typed_call, tag_selects_a_class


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

    Only the root flag, not its ``--<config_flag>.<subpath>`` variants.  Missing files and
    parse failures are ignored: callers run before the pipeline has had its say, and the real
    error belongs to the pipeline. The scan reads with a :class:`~confarg._files.Reads` of its own, as the
    pipeline reads the files again.
    """
    reads = Reads()
    merged: MergeDict = {}
    flag_prefix = f"--{config_flag}"
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == flag_prefix:
            # Space-separated form: --config file1 file2 ...
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                with ignoring_failures():
                    merged = _deep_merge(merged, _load_file(argv[i], reads=reads))
                i += 1
        elif tok.startswith(f"{flag_prefix}="):
            # Equals form: --config=file
            path_str = tok.removeprefix(f"{flag_prefix}=")
            if path_str:
                with ignoring_failures():
                    merged = _deep_merge(merged, _load_file(path_str, reads=reads))
            i += 1
        else:
            i += 1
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

    The one lexical split of argv's flags the scans ahead of vanilla's loop share. A flag
    with no value after it (the last word of a partial command line, or one another flag
    follows) yields nothing.
    """
    i = 0
    while i < len(argv):
        tok = argv[i]
        if not tok.startswith("--"):
            i += 1
            continue
        if "=" in tok:
            key, _, val = tok[2:].partition("=")
            i += 1
        elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            key, val = tok[2:], argv[i + 1]
            i += 2
        else:
            i += 1
            continue
        yield key, val


def argv_values(argv: Sequence[str], target: Any) -> Iterator[tuple[list[str], MergeDict | str]]:
    """Yield ``(path, value)`` for each value argv writes at a dotted path, as a config file would hold it.

    A ``{``-led value is decoded where the walk of *target*'s declared types finds a field
    that reads it whole (:func:`~confarg._parse_cli._takes_whole_value`), as vanilla's loop
    decodes it (:func:`~confarg._cast.decode_json`); elsewhere it is text, and skipped. A
    value the decoder refuses, or that decodes to no mapping, is skipped too: the parse
    raises the error. Any other value is yielded as its text.
    """
    # Imported here: _parse_cli imports this module.
    from confarg._cast import decode_json  # noqa: PLC0415  # import cycle: _cast's imports reach this module
    from confarg._parse_cli import _resolve_field_type, _takes_whole_value  # noqa: PLC0415  # import cycle

    for key, val in argv_key_values(argv):
        parts = key.split(".")
        if not val.startswith("{"):
            yield parts, val
            continue
        if not _takes_whole_value(_resolve_field_type(target, parts), val):
            continue
        try:
            decoded = decode_json(val, f"--{key}", parts)
        except (ValueError, ConfargError):
            continue
        if isinstance(decoded, dict):
            yield parts, decoded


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


def config_positions(data: MergeDict, target: Any, prefix: str = "") -> Iterator[tuple[str, Any, Any]]:
    """Yield ``(path, type, value)`` for each position of *data* a walk in step with *target* reaches.

    The root comes first, when *target* is a struct, at *prefix*; then each field of a struct
    node the walk enters, in declaration order, its value ``None`` where *data* holds no key,
    each followed by the positions below it (pre-order, so a collector keeps the order the
    flags it feeds are listed in). The walk enters the root and a field whose type is a struct,
    or an optional one, and whose value is a dict that is no typed ``call:`` spec
    (:func:`~confarg.typedload._construct._is_typed_call`), whose keys are the call's, not the
    struct's. A field is yielded at its declared type, the root at its resolved one.

    The data says where to look: a key it does not hold is entered nowhere, so a type that
    holds itself is walked as deep as the data goes. A struct whose fields cannot be read
    (:func:`~confarg._types._struct_fields` raising) holds no positions.

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    tp = _resolve_type(target)
    if _is_struct(tp):
        yield prefix, tp, data
        yield from _field_positions(data, tp, prefix)


def _field_positions(data: MergeDict, tp: Any, prefix: str) -> Iterator[tuple[str, Any, Any]]:
    """Yield the positions of the fields of the struct *tp* in *data*, as :func:`config_positions`."""
    try:
        flds = _struct_fields(tp)
    except (ValueError, TypeError, NameError, AttributeError):
        return
    for name, ft in flds.items():
        path = f"{prefix}.{name}" if prefix else name
        value = data.get(name)
        yield path, ft, value
        inner = _unwrap_optional(ft)
        if isinstance(value, dict) and _is_struct(inner) and not _is_typed_call(value, ft):
            yield from _field_positions(value, inner, path)


def _tags_from_config(
    merged: MergeDict,
    target: Any,
    prefix: str,
) -> dict[str, list[str]]:
    """Return ``{field_path: [class_path]}`` for the class keys *merged* holds where *target* reads them as one.

    At each position :func:`config_positions` walks, where the key selects a class, as
    construction reads it there (:func:`tag_selects_a_class`): a struct's, the root's
    included, a Callable's or an ``Any``'s spec, a registered leaf's, or a union's holding
    one. Elsewhere it is a dict's or a sequence's data, or a tag refused unimported.
    """
    return {
        path: [tag]
        for path, tp, value in config_positions(merged, target, prefix)
        if isinstance(value, dict)
        and isinstance(tag := value.get(_defaults.CLASS_KEY), str)
        and tag_selects_a_class(tp)
    }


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
    config_tags: dict[str, list[str]] = {}
    if below is not None:
        config_tags = _tags_from_config(below, target, "")
    elif config_flag:
        config_dict = _partial_config_from_argv(argv, config_flag)
        if config_dict:
            config_tags = _tags_from_config(config_dict, target, "")
    argv_tags = {
        field_path: class_paths
        for field_path, class_paths in _tags_from_argv(argv).items()
        if _argv_tag_may_select_a_class(target, field_path)
    }
    for field_path, class_paths in _tags_from_argv_values(argv, target).items():
        argv_tags.setdefault(field_path, []).extend(class_paths)
    return {**config_tags, **argv_tags}


def _tags_from_argv_values(argv: Sequence[str], target: Any) -> dict[str, list[str]]:
    """Return ``{field_path: [class_path, ...]}`` for the class keys argv's whole ``{…}`` values hold.

    Each value :func:`argv_values` decodes is read apart, at the positions a file's class
    keys are read (:func:`_tags_from_config`): a value restating a tag argv's
    ``--<path>.class`` gave names a class as that flag does.
    """
    tags: dict[str, list[str]] = {}
    for parts, value in argv_values(argv, target):
        if isinstance(value, dict):
            doc: MergeDict = {}
            _set_nested(doc, parts, value)
            for field_path, class_paths in _tags_from_config(doc, target, "").items():
                tags.setdefault(field_path, []).extend(class_paths)
    return tags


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
