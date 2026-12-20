# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""cyclopts-specific flag loading: load_flags_into_app and populate_app."""

from __future__ import annotations

import inspect
from keyword import iskeyword
from typing import TYPE_CHECKING, Annotated, Any, Literal, Unpack

from cyclopts import Group
from cyclopts import Parameter as CycloptsParam
from cyclopts import convert as cyclopts_convert
from cyclopts.core import DEFAULT_FORMAT

if TYPE_CHECKING:
    from collections.abc import Callable

    import cyclopts

    from confarg._defaults import MergeOptions
    from confarg.cli._spec import FlagSpec

from confarg._dictexpr._expressions import contains_expression
from confarg.cli._build import bound_counts, registered_flags
from confarg.cli._markup import help_escape
from confarg.cli._prefix import PREFIX_ATTR
from confarg.cli._sources import (
    REGISTRATION_ATTR,
    Registration,
    host_binds,
    refuse_a_second_target,
    registration_inputs,
)

# What confarg registered on each app, keyed by id(app): an App is unhashable (attrs frozen).
_app_meta: dict[int, dict[str, Any]] = {}


def _make_literal(choices: list[str]) -> Any:
    """Build ``Literal[c1, c2, ...]`` from *choices*: a subscript of several items passes a tuple too."""
    return Literal[tuple(choices)]  # ty: ignore[invalid-type-form]  # dynamic Literal construction at runtime; equivalent to Literal[c1, c2, ...]


def _expression_tolerant_convert(type_: Any, tokens: Any) -> Any:
    """Convert choice tokens, passing unresolved ``${...}`` expressions through untouched.

    Installed as the parameter's ``converter``, the ``Literal`` annotation kept for help
    (``[choices: a, b]``). Any other token goes to :func:`cyclopts.convert`, so a value out of
    the domain fails with cyclopts' own error. ``build()`` validates the resolved expression.

    Dev Notes:
        docs-dev/architecture/cli-adapters/parity.md#expression-tolerant-choice-gates
    """
    if any(contains_expression(t.value) for t in tokens):
        return tokens[0].value if len(tokens) == 1 else [t.value for t in tokens]
    return cyclopts_convert(type_, tokens)


class _ExpressionTolerantPydantic:
    """``Annotated`` metadata passing an unresolved ``${...}`` value through pydantic's check.

    cyclopts re-validates every converted value against the annotation through pydantic
    whenever ``pydantic`` is imported. This object implements pydantic's
    ``__get_pydantic_core_schema__`` hook, which pydantic calls only when loaded, so confarg
    imports nothing from it. Any other value is validated as the annotation says.

    Dev Notes:
        docs-dev/architecture/cli-adapters/parity.md#expression-tolerant-choice-gates
    """

    def __get_pydantic_core_schema__(self, source: Any, handler: Callable[[Any], Any]) -> Any:
        """Wrap the schema pydantic builds for *source* with the expression bypass."""
        from pydantic_core import core_schema  # noqa: PLC0415  # pydantic is loaded whenever this runs, and only then

        def validate(value: Any, validate_inner: Callable[[Any], Any]) -> Any:
            return value if contains_expression(value) else validate_inner(value)

        return core_schema.no_info_wrap_validator_function(validate, handler(source))


def _escape_char(c: str) -> str:
    """Spell *c* as an escape of :func:`_pyname`: ``_`` doubled, any other character ``_<hex>_``."""
    return "__" if c == "_" else f"_{ord(c):x}_"


def _pyname(name: str) -> str:
    """Map a CLI flag name to a valid Python identifier, distinct names to distinct ones.

    ASCII letters and digits are kept and every other character is escaped, ``_`` included; a
    leading digit and the first letter of a keyword are escaped too. The name map restores the
    CLI name.

    Dev Notes:
        docs-dev/architecture/cli-adapters/framework-specifics.md#cyclopts-parameter-names
    """
    out = "".join(c if c.isascii() and c.isalnum() else _escape_char(c) for c in name)
    if out[:1].isdigit() or iskeyword(out):
        out = _escape_char(out[0]) + out[1:]
    return out


def _option_name(name: str) -> str:
    """Spell the CLI flag *name* as the cyclopts ``Parameter`` name that registers it as typed.

    Cyclopts reads a trailing ``*`` as its own flattening syntax and strips one, with the dots
    before it, so a name ending in ``*`` gets one more for cyclopts to strip.

    Dev Notes:
        docs-dev/architecture/cli-adapters/framework-specifics.md#cyclopts-parameter-names
    """
    return f"--{name}*" if name.endswith("*") else f"--{name}"


