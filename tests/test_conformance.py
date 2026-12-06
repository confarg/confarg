# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Tests for the structural conformance rules of ``confarg._conformance``."""

from __future__ import annotations

import abc
import functools
import inspect
from typing import Any, Protocol, overload

import pytest

from confarg._conformance import (
    call_conforms,
    class_conforms,
    class_satisfies,
    instance_conforms,
    is_protocol,
    is_synthetic_constructor,
    protocol_members,
    stub_constructor,
)


def _expected(stub: Any) -> inspect.Signature:
    """Return the expected signature *stub* spells, string annotations resolved."""
    return inspect.signature(stub, eval_str=True)


# The expected signatures: each stub spells the call it stands for.


def _one_positional(a, /): ...


def _none(): ...


def _one_named(x): ...


def _optional_positional(a=0, /): ...


def _keyword_only(*, k): ...


def _optional_keyword(*, k=0): ...


def _var_positional(*args: int): ...


def _var_keyword(**kwargs: int): ...


def _gradual_tail(a, /, *args, **kwargs): ...


def _gradual_any(*args: Any, **kwargs: Any): ...


def _typed_pair(*args: int, **kwargs: int): ...


# The implementations.


def _takes_x(x: int) -> int:
    return x


def _optional_x(x: int = 0) -> int:
    return x


def _kw_only(*, x: int) -> int:
    return x


def _positional_only(x: int, /) -> int:
    return x


def _two(x: int, y: str) -> int:
    return x


def _star_args(*args: int) -> int:
    return 0


def _star_kwargs(**kwargs: int) -> int:
    return 0


def _both_stars(*args: int, **kwargs: int) -> int:
    return 0


def _nothing() -> int:
    return 0


def _with_required_keyword(x: int, *, k: str) -> int:
    return x


def _named_y(y: int) -> int:
    return y


class TestCallConformsImplementation:
    """The implementation side: what ``call_conforms`` reads off the callable it is given."""

    def test_positional_or_keyword_takes_a_position(self) -> None:
        """A positional-or-keyword parameter takes a positional argument."""
        assert call_conforms(_takes_x, _expected(_one_positional)) is None

    def test_positional_only_takes_a_position(self) -> None:
        """A positional-only parameter takes a positional argument."""
        assert call_conforms(_positional_only, _expected(_one_positional)) is None

    def test_positional_only_refuses_a_name(self) -> None:
        """A positional-only parameter cannot take an argument passed by name."""
        reason = call_conforms(_positional_only, _expected(_one_named))
        assert reason == "argument 'x' may be passed by name, but parameter 'x' is positional-only"

    def test_keyword_only_refuses_a_position(self) -> None:
        """A keyword-only parameter cannot take a positional argument (BUG-291)."""
        reason = call_conforms(_kw_only, _expected(_one_positional))
        assert reason == "argument 1 is passed by position, and no parameter takes it ('x' is keyword-only)"

    def test_optional_parameter_takes_a_position(self) -> None:
        """An optional parameter takes a positional argument as well as a required one does (BUG-291)."""
        assert call_conforms(_optional_x, _expected(_one_positional)) is None

    def test_var_positional_takes_every_position(self) -> None:
        """``*args`` takes any positional argument."""
        assert call_conforms(_star_args, _expected(_one_positional)) is None

    def test_var_positional_refuses_a_name(self) -> None:
        """``*args`` takes no argument passed by name."""
        reason = call_conforms(_star_args, _expected(_one_named))
        assert reason == "argument 'x' may be passed by name, and no parameter takes it"

    def test_var_keyword_takes_a_keyword(self) -> None:
        """``**kwargs`` takes a keyword argument no parameter is named for."""
        assert call_conforms(_star_kwargs, _expected(_keyword_only)) is None

    def test_both_stars_take_a_named_argument(self) -> None:
        """``*args`` and ``**kwargs`` together take an argument passed by position or by name."""
        assert call_conforms(_both_stars, _expected(_one_named)) is None

    def test_required_parameter_left_unfilled_is_refused(self) -> None:
        """A required parameter the call never fills is refused."""
        reason = call_conforms(_two, _expected(_one_positional))
        assert reason == "parameter 'y' is required, and the call never passes it"

    def test_partial_bound_argument_is_not_required(self) -> None:
        """A partial's bound argument is no longer one the call must pass."""
        assert call_conforms(functools.partial(_two, y="s"), _expected(_one_positional)) is None

    def test_partial_bound_by_name_turns_the_rest_keyword_only(self) -> None:
        """A partial binding its first parameter by name leaves the next one keyword-only."""
        reason = call_conforms(functools.partial(_two, x=1), _expected(_one_positional))
        assert reason == "argument 1 is passed by position, and no parameter takes it ('y' is keyword-only)"

    def test_uninspectable_builtin_is_accepted(self) -> None:
        """A callable whose signature ``inspect`` cannot read is accepted unchecked."""

        class Uninspectable:
            def __call__(self) -> None: ...

            @property
            def __signature__(self) -> inspect.Signature:
                msg = "no signature found"
                raise ValueError(msg)

        assert call_conforms(Uninspectable(), _expected(_typed_pair)) is None

    def test_non_callable_is_refused(self) -> None:
        """Something that cannot be called at all is refused."""
        assert call_conforms(3, _expected(_none)) == "3 is not callable"

    def test_class_is_read_by_its_constructor(self) -> None:
        """A class is called through its constructor, whose receiver is no parameter."""

        class Point:
            def __init__(self, x: int) -> None:
                self.x = x

        assert call_conforms(Point, _expected(_one_positional)) is None
        assert call_conforms(Point, _expected(_none)) == "parameter 'x' is required, and the call never passes it"


