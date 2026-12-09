# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Public API implementation."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, Any, Unpack, cast, overload

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from types import UnionType
    from typing import TypeAliasType

from confarg import _defaults
from confarg._default_layer import drop_untouched, lay_defaults, refusal_below, settle_pending
from confarg._defaults import KnownOptions, MergeOptions, _Options, _resolve_options
from confarg._depth import Copies, refuse_overflow
from confarg._files import Reads, _dump_file, _native_types_of
from confarg._merge import ListOp, MergeDict
from confarg._parse_cli import (
    _config_pairs_in,
    _locals_keys_reached,
    _parse_cli,
    _step_states,
    _walk_start,
    _WalkState,
    before_separator,
    tokens_as_typed,
)
from confarg._pipeline import _merge_sources
from confarg._serialize import (
    _check_native_types,
    _DumpOptions,
    _serialize,
    _serialize_untyped,
    left_form,
    written_form,
)
from confarg._typed_read import TypedReading, type_numbers
from confarg._types import _MISSING, TagPolicy, _computed_text, _resolve_type, _root_kind, _spell_type
from confarg.dictexpr import resolve_expressions
from confarg.dictexpr._expressions import escape_data, unescape_data
from confarg.exceptions import ConfargErrorGroup, MissingFieldError, MissingReferenceError, TypeCoercionError
from confarg.typedload._coerce import _type_kind, _TypeKind
from confarg.typedload._construct import build_from_nothing
from confarg.typedload._construct import construct as _tc
from confarg.typedload._phase import decorating, two_phase


def merge(target: type | TypeAliasType | UnionType, **opts: Unpack[MergeOptions]) -> dict[str | ListOp, Any]:
    """Collect and merge configuration from all sources into a raw dict.

    Sources are merged in priority order: config files (lowest), then
    environment variables, then CLI arguments (highest). No expression
    resolution and no dataclass construction are performed — the returned
    dict reflects the config input exactly as written, with ${...}
    expression strings preserved.

    The returned dict is **unvalidated**: it is not guaranteed to be
    constructible into ``target``. Type validation and coercion happen in
    ``build()`` (or the one-shot ``load()``), which raises ``TypeCoercionError``
    / ``MissingFieldError`` for data that cannot be built. CLI parsing rejects
    only the cases it can prove wrong at parse time (e.g. a missing value); a
    config file or env var carrying ``"abc"`` for an ``int`` field merges
    cleanly here and fails later, in ``build()``.

    Args:
        target: The dataclass type (or scalar type) used to guide CLI parsing.
        **opts: The sources to read and how to read them; see :class:`MergeOptions`.

    Returns:
        A plain dict of the merged configuration, with expression strings intact. A list
        operation that only ``build()`` can apply stays in it, keyed by a
        :class:`confarg.ListOp`.

    Config file loading order:
        All config files share the same priority level (below inline env vars and
        CLI args).  Within that level they are loaded left-to-right so that later
        sources win on conflict.  The full sequence is:

        1. ``files`` — in the order given.
        2. ``env_config`` — the single global path named by that env var (if set).
        3. ``<env_prefix><CONFIG_FLAG>[__<subpath>]`` env vars — sorted lexicographically by their
           env var name, which is equivalent to sorting by subpath depth (shallower paths first).
           With ``env_prefix="MYAPP_"``, a global ``MYAPP_CONFIG=file`` therefore loads before
           ``MYAPP_CONFIG__DB=db.yaml``, which loads before ``MYAPP_CONFIG__DB__HOST=host.yaml``.
        4. CLI ``--config`` / ``--config.subpath`` flags — in left-to-right order.

    Raises:
        InvalidConfigFileError: If a config file cannot be loaded, nests deeper than 64 levels
            from the configuration root, holds itself, or takes the configuration past 100 000
            copied positions.
        UnknownArgumentError: If an unrecognized CLI argument is encountered.
        ConfargError: If a flag or a variable writes deeper than 64 levels.
    """
    return _merge(target, _resolve_options("merge", opts), Reads())


