# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Structural conformance: whether a class is a Protocol, implements one, and can be called as a signature is.

A leaf module, importing the standard library only, so every module asking the question can
import it. A refusal is returned as its reason, never raised: the caller raises it. Nothing
else in the package calls ``isinstance`` or ``issubclass`` with a Protocol.

Dev Notes:
    docs-dev/architecture/callables.md#a-callable-is-checked-by-its-call-shape
    docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members
"""

from __future__ import annotations

import ast
import inspect
import sys
import textwrap
import typing
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, MutableMapping

_Parameter = inspect.Parameter

_POSITIONAL = (_Parameter.POSITIONAL_ONLY, _Parameter.POSITIONAL_OR_KEYWORD)
_BY_NAME = (_Parameter.POSITIONAL_OR_KEYWORD, _Parameter.KEYWORD_ONLY)
_VARIADIC = (_Parameter.VAR_POSITIONAL, _Parameter.VAR_KEYWORD)

#: The methods ``object`` defines at runtime only to return ``NotImplemented``, which typeshed's
#: ``object`` does not declare: a class finding one only on ``object`` does not implement it.
_UNDECLARED_ON_OBJECT = frozenset({"__lt__", "__le__", "__gt__", "__ge__"})


def is_protocol(tp: Any) -> bool:
    """Return whether *tp* is a Protocol class, one declared with ``Protocol`` among its bases.

    A class implementing a Protocol is none, whether it inherits it or not, and neither is
    ``typing.Protocol`` itself. ``typing_extensions.Protocol`` declares one too.

    Dev Notes:
        ``typing.is_protocol`` exists from 3.13; on 3.12 its body is spelled here, reading the
        ``_is_protocol`` flag both ``typing`` and ``typing_extensions`` set on a Protocol class.
    """
    if sys.version_info >= (3, 13):
        return typing.is_protocol(tp)
    return isinstance(tp, type) and bool(getattr(tp, "_is_protocol", False)) and tp is not typing.Protocol


def is_synthetic_constructor(fn: Any) -> bool:
    """Return whether *fn* is the ``__init__`` ``typing`` gives a Protocol, which takes nothing a caller passes.

    A Protocol and a nominal implementer with no ``__init__`` of its own both inherit it.
    ``typing``'s replaces itself with ``object.__init__`` on a class's first instantiation;
    ``typing_extensions`` has one of its own on 3.12. Either way the class takes nothing.

    Dev Notes:
        docs-dev/architecture/types/introspection.md#introspection-is-cached-per-class
    """
    # A module lacking the name answers None, which a clobbered ``__init__ = None`` must not match.
    if fn is None:
        return False
    if fn is getattr(typing, "_no_init_or_replace_init", None):
        return True
    extensions = sys.modules.get("typing_extensions")
    return extensions is not None and fn is getattr(extensions, "_no_init", None)


@dataclass(frozen=True)
class Member:
    """A member a Protocol declares: what an implementer must have.

    Attributes:
        name: The member's name.
        expected: For a method, the signature the Protocol calls it with, its receiver
            dropped; None for a data member, checked on the built instance.
        on_class: Whether the Protocol declares the method a ``staticmethod`` or a
            ``classmethod``, which is called on the class too, where an instance method's
            receiver is one more argument to pass.
    """

    name: str
    expected: inspect.Signature | None
    on_class: bool = False

    @property
    def is_method(self) -> bool:
        """Whether the member is a method, checked on the class."""
        return self.expected is not None


@dataclass(frozen=True)
class ProtocolMembers:
    """The effective member map of a Protocol.

    Attributes:
        members: Each member, sorted by name, so the one a refusal names never varies.
        is_callback: Whether a ``__call__`` method is its only member, which reads it as a Callable.
    """

    members: tuple[Member, ...]
    is_callback: bool


_MEMBERS: weakref.WeakKeyDictionary[type, ProtocolMembers] = weakref.WeakKeyDictionary()


def protocol_members(proto: type) -> ProtocolMembers:
    """Return the members an implementer of the Protocol class *proto* must have, cached per Protocol.

    A member is a method when the Protocol defines it as a function, a ``staticmethod`` or a
    ``classmethod``, anything else being a data member.

    Raises:
        TypeError: If *proto* is no Protocol class: asking is a programming mistake.

    Dev Notes:
        Asked of a nominal implementer, ``typing.get_protocol_members`` raises on 3.13 and
        later, while 3.12's ``__protocol_attrs__`` silently answers with the set the
        implementer inherits, so the guard is spelled here, with its own wording, on every
        version: an ``except ConfargError`` meant for configuration input must not catch it.
    """
    if not is_protocol(proto):
        msg = f"protocol_members() is asked of {proto!r}, which is no Protocol class"
        raise TypeError(msg)
    return _memo(_MEMBERS, proto, lambda: _read_members(proto))


def _read_members(proto: type) -> ProtocolMembers:
    """Read the Protocol class *proto*'s members, uncached (:func:`protocol_members`)."""
    if sys.version_info >= (3, 13):
        names = sorted(typing.get_protocol_members(proto))
    else:
        names = sorted(getattr(proto, "__protocol_attrs__", ()))
    members = tuple(Member(name, _expected_signature(proto, name), _declared_on_class(proto, name)) for name in names)
    # A ``__call__`` declared as data (annotated, a property, ``None``) calls nothing: the Protocol stays struct-like.
    return ProtocolMembers(members, len(members) == 1 and members[0].name == "__call__" and members[0].is_method)


