# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Callable resolution and serialization.

Dev Notes:
    docs-dev/architecture/callables.md
"""

from __future__ import annotations

import collections.abc
import contextlib
import functools
import inspect
import types
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final, NoReturn, get_args, get_type_hints

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

from confarg import _defaults
from confarg._conformance import call_conforms, class_satisfies
from confarg._depth import MAX_DEPTH, Copies, refuse_overflow
from confarg._import import _import_dotted, dotted_name, has_dotted_name, imports_back
from confarg._types import (
    _VARIADIC_KINDS,
    _callback_signature,
    _CallShape,
    _expected_call_signature,
    _is_callback_protocol,
    _is_struct,
    _KeywordOfAParameterError,
    _PositionalGapError,
    _resolve_type,
    _spell_type,
    _src_type,
    _variadic_member_type,
)
from confarg.exceptions import (
    ConfargError,
    FieldPath,
    SymbolImportError,
    SymbolNotFoundError,
    TypeCoercionError,
    _spell_field_path,
    _spelled_where,
    var_keyword_hint,
)


@dataclass(frozen=True)
class _SpecContext:
    """Where a callable spec sits, and how the arguments it names are built.

    Attributes:
        path: The spec's construction path, which messages name and its arguments are built below.
        construct_fn: The typed construction the arguments go through.
    """

    path: FieldPath
    construct_fn: Any

    @property
    def where(self) -> str:
        """Return the spec's path as messages spell it."""
        return _spell_field_path(self.path)

    def at(self, key: str) -> _SpecContext:
        """Return this context one *key* deeper."""
        return replace(self, path=(*self.path, key))

    def construct(self, tp: Any, value: Any) -> Any:
        """Build *value* as *tp* at this context's path."""
        return self.construct_fn(tp, value, path=self.path)

    def instantiate(self, cls: type, kwargs: dict, name: str, opener: str) -> Any:
        """Build exactly *cls* from *kwargs* at this context's path, whatever subclasses it has.

        *name* is the class as the spec wrote it, and *opener* the key that named it.

        Dev Notes:
            docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#class-names-the-type-it-builds
        """
        from confarg.typedload._construct import construct_named_class  # noqa: PLC0415  # import cycle

        return construct_named_class(cls, kwargs, path=self.path, name=name, opener=opener)


def _instance_method_owner(path_str: str) -> type | None:
    """Return the class whose instance method the dotted *path_str* names, or None.

    The owner is the class the path names before its last segment, so a method a base
    defines is owned by the subclass the path names. The last segment must be a function
    that class holds, its own or a base's: a static or class method needs no instance, and
    ``__init__`` is read as a plain function. A path whose parent is a module or an instance
    names no instance method.

    Dev Notes:
        docs-dev/architecture/callables.md#auto-binding
    """
    owner_path, _, name = path_str.rpartition(".")
    if not owner_path or name == "__init__":
        return None
    try:
        owner = _import_dotted(owner_path)
    except SymbolImportError:
        return None
    if not isinstance(owner, type):
        return None
    attr = inspect.getattr_static(owner, name, None)
    return owner if isinstance(attr, types.FunctionType) else None


def _reads_back_from(path_str: str, value: Any) -> bool:
    """Check that the dotted *path_str*, read as a callable spec, yields *value* again.

    Imports the path rather than resolving it, so nothing is built: an instance method
    (:func:`_instance_method_owner`) reads back bound to a new owner, so *value* must be that
    method's function bound to an instance of exactly that owner. What the owner holds is not
    checked: :func:`_serialize_callable` writes it beside the path. Anything else reads back as
    what the path imports (:func:`imports_back`).

    Dev Notes:
        docs-dev/architecture/callables.md#a-path-is-written-only-when-it-reads-back
    """
    owner = _instance_method_owner(path_str)
    if owner is None:
        return imports_back(path_str, value)
    return inspect.ismethod(value) and type(value.__self__) is owner and imports_back(path_str, value.__func__)


def _target_signature(path_str: str) -> inspect.Signature:
    """Return the signature of the callable a dotted ``bind:`` or ``call:`` target yields, building nothing.

    The callable :func:`_import_target` resolves: a class is called as it is, so its
    signature has no receiver, and an instance method is bound to its owner first
    (:func:`_instance_method_owner`), so its receiver goes, whatever it is named. Any other
    function keeps every parameter it declares, a ``self`` included. The owner is not built:
    the method is bound to a stand-in, which only the receiver's position depends on.

    Raises:
        SymbolImportError: If *path_str* does not import.
        ValueError: If the callable cannot be inspected.
        TypeError: If what *path_str* names is not callable.

    Dev Notes:
        docs-dev/architecture/callables.md#one-coercion-route
    """
    obj = _import_dotted(path_str)
    if _instance_method_owner(path_str) is not None:
        obj = types.MethodType(obj, object())
    return inspect.signature(obj)


def target_parameter_types(path_str: str) -> dict[str, Any]:
    """Return the annotation of each parameter a dotted ``bind:`` or ``call:`` target takes, building nothing.

    The parameters :func:`_target_signature` lists, read from the object :func:`_hints_source`
    names, as :func:`argument_types` reads them off a built target, a ``*args`` or ``**kwargs``
    as its member (:func:`_argument_members`). A parameter with no annotation is left out: its
    argument is read as ``Any``.

    Raises:
        SymbolImportError: If *path_str* does not import.
        ValueError: If the callable cannot be inspected.
        TypeError: If what *path_str* names is not callable.
        NameError: If an annotation names nothing.
    """
    params = _target_signature(path_str).parameters
    return _argument_members(params, get_type_hints(_hints_source(_import_dotted(path_str))))


def argument_types(target: Any) -> dict[str, Any]:
    """Return the type each argument of the callable *target* under ``args`` is read as, by its name.

    The annotation of each parameter a caller fills, read from the object :func:`_hints_source`
    names, and the member type of its ``*args`` and ``**kwargs`` (:func:`_argument_members`). A
    name it leaves out is read as ``Any``: one no annotation types, every non-variadic one of a
    target whose annotations cannot be read, and every one of a target whose signature cannot
    be. Construction builds an argument by it
    (:func:`_coerce_kwargs`) and the dump writes one by it (:func:`_serialize_callable`), so an
    argument reads back as what it was written as.

    Dev Notes:
        docs-dev/architecture/callables.md#one-coercion-route
    """
    try:
        params = inspect.signature(target).parameters
    except (ValueError, TypeError):
        return {}
    try:
        hints = get_type_hints(_hints_source(target))
    except (ValueError, TypeError, NameError, AttributeError):
        hints = {}
    return _argument_members(params, hints)