def _merge(target: type | TypeAliasType | UnionType, options: _Options, reads: Reads) -> MergeDict:
    """Merge every source into a raw dict; :func:`merge` with its options resolved, read through *reads*."""
    prefix = _cli_prefix(options)

    def parse_cli(below: MergeDict) -> MergeDict:
        return _parse_cli(options.argv, target, prefix, options.config_flag, below=below)

    configs = _config_pairs_in(options.argv, target, prefix, options.config_flag)
    return _merge_sources(target, parse_cli, configs, options, reads=reads)


def merge_known(
    target: type | TypeAliasType | UnionType,
    *,
    cli_prefix: str,
    **opts: Unpack[KnownOptions],
) -> tuple[dict[str | ListOp, Any], list[str]]:
    """Merge every source as :func:`merge` does, reading only confarg's own flags off argv.

    For a configuration read ahead of the application's own command-line parser: the flags
    under *cli_prefix* are read by :func:`merge`'s grammar, and every other token is handed
    back, as typed and in argv order, for that parser to read. A bare ``--`` ends the
    reading; it and every token after it are handed back too. Nothing is registered with
    the application's parser, so its help lists none of confarg's flags.

    A list flag's run takes every token up to the next ``--flag``, as in :func:`merge`:
    ``--cfg.tags a b a.txt`` gives ``a.txt`` to ``tags``, and ``--cfg.config prod.yaml build``
    reads ``build`` as a second file to load. Write such a flag after the application's
    positionals, or end it with ``--``. A token a flag does not take, past a
    fixed-length flag's last position for instance, is handed back.

    Args:
        target: The dataclass type (or scalar type) used to guide CLI parsing.
        cli_prefix: The namespace confarg's flags live under, addressed as
            ``--<prefix>.<field>``; required, so that no flag of the application's own is
            read as a field of the same name.
        **opts: The sources to read and how to read them; see :class:`KnownOptions`.

    Returns:
        The merged dict :func:`merge` returns, and the tokens left for the application.

    Raises:
        ValueError: If *cli_prefix* is empty.
        InvalidConfigFileError: As :func:`merge` raises it.
        UnknownArgumentError: If a flag under *cli_prefix* names no field, or a token under
            it is refused as :func:`merge` refuses it.
        ConfargError: If a flag or a variable writes deeper than 64 levels.

    Dev Notes:
        docs-dev/architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host
    """
    return _merge_known(target, _known_options("merge_known", cli_prefix, opts), Reads())


@overload
def load_known[T](target: type[T], *, cli_prefix: str, **opts: Unpack[KnownOptions]) -> tuple[T, list[str]]: ...
@overload
def load_known(target: object, *, cli_prefix: str, **opts: Unpack[KnownOptions]) -> tuple[Any, list[str]]: ...
def load_known[T](
    target: type[T] | TypeAliasType | UnionType,
    *,
    cli_prefix: str,
    **opts: Unpack[KnownOptions],
) -> tuple[T, list[str]]:
    """Load *target* as :func:`load` does, reading only confarg's own flags off argv.

    :func:`merge_known` then :func:`build`: the flags under *cli_prefix* build *target*,
    and every other token is handed back for the application's own parser::

        config, rest = confarg.load_known(Config, cli_prefix="cfg")
        args = parser.parse_args(rest)

    Args:
        target: The dataclass type (or scalar type) to load configuration into.
        cli_prefix: The namespace confarg's flags live under; required (:func:`merge_known`).
        **opts: The sources to read and how to read them; see :class:`KnownOptions`.

    Returns:
        The instance :func:`load` returns, and the tokens left for the application.

    Raises:
        ValueError: If *cli_prefix* is empty.
        MissingFieldError: If a required field is not provided by any source.
        TypeCoercionError: If a value cannot be coerced to the target type.
        InvalidConfigFileError: As :func:`load` raises it.
        UnknownArgumentError: If a flag under *cli_prefix* names no field, or a token under
            it is refused as :func:`load` refuses it.
        ConfargError: As :func:`load` raises it.
        AmbiguousUnionError: If a Union cannot be disambiguated.
        CircularReferenceError: If expression references form a cycle.
        UnsafeExpressionError: As :func:`load` raises it.
        MissingReferenceError: If an expression references a field that does not exist.
        ExpressionEvalError: If an expression fails at runtime.

    Dev Notes:
        docs-dev/architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host
    """
    options = _known_options("load_known", cli_prefix, opts)
    reads = Reads()  # one configuration: its merge and its build share the budget
    merged, rest = _merge_known(target, options, reads)
    return _build_for_cli(target, merged, cli_prefix, reads.copies), rest