def _memo[K, V](table: MutableMapping[K, V], key: K, compute: Callable[[], V]) -> V:
    """Return *table*'s answer for *key*, computing and storing it on the first ask."""
    try:
        return table[key]
    except KeyError:
        pass
    answer = table[key] = compute()
    return answer


def _expected_signature(proto: type, name: str) -> inspect.Signature | None:
    """Return the signature *proto* calls its method *name* with, no receiver; None for a data member."""
    for owner in proto.__mro__:
        if name in owner.__dict__:
            attr = owner.__dict__[name]
            break
        if name in inspect.get_annotations(owner):
            return None
    else:
        return None
    if not isinstance(attr, (staticmethod, classmethod)) and not inspect.isfunction(attr):
        return None
    signature = _signature_of(attr.__func__ if isinstance(attr, (staticmethod, classmethod)) else attr)
    if signature is None:
        return inspect.Signature(
            [_Parameter("args", _Parameter.VAR_POSITIONAL), _Parameter("kwargs", _Parameter.VAR_KEYWORD)],
        )
    return signature if isinstance(attr, staticmethod) else _without_receiver(signature)


def _declared_on_class(proto: type, name: str) -> bool:
    """Return whether *proto* declares its member *name* a ``staticmethod`` or a ``classmethod``."""
    owner = next((c for c in proto.__mro__ if name in c.__dict__), None)
    return owner is not None and isinstance(owner.__dict__[name], (staticmethod, classmethod))


def _signature_of(fn: Any) -> inspect.Signature | None:
    """Return *fn*'s signature, its string annotations evaluated where they resolve; None when none reads."""
    try:
        return inspect.signature(fn, eval_str=True)
    except NameError:
        pass
    except (ValueError, TypeError):
        return None
    try:
        return inspect.signature(fn)
    except (ValueError, TypeError):
        return None


def _without_receiver(signature: inspect.Signature) -> inspect.Signature:
    """Return *signature* without the receiver a positional first parameter takes."""
    params = list(signature.parameters.values())
    if params and params[0].kind in _POSITIONAL:
        params = params[1:]
    return signature.replace(parameters=params)


_CONFORMS: weakref.WeakKeyDictionary[type, weakref.WeakKeyDictionary[type, str | None]] = weakref.WeakKeyDictionary()


def class_conforms(cls: type, proto: type) -> str | None:
    """Return why the class *cls* does not implement the Protocol *proto*'s methods, or None when it does.

    *cls* has each method, found in its MRO as an instance finds it (never on its metaclass),
    and each can be called every way *proto* calls it, annotations ignored
    (:func:`call_conforms`'s rule). A method *cls* finds only on a Protocol class of its MRO
    counts unless that definition is a stub (:func:`is_stub`); one found only on ``object``
    counts unless typeshed's ``object`` leaves it undeclared. Data members are no question of
    the class: :func:`instance_conforms` asks them of the built instance. Cached per pair,
    held weakly on both sides.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members
    """
    return _memo(
        _CONFORMS.setdefault(cls, weakref.WeakKeyDictionary()),
        proto,
        lambda: next(
            (r for m in protocol_members(proto).members if m.is_method and (r := _method_refusal(cls, m)) is not None),
            None,
        ),
    )