def _argument_members(params: Mapping[str, inspect.Parameter], hints: Mapping[str, Any]) -> dict[str, Any]:
    """Return the type of each member of *params* the annotations in *hints* type, by its name.

    A parameter a caller fills is typed by its annotation, an unannotated one left out; a
    ``*args`` or a ``**kwargs`` is always a member, typed as a struct reads it
    (:func:`~confarg._types._variadic_member_type`), its values ``Any`` when unannotated.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
    """
    out: dict[str, Any] = {}
    for p in params.values():
        if p.kind in _VARIADIC_KINDS:
            out[p.name] = _variadic_member_type(p.kind, _resolve_type(hints.get(p.name, Any)))
        elif p.name in hints:
            out[p.name] = hints[p.name]
    return out


def _maybe_bind_method(func: Any, path_str: str, where: str) -> Any:
    """Bind *func* to an owner built with no arguments when *path_str* names an instance method.

    Returns func unchanged when it is no instance method (:func:`_instance_method_owner`).
    Raises when the owner requires constructor arguments: the message gives the ``classfn:``
    spec that builds the owner with them, the constructor's parameters listed in it.
    """
    from confarg.typedload._phase import method_of  # noqa: PLC0415  # import cycle

    owner = _instance_method_owner(path_str)
    if owner is None:
        return func
    try:
        instance = _owner_built_bare(owner)
    except TypeError as e:
        spec = "\n".join(filter(None, [f"  classfn: {path_str}", _format_constructor_params(owner)]))
        msg = (
            f"Cannot instantiate {owner.__qualname__!r} with no arguments at {_spelled_where(where)}: {e}.\n"
            f"{path_str} is an instance method, so its owner is built with no arguments. To build"
            f" {owner.__qualname__} with arguments, name the method with 'classfn:', its other keys"
            f" the constructor's arguments:\n{spec}\n"
            "Under 'bind:' or 'call:', that spec is the target, and the mapping under 'args' holds"
            " the method's own arguments."
        )
        raise TypeCoercionError(msg) from e
    return method_of(instance, path_str.rpartition(".")[2])


def _owner_built_bare(owner: type) -> Any:
    """Return *owner* built with no arguments; in the dry pass, its stand-in, once its signature takes none.

    Raises:
        TypeError: If *owner* takes no empty call.
    """
    from confarg.typedload._phase import Phase, phase, unbuilt, user_code  # noqa: PLC0415  # import cycle

    if phase() is Phase.DRY:
        with contextlib.suppress(ValueError):  # a signature inspect cannot read: the call is met for real
            inspect.signature(owner).bind()
        return unbuilt(owner)
    with user_code():
        return owner()


def _fillable_params(
    params: Mapping[str, inspect.Parameter],
    *,
    required: bool | None = None,
) -> list[inspect.Parameter]:
    """Return the parameters a caller fills one argument each: all but ``*args`` and ``**kwargs``.

    *required* keeps only those without a default when true, only those with one when
    false, and every one when None. *params* is a signature's ``parameters``, so a receiver
    is in it only when the callable really declares one (an unbound function's ``self``).
    """
    return [
        p
        for p in params.values()
        if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        and (required is None or required is (p.default is inspect.Parameter.empty))
    ]


def _format_constructor_params(cls: type) -> str:
    """Return a YAML-like listing of *cls*'s constructor parameters, the required ones first."""
    try:
        sig = inspect.signature(cls)
    except (ValueError, TypeError):
        return "  # (constructor parameters cannot be inspected)"

    lines = []
    for p in _fillable_params(sig.parameters, required=True):
        type_hint = f"  # {p.annotation.__name__}" if isinstance(p.annotation, type) else ""
        lines.append(f"  {p.name}: <value>{type_hint}")
    for p in _fillable_params(sig.parameters, required=False):
        type_hint = f"  # {p.annotation.__name__}, optional" if isinstance(p.annotation, type) else "  # optional"
        lines.append(f"  # {p.name}: {p.default!r}{type_hint}")
    return "\n".join(lines)


def _resolve_callable_spec(spec: Any, tp: Any, path: FieldPath, construct_fn: Any) -> Any:
    """Resolve a Callable value from a raw spec (string or dict).

    Bare string:
      - If the import resolves to a class → the class itself is the callable
        (factory-like): return functools.partial(cls). Calling it constructs an
        instance. To use an *instance* as the callable, use the dict form the class key
        opens. When the Callable declares a concrete return type the class cannot produce,
        this raises and points at that form.
      - Otherwise (function/method) → use as-is.

    Dict with 'bind' key:
      - The target, resolved as a bare string is (or, when it is a dict, as a callable spec
        of its own), with the kwargs under 'args' partially applied: functools.partial(target,
        **args). With no argument, the target itself, so '{bind: T}' and 'T' are one spec.

    Dict with the class key:
      - Instantiate the class with the other keys as its fields; the instance is the
        callable (it must define __call__).

    Dict with 'call' key:
      - Call the target (a dotted path, or a callable spec of its own) with the kwargs
        under 'args', and read its value as configuration written in its place: a callable
        as it is, a dotted path or a spec as above, its signature checked.

    Dict with 'classfn' key:
      - Build the owner of the instance method it names from the other keys; the bound
        method is the callable.
    """
    where = _spell_field_path(path)
    if isinstance(spec, str):
        result = _resolve_bare_string(str(spec), where, tp)
    elif isinstance(spec, dict):
        if opens_a_call(spec):
            # Construction reads the call's value as this Callable, its signature checked there.
            return _resolve_call_spec(spec, tp, _SpecContext(path, construct_fn))
        result = _resolve_dict_spec(spec, tp, _SpecContext(path, construct_fn))
    elif callable(spec):
        if isinstance(spec, type):
            _refuse_unproducible_class(spec, f"{spec.__module__}.{spec.__qualname__}", where, tp)
        result = spec
    else:
        raise TypeCoercionError.wrong_shape(_src_type(spec), spec, "Callable", "a callable, str or dict", where)
    if not callable(result):
        raise TypeCoercionError.not_callable(spec, result, where)
    _check_callable_signature(result, tp, where)
    return result


