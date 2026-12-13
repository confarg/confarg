# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Build lists of FlagSpec from dataclass type information, for every CLI adapter.

Must not import argparse (it is shared by all adapters) and imports ``_parse_cli``
inside functions only.

Dev Notes:
    docs-dev/architecture/cli-adapters/flag-model.md#framework-neutral-flag-model
    docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
"""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import inspect
import logging
import operator
import re
import warnings
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from confarg._merge import MergeDict

from confarg import _defaults
from confarg._callable import (
    OPENERS,
    _argument_members,
    _instance_method_owner,
    _target_signature,
    spec_opener,
    target_parameter_types,
    yielded_callable_path,
)
from confarg._cast import SCALAR_CAST_TYPES, holds_the_cast
from confarg._conformance import is_protocol
from confarg._import import _import_dotted, dotted_name
from confarg._naming import named_variant, tag_named_class
from confarg._tags import (
    _partial_config_from_argv,
    argv_document_positions,
    argv_key_values,
    config_positions,
    import_tagged_classes,
)
from confarg._types import (
    RootKind,
    _allows_none,
    _base_declares_path,
    _class_of,
    _demands_tag,
    _direct_struct_subclasses,
    _elem_type,
    _fixed_seq_types,
    _init_defaults,
    _init_fields,
    _is_bool,
    _is_callable,
    _is_dict,
    _is_enum,
    _is_flag,
    _is_literal,
    _is_namedtuple,
    _is_struct,
    _is_tuple,
    _is_type_ref,
    _is_union,
    _is_varlen_collection,
    _literal_values,
    _namedtuple_defaults,
    _namedtuple_fields,
    _position_spellings,
    _registered_class,
    _resolve_struct,
    _resolve_type,
    _root_kind,
    _spell_type,
    _struct_defaults,
    _struct_subclasses,
    _union_args_no_none,
    _union_branches,
    _union_has_seq_variant,
    _unwrap_optional,
)
from confarg.cli._prefix import apply_prefix, in_prefix, strip_argv_prefix
from confarg.cli._spec import FlagSpec, HelpParts, _build_help, _get_field_docstrings, _get_field_meta, _struct_doc
from confarg.exceptions import ConfargWarning, SymbolImportError
from confarg.typedload._coerce import (
    _NONE_TOKENS,
    _enum_choices,
    _enum_member_spellings,
    _is_coercible_leaf,
    _is_registered_leaf,
    _type_kind,
    _TypeKind,
)
from confarg.typedload._construct import _is_typed_call, _reads_specs, opener_reader


def _scalar_cast_types_in_union(resolved: Any) -> list[type]:
    """Return the scalar cast types the union holds, to offer as explicit cast flags.

    A cast is admitted only where the field's type holds it, so a multi-variant
    union offers exactly the scalars it holds -- its own scalar variants, or all of
    them beside ``Any``: the flags disambiguate the stealing among them, and
    registration and vanilla's parse agree because both ask the one admission rule
    (BUG-94). A cast word a variant reads as a member -- a struct's field (BUG-342), a
    dict's key (BUG-344) -- is that member, as :func:`~confarg._parse_cli.detect_force_cast`
    reads it, so it is no cast offered.

    Dev Notes:
        docs-dev/architecture/cli-adapters/union-inheritance-and-cast-flags.md#union-inheritance-and-cast-flags
        docs-dev/architecture/design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds
        docs-dev/architecture/cli-parsing/casts-and-reserved-words.md#real-field-wins
    """
    from confarg._parse_cli import _segment_names_real_field  # noqa: PLC0415  # import cycle

    return [
        t
        for name, t in SCALAR_CAST_TYPES.items()
        if holds_the_cast(resolved, t) and not _segment_names_real_field(resolved, name)
    ]


def _literal_cli_choices(vals: tuple[Any, ...]) -> list[str] | None:
    """Return every token a Literal's members are read from; None if a member's tokens are open-ended.

    An ``Enum`` member is read from its repr, its names and its value, as
    :func:`~confarg.typedload._coerce._match_literal_member` reads it; a ``Flag`` member from
    any spelling of its value (``R|W``, ``0x3``), which no list holds.

    Dev Notes:
        docs-dev/architecture/cli-adapters/parity.md#a-choice-gate-admits-every-member-construction-reads
    """
    choices: list[str] = []
    for v in vals:
        if v is None:
            choices.extend(sorted(_NONE_TOKENS))
        elif isinstance(v, enum.Flag):
            return None
        elif isinstance(v, enum.Enum):
            choices.extend([str(v), *_enum_member_spellings(v)])
        else:
            choices.append(str(v))
    return list(dict.fromkeys(choices))


def _with_none_words(choices: list[str] | None, none_words: list[str]) -> list[str] | None:
    """Return *choices* followed by the *none_words* it does not hold yet; None, no gate, stays None."""
    return None if choices is None else list(dict.fromkeys([*choices, *none_words]))


def _flag_completer(tp: type[enum.Flag], none_words: list[str]) -> Callable[[str], list[str]]:
    """Return the completer of a ``Flag`` flag: a member name for the part after the last ``|``.

    A name the value already holds is not offered again; a none word completes a value alone.
    """

    def complete(prefix: str) -> list[str]:
        head, sep, part = prefix.rpartition("|")
        taken = set(head.split("|")) if sep else set()
        words = [*tp.__members__, *([] if sep else none_words)]
        return [f"{head}{sep}{w}" for w in words if w.startswith(part) and w not in taken]

    return complete


def _merge_or_append_spec(result: list[FlagSpec], by_name: dict[str, FlagSpec], spec: FlagSpec) -> None:
    """Append ``spec`` to ``result``, or merge its ``choices`` into a same-named earlier spec.

    Union variants can each contribute a ``FlagSpec`` for the same field (e.g.
    ``type: Literal["mariadb"]`` vs ``Literal["postgres"]``). When both the existing and
    new spec carry ``choices``, union them (order-preserving); when either takes any value, so
    does the merged spec, or a host would refuse what the other variant reads.

    Dev Notes:
        docs-dev/architecture/cli-adapters/parity.md#a-choice-gate-admits-every-member-construction-reads
    """
    existing = by_name.get(spec.name)
    if existing is None:
        result.append(spec)
        by_name[spec.name] = spec
        return
    if existing.choices is not None and spec.choices is not None:
        existing.choices.extend(c for c in spec.choices if c not in existing.choices)
    else:
        existing.choices = None


def _takes_multi_tokens(tp: Any) -> bool:
    """Return whether a flag for a field of type *tp* consumes tokens until the next flag.

    The two families vanilla's :func:`~confarg._parse_cli._consume_collection_or_scalar`
    consumes greedily for, and the two it is therefore content with no token at all in: a
    varlen collection, and a union with a sequence variant.  Asked of a *resolved* type, so
    ``list[str] | None`` answers through its union.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    return _is_varlen_collection(tp) or _union_has_seq_variant(tp)


class _Arity(enum.IntEnum):
    """A flag's token count, ranked so the widest is the greatest."""

    #: One token.
    ONE_TOKEN = 0
    #: One token per position of a fixed-length type, or one whole value.
    FIXED_COUNT = 1
    #: Every token up to the next flag.
    RUN = 2


def _arity(tp: Any) -> _Arity:
    """Return how many tokens vanilla's loop consumes for a value of type *tp*: a run, a fixed count, or one.

    The one classification of a flag's token count over types, which :func:`_shaped` gives a
    flag the shape of; :func:`_spec_arity` reads the same off a registered spec. *tp* is None
    where the walk resolved no type.
    """
    if tp is None:
        return _Arity.ONE_TOKEN
    resolved = _resolve_type(tp)
    if _takes_multi_tokens(resolved):
        return _Arity.RUN
    return _Arity.FIXED_COUNT if _fixed_seq_types(resolved) is not None else _Arity.ONE_TOKEN


def _spec_arity(spec: FlagSpec) -> _Arity:
    """Return the token count a registered *spec* binds, as :func:`_arity` ranks one: what :func:`_shaped` gave it."""
    if spec.takes_a_run:
        return _Arity.RUN
    return _Arity.FIXED_COUNT if spec.whole_value else _Arity.ONE_TOKEN