class TestCallConformsExpected:
    """The expected side: every way the expected signature can be called must work (BUG-291)."""

    def test_no_argument_refuses_a_required_parameter(self) -> None:
        """A call with no argument refuses a callable that requires one."""
        assert call_conforms(_takes_x, _expected(_none)) == "parameter 'x' is required, and the call never passes it"

    def test_no_argument_takes_an_optional_parameter(self) -> None:
        """A call with no argument takes a callable whose parameters all have defaults."""
        assert call_conforms(_optional_x, _expected(_none)) is None

    def test_extra_positional_is_refused(self) -> None:
        """A call passing more positional arguments than the callable takes is refused."""
        reason = call_conforms(_nothing, _expected(_one_positional))
        assert reason == "argument 1 is passed by position, and no parameter takes it"

    def test_named_argument_must_reach_the_same_name(self) -> None:
        """An argument passed by position or by name needs a parameter of that name at that position."""
        reason = call_conforms(_named_y, _expected(_one_named))
        assert reason == "argument 'x' may be passed by name, but the parameter at its position is 'y'"

    def test_named_argument_reaches_a_parameter_of_that_name(self) -> None:
        """An argument passed by position or by name is taken by a parameter of that name at that position."""
        assert call_conforms(_takes_x, _expected(_one_named)) is None

    def test_keyword_only_needs_a_parameter_of_that_name(self) -> None:
        """An expected keyword-only argument needs a parameter of its name, or ``**kwargs``."""
        assert call_conforms(_nothing, _expected(_keyword_only)) == "keyword 'k' is passed, and no parameter takes it"

    def test_keyword_only_is_taken_by_a_positional_or_keyword_parameter(self) -> None:
        """An expected keyword-only argument is taken by a positional-or-keyword parameter of its name."""

        def takes_k(k: int) -> int:
            return k

        assert call_conforms(takes_k, _expected(_keyword_only)) is None

    def test_expected_default_needs_an_optional_parameter(self) -> None:
        """An argument the call may leave out needs a parameter with a default."""
        reason = call_conforms(_takes_x, _expected(_optional_positional))
        assert reason == "argument 1 may be left out, but parameter 'x' is required"

    def test_expected_default_keyword_needs_an_optional_parameter(self) -> None:
        """A keyword argument the call may leave out needs a parameter with a default."""

        def needs_k(*, k: int) -> int:
            return k

        def lax(*, k: int = 1, other: int = 1) -> int:
            return k

        reason = call_conforms(needs_k, _expected(_optional_keyword))
        assert reason == "keyword 'k' may be left out, but parameter 'k' is required"
        assert call_conforms(lax, _expected(_optional_keyword)) is None

    def test_expected_var_positional_needs_var_positional(self) -> None:
        """An expected ``*args`` needs the callable's own ``*args``."""
        assert call_conforms(_star_args, _expected(_var_positional)) is None
        reason = call_conforms(_optional_x, _expected(_var_positional))
        assert reason == "extra positional arguments are passed, and no '*args' takes them"

    def test_expected_var_keyword_needs_var_keyword(self) -> None:
        """An expected ``**kwargs`` needs the callable's own ``**kwargs``."""
        assert call_conforms(_star_kwargs, _expected(_var_keyword)) is None
        reason = call_conforms(_optional_x, _expected(_var_keyword))
        assert reason == "extra keyword arguments are passed, and no '**kwargs' takes them"

    def test_typed_pair_is_no_gradual_tail(self) -> None:
        """A ``*args, **kwargs`` pair annotated other than ``Any`` needs both of the callable's own."""
        reason = call_conforms(_nothing, _expected(_typed_pair))
        assert reason == "extra positional arguments are passed, and no '*args' takes them"
        assert call_conforms(_both_stars, _expected(_typed_pair)) is None

    @pytest.mark.parametrize("stub", [_gradual_tail, _gradual_any], ids=["unannotated", "any"])
    @pytest.mark.parametrize("impl", [_two, _with_required_keyword, _positional_only, _takes_x])
    def test_gradual_tail_takes_any_further_parameter(self, stub: Any, impl: Any) -> None:
        """An unannotated or ``Any`` ``*args, **kwargs`` pair reads as ``...``: any further parameter is taken."""
        if stub is _gradual_any:
            assert call_conforms(_nothing, _expected(stub)) is None
        assert call_conforms(impl, _expected(stub)) is None

    def test_gradual_tail_keeps_its_prefix(self) -> None:
        """The parameters before a gradual pair are still checked."""
        reason = call_conforms(_nothing, _expected(_gradual_tail))
        assert reason == "argument 1 is passed by position, and no parameter takes it"