def _import_target(path_str: str, path: str, callable_tp: Any) -> Any:
    """Import the target a bare string, a ``bind:`` or a ``call:`` spec names: a class, or a function.

    A class is returned as it is, to be used factory-like. Raises ``TypeCoercionError``
    pointing at the form the class key opens when *callable_tp* declares a concrete return type
    (including ``None``) that the class cannot produce; a bare or abstractly-typed
    Callable, or no Callable at all (None, as for a ``call:``), is not checked. An instance
    method is bound to an owner built with no arguments (:func:`_maybe_bind_method`); any
    other function is returned as it is.
    """
    obj = _import_dotted(path_str)
    if isinstance(obj, type):
        _refuse_unproducible_class(obj, path_str, path, callable_tp)
        return obj
    return _maybe_bind_method(obj, path_str, path)


def _refuse_unproducible_class(cls: type, name: str, path: str, callable_tp: Any) -> None:
    """Refuse the class *cls*, *name* in the message, reaching the Callable *callable_tp* at *path* as its factory.

    The one check a class meets wherever it comes in: named by a dotted path (:func:`_import_target`),
    handed as an object in data, or returned by a ``call:``, which construction reads as the same Callable.

    Raises:
        TypeCoercionError: When the Callable declares a return type *cls* cannot produce
            (:func:`_unproducible_return`).

    Dev Notes:
        docs-dev/architecture/callables.md#class-as-factory-versus-class-as-instance
    """
    required = _unproducible_return(cls, callable_tp)
    if required is not None:
        raise TypeCoercionError.class_as_factory(name, path, required)


def _resolve_target(target: Any, tp: Any, ctx: _SpecContext, opener: str) -> Any:
    """Return the callable that the ``bind:`` or ``call:`` *opener* of a spec at *ctx* names.

    *target* is a dotted path, imported by :func:`_import_target` and checked against the
    Callable *tp* (None checks nothing), or a callable spec of its own, resolved one key
    below the spec. Anything else is refused.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    if isinstance(target, str):
        return _import_target(target, ctx.where, tp)
    if isinstance(target, dict):
        target_ctx = ctx.at(opener)
        # A call's value here is the target, not the field: a bare Callable, whose call shape is its own.
        obj = _resolve_dict_spec(target, collections.abc.Callable if opens_a_call(target) else tp, target_ctx)
        if not callable(obj):
            where = _spelled_where(target_ctx.where)
            msg = f"{opener!r} target at {where}: {target!r} resolved to {obj!r}, which is not callable."
            raise TypeCoercionError(msg)
        return obj
    msg = (
        f"{opener!r} at {_spelled_where(ctx.where)} takes a dotted path or a callable spec, got {_src_type(target)}."
        f" The target's arguments go under 'args': {{{opener}: <target>, args: {{<name>: <value>}}}}."
    )
    raise TypeCoercionError(msg)


def _as_callable(target: Any) -> Any:
    """Return *target* as the callable a spec with nothing to apply yields: a class as a bare factory."""
    return functools.partial(target) if isinstance(target, type) else target


def _resolve_bare_string(path_str: str, path: str, callable_tp: Any = None) -> Any:
    """Resolve a bare import-path string to a callable.

    A class resolves to the class itself, used factory-like: return
    functools.partial(cls) with no pre-bound kwargs, so calling it constructs an
    instance. To use an instance as the callable, use the dict form the class key opens.
    Functions and methods are used as-is (see :func:`_import_target`).
    """
    return _as_callable(_import_target(path_str, path, callable_tp))


def _unproducible_return(cls: type, callable_tp: Any) -> str | None:
    """Describe the Callable's declared return type when a bare ``cls`` factory can't produce it.

    Returns a short human description (e.g. ``'_Optimizer'``, ``'None'``) when ``cls``
    used factory-like would yield the wrong type, or ``None`` when it is a valid factory
    — including when the Callable declares no concrete return type (bare ``Callable``,
    ``Callable[..., TypeVar]``), in which case the user is trusted.

    Note: ``get_args`` reports the return of ``Callable[..., None]`` as the object
    ``None`` (not ``NoneType``), so a lookup answering ``None`` for a bare ``Callable``
    could not tell the two apart; the raw args are inspected here instead.
    """
    if callable_tp is None:
        return None
    ret = _declared_return(callable_tp)
    if ret is inspect.Signature.empty:
        return None  # bare Callable: nothing to check against
    if ret is None:
        return "None"  # Callable[..., None]: a constructed instance is never None
    ret = _resolve_type(ret)
    if not isinstance(ret, type) or ret is type(None):
        return None  # TypeVar / special form: trust the user
    if class_satisfies(cls, ret):
        return None  # valid factory
    return ret.__qualname__


def _declared_return(callable_tp: Any) -> Any:
    """Return the return type the Callable *callable_tp* declares, ``inspect.Signature.empty`` when it declares none.

    A callback Protocol declares it on ``__call__``; ``Callable[..., None]`` declares the object ``None``.
    """
    if _is_callback_protocol(callable_tp):
        return _callback_signature(callable_tp).return_annotation
    _callable_min_args = 2
    args = get_args(_resolve_type(callable_tp))
    return args[1] if len(args) >= _callable_min_args else inspect.Signature.empty


def _unknown_argument_names(target: Any, names: Iterable[str]) -> tuple[list[str], set[str]]:
    """Return those of *names* the callable *target* takes no argument by, sorted, and the names it takes.

    The names it takes are its parameters', ``*args`` and ``**kwargs`` included, each a member
    of its own; nothing is unknown where the signature cannot be read.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it
    """
    try:
        params = inspect.signature(target).parameters
    except (ValueError, TypeError):
        return [], set()
    valid = set(params)
    return sorted(set(names) - valid), valid


def _coerce_kwargs(target: Any, kwargs: dict, ctx: _SpecContext, *, kind: str, subject: str) -> dict:
    """Validate and typed-construct kwargs against a callable's signature.

    Shared by 'call', the class key (factory), and 'bind' kwargs: unknown keys raise, and
    each value is built through *ctx*, one key below its path, as the type
    :func:`argument_types` reads it as. Where the target takes ``**kwargs``, the refusal says
    an extra keyword goes under it.

    Dev Notes:
        docs-dev/architecture/callables.md#one-coercion-route
    """
    from confarg.typedload._phase import argument_signature_unknown  # noqa: PLC0415  # import cycle

    if argument_signature_unknown(target):
        return kwargs  # the value of a call, in the dry pass: its arguments are checked once it is made
    invalid, valid = _unknown_argument_names(target, kwargs)
    if invalid:
        where = _spelled_where(ctx.where)
        msg = f"Unknown {kind} {invalid} for {subject} at {where}. Valid parameters: {sorted(valid)}."
        var = _CallShape.of(inspect.signature(target).parameters.values()).var.keyword
        if var is not None:
            msg += var_keyword_hint(subject, var, invalid[0])
        raise TypeCoercionError(msg)
    types = argument_types(target)
    return {k: ctx.at(k).construct(_resolve_type(types.get(k, Any)), v) for k, v in kwargs.items()}


def _split_arguments(target: Any, kwargs: dict, ctx: _SpecContext) -> tuple[list[Any], dict[str, Any]]:
    """Return the built *kwargs* of a ``bind:`` or ``call:`` as the arguments *target* takes by position and by keyword.

    :meth:`~confarg._types._CallShape.arguments` decides, as it does for a struct's members, so
    a positional-only parameter is reached by name (BUG-156), the ``*args`` list follows the
    positional ones and the ``**kwargs`` mapping joins the keywords. A target whose signature
    cannot be read takes them all by keyword.

    Raises:
        TypeCoercionError: If a positional parameter before a set positional-only one or a
            non-empty ``*args`` is unset and has no default, so that no call reaches the later
            one, or if a key under ``**kwargs`` names a parameter of its own.

    Dev Notes:
        docs-dev/architecture/callables.md#arguments-go-by-position-where-they-can
    """
    try:
        sig = inspect.signature(target)
    except (ValueError, TypeError):
        return [], kwargs
    subject = getattr(target, "__qualname__", None) or repr(target)
    try:
        return _CallShape.of(sig.parameters.values()).arguments(kwargs)
    except _PositionalGapError as e:
        raise TypeCoercionError.positional_gap(e.unset, e.later, subject, ctx.where) from None
    except _KeywordOfAParameterError as e:
        where = ctx.at(e.var).at(e.name).where
        raise TypeCoercionError.keyword_of_a_parameter(e.name, e.var, subject, where) from None


def _resolve_call_kwargs(func: Any, kwargs: dict, ctx: _SpecContext) -> dict:
    """Coerce and validate kwargs against func's signature using typed construction."""
    subject = repr(getattr(func, "__qualname__", repr(func)))
    return _coerce_kwargs(func, kwargs, ctx, kind="kwargs", subject=subject)