def _known_options(caller: str, cli_prefix: str, opts: Mapping[str, Any]) -> _Options:
    """Return the options *caller*, an entry reading beside a host, received; refuse an empty *cli_prefix*."""
    if not cli_prefix:
        msg = (
            f"{caller}() needs a non-empty cli_prefix: without one, a field could read a flag of the application's own"
        )
        raise ValueError(msg)
    return _resolve_options(caller, {**opts, "cli_prefix": cli_prefix})


def _merge_known(
    target: type | TypeAliasType | UnionType,
    options: _Options,
    reads: Reads,
) -> tuple[MergeDict, list[str]]:
    """Merge every source as :func:`_merge` does, argv read beside a host; return the merged dict and the host's tokens.

    The loop reads argv up to its first bare ``--`` in the mode an adapter's argv is read in,
    which skips the host's tokens (``host_parsed``), and is told which ones it skipped. What
    comes back is that one reading's: the pipeline reads argv once, and a pipeline that read
    it twice, or not at all, would hand back a list no reading made, so it raises instead.

    Dev Notes:
        docs-dev/architecture/cli-parsing/reading-beside-a-host.md#reading-beside-a-host
    """
    prefix = _cli_prefix(options)
    own = before_separator(options.argv)
    beyond = list(options.argv[len(own) :])
    options = dataclasses.replace(options, argv=own)
    readings: list[list[int]] = []

    def parse_cli(below: MergeDict) -> MergeDict:
        readings.append(skipped := [])
        return _parse_cli(own, target, prefix, options.config_flag, host_parsed=True, below=below, handed_back=skipped)

    configs = _config_pairs_in(own, target, prefix, options.config_flag)
    merged = _merge_sources(target, parse_cli, configs, options, reads=reads)
    if len(readings) != 1:
        msg = f"argv was read {len(readings)} times beside a host, where the tokens handed back are one reading's"
        raise RuntimeError(msg)
    return merged, tokens_as_typed(own, readings[0]) + beyond


def _cli_prefix(options: _Options) -> str:
    """Return the prefix vanilla's flags start with: omitted means the registered one, and vanilla registers none."""
    return "" if options.cli_prefix is None else options.cli_prefix


def _strip_locals(data: MergeDict, target: Any) -> MergeDict:
    """Return *data* without the reserved local-variables namespaces, at every node.

    Never mutates *data*: nodes are copied only where a namespace is dropped, and
    returned as-is otherwise.

    Dev Notes:
        docs-dev/architecture/locals.md#stripping
    """
    return cast("MergeDict", _strip_locals_node(data, target, [_walk_start(target)], 0))


def _strip_locals_node(node: Any, target: Any, states: list[_WalkState], depth: int) -> Any:
    """Strip every namespace at or below *node*, which the walk reaches in *states*, returning *node* itself if none.

    Each child is stepped to from *node*, by the class *node* names, as construction builds it.
    """
    if isinstance(node, list):
        stripped = [
            _strip_locals_node(v, target, _step_states(states, str(i), depth, None), depth + 1)
            for i, v in enumerate(node)
        ]
        return node if all(a is b for a, b in zip(stripped, node, strict=True)) else stripped
    if not isinstance(node, dict):
        return node
    drop = {key for key in _locals_keys_reached(states, target, depth=depth) if key in node}
    kept = {
        # An op build() applied no list for is no field: what it holds is not walked.
        k: v
        if isinstance(k, ListOp)
        else _strip_locals_node(v, target, _step_states(states, k, depth, node), depth + 1)
        for k, v in node.items()
        if k not in drop
    }
    if not drop and all(kept[k] is v for k, v in node.items()):
        return node
    return kept


