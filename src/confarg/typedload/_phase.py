# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""The two passes of construction: a dry pass that calls no constructor and collects every error, then the real one.

Dev Notes:
    docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found
"""

from __future__ import annotations

import contextlib
import enum
import inspect
import types
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable

from confarg.exceptions import ConfargError, ConfargErrorGroup, TypeCoercionError, _spelled_where

if TYPE_CHECKING:
    from confarg.exceptions import FieldPath


#: The receiver a stand-in method is bound to: only its position matters to a signature.
_RECEIVER = object()


def _bound_stand_in(cls: type, name: str) -> Any:
    """Return what reading the method *name* off an instance of *cls* gives, bound to a stand-in, or None.

    None where *cls* holds no such function: a signature is then unknown. A static method is
    its function, a class method is bound to *cls*.
    """
    attr = inspect.getattr_static(cls, name, None)
    if isinstance(attr, staticmethod):
        return attr.__func__
    if isinstance(attr, classmethod):
        return types.MethodType(attr.__func__, cls)
    if isinstance(attr, types.FunctionType):
        return types.MethodType(attr, _RECEIVER)
    return None


class Unbuilt:
    """What the dry pass holds where a constructor would have built an object: nothing, but its class.

    Attributes:
        cls: The class of the object, None where it is unknown: what a ``call:`` returns.
    """

    __slots__ = ("cls",)

    def __init__(self, cls: Any) -> None:
        self.cls = cls

    def __repr__(self) -> str:
        return f"<unbuilt {getattr(self.cls, '__qualname__', self.cls)}>"


class UnbuiltCallable(Unbuilt):
    """An :class:`Unbuilt` that can be called: an instance of a class defining ``__call__``, a method, a call's value.

    Attributes:
        call: A callable whose signature and annotations are the object's, None where they are
            unknown: the value of a ``call:``, whose arguments are then checked once it is made.
    """

    __slots__ = ("call",)

    def __init__(self, cls: Any, call: Any) -> None:
        super().__init__(cls)
        self.call = call

    def __repr__(self) -> str:
        if self.cls is None and self.call is not None:
            return f"<unbuilt {self.call.__qualname__}>"
        return super().__repr__()

    def __getattr__(self, name: str) -> Any:
        if name == "__qualname__" and self.cls is None and self.call is not None:
            return self.call.__qualname__  # a method's name, as the bound method gives it
        raise AttributeError(name)

    @property
    def __signature__(self) -> inspect.Signature:
        """The signature of the object, as :func:`inspect.signature` reads it.

        Raises:
            ValueError: Where it is unknown, as for a callable :mod:`inspect` cannot read.
        """
        if self.call is None:
            msg = "the signature of a call's value is known once the call is made"
            raise ValueError(msg)
        return inspect.signature(self.call)

    def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        return unknown()


def unbuilt(cls: Any) -> Unbuilt:
    """Return what the dry pass holds for an instance of *cls*, callable where its instances are."""
    if isinstance(cls, type) and any("__call__" in vars(k) for k in cls.__mro__[:-1]):
        return UnbuiltCallable(cls, _bound_stand_in(cls, "__call__"))
    return Unbuilt(cls)


def unknown() -> UnbuiltCallable:
    """Return what the dry pass holds for the value of a call: anything, so it may be called, by any argument."""
    return UnbuiltCallable(None, None)


def method_of(owner: Any, name: str) -> Any:
    """Return the method *name* of *owner*, an object a ``classfn:`` built: its stand-in where *owner* is unbuilt.

    The stand-in is read off the owner's class, never off the :class:`Unbuilt` itself, whose
    own attributes (its ``__call__`` first) are no method of the class it stands for.
    """
    if not isinstance(owner, Unbuilt):
        return getattr(owner, name)
    method = _bound_stand_in(owner.cls, name) if isinstance(owner.cls, type) else None
    return UnbuiltCallable(None, method) if method is not None else unknown()


def argument_signature_unknown(target: Any) -> bool:
    """Return whether *target* is a dry pass's stand-in whose arguments cannot be checked until it is made."""
    return isinstance(target, UnbuiltCallable) and target.call is None


def class_of(obj: Any) -> type:
    """Return the class of *obj*, the one it stands for where it is :class:`Unbuilt`."""
    return obj.cls if isinstance(obj, Unbuilt) and isinstance(obj.cls, type) else type(obj)


class Phase(enum.Enum):
    """Which pass construction is in."""

    ONE_PASS = (
        enum.auto()
    )  # the walk called outside two_phase (a dump's read back): constructors run, nothing collected
    DRY = enum.auto()
    REAL = enum.auto()


_PHASE: ContextVar[Phase] = ContextVar("confarg_phase", default=Phase.ONE_PASS)
_ERRORS: ContextVar[list[ConfargError] | None] = ContextVar("confarg_errors", default=None)
#: The leaves the dry pass read, by path and type: the real pass takes each as it is, so a coercer runs once.
_LEAVES: ContextVar[dict[tuple[str, int], tuple[Any, Any, Any]] | None] = ContextVar("confarg_leaves", default=None)


def _same_leaf(read: Any, data: Any) -> bool:
    """Return whether *data* is the leaf *read*: the same object, or an equal one of the same class (a cast's text)."""
    return read is data or (type(read) is type(data) and read == data)


def read_once[T](coerce: Callable[[Any, Any, str], T], tp: Any, data: Any, where: str) -> T:
    """Return ``coerce(tp, data, where)``, the leaf *data* at *where* read as *tp*, read once over both passes.

    The real pass takes what the dry pass read at the same path, as the same type, from the
    same object: a coercer, the user's included, runs once, and warns once.
    """
    leaves = _LEAVES.get()
    if leaves is None:
        return coerce(tp, data, where)
    key = (where, id(tp))  # the entry holds tp, so no other type takes its id while it is kept
    hit = leaves.get(key)
    if hit is not None and _same_leaf(hit[1], data):
        return hit[2]
    value = coerce(tp, data, where)
    leaves[key] = (tp, data, value)
    return value