def _call_factory(target: Any, call_kwargs: dict, ctx: _SpecContext) -> Any:
    """Call the target a ``call:`` spec at *ctx* names with ``call_kwargs`` and return its value, unchecked.

    The target resolves as a ``bind:`` target does (:func:`_resolve_target`), with no
    Callable to check a class against: calling a class builds the instance. The arguments
    are built below ``args``, where the spec holds them.
    """
    from confarg.typedload._phase import (  # noqa: PLC0415  # import cycle
        ConstructorFailed,
        Phase,
        phase,
        unknown,
        user_code,
        user_code_failed,
    )

    func = _resolve_target(target, None, ctx, _defaults.CALL_KEY)
    args_ctx = ctx.at(_defaults.ARGS_KEY)
    args, kwargs = _split_arguments(func, _resolve_call_kwargs(func, call_kwargs, args_ctx), args_ctx)
    current = phase()
    if current is Phase.DRY:
        return unknown()
    try:
        with user_code():
            return func(*args, **kwargs)
    except Exception as e:  # noqa: BLE001  # the user's code: every exception leaves by one rule
        raised = user_code_failed(e, repr(target) if isinstance(target, str) else "the target", "calling", ctx.path)
        if current is Phase.ONE_PASS:
            raise raised  # noqa: B904  # chained to e where it is a refusal, e itself otherwise
        raise ConstructorFailed(e, raised) from None


def _resolve_call_spec(spec: dict, tp: Any, ctx: _SpecContext) -> Any:
    """Resolve the ``call:`` *spec* of a Callable *tp*: call its target, and read its value as *tp*.

    The value is configuration written in the spec's place (:func:`_call_value`): a callable
    is taken as it is, a dotted path or a spec is read as a Callable reads one, each checked
    against *tp*'s call shape; anything else is refused as a file writing it is. *tp* is the
    field's Callable, or a bare ``Callable`` where the spec is the target of another opener.
    The result keeps no trace of the spec: it dumps as what it is, never as the call.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-calls-value-is-read-by-construction.md#a-calls-value-is-configuration-written-in-its-place
    """
    return ctx.construct(tp, _call_value(spec, tp, ctx))


#: The openers that compute over a target: its arguments are the mapping under ``args``.
_COMPUTATION_OPENERS = (_defaults.BIND_KEY, _defaults.CALL_KEY)


#: The opener keys of a spec: ``bind``, ``class``, ``call`` and ``classfn``. The class key is the
#: class opener: one key names the class to build from the keys beside it, whether a struct, a
#: Callable or an ``Any`` reads it (docs-dev/architecture/design-decisions/one-class-key-in-every-role.md).
OPENERS: Final = (_defaults.BIND_KEY, _defaults.CLASS_KEY, _defaults.CALL_KEY, _defaults.CLASSFN_KEY)

#: The openers that build an object, ``class`` and ``classfn``: the other keys of their spec are fields.
OBJECT_OPENERS: Final = (_defaults.CLASS_KEY, _defaults.CLASSFN_KEY)


def refuse_a_field_spelling_an_object_opener(fields: Mapping[str, Any], cls: type, whose: str, opener: str) -> None:
    """Refuse the *fields* of *cls* written beside the object *opener* when one is spelled like an object opener.

    The class key and ``classfn`` each take every other key as a field, so a field spelled like
    either reads back as a second opener, which no spec holds beside its own. *whose* says
    whose class *cls* is, in the reason: a callable's, an owner's, or what an ``Any`` holds.

    Raises:
        ConfargError: If a field is spelled like an object opener.

    Dev Notes:
        docs-dev/architecture/callables.md#an-openers-word-is-never-an-argument
    """
    spelled = next((k for k in OBJECT_OPENERS if k in fields), None)
    if spelled is not None:
        reason = (
            f"{whose} class, {cls.__qualname__}, has a field named {spelled!r},"
            f" which a '{opener}:' spec cannot hold beside its opener"
        )
        raise ConfargError(reason)


def names_an_opener(name: str) -> bool:
    """Return whether *name* is an opener key (:data:`OPENERS`).

    An opener names the target; every other key refines it. A flag addressing one is
    therefore a replacement for a spec already in hand, not a refinement of it.
    """
    return name in OPENERS