@overload
def build[T](target: type[T], data: dict[Any, Any]) -> T: ...
@overload
def build(target: object, data: dict[Any, Any]) -> Any: ...
def build[T](
    target: type[T] | TypeAliasType | UnionType,
    data: dict[Any, Any],
) -> T:
    """Resolve ``${...}`` expressions and construct the target type from a merged config dict.

    Use this as the second step after ``merge()``, or to load configuration
    from a dict you have assembled yourself.

    Args:
        target: The dataclass type (or scalar type) to construct.
        data: The raw config dict (e.g. the output of ``merge()``).

    Returns:
        An instance of the target type.

    No constructor runs while the configuration holds an error: every one is found first
    (:func:`check` finds them alone), and raised by itself, or together in a
    ``ConfargErrorGroup`` where there are several. What a constructor then raises
    propagates: a ``TypeError`` as the ``TypeCoercionError`` it is chained to, anything else
    as it is, with a note naming the class and where it was built.

    Raises:
        ConfargErrorGroup: If the configuration holds several of the errors below, each one of its exceptions.
        MissingFieldError: If a required field is not provided.
        TypeCoercionError: If a value cannot be coerced to the target type.
        AmbiguousUnionError: If a Union cannot be disambiguated.
        CircularReferenceError: If expression references form a cycle.
        UnsafeExpressionError: If an expression contains disallowed constructs, or a reference takes the
            configuration past 100 000 copied positions.
        MissingReferenceError: If an expression references a field that does not exist.
        ExpressionEvalError: If an expression fails at runtime.
        ConfargError: If *data* nests deeper than 64 levels, holds itself, or shares parts
            copying more than 100 000 positions, or what its expressions resolve to nests deeper.
    """
    return _build(target, data, Copies())


def check(target: type | TypeAliasType | UnionType, data: dict[Any, Any]) -> None:
    """Raise every error :func:`build` would find in *data* before it calls a constructor, and build nothing.

    *data* is what :func:`build` takes, such as the output of :func:`merge`: its expressions
    are resolved, then every value is read as its field's type, and no constructor of the
    target's classes, no ``call:`` and no ``__post_init__`` runs. So a configuration
    ``check()`` accepts can still fail in :func:`build`, when a constructor refuses what it
    was given; one it refuses, :func:`build` refuses too.

    Raises:
        ConfargErrorGroup: If *data* holds several errors, each one of its exceptions.
        ConfargError: The one error *data* holds, as :func:`build` raises it.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found
    """
    _build(target, data, Copies(), real=False)


def _build(target: Any, data: dict[Any, Any], copies: Copies, *, real: bool = True) -> Any:
    """Resolve and construct *target* from *data*; :func:`build`, charging *copies*, :func:`check` with *real* off.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-copies-at-most-100000-positions.md#one-budget-per-configuration
    """
    target_r = _resolve_type(target)
    refuse_overflow(data, f"build {_spell_type(target)}", copies=copies)
    resolved = _strip_locals(_resolve_over_defaults(target_r, data, copies), target_r)
    return _construct_resolved(target_r, resolved, real=real)