class TestCallConformsTwoRoutes:
    """An argument a call may pass two ways must reach one parameter either way."""

    def test_named_argument_split_between_star_args_and_a_keyword_only_parameter(self) -> None:
        """Passed by position, the argument goes to ``*args``, leaving a required parameter of its name unset."""

        def split(*args: int, x: int) -> int:
            return x

        def split_optional(*args: int, x: int = 0) -> int:
            return x

        reason = call_conforms(split, _expected(_one_named))
        assert reason == "argument 'x' passed by position goes to '*args', leaving 'x' unset"
        assert call_conforms(split_optional, _expected(_one_named)) is None

    def test_keyword_reaching_a_parameter_a_position_fills(self) -> None:
        """A keyword argument naming the parameter a positional argument already fills is refused."""

        def first_then_keyword(a, /, *, x): ...

        reason = call_conforms(_takes_x, _expected(first_then_keyword))
        assert reason == "keyword 'x' is passed, but 'x' already takes a positional argument"


class _Greeter(Protocol):
    def greet(self) -> str: ...


class _Loud(_Greeter, Protocol):
    def shout(self) -> str: ...


class _Nominal(_Greeter):
    def greet(self) -> str:
        return "hi"


class _Structural:
    def greet(self) -> str:
        return "hi"


class TestIsProtocol:
    """``is_protocol`` answers for a class declared a Protocol, on every supported version."""

    @pytest.mark.parametrize("tp", [_Greeter, _Loud], ids=["protocol", "sub-protocol"])
    def test_a_protocol_class(self, tp: type) -> None:
        """A class with ``Protocol`` among its bases is one."""
        assert is_protocol(tp)

    @pytest.mark.parametrize(
        "tp",
        [_Nominal, _Structural, Protocol, int, list[int], None, "_Greeter"],
        ids=["nominal-implementer", "structural-implementer", "Protocol-itself", "int", "alias", "none", "string"],
    )
    def test_anything_else(self, tp: Any) -> None:
        """An implementer, inheriting the Protocol or not, ``Protocol`` itself and a non-class are none."""
        assert not is_protocol(tp)

    def test_a_typing_extensions_protocol(self) -> None:
        """A ``typing_extensions.Protocol`` class is one too, a different class from ``typing``'s on 3.12."""
        typing_extensions = pytest.importorskip("typing_extensions")

        class Greeter(typing_extensions.Protocol):
            def greet(self) -> str:
                raise NotImplementedError  # ty cannot tell an importorskip module's Protocol for one

        class Implementer(Greeter):
            def greet(self) -> str:
                return "hi"

        assert is_protocol(Greeter)
        assert not is_protocol(Implementer)


