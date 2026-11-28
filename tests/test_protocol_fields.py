# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Protocol-typed fields on every channel and front-end (FEAT-57).

A Protocol is an abstract base its implementers are named into with the class key; a class
implements it by its members and its methods' call shapes, data members checked on the built
instance.
"""

from __future__ import annotations

import functools
import uuid
import warnings
from collections.abc import Callable  # noqa: TC003  # confarg resolves the annotations at runtime
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import pytest

import confarg
from confarg.exceptions import AmbiguousUnionError, ConfargError, ConfargWarning, TypeCoercionError

if TYPE_CHECKING:
    from tests._loaders import ConfargLoader

M = __name__


class _Greeter(Protocol):
    def greet(self) -> str: ...


@runtime_checkable
class _RuntimeGreeter(Protocol):
    def greet(self) -> str: ...


class _Named(Protocol):
    name: str

    def greet(self) -> str: ...


class _Loud(_Greeter, Protocol):
    def shout(self) -> str: ...


@dataclass
class _Nominal(_Greeter):
    name: str = "n"

    def greet(self) -> str:
        return "nominal"


@dataclass
class _Structural:
    name: str = "s"

    def greet(self) -> str:
        return self.name


class _BadSig:
    def greet(self, loud: bool) -> str:  # noqa: FBT001  # the wrong call shape under test
        return str(loud)


class _LaxSig:
    def greet(self, *, other: int = 1) -> str:
        return str(other)


class _NoAttr:
    def greet(self) -> str:
        return "no attr"


class _Computed:
    def __init__(self, first: str = "ada") -> None:
        self.name = first.title()

    def greet(self) -> str:
        return self.name


class _Impl(_Greeter):
    """A nominal implementer with no __init__ of its own: it inherits typing's synthetic one."""

    def greet(self) -> str:
        return "impl"


@dataclass
class _NotConforming(_Greeter):
    """Inherits _Greeter, and leaves greet to its stub."""

    size: int = 0


class _Configured(Protocol):
    def __init__(self, name: str) -> None: ...

    def greet(self) -> str: ...


class _InheritsStubInit(_Configured):
    def greet(self) -> str:
        return "stub init"


class _HasUpper(Protocol):
    def upper(self) -> str: ...


class _HasUrn(Protocol):
    urn: str


class _Reader(Protocol):
    def read(self) -> str: ...


class _Writer(Protocol):
    def write(self, s: str) -> None: ...


@dataclass
class _Buffer:
    data: str = ""

    def read(self) -> str:
        return self.data

    def write(self, s: str) -> None:
        self.data += s


@dataclass
class _Other:
    size: int = 0


@dataclass
class _Cfg:
    g: _Greeter | None = None
    n: _Named | None = None
    r: _RuntimeGreeter | None = None
    t: type[_Greeter] | None = None
    k: dict[type[_Greeter], int] = field(default_factory=dict)
    f: Callable[..., _Greeter] | None = None
    c: _Configured | None = None
    u: _Greeter | _Other | None = None
    gs: list[_Greeter] = field(default_factory=list)
    io: _Reader | _Writer | None = None
    up: _HasUpper | None = None
    urn: _HasUrn | None = None