def _resolve_over_defaults(target_r: Any, data: MergeDict, copies: Copies) -> MergeDict:
    """Resolve *data*'s expressions over *target_r*'s field defaults, the defaults nobody touched taken out again.

    An expression reads an Enum or registered leaf as its object, and what it resolves to is
    left in its dump form. Each read charges *copies*; the tree it resolves to is not charged
    again, its shared parts being what the reads copied.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    laid = lay_defaults(target_r, data, for_resolution=True)
    settle = settle_pending(target_r)
    try:
        resolved = resolve_expressions(
            laid.data,
            read=TypedReading(target_r),
            write=written_form,
            leave=left_form,
            keep=_computed_text,
            settle=settle,
            copies=copies,
        )
    except MissingReferenceError as miss:
        refusal = refusal_below(laid, miss)
        if refusal is None:
            raise
        raise refusal from miss
    resolved = drop_untouched(resolved, laid.untouched)
    # An expression standing for a value copies it where it is written, so the tree can be deeper
    # now; a default nothing touched is left out, as construction never walks it.
    refuse_overflow(resolved, f"resolve the expressions of {_spell_type(target_r)}")
    return resolved


def _construct_resolved(target_r: Any, resolved: MergeDict, *, real: bool = True) -> Any:
    """Construct *target_r* from a resolved dict: a root set whole from ``__root__``, a struct from the whole.

    In two passes (:func:`~confarg.typedload._phase.two_phase`), the dry one alone where *real* is off.

    Raises:
        TypeCoercionError: If the dict of a root set whole holds a key beside ``__root__``: at
            a root that is no struct nothing reads the key, and at a mixed one nothing says which
            of the two a root file holding both wrote last.

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#a-root-set-whole-reads-no-key-beside-its-root
    """
    return two_phase(lambda: _construct_resolved_once(target_r, resolved), _spell_type(target_r), real=real)


def _construct_resolved_once(target_r: Any, resolved: MergeDict) -> Any:
    """:func:`_construct_resolved` in the pass construction is in."""
    if _root_kind(target_r).held_whole(resolved):
        if keys := [k for k in resolved if k != _defaults.ROOT_KEY]:
            raise TypeCoercionError.keys_beside_a_whole_root(_spell_type(target_r), _defaults.ROOT_KEY, keys)
        raw = resolved.get(_defaults.ROOT_KEY, _MISSING)
        if raw is _MISSING:
            raise MissingFieldError(path=(), field_type=_spell_type(target_r))
        # Its remedy names the whole root's flag: no flag addresses a path below it.
        with decorating(MissingFieldError, _in_root_value):
            return _tc(target_r, raw)
    if not resolved:
        # No channel supplied anything, so the root is built from {}: a guess a defaulted
        # field takes too, its refusal the missing root (BUG-184).
        return build_from_nothing(lambda: _tc(target_r, resolved), target_r, ())
    return _tc(target_r, resolved)


def _in_root_value(error: MissingFieldError) -> MissingFieldError:
    """Return *error*, marked as missing below a root set whole, so its remedy names the root's flag."""
    error._in_root_value = True
    return error


def _build_for_cli(target: Any, data: MergeDict, cli_prefix: str, copies: Copies) -> Any:
    """Return :func:`build`'s result, a ``MissingFieldError`` naming its flag under *cli_prefix*.

    The front-ends that parsed the command line build through it -- :func:`load` and the
    adapters' ``from_*`` -- since :func:`build` knows no prefix; *copies* is the budget their
    merge charged.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-missing-fields-remedy-is-spelled-as-the-cli-spells-it
    """
    try:
        return _build(target, data, copies)
    except (MissingFieldError, ConfargErrorGroup) as raised:
        for e in raised.exceptions if isinstance(raised, ConfargErrorGroup) else [raised]:
            if isinstance(e, MissingFieldError):
                e._cli_prefix = cli_prefix
        raise