def class_satisfies(cls: type, target: type) -> bool:
    """True if the class *cls* makes values of the class *target*: a subclass, or a concrete implementer of it.

    The one answer to "is this class a *target*?" before any instance exists: a ``type[X]``
    value, a class tag's bound, a bare class used as a factory. A Protocol *target* is answered
    by methods alone (:func:`class_conforms`), and a Protocol *cls* is none, since PEP 544 rules
    only a concrete class a ``type[P]``. An ``issubclass`` that raises answers False.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-typep-field-takes-a-concrete-class-whose-methods-conform
    """
    if is_protocol(target):
        return not is_protocol(cls) and class_conforms(cls, target) is None
    try:
        return issubclass(cls, target)
    except TypeError:
        return False


def instance_conforms(value: Any, proto: type) -> str | None:
    """Return why *value* does not implement the Protocol *proto*, or None when it does.

    Its class's methods (:func:`class_conforms`), then each data member, which often exists
    only once the instance is built, with ``hasattr`` on *value*. Not cached.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#data-members-are-checked-on-the-built-instance
    """
    reason = class_conforms(type(value), proto)
    if reason is not None:
        return reason
    missing = next(
        (m.name for m in protocol_members(proto).members if not m.is_method and not hasattr(value, m.name)),
        None,
    )
    return None if missing is None else f"it has no attribute {missing!r}"


def _method_refusal(cls: type, member: Member) -> str | None:
    """Return why *cls* does not implement *member*, a method, or None when it does."""
    name = member.name
    owner = next((c for c in cls.__mro__ if name in c.__dict__), None)
    if owner is None or (owner is object and name in _UNDECLARED_ON_OBJECT):
        return f"it has no method {name!r}"
    if owner is not cls and is_protocol(owner) and is_stub(owner, name):
        return f"it inherits {owner.__qualname__}.{name}, which has no body"
    attr = owner.__dict__[name]
    if (
        attr is None
        or isinstance(attr, property)
        or not (callable(attr) or isinstance(attr, (staticmethod, classmethod)))
    ):
        return f"its {name!r} is no method"
    if isinstance(attr, staticmethod) or (member.on_class and not isinstance(attr, classmethod)):
        # Called on the class, an instance method's receiver is one more argument to pass.
        actual = _signature_of(attr.__func__ if isinstance(attr, staticmethod) else attr)
    else:
        raw = _signature_of(attr.__func__ if isinstance(attr, classmethod) else attr)
        actual = None if raw is None else _without_receiver(raw)
    if actual is None:
        return None  # a C method, or one whose signature does not read: accepted, as call_conforms accepts it
    assert member.expected is not None  # noqa: S101  # a method member always has one
    reason = signature_conforms(actual, member.expected)
    return None if reason is None else f"its {name!r} cannot be called as the Protocol calls it: {reason}"


_STUBS: weakref.WeakKeyDictionary[type, dict[str, bool]] = weakref.WeakKeyDictionary()


def is_stub(owner: type, name: str) -> bool:
    """Return whether *owner*'s own definition of *name* is a stub: abstract, or a body that does nothing.

    A body of ``...``, ``pass``, a docstring or ``raise NotImplementedError`` alone, mypy's
    rule for an implicitly abstract Protocol member, or any member marked ``@abstractmethod``.
    The body is read from the source with ``ast``; a definition whose source cannot be read is
    no stub. An ``@overload``ed method is judged by the last ``def``, the one bound.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-stub-inherited-from-a-protocol-does-not-count
    """
    return _memo(_STUBS.setdefault(owner, {}), name, lambda: _reads_as_stub(owner.__dict__.get(name)))


def _reads_as_stub(attr: Any) -> bool:
    """Return whether the class attribute *attr* is an abstract or trivially bodied function."""
    fn = attr.__func__ if isinstance(attr, (staticmethod, classmethod)) else attr
    if isinstance(fn, property):
        fn = fn.fget
    if not inspect.isfunction(fn):
        return False
    if getattr(attr, "__isabstractmethod__", False) or getattr(fn, "__isabstractmethod__", False):
        return True
    try:
        source = textwrap.dedent(inspect.getsource(fn))
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError):
        return False
    node = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    return node is not None and all(_does_nothing(stmt) for stmt in node.body)