class TestTag:
    """A class key names a class implementing the Protocol, inheriting it or not."""

    @pytest.mark.parametrize("cls", [_Nominal, _Structural, _LaxSig])
    def test_a_class_implementing_it_builds(self, loader: ConfargLoader, cls: type) -> None:
        """--g.class names any class whose methods conform, nominal or structural."""
        cfg = loader.load(_Cfg, argv=["--g.class", f"{M}.{cls.__name__}"], env={})
        assert type(cfg.g) is cls

    def test_its_fields_are_set_beside_the_tag(self, loader: ConfargLoader) -> None:
        """The implementer's own fields are set as flags beside the tag."""
        cfg = loader.load(_Cfg, argv=["--g.class", f"{M}._Structural", "--g.name", "x"], env={})
        assert cfg.g == _Structural(name="x")

    def test_a_structural_implementers_own_fields(self, loader: ConfargLoader) -> None:
        """A field only the structural implementer declares is set beside its tag, nobody inheriting the Protocol."""
        cfg = loader.load(_Cfg, argv=["--n.class", f"{M}._Computed", "--n.first", "grace"], env={})
        assert cfg.n.name == "Grace"

    def test_the_environment_spells_the_tag(self, loader: ConfargLoader) -> None:
        """APP_G__CLASS names the implementer as --g.class does."""
        env = {"APP_G__CLASS": f"{M}._Structural", "APP_G__NAME": "e"}
        assert loader.load(_Cfg, argv=[], env=env, env_prefix="APP_").g == _Structural(name="e")

    def test_the_tag_and_a_field_from_two_layers(self, loader: ConfargLoader) -> None:
        """The tag from the environment and a field from argv merge into one implementer."""
        cfg = loader.load(_Cfg, argv=["--g.name", "x"], env={"APP_G__CLASS": f"{M}._Structural"}, env_prefix="APP_")
        assert cfg.g == _Structural(name="x")

    def test_a_wrong_call_shape_is_refused(self) -> None:
        """A method the Protocol cannot call as it declares is refused, naming the parameter."""
        with pytest.raises(TypeCoercionError) as excinfo:
            confarg.build(_Cfg, {"g": {"class": f"{M}._BadSig"}})
        assert str(excinfo.value) == (
            f"Class '{M}._BadSig' at 'g' does not implement {M}._Greeter: its 'greet' cannot be called as the"
            " Protocol calls it: parameter 'loud' is required, and the call never passes it."
        )

    def test_the_refusal_is_the_same_every_time(self) -> None:
        """The same refusal, word for word, across two builds."""
        messages = set()
        for _ in range(2):
            with pytest.raises(TypeCoercionError) as excinfo:
                confarg.build(_Cfg, {"g": {"class": f"{M}._Other"}})
            messages.add(str(excinfo.value))
        assert messages == {f"Class '{M}._Other' at 'g' does not implement {M}._Greeter: it has no method 'greet'."}

    def test_a_runtime_checkable_protocol_answers_the_same(self) -> None:
        """Isinstance would take _BadSig by its member names; the conformance rule refuses it all the same."""
        with pytest.raises(TypeCoercionError, match="does not implement"):
            confarg.build(_Cfg, {"r": {"class": f"{M}._BadSig"}})
        assert confarg.build(_Cfg, {"r": {"class": f"{M}._Structural"}}).r == _Structural()

    def test_a_nominal_implementer_leaving_a_stub_is_refused(self) -> None:
        """Inheriting the Protocol does not implement it: a stub left unimplemented is refused."""
        with pytest.raises(TypeCoercionError, match=r"it inherits _Greeter\.greet, which has no body"):
            confarg.build(_Cfg, {"g": {"class": f"{M}._NotConforming"}})

    @pytest.mark.parametrize("proto", ["_Greeter", "_Loud"])
    def test_a_protocol_class_is_refused(self, proto: str) -> None:
        """The field's Protocol, or a sub-Protocol, is no class that can be built."""
        with pytest.raises(TypeCoercionError, match="is a Protocol, so it cannot be built"):
            confarg.build(_Cfg, {"g": {"class": f"{M}.{proto}"}})


class TestUntagged:
    """A Protocol demands its class key, whatever the value holds."""

    def test_a_value_without_the_tag_is_refused(self, loader: ConfargLoader) -> None:
        """An untagged value names the class key, offering the nominal implementers as examples."""
        with pytest.raises(ConfargError) as excinfo:
            loader.load(_Cfg, argv=["--g.name", "x"], env={})
        message = str(excinfo.value)
        assert f"{M}._Greeter at 'g' is a Protocol: name a class implementing it with the class key, g.class" in message
        assert f"{M}._Nominal" in message

    def test_an_empty_value_is_refused(self) -> None:
        """An empty mapping is no implementer either."""
        with pytest.raises(TypeCoercionError, match="is a Protocol: name a class implementing it"):
            confarg.build(_Cfg, {"g": {}})

    def test_a_protocol_nobody_inherits_offers_no_example(self) -> None:
        """A Protocol with no nominal implementer names the key alone."""
        with pytest.raises(TypeCoercionError) as excinfo:
            confarg.build(_Cfg, {"n": {"name": "x"}})
        assert str(excinfo.value).endswith(
            f"{M}._Named at 'n' is a Protocol: name a class implementing it with the class key, n.class.",
        )