def resolve(
    target: type | TypeAliasType | UnionType,
    data: dict[Any, Any],
) -> dict[str | ListOp, Any]:
    """Resolve ``${...}`` expressions in a merged config dict, over the target's field defaults.

    Use this between ``merge()`` and ``from_dict()`` when you need the
    resolved dict itself (e.g. to inspect values or write it to a file):

        raw = confarg.merge(MyConfig, ...)
        resolved = confarg.resolve(MyConfig, raw)
        confarg.dump_file(resolved, "out.yaml")
        cfg = confarg.from_dict(MyConfig, resolved)

    The target's field defaults are the layer below *data*: an expression reads a default
    nobody set, and a patch the merge left pending over a defaulted field (``--t+ 3``) is
    applied over the default. A default nothing touched is not in the result; construction
    applies it.

    A number has its field's type, whichever source wrote it: a file's ``1`` at a ``float`` is
    ``1.0``, and ``--x 1e3`` at ``int | float`` is ``1000.0``. A value its field refuses is
    returned as it was written: construction refuses it, or ``check()`` does. So is a number
    no one type is known for, such as one under a dict key a union's variants read apart, or
    inside a tuple the caller handed in.

    The result is a configuration, as *data* is: text that spells ``${...}`` once resolved,
    such as what the escape ``$${x}`` stands for, is written escaped again, ``"$${x}"``, so
    ``from_dict()``, ``build()`` and a file ``dump_file()`` writes of it all read it back as
    that text. A dict key is written as it stands, since resolution reads no key.

    Args:
        target: The type *data* is for, whose field defaults lie below it; ``dict`` for none.
        data: A plain config dict, e.g. the output of ``merge()``.

    Returns:
        A dict with all ``${...}`` expression strings replaced by their values and each number
        of its field's type, which shares with *data* every part nothing is written in, and may
        be *data* itself: inspect or dump it, do not edit it in place.

    Raises:
        ConfargError: If a patch the merge left pending does not apply over a default.
        CircularReferenceError: If expression references form a cycle.
        UnsafeExpressionError: If an expression contains disallowed constructs, or a reference takes the
            configuration past 100 000 copied positions.
        MissingReferenceError: If an expression references a field that does not exist.
        ExpressionEvalError: If an expression fails at runtime.
        ConfargError: If *data* nests deeper than 64 levels, holds itself, or shares parts
            copying more than 100 000 positions, or what its expressions resolve to nests deeper.


    Dev Notes:
        docs-dev/architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer
        docs-dev/architecture/design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution
        docs-dev/architecture/design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type
    """
    copies = Copies()
    refuse_overflow(data, f"resolve {_spell_type(target)}", copies=copies)
    target_r = _resolve_type(target)
    return escape_data(type_numbers(target_r, _resolve_over_defaults(target_r, data, copies)))


@overload
def from_dict[T](target: type[T], data: dict[Any, Any]) -> T: ...
@overload
def from_dict(target: object, data: dict[Any, Any]) -> Any: ...
def from_dict[T](
    target: type[T] | TypeAliasType | UnionType,
    data: dict[Any, Any],
) -> T:
    """Construct a typed object from an already-resolved config dict.

    Unlike ``build()``, this does NOT resolve ``${...}`` expressions — call
    ``resolve()`` first if needed. It reads an escape as the text it spells, as
    resolution does, so ``"$${x}"`` builds ``"${x}"``: the dicts ``resolve()`` and ``dump()``
    return read back as the text they hold. A ``${...}`` in a value it builds is refused,
    since its text is not what ``build()`` would build; one only a local variable holds is
    dropped with it. A dict key and a field default are read as they stand.

    Args:
        target: The dataclass or plain-class type to construct.
        data: A resolved config dict: the output of ``resolve()`` or ``dump()``, or of
            ``merge()`` when it holds no expression.

    Returns:
        An instance of the target type.

    Raises:
        MissingFieldError: If a required field is not provided.
        TypeCoercionError: If a value cannot be coerced to the target type.
        AmbiguousUnionError: If a Union cannot be disambiguated.
        ConfargError: If a value holds a ``${...}`` expression, or *data* nests deeper than
            64 levels, holds itself, or shares parts copying more than 100 000 positions.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution
    """
    target_r = _resolve_type(target)
    refuse_overflow(data, f"construct {_spell_type(target)}", copies=Copies())
    # Read before the defaults are laid, which are the class's text, and once the locals,
    # which nothing builds, are out.
    read = unescape_data(_strip_locals(data, target_r), keep=_computed_text)
    laid = lay_defaults(target_r, read, for_resolution=False).data
    return _construct_resolved(target_r, _strip_locals(laid, target_r))