def _does_nothing(stmt: ast.stmt) -> bool:
    """Return whether the statement *stmt* is one a stub's body holds: ``...``, ``pass``, a docstring, a bare raise."""
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
        return stmt.value.value is Ellipsis or isinstance(stmt.value.value, str)
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        return isinstance(exc, ast.Name) and exc.id == "NotImplementedError"
    return False


def stub_constructor(cls: type) -> type | None:
    """Return the Protocol class whose stub ``__init__`` *cls* inherits as its constructor, None when it has a real one.

    Such a class cannot be built: type checkers refuse to call it as abstract, and calling it
    sets nothing the keys would have set.

    Dev Notes:
        docs-dev/architecture/design-decisions/class-names-the-type-it-builds.md#a-protocol-class-is-refused-before-it-is-called
    """
    owner = next((c for c in cls.__mro__ if "__init__" in c.__dict__), None)
    if owner is None or owner is cls or not is_protocol(owner) or is_synthetic_constructor(owner.__dict__["__init__"]):
        return None
    return owner if is_stub(owner, "__init__") else None


def signature_conforms(actual: inspect.Signature, expected: inspect.Signature) -> str | None:
    """Return why a callable whose signature is *actual* cannot be called every way *expected* can be, or None.

    :func:`call_conforms` for a signature already read.
    """
    return _Callee.of(actual).refusal(expected)


def call_conforms(impl: Any, expected: inspect.Signature) -> str | None:
    """Return why *impl* cannot be called every way *expected* can be, or None when it can.

    Annotations are not compared, but for one reading: an expected ``*args, **kwargs`` pair,
    each unannotated or ``Any``, stands for ``...``, so any further parameter of *impl* is
    taken. A string annotation is not ``Any``: read *expected* with ``eval_str=True`` where
    its annotations may be strings. A callable whose signature ``inspect`` cannot read is
    accepted; anything that is not callable is refused.

    The reason names an expected argument by its position, or by its name where the call may
    pass it by name, and a parameter of *impl* by its name.

    Dev Notes:
        docs-dev/architecture/callables.md#a-callable-is-checked-by-its-call-shape
    """
    if not callable(impl):
        return f"{impl!r} is not callable"
    try:
        actual = inspect.signature(impl)
    except (ValueError, TypeError):
        return None
    return signature_conforms(actual, expected)


def _is_open(annotation: Any) -> bool:
    """Return whether a variadic parameter annotated *annotation* takes anything."""
    return annotation is _Parameter.empty or annotation is Any


def _argument(index: int, expected: _Parameter) -> str:
    """Spell the expected positional argument *expected*, the *index*-th, by its name where a call may use it."""
    if expected.kind is _Parameter.POSITIONAL_OR_KEYWORD:
        return f"argument {expected.name!r}"
    return f"argument {index + 1}"