def opens_a_subtree(name: str) -> bool:
    """Return whether the key *name* of a computation's spec holds a subtree rather than a value.

    A ``bind`` or ``call`` target is a dotted path or a callable spec of its own, and
    ``args`` holds the target's arguments by name, so a path reaches below all three.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    return name in (*_COMPUTATION_OPENERS, _defaults.ARGS_KEY)


def promote_bare_spec(spec: str) -> dict[str, Any]:
    """Return the dict spec that the bare-string shorthand *spec* is the shorthand for.

    ``"pkg.func"`` and ``{bind: "pkg.func"}`` are two spellings of one spec and resolve to
    the same object, so a bare string that a deeper key refines is opened into its dict
    form rather than discarded.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    return {_defaults.BIND_KEY: spec}


def _refuse_openers(present: list[str], where: str) -> NoReturn:
    """Refuse a spec holding *present*, which is not exactly one opener."""
    raise TypeCoercionError.openers_refused(present, OPENERS, where)


def _spec_parts(spec: dict, where: str) -> tuple[str, dict]:
    """Return the one opener of *spec* and the arguments of what it builds.

    The tag and ``classfn`` build an object, so every other key is one of its fields, a
    field named like another opener included. ``bind`` and ``call`` compute over a target
    (:func:`_computation_parts`).

    Raises:
        TypeCoercionError: on two openers of one kind, on none, and as
            :func:`_computation_parts` does.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    present = _competing_openers(spec)
    if len(present) != 1:
        _refuse_openers(present, where)
    opener = present[0]
    if opener in OBJECT_OPENERS:
        return opener, {k: v for k, v in spec.items() if k != opener}
    return _computation_parts(spec, where)


def opens_a_call(spec: dict) -> bool:
    """Return whether construction reads the dict *spec* by its ``call`` opener (:func:`_spec_parts`).

    An object opener beside ``call`` takes it as a field, so only a ``call`` competing to open
    the spec opens a call; a ``bind`` beside it is a second opener, which the call refuses.

    Dev Notes:
        docs-dev/architecture/callables.md#an-openers-word-is-never-an-argument
    """
    return _defaults.CALL_KEY in _competing_openers(spec)


def _competing_openers(spec: dict) -> list[str]:
    """Return the openers *spec* holds that compete to open it: its object openers, else its computation ones.

    An object opener takes every other key as a field, so beside one, a ``bind`` or ``call``
    word is a field and competes for nothing.
    """
    objects = [k for k in OBJECT_OPENERS if k in spec]
    return objects or [k for k in _COMPUTATION_OPENERS if k in spec]


def holds_an_opener(data: dict) -> bool:
    """Return whether the dict *data* holds an opener key, so that an ``Any`` node reads it as a spec.

    Dev Notes:
        docs-dev/architecture/callables.md#an-any-node-reads-every-opener
    """
    return any(k in data for k in OPENERS)


def spec_opener(spec: dict) -> str | None:
    """Return the opener construction reads *spec* by (:func:`_spec_parts`), None when it holds no single one."""
    present = _competing_openers(spec)
    return present[0] if len(present) == 1 else None


def yielded_callable_path(spec: Any) -> str | None:
    """Return a dotted path whose signature lists the arguments of the callable *spec* yields.

    ``None`` when the spec names none: a ``call:`` yields whatever its target returns, and a
    target that is no dotted path names nothing to inspect. An instance's arguments are its
    class's ``__call__``, a bound method's are the method's, a partial's its target's.
    """
    if isinstance(spec, str):
        return spec
    if not isinstance(spec, dict):
        return None
    opener = spec_opener(spec)
    if opener is None:
        return None
    value = spec[opener]
    if opener == _defaults.BIND_KEY:
        return yielded_callable_path(value)
    if opener == _defaults.CALL_KEY or not isinstance(value, str):
        return None
    return f"{value}.__call__" if opener == _defaults.CLASS_KEY else value


def _computation_parts(spec: dict, where: str) -> tuple[str, dict]:
    """Return the ``bind`` or ``call`` opener of *spec* and the target's arguments, the mapping under ``args``.

    Raises:
        TypeCoercionError: on both openers or neither, on a key beside them other than
            ``args``, and on an ``args`` that is no mapping.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    present = [k for k in _COMPUTATION_OPENERS if k in spec]
    if len(present) != 1:
        _refuse_openers(present, where)
    opener = present[0]
    stray = sorted(str(k) for k in spec if k not in (opener, _defaults.ARGS_KEY))
    if stray:
        msg = (
            f"Callable dict at {_spelled_where(where)} holds {stray} beside {opener!r}: the target's arguments"
            f" go under 'args', {{{opener}: <target>, args: {{<name>: <value>}}}}."
        )
        raise TypeCoercionError(msg)
    args = spec.get(_defaults.ARGS_KEY, {})
    if not isinstance(args, dict):
        msg = f"'args' at {_spelled_where(where)} takes the target's arguments by name, got {_src_type(args)}."
        raise TypeCoercionError(msg)
    return opener, args


def _resolve_dict_spec(spec: dict, tp: Any, ctx: _SpecContext) -> Any:
    """Resolve a dict callable spec: one opener (bind, class, call, classfn) and what it builds from.

    The arguments are the mapping under ``args`` for ``bind`` and ``call``, and the other
    keys for the tag and for ``classfn``, whose owner they build (:func:`_spec_parts`).
    *tp* is the Callable annotation, which a ``bind:`` target that is a class is checked
    against.
    """
    opener, args = _spec_parts(spec, ctx.where)
    if opener == _defaults.CALL_KEY:
        return _resolve_call_spec(spec, tp, ctx)
    if opener == _defaults.BIND_KEY:
        return _resolve_bind_spec(spec[opener], args, tp, ctx)
    if opener == _defaults.CLASSFN_KEY:
        return _resolve_classfn_spec(spec[opener], args, ctx)
    return _resolve_class_spec(_ClassSpec(spec[opener], args), ctx)


def resolve_typed_call(spec: dict, tp: Any, path: FieldPath, construct_fn: Any) -> Any:
    """Build a non-Callable value from a ``call:`` spec: call the function and read its value as the field's.

    The mapping under ``args`` holds the function's arguments. The value is read by
    construction as ``tp``, as ``build()`` data is: a built instance of what a node names is
    taken as it is, any other value coerced or refused at its own position. A ``bind`` beside
    ``call`` is a second opener, and any other key beside it is refused, as in a Callable spec
    (:func:`_computation_parts`).

    Dev Notes:
        docs-dev/architecture/callables.md#call-in-a-typed-field
        docs-dev/architecture/design-decisions/a-calls-value-is-read-by-construction.md#a-calls-value-is-read-by-construction
    """
    ctx = _SpecContext(path, construct_fn)
    return ctx.construct(tp, _call_value(spec, tp, ctx))