# --- Protocol conformance (FEAT-57) -----------------------------------------------------------


class _Named(Protocol):
    name: str

    def greet(self) -> str: ...


class _BadSig:
    def greet(self, loud: bool) -> str:  # noqa: FBT001  # the wrong call shape under test
        return "bad"


class _LaxSig:
    def greet(self, *, other: int = 1) -> str:
        return "lax"


class _Partial(_Greeter):
    """_Inherits _Greeter's stub."""


class _WithDefault(Protocol):
    def greet(self) -> str:
        return "hi"


class _Inherits(_WithDefault):
    """_Inherits the Protocol's default implementation."""


class _AbstractWithBody(Protocol):
    @abc.abstractmethod
    def greet(self) -> str:
        return "body"


class _InheritsAbstract(_AbstractWithBody):
    pass


class _AsProperty:
    @property
    def greet(self) -> str:
        return "p"


class _AsValue:
    greet = 3


class _OnInstance:
    def __init__(self) -> None:
        self.greet = lambda: "i"


class _AsyncGreet:
    async def greet(self) -> str:
        return "a"


class _Overloaded(Protocol):
    @overload
    def get(self, i: int) -> int: ...
    @overload
    def get(self, i: str) -> str: ...
    def get(self, i: Any) -> Any: ...


class _OverloadedStructural:
    def get(self, i: Any) -> Any:
        return i


class _OverloadedNominal(_Overloaded):
    pass


class _SupportsLT(Protocol):
    def __lt__(self, other: Any) -> bool: ...


class _SupportsEq(Protocol):  # noqa: PLW1641  # an __eq__ Protocol needs no __hash__
    def __eq__(self, other: object, /) -> bool: ...  # positional-only, as typeshed's object.__eq__


class _Bare:
    pass


class _CallAndLabel(Protocol):
    label: str

    def __call__(self) -> int: ...


class _StaticP(Protocol):
    @staticmethod
    def make(x: int) -> int: ...


class _StaticImpl:
    @staticmethod
    def make(x: int) -> int:
        return x


class _InstanceForStatic:
    def make(self, x: int) -> int:
        return x


class _ClassP(Protocol):
    @classmethod
    def make(cls, x: int) -> Any: ...


class _ClassImpl:
    @classmethod
    def make(cls, x: int) -> Any:
        return cls


class _Empty(Protocol):
    pass


class _Configured(Protocol):
    def __init__(self, name: str) -> None: ...


class _InheritsStubInit(_Configured):
    pass


class _OwnInit(_Configured):
    def __init__(self, name: str) -> None:
        self.name = name


class TestTypingExtensionsProtocol:
    """A ``typing_extensions.Protocol`` class conforms as a ``typing`` one does, a distinct class on 3.12."""

    def test_conformance_and_its_synthetic_constructor(self) -> None:
        """Conformance reads it, and its implementer's inherited constructor is synthetic."""
        tx = pytest.importorskip("typing_extensions")

        class TeGreeter(tx.Protocol):
            def greet(self) -> str:
                raise NotImplementedError  # ty cannot tell an importorskip module's Protocol for one

        class TeNominal(TeGreeter):
            def greet(self) -> str:
                return "tx"

        assert is_protocol(TeGreeter)
        assert class_conforms(_Structural, TeGreeter) is None
        assert class_conforms(_BadSig, TeGreeter) is not None
        assert is_synthetic_constructor(TeNominal.__init__)


class TestIsSyntheticConstructor:
    """``is_synthetic_constructor`` knows typing's placeholder ``__init__``, and nothing a module lacks."""

    def test_none_is_no_synthetic_constructor(self) -> None:
        """A clobbered ``__init__ = None`` is none, though ``typing_extensions`` lacks ``_no_init`` on 3.13+."""
        pytest.importorskip("typing_extensions")
        assert not is_synthetic_constructor(None)