@dataclass(frozen=True)
class _Callee:
    """The parameters of an implementation, sorted by how a call reaches them.

    Attributes:
        parameters: Every parameter, in declaration order.
        positional: The parameters a positional argument fills, in order.
        by_name: The parameters a keyword argument fills, by name.
        var_positional: Whether a ``*args`` takes extra positional arguments.
        var_keyword: Whether a ``**kwargs`` takes extra keyword arguments.
    """

    parameters: tuple[_Parameter, ...]
    positional: tuple[_Parameter, ...]
    by_name: dict[str, _Parameter]
    var_positional: bool
    var_keyword: bool

    @classmethod
    def of(cls, signature: inspect.Signature) -> _Callee:
        """Return the callee *signature* describes."""
        parameters = tuple(signature.parameters.values())
        return cls(
            parameters=parameters,
            positional=tuple(p for p in parameters if p.kind in _POSITIONAL),
            by_name={p.name: p for p in parameters if p.kind in _BY_NAME},
            var_positional=any(p.kind is _Parameter.VAR_POSITIONAL for p in parameters),
            var_keyword=any(p.kind is _Parameter.VAR_KEYWORD for p in parameters),
        )

    def refusal(self, expected: inspect.Signature) -> str | None:
        """Return why a call shaped as *expected* does not reach this callee, or None when every such call does."""
        filled: set[str] = set()
        wanted = tuple(expected.parameters.values())
        reason = next((r for r in self._argument_refusals(wanted, filled) if r is not None), None)
        return reason if reason is not None else self._rest_refusal(wanted, filled)

    def _argument_refusals(self, wanted: tuple[_Parameter, ...], filled: set[str]) -> Iterator[str | None]:
        """Yield why each argument the *wanted* call names reaches no parameter, adding those it reaches to *filled*."""
        positional = (e for e in wanted if e.kind in _POSITIONAL)
        for index, e in enumerate(positional):
            yield self._positional_refusal(index, e, filled)
        for e in wanted:
            if e.kind is _Parameter.KEYWORD_ONLY:
                yield self._keyword_refusal(e, filled)

    def _rest_refusal(self, wanted: tuple[_Parameter, ...], filled: set[str]) -> str | None:
        """Return why the extra arguments the *wanted* call passes, or a parameter not in *filled*, do not fit."""
        variadic = {e.kind: e for e in wanted if e.kind in _VARIADIC}
        if len(variadic) == len(_VARIADIC) and all(_is_open(e.annotation) for e in variadic.values()):
            return None
        if _Parameter.VAR_POSITIONAL in variadic and not self.var_positional:
            return "extra positional arguments are passed, and no '*args' takes them"
        if _Parameter.VAR_KEYWORD in variadic and not self.var_keyword:
            return "extra keyword arguments are passed, and no '**kwargs' takes them"
        unfilled = (p for p in self.parameters if p.kind not in _VARIADIC and p.name not in filled)
        missing = next((p for p in unfilled if p.default is _Parameter.empty), None)
        return None if missing is None else f"parameter {missing.name!r} is required, and the call never passes it"

    def _positional_refusal(self, index: int, expected: _Parameter, filled: set[str]) -> str | None:
        """Return why the *index*-th positional argument *expected* reaches no parameter, filling the one it reaches."""
        argument = _argument(index, expected)
        taker = self.positional[index] if index < len(self.positional) else None
        if taker is None and not self.var_positional:
            return f"{argument} is passed by position, and no parameter takes it{self._keyword_only_hint()}"
        if expected.kind is _Parameter.POSITIONAL_OR_KEYWORD:
            reason = self._named_positional_refusal(expected, taker)
            if reason is not None:
                return reason
        if taker is None:
            return None
        filled.add(taker.name)
        if expected.default is not _Parameter.empty and taker.default is _Parameter.empty:
            return f"{argument} may be left out, but parameter {taker.name!r} is required"
        return None

    def _named_positional_refusal(self, expected: _Parameter, taker: _Parameter | None) -> str | None:
        """Return why the argument *expected*, passed by position to *taker* or by name, reaches two parameters."""
        argument = f"argument {expected.name!r}"
        if taker is not None:
            if taker.name != expected.name:
                return f"{argument} may be passed by name, but the parameter at its position is {taker.name!r}"
            if taker.kind is _Parameter.POSITIONAL_ONLY:
                return f"{argument} may be passed by name, but parameter {taker.name!r} is positional-only"
            return None
        named = self.by_name.get(expected.name)
        if named is None:
            return None if self.var_keyword else f"{argument} may be passed by name, and no parameter takes it"
        if named.default is _Parameter.empty:
            return f"{argument} passed by position goes to '*args', leaving {named.name!r} unset"
        return None

    def _keyword_refusal(self, expected: _Parameter, filled: set[str]) -> str | None:
        """Return why the keyword argument *expected* does not reach this callee, filling what it reaches."""
        keyword = f"keyword {expected.name!r}"
        taker = self.by_name.get(expected.name)
        if taker is None:
            return None if self.var_keyword else f"{keyword} is passed, and no parameter takes it"
        if taker.name in filled:
            return f"{keyword} is passed, but {taker.name!r} already takes a positional argument"
        filled.add(taker.name)
        if expected.default is not _Parameter.empty and taker.default is _Parameter.empty:
            return f"{keyword} may be left out, but parameter {taker.name!r} is required"
        return None

    def _keyword_only_hint(self) -> str:
        """Return a note naming a keyword-only parameter, a required one first, or nothing when there is none."""
        keyword_only = [p for p in self.parameters if p.kind is _Parameter.KEYWORD_ONLY]
        keyword_only.sort(key=lambda p: p.default is not _Parameter.empty)
        return f" ({keyword_only[0].name!r} is keyword-only)" if keyword_only else ""