class TestDataMembers:
    """A data member is checked on the built instance."""

    def test_a_data_member_set_by_the_constructor(self) -> None:
        """A data member existing only once built is found on the instance."""
        built = confarg.build(_Cfg, {"n": {"class": f"{M}._Computed", "first": "grace"}}).n
        assert built is not None
        assert built.name == "Grace"

    def test_a_missing_data_member_is_refused_at_build(self, loader: ConfargLoader) -> None:
        """The refusal comes at build(), never at merge()."""
        argv = ["--n.class", f"{M}._NoAttr"]
        assert loader.merge(_Cfg, argv=argv, env={}) == {"n": {"class": f"{M}._NoAttr"}}
        with pytest.raises(ConfargError, match=r"does not implement .*_Named: it has no attribute 'name'"):
            loader.load(_Cfg, argv=argv, env={})


class TestConstructor:
    """A class calling a Protocol's stub ``__init__`` cannot be built."""

    def test_typings_synthetic_init_takes_nothing(self) -> None:
        """A nominal implementer without an __init__ of its own takes no key, before and after its first call."""
        for _ in range(2):
            assert isinstance(confarg.build(_Cfg, {"g": {"class": f"{M}._Impl"}}).g, _Impl)
            with pytest.raises(TypeCoercionError, match=r"Unknown field\(s\) \['name'\] for _Impl"):
                confarg.build(_Cfg, {"g": {"class": f"{M}._Impl", "name": "x"}})

    def test_a_protocol_stub_init_is_refused(self, loader: ConfargLoader) -> None:
        """A class whose constructor is a Protocol's stub __init__ cannot be built: the key would vanish."""
        with pytest.raises(ConfargError) as excinfo:
            loader.load(_Cfg, argv=["--c.class", f"{M}._InheritsStubInit", "--c.name", "x"], env={})
        assert f"Class '{M}._InheritsStubInit' at 'c' cannot be built: its constructor is _Configured.__init__" in str(
            excinfo.value,
        )