def _call_value(spec: dict, tp: Any, ctx: _SpecContext) -> Any:
    """Return the value the ``call:`` *spec* on a field of type *tp* computes, bounded where it enters.

    Each value is checked as ``build()`` data is, counted from the node's depth
    (:func:`~confarg._depth.refuse_overflow`). A value that is a call again at the node
    (:func:`~confarg.typedload._construct.is_a_call_at`), on a typed field or a Callable, is
    made in its place, a link of a chain each of which is a level.

    Raises:
        ConfargError: If a value nests past :data:`~confarg.MAX_DEPTH` or holds itself,
            if it is a call already made at the node, or if the chain's links and the node's
            depth pass the bound.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-nests-at-most-64-levels.md#a-chain-of-calls-is-bounded-on-its-own
    """
    from confarg.typedload._construct import is_a_call_at  # noqa: PLC0415  # import cycle

    action = f"read the value of the call at {_spelled_where(ctx.where)}"
    made = [spec]
    while True:
        _opener, kwargs = _computation_parts(spec, ctx.where)
        value = _call_factory(spec[_defaults.CALL_KEY], kwargs, ctx)
        refuse_overflow(value, action, at=ctx.path, copies=Copies())
        if not is_a_call_at(value, tp):
            return value
        targets = [repr(made_spec[_defaults.CALL_KEY]) for made_spec in made]
        if value in made:
            again = made.index(value)
            raise ConfargError.call_never_ends(action, [*targets[again:], targets[again]], value)
        if len(ctx.path) + len(made) > MAX_DEPTH:
            raise ConfargError.calls_too_deep(action, targets, len(ctx.path), MAX_DEPTH)
        made.append(value)
        spec = value


def resolve_held_spec(spec: dict, path: FieldPath, construct_fn: Any) -> Any:
    """Build what a spec an ``Any`` node holds yields: an instance, a bound method, a partial or a value.

    Every opener is read, as on a Callable field (:func:`_spec_parts`), with no Callable to
    check the result against: the class key builds any class, callable or not. A ``call:``
    never reaches here: construction reads it first, as a typed call on ``Any``
    (:func:`resolve_typed_call`).

    Dev Notes:
        docs-dev/architecture/callables.md#an-any-node-reads-every-opener
    """
    ctx = _SpecContext(path, construct_fn)
    opener, args = _spec_parts(spec, ctx.where)
    if opener == _defaults.CLASS_KEY:
        return _instantiate_class_spec(_ClassSpec(spec[opener], args), ctx)
    return _resolve_dict_spec(spec, None, ctx)


def _hints_source(callable_obj: Any) -> Any:
    """Return the object whose type hints describe callable_obj's parameters.

    ``inspect.signature`` already yields the user-facing params for every callable
    shape (function, bound method, class, callable instance), but ``get_type_hints``
    needs the object that actually carries the parameter annotations: ``__init__``
    for a class, ``__call__`` for a callable instance, the object itself otherwise.
    """
    from confarg.typedload._phase import UnbuiltCallable  # noqa: PLC0415  # import cycle

    if isinstance(callable_obj, UnbuiltCallable) and callable_obj.call is not None:
        return _hints_source(callable_obj.call)
    if inspect.isclass(callable_obj):
        return callable_obj.__init__
    if inspect.isfunction(callable_obj) or inspect.ismethod(callable_obj):
        return callable_obj
    call = getattr(type(callable_obj), "__call__", None)  # noqa: B004  # want __call__ object for hints, not a bool
    return call if call is not None else callable_obj


def _resolve_bind_kwargs(callable_obj: Any, bind: dict, ctx: _SpecContext) -> dict:
    """Validate and typed-construct a ``bind:`` spec's arguments against callable_obj's signature.

    Values go through :func:`_coerce_kwargs`, so bound arguments get full typed
    construction (enums, dataclasses, lists, unions) and bad values raise.
    """
    from confarg.typedload._phase import class_of  # noqa: PLC0415  # import cycle

    subject = getattr(callable_obj, "__qualname__", None) or class_of(callable_obj).__qualname__
    return _coerce_kwargs(callable_obj, bind, ctx, kind="bind parameter(s)", subject=subject)


def _resolve_bind_spec(target: Any, kwargs: dict, tp: Any, ctx: _SpecContext) -> Any:
    """Resolve a ``bind:`` spec: a ``functools.partial`` of its target with its arguments applied.

    *target* is what the ``bind`` key holds, resolved by :func:`_resolve_target`. The
    *kwargs*, the mapping under ``args``, are built below it against the target's
    signature, and applied by position or by keyword as :func:`_split_arguments` decides.
    With no argument the target is the result, so ``{bind: T}`` and the bare ``"T"`` are
    one spec.

    Dev Notes:
        docs-dev/architecture/callables.md#spec-grammar
    """
    obj = _resolve_target(target, tp, ctx, _defaults.BIND_KEY)
    if not kwargs:
        return _as_callable(obj)
    args_ctx = ctx.at(_defaults.ARGS_KEY)
    args, by_keyword = _split_arguments(obj, _resolve_bind_kwargs(obj, kwargs, args_ctx), args_ctx)
    return functools.partial(obj, *args, **by_keyword)


def _resolve_classfn_spec(method_path: Any, init_kwargs: dict, ctx: _SpecContext) -> Any:
    """Resolve a ``classfn:`` spec: build the method's owner from *init_kwargs*, and return the bound method.

    *method_path* must name an instance method (:func:`_instance_method_owner`). The
    other keys are the owner's fields, built as a ``class:`` spec's are; the method's own
    arguments sit under the ``args`` of a ``bind:`` or ``call:`` whose target this spec
    is. The bound method dumps back from the fields its owner holds (:func:`_serialize_callable`).

    Dev Notes:
        docs-dev/architecture/callables.md#classfn-builds-the-owner
    """
    opener = _defaults.CLASSFN_KEY
    if not isinstance(method_path, str):
        where = _spelled_where(ctx.where)
        msg = f"{opener!r} at {where} takes the dotted path of an instance method, got {_src_type(method_path)}."
        raise TypeCoercionError(msg)
    _import_dotted(method_path)
    owner = _instance_method_owner(method_path)
    if owner is None:
        msg = (
            f"{opener!r} at {_spelled_where(ctx.where)} names an instance method, and {method_path!r} is not one:"
            " a function, a class, a static or a class method needs no owner to be built."
            f" Name it with 'bind: {method_path}', its own arguments under 'args'."
        )
        raise TypeCoercionError(msg)
    from confarg.typedload._phase import method_of  # noqa: PLC0415  # import cycle

    instance = ctx.instantiate(owner, init_kwargs, method_path.rpartition(".")[0], opener)
    return method_of(instance, method_path.rpartition(".")[2])