@overload
def load[T](target: type[T], **opts: Unpack[MergeOptions]) -> T: ...
@overload
def load(target: object, **opts: Unpack[MergeOptions]) -> Any: ...
def load[T](target: type[T] | TypeAliasType | UnionType, **opts: Unpack[MergeOptions]) -> T:
    """Merge configuration from all sources and construct the target type.

    Convenience wrapper for ``merge()`` + ``build()``. For more control —
    e.g. to inspect or save the raw merged dict — call those directly.
    See ``merge()`` for source priority and config file loading order.

    Args:
        target: The dataclass type (or scalar type) to load configuration into.
        **opts: The sources to read and how to read them; see :class:`MergeOptions`.

    Returns:
        An instance of the target type populated with the merged configuration.

    Raises:
        MissingFieldError: If a required field is not provided by any source.
        TypeCoercionError: If a value cannot be coerced to the target type.
        InvalidConfigFileError: If a config file cannot be loaded, nests deeper than 64 levels
            from the configuration root, holds itself, or takes the configuration past 100 000
            copied positions.
        UnknownArgumentError: If an unrecognized CLI argument is encountered.
        ConfargError: If a flag or a variable writes deeper than 64 levels, or what the
            expressions resolve to nests deeper.
        AmbiguousUnionError: If a Union cannot be disambiguated.
        CircularReferenceError: If expression references form a cycle.
        UnsafeExpressionError: If an expression contains disallowed constructs, or a reference takes the
            configuration past 100 000 copied positions.
        MissingReferenceError: If an expression references a field that does not exist.
        ExpressionEvalError: If an expression fails at runtime.
    """
    options = _resolve_options("load", opts)
    reads = Reads()  # one configuration: its merge and its build share the budget
    merged = _merge(target, options, reads)
    return _build_for_cli(target, merged, _cli_prefix(options), reads.copies)


def dump(
    value: Any,
    *,
    tag_policy: TagPolicy = "auto",
    native_types: Iterable[type] = (),
) -> dict[str, Any]:
    """Serialize a dataclass or plain-class instance to a config-compatible plain dict.

    The dump records the state the instance holds, not how it was produced:
    ``${...}`` expressions are written as their resolved values, and a value a ``call:``
    spec computed is written as that value, not as the call. A dataclass is written as the
    fields it stores, a field computed in ``__post_init__`` (``field(init=False)``)
    included and an ``InitVar`` left out, so such a dump records what the program ran with
    but does not load back as it stands. A plain class is written as its ``__init__``
    parameters, each read from the same-named attribute, property or slot the instance
    holds. To save a configuration as written, with its expressions and its ``call:``
    specs, pass the dict returned by ``merge()`` to ``dump_file()`` instead.

    The dict is a configuration, which ``build()`` and ``load()`` resolve: text the instance
    holds that spells ``${...}`` is written escaped, ``"${x}"`` as ``"$${x}"``, so it reads
    back as that text rather than as an expression, through ``from_dict()`` too. A dict key
    is written as it stands, since resolution reads no key.

    A value its field's type does not hold — ``None`` in a field that is not optional, an
    instance of an unrelated class — is written as an ``Any`` field holds it, with a
    ``ConfargWarning``, since it will not load back.

    A value of a registered leaf type — a ``Path``, a ``Decimal``, a ``date`` — is written as
    the text its type reads back, so the dict is ready for any writer, JSON's included.
    *native_types* keeps the values of the types it names as the objects they are, for a
    writer that holds them: ``confarg.dump(cfg, native_types=confarg.YAML_NATIVE_TYPES)``
    leaves each ``date`` and ``datetime`` a date. A value matches by its own type, so
    ``(date,)`` keeps a ``date`` and still writes a ``datetime`` as text; a datetime whose UTC
    offset has seconds, which no writer reads back, is always written as text.

    Each leaf is read back as its field's type reads it, which runs each registered coercion.
    A subclass of a registered leaf that is not registered itself, and a registered dataclass
    or plain class whose text does not read back, is written as its ``class`` key beside its
    fields when that reads back as it. A leaf that still does not read back as an equal value,
    such as ``True`` in an ``int`` field, is written with a ``ConfargWarning`` saying what comes
    back.

    Args:
        value: A dataclass or plain-class instance.
        tag_policy: ``"auto"`` (tag only when needed) or ``"always"`` (tag every union member).
        native_types: Registered leaf types written as the objects they are, not as text.

    Returns:
        A plain dict representation.

    Raises:
        TypeError: If value is not a dataclass or plain-class instance, or *native_types*
            names a type that is no registered leaf type.
        ConfargError: If the instance does not hold a field or a parameter it is dumped from,
            nests deeper than 64 levels, or holds itself.
    """
    if isinstance(value, dict):
        msg = (
            "dump() takes a dataclass or plain-class instance, not a dict."
            " To write a raw config dict to a file, use dump_file() directly."
        )
        raise TypeError(msg)
    if isinstance(value, type) or _type_kind(type(value)) is not _TypeKind.STRUCT:
        msg = f"Expected a dataclass or plain-class instance, got {type(value).__name__}"
        raise TypeError(msg)
    options = _DumpOptions(tag_policy, _check_native_types(native_types), f"dump {type(value).__name__}")
    # Escaped once the whole dump is written: what it reads back while writing is the text itself.
    return escape_data(_serialize(type(value), value, (), options))