class TestTypeReference:
    """A ``type[P]`` field takes a concrete class whose methods conform."""

    def test_a_conforming_class(self, loader: ConfargLoader) -> None:
        """type[P] takes a class whose methods conform, structural included."""
        assert loader.load(_Cfg, argv=["--t", f"{M}._Structural"], env={}).t is _Structural

    def test_a_class_that_does_not_conform(self) -> None:
        """A class whose method does not fit is refused, naming why."""
        with pytest.raises(TypeCoercionError) as excinfo:
            confarg.build(_Cfg, {"t": f"{M}._BadSig"})
        assert str(excinfo.value).startswith(f"Class '{M}._BadSig' at 't' does not implement {M}._Greeter: its 'greet'")

    def test_a_protocol_class_is_refused(self) -> None:
        """Only a concrete class is a type[P], as PEP 544 rules."""
        with pytest.raises(
            TypeCoercionError,
            match=r"is a Protocol, where a concrete class implementing .*_Greeter is required",
        ):
            confarg.build(_Cfg, {"t": f"{M}._Loud"})

    def test_a_dict_keyed_by_implementers(self) -> None:
        """dict[type[P], V] reads its keys by the same rule."""
        assert confarg.build(_Cfg, {"k": {f"{M}._Structural": 1}}).k == {_Structural: 1}
        with pytest.raises(TypeCoercionError, match="does not implement"):
            confarg.build(_Cfg, {"k": {f"{M}._BadSig": 1}})

    def test_the_dump_writes_a_conforming_class_and_reads_it_back(self) -> None:
        """A conforming class dumps as its path, with no warning."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            dumped = confarg.dump(_Cfg(t=_Structural))
        assert confarg.build(_Cfg, dumped).t is _Structural

    def test_the_dump_of_a_class_that_does_not_conform_warns(self) -> None:
        """A class the read-back would refuse is written as foreign, with its warning."""
        with pytest.warns(ConfargWarning, match="will not read back"):
            confarg.dump(_Cfg(t=_BadSig))  # ty: ignore[invalid-argument-type]  # the wrong class under test


class TestFactory:
    """A bare class path under ``Callable[..., P]`` is a factory whose methods conform."""

    def test_a_conforming_class_is_a_factory(self) -> None:
        """Callable[..., P] takes a bare class path whose methods conform, as a factory."""
        f = confarg.build(_Cfg, {"f": f"{M}._Structural"}).f
        assert isinstance(f, functools.partial)
        assert f().greet() == "s"

    def test_a_class_that_does_not_conform_is_refused(self) -> None:
        """A class whose instances do not implement the declared return is refused as a factory."""
        with pytest.raises(TypeCoercionError, match="would be used as a factory, but its instances are not _Greeter"):
            confarg.build(_Cfg, {"f": f"{M}._Other"})


class TestDump:
    """An implementer dumps with its class key and reads back."""

    def test_an_implementer_dumps_with_its_tag_and_reads_back(self) -> None:
        """dump() writes the implementer's class key; the dump loads back to the same value, with no warning."""
        cfg = _Cfg(g=_Structural(name="x"))
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            dumped = confarg.dump(cfg)
        assert dumped["g"] == {"class": f"{M}._Structural", "name": "x"}
        assert confarg.build(_Cfg, dumped).g == cfg.g

    def test_a_value_that_does_not_implement_it_warns(self) -> None:
        """A value of a class that does not conform is written as foreign, with its warning."""
        with pytest.warns(ConfargWarning, match="will not read back"):
            confarg.dump(_Cfg(g=_BadSig()))  # ty: ignore[invalid-argument-type]  # the dump of an ill-typed value is the case

    def test_a_conforming_value_that_is_no_struct_warns(self) -> None:
        """A str implementing _HasUpper dumps as an Any node writes it, warning that it will not read back."""
        with pytest.warns(ConfargWarning, match="will not read back"):
            confarg.dump(_Cfg(up="text"))


class TestNonStructImplementer:
    """A conforming class that is no struct is built and dumped as under ``Any``."""

    def test_a_registered_leaf_named_by_the_tag_builds(self) -> None:
        """A conforming leaf is built as an Any node builds it."""
        hexa = "12345678123456781234567812345678"
        assert confarg.build(_Cfg, {"urn": {"class": "uuid.UUID", "hex": hexa}}).urn == uuid.UUID(hexa)

    def test_a_builtin_gets_any_s_refusal(self) -> None:
        """{class: builtins.str} is refused as under Any, never with a raw ValueError."""
        with pytest.raises(TypeCoercionError):
            confarg.build(_Cfg, {"up": {"class": "builtins.str"}})


class TestContainers:
    """Protocols inside containers and unions."""

    def test_a_list_of_implementers(self) -> None:
        """Each item names its implementer."""
        gs = confarg.build(_Cfg, {"gs": [{"class": f"{M}._Structural"}, {"class": f"{M}._Nominal"}]}).gs
        assert gs == [_Structural(), _Nominal()]

    def test_beside_a_struct_in_a_union(self) -> None:
        """An untagged value builds the struct variant; a tagged one the implementer."""
        assert confarg.build(_Cfg, {"u": {"size": 3}}).u == _Other(size=3)
        assert confarg.build(_Cfg, {"u": {"class": f"{M}._Structural"}}).u == _Structural()

    def test_a_class_two_protocol_variants_admit_is_ambiguous(self) -> None:
        """_Buffer implements _Reader and _Writer: refused until BUG-300 builds the first binding."""
        with pytest.raises(AmbiguousUnionError, match="matches multiple union variants"):
            confarg.build(_Cfg, {"io": {"class": f"{M}._Buffer"}})

    def test_the_root_target(self) -> None:
        """A Protocol target builds the class its root class key names."""
        assert confarg.build(_Greeter, {"class": f"{M}._Structural"}) == _Structural()