def _shaped(spec: FlagSpec, tp: Any) -> FlagSpec:
    """Return *spec* with the token shape vanilla's loop consumes for a value of type *tp*.

    The one decision of a flag's shape, asked of the type *as resolved* (``None`` when the
    walk resolved none) by every flag that sets a value of that type -- a field, a
    namedtuple's arity flag, a subkey or element, a class's field or a target's argument
    typed by the name argv gives -- so one type registers one shape wherever it is
    addressed (BUG-198):

    * a multi-token type (:func:`_takes_multi_tokens`) takes a run and stands bare, a
      union with a sequence variant included, beside a struct variant too;
    * a fixed-arity type takes one token per position or one whole value, and refuses its
      bare occurrence with the usage vanilla's loop spells for it (BUG-171);
    * anything else takes one token (BUG-179).

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    from confarg._parse_cli import _usage_shapes  # noqa: PLC0415  # import cycle

    arity = _arity(tp)
    if arity == _Arity.RUN:
        return dataclasses.replace(spec, nargs="*", whole_value=False, stands_bare=True)
    positions = _fixed_seq_types(tp)
    if arity == _Arity.ONE_TOKEN or positions is None:
        return spec
    return dataclasses.replace(
        spec,
        nargs=len(positions),
        whole_value=True,
        refuses_bare=True,
        usage=_usage_shapes(tp),
    )


def _scalar_cast_parent_is_leaf(parent: Any) -> bool:
    """Return whether a scalar force-cast lands on a plain leaf field (BUG-72).

    The registration half of the plain-field cast contract: a cast is admitted
    only where the field's type holds it, and a plain leaf holds exactly its own
    type, so the leaf's cast flag is the field's to take.  The parents that
    answer False keep their own spellings: a struct's or namedtuple's sub-flags, a
    collection's element indices, a dict's keys, a callable's openers, a registered
    leaf's tag hatch, and a multi-variant union, whose cast flags are registered
    statically for the union's own scalars.

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
        docs-dev/architecture/cli-adapters/union-inheritance-and-cast-flags.md#union-inheritance-and-cast-flags
    """
    core = _unwrap_optional(_resolve_type(parent))
    if core is None:
        return False
    return not (
        _is_struct(core)
        or _is_namedtuple(core)
        or _is_dict(core)
        or _is_callable(core)
        or _is_registered_leaf(core)
        or _is_varlen_collection(core)
        or _is_tuple(core)
    )


def _build_leaf_spec(  # noqa: PLR0913 PLR0917  # the flag, its type twice, and where its help goes
    flag: str,
    raw_type: Any,
    core: Any,
    help_text: HelpParts,
    group: str | None,
    group_description: str,
) -> FlagSpec:
    """Build a FlagSpec for a single leaf field, in the shape :func:`_shaped` gives its type as resolved.

    *core* names the metavar and the choices; the shape is asked of *raw_type* resolved,
    so ``tuple[int, int] | None`` takes the run its union takes, and a namedtuple its
    positions, whichever *core* a caller unwrapped.
    """
    spec = _leaf_spec(flag, raw_type, core, help_text, group, group_description)
    return _shaped(spec, _resolve_type(raw_type))


def _leaf_spec(  # noqa: PLR0911 PLR0913 PLR0917
    flag: str,
    raw_type: Any,
    core: Any,
    help_text: HelpParts,
    group: str | None,
    group_description: str,
) -> FlagSpec:
    """Build the FlagSpec of a single leaf field before its shape: its metavar and choices."""
    meta = _get_field_meta(raw_type)
    metavar: str | None = meta.metavar if meta is not None else None
    base = FlagSpec(
        name=flag,
        help=help_text.prose,
        note=help_text.note,
        group=group,
        group_description=group_description,
    )

    if _is_bool(core):
        return dataclasses.replace(base, metavar=metavar or "true|false")

    if _is_varlen_collection(core):
        et = _resolve_type(_elem_type(core))
        return dataclasses.replace(base, metavar=metavar or _class_name(et, "ITEM").upper())

    if _is_tuple(core) or _is_namedtuple(core):
        # _is_varlen_collection above absorbed tuple[X, ...], so a tuple here is fixed-length.
        return dataclasses.replace(base, metavar=metavar or "VALUE")

    # An optional field's none words are among its choices, or the host refuses the value that nulls it (BUG-352).
    none_words = sorted(_NONE_TOKENS) if _allows_none(raw_type) else []

    if _is_literal(core) and _is_coercible_leaf(core):
        # A Literal construction refuses offers no choice: confarg refuses its value itself, as
        # vanilla does, rather than the framework naming members no value reads as.
        choices = _with_none_words(_literal_cli_choices(_literal_values(core)), none_words)
        return dataclasses.replace(base, choices=choices)

    if _is_enum(core):
        return dataclasses.replace(
            base,
            choices=_with_none_words(_enum_choices(core), none_words),
            completer=_flag_completer(core, none_words) if _is_flag(core) else None,
            metavar=metavar or flag.rsplit(".", 1)[-1].upper(),
        )

    if _is_type_ref(core):
        return dataclasses.replace(base, metavar=metavar or "DOTTED.CLASS.PATH")

    # Generic scalar (str, int, float, Path, …)
    type_name = _class_name(core, "VALUE").upper()
    return dataclasses.replace(base, metavar=metavar or type_name)


def _class_name(tp: Any, generic: str) -> str:
    """Return the name a metavar gives *tp*: its class's, a registered parameterized form's class's, else *generic*.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-message-names-a-type-by-what-confarg-reads.md#a-message-names-a-type-by-what-confarg-reads
    """
    cls = _registered_class(tp) or tp
    return cls.__name__ if isinstance(cls, type) else generic


# An index spelling's own segment: ``0``, ``-1`` — either sign, digits only.
_log = logging.getLogger(__name__)

_INDEX_SEGMENT = re.compile(r"-?\d+")

# What each opener builds from the flags around it, given what the spec yields. The flags are placeholders:
# the walk is prefix-blind (docs-dev/architecture/cli-adapters/cli-prefix-boundaries.md#help-names-a-flag-as-typed).
_OPENER_HELP = {
    _defaults.BIND_KEY: "function or class; the --FLAG.args.PARAM flags are partially applied to it",
    _defaults.CALL_KEY: "factory function to call with the --FLAG.args.PARAM flags; its result is {what}",
    _defaults.CLASSFN_KEY: "instance method; the --FLAG.FIELD flags build its owner",
}
# What the class key builds as the class opener.
_CLASS_OPENER_HELP = "class to instantiate from the --FLAG.FIELD flags; the instance is {what}"

# What a class key also names beside a Callable variant: a class no variant holds is the Callable's ``class:``.
_CALLABLE_CLASS_NOTE = ", or a callable class to instantiate as its callable"


def _opener_spec(
    flag: str,
    opener: str,
    reader: Any,
    group: str | None = None,
    group_description: str = "",
) -> FlagSpec:
    """Build the FlagSpec of the opener flag ``--<flag>.<opener>``, described by what its *reader* builds.

    *reader* is the type reading the opener there (:func:`~confarg.typedload._construct.opener_reader`):
    a Callable's spec yields the callable, and any other reader's, an ``Any`` or the type a
    typed call fills, the value. The help names the node by its path, and the flags around it
    by a placeholder, since the walk knows no prefix.

    Dev Notes:
        docs-dev/architecture/callables.md#cli
        docs-dev/architecture/cli-adapters/cli-prefix-boundaries.md#help-names-a-flag-as-typed
    """
    builds_a_callable = _type_kind(_resolve_type(reader)) is _TypeKind.CALLABLE
    if builds_a_callable:
        subject, what = (f"the '{flag}' callable" if flag else "the root callable"), "the callable"
    else:
        subject, what = (f"the value of '{flag}'" if flag else "the root value"), "the value"
    if opener == _defaults.CALL_KEY and not builds_a_callable:
        note = f"Dotted import path of the function to call with the --FLAG.args.PARAM flags; its result is {subject}."
    else:
        role = _OPENER_HELP.get(opener, _CLASS_OPENER_HELP)
        note = f"Dotted import path for {subject} ({role.format(what=what)})."
    return FlagSpec(
        name=f"{flag}.{opener}" if flag else opener,
        metavar="DOTTED.PATH",
        note=note,
        group=group,
        group_description=group_description,
    )


def _opener_specs(
    flag: str,
    tp: Any,
    group: str | None,
    group_description: str,
) -> list[FlagSpec]:
    """Build the opener flags of the node at *flag*, of type *tp*, when it holds a Callable, else none.

    One flag per opener a spec there reads (:func:`~confarg.typedload._construct.opener_reader`):
    all four on a lone Callable; beside another variant, none a struct variant owns, and not
    the class key a struct variant can take, whose own flag also names a callable class
    (:func:`_build_class_key_spec`). An ``Any`` reads them too, but lists none.

    Dev Notes:
        docs-dev/architecture/callables.md#cli
    """
    if not _holds_a_callable(tp):
        return []
    return [
        _opener_spec(flag, opener, reader, group, group_description)
        for opener in OPENERS
        if (reader := opener_reader(tp, opener)) is not None
    ]


def _holds_a_callable(tp: Any) -> bool:
    """Return whether a node of type *tp* is a Callable, or a union holding one."""
    return any(_is_callable(m) for m in _union_branches(tp))


def _make_path_completer(paths: list[str]) -> Callable[[str], list[str]]:
    return lambda prefix: [p for p in paths if p.startswith(prefix)]


def _build_class_key_spec(  # noqa: PLR0913  # the union, its class key, and where its help goes
    flag: str,
    variant_types: list[Any],
    group: str | None,
    group_description: str,
    *,
    callable_class: bool = False,
    root: bool = False,
) -> FlagSpec:
    """Build a FlagSpec for ``--<flag>.class`` with an optional path completer.

    *callable_class*: the union holds a Callable, which a class no variant holds instantiates
    (:func:`~confarg.typedload._construct._construct_union_by_tag`). *root*: the union is the
    target, whose tag selects the variant itself and names one of them as its example.
    """
    paths = [dotted_name(v) for v in variant_types]
    also = _CALLABLE_CLASS_NOTE if callable_class else ""
    if root:
        example = paths[0] if paths else "mypackage.MyClass"
        note = (
            f"Fully-qualified class path selecting the union variant (e.g. {example}){also}. "
            "Once set, use the variant's field flags."
        )
    else:
        note = (
            f"Fully-qualified class path selecting the variant for '{flag}' (e.g. mypackage.MyClass){also}. "
            "Once set, use that class's field flags."
        )
    return FlagSpec(
        name=f"{flag}.{_defaults.CLASS_KEY}" if flag else _defaults.CLASS_KEY,
        metavar="DOTTED.CLASS.PATH",
        note=note,
        group=group,
        group_description=group_description,
        completer=_make_path_completer(paths) if paths else None,
    )


def _argument_specs_from_signature(
    field_flag: str,
    sig: inspect.Signature,
    members: Mapping[str, Any],
    existing_names: set[str],
    *,
    grouped: bool = True,
) -> list[FlagSpec]:
    """Build ``--<field_flag>.args.<param>`` FlagSpecs from the signature of the callable a spec's target yields.

    A ``bind`` or ``call`` spec holds its target's arguments under ``args``, so the flags sit
    below it. One flag per member construction fills, a ``*args`` and a ``**kwargs`` included,
    each described by the type construction reads it as, *members*
    (:func:`~confarg._callable.target_parameter_types`, else the variadics alone
    :func:`~confarg._callable._argument_members` types when the annotations do not resolve): a
    variadic its member type, as a struct's are. *grouped* puts them in a group named after the
    field, which only a Callable field leaves free: a struct field's own flags already hold that name with another
    description, and cyclopts refuses two such groups.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
    """
    group_desc = f"Arguments for callable '{field_flag}'"
    result: list[FlagSpec] = []
    for param in sig.parameters.values():
        param_name = param.name
        dest = f"{field_flag}.{_defaults.ARGS_KEY}.{param_name}"
        if dest in existing_names:
            continue
        help_parts = []
        ann = members.get(param_name, param.annotation)
        if ann is not inspect.Parameter.empty:
            help_parts.append(_spell_type(ann))
        if param.default is not inspect.Parameter.empty:
            help_parts.append(f"default: {param.default!r}")
        with contextlib.suppress(Exception):
            result.append(
                FlagSpec(
                    name=dest,
                    metavar=param_name.upper(),
                    note=", ".join(help_parts),
                    group=field_flag if grouped else None,
                    group_description=group_desc if grouped else "",
                ),
            )
        existing_names.add(dest)

    return result


def _collect_callable_argument_specs(
    field_flag: str,
    target_path: str,
    existing_names: set[str],
    *,
    grouped: bool = True,
) -> list[FlagSpec]:
    """Build FlagSpecs for ``--<field_flag>.args.<param>`` from the signature the named target yields.

    The signature is the one construction calls (:func:`~confarg._callable._target_signature`):
    an instance method's receiver is bound off, a function's declared ``self`` is kept.
    """
    try:
        sig = _target_signature(target_path)
    except (SymbolImportError, ValueError, TypeError):
        return []
    try:
        members = target_parameter_types(target_path)
    except (SymbolImportError, ValueError, TypeError, NameError, AttributeError):
        members = _argument_members(sig.parameters, {})
    return _argument_specs_from_signature(field_flag, sig, members, existing_names, grouped=grouped)


def _collect_callable_factory_specs(
    flag: str,
    cls: type,
    existing_names: set[str],
    group: str | None = None,
    group_description: str = "",
) -> list[FlagSpec]:
    """Build FlagSpecs for factory-mode constructor kwargs of ``cls``."""
    try:
        fields = _init_fields(cls)
        defaults = _init_defaults(cls)
    except (ValueError, TypeError, NameError, AttributeError):
        return []

    result: list[FlagSpec] = []
    for param_name, ft in fields.items():
        dest = f"{flag}.{param_name}"
        if dest in existing_names:
            continue
        core_ft = _resolve_type(ft)
        help_parts: list[str] = []
        type_name = _spell_type(core_ft)
        if type_name and type_name != "Any":
            help_parts.append(type_name)
        if param_name in defaults:
            help_parts.append(f"default: {defaults[param_name]!r}")
        with contextlib.suppress(Exception):
            result.append(
                _build_leaf_spec(dest, ft, core_ft, HelpParts(note=", ".join(help_parts)), group, group_description),
            )
        existing_names.add(dest)

    return result


def _collect_callable_field_specs(  # noqa: PLR0913  # the spec, its opener, the names held, and where it sits
    field_flag: str,
    target_path: str,
    mode: str,
    existing_names: set[str],
    *,
    grouped: bool = True,
    outer: Any = None,
) -> list[FlagSpec]:
    """Build the argument FlagSpecs for one callable spec given its target and its opener, *mode*.

    The arguments of a target the class key names are its fields, ``--<field>.<name>``, typed as they are,
    and so are those of a ``classfn`` target's owner; a ``bind`` or ``call`` target's are
    the parameters of the function, or of the class's constructor, that it names,
    ``--<field>.args.<param>``, grouped under the field when *grouped*. A ``classfn`` target
    that names no instance method buys nothing: construction refuses it.
    """
    if mode == _defaults.CLASSFN_KEY:
        owner = _instance_method_owner(target_path)
        return [] if owner is None else _class_field_specs(field_flag, owner, existing_names, outer)
    if mode == _defaults.CLASS_KEY:
        with contextlib.suppress(SymbolImportError):
            cls = _import_dotted(target_path)
            if isinstance(cls, type):
                return _class_field_specs(field_flag, cls, existing_names, outer)
    return _collect_callable_argument_specs(field_flag, target_path, existing_names, grouped=grouped)


def _class_field_specs(flag: str, cls: type, existing_names: set[str], outer: Any = None) -> list[FlagSpec]:
    """Build the FlagSpecs of the fields of *cls*, which a class key names at *flag*, as the static walk does.

    A struct is walked as a field typed by it is, nested structs and the stop at a node already
    on the path included, so a member below a nested struct is offered as it is accepted; the
    walk starts with *outer*, the target, on its path beside *cls*. Any other class, a namedtuple
    included, registers its constructor's parameters, flat.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone
    """
    if _resolve_struct(cls) is None:
        return _collect_callable_factory_specs(flag, cls, existing_names)
    descent = _Descent().entering([*_ancestors(outer, flag), cls])
    specs = [s for s in _collect_struct_specs(cls, flag, descent=descent) if s.name not in existing_names]
    existing_names.update(s.name for s in specs)
    return specs


def _ancestors(outer: Any, flag: str) -> list[Any]:
    """Return the nodes from *outer* down to the one holding *flag*, each type the walk reaches, or none."""
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import _field_types  # noqa: PLC0415

    if outer is None:
        return []
    parts = flag.split(".")
    return [outer, *(tp for end in range(1, len(parts)) for tp in _field_types(outer, parts[:end]))]


def _match_opener_suffix(key: str) -> tuple[str, str] | None:
    """Return (field_flag, opener) if ``key`` ends with the suffix of an opener."""
    for opener in OPENERS:
        suffix = f".{opener}"
        if key.endswith(suffix) and len(key) > len(suffix):
            return key[: -len(suffix)], opener
    return None


def _is_callable_field(target: object, field_flag: str) -> bool:
    """Return True if the dotted ``field_flag`` resolves to a callable-typed field."""
    from confarg._parse_cli import _resolve_field_type  # noqa: PLC0415  # import cycle

    resolved = _resolve_field_type(target, field_flag.split("."))
    return resolved is not None and _is_callable(_unwrap_optional(_resolve_type(resolved)))


def _opens_spec_at(target: object, field_flag: str, opener: str) -> bool:
    """Return True if ``--<field_flag>.<opener>`` opens a spec at ``field_flag``.

    The argv opener scan pattern-matches ``--<path>.bind/.class/.call`` against argv, so a
    struct field literally named ``bind`` (or ``class``/``call``) would be misread as an
    opener for its parent.  Asking the type walk keeps the scan from registering argument
    flags below a path that holds no spec (BUG-30): any opener opens one on a callable
    field, and ``call`` on a field that takes a typed call
    (:func:`~confarg._parse_cli._opener_at`).

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    from confarg._parse_cli import _opener_at  # noqa: PLC0415  # import cycle

    return _opener_at(target, [*field_flag.split("."), opener])


