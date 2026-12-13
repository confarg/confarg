# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Dynamic tab-completion support for argparse integration."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import argparse

from confarg import _defaults
from confarg._tags import _partial_config_from_argv, _tag_named_struct, collect_tags
from confarg._types import (
    _is_callable,
    _is_dict,
    _is_singleton_literal,
    _is_struct,
    _resolve_struct,
    _resolve_type,
    _struct_defaults,
    _union_args_no_none,
    _unwrap_optional,
)
from confarg.cli._build import (
    _build_class_key_spec,
    _build_leaf_spec,
    _callable_argument_targets,
    _collect_callable_field_specs,
    _Descent,
    _holds_a_callable,
    _opener_specs,
    _whole_value_spec,
)
from confarg.cli._prefix import PREFIX_ATTR, in_prefix, strip_argv_prefix
from confarg.cli._spec import FlagSpec, _build_help, _get_field_docstrings, _struct_doc
from confarg.cli.argparse._register import load_flags_into_parser

_log = logging.getLogger(__name__)


@dataclass
class _WalkCtx:
    """Shared state threaded through recursive completion-walk calls."""

    parser: argparse.ArgumentParser
    existing_dests: set[str] = field(default_factory=set)


def _extend_walk_field(  # noqa: PLR0913, PLR0917, C901
    name: str,
    raw_type: Any,
    flag: str,
    core: Any,
    ctx: _WalkCtx,
    docstrings: dict[str, str],
    defaults: dict[str, Any],
    descent: _Descent,
    *,
    concrete: bool,
    group: str | None,
    group_description: str,
) -> list[FlagSpec]:
    """Build FlagSpecs for one field of a struct type during the completion walk.

    Mirrors :func:`confarg.cli._build._specs_for_field` but produces only the
    flags completion needs for a concrete union variant: the whole-value flag,
    the class key (without recursing into sibling variants), callable openers,
    and plain leaves.  Singleton literal fields are skipped when *concrete* is
    set — the class is already selected, so their value is determined.

    A struct already on *descent*'s path keeps its whole-value flag and gets none of its members',
    as in the static walk, which is asked through :meth:`_Descent.into`.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered
    """
    specs: list[FlagSpec] = []

    if core is None:
        dest = f"{flag}.{_defaults.CLASS_KEY}"
        if dest not in ctx.existing_dests:
            resolved = _resolve_type(raw_type)
            non_none = _union_args_no_none(resolved)
            concrete_variants = [_resolve_type(v) for v in non_none if _is_struct(_resolve_type(v))]
            if flag not in ctx.existing_dests:
                specs.append(
                    _whole_value_spec(
                        flag,
                        resolved,
                        _build_help(name, raw_type, docstrings, defaults, flag=flag),
                        group,
                        group_description,
                    ),
                )
                ctx.existing_dests.add(flag)
            specs.append(
                _build_class_key_spec(
                    flag,
                    concrete_variants,
                    group,
                    group_description,
                    callable_class=_holds_a_callable(resolved),
                ),
            )
            ctx.existing_dests.add(dest)
            specs.extend(_unseen_openers(flag, resolved, ctx, group, group_description))
        return specs

    if concrete and _is_singleton_literal(core):
        return specs  # class already selected — singleton value is determined by the class

    if _is_callable(core):
        if flag not in ctx.existing_dests:
            help_text = _build_help(name, raw_type, docstrings, defaults, flag=flag)
            specs.append(_build_leaf_spec(flag, raw_type, core, help_text, group, group_description))
            ctx.existing_dests.add(flag)
        specs.extend(_unseen_openers(flag, _resolve_type(raw_type), ctx, group, group_description))
        return specs

    if _is_struct(core):
        if flag not in ctx.existing_dests:
            specs.append(
                _whole_value_spec(
                    flag,
                    _resolve_type(raw_type),
                    _build_help(name, raw_type, docstrings, defaults, flag=flag),
                    group,
                    group_description,
                ),
            )
            ctx.existing_dests.add(flag)
        below = descent.into(flag, [_resolve_type(raw_type)])
        if below is not None:
            specs.extend(
                _extend_walk_specs(
                    core,
                    ctx,
                    flag,
                    below,
                    concrete=concrete,
                    group=flag,
                    group_description=_struct_doc(core),
                ),
            )
        return specs

    if _is_dict(core):
        # No statically known keys, so the bare whole-value flag is all completion can offer.
        if flag not in ctx.existing_dests:
            specs.append(
                _whole_value_spec(
                    flag,
                    _resolve_type(raw_type),
                    _build_help(name, raw_type, docstrings, defaults, flag=flag),
                    group,
                    group_description,
                ),
            )
            ctx.existing_dests.add(flag)
        return specs

    if flag not in ctx.existing_dests:
        help_text = _build_help(name, raw_type, docstrings, defaults, flag=flag)
        specs.append(_build_leaf_spec(flag, raw_type, core, help_text, group, group_description))
        ctx.existing_dests.add(flag)
    return specs