@dataclass
class _ClassSpec:
    """Parsed 'class:' section of a callable dict spec."""

    cls_path: Any
    init_kwargs: dict


def _import_class_by_path(tag: Any, where: str, *, key: str | None = _defaults.CLASS_KEY) -> type:
    """Import the class the dotted path *tag* at *where* names: the value of *key*, or of a ``type`` field.

    The one reader of a class a configuration names by its path: a union's tag and a struct
    field's, a ``class:`` spec's on an ``Any`` node or a Callable field, and a ``type`` /
    ``type[X]`` field's text, for which *key* is None. A tag must be a fully-qualified dotted
    path such as ``'mypackage.MyClass'``; a class object is refused, as ``call:`` refuses one.
    A ``type`` field takes a class object itself, so its caller hands it text alone.

    Raises:
        TypeCoercionError: If the tag is no string, if nothing answers to the path, or if it
            does not resolve to a class.
        SymbolImportError: If a module on the path exists but fails while it is imported.

    Dev Notes:
        docs-dev/architecture/types/dotted-imports.md#a-tag-is-a-dotted-path
    """
    if not isinstance(tag, str):
        msg = f"The {key!r} key at {_spelled_where(where)} takes a dotted path, got {_src_type(tag)}."
        raise TypeCoercionError(msg)
    try:
        obj = _import_dotted(tag)
    except SymbolNotFoundError as e:
        raise TypeCoercionError.class_not_found(tag, where, str(e), key=key) from e
    except SymbolImportError as e:
        raise SymbolImportError.class_import_failed(tag, where, str(e), key=key) from e
    if not isinstance(obj, type):
        raise TypeCoercionError.not_a_class(tag, where, type(obj).__name__, key=key)
    return obj


def _instantiate_class_spec(spec: _ClassSpec, ctx: _SpecContext) -> Any:
    """Build the instance a spec the class key opens names, from the other keys as its constructor arguments.

    Raises:
        TypeCoercionError: If the tag names no class (:func:`_import_class_by_path`).
    """
    cls = _import_class_by_path(spec.cls_path, ctx.where)
    return ctx.instantiate(cls, spec.init_kwargs, spec.cls_path, _defaults.CLASS_KEY)


def _resolve_class_spec(spec: _ClassSpec, ctx: _SpecContext) -> Any:
    """Resolve a 'class:' callable spec: instantiate the class; the instance is the callable.

    ``init_kwargs`` (the other keys) are the constructor arguments; the instance must be
    callable (define ``__call__``). A partial over the instance is a ``bind:`` spec whose
    target is this one. The instance dumps back from the fields it holds (:func:`_serialize_callable`).

    To use a class as a *factory* (calling it constructs an instance), give its bare
    fully-qualified name, or ``bind: <class>`` with pre-applied constructor args under ``args``.
    """
    instance = _instantiate_class_spec(spec, ctx)
    if not callable(instance):
        msg = (
            f"Instance of {spec.cls_path!r} at {_spelled_where(ctx.where)} is not callable: the class must define"
            f" __call__ to be used as a Callable via '{_defaults.CLASS_KEY}:'. To use {spec.cls_path} as a"
            f" factory (calling it constructs an instance), give its bare name"
            f" '{spec.cls_path}', or 'bind: {spec.cls_path}' with its constructor args under 'args'."
        )
        raise TypeCoercionError(msg)
    return instance


def _check_callable_signature(obj: Any, tp: Any, path: str) -> None:
    """Refuse *obj* unless the Callable annotation *tp* can call it every way it declares.

    The call *tp* makes is :func:`_expected_call_signature`'s, checked by
    :func:`call_conforms`: a bare ``Callable``, ``Callable[..., R]`` and a callable whose
    signature ``inspect`` cannot read are not checked. Raises ``TypeCoercionError`` naming
    the argument or the parameter that does not fit.

    Dev Notes:
        docs-dev/architecture/callables.md#a-callable-is-checked-by-its-call-shape
    """
    expected = _expected_call_signature(tp)
    if expected is None:
        return
    reason = call_conforms(obj, expected)
    if reason is not None:
        name = getattr(obj, "__qualname__", None) or repr(obj)
        raise TypeCoercionError.call_shape_refused(name, _spell_type(tp), path, reason)


@dataclass(frozen=True)
class _SpecWriter:
    """How the dump writes the values a callable's spec holds, which only the serializer knows how to write."""

    fields: Callable[[Any, FieldPath], dict[str, Any]]
    """Return the fields an owner or an instance holds, written as a struct's are, at a position."""
    argument: Callable[[Any, Any, FieldPath], Any]
    """Return an argument written as a value of a type is, at a position."""


def _serialize_callable(value: Any, path: FieldPath, writer: _SpecWriter) -> str | dict:
    """Serialize a callable value at *path* back to its config representation.

    Partial with pre-bound arguments → {bind: <its target, serialized>, args: {k: v}}, its
    positional arguments named by the parameters they fill (:func:`_partial_arguments`), each
    written as the type construction reads it as (:func:`argument_types`).
    Bare partial (a class used factory-like, no arguments) → "module.qualname" string.
    Plain callable → its dotted path (:func:`dotted_name`), a C type's method's through its
    class, when that path reads back as it (:func:`_reads_back_from`); a closure, a lambda or a
    shadowed name is refused.
    Instance method → that path, beside its owner's fields when the owner has any
    (:func:`_bound_method_spec`).
    Callable instance → a spec the class key opens beside the fields it holds (:func:`_object_spec`).
    *writer* writes the fields of an owner or an instance, and the arguments.

    Dev Notes:
        docs-dev/architecture/callables.md#round-trip
    """
    if isinstance(value, functools.partial):
        arguments = _partial_arguments(value)
        if not arguments:
            return _serialize_callable(value.func, path, writer)
        types = argument_types(value.func)
        args_path = (*path, _defaults.ARGS_KEY)
        return {
            _defaults.BIND_KEY: _serialize_callable(value.func, (*path, _defaults.BIND_KEY), writer),
            _defaults.ARGS_KEY: {
                name: writer.argument(types.get(name, Any), argument, (*args_path, name))
                for name, argument in arguments.items()
            },
        }

    def owner_fields(owner: Any) -> dict[str, Any]:
        return writer.fields(owner, path)

    if not getattr(value, "__qualname__", None):
        return _instance_spec(value, owner_fields)

    if has_dotted_name(value):
        path_str = dotted_name(value)
        if _reads_back_from(path_str, value):
            if _instance_method_owner(path_str) is None:
                return path_str
            return _bound_method_spec(path_str, value, owner_fields)
        reason = (
            f"{path_str!r} does not read back as this callable, as for a closure, a lambda, or a function"
            " its module no longer holds under that name"
        )
        raise ConfargError.callable_not_spelled(value, reason)

    raise ConfargError.callable_not_spelled(value, "it has no dotted path")