def _collect_fn_paths_from_argv(
    argv: Sequence[str],
    target: object,
) -> dict[str, tuple[str, str]]:
    """Scan argv for --<field>.bind/.class/.call/.classfn.

    Returns {field_flag: (target_path, opener)}. CLI wins for duplicate keys.

    A match is kept only when the opener opens a spec at ``field_flag`` in *target*
    (:func:`_opens_spec_at`), so a plain struct field named like an opener
    (``bind``/``class``/``call``) is a value, not an opener (BUG-30).  The whole-value
    blob walk already applies this type-guided rule; the scan now agrees with it. argv is
    split as the other scans split it (:func:`~confarg._tags.argv_key_values`).
    """
    found: dict[str, tuple[str, str]] = {}
    for key, val in argv_key_values(argv):
        matched = _match_opener_suffix(key)
        if matched is not None and _opens_spec_at(target, *matched):
            found[matched[0]] = (val, matched[1])
    return found


def _spec_openings(flag: str, sub: Any, *, typed: bool = False) -> dict[str, tuple[str, str]]:
    """Return {flag: (target_path, opener)} for the spec *sub* at *flag*, nested target specs included.

    Checks the string shorthand (implicit "bind") and the opener construction reads the
    spec by (:func:`~confarg._callable.spec_opener`). A ``bind`` or ``call`` whose target is
    a spec of its own names two targets: the nested spec's, whose arguments sit below the
    opener (``--<flag>.bind.<field>``, ``--<flag>.bind.args.<param>``), and the callable that
    spec yields, whose arguments sit under the outer ``args`` (``--<flag>.args.<param>``,
    :func:`yielded_callable_path`). *typed*: the spec fills a field that is no Callable,
    where only ``call`` opens one and a string is a value.

    Dev Notes:
        docs-dev/architecture/callables.md#cli
    """
    if isinstance(sub, str):
        return {} if typed else {flag: (sub, _defaults.BIND_KEY)}
    if not isinstance(sub, dict):
        return {}
    opener = spec_opener(sub)
    if opener is None or (typed and opener != _defaults.CALL_KEY):
        return {}
    value = sub[opener]
    if isinstance(value, str):
        return {flag: (value, opener)}
    if not (isinstance(value, dict) and opener in (_defaults.BIND_KEY, _defaults.CALL_KEY)):
        return {}
    found = _spec_openings(f"{flag}.{opener}", value)
    yielded = yielded_callable_path(value)
    if yielded is not None:
        found[flag] = (yielded, opener)
    return found


def _fn_paths_at(positions: Iterable[tuple[tuple[str, ...], tuple[Any, ...], Any]]) -> dict[str, tuple[str, str]]:
    """Return the targets the callable specs held at *positions* name.

    A spec is a value a field reads as one (:func:`_reads_as_spec`), or a ``call:`` filling
    a field of any other type (:func:`~confarg.typedload._construct._is_typed_call`), on any way
    the walk reaches it. Returns {field_flag: (target_path, opener)}
    (:func:`_spec_openings`), at the positions :func:`~confarg._tags.config_positions` walks
    in a ``--config`` file and :func:`~confarg._tags.argv_document_positions` in argv. Both shapes
    argv writes are read, as a file may spell a callable either way: a ``{``-prefixed blob,
    and a bare string, the shorthand for ``{bind: <string>}``, which must buy the same
    argument flags; a flag refining a spec is read in the spec it refines, as the loop nests
    it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    result: dict[str, tuple[str, str]] = {}
    for path, types, sub in positions:
        # The root is no field's, and a dict key holding a dot is no flag's segment.
        if not path or any("." in part for part in path):
            continue
        flag = ".".join(path)
        if any(_is_typed_call(sub, ft) for ft in types):
            result.update(_spec_openings(flag, sub, typed=True))
        elif any(_reads_as_spec(ft, sub) for ft in types):
            result.update(_spec_openings(flag, sub))
    return result


def _reads_as_spec(tp: Any, value: Any) -> bool:
    """Return whether a node of type *tp* reads *value* as a callable spec.

    A string is a Callable's shorthand, which an ``Any`` reads as text; a dict is the spec of
    a Callable or an ``Any`` *tp* is, or of the variant that builds it in a union
    (:func:`~confarg._naming.named_variant`), so a tag naming a struct variant is the struct's.

    Dev Notes:
        docs-dev/architecture/callables.md#a-callable-beside-another-variant
    """
    members = _union_branches(tp)
    if isinstance(value, str):
        return any(_is_callable(m) for m in members)
    reader = members[0] if len(members) == 1 else named_variant(tp, value)
    return reader is not None and _reads_specs(reader)


def _callable_argument_targets(
    target: Any,
    argv: Sequence[str],
    config_dict: MergeDict,
    config_flag: str,
) -> list[tuple[str, str, str, bool]]:
    """Return ``(field_flag, target_path, mode, grouped)`` for each spec whose arguments argv may spell.

    The specs come from the ``--config`` files argv names (*config_dict*), from its whole
    values, and from its opener flags, which beat the blob they refine, as the merge does.
    The flags below ``field_flag`` are the arguments of ``target_path`` as *mode* reads them
    (:func:`_collect_callable_field_specs`), grouped under the field when it is a Callable
    one. Flag registration asks it, completion's included.
    """
    config_fns = _fn_paths_at(config_positions(config_dict, target))
    blob_fns = _fn_paths_at(argv_document_positions(argv, target, below=config_dict, config_flag=config_flag))
    argv_fns = _collect_fn_paths_from_argv(argv, target)
    return [
        (field_flag, target_path, mode, _is_callable_field(target, field_flag))
        for field_flag, (target_path, mode) in {**config_fns, **blob_fns, **argv_fns}.items()
    ]


def _index_spelled(flag: str) -> bool:
    """Return whether the flag's own segment is an index spelling (``pt.0``, ``pt.-1``)."""
    return _INDEX_SEGMENT.fullmatch(flag.rsplit(".", 1)[-1]) is not None