def _unseen_openers(
    flag: str,
    tp: Any,
    ctx: _WalkCtx,
    group: str | None,
    group_description: str,
) -> list[FlagSpec]:
    """Return the opener flags of the node at *flag* the parser does not hold yet, now marked as held."""
    openers = [s for s in _opener_specs(flag, tp, group, group_description) if s.name not in ctx.existing_dests]
    ctx.existing_dests.update(s.name for s in openers)
    return openers


def _extend_walk_specs(  # noqa: PLR0913
    target: Any,
    ctx: _WalkCtx,
    prefix: str,
    descent: _Descent | None = None,
    *,
    concrete: bool = False,
    group: str | None = None,
    group_description: str = "",
) -> list[FlagSpec]:
    """Build FlagSpecs for all fields of a struct type during the completion walk.

    *descent* is where the walk stands; ``None`` starts it at *target*, as a root call does.
    """
    if descent is None:
        descent = _Descent().entering([target])
    setup = _resolve_struct(target)
    if setup is None:
        return []
    tp, flds, hints = setup

    docstrings = _get_field_docstrings(tp)
    defaults = _struct_defaults(tp)

    specs: list[FlagSpec] = []
    for name in flds:
        if name == _defaults.CLASS_KEY:
            continue
        raw_type = hints.get(name, Any)
        flag = f"{prefix}.{name}" if prefix else name
        core = _unwrap_optional(_resolve_type(raw_type))
        specs.extend(
            _extend_walk_field(
                name,
                raw_type,
                flag,
                core,
                ctx,
                docstrings,
                defaults,
                descent,
                concrete=concrete,
                group=group,
                group_description=group_description,
            ),
        )
    return specs


def _extend_walk(  # noqa: PLR0913  # the ignored group_target is kept for callers
    target: Any,
    ctx: _WalkCtx,
    group_target: argparse.ArgumentParser | argparse._ArgumentGroup,  # noqa: ARG001  # kept for callers
    prefix: str,
    descent: _Descent | None = None,
    *,
    concrete: bool = False,
) -> None:
    """Build FlagSpecs for the fields of *target* and register them on the parser.

    Group placement is driven by ``spec.group`` (consumed by
    :func:`load_flags_into_parser`), not by *group_target*, which is kept only
    for callers that predate the FlagSpec refactor.
    *descent* is where the walk stands, as for :func:`_extend_walk_specs`.
    """
    specs = _extend_walk_specs(target, ctx, prefix, descent, concrete=concrete)
    load_flags_into_parser(specs, ctx.parser)