def phase() -> Phase:
    """Return the pass construction is in."""
    return _PHASE.get()


def collect(error: ConfargError) -> bool:
    """Record *error* and return True where the dry pass collects errors at this point; False where it must raise."""
    errors = _ERRORS.get()
    if errors is None:
        return False
    errors.append(error)  # its traceback kept: a lone error raises as itself, a group drops each one's
    return True


@contextlib.contextmanager
def decorating[E: ConfargError](kind: type[E] | tuple[type[E], ...], decorate: Callable[[E], E]) -> Generator[None]:
    """Return ``decorate(e)`` in place of each error *e* of *kind* the block raises or the dry pass collects in it.

    A site that adds to an error on its way up (a remedy, a note) wraps the construction below
    it in this: an error the dry pass collects never passes the site's ``except``.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#several-errors-raise-together
    """
    errors = _ERRORS.get()
    start = len(errors) if errors is not None else 0
    try:
        yield
    except kind as e:
        decorated = decorate(e)
        if decorated is e:
            raise
        raise decorated from None
    finally:
        if errors is not None:
            errors[start:] = [decorate(e) if isinstance(e, kind) else e for e in errors[start:]]


@contextlib.contextmanager
def failing_fast() -> Generator[None]:
    """Stop collecting for the block: a variant on trial stops at its first error, which the walk reads."""
    token = _ERRORS.set(None)
    try:
        yield
    finally:
        _ERRORS.reset(token)


@contextlib.contextmanager
def user_code() -> Generator[None]:
    """Leave both passes for the block, which runs user code: a ``build()`` it makes runs its own two."""
    phase_token = _PHASE.set(Phase.ONE_PASS)
    errors_token = _ERRORS.set(None)
    leaves_token = _LEAVES.set(None)
    try:
        yield
    finally:
        _LEAVES.reset(leaves_token)
        _ERRORS.reset(errors_token)
        _PHASE.reset(phase_token)


class Collected(Exception):  # a marker, not an error a user meets
    """Raised by a node of the dry pass whose errors were collected: there is nothing to build its parent from."""


def each[T](steps: Iterable[Callable[[], T]]) -> list[T]:
    """Return the value of each of *steps*, in order: where the dry pass collects, each runs past the errors of others.

    Raises:
        Collected: If a step failed, its error collected.
        ConfargError: What a step raised, where errors are not collected.
    """
    values: list[T] = []
    failed = False
    for step in steps:
        try:
            values.append(step())
        except Collected:
            failed = True
        except ConfargError as error:
            if not collect(error):
                raise
            failed = True
    if failed:
        raise Collected
    return values


def holds_unbuilt(value: Any) -> bool:
    """Return whether *value*, a list, tuple, set or dict the dry pass built, holds an :class:`Unbuilt` at any depth."""
    if isinstance(value, Unbuilt):
        return True
    if isinstance(value, dict):
        return any(holds_unbuilt(v) for v in value.values())
    if isinstance(value, list | tuple | set | frozenset):
        return any(holds_unbuilt(v) for v in value)
    return False


def user_code_failed(error: Exception, subject: str, doing: str, path: FieldPath) -> Exception:
    """Return what *error*, raised by user code confarg called at *path*, leaves ``build()`` as.

    A ``TypeError`` refuses the arguments confarg passed: a ``TypeCoercionError`` naming
    *subject* and *path*, chained to it. Anything else is the user's own, a validation a
    caller may catch by its type: it is *error* itself, a note saying it was raised *doing*
    *subject* at *path*.

    Dev Notes:
        docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#a-constructors-typeerror-is-a-refusal
    """
    if isinstance(error, TypeError):
        refusal = TypeCoercionError.refused_its_arguments(subject, path, str(error))
        refusal.__cause__ = error
        return refusal
    error.add_note(f"while {doing} {subject} at {_spelled_where(path)}")
    return error


class ConstructorFailed(Exception):  # a marker, not an error a user meets
    """Carries what user code raised in the real pass past every walk, to the edge of :func:`two_phase`.

    Attributes:
        error: What it raised.
        raised: What ``build()`` raises for it (:func:`user_code_failed`).
    """

    def __init__(self, error: Exception, raised: Exception) -> None:
        super().__init__(error)
        self.error = error
        self.raised = raised


def two_phase[T](build: Callable[[], T], what: str, *, real: bool = True) -> T | None:
    """Return ``build()``, run once dry to find every error, then for real; with *real* off, the dry pass alone, None.

    Raises:
        ConfargError: The one error the dry pass found.
        ConfargErrorGroup: Every error it found, where it found several.
        Exception: What a constructor raised in the real pass, as it raised it.
    """
    errors: list[ConfargError] = []
    leaves_token = _LEAVES.set({})
    try:
        phase_token = _PHASE.set(Phase.DRY)
        errors_token = _ERRORS.set(errors)
        try:
            build()
        except Collected:
            pass  # every error it stands for is in errors
        except ConfargError as e:
            errors.append(e)
        finally:
            _ERRORS.reset(errors_token)
            _PHASE.reset(phase_token)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ConfargErrorGroup(what, [e.with_traceback(None) for e in errors])
        if not real:
            return None
        phase_token = _PHASE.set(Phase.REAL)
        try:
            return build()
        except ConstructorFailed as failed:
            error = failed.raised
        finally:
            _PHASE.reset(phase_token)
    finally:
        _LEAVES.reset(leaves_token)
    raise error