@dataclasses.dataclass(frozen=True)
class _Descent:
    """Where a registration walk stands: the nodes already on its path, and the flags argv types.

    A node is a struct or a namedtuple, the two shapes a walk enters by their members' names.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered
    """

    on_path: frozenset[Any] = frozenset()
    typed: frozenset[str] = frozenset()
    #: What the walk registered for a struct at a prefix, standing where it stood (:func:`_collect_struct_specs`).
    #: Shared by every descent of one walk: no part of where the walk stands.
    registered: dict[tuple[Any, ...], list[FlagSpec]] = dataclasses.field(
        default_factory=dict,
        compare=False,
        hash=False,
        repr=False,
    )
    #: The class paths the configuration's class keys name, by field path (:func:`_tag_registered_classes`).
    #: Fixed for one walk: no part of where the walk stands.
    named_tags: Mapping[str, Sequence[str]] = dataclasses.field(
        default_factory=dict,
        compare=False,
        hash=False,
        repr=False,
    )

    def entering(self, tps: Iterable[Any]) -> _Descent:
        """Return the descent below a node walked as *tps*, entered whatever is on the path."""
        return dataclasses.replace(self, on_path=self.on_path | _walked_nodes(tps))

    def into(self, path: str, tps: Iterable[Any]) -> _Descent | None:
        """Return the descent below the node at *path*, walked as *tps*, or None where the walk stops.

        The walk stops at a node whose structs and namedtuples are all already on the path,
        unless argv types a flag below it.
        """
        nodes = _walked_nodes(tps)
        if nodes and nodes <= self.on_path and not any(key.startswith(f"{path}.") for key in self.typed):
            return None
        return dataclasses.replace(self, on_path=self.on_path | nodes)


def _walked_nodes(tps: Iterable[Any]) -> frozenset[Any]:
    """Return the structs and namedtuples a node of the types *tps* is walked as."""
    return frozenset(node for tp in tps for node in _union_branches(tp) if _is_struct(node) or _is_namedtuple(node))


def _collect_namedtuple_specs(  # noqa: PLR0913, PLR0917  # _specs_for_field's context, plus its help
    core: Any,
    resolved: Any,
    flag: str,
    group: str | None,
    group_description: str,
    help_text: HelpParts,
    descent: _Descent,
) -> list[FlagSpec]:
    """Build FlagSpecs for a namedtuple field: its arity flag, then each field's flags.

    Each field takes, under all three of its own keys — the name, the index, and the
    negative index that counts from the end — the flags that field type takes as a
    struct's field, because vanilla resolves a path through a namedtuple's fields as
    through a struct's (BUG-68, BUG-112) and takes a fixed-length sequence's negative
    indices as a tuple's (BUG-80).  Every index-spelled flag is hidden from help, so
    each field's help names its position.  The arity flag is shaped by the field's type
    *resolved*: ``Pt | None`` is a union with a sequence variant there, whose flag takes a
    run and stands bare, its arity ``build()``'s to judge (BUG-79).

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
        docs-dev/architecture/design-decisions/index-spellings-are-hidden-from-help.md#index-spellings-are-hidden-from-help
    """
    flds = _namedtuple_fields(core)
    n = len(flds)
    docstrings = _get_field_docstrings(core)
    defaults = _namedtuple_defaults(core)
    arity = FlagSpec(
        name=flag,
        metavar="VALUE",
        help=help_text.prose,
        note=f"{help_text.note} (positional order: {', '.join(flds)})".strip(),
        group=group,
        group_description=group_description,
    )
    result: list[FlagSpec] = [_shaped(arity, resolved)]
    below = descent.into(flag, [core])
    if below is not None:
        for i, (fname, ft) in enumerate(flds.items()):
            for key in (fname, *_position_spellings(n, i)):
                result.extend(
                    _specs_for_field(
                        f"{flag}.{key}",
                        fname,
                        ft,
                        _resolve_type(ft),
                        group,
                        group_description,
                        docstrings,
                        defaults,
                        below,
                        position=i,
                    ),
                )
    # A field's index spellings end in a numeric segment, and so does a deep
    # namedtuple's own arity flag under one; the recursion already marked the
    # flags it generated, so one pass over the result covers what this level added.
    for spec in result:
        if _index_spelled(spec.name):
            spec.hidden = True
    return result


def _union_cast_flag_specs(
    flag: str,
    cast_types: list[type],
    group: str | None,
    group_description: str,
) -> list[FlagSpec]:
    """Build ``--<flag>.<scalar>`` force-cast FlagSpecs for a multi-variant union."""
    return [
        FlagSpec(
            name=f"{flag}.{tp.__name__}",
            metavar=tp.__name__.upper(),
            note=f"Force {tp.__name__!r} type for '{flag}' (bypasses the stealing rule).",
            group=group,
            group_description=group_description,
        )
        for tp in cast_types
    ]