def _pre_extend_parser_for_completion(
    parser: argparse.ArgumentParser,
    target: Any,
    config_flag: str,
    argv: list[str],
) -> None:
    """Extend parser with variant-specific flags for any union fields whose class tag is known.

    Reads class tags from config files listed in argv and from explicit --<field>.class argv
    tokens, then imports each resolved class and registers its fields onto the parser.
    All errors are silently swallowed — this must never crash a completion invocation.

    A ``cli_prefix`` recorded by :func:`~confarg.cli.argparse.populate_parser` is stripped
    from argv before the scans (whose dotted paths resolve against *target*) and put back
    on the field paths, so the flags land under the same namespace as the static ones.
    """
    try:  # noqa: PLW0717  # best-effort: any failure degrades silently
        cli_prefix = parser.get_default(PREFIX_ATTR) or ""
        argv = strip_argv_prefix(argv, cli_prefix)
        config_dict = _partial_config_from_argv(argv, config_flag) if config_flag else {}
        # argv wins over config, and a tag counts only where it selects a class, as for the import.
        tags = collect_tags(argv, target, config_flag=config_flag, below=config_dict)
        all_tags = [(in_prefix(flag, cli_prefix), tag) for flag, paths in tags.items() for tag in paths]

        walk_ctx = _WalkCtx(parser=parser, existing_dests={a.dest for a in parser._actions})

        for field_prefix, class_path in all_tags:
            try:
                cls = _tag_named_struct(class_path)
                if cls is None:
                    _log.debug("dynamic union flags: %r names no importable struct", class_path)
                    continue
                _extend_walk(cls, walk_ctx, parser, field_prefix, _Descent().entering([target, cls]), concrete=True)
            except Exception:  # noqa: BLE001 — completion must never crash; any import/argparse failure is non-fatal
                _log.debug("dynamic union flags: skipping %r", class_path, exc_info=True)
                continue

        for field_flag, target_path, mode, grouped in _callable_argument_targets(
            target,
            argv,
            config_dict,
            config_flag,
        ):
            try:
                argument_specs = _collect_callable_field_specs(
                    in_prefix(field_flag, cli_prefix),
                    target_path,
                    mode,
                    walk_ctx.existing_dests,
                    grouped=grouped,
                )
                load_flags_into_parser(argument_specs, parser)
            except Exception:  # noqa: BLE001 — completion must never crash
                _log.debug("callable argument flags: skipping %r", target_path, exc_info=True)
                continue

    except Exception:  # noqa: BLE001 — completion must never crash; failure here silently degrades suggestions
        _log.debug("extend_completion_parser failed", exc_info=True)


def setup_completion(
    parser: argparse.ArgumentParser,
    target: Any,
    *,
    config_flag: str = _defaults.CONFIG_FLAG,
    argv: list[str] | None = None,
) -> None:
    """Enable tab-completion for the parser.

    Must be called after :func:`~confarg.cli.argparse.populate_parser` and before
    ``parser.parse_args()``.  Requires the ``argcomplete`` package::

        pip install confarg[completion]

    Also requires one-time shell setup::

        eval "$(register-python-argcomplete <your-script>)"

    When a union field's concrete class is determinable — either from a
    ``--config`` file listed in the current command line or from a
    ``--<field>.class`` flag — this function extends the parser with that
    class's fields so the shell can offer them as completions.

    In a normal (non-completion) run ``argcomplete.autocomplete`` returns
    immediately, making this call a no-op with negligible overhead.

    Args:
        parser: The :class:`~argparse.ArgumentParser` previously populated by
            :func:`~confarg.cli.argparse.populate_parser`.
        target: The top-level dataclass type (same as passed to
            :func:`~confarg.cli.argparse.populate_parser`).
        config_flag: Config file flag name (default ``"config"``).
        argv: CLI argument list.  Defaults to ``sys.argv[1:]``.

    Raises:
        ImportError: If ``argcomplete`` is not installed.
    """
    try:
        import argcomplete  # noqa: PLC0415
    except ImportError:
        msg = "Tab-completion requires 'argcomplete'. Install with: pip install confarg[completion]"
        raise ImportError(msg) from None

    if argv is None:
        argv = sys.argv[1:]

    _pre_extend_parser_for_completion(parser, target, config_flag, argv)
    argcomplete.autocomplete(parser)