class TestProtocolMembers:
    """``protocol_members`` reads a Protocol's members and the call each method expects."""

    def test_methods_and_data_members(self) -> None:
        """A function is a method member, an annotation a data member, sorted by name."""
        members = protocol_members(_Named).members
        assert [(m.name, m.is_method) for m in members] == [("greet", True), ("name", False)]

    def test_the_expected_signature_drops_the_receiver(self) -> None:
        """A method's expected signature is the Protocol's, without self."""
        (member,) = protocol_members(_Greeter).members
        assert str(member.expected) == "() -> str"

    def test_a_staticmethod_keeps_its_parameters_and_a_classmethod_drops_cls(self) -> None:
        """A staticmethod has no receiver to drop; a classmethod's cls is dropped."""
        assert str(protocol_members(_StaticP).members[0].expected) == "(x: int) -> int"
        assert str(protocol_members(_ClassP).members[0].expected) == "(x: int) -> Any"

    def test_callback(self) -> None:
        """A Protocol whose only member is __call__ is a callback Protocol; one with another member beside it is not."""

        class Scorer(Protocol):
            def __call__(self, x: int) -> float: ...

        assert protocol_members(Scorer).is_callback
        assert not protocol_members(_CallAndLabel).is_callback

    def test_a_call_declared_as_data_is_no_callback(self) -> None:
        """A ``__call__`` annotated, set to None or made a property calls nothing: the Protocol stays struct-like."""

        class Annotated(Protocol):
            __call__: int

        class Cleared(Protocol):
            __call__: None = None

        class Property(Protocol):
            @property
            def __call__(self) -> int:
                raise NotImplementedError

        for proto in (Annotated, Cleared, Property):
            assert not protocol_members(proto).is_callback, proto

    def test_the_guard_refuses_a_class_that_is_no_protocol(self) -> None:
        """Asked of a nominal implementer, it raises its own TypeError on every version, never typing's."""
        with pytest.raises(
            TypeError,
            match=r"protocol_members\(\) is asked of .*_Nominal.*, which is no Protocol class",
        ):
            protocol_members(_Nominal)

    def test_eq_lists_hash_as_a_data_member(self) -> None:
        """A Protocol defining __eq__ also lists __hash__ (set to None), a data member every instance has."""
        members = {m.name: m.is_method for m in protocol_members(_SupportsEq).members}
        assert members == {"__eq__": True, "__hash__": False}


class TestClassConforms:
    """``class_conforms`` answers by methods and their call shapes, annotations ignored."""

    @pytest.mark.parametrize("cls", [_Nominal, _Structural, _LaxSig, _AsyncGreet])
    def test_conforming(self, cls: type) -> None:
        """Every member, each callable as the Protocol calls it, annotations ignored."""
        assert class_conforms(cls, _Greeter) is None

    def test_a_default_implementation_inherited_counts(self) -> None:
        """A member inherited from a Protocol with a real body is an implementation."""
        assert class_conforms(_Inherits, _WithDefault) is None

    @pytest.mark.parametrize(
        ("cls", "reason"),
        [
            (
                _BadSig,
                (
                    "its 'greet' cannot be called as the Protocol calls it:"
                    " parameter 'loud' is required, and the call never passes it"
                ),
            ),
            (_Bare, "it has no method 'greet'"),
            (_AsProperty, "its 'greet' is no method"),
            (_AsValue, "its 'greet' is no method"),
            (_OnInstance, "it has no method 'greet'"),
            (_Partial, "it inherits _Greeter.greet, which has no body"),
        ],
    )
    def test_refused(self, cls: type, reason: str) -> None:
        """The reason names the member and what does not fit."""
        assert class_conforms(cls, _Greeter) == reason

    def test_an_abstract_member_with_a_body_does_not_count(self) -> None:
        """An @abstractmethod inherited from a Protocol counts as missing whatever its body."""
        reason = class_conforms(_InheritsAbstract, _AbstractWithBody)
        assert reason == "it inherits _AbstractWithBody.greet, which has no body"

    def test_an_overloaded_method(self) -> None:
        """A structural implementer defining it conforms; a nominal one leaving it to the stub does not."""
        assert class_conforms(_OverloadedStructural, _Overloaded) is None
        assert class_conforms(_OverloadedNominal, _Overloaded) == "it inherits _Overloaded.get, which has no body"

    def test_the_ordering_methods_object_only_returns_not_implemented_for(self) -> None:
        """Object's __lt__ does not implement _SupportsLT; its __eq__ implements _SupportsEq."""
        assert class_conforms(_Bare, _SupportsLT) == "it has no method '__lt__'"
        assert class_conforms(_Bare, _SupportsEq) is None

    def test_a_metaclass_call_is_no_instance_call(self) -> None:
        """type.__call__ found on the metaclass does not make a class without __call__ an implementer."""
        assert class_conforms(_Structural, _CallAndLabel) == "it has no method '__call__'"

    def test_a_static_protocol_method(self) -> None:
        """A staticmethod is implemented by a staticmethod; an instance method keeps its receiver, and is refused."""
        assert class_conforms(_StaticImpl, _StaticP) is None
        assert class_conforms(_InstanceForStatic, _StaticP) is not None

    def test_a_class_protocol_method(self) -> None:
        """A classmethod is compared without the cls each binds; an instance method keeps its receiver: refused."""
        assert class_conforms(_ClassImpl, _ClassP) is None
        assert class_conforms(_InstanceForStatic, _ClassP) is not None

    def test_a_parameter_passable_by_name_must_keep_its_name(self) -> None:
        """A parameter the Protocol lets a call pass by name keeps that name, as ty reads it."""

        class Renamed:  # noqa: PLW1641  # an __eq__ Protocol needs no __hash__
            def __eq__(self, x: object) -> bool:
                return True

        class KeywordEq(Protocol):  # noqa: PLW1641  # an __eq__ Protocol needs no __hash__
            def __eq__(self, other: object) -> bool: ...

        assert class_conforms(Renamed, _SupportsEq) is None
        assert class_conforms(Renamed, KeywordEq) is not None

    def test_a_protocol_with_no_members(self) -> None:
        """Every class implements a Protocol with no members."""
        assert class_conforms(_Bare, _Empty) is None

    def test_the_same_reason_every_time(self) -> None:
        """Members are walked sorted, so the one a refusal names never varies."""

        class Two(Protocol):
            def b(self) -> None: ...
            def a(self) -> None: ...

        assert class_conforms(_Bare, Two) == "it has no method 'a'"