class TestHelp:
    """``--help`` lists a Protocol field's class key and its implementers' flags."""

    def test_the_tag_and_a_nominal_implementers_flags(self, populating_loader: ConfargLoader) -> None:
        """--g.class is registered, with the fields of an implementer known by inheritance."""
        flags = populating_loader.registered_flags(_Cfg)
        if flags is None:
            pytest.skip("this front-end registers no flags")
        assert {"g.class", "g.name"} <= flags

    def test_a_named_structural_implementers_flags(self, populating_loader: ConfargLoader) -> None:
        """A structural implementer named earlier on the line has its flags registered."""
        flags = populating_loader.registered_flags(_Cfg, argv=["--n.class", f"{M}._Computed"])
        if flags is None:
            pytest.skip("this front-end registers no flags")
        assert {"n.class", "n.first"} <= flags


class _Scorer(Protocol):
    def __call__(self, x: int, *, scale: float = 1.0) -> float: ...


def _linear(x: int, *, scale: float = 1.0) -> float:
    return x * scale


def _unary(x: int) -> float:
    return float(x)


@dataclass
class _Weighted:
    w: float = 1.0

    def __call__(self, x: int, *, scale: float = 1.0) -> float:
        return self.w * x * scale


class _CallAsData(Protocol):
    """A Protocol declaring ``__call__`` as data: no callback Protocol, a struct-like one."""

    __call__: int


@dataclass
class _Scored:
    f: _Scorer | None = None


@dataclass
class _HoldsCallAsData:
    d: _CallAsData | None = None


class TestCallbackProtocol:
    """A Protocol whose only member is __call__ reads as a Callable (FEAT-2)."""

    def test_a_function_path(self, loader: ConfargLoader) -> None:
        """A dotted path names the function, on argv as in a file."""
        assert loader.load(_Scored, argv=["--f", f"{M}._linear"], env={}).f is _linear

    def test_a_function_that_cannot_be_called_so_is_refused(self) -> None:
        """The call-shape check reads __call__'s signature, without self."""
        with pytest.raises(
            TypeCoercionError,
            match="_unary cannot be called as _Scorer calls it: keyword 'scale' is passed",
        ):
            confarg.build(_Scored, {"f": f"{M}._unary"})

    def test_a_bind_spec(self) -> None:
        """bind: builds a partial, its arguments typed by the target."""
        f = confarg.build(_Scored, {"f": {"bind": f"{M}._linear", "args": {"scale": 3}}}).f
        assert isinstance(f, functools.partial)
        assert f(2) == 6.0

    def test_a_class_instance(self) -> None:
        """class: builds an instance, which defines a conforming __call__."""
        assert confarg.build(_Scored, {"f": {"class": f"{M}._Weighted", "w": 3}}).f == _Weighted(w=3.0)

    def test_a_bare_class_path_is_a_factory_refused_by_its_return(self) -> None:
        """A class path is a factory, refused when __call__'s declared return says its instances are no float."""
        with pytest.raises(TypeCoercionError, match="would be used as a factory, but its instances are not float"):
            confarg.build(_Scored, {"f": f"{M}._Weighted"})

    def test_the_dump_of_a_function_reads_back(self) -> None:
        """A function dumps as its path, with no warning."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            dumped = confarg.dump(_Scored(f=_linear))
        assert dumped == {"f": f"{M}._linear"}
        assert confarg.build(_Scored, dumped).f is _linear

    def test_a_call_declared_as_data_stays_a_struct(self) -> None:
        """A ``__call__`` declared as data reads struct-like: a class key builds, a function path is refused cleanly."""
        assert confarg.build(_HoldsCallAsData, {"d": {"class": f"{M}._Weighted", "w": 2}}).d == _Weighted(w=2.0)
        with pytest.raises(TypeCoercionError, match="which is no _CallAsData"):
            confarg.build(_HoldsCallAsData, {"d": f"{M}._linear"})

    def test_a_protocol_with_another_member_stays_a_struct(self) -> None:
        """__call__ beside a data member is struct-like: a function has no label."""

        class Labeled(Protocol):
            label: str

            def __call__(self) -> int: ...

        assert not confarg._types._is_callable(Labeled)