def _whole_value_spec(
    flag: str,
    resolved: Any,
    help_text: HelpParts,
    group: str | None,
    group_description: str,
) -> FlagSpec:
    """Return the bare ``--<flag>`` spec assigning the whole field value in one token.

    ``nargs=None``: the vanilla parser consumes exactly one token here and rejects a
    second as a stray positional.  The metavar is ``JSON`` only where that token is
    actually decoded as an object, so a field the predicate declines does not advertise
    a syntax it will not honour.

    Dev Notes:
        docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import _accepts_object_value  # noqa: PLC0415

    return FlagSpec(
        name=flag,
        metavar="JSON" if _accepts_object_value(resolved) else "VALUE",
        help=help_text.prose,
        note=help_text.note,
        group=group,
        group_description=group_description,
    )


def _union_field_specs(  # noqa: PLR0913, PLR0917  # _specs_for_field's context
    flag: str,
    resolved: Any,
    help_text: HelpParts,
    group: str | None,
    group_description: str,
    descent: _Descent,
) -> list[FlagSpec]:
    """Return FlagSpecs for a field holding a union of two variants or more, its openers included.

    A cast word one of the variants holds as a member is that member, as
    :func:`~confarg._parse_cli.detect_force_cast` reads it: it gets no cast's flag
    (:func:`_scalar_cast_types_in_union`), and a struct variant's member registers its own
    (BUG-342).

    Dev Notes:
        docs-dev/architecture/cli-adapters/union-inheritance-and-cast-flags.md#union-inheritance-and-cast-flags
    """
    openers = _opener_specs(flag, resolved, group, group_description)
    concrete = [v for v in _union_branches(resolved) if _type_kind(v) in _STRUCT_KINDS]
    if concrete:
        # The bare flag first: a whole variant object carries its own discriminator.
        # A sequence variant beside the structs makes it take a run, which vanilla's
        # loop consumes for any union with one.
        # The cast flags of the scalars the union holds, as the other union branches
        # register them: vanilla's detect_force_cast takes them here too (BUG-299).
        whole = _shaped(_whole_value_spec(flag, resolved, help_text, group, group_description), resolved)
        tag = _build_class_key_spec(
            flag,
            concrete,
            group,
            group_description,
            callable_class=_holds_a_callable(resolved),
        )
        casts = _union_cast_flag_specs(flag, _scalar_cast_types_in_union(resolved), group, group_description)
        specs = [whole, tag, *openers, *casts]
        by_name: dict[str, FlagSpec] = {s.name: s for s in specs}
        below = descent.into(flag, [resolved])
        registered = [] if below is None else _tag_registered_variants(resolved, concrete, flag, below)
        for variant, variant_descent in registered:
            for spec in _collect_struct_specs(
                variant,
                flag,
                group=variant.__name__,
                group_description=_struct_doc(variant),
                descent=variant_descent,
            ):
                _merge_or_append_spec(specs, by_name, spec)
        return specs
    # Union with a sequence variant (str | tuple[...], str | list[str]) →
    # a multi-token flag, which vanilla consumes greedily.
    if _union_has_seq_variant(resolved):
        seq_spec = FlagSpec(
            name=flag,
            metavar="VALUE",
            help=help_text.prose,
            note=help_text.note,
            group=group,
            group_description=group_description,
        )
        seq_specs: list[FlagSpec] = [_shaped(seq_spec, resolved)]
        seq_specs.extend(
            _union_cast_flag_specs(flag, _scalar_cast_types_in_union(resolved), group, group_description),
        )
        return [*seq_specs, *openers]
    # Any other multi-variant leaf union (str | type, int | float, str | Path, …)
    # is a single scalar flag. Register it unconditionally so the field is
    # accepted; add the force-cast escape hatches for the union's own scalars,
    # which the one admission rule lets through (BUG-94).
    return [
        FlagSpec(
            name=flag,
            metavar="VALUE",
            help=help_text.prose,
            note=help_text.note,
            group=group,
            group_description=group_description,
        ),
        *_union_cast_flag_specs(flag, _scalar_cast_types_in_union(resolved), group, group_description),
        *openers,
    ]


#: The kinds a union's variant registers the fields of: a taggable leaf too, which a tag opens.
_STRUCT_KINDS = frozenset({_TypeKind.STRUCT, _TypeKind.TAGGABLE_LEAF})


def _specs_for_field(  # noqa: PLR0911, PLR0913, PLR0917  # one return per kind, and a field's context
    flag: str,
    name: str,
    raw_type: Any,
    resolved: Any,
    group: str | None,
    group_description: str,
    docstrings: dict[str, str],
    defaults: dict[str, Any],
    descent: _Descent,
    *,
    position: int | None = None,
) -> list[FlagSpec]:
    """Return FlagSpecs for one field of a struct type, or of a namedtuple at *position*.

    Dispatches on :func:`~confarg.typedload._coerce._type_kind` of the field's type, an
    ``Optional`` unwrapped, as every walk over a type tree does. A node already on
    *descent*'s path registers its own flags and none of its members'.

    Dev Notes:
        docs-dev/architecture/types/introspection.md#shape-dispatch
    """
    help_text = _build_help(name, raw_type, docstrings, defaults, flag=flag, position=position)
    core = _unwrap_optional(resolved)
    if core is None:  # the kind UNION: two variants or more, a None aside
        return _union_field_specs(flag, resolved, help_text, group, group_description, descent)
    match _type_kind(core):
        case _TypeKind.CALLABLE:
            return [
                _build_leaf_spec(flag, raw_type, core, help_text, group, group_description),
                *_opener_specs(flag, resolved, group, group_description),
            ]
        case _TypeKind.NAMEDTUPLE:
            return _collect_namedtuple_specs(core, resolved, flag, group, group_description, help_text, descent)
        case _TypeKind.STRUCT:
            whole = _whole_value_spec(flag, resolved, help_text, group, group_description)
            below = descent.into(flag, [resolved])
            if below is None:
                return [whole]
            return [whole, *_collect_struct_specs(core, flag, flag, _struct_doc(core), descent=below)]
        case _TypeKind.DICT:
            # A dict has no statically known keys, so the bare flag is its only static form;
            # each --<flag>.<key> found in argv is registered dynamically alongside it.
            return [_whole_value_spec(flag, resolved, help_text, group, group_description)]
        case _:
            # A taggable leaf registers as the leaf it is until a tag opens it, which the
            # dynamic flags follow. `tuple[X, Y] | None` is a union with a sequence variant
            # as resolved, so its flag takes the run that union's own flag takes, its arity
            # deferred to build() as vanilla's `_union_seq_value` defers it (BUG-79); a plain
            # `tuple[X, Y]` refuses its bare occurrence.
            return [_build_leaf_spec(flag, raw_type, core, help_text, group, group_description)]


def _collect_union_root_specs(
    tp: Any,
    variants: list[Any],
    prefix: str,
    descent: _Descent,
) -> list[FlagSpec]:
    """Build FlagSpecs for the union target *tp* (variants are its concrete struct types), its openers included."""
    result: list[FlagSpec] = []
    by_name: dict[str, FlagSpec] = {}
    tag_spec = _build_class_key_spec(prefix, variants, None, "", callable_class=_holds_a_callable(tp), root=True)
    result.append(tag_spec)
    by_name[tag_spec.name] = tag_spec
    for spec in _opener_specs(prefix, tp, None, ""):
        result.append(spec)
        by_name[spec.name] = spec
    for variant, variant_descent in _tag_registered_variants(tp, variants, prefix, descent):
        for spec in _collect_struct_specs(
            variant,
            prefix,
            group=variant.__name__,
            group_description=_struct_doc(variant),
            descent=variant_descent,
        ):
            _merge_or_append_spec(result, by_name, spec)
    return result


def _collect_struct_specs(  # noqa: C901  # a root call starts its own descent
    target: Any,
    prefix: str,
    group: str | None = None,
    group_description: str = "",
    *,
    descent: _Descent | None = None,
) -> list[FlagSpec]:
    """Recursively build FlagSpecs for all fields of a struct type.

    *descent* is where the walk stands; ``None`` starts it at *target*, the root. A struct
    is registered once per prefix and place of the walk: the variants of a union each
    holding the next union reach it again, which forked the walk at every level (BUG-260).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered
    """
    if descent is None:
        descent = _Descent().entering([target])
    key = (target, prefix, _defaults.CLASS_KEY, group, group_description, descent)
    if isinstance(target, type) and (known := descent.registered.get(key)) is not None:
        return _copied_specs(known)
    setup = _resolve_struct(target)
    if setup is None:
        tp = _resolve_type(target)
        if _is_union(tp):
            non_none = _union_args_no_none(tp)
            concrete = [_resolve_type(v) for v in non_none if _is_struct(_resolve_type(v))]
            if concrete:
                return _collect_union_root_specs(tp, concrete, prefix, descent)
        return []
    tp, flds, hints = setup
    docstrings = _get_field_docstrings(tp)
    defaults = _struct_defaults(tp)

    result: list[FlagSpec] = []
    for name in flds:
        raw_type = hints.get(name, Any)
        resolved = _resolve_type(raw_type)
        flag = f"{prefix}.{name}" if prefix else name
        result.extend(
            _specs_for_field(
                flag,
                name,
                raw_type,
                resolved,
                group,
                group_description,
                docstrings,
                defaults,
                descent,
            ),
        )

    # Handle inheritance-based dispatch: if this struct demands its tag, register
    # a --class selector and the fields of the classes its tags name, else of every subclass.
    if _demands_tag(tp):
        all_subs = _struct_subclasses(tp)  # recursive, for tab-completion paths
        tag_name = f"{prefix}.{_defaults.CLASS_KEY}" if prefix else _defaults.CLASS_KEY
        by_name: dict[str, FlagSpec] = {s.name: s for s in result}
        if tag_name not in by_name:
            paths = [dotted_name(_class_of(v)) for v in all_subs]
            # A Protocol's implementers are named, never listed: a structural one inherits nothing.
            note = (
                f"Fully-qualified path of a class implementing {tp.__name__!r} (e.g. mypackage.Impl). "
                f"Once set, use that class's field flags."
                if is_protocol(_class_of(tp))
                else f"Fully-qualified class path selecting the {tp.__name__!r} subclass "
                f"(e.g. mypackage.SubClass). "
                f"Once set, use the subclass's field flags."
            )
            # An empty completer would suppress the shell's own suggestions, so leave it unset.
            tag_spec = FlagSpec(
                name=tag_name,
                metavar="DOTTED.CLASS.PATH",
                note=note,
                group=group,
                group_description=group_description,
                completer=_make_path_completer(paths) if paths else None,
            )
            result.append(tag_spec)
            by_name[tag_name] = tag_spec
        for sub, sub_descent in _tag_registered_classes(tp, prefix, descent):
            # A subclass stands at its base's path, so the descent is the base's, its tags aside.
            specs = _collect_struct_specs(sub, prefix, group, group_description, descent=sub_descent)
            for spec in (s for s in specs if not _base_declares_path(tp, prefix, s.name)):
                _merge_or_append_spec(result, by_name, spec)

    if isinstance(target, type):
        descent.registered[key] = _copied_specs(result)
    return result


def _tag_registered_classes(tp: Any, prefix: str, descent: _Descent) -> list[tuple[Any, _Descent]]:
    """Return the classes whose flags register below the struct *tp*, which demands its tag, at *prefix*.

    The classes the configuration's tags name there (*descent*'s ``named_tags``, by field path),
    as :func:`~confarg._naming.tag_named_class` reads each for the parse, and no other:
    construction builds the class named, so a sibling's or a subclass's flags would be offered
    and refused (BUG-360). argv restating the tag names one class after another, and types the
    flags written under each by it, so each registers. A structural implementer of a Protocol
    inherits nothing, so only the tag finds it. A tag naming *tp* itself registers no class
    below it, *tp*'s own flags being the ones registered: listed, it registered them again
    without end (BUG-358); it is compared by equality, as a generic base binds afresh to a type
    equal to *tp*. Each named class is walked with the tags naming it alone, which name that
    class itself there, so no class below it registers.

    Where a tag names no class (no import, no subclass, an expression), the parse's walk folds
    the subclasses, so *tp*'s direct subclasses register, beside what the other tags name.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone
        docs-dev/architecture/design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration
    """
    named, unnamed = _grouped_by_naming(descent, prefix, lambda tag: tag_named_class(tp, tag))
    named = [(cls, below) for cls, below in named if cls != tp]
    if not unnamed:
        return named
    subs = _direct_struct_subclasses(tp)
    return [*((sub, descent) for sub in subs), *((cls, below) for cls, below in named if cls not in subs)]


def _tag_registered_variants(
    tp: Any,
    variants: list[Any],
    prefix: str,
    descent: _Descent,
) -> list[tuple[Any, _Descent]]:
    """Return the struct *variants* of the union *tp* whose flags register at *prefix*, each with its descent.

    The variants the configuration's tags select there, as :func:`~confarg._naming.named_variant`
    reads each for the parse, each walked with the tags selecting it; none for a tag selecting
    the variant that reads specs. Every variant where a tag selects none (BUG-360).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-named-node-registers-its-class-alone.md#a-named-node-registers-its-class-alone
    """
    named, unnamed = _grouped_by_naming(descent, prefix, lambda tag: named_variant(tp, {_defaults.CLASS_KEY: tag}))
    if unnamed:
        return [(v, descent) for v in variants]
    selected = dict(named)
    return [(v, selected[v]) for v in variants if v in selected]


def _grouped_by_naming(
    descent: _Descent,
    prefix: str,
    read: Callable[[str], Any],
) -> tuple[list[tuple[Any, _Descent]], bool]:
    """Return what the tags at *prefix* name, as *read* answers each, and whether the node names nothing.

    Each class named comes once, with the descent whose tags at *prefix* are those naming it.
    The node names nothing where no tag stands at *prefix*, or one answers ``None``.
    """
    tags = descent.named_tags.get(prefix, ())
    grouped: dict[Any, list[str]] = {}
    for tag in tags:
        grouped.setdefault(read(tag), []).append(tag)
    unnamed = not tags or None in grouped
    named = [
        (cls, dataclasses.replace(descent, named_tags={**descent.named_tags, prefix: naming}))
        for cls, naming in grouped.items()
        if cls is not None
    ]
    return named, unnamed


def _copied_specs(specs: list[FlagSpec]) -> list[FlagSpec]:
    """Return copies of *specs*, which a caller may merge more ``choices`` into (:func:`_merge_or_append_spec`)."""
    return [dataclasses.replace(spec, choices=None if spec.choices is None else list(spec.choices)) for spec in specs]


def _config_file_spec(name: str, config_flag: str, note: str) -> FlagSpec:
    """Build the FlagSpec of a ``--<config_flag>[.<subpath>][+]`` config-file flag.

    The one shape every config-file flag registers: zero *or* more paths, refusing a bare
    occurrence with the message vanilla's loop raises for it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare
    """
    from confarg._parse_cli import _missing_config_path_msg  # noqa: PLC0415  # import cycle

    return FlagSpec(
        name=name,
        nargs="*",
        metavar="FILE",
        note=note,
        bare_error=_missing_config_path_msg(config_flag),
    )


def _holds_a_fragment(tp: Any) -> tuple[bool, bool]:
    """Return whether a node of type *tp* is a mount point, and whether its fragment names a variant.

    A mount point is a struct (a fragment of known keys), a dict (a fragment of unknown keys),
    or a union whose variants are all structs: the fragment then names its variant with the
    class key, the way a struct fragment names its keys. ``Optional`` is no variant.
    """
    resolved = _resolve_type(tp)
    core = _unwrap_optional(resolved)
    if core is None:
        return all(_is_struct(b) for b in _union_branches(resolved)), True
    return _is_struct(core) or _is_dict(core), False


def _collect_subconfig_specs(target: Any, config_flag: str) -> list[FlagSpec]:
    """Build the ``--<config_flag>.<path>`` entry of every mount point of *target*, at any depth.

    The entries are read off the walk that checks a mount
    (:func:`~confarg._parse_cli._check_mount_subpath`): the names a node declares
    (:func:`~confarg._parse_cli._member_names` -- a union's variants' and a subclass's
    included), each typed by every branch the walk takes to it
    (:func:`~confarg._parse_cli._field_types`), so ``--help`` lists no mount point the parse
    refuses. A path is listed where every branch reaches a node that holds a fragment
    (:func:`_holds_a_fragment`), in depth-first order, and the walk descends below every
    node that declares names, listed or not: a namedtuple holds no fragment, its struct
    field does. A node already on the path is listed but not entered (:class:`_Descent`),
    so a type that holds itself lists its mount point once.

    Dev Notes:
        docs-dev/architecture/design-decisions/every-mount-point-has-a-help-entry.md#every-mount-point-has-a-help-entry
        docs-dev/architecture/design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import (  # noqa: PLC0415
        _field_types,
        _locals_keys,
        _member_names,
        _walk_target,
    )

    walk_target = _walk_target(target, _locals_keys(target))
    result: list[FlagSpec] = []

    def visit(path: tuple[str, ...], ends: list[Any], descent: _Descent) -> None:
        for name in dict.fromkeys(n for end in ends for n in _member_names(end)):
            subpath_parts = (*path, name)
            sub_ends = _field_types(walk_target, list(subpath_parts))
            if not sub_ends:
                continue
            shapes = [_holds_a_fragment(end) for end in sub_ends]
            if all(holds for holds, _ in shapes):
                subpath = ".".join(subpath_parts)
                help_text = (
                    f"Config file(s) whose contents are merged under the '{subpath}' field. "
                    f"Equivalent to a root config file with a top-level '{subpath}' key. "
                    "Supports TOML, YAML, and JSON."
                )
                if any(names_variant for _, names_variant in shapes):
                    # The node's own flags are per-variant, so the reader cannot guess the
                    # tag from --help without this line.
                    help_text += f" Its top level must name the chosen variant with the '{_defaults.CLASS_KEY}' key."
                result.append(_config_file_spec(f"{config_flag}.{subpath}", config_flag, help_text))
            below = descent.into(".".join(subpath_parts), sub_ends)
            if below is not None:
                visit(subpath_parts, sub_ends, below)

    visit((), [target], _Descent().entering([target]))
    return result