def _partial_arguments(value: functools.partial) -> dict[str, Any]:
    """Return every argument the partial *value* holds, keyed by the member it fills.

    The inverse of :func:`_split_arguments`, so the partial reads back: the positional
    arguments are named by the parameters they fill, those past them gathered under ``*args``
    (:func:`_named_partial_args`); a keyword a parameter takes is its own name, any other is
    gathered under ``**kwargs``. A target whose signature cannot be read keeps its keywords as
    they are.

    Raises:
        ConfargError: If :func:`_named_partial_args` refuses a positional argument, or a keyword
            names no parameter of the target, which takes no ``**kwargs``: construction would
            refuse it on read-back.

    Dev Notes:
        docs-dev/architecture/callables.md#round-trip
    """
    try:
        shape = _CallShape.of(inspect.signature(value.func).parameters.values())
    except (ValueError, TypeError):
        return {**_named_partial_args(value, None), **value.keywords}
    out = _named_partial_args(value, shape)
    extra = {k: v for k, v in value.keywords.items() if k not in shape.by_keyword}
    if extra and shape.var.keyword is None:
        target = getattr(value.func, "__qualname__", None) or type(value.func).__qualname__
        reason = f"it binds {', '.join(map(repr, sorted(extra)))}, which {target} takes no parameter for"
        raise ConfargError.callable_not_spelled(value, reason)
    out.update((k, v) for k, v in value.keywords.items() if k in shape.by_keyword)
    if extra:
        out[str(shape.var.keyword)] = extra
    return out


def _named_partial_args(value: functools.partial, shape: _CallShape | None) -> dict[str, Any]:
    """Return the positional arguments of the partial *value*, keyed by the members they fill.

    ``args`` holds a target's arguments by name, and a ``bind:`` passes them back by position
    (:func:`_split_arguments`), so naming them is what lets the partial read back. *shape* is
    the target's, None when its signature cannot be read; those past its positional parameters
    are its ``*args`` member, a list.

    Raises:
        ConfargError: If the target's signature cannot be read, or if an argument fills no
            parameter, the target taking no ``*args``.

    Dev Notes:
        docs-dev/architecture/callables.md#round-trip
    """
    if not value.args:
        return {}
    if shape is None:
        reason = "it holds positional arguments, and the signature of its target, which would name them, cannot be read"
        raise ConfargError.callable_not_spelled(value, reason)
    names = shape.positional.names
    out: dict[str, Any] = dict(zip(names, value.args, strict=False))
    spilled = value.args[len(names) :]
    if not spilled:
        return out
    if shape.var.positional is None:
        reason = (
            f"it holds {len(value.args)} positional arguments, and its target names {len(names)}"
            " parameters to hold them and no *args: 'args' takes arguments by name"
        )
        raise ConfargError.callable_not_spelled(value, reason)
    out[shape.var.positional] = list(spilled)
    return out


def _instance_spec(instance: Any, owner_fields: Callable[[Any], dict[str, Any]]) -> dict:
    """Return the spec the class key opens that builds a callable instance with the state it holds.

    Raises:
        ConfargError: If the instance's class does not import back from its dotted path, or if
            :func:`_object_spec` refuses it.

    Dev Notes:
        docs-dev/architecture/callables.md#an-object-dumps-the-state-it-holds
    """
    cls = type(instance)
    path_str = dotted_name(cls)
    if not imports_back(path_str, cls):
        reason = (
            f"it has no dotted path of its own, and {path_str!r}, the path of its class, does not import back"
            " as that class, as for a class defined in a function"
        )
        raise ConfargError.callable_not_spelled(instance, reason)
    return _object_spec(_defaults.CLASS_KEY, path_str, instance, instance, owner_fields)


def _bound_method_spec(path_str: str, method: Any, owner_fields: Callable[[Any], dict[str, Any]]) -> str | dict:
    """Return the spec that builds the owner *method* is bound to with the state it holds, and binds *method* to it.

    *path_str* names *method* as an instance method, and reads back bound to an owner built
    with no arguments. An owner whose constructor takes none holds nothing that one lacks, so
    the path is the spec. Any other owner dumps as a ``classfn:`` spec beside its fields
    (:func:`_object_spec`).

    Dev Notes:
        docs-dev/architecture/callables.md#an-object-dumps-the-state-it-holds
    """
    spec = _object_spec(_defaults.CLASSFN_KEY, path_str, method.__self__, method, owner_fields)
    return path_str if spec.keys() == {_defaults.CLASSFN_KEY} else spec


def _object_spec(
    opener: str,
    path_str: str,
    obj: Any,
    value: Any,
    owner_fields: Callable[[Any], dict[str, Any]],
) -> dict:
    """Return the *opener* spec naming *path_str* that builds *obj* with the state it holds.

    *obj* is an instance the class key names or a ``classfn:`` owner, and *value* the callable
    being dumped, which messages name. An object whose constructor takes no argument holds
    nothing a no-argument build lacks, so the opener stands alone. Any other is a struct, read
    through *owner_fields* as a struct field is.

    Raises:
        ConfargError: If the constructor takes arguments and the class is no struct, or if the
            object has a field spelled like an object opener, the class key or ``classfn``,
            which no object spec can hold beside its own.

    Dev Notes:
        docs-dev/architecture/callables.md#an-object-dumps-the-state-it-holds
    """
    cls = type(obj)
    whose = "its" if obj is value else "its owner's"
    try:
        takes_arguments = bool(inspect.signature(cls).parameters)
    except (ValueError, TypeError):
        takes_arguments = True
    if not takes_arguments:
        return {opener: path_str}
    if not _is_struct(cls):
        reason = (
            f"{whose} class, {cls.__qualname__}, takes constructor arguments, and has no fields a"
            f" '{opener}:' spec could set"
        )
        raise ConfargError.callable_not_spelled(value, reason)
    fields = owner_fields(obj)
    try:
        refuse_a_field_spelling_an_object_opener(fields, cls, whose, opener)
    except ConfargError as e:
        raise ConfargError.callable_not_spelled(value, str(e)) from None
    return {opener: path_str, **fields}