def bound_count(spec: FlagSpec) -> int | None:
    """Return how many tokens cyclopts binds to one occurrence of *spec*'s flag; ``None`` for a run.

    Read off the parameter :func:`_spec_to_inspect_param` registers: a ``consume_multiple`` run
    takes every token up to the next flag, after an ``=`` value as after a space.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    if spec.value_less:
        return 0
    if spec.takes_a_run or spec.whole_value:
        return None
    return spec.nargs if isinstance(spec.nargs, int) else 1


def _spec_to_inspect_param(  # noqa: C901, PLR0912  # one branch per nargs shape (flag / choices / multi / one token), plus the hidden flag
    spec: FlagSpec,
    help_escape: Callable[[str], str] | None = None,
    groups: dict[str, Group] | None = None,
) -> inspect.Parameter:
    """Convert one FlagSpec to a keyword-only inspect.Parameter.

    *help_escape* turns plain text into the app's help format, for what confarg writes into the
    help: the spec's note and the metavar in front of it. *groups* holds the cyclopts group of
    each group name already met, so specs sharing a name share one group: cyclopts refuses two
    groups of one name, which two subclasses declaring a struct field of the same name give.
    """
    escape = help_escape or str
    py_name = _pyname(spec.name)

    param_kwargs: dict[str, Any] = {
        "name": _option_name(spec.name),
        "required": False,
        "show_default": False,
        # No --no-* (bool) or --empty-* (iterable) negative flag: confarg reads every value.
        "negative": (),
    }
    if spec.hidden:
        # A hidden flag is accepted but kept out of --help.
        param_kwargs["show"] = False

    if spec.value_less:
        # A value-less flag (a delete, --field.N-) is a boolean switch.
        if help_text := spec.rendered_help(help_escape):
            param_kwargs["help"] = help_text
        # A delete repeated is the same delete, which the merge reads off argv, so cyclopts may
        # keep only the last occurrence
        # (docs-dev/architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity).
        param_kwargs["allow_repeating"] = True
        cyclopts_param = CycloptsParam(**param_kwargs)
        return inspect.Parameter(
            name=py_name,
            kind=inspect.Parameter.KEYWORD_ONLY,
            default=False,
            annotation=Annotated[bool, cyclopts_param],
        )

    # The annotation shapes the tokens cyclopts binds; confarg coerces the values.
    if spec.choices:
        inner: Any = _make_literal(spec.choices)
        # An expression token bypasses cyclopts' Literal check; help still renders "[choices: a, b]".
        param_kwargs["converter"] = _expression_tolerant_convert
    elif spec.takes_a_run or isinstance(spec.nargs, int):
        inner = list[str]
    else:
        inner = str

    annotation_type = inner | None

    # Cyclopts has no `metavar`, so the type name heads the help: "(INT) (default: 8080)".
    help_parts: list[str] = []
    if spec.metavar and not spec.choices:
        help_parts.append(escape(f"({spec.metavar})"))
    if help_text := spec.rendered_help(help_escape):
        help_parts.append(help_text)
    if help_parts:
        param_kwargs["help"] = " ".join(help_parts)
    if spec.takes_a_run or spec.whole_value:
        # `whole_value`: consume_multiple accepts the positions and the one whole-value token,
        # where n_tokens would fix the count and refuse the latter
        # (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags). What a
        # repeat means is read off argv by vanilla's loop, not off what cyclopts binds.
        param_kwargs["consume_multiple"] = True
    elif isinstance(spec.nargs, int):
        param_kwargs["n_tokens"] = spec.nargs
    else:
        # A one-token flag repeated is the last occurrence's write, which vanilla's loop
        # reads off argv, so cyclopts may keep only the last occurrence too
        # (docs-dev/architecture/cli-adapters/framework-specifics.md#cyclopts-repeated-one-token-flags).
        param_kwargs["allow_repeating"] = True
    if spec.group:
        groups = {} if groups is None else groups
        if spec.group not in groups:
            groups[spec.group] = Group(name=spec.group, help=spec.group_description)
        param_kwargs["group"] = groups[spec.group]

    cyclopts_param = CycloptsParam(**param_kwargs)
    annotated = (
        # The converter's bypass alone does not survive pydantic's re-validation of its result.
        Annotated[annotation_type, cyclopts_param, _ExpressionTolerantPydantic()]
        if spec.choices
        else Annotated[annotation_type, cyclopts_param]
    )

    return inspect.Parameter(
        name=py_name,
        kind=inspect.Parameter.KEYWORD_ONLY,
        default=None,
        annotation=annotated,
    )


def load_flags_into_app(
    flags: list[FlagSpec],
    app: cyclopts.App,
) -> None:
    """Register a list of :class:`~confarg.cli.FlagSpec` objects on a cyclopts :class:`~cyclopts.App`.

    cyclopts reads parameters off a signature, so this registers a function whose
    :class:`inspect.Signature` holds every flag as ``app.default()``. The function, the
    ``{py_identifier: dotted_cli_name}`` name map and the flags whose bare occurrence is
    dropped or refused are recorded in ``_app_meta``, where :func:`merge_app` reads them.

    Args:
        flags: The specs to register, typically from :func:`~confarg.cli.build_static_flags`.
        app: The cyclopts :class:`~cyclopts.App` to populate.
    """
    params: list[inspect.Parameter] = []
    name_map: dict[str, str] = {}
    # The format the app renders its help in; one set only on a parent app is not seen.
    escape = help_escape(app.help_format or DEFAULT_FORMAT)
    groups: dict[str, Group] = {}

    for spec in flags:
        param = _spec_to_inspect_param(spec, escape, groups)
        if param.name in name_map:
            # The same flag twice, static and dynamic: the first wins, as in every loader.
            continue
        params.append(param)
        name_map[param.name] = spec.name

    def __confarg_command__(**kwargs: Any) -> dict[str, Any]:
        return {k: v for k, v in kwargs.items() if v is not None}

    __confarg_command__.__signature__ = inspect.Signature(  # ty: ignore[unresolved-attribute]  # __signature__ is a valid dunder for inspect
        params,
        return_annotation=dict,
    )

    previous = _app_meta.get(id(app), {}).get("command")
    if previous is not None and app.default_command is previous:
        # confarg's own command, registered again: replaced, never the host's.
        app.default_command = None
    app.default(__confarg_command__)
    # app_ref keeps the app alive, so no other App takes its id.
    _app_meta[id(app)] = {
        "app_ref": app,
        "command": __confarg_command__,
        "name_map": name_map,
        # merge_app drops these flags' bare occurrences before cyclopts parses
        # (docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare).
        "stands_bare": {spec.name for spec in flags if spec.stands_bare},
        # and refuses these ones' bare occurrence before cyclopts parses
        # (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags).
        "refuses_bare": {spec.name: spec.bare_refusal() for spec in flags if spec.refuses_bare},
    }


def populate_app(
    target: object,
    app: cyclopts.App,
    *,
    config_subkeys: bool = True,
    **opts: Unpack[MergeOptions],
) -> None:
    """Register fields of a dataclass type as options on a cyclopts :class:`~cyclopts.App`.

    The options, a ``--<config_flag>`` one for config files included, are loaded with
    :func:`load_flags_into_app`; :func:`from_app` then parses and constructs the target.

    Args:
        target: The dataclass type whose fields to register.
        app: The cyclopts :class:`~cyclopts.App` to populate.
        config_subkeys: Whether to register ``--<config_flag>.<path>`` options
            for every mount point of the target, at any depth (default
            ``True``).
        **opts: The sources the options are typed by and how to read them, as for
            :func:`confarg.load`; see :class:`confarg.MergeOptions`. They are recorded
            against the app, so :func:`merge_app` / :func:`from_app` reuse them, and
            refuse one passed to them that differs: cyclopts splits the command line by
            the types they give the options. The classes ``files``, the environment and
            the ``--config`` files name type the options below the nodes they name.
            ``argv`` is scanned to register the argv-derived dynamic parameters:
            ``--<field>.<param>`` for a callable spec, ``--<config_flag>.<subpath>[+]``
            mounts, list-index / append / delete / dict-subkey patches; it defaults to
            ``sys.argv[1:]``. ``cli_prefix`` is the namespace every confarg option lives
            under, so ``--<prefix>.<field>`` stays distinguishable from the host
            application's own; a non-struct (scalar) target is registered as the bare
            ``--<prefix>`` option, and has no CLI spelling without a prefix.
            ``config_flag`` names the config-file option (``""`` registers none).
    """
    refuse_a_second_target(_app_meta.get(id(app), {}).get(REGISTRATION_ATTR), target, "app")
    options, below, sources = registration_inputs(target, "populate_app", opts, binds=host_binds({}, bound_count))
    cli_prefix = options.cli_prefix or ""
    flags = registered_flags(target, options, below, config_subkeys=config_subkeys)
    load_flags_into_app(flags, app)
    # load_flags_into_app has just created this entry; merge_app, handed the same App, reads
    # the prefix and what registration read from it.
    _app_meta[id(app)][PREFIX_ATTR] = cli_prefix
    _app_meta[id(app)][REGISTRATION_ATTR] = Registration(sources, bound_counts(flags, cli_prefix, bound_count), target)