def _whole_root_spec(target: Any) -> FlagSpec:
    """Build the nameless FlagSpec for a root target set whole, a non-struct or a mixed one (:class:`RootKind`).

    :func:`~confarg.cli._prefix.apply_prefix` turns the empty name into the bare
    ``--<cli_prefix>`` flag -- the only CLI spelling a non-struct root has -- and drops
    the spec entirely when no prefix is set.

    The spec is the one a field of the root's type gets, shape included, because vanilla's
    loop consumes the root's value as it consumes such a field's (BUG-177): a ``list[int]``
    root takes the run ``--xs 1 2`` takes, and a mixed root, ``int | A``, the one JSON token
    ``--x`` of that type takes (BUG-266).

    Dev Notes:
        docs-dev/architecture/cli-parsing/cli-prefix.md#cli_prefix
    """
    resolved = _resolve_type(target)
    help_parts = HelpParts(note="The configuration value.")
    if _root_kind(resolved) is RootKind.MIXED:
        return _shaped(_whole_value_spec("", resolved, help_parts, None, ""), resolved)
    core = _unwrap_optional(resolved)
    return _build_leaf_spec("", target, resolved if core is None else core, help_parts, None, "")


def build_static_flags(  # noqa: PLR0913 — one keyword per knob, mirroring confarg.load
    target: object,
    *,
    argv: Sequence[str] = (),
    cli_prefix: str = "",
    config_flag: str = _defaults.CONFIG_FLAG,
    config_subkeys: bool = True,
    below: MergeDict | None = None,
) -> list[FlagSpec]:
    """Build the collection of static CLI flags for a dataclass type.

    Walks the type structure to produce :class:`~confarg.cli.argparse.FlagSpec` objects
    for every field that can be represented as a CLI flag.  The result is
    framework-agnostic and can be loaded into any CLI adapter.

    Args:
        target: The dataclass type whose fields to describe.
        argv: The CLI argument list, read only to import the classes it names by
            the class key before the type walk -- a subclass is invisible to the walk
            until its module has run.  It never adds a flag of its own: ``()`` (the
            default) and ``argv=[]`` still describe exactly the declared type.
        cli_prefix: Namespace every flag lives under, so ``--<prefix>.<field>``
            distinguishes configuration flags from the host framework's own.
            ``""`` (the default) registers bare field names.  A target set whole,
            a non-struct or a mixed one, is registered as the bare ``--<prefix>`` flag,
            which it has not without a prefix -- as in vanilla.
        config_flag: Name of the config-file flag (default ``"config"``).
            Pass ``""`` to omit config-file flag specs.
        config_subkeys: Whether to register ``--<config_flag>.<path>`` flags for
            every mount point of the target, at any depth (default ``True``).
            Set to ``False`` to expose only the root ``--<config_flag>`` flag.
        below: What the layers below argv hold, merged; the classes its tags name are
            imported, as argv's are. ``None`` reads argv's ``--config`` files for them.

    Returns:
        A list of :class:`~confarg.cli.argparse.FlagSpec` objects, one per CLI flag.
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import _locals_keys  # noqa: PLC0415

    tags = import_tagged_classes(argv, target, config_flag=config_flag, below=below, cli_prefix=cli_prefix)
    flags = _collect_struct_specs(target, prefix="", descent=_Descent(named_tags=tags).entering([target]))
    if _root_kind(target).sets_whole:
        flags.insert(0, _whole_root_spec(target))

    if config_flag:
        # The help names the flag as typed, prefix included: apply_prefix renames specs, not their help.
        typed_flag = in_prefix(config_flag, cli_prefix)
        flags.append(
            _config_file_spec(
                config_flag,
                config_flag,
                "Config file(s) to merge at lowest priority (below env vars and CLI flags). "
                "Multiple files are merged left-to-right; later files override earlier ones. "
                "Supports TOML, YAML, and JSON. "
                f"Use --{typed_flag}.FIELD FILE to scope a file's contents under a specific field "
                f"(e.g. --{typed_flag}.db db.toml merges db.toml as if its keys were nested under 'db').",
            ),
        )
        if config_subkeys:
            flags.extend(_collect_subconfig_specs(target, config_flag))
            for key in _locals_keys(target):
                # --config.<locals> FILE declares locals from the CLI; not a real field,
                # so _collect_subconfig_specs does not emit it.
                flags.append(
                    _config_file_spec(
                        f"{config_flag}.{key}",
                        config_flag,
                        f"Config file(s) declaring local variables in the {key!r} namespace.",
                    ),
                )

    return apply_prefix(flags, cli_prefix)


def _collect_config_argv_specs(argv: Sequence[str], config_flag: str) -> list[FlagSpec]:
    """Build FlagSpecs for ``--<config_flag>.<subpath>[+]`` flags found in argv.

    Covers the deeper subpaths and ``+`` append flags that static registration does not.
    """
    from confarg._parse_cli import _config_subpath  # noqa: PLC0415  # import cycle

    specs: list[FlagSpec] = []
    seen: set[str] = set()
    prefix = f"--{config_flag}."
    for tok in argv:
        if not tok.startswith(prefix):
            continue
        name = tok.split("=", 1)[0][2:]
        if name in seen:
            continue
        seen.add(name)
        subpath = _config_subpath(name, config_flag)
        action = "appended to" if subpath.endswith("+") else "merged under"
        specs.append(
            _config_file_spec(
                name,
                config_flag,
                f"Config file(s) whose contents are {action} the '{subpath.rstrip('+')}' field path.",
            ),
        )
    return specs


def _collect_callable_key_argv_specs(
    target: object,
    argv: Sequence[str],
    existing_names: set[str],
) -> list[FlagSpec]:
    """Build FlagSpecs for ``--<callable>.<key>`` flags found in argv but not in a signature.

    The signature-driven specs run first and win, so this pass only catches what no
    signature describes: a key of a nested ``bind`` target spec, and an argument the named
    target does not carry — or that names no target at all, the field having no opener
    anywhere (BUG-28). Below a field of any other type the spec is a typed call: its
    ``call`` and ``args`` keys and what is below them. A key that opens a spec, a typed
    call's ``call``, a nested target's opener or an ``Any`` node's, is described as the
    opener it is (:func:`~confarg._parse_cli._opener_reader_at`).
    The vanilla parser accepts any key below a callable field (:func:`~confarg._parse_cli._addresses_callable_key`), so
    registration follows the same rule and hands the token to the collector as a plain
    string; whether the kwarg is acceptable is construction's answer to give, identically
    in all five front-ends.

    Append and delete flags are skipped: they take no value, or a variable number of them,
    and :func:`_collect_patch_argv_specs` already registers every one of them in the shape
    its mode demands.  Claiming ``--f.<key>-`` here made all three adapters ask for an
    argument the delete flag does not take (BUG-29).

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import (  # noqa: PLC0415
        _looks_like_flag,
        _normalize_eq_args,
        _parse_flag_mode,
        _walk_addresses_callable_key,
        _walk_opener_reader,
        _walk_path,
    )

    specs: list[FlagSpec] = []
    for tok in _normalize_eq_args(list(argv)):
        if not _looks_like_flag(tok):
            continue
        key = tok[2:]
        _path, append_mode, delete_mode = _parse_flag_mode(key)
        if append_mode or delete_mode:
            continue
        if key in existing_names:
            continue
        parts = key.split(".")
        walk = _walk_path(target, parts)  # one walk answers both questions
        if (reader := _walk_opener_reader(walk, parts)) is not None:
            specs.append(_opener_spec(".".join(parts[:-1]), parts[-1], reader))
        elif _walk_addresses_callable_key(walk, parts):
            specs.append(FlagSpec(name=key, metavar="VALUE", note=f"Value for '{key}' in the callable spec."))
        else:
            continue
        existing_names.add(key)
    return specs


