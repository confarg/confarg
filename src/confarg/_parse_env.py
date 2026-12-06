# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Environment variable parsing into a nested dict shaped by the target type.

Dev Notes:
    docs-dev/architecture/environment-parsing.md#environment-parsing
"""

from __future__ import annotations

import contextlib
import json
import warnings
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from confarg._types import RootKind

from confarg import _defaults
from confarg._callable import OPENERS, promote_bare_spec
from confarg._cast import (
    FORCE_CAST_NAMES,
    JSON_CAST_NAME,
    decode_json,
    fold_root_json,
    resolve_forced_value,
    root_cast_folds,
)
from confarg._depth import refuse_long_path
from confarg._merge import (
    APPEND_SUFFIX,
    DELETE_SUFFIX,
    DICT_DELETE,
    MergeAt,
    MergeDict,
    _accumulate_list_delete,
    _peek_nested,
    _set_nested,
)
from confarg._naming import MergedNaming
from confarg._parse_cli import (
    NamingView,
    _appended_element_type,
    _check_mount_subpath,
    _class_key_at,
    _collect_append_items,
    _delete_index,
    _EqValue,
    _field_types,
    _locals_keys,
    _locals_segment_index,
    _merge_suffix_on_root,
    _names_at,
    _open_callable_shorthand,
    _path_unknown,
    _read_json,
    _reserved_segment,
    _resolve_field_type,
    _restart_restated_node,
    _run_value,
    _takes_a_run,
    _takes_callable_shorthand,
    _takes_json,
    _Unreached,
    _unreached,
    _variable_run,
    _walk_target,
    _write_append,
    detect_force_cast,
)
from confarg._types import (
    _is_struct,
    _is_struct_like,
    _is_union,
    _resolve_type,
    _root_kind,
    _spell_type,
    _StrToken,
    _struct_fields,
    _union_branches,
)
from confarg.exceptions import (
    ConfargError,
    ConfargWarning,
    _bare_value_on_a_struct_root,
    _field_not_found,
    _keyed_by_classes,
    _merge_suffix_on_the_root,
    _missing_field_name,
    _no_element,
)
from confarg.typedload._coerce import _try_coerce


def _resolve_env_parts(
    target: Any,
    parts: list[str],
    named: NamingView | None = None,
) -> tuple[list[str], Any]:
    """Spell each env var segment as the member it names, then type the path by the canonical walk.

    The environment adds one rule to the CLI channel's path, case-insensitivity, and only
    that rule lives here: :func:`_env_spelling` turns each segment into the exact spelling
    the walk compares, and :func:`~confarg._parse_cli._resolve_field_type` types the
    spelled path exactly as it types a flag's. So an env variable merges what the flag of
    the same path merges (REF-73).

    Args:
        target: The root target type.
        parts: A list of env var path segments.
        named: What the data the path is typed against names at each node.

    Returns:
        A tuple of (resolved_parts, leaf_type) where resolved_parts has correct
        casing and leaf_type is the resolved type of the final field (or None).

    Raises:
        ConfargError: If a part matches several member spellings at its position.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#environment-parsing
    """
    resolved: list[str] = []
    for part in parts:
        resolved.append(_env_spelling(target, resolved, part, named))
    return resolved, _resolve_field_type(target, resolved, named=named)


def _env_spelling(target: Any, prefix: list[str], part: str, named: NamingView | None = None) -> str:
    """Return the exact spelling env segment *part* takes below the spelled path *prefix*.

    A member it names case-insensitively, among the named members of every type the walk
    reaches at *prefix* -- each union variant, each subclass-only field; else the union
    tag by its own spelling, which the walk downstream compares exactly (BUG-101); else
    the segment lowercased, a dict key or an index the walk reads as it is. A member
    always wins over the tag, as the walk's tag is its fallback. Below a node naming a
    class, that class's members count (:func:`~confarg._parse_cli._names_at`).

    Raises:
        ConfargError: If the segment matches several member spellings, which no
            environment variable can tell apart.
    """
    reached = _field_types(target, prefix, named=named)
    naming = None if named is None else named(tuple(prefix))
    names = set(_names_at(reached, naming))
    matches = sorted(n for n in names if n.lower() == part.lower())
    if len(matches) > 1:
        where = ".".join(prefix) or "the root"
        msg = (
            f"Ambiguous env var segment {part!r}: matches fields {matches} at {where}."
            " An environment variable cannot tell spellings that differ only by case apart."
        )
        raise ConfargError(msg)
    if matches:
        return matches[0]
    if part.lower() == _defaults.CLASS_KEY.lower():
        return _defaults.CLASS_KEY
    return part.lower()


def _handle_env_config_flag(
    parts: list[str],
    target: Any,
    env_configs: list[tuple[str, str]],
    value: str,
    orig_key: str,
) -> None:
    """Append a (subpath, mount value) pair to env_configs for a CONFIG[__subpath] env var.

    The value is kept as written: the pipeline reads it as an ``__include__`` value, so a
    ``{"path": …, "orient": …}`` object is spelled here exactly as it is in a file
    (docs-dev/architecture/config-files/mounting.md#mounting). The subpath is checked against
    *target* after it is resolved — a segment that matches no field is an error here,
    not a silent mount that surfaces much later as an unknown-field error from ``build()``.
    """
    subpath_parts = parts[1:]
    if subpath_parts:
        # The append suffix is no part of the field's name: the segment is spelled without it.
        suffix = APPEND_SUFFIX if _is_env_append(subpath_parts) else ""
        spelled = [*subpath_parts[:-1], subpath_parts[-1].removesuffix(suffix)]
        resolved_parts, _ = _resolve_env_parts(target, spelled)
        subpath = ".".join(resolved_parts) + suffix
        # Resolved parts, because the env match is case-insensitive and the walk the
        # check runs is exact.
        _check_mount_subpath(target, subpath, orig_key)
    else:
        subpath = ""
    env_configs.append((subpath, value))


def _refuse_root_config_append(orig_key: str, parts: list[str], separator: str) -> None:
    """Refuse a bare ``CONFIG+``, which names no field to append to.

    Raises:
        ConfargError: If *parts* is the config segment alone, with the append suffix.
    """
    if len(parts) == 1 and _is_env_append(parts):
        subject = f"Environment variable {orig_key!r}"
        raise ConfargError.append_names_no_field(
            subject,
            f"{orig_key[:-1]}{separator}<FIELD>{APPEND_SUFFIX}=/path/to/file",
        )


def _refuse_unreached_variable(
    orig_key: str,
    parts: list[str],
    target: Any,
    *,
    separator: str,
    named: NamingView | None = None,
) -> None:
    """Refuse a variable whose spelled path *parts* names nothing a flag writes, for the cause its flag is refused for.

    Asked once the first segment names a member: there the variable is ambient noise, warned
    about and ignored (:func:`_warn_unknown_env_field`), and below it the program would stop at
    ``build()`` anyway, or, for a delete, drop the variable without a word.

    Raises:
        ConfargError: If the path names nothing a flag writes (:func:`~confarg._parse_cli._unreached`,
            BUG-265), naming why as the flag's refusal does.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#a-path-no-flag-reaches-is-refused-below-the-first-segment
    """
    if (unreached := _unreached(target, parts, named)) is None:
        return
    cause, at = unreached
    if cause is _Unreached.NAMELESS:
        reason = _missing_field_name(orig_key[: orig_key.rfind(separator) + len(separator)])
    elif cause is _Unreached.NO_ELEMENT:
        reason = _no_element(parts[at], ".".join(parts[:at]))
    else:
        reason = _field_not_found(".".join(parts))
    msg = f"Environment variable {orig_key!r} has no matching field ({reason})."
    raise ConfargError(msg)


def _refuse_a_class_key(  # noqa: PLR0913  # the variable, then the walk that types it
    orig_key: str,
    path: list[str],
    target: Any,
    *,
    separator: str,
    named: NamingView | None = None,
    cast: bool = False,
) -> None:
    """Refuse a variable whose spelled *path* keys a dict keyed by classes segment by segment, as its flag is refused.

    *cast* tells that the variable spells a cast segment beyond *path*. The key is no
    segment of the variable's: the refusal shows the dict's own variable set whole, with a
    placeholder key, as the flag's does.

    Raises:
        ConfargError: If a segment of *path* would key such a dict (:func:`~confarg._parse_cli._class_key_at`).

    Dev Notes:
        docs-dev/architecture/cli-parsing/type-guided-parsing.md#a-dict-keyed-by-classes-is-set-whole
    """
    if (at := _class_key_at(target, path, named)) is None:
        return
    variable = orig_key.rsplit(separator, len(path) + cast - at)[0]
    reason = _keyed_by_classes(".".join(path[:at]), f"{variable}=")
    msg = f"Environment variable {orig_key!r} has no matching field ({reason})."
    raise ConfargError(msg)


def _refuse_reserved_key(orig_key: str, parts: list[str]) -> None:
    """Refuse a variable whose path spells a key confarg reserves, as its flag is refused.

    A segment is compared lowercased, as the walk reads one naming no member, and a delete's
    suffix is dropped first. Only a separator other than the default ``__`` lets a variable
    spell such a key at all.

    Raises:
        ConfargError: If a segment spells a key of ``_defaults.RESERVED_KEYS``.

    Dev Notes:
        docs-dev/architecture/config-files/reserved-keys.md#reserved-file-only-keys
    """
    segments = [p.lower() for p in parts]
    if _is_env_delete(parts) or _is_env_append(parts):
        segments[-1] = segments[-1][:-1]
    if (reserved := _reserved_segment(segments)) is not None:
        raise ConfargError.reserved_key(orig_key, reserved)


def _handle_env_delete(  # noqa: PLR0913  # the delete, where it lands, and the walk that types it
    orig_key: str,
    del_parts: list[str],
    data: MergeDict,
    walk_target: Any,
    *,
    at: MergeAt,
    named: NamingView | None = None,
) -> None:
    """Apply a delete (FOO__BAR- or FOO__ITEMS__1-) at *del_parts* in data, as an index or a key delete.

    *del_parts* is the resolved path the delete names, its ``-`` suffix dropped, already
    checked by :func:`_parse_env` as a value variable's path is. Which of the two deletes it
    is, a flag's delete asks too (:func:`~confarg._parse_cli._delete_index`). *at* is where
    *data* stands, which reads the identity of the key it deletes.
    """
    delete_idx = _delete_index(walk_target, del_parts, named)
    if delete_idx is not None:
        _accumulate_list_delete(data, del_parts[:-1], delete_idx, orig_key, at=at)
    else:
        _set_nested(data, del_parts, DICT_DELETE, at)


def _is_env_delete(parts: list[str]) -> bool:
    """Whether the variable spelled *parts* is a delete (``FOO__BAR-``, ``FOO__ITEMS__1-``)."""
    return parts[-1].endswith(DELETE_SUFFIX) and len(parts[-1]) > 1


def _is_env_append(parts: list[str]) -> bool:
    """Whether the variable spelled *parts* is an append (``FOO__ITEMS+``), as ``--items+`` is."""
    return parts[-1].endswith(APPEND_SUFFIX) and len(parts[-1]) > 1


def _addresses_config(parts: list[str], config_flag: str) -> bool:
    """Whether the variable spelled *parts* is a config pointer, ``CONFIG[__SUBPATH][+]``.

    A bare ``CONFIG+`` is one too, a mistake about this variable that
    :func:`_refuse_root_config_append` names, as ``--config+`` is about its flag.
    """
    first = parts[0].lower()
    if len(parts) == 1:
        first = first.removesuffix(APPEND_SUFFIX)
    return bool(config_flag) and first == config_flag.lower()


def _env_cast(parts: list[str], walk_target: Any, named: NamingView | None = None) -> tuple[list[str], str] | None:
    """Return the path a force-cast variable writes and the cast's name, or None if it is no cast.

    Every segment is spelled first (:func:`_env_spelling`), the last one included, so a
    member a cast word names case-insensitively (a field ``Json``) is the variable's own.
    Whether the trailing segment is then a cast at all is decided by the canonical
    :func:`~confarg._parse_cli.detect_force_cast`, asked of the *walk_target* a flag's path
    resolves against and of what the data names at each node (*named*), as a flag's cast is.
    So a dict root's ``FOO_JSON`` is its cast: no key of a root set whole is a member.

    Raises:
        ConfargError: If a segment matches several member spellings.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#a-variable-spells-every-cast-its-flag-spells
    """
    if parts[-1].lower() not in FORCE_CAST_NAMES:
        return None
    spelled: list[str] = []
    for part in parts:
        spelled.append(_env_spelling(walk_target, spelled, part, named))
    path, cast_name = detect_force_cast(spelled, walk_target, named)
    return None if cast_name is None else (path, cast_name)


def _env_order(parts: list[str], key: str, walk_target: Any, named: NamingView | None = None) -> tuple[int, int]:
    """Return where the variable spelled *parts* falls in the order the environment is applied in.

    First the depth of the path it writes, so a variable is applied after every variable
    whose path holds its own and refines what they wrote; then, at one path, a delete, a
    cast, a plain value and an append, in that order. The variables then merge as the flags
    of the same paths merge when typed in that order, whatever order the mapping yields
    them in. Whether the variable is a cast is asked with *named*, as its write asks it.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#the-broader-variable-applies-first
    """
    if _is_env_delete(parts):
        return len(parts), 0
    if _is_env_append(parts):
        return len(parts), 3
    if (cast := _env_cast(parts, walk_target, named)) is not None:
        return len(cast[0]), 1
    return (len(parts) if key else 0), 2


def _apply_env_cast(  # noqa: PLR0913, PLR0917  # root and nested placement need distinct sinks
    orig_key: str,
    parts: list[str],
    walk_target: Any,
    value: str,
    data: MergeDict,
    root_json: list[MergeDict],
    *,
    kind: RootKind,
    root_at: MergeAt,
    separator: str,
    named: NamingView | None = None,
) -> bool:
    """Apply a force-cast variable (``FOO__S__str``, ``FOO__DB__json``, or ``FOO_JSON`` at the root).

    Mirrors the CLI ``.<cast>`` suffix, including the bare root ``json`` form; whether it is a
    cast at all is :func:`_env_cast`'s to answer, with *named*. The value is the one
    :func:`~confarg._cast.resolve_forced_value` produces for the flag: a pin for a scalar
    cast, the decoded data for ``json``. A nested cast is stored at the parent path, after
    opening a callable shorthand above it and emptying a node it restates, as the flag's
    write does. At the root, :func:`~confarg._cast.root_cast_folds` answers for a root of
    *kind*: an object it folds injects the whole configuration, collected into ``root_json``
    and folded in as a base by :func:`~confarg._cast.fold_root_json`, so per-field env vars
    win over it; any other value sets the root whole, written where *root_at*, the real
    target's root, stands, as a mixed root's field is.  Returns True when handled.
    Hard-errors on invalid JSON, matching the CLI's explicit-intent semantics.
    """
    if (cast := _env_cast(parts, walk_target, named)) is None:
        return False
    path, cast_name = cast
    _refuse_a_class_key(orig_key, path, walk_target, separator=separator, named=named, cast=True)
    decoded = resolve_forced_value(cast_name, value, flag=orig_key, at=path)
    if path:
        _open_callable_shorthand(data, path, walk_target, named)
        _restart_restated_node(data, path, walk_target)
        _set_nested(data, path, decoded, _typed_root(walk_target))
    elif root_cast_folds(kind, decoded, orig_key):
        root_json.append(decoded)
    else:
        # The decoded value *is* the configuration, whatever its shape. The plain bare variable
        # is applied after it (_env_order) and replaces it.
        _set_nested(data, [_defaults.ROOT_KEY], decoded, root_at)
    return True


def _read_bare_prefix(  # noqa: PLR0913  # the variable, then the root it names
    orig_key: str,
    key: str,
    value: str,
    prefix: str,
    target: Any,
    *,
    kind: RootKind,
    data: MergeDict,
    root_at: MergeAt,
) -> bool:
    """Read a variable that names the root, the bare prefix with or without a merge suffix.

    Return True when *key* names the root, False when a path below it. The bare *prefix* sets
    a root of *kind* set whole, as the bare ``--<cli_prefix>`` does, into *data* where
    *root_at*, the real target's root, stands, and its value is read as a field variable of
    the root's type is (BUG-177): ``APP_='[1, 2]'`` decodes as ``APP_XS='[1, 2]'`` does. On a
    struct root it names nothing, and a merge suffix patches no root, which is patched one
    field at a time or set whole. Those two write nothing and are warned about, with the
    cause the CLI refuses ``--<prefix>`` and ``--<prefix>+`` with, spelled as variables are.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#the-bare-prefix-names-the-root
    """
    suffix = _merge_suffix_on_root(key)
    if key and suffix is None:
        return False
    field = f"{prefix}<FIELD>"
    if suffix is not None:
        cast = f"{prefix}{JSON_CAST_NAME.upper()}"
        reason = _merge_suffix_on_the_root(suffix, deletes=suffix == DELETE_SUFFIX, kind=kind, field=field, whole=cast)
    elif not kind.sets_whole:
        reason = _bare_value_on_a_struct_root(f"{prefix} variable", field)
    else:
        _store_env_value([], _resolve_type(target), value, data, orig_key, root_at)
        return True
    warnings.warn(
        f"Environment variable {orig_key!r} has no matching field: {reason}. The variable will be ignored.",
        ConfargWarning,
        stacklevel=4,
    )
    return True


def _warn_unknown_env_field(orig_key: str, parts: list[str], target: Any, walk_target: Any) -> bool:
    """Warn and return True if the env var's first segment names nothing a flag of the root reaches.

    Whether it does is the canonical :func:`~confarg._parse_cli._path_unknown`'s to answer,
    asked of the *walk_target* every flag resolves against, so a segment is warned about
    here exactly when the CLI refuses it as unknown: the class key and a subclass-only
    field name a member (BUG-90), and nothing below a non-struct root does, since that
    root is set whole (BUG-115). A delete is asked it of the path it deletes, as the
    value variable of that path is (BUG-182).

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#environment-parsing
    """
    if not _path_unknown(walk_target, parts[:1]):
        return False
    root_tp = _resolve_type(target)
    if not _is_struct_like(root_tp):
        warnings.warn(
            f"Environment variable {orig_key!r} has no matching field"
            f" (segment {parts[0]!r} is below the {_spell_type(root_tp)} root,"
            " which is set whole by the bare prefix variable or its JSON cast)."
            " The variable will be ignored.",
            ConfargWarning,
            stacklevel=4,
        )
        return True
    if _is_union(root_tp):
        struct_variants = [b for b in _union_branches(root_tp) if _is_struct(b)]
        all_fields = sorted({f for v in struct_variants for f in _struct_fields(v)})
        warnings.warn(
            f"Environment variable {orig_key!r} has no matching field"
            f" (segment {parts[0]!r} not found in any union variant)."
            f" Known fields across variants: {all_fields}. The variable will be ignored.",
            ConfargWarning,
            stacklevel=4,
        )
        return True
    known = sorted(_struct_fields(root_tp).keys())
    warnings.warn(
        f"Environment variable {orig_key!r} has no matching field"
        f" (segment {parts[0]!r} not found in {root_tp.__name__})."
        f" Known fields: {known}. The variable will be ignored.",
        ConfargWarning,
        stacklevel=4,
    )
    return True


def _store_env_value(parts: list[str], ft: Any, value: str, data: MergeDict, orig_key: str, at: MergeAt) -> None:  # noqa: PLR0913, PLR0917  # where it lands is typed by at
    """Parse an env var string value and store it at the resolved path in data, *at* where *data* stands.

    A ``{``- or ``[``-led value is read as the flag's is, by the one decision-maker
    (:func:`~confarg._parse_cli._read_json`): JSON where the type reads its shape, data
    refused naming *orig_key* if it is no JSON where the type reads nothing else, or if it
    holds a key confarg reserves. Any other value at a type the flag reads as a run of
    tokens is that run, of one token, by the flag's own shaper
    (:func:`~confarg._parse_cli._run_value`): ``APP_TAGS=a`` builds ``['a']`` as ``--tags a``
    does, and an empty one is no token unless a scalar variant reads it
    (:func:`~confarg._parse_cli._variable_run`). The empty path is a root set whole, whose
    value ``__root__`` holds, as the bare ``--<prefix>`` flag writes it.

    Dev Notes:
        docs-dev/architecture/cli-parsing/token-consumption.md#a-json-led-value-is-read-by-its-type
        docs-dev/architecture/design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token
    """
    written = parts or [_defaults.ROOT_KEY]
    if _takes_json(ft, value):
        _set_nested(data, written, _read_json(value, ft, orig_key, parts), at)
    elif ft is not None and _takes_a_run(ft):
        _set_nested(data, written, _run_value(ft, _variable_run(ft, value), orig_key, parts), at)
    else:
        _set_nested(data, written, _try_coerce(ft, _StrToken(value), orig_key), at)


def _prefixed_variables(
    env: Mapping[str, str],
    prefix: str,
    separator: str,
) -> Iterator[tuple[str, str, list[str], str]]:
    """Yield ``(name, key, segments, value)`` for each variable of *env* carrying *prefix*.

    *key* is the name with the prefix and the separator after it removed, *segments* the
    key split on *separator*.
    """
    for orig_key, value in env.items():
        if prefix and not orig_key.startswith(prefix):
            continue
        key = orig_key.removeprefix(prefix).removeprefix(separator) if prefix else orig_key
        yield orig_key, key, key.split(separator) if separator in key else [key], value


def _env_config_pointers(
    env: Mapping[str, str],
    prefix: str,
    separator: str,
    target: Any,
    config_flag: str = _defaults.CONFIG_FLAG,
) -> list[tuple[str, str]]:
    """Return the (subpath, mount value) pair of every ``CONFIG[__subpath]`` variable, before any value is read.

    The files they mount are part of the config level, which types the variables below a
    node it names (:func:`_parse_env`'s *below*), so the pipeline loads them first.
    """
    pointers: list[tuple[str, str]] = []
    for orig_key, _key, parts, value in _prefixed_variables(env, prefix, separator):
        if _addresses_config(parts, config_flag):
            _refuse_root_config_append(orig_key, parts, separator)
            _handle_env_config_flag(parts, target, pointers, value, orig_key)
    return pointers


def _env_namings(
    variables: list[tuple[tuple[int, int], str, str, list[str], str]],
    walk_target: Any,
    below: MergeDict,
) -> MergeDict:
    """Return what the environment names, deletes or writes whole at each node: its openers, tags, values, shorthands.

    The environment has no order, so every variable naming a node types every variable
    below that node, whatever their names sort as. A variable is spelled with the namings of
    the broader variables before it, merged over the config level (*below*) as the merge
    merges them, so a nested spec's opener is read below the outer one's, and a lower
    naming below a node the environment names or deletes is gone, as the merge drops it.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key
    """
    named: MergeDict = {}
    view = MergedNaming(below, named, _typed_root(walk_target))
    words = {w.lower() for w in OPENERS}
    for _, orig_key, key, parts, value in sorted(variables):
        if not key or _is_env_append(parts):
            continue
        is_delete = _is_env_delete(parts)
        if _name_cast(orig_key, parts, value, walk_target, named, view):
            continue
        spelled = [*parts[:-1], parts[-1][:-1]] if is_delete else parts
        try:
            path, ft = _resolve_env_parts(walk_target, spelled, view)
        except ConfargError:
            continue
        if is_delete:
            # A key's delete drops the node and what a lower layer named there; an index's patches a list.
            if _delete_index(walk_target, path, view) is None:
                _set_nested(named, path, DICT_DELETE)
        elif parts[-1].lower() in words:
            _set_nested(named, path, value)
        elif value.startswith(("{", "[")):
            _name_decoded(value, orig_key, path, named)
        elif (
            ft is not None
            and _takes_callable_shorthand(_resolve_type(ft))
            and not isinstance(
                _peek_nested(named, path),
                dict,
            )
        ):
            _set_nested(named, path, promote_bare_spec(value))
        view.changed()
    return named


def _name_cast(  # noqa: PLR0913, PLR0917  # the variable, then where its naming is recorded and read
    orig_key: str,
    parts: list[str],
    value: str,
    walk_target: Any,
    named: MergeDict,
    view: MergedNaming,
) -> bool:
    """Record in *named* what the variable spelled *parts* names if it is a cast, and return whether it is one.

    A cast names what it writes at its own path, the path :func:`_env_cast` gives: a ``json``
    cast its decoded object or list, a scalar cast nothing, as a scalar value names nothing.
    A delete is no cast, and neither is a variable whose segments are ambiguous:
    :func:`_parse_env` refuses that one when it writes it.

    Dev Notes:
        docs-dev/architecture/environment-parsing.md#a-naming-anywhere-in-it-types-a-variable
    """
    if _is_env_delete(parts):
        return False
    try:
        cast = _env_cast(parts, walk_target, view)
    except ConfargError:
        return False
    if cast is None:
        return False
    path, cast_name = cast
    if cast_name == JSON_CAST_NAME and path and _name_decoded(value, orig_key, path, named):
        view.changed()
    return True


def _name_decoded(value: str, orig_key: str, path: list[str], named: MergeDict) -> bool:
    """Record at *path* in *named* the object or list *value* decodes to, and return whether it did.

    Text that is no JSON, or holds a key confarg reserves, names nothing here: the write refuses
    it or reads it by the type.
    """
    with contextlib.suppress(json.JSONDecodeError, ConfargError):
        decoded = decode_json(value, orig_key, path)
        if isinstance(decoded, dict | list):
            _set_nested(named, path, decoded)
            return True
    return False


def _parse_env(  # noqa: PLR0913, PLR0917  # one parameter per reserved name the env channel must intercept
    env: Mapping[str, str],
    prefix: str,
    separator: str,
    target: Any,
    config_flag: str = _defaults.CONFIG_FLAG,
    below: MergeDict | None = None,
) -> tuple[MergeDict, list[tuple[str, str]]]:
    """Parse environment variables into a nested dict matching the target type.

    Variables are matched by prefix and split by separator into nested keys.
    Field names are matched case-insensitively against the target type tree.
    A non-struct target is set whole, under a ``__root__`` key, by the bare prefix
    variable or its ``JSON`` cast; any other variable names a path below it, which no
    flag reaches either, and is warned about and ignored.

    A variable whose first segment (after stripping the prefix) matches
    ``config_flag`` (case-insensitive) is treated as a sub-config file pointer:
    the value is a file path, and the remaining segments form the subpath at
    which the file's contents will be merged (e.g. ``CONFARG_CONFIG__DB=db.yaml``
    merges ``db.yaml`` under the ``db`` key).

    Args:
        env: The environment variable mapping to scan.
        prefix: Required prefix for relevant variables (empty string to match all).
        separator: Separator used to split variable names into nested keys.
        target: The target type, used to determine dataclass vs scalar handling.
        config_flag: The magic segment name that marks a sub-config file pointer.
        below: What the config level holds: a node the environment names nowhere is typed
            by the class it names there.

    Returns:
        A tuple of (data_dict, env_configs) where data_dict contains inline values
        and env_configs is a list of (subpath, mount value) pairs for deferred file loading.

    Raises:
        ConfargError: If an env var segment matches multiple field names.
    """
    data: MergeDict = {}
    env_configs: list[tuple[str, str]] = []
    root_json: list[MergeDict] = []  # objects from a root-level `json` cast, folded in below fields
    kind = _root_kind(target)
    root_at = _typed_root(target)  # where a root set whole is written, as the real target types it
    # Paths resolve against the locals-grafted target, as a flag's do; root classification keeps `target`.
    walk_target = _walk_target(target, _locals_keys(target))

    variables: list[tuple[tuple[int, int], str, str, list[str], str]] = []
    for orig_key, key, parts, value in _prefixed_variables(env, prefix, separator):
        refuse_long_path(parts, orig_key, slack=1)  # before the walk types it; its last segment may be a cast
        if _addresses_config(parts, config_flag):
            # File pointers: ordered by the pipeline, which loads them.
            _refuse_root_config_append(orig_key, parts, separator)
            _handle_env_config_flag(parts, target, env_configs, value, orig_key)
            continue
        variables.append((_env_order(parts, key, walk_target), orig_key, key, parts, value))

    at = _typed_root(walk_target)
    lower = below or {}
    named = MergedNaming(lower, _env_namings(variables, walk_target, lower), at)
    # The environment has no typing order, so it is given one: the broader variable first.
    # The scan above sorted without the namings, which it collects; the writes sort with them,
    # so the order and the write ask one _env_cast whether a variable is a cast.
    ordered = sorted((_env_order(p, k, walk_target, named), o, k, p, v) for _, o, k, p, v in variables)
    for _, orig_key, key, parts, value in ordered:
        _refuse_reserved_key(orig_key, parts)
        if _apply_env_cast(
            orig_key,
            parts,
            walk_target,
            value,
            data,
            root_json,
            kind=kind,
            root_at=root_at,
            separator=separator,
            named=named,
        ):
            continue

        if _read_bare_prefix(orig_key, key, value, prefix, target, kind=kind, data=data, root_at=root_at):
            continue

        # A delete or an append is checked as the value variable of its path is (BUG-182).
        is_delete, is_append = _is_env_delete(parts), _is_env_append(parts)
        spelled = [*parts[:-1], parts[-1][:-1]] if is_delete or is_append else parts
        path, ft = _resolve_env_parts(walk_target, spelled, named)
        refuse_long_path(path, orig_key)
        # Locals are not target fields: skip the unknown-field warning and store the raw
        # token; _pipeline checks and coerces them (docs-dev/architecture/locals.md).
        is_locals = _locals_segment_index(target, path) is not None
        if not is_locals and _warn_unknown_env_field(orig_key, path, target, walk_target):
            continue
        if is_locals:
            ft = None
        else:
            _refuse_a_class_key(orig_key, path, walk_target, separator=separator, named=named)
            _refuse_unreached_variable(orig_key, path, walk_target, separator=separator, named=named)
        if is_delete:
            _handle_env_delete(orig_key, path, data, walk_target, at=at, named=named)
            continue

        # Same rule as the CLI: a bare callable shorthand already stored at a prefix of
        # this path is a spec this variable refines, not a scalar it replaces.
        _open_callable_shorthand(data, path, walk_target, named)
        _restart_restated_node(data, path, walk_target)
        if is_append:
            # One value, read as the flag's single token is: a JSON array is several items.
            et = _appended_element_type(walk_target, path, orig_key, ft, named=named)
            _write_append(data, path, _collect_append_items([_EqValue(value)], 0, et, orig_key, path)[0], at)
            continue
        _store_env_value(path, ft, value, data, orig_key, at)

    return fold_root_json(data, root_json, root_at), env_configs


def _typed_root(target: Any) -> MergeAt:
    """Return where the merge stands at the root of a configuration of type *target*, as the pipeline types it."""
    from confarg._typed_merge import merge_root  # noqa: PLC0415  # import cycle: it walks types with _parse_cli

    return merge_root(target)