class TestClassSatisfies:
    """``class_satisfies`` answers whether a class makes values of another, a Protocol by its methods."""

    @pytest.mark.parametrize(
        ("cls", "target", "expected"),
        [
            (_Nominal, _Greeter, True),
            (_Structural, _Greeter, True),
            (_Bare, _Greeter, False),
            (_Greeter, _Greeter, False),
            (bool, int, True),
            (str, int, False),
        ],
    )
    def test_subclass_or_concrete_implementer(self, cls: type, target: type, *, expected: bool) -> None:
        """A subclass, or a class that is no Protocol and implements the Protocol's methods."""
        assert class_satisfies(cls, target) is expected

    def test_an_issubclass_that_raises_answers_false(self) -> None:
        """A target ``issubclass`` refuses to test answers False, never raises."""

        class Refusing(type):
            def __subclasscheck__(cls, sub: type) -> bool:
                raise TypeError

        assert class_satisfies(int, Refusing("Odd", (), {})) is False


class TestInstanceConforms:
    """``instance_conforms`` adds the data members, checked on the built instance."""

    def test_a_data_member_set_in_init(self) -> None:
        """A data member is checked on the built instance, where __init__ set it."""

        class InitAttr:
            def __init__(self, name: str) -> None:
                self.name = name

            def greet(self) -> str:
                return self.name

        assert instance_conforms(InitAttr("x"), _Named) is None

    def test_a_missing_data_member(self) -> None:
        """An instance lacking a declared data member is refused by its name."""
        assert instance_conforms(_Structural(), _Named) == "it has no attribute 'name'"


class TestStubConstructor:
    """``stub_constructor`` names the Protocol whose stub ``__init__`` a class would call."""

    def test_a_protocol_stub_init_inherited(self) -> None:
        """A class whose constructor is a Protocol's __init__ stub cannot be built."""
        assert stub_constructor(_InheritsStubInit) is _Configured
        assert stub_constructor(_OwnInit) is None

    def test_typing_synthetic_init_is_no_stub(self) -> None:
        """Typing's own synthetic __init__ takes nothing; it is no stub, and is read as object's instead."""
        assert stub_constructor(_Partial) is None
        assert is_synthetic_constructor(_Partial.__init__)