def _collect_leaf_tag_argv_specs(
    target: object,
    argv: Sequence[str],
    existing_names: set[str],
) -> list[FlagSpec]:
    """Build FlagSpecs for the flat tagged-leaf flags (``--<leaf>.class``, ``--<leaf>.<param>``) typed in argv.

    An explicit ``class`` tag opens a registered leaf and builds it from its
    ``__init__`` parameters; the flat spelling of that hatch is what the environment
    says with ``PFX_<FIELD>__CLASS`` / ``PFX_<FIELD>__<PARAM>``, and vanilla accepts it
    because its type walk treats a registered leaf structurally -- the tag segment
    through the class key rule, a parameter through the leaf's ``__init__`` fields.
    Registration accepts exactly what that walk accepts: a flag naming no tag and no
    parameter stays unregistered, for the framework to reject as vanilla's
    ``no_such_field`` does.  A registered leaf that *is* the target answers too, at the
    empty prefix (BUG-71): the root has no field to descend from, and its tag flag's
    only segment is the tag -- the walk answers that segment whatever the target.

    Registered only when typed, like a typed call's opener, and for the same reason: a
    registered leaf's ordinary spelling is its scalar, and one flag per ``__init__``
    parameter would clutter ``--help`` for the escape hatch
    (docs-dev/architecture/design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in).

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import (  # noqa: PLC0415
        _looks_like_flag,
        _normalize_eq_args,
        _parse_flag_mode,
        _walk_path,
    )

    specs: list[FlagSpec] = []
    for tok in _normalize_eq_args(list(argv)):
        if not _looks_like_flag(tok):
            continue
        key = tok[2:]
        _path, append_mode, delete_mode = _parse_flag_mode(key)
        if append_mode or delete_mode or key in existing_names:
            # Patch flags are registered by _collect_patch_argv_specs, in the shape
            # their mode demands.
            continue
        parts = key.split(".")
        # Which prefix of the path names a registered leaf? The walk's own answer: the
        # shortest one a way accepting the whole path stood on a registered leaf at,
        # the walk having forked at every union on the way (``UUID | None``). Stone 0 is
        # the root target itself (BUG-71); a struct field answers no -- its sub-flags are
        # registered statically.
        found = min(
            (
                (k, e.stone.node)
                for k, e in _walk_path(target, parts).edges_on_ways(lambda _refusal: False)
                if _is_registered_leaf(e.stone.node)
            ),
            key=operator.itemgetter(0),
            default=None,
        )
        if found is None:
            continue
        j, leaf = found
        leaf_flag = ".".join(parts[:j])
        existing_names.add(key)
        leaf_desc = f"the '{leaf_flag}' registered leaf" if leaf_flag else "the registered leaf target"
        if parts[-1] == _defaults.CLASS_KEY:
            specs.append(
                FlagSpec(
                    name=key,
                    metavar="DOTTED.CLASS.PATH",
                    note=f"Class path opening {leaf_desc} from its constructor parameters.",
                    completer=_make_path_completer([dotted_name(leaf)]),
                ),
            )
        else:
            specs.append(
                FlagSpec(
                    name=key,
                    metavar=parts[-1].upper(),
                    note=f"Constructor parameter '{parts[-1]}' of {leaf_desc}.",
                ),
            )
    return specs


def _collect_patch_argv_specs(  # noqa: C901, PLR0912  # one branch per flag kind (delete/append/tag/patch/cast)
    target: object,
    argv: Sequence[str],
    config_flag: str,
    existing_names: set[str],
) -> list[FlagSpec]:
    """Build FlagSpecs, hidden from ``--help``, for collection-patch flags found in argv.

    Scans for list index/append/delete and dict-subkey flags
    (``--field.N``, ``--field+``, ``--field.N-``, ``--field.key``) whose dotted
    path the *target* type confirms reaches a list, tuple, set, or dict, plus ``.json``
    casts.  Their values are written from argv by ``_parse_cli``, like every flag's.
    Delete flags register value-less (``nargs=0``); an append registers
    ``nargs="*"`` and ``stands_bare``, since it takes zero *or* more items, and a subkey or
    element flag inherits its arity and ``stands_bare`` from the type it addresses --
    multi-token when a field flag of that type would be (``--map.k`` on a
    ``dict[str, list[int]]``), one token on a scalar (``--map.k`` on a ``dict[str, int]``).

    Dev Notes:
        docs-dev/architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity
        docs-dev/architecture/design-decisions/index-spellings-are-hidden-from-help.md#a-flag-argv-registers-is-hidden-from-help
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import (  # noqa: PLC0415
        _addresses_key,
        _locals_keys,
        _looks_like_flag,
        _names_class_key_by_fallback,
        _normalize_eq_args,
        _parse_flag_mode,
        _registered_when_typed,
        _resolve_field_type,
        _walk_target,
        detect_force_cast,
    )

    # Same graft the vanilla parser uses, so `--<key>.<name>` registers through
    # the identical path as any other dict subkey.
    target = _walk_target(target, _locals_keys(target))

    specs: list[FlagSpec] = []
    args = _normalize_eq_args(list(argv))
    for tok in args:
        if not _looks_like_flag(tok):
            continue
        key = tok[2:]
        if _addresses_key(key, config_flag):
            continue  # config files are registered by _collect_config_argv_specs
        if key in existing_names:
            continue
        path, append_mode, delete_mode = _parse_flag_mode(key)
        if not (append_mode or delete_mode):
            path, force_cast = detect_force_cast(path, target)
            if force_cast == "json":
                # .json is registered only when typed. An empty path is the root `--json` cast.
                existing_names.add(key)
                target_desc = f"'{'.'.join(path)}'" if path else "the whole config"
                specs.append(
                    FlagSpec(name=key, metavar="JSON", note=f"Parse the value as JSON for {target_desc}."),
                )
                continue
            if force_cast and not _registered_when_typed(target, path):
                # A scalar cast on a plain leaf field (--host.str): registered only
                # when typed, like `.json`, so `--help` stays clean (BUG-72). Struct,
                # collection, dict, callable and registered-leaf parents keep their
                # own spellings, and their cast spelling stays refused (BUG-93).
                at = _resolve_field_type(target, path)
                if at is not None and _scalar_cast_parent_is_leaf(at):
                    existing_names.add(key)
                    specs.append(
                        FlagSpec(
                            name=key,
                            metavar=SCALAR_CAST_TYPES[force_cast].__name__.upper(),
                            note=f"Force {force_cast!r} type for '{'.'.join(path)}'.",
                        ),
                    )
                continue
            # else: cast on a collection element (--field.N.str) falls through to
            # dynamic collection-patch registration below.
        if not (delete_mode or append_mode or _registered_when_typed(target, path)):
            continue
        existing_names.add(key)
        target_path = ".".join(path)
        if delete_mode:
            specs.append(
                FlagSpec(
                    name=key,
                    nargs=0,
                    note=f"Delete the element or key at '{target_path}'.",
                ),
            )
        elif append_mode:
            # nargs="*" and yet legal with no item at all: the shape no clicklike option
            # can express, so `stands_bare` tells the adapters to drop the bare
            # occurrences from the argv their framework parses
            # (docs-dev/architecture/cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare).
            specs.append(
                FlagSpec(
                    name=key,
                    nargs="*",
                    metavar="ITEM",
                    stands_bare=True,
                    note=f"Append element(s) to the list at '{target_path}'.",
                ),
            )
        elif _names_class_key_by_fallback(target, path):
            # A tag takes the one class-path token vanilla's scan consumes for it.
            specs.append(
                FlagSpec(
                    name=key,
                    metavar="DOTTED.CLASS.PATH",
                    note=f"Class path written at '{target_path}', for build() to judge.",
                ),
            )
        else:
            # A subkey or element flag has the shape a field flag of the type it addresses
            # has: a run, a fixed count, or one token, which leaves the token after its
            # value a stray (BUG-179, BUG-198,
            # docs-dev/architecture/cli-adapters/collection-patch-parity.md#collection-patch-parity).
            at = _resolve_field_type(target, path)
            element = FlagSpec(
                name=key,
                metavar="VALUE",
                note=f"Set the collection element at '{target_path}'.",
            )
            specs.append(_shaped(element, at))
    # Registered only because argv spells it: help would merely echo the argv back, so it
    # lists none of them, whatever the kind or the node they patch (Q-2).
    for spec in specs:
        spec.hidden = True
    return specs


def _collect_loop_typed_specs(
    target: object,
    argv: Sequence[str],
    config_flag: str,
    below: MergeDict,
    existing_names: set[str],
) -> list[FlagSpec]:
    """Build the FlagSpecs of the flags argv spells below a node naming a class, typed by vanilla's loop.

    Vanilla's loop writes the adapters' CLI channel, and types a flag below a node by the
    class argv or a lower layer names there (*below*); the declared types alone cannot. So
    registration runs that loop over argv, as the merge will, and registers each flag the
    naming typed apart from the declared types in the shape of its widest occurrence: argv
    restating a naming may type one flag twice, and the framework must bind at least the
    tokens vanilla takes. The run stops at the first error, which the merge raises, and
    warns of nothing, which the merge warns of: a token too large for a float warns once.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import _parse_cli, _resolve_field_type  # noqa: PLC0415

    typed: dict[str, list[Any]] = {}

    def observe(path: list[str], ft: Any) -> None:
        typed.setdefault(".".join(path), []).append(ft)

    with contextlib.suppress(Exception), warnings.catch_warnings():
        warnings.simplefilter("ignore", ConfargWarning)
        _parse_cli(argv, target, "", config_flag, host_parsed=True, below=below, observe=observe)
    specs: list[FlagSpec] = []
    for name, types in typed.items():
        widest = max(types, key=_arity)
        if name in existing_names or widest == _resolve_field_type(target, name.split(".")):
            continue
        with contextlib.suppress(Exception):
            specs.append(_build_leaf_spec(name, widest, _resolve_type(widest), HelpParts(), None, ""))
            existing_names.add(name)
    return specs


def bound_counts(
    specs: Iterable[FlagSpec],
    cli_prefix: str,
    count: Callable[[FlagSpec], int | None],
) -> dict[str, int | None]:
    """Return how many tokens a framework binds to one occurrence of each flag in *specs*, as registered.

    *count* is the adapter's own reading of a spec, written beside the translation that gives
    the framework the spec's token count, so the two cannot disagree; ``None`` is a run. Keyed
    by the name vanilla's loop strips a flag to: the dotted path, *cli_prefix* off, and ``""``
    for the bare ``--<cli_prefix>`` flag setting a root whole.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    head = f"{cli_prefix}." if cli_prefix else ""
    return {("" if spec.name == cli_prefix else spec.name.removeprefix(head)): count(spec) for spec in specs}