def dump_file(
    value: Any,
    path: str | Path,
    *,
    tag_policy: TagPolicy = "auto",
    native_types: Iterable[type] | None = None,
) -> None:
    """Serialize and write to a config file.

    Accepts a dataclass or plain-class instance or a raw config dict (e.g. from ``merge()``
    or ``resolve()``). A dict is written as it stands, so the dict ``merge()``
    returns keeps its ``${...}`` expressions and ``call:`` specs, and the one ``resolve()``
    returns its escaped text; an instance is written as ``dump()`` serializes it, as the
    values it holds. The output
    format is determined by the file extension (.toml, .yaml, .yml, .json).

    A value of a registered leaf type is written as its text, except for the types the
    format holds natively: a YAML or a TOML file writes a ``date`` and a ``datetime`` as its
    own dates (``confarg.YAML_NATIVE_TYPES``, ``confarg.TOML_NATIVE_TYPES``), a JSON file
    none. *native_types* replaces that set, as :func:`dump`'s does.

    A TOML or a JSON file writes a dict key that is no string as its text, ``1`` as ``"1"`` and
    a date as its ISO text, which a typed dict reads back as the key it was. What the format
    does not hold is refused before the file is opened, which is then left as it was: an
    object no configuration spells, a ``None`` in TOML, which has no null, a key with no text,
    such as a tuple, or two keys of one dict written as the same text, ``1`` and ``"1"``.

    Args:
        value: A dataclass or plain-class instance, or a raw config dict.
        path: Path to the output file.
        tag_policy: ``"auto"`` or ``"always"``.
        native_types: Registered leaf types written as the objects they are; None for the
            set the format holds natively.

    Raises:
        TypeError: If value is not a dataclass or plain-class instance, or a dict, or
            *native_types* names a type that is no registered leaf type.
        InvalidConfigFileError: If the format is unsupported or the required library is not installed.
        ConfargError: If *value* holds a value or a key the format does not hold, nests deeper
            than 64 levels or holds itself, or :func:`dump` refuses it.
    """
    native = _native_types_of(Path(path)) if native_types is None else _check_native_types(native_types)
    if isinstance(value, dict):
        refuse_overflow(value, f"write {path}")
        _dump_file(_serialize_untyped(value, native), Path(path))
    else:
        _dump_file(dump(value, tag_policy=tag_policy, native_types=native), Path(path))