def host_count(
    counts: Mapping[str, int | None],
    name: str,
    tp: Any,
    count: Callable[[FlagSpec], int | None],
) -> int | None:
    """Return how many tokens the framework bound to an occurrence of the flag *name*, typed *tp* by vanilla's loop.

    What registration registered comes first (:func:`bound_counts`): a flag below a node naming
    a class can be registered wider than one occurrence of it is typed. A flag it did not
    register, on a parse result confarg registered nothing on, is counted by the shape
    :func:`_shaped` gives a flag of *tp*, which is the shape registration would have given it.

    Dev Notes:
        docs-dev/architecture/cli-adapters/model.md#argv-is-the-only-writer
    """
    return counts[name] if name in counts else count(_shaped(FlagSpec(name=name), tp))


#: The attributes of a spec that say how many tokens it binds and how it reads them.
_SHAPE_FIELDS = ("nargs", "whole_value", "stands_bare", "refuses_bare", "usage", "metavar", "choices")


def widen_static(static: list[FlagSpec], dynamic: list[FlagSpec]) -> tuple[list[FlagSpec], list[FlagSpec]]:
    """Return the static and dynamic specs a framework is given, a static flag a naming types wider re-shaped.

    The static walk registers a field by its declared type; a node's naming may type the same
    flag wider (``x: int`` widened to ``list[int]`` by the subclass a tag names), and vanilla's
    loop then consumes the wider run (:func:`_collect_loop_typed_specs`). Every loader keeps the
    first spec of a name, so the static flag takes the dynamic spec's shape, its name, group and
    help kept, and the dynamic spec is dropped (BUG-272).

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters
    """
    registered = {spec.name: spec for spec in static}
    wider = {
        spec.name: spec
        for spec in dynamic
        if spec.name in registered and _spec_arity(spec) > _spec_arity(registered[spec.name])
    }
    widened = [
        dataclasses.replace(spec, **{f: getattr(wider[spec.name], f) for f in _SHAPE_FIELDS})
        if spec.name in wider
        else spec
        for spec in static
    ]
    return widened, [spec for spec in dynamic if spec.name not in wider]


def registered_flags(
    target: object,
    options: _defaults._Options,
    below: MergeDict,
    *,
    config_subkeys: bool = True,
    quiet: bool = False,
) -> list[FlagSpec]:
    """Return every flag ``populate_*`` registers for *target*: the static specs, then the dynamic ones.

    The one spelling of the registration walk every adapter loads: static specs first, then the
    argv-derived ones, widened as :func:`widen_static` says. Every loader keeps the first spec of a
    name, so loading this list once registers what loading the two halves in turn does.

    Args:
        target: The type whose fields to register.
        options: The caller's resolved options; ``argv``, ``cli_prefix`` and ``config_flag`` are read.
        below: What the layers below argv hold, merged (:func:`~confarg.cli._sources.registration_inputs`).
        config_subkeys: Whether to register the ``--<config_flag>.<path>`` flags of every mount point.
        quiet: Whether a failing dynamic scan is logged rather than warned: a shell completing a line
            would show the warning on the terminal, mid-line (:func:`build_dynamic_flags`).
    """
    cli_prefix = options.cli_prefix or ""
    static = build_static_flags(
        target,
        argv=options.argv,
        cli_prefix=cli_prefix,
        config_flag=options.config_flag,
        config_subkeys=config_subkeys,
        below=below,
    )
    if quiet:
        try:
            dynamic = _dynamic_flags(
                target,
                options.argv,
                cli_prefix=cli_prefix,
                config_flag=options.config_flag,
                below=below,
            )
        except Exception:  # noqa: BLE001  # best-effort as build_dynamic_flags is, with no warning on the terminal
            _log.debug("dynamic flag registration failed", exc_info=True)
            dynamic = []
    else:
        dynamic = build_dynamic_flags(
            target,
            options.argv,
            cli_prefix=cli_prefix,
            config_flag=options.config_flag,
            below=below,
        )
    static, dynamic = widen_static(static, dynamic)
    return static + dynamic


def _collect_unentered_argv_specs(
    target: object,
    argv: Sequence[str],
    existing_names: set[str],
) -> list[FlagSpec]:
    """Build the FlagSpecs typed in argv below a node the static walk did not enter.

    The static walk stops at a node already on its path, so a type that holds itself
    (``child: Node | None``) registers ``--child`` and not ``--child.a``. Walking it again with
    that stop lifted along every path argv types reaches each typed flag at the depth vanilla
    reads it, in the shape the static walk gives it there. Only typed names the static walk
    did not register are kept, and with no group, as the other argv-scanned flags.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered
    """
    # Imported here: a module-level import would create an import cycle with _parse_cli.
    from confarg._parse_cli import _looks_like_flag, _normalize_eq_args  # noqa: PLC0415

    typed = frozenset(tok[2:] for tok in _normalize_eq_args(list(argv)) if _looks_like_flag(tok))
    if not typed:
        return []
    static = {spec.name for spec in _collect_struct_specs(target, "")}
    specs: list[FlagSpec] = []
    for spec in _collect_struct_specs(target, "", descent=_Descent(typed=typed).entering([target])):
        if spec.name in typed and spec.name not in static and spec.name not in existing_names:
            existing_names.add(spec.name)
            specs.append(dataclasses.replace(spec, group=None, group_description=""))
    return specs


def build_dynamic_flags(
    target: object,
    argv: Sequence[str],
    *,
    cli_prefix: str = "",
    config_flag: str = _defaults.CONFIG_FLAG,
    below: MergeDict | None = None,
) -> list[FlagSpec]:
    """Build CLI flags discoverable only from argv.

    Scans ``argv`` and any config files it references for ``--<field>.bind``,
    ``--<field>.class``, and ``--<field>.call`` tokens.  For each found path, imports
    the target and generates :class:`~confarg.cli.argparse.FlagSpec` objects for its
    parameters (``--<field>.<param>``: the target's arguments).

    Also registers a spec for every ``--<config_flag>.<subpath>[+]`` token found
    in ``argv``, so scoped and append config-file flags at any depth are accepted
    by the host framework (duplicates of static flags are skipped at load time).

    Also registers the collection-patch flags (``--field.N``, ``--field+``,
    ``--field.N-``, ``--field.key``) and ``.json`` casts found in ``argv``, the
    flat tagged-leaf flags (``--<leaf>.class``, ``--<leaf>.<param>``), the union-tag
    flags the walk reaches by its fallback (``--<path>.class``) at any other path, and
    the flags below a node the static walk did not enter because it was already on the
    path (``--child.child.a`` on a type that holds itself).

    Registration is best-effort: no exception escapes into ``populate_*``.  A failure
    returns no dynamic flag and emits a :class:`~confarg.exceptions.ConfargWarning`
    naming it, since otherwise the only symptom is the host framework later rejecting a
    flag that should exist.  Turn it into an error with
    ``warnings.filterwarnings("error", ConfargWarning)``.

    Args:
        target: The top-level dataclass type.
        argv: The CLI argument list seen so far (e.g. ``sys.argv[1:]`` at
            completion time, or the full argv at parse time).
        cli_prefix: Namespace the flags live under.  argv is stripped of it before
            the scan, so the dotted paths resolve against *target*, and the specs
            are renamed back into the namespace on the way out.
        config_flag: Name of the config-file flag.
        below: What the layers below argv hold, merged
            (:func:`confarg._pipeline.below_argv`): the classes they name type the flags
            below. ``None`` reads argv's ``--config`` files for them.

    Returns:
        A list of additional :class:`~confarg.cli.argparse.FlagSpec` objects.

    Dev Notes:
        docs-dev/architecture/cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags
    """
    try:
        return _dynamic_flags(target, argv, cli_prefix=cli_prefix, config_flag=config_flag, below=below)
    except Exception as exc:  # noqa: BLE001 — best-effort; must not crash populate_parser
        warnings.warn(
            f"Dynamic CLI flag registration failed ({type(exc).__name__}: {exc});"
            " no dynamic flags were registered, so flags discoverable only from argv"
            " (collection patches, '.json' casts, callable arguments, scoped"
            f" --{config_flag} flags) may be rejected as unknown.",
            ConfargWarning,
            stacklevel=2,
        )
        return []


def _dynamic_flags(
    target: object,
    argv: Sequence[str],
    *,
    cli_prefix: str,
    config_flag: str,
    below: MergeDict | None,
) -> list[FlagSpec]:
    """Return :func:`build_dynamic_flags`' flags, raising what the scan raises.

    The caller says how a failure is reported: a warning on a run, a debug log while completing.
    """
    # Strip first: the scans below resolve dotted paths against *target*, which
    # knows nothing of the prefix (docs-dev/architecture/cli-parsing/cli-prefix.md#cli_prefix).
    argv_list = strip_argv_prefix(argv, cli_prefix)
    # A subclass is invisible to the walks below until its module has run, and the
    # tag is the only thing that says which module that is
    # (docs-dev/architecture/design-decisions/a-named-tag-is-imported-before-registration.md).
    # Read once, for the import and the walks below alike.
    if below is None:
        below = _partial_config_from_argv(argv_list, config_flag) if config_flag else {}
    config_dict = below
    import_tagged_classes(argv_list, target, config_flag=config_flag, below=below)

    existing_names: set[str] = set()
    # First: the flags below a node naming a class are typed as vanilla's loop types them.
    result = _collect_loop_typed_specs(target, argv_list, config_flag, config_dict, existing_names)
    # Then, as the static flags it stands in for are loaded before every other dynamic one.
    result += _collect_unentered_argv_specs(target, argv_list, existing_names)
    for field_flag, target_path, mode, grouped in _callable_argument_targets(
        target,
        argv_list,
        config_dict,
        config_flag,
    ):
        result.extend(
            _collect_callable_field_specs(field_flag, target_path, mode, existing_names, grouped=grouped, outer=target),
        )
    result.extend(_collect_callable_key_argv_specs(target, argv_list, existing_names))
    result.extend(_collect_leaf_tag_argv_specs(target, argv_list, existing_names))
    if config_flag:
        result.extend(_collect_config_argv_specs(argv_list, config_flag))
    result.extend(_collect_patch_argv_specs(target, argv_list, config_flag, existing_names))
    return apply_prefix(result, cli_prefix)
