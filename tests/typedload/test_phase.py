# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Construction runs in two passes: every error is found before any constructor runs (FEAT-5).

Dev Notes:
    docs-dev/architecture/design-decisions/no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found
"""

from __future__ import annotations

import abc
import copy
import inspect
import pickle
import uuid  # noqa: TC003  # confarg resolves the annotations at runtime
from collections.abc import Callable  # noqa: TC003  # confarg resolves the annotations at runtime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import pytest

import confarg
from confarg._import import dotted_name
from confarg.exceptions import ConfargError, ConfargErrorGroup, MissingFieldError, TypeCoercionError
from confarg.typedload import construct
from confarg.typedload._phase import UnbuiltCallable, argument_signature_unknown, method_of, unbuilt

#: The classes whose constructor ran, in order.
CALLS: list[str] = []


@pytest.fixture(autouse=True)
def _forget_calls() -> None:
    CALLS.clear()


@dataclass
class _Db:
    host: str
    port: int

    def __post_init__(self) -> None:
        CALLS.append("Db")


@dataclass
class _Train:
    epochs: int
    lr: float = 0.1

    def __post_init__(self) -> None:
        CALLS.append("Train")


@dataclass
class _App:
    db: _Db
    train: _Train
    tags: list[int] = field(default_factory=list)
    limits: dict[str, int] = field(default_factory=dict)


class _Point(NamedTuple):
    x: int
    y: int


@dataclass
class _WithPoint:
    p: _Point
    pair: tuple[int, int] = (0, 0)


class TestEveryErrorAtOnce:
    """A configuration's errors are raised together, before any constructor runs."""

    def test_a_valid_struct_is_not_built_while_another_is_refused(self) -> None:
        """``db`` is valid and ``train.epochs`` is not: Db's constructor does not run."""
        with pytest.raises(TypeCoercionError):
            confarg.build(_App, {"db": {"host": "h", "port": 1}, "train": {"epochs": "y"}})
        assert CALLS == []

    def test_one_error_raises_as_itself(self) -> None:
        """A single error is no group: it is raised as it always was."""
        with pytest.raises(TypeCoercionError, match=r"'db\.port'"):
            confarg.build(_App, {"db": {"host": "h", "port": "x"}, "train": {"epochs": 1}})
        assert CALLS == []

    def test_errors_of_two_structs_are_grouped(self) -> None:
        """``db.port`` and ``train.epochs`` are both refused, in walk order, and nothing is built."""
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_App, {"db": {"host": "h", "port": "x"}, "train": {"epochs": "y"}})
        assert [type(e) for e in caught.value.exceptions] == [TypeCoercionError, TypeCoercionError]
        assert "'db.port'" in str(caught.value.exceptions[0])
        assert "'train.epochs'" in str(caught.value.exceptions[1])
        assert CALLS == []

    def test_the_group_is_a_confarg_error_and_an_exception_group(self) -> None:
        """``except ConfargError`` catches it, and ``except*`` splits it by type."""
        data = {"db": {"host": "h"}, "train": {"epochs": "y"}}
        with pytest.raises(ConfargError):
            confarg.build(_App, data)
        parts: list[Any] = []
        try:
            confarg.build(_App, data)
        except* MissingFieldError as group:
            parts.append(group)
        except* TypeCoercionError:
            pass
        assert [e.args[0] for e in parts[0].exceptions] == [("db", "port")]
        assert str(parts[0]).startswith("1 error building _App:")

    def test_the_group_lists_each_error(self) -> None:
        """``str()`` of the group says how many errors, then each one on its own line."""
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_App, {"db": {"host": "h"}, "train": {"epochs": "y"}})
        lines = str(caught.value).splitlines()
        assert lines[0] == "2 errors building _App:"
        assert lines[1].startswith("  Missing required field 'db.port'")
        assert lines[2].startswith("  Cannot coerce")
        assert "'train.epochs'" in lines[2]

    def test_items_of_a_list_and_values_of_a_dict_are_each_refused(self) -> None:
        """Every item of a list and every key and value of a dict is read, past those refused before it."""
        data = {
            "db": {"host": "h", "port": 1},
            "train": {"epochs": 1},
            "tags": [1, "a", "b"],
            "limits": {"cpu": "c", "mem": 2, "io": "d"},
        }
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_App, data)
        wheres = [str(e) for e in caught.value.exceptions]
        assert len(wheres) == 4
        for where, path in zip(wheres, ["'tags[1]'", "'tags[2]'", "'limits.cpu'", "'limits.io'"], strict=True):
            assert path in where

    def test_positions_of_a_namedtuple_and_a_tuple_are_each_refused(self) -> None:
        """A namedtuple's fields and a fixed tuple's positions are read past one refused."""
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_WithPoint, {"p": {"x": "a"}, "pair": ["b", "c"]})
        assert [type(e) for e in caught.value.exceptions] == [
            TypeCoercionError,
            MissingFieldError,
            TypeCoercionError,
            TypeCoercionError,
        ]

    def test_a_cli_load_names_each_missing_flag(self) -> None:
        """Every missing field's remedy names its own flag."""
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.load(_App, argv=["--db.host", "h"], env={})
        assert "(--db.port)" in str(caught.value.exceptions[0])
        assert "(--train)" in str(caught.value.exceptions[1])


@dataclass
class _Small:
    n: int

    def __post_init__(self) -> None:
        if self.n > 10:
            msg = f"{self.n} is too big for Small"
            raise TypeError(msg)


@dataclass
class _Big:
    n: int


@dataclass
class _Batches:
    sizes: list[_Small] | list[_Big]


class TestAConstructorNeverPicksAVariant:
    """Which variant of a union reads a value is decided before any constructor runs."""

    def test_the_first_variant_that_reads_the_value_is_built(self) -> None:
        """``list[Small]`` reads ``[{n: 3}, {n: 30}]``: Small's refusal of 30 is the error, Big is not tried."""
        with pytest.raises(TypeCoercionError, match="too big for Small") as caught:
            confarg.build(_Batches, {"sizes": [{"n": 3}, {"n": 30}]})
        assert isinstance(caught.value.__cause__, TypeError)


class _Base(abc.ABC):
    def __init__(self, n: int = 1) -> None:
        self.n = n

    @abc.abstractmethod
    def run(self) -> None: ...


class _Refuses:
    def __init__(self, n: int = 1) -> None:
        msg = "nope"
        raise TypeError(msg)


@dataclass
class _Checked:
    b: int

    def __post_init__(self) -> None:
        if self.b < 0:
            msg = "b must be >= 0"
            raise ValueError(msg)


@dataclass
class _Holder:
    b: _Base | None = None
    r: _Refuses | None = None
    u: int | uuid.UUID = 0
    c: _Checked | int = 0


class TestAConstructorsOwnException:
    """What a constructor raises names the class and the path (BUG-269)."""

    def test_an_abstract_class_is_a_type_coercion_error(self) -> None:
        """Python's refusal to build an abstract class names ``b`` and the class, chained to the TypeError."""
        with pytest.raises(TypeCoercionError, match=r"_Base at 'b'") as caught:
            confarg.from_dict(_Holder, {"b": {"n": 2}})
        assert isinstance(caught.value.__cause__, TypeError)
        assert "abstract" in str(caught.value)

    def test_a_type_error_of_init_is_a_type_coercion_error(self) -> None:
        """An ``__init__`` raising TypeError is refused at ``r``, its message kept."""
        with pytest.raises(TypeCoercionError, match=r"_Refuses at 'r'.*nope"):
            confarg.from_dict(_Holder, {"r": {"n": 2}})

    def test_a_leaf_built_from_its_fields_names_its_path(self) -> None:
        """``--u.class uuid.UUID --u.int 5`` is refused at ``u``, naming UUID."""
        with pytest.raises(TypeCoercionError, match=r"UUID at 'u'"):
            confarg.load(_Holder, argv=["--u.class", "uuid.UUID", "--u.int", "5"], env={})

    def test_a_value_error_keeps_its_type_with_a_note(self) -> None:
        """A ``__post_init__`` validation is the user's: its ValueError is raised as it is, a note naming the path."""
        with pytest.raises(ValueError, match="b must be >= 0") as caught:
            confarg.build(_Holder, {"c": {"b": -1}})
        assert not isinstance(caught.value, ConfargError)
        assert caught.value.__notes__ == ["while building _Checked at 'c'"]


def _fails_with(kind: str) -> int:
    if kind == "type":
        msg = "bad type"
        raise TypeError(msg)
    msg = "bad value"
    raise ValueError(msg)


@dataclass
class _Computed:
    n: int = 0


class TestACallsOwnException:
    """A ``call:`` target's exception follows the constructor's rule."""

    def test_a_type_error_is_a_type_coercion_error(self) -> None:
        """TypeError is read as a refusal naming the call's path, chained."""
        spec = {"call": dotted_name(_fails_with), "args": {"kind": "type"}}
        with pytest.raises(TypeCoercionError, match=r"at 'n'.*bad type") as caught:
            confarg.build(_Computed, {"n": spec})
        assert isinstance(caught.value.__cause__, TypeError)

    def test_a_value_error_keeps_its_type_with_a_note(self) -> None:
        """Any other exception is raised as it is, a note naming the call and its path."""
        spec = {"call": dotted_name(_fails_with), "args": {"kind": "value"}}
        with pytest.raises(ValueError, match="bad value") as caught:
            confarg.build(_Computed, {"n": spec})
        assert caught.value.__notes__ == [f"while calling {dotted_name(_fails_with)!r} at 'n'"]


class _Scaler:
    def __init__(self, k: int) -> None:
        CALLS.append("Scaler")
        self.k = k

    def __call__(self, x: int) -> int:
        return self.k * x


@dataclass
class _WithFn:
    fn: Callable[..., int]
    db: _Db | None = None


class TestAComputedTarget:
    """The arguments of a target built by an opener are checked before it is built."""

    def test_an_argument_of_a_class_instance_is_checked_by_its_call(self) -> None:
        """``bind: {class: Scaler}`` refuses an argument ``__call__`` does not take, and builds no Scaler."""
        spec = {"bind": {"class": dotted_name(_Scaler), "k": 2}, "args": {"y": 1}}
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_WithFn, {"fn": spec, "db": {"host": "h"}})
        assert "Unknown bind parameter(s) ['y'] for _Scaler" in str(caught.value.exceptions[0])
        assert CALLS == []

    def test_the_arguments_of_a_calls_value_are_checked_once_it_is_made(self) -> None:
        """A ``call:``'s value is unknown until the call is made: its arguments are read in the real pass."""
        spec = {"bind": {"call": dotted_name(_make_scaler)}, "args": {"x": 3}}
        assert confarg.build(_WithFn, {"fn": spec}).fn() == 6


def _make_scaler() -> _Scaler:
    return _Scaler(2)


class _Owner:
    def __init__(self, k: int = 2) -> None:
        CALLS.append("Owner")
        self.k = k

    def __call__(self, x: int) -> int:
        return self.k * x

    def scale(self, x: int) -> int:
        return self.k * x


class TestAMethodOfAnUnbuiltOwner:
    """A method an opener reads off an owner is the class's method, its arguments checked before the owner is built."""

    def test_classfn_naming_call_builds(self) -> None:
        """``classfn: Owner.__call__`` is the method the class defines, not the dry pass's stand-in's."""
        spec = {"bind": {"classfn": f"{dotted_name(_Owner)}.__call__", "k": 3}, "args": {"x": 2}}
        assert confarg.build(_WithFn, {"fn": spec}).fn() == 6
        assert CALLS == ["Owner"]

    def test_classfn_naming_call_checks_its_arguments(self) -> None:
        """An argument ``__call__`` does not take is refused beside another error, and no Owner is built."""
        spec = {"bind": {"classfn": f"{dotted_name(_Owner)}.__call__", "k": 3}, "args": {"y": 2}}
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_WithFn, {"fn": spec, "db": {"host": "h"}})
        assert "Unknown bind parameter(s) ['y']" in str(caught.value.exceptions[0])
        assert CALLS == []

    def test_bind_naming_an_instance_method_builds_its_owner_once(self) -> None:
        """``bind: Owner.scale`` builds its owner with no argument, once over both passes."""
        spec = {"bind": f"{dotted_name(_Owner)}.scale", "args": {"x": 2}}
        assert confarg.build(_WithFn, {"fn": spec}).fn() == 4
        assert CALLS == ["Owner"]

    def test_bind_naming_an_instance_method_builds_no_owner_before_an_error(self) -> None:
        """The owner is not built while another field is refused."""
        spec = {"bind": f"{dotted_name(_Owner)}.scale", "args": {"x": 2}}
        with pytest.raises(MissingFieldError):
            confarg.build(_WithFn, {"fn": spec, "db": {"host": "h"}})
        assert CALLS == []


class _Tags(list[int]):
    def __init__(self, items: Any = ()) -> None:
        CALLS.append("Tags")
        super().__init__(items)


@dataclass
class _Tagged:
    tags: _Tags


class TestABuiltinsSubclass:
    """A builtin's subclass holding plain values validates them as a coercer does: once, in the dry pass."""

    def test_it_is_called_once(self) -> None:
        """``Tags(list[int])`` is called once over both passes."""
        assert confarg.build(_Tagged, {"tags": [1, 2]}).tags == [1, 2]
        assert CALLS == ["Tags"]


class _StaticCall:
    @staticmethod
    def __call__(x: int) -> int:
        return x


class _ClassCall:
    @classmethod
    def __call__(cls, x: int, y: int = 0) -> int:
        return x + y


class TestAStandIn:
    """A stand-in's signature is its class's ``__call__``, however the class holds it."""

    @pytest.mark.parametrize(("cls", "params"), [(_StaticCall, ["x"]), (_ClassCall, ["x", "y"]), (_Owner, ["x"])])
    def test_its_signature_is_its_classs_call(self, cls: type, params: list[str]) -> None:
        """A static, a class and an instance method each give the parameters a caller passes."""
        stand_in = unbuilt(cls)
        assert isinstance(stand_in, UnbuiltCallable)
        assert list(inspect.signature(stand_in).parameters) == params

    def test_a_method_the_class_does_not_hold_as_a_function_is_unknown(self) -> None:
        """A method :mod:`inspect` cannot read off the class is a stand-in whose arguments wait for the real pass."""
        assert argument_signature_unknown(method_of(unbuilt(_Db), "missing"))


class TestTheGroup:
    """What a group keeps through pickling and what a lone error keeps of its traceback."""

    def test_a_group_pickles_and_copies(self) -> None:
        """A pickled or copied group has the message it had: its count is not taken twice."""
        with pytest.raises(ConfargErrorGroup) as caught:
            confarg.build(_App, {"db": {"host": "h"}, "train": {"epochs": "y"}})
        for back in (pickle.loads(pickle.dumps(caught.value)), copy.copy(caught.value)):  # our own bytes
            assert str(back) == str(caught.value)

    def test_a_lone_error_keeps_where_it_was_raised(self) -> None:
        """A single error's traceback reaches the coercion that raised it."""
        with pytest.raises(TypeCoercionError) as caught:
            confarg.build(_App, {"db": {"host": "h", "port": "x"}, "train": {"epochs": 1}})
        assert any(Path(entry.path).name == "_coerce.py" for entry in caught.traceback)


class TestConstructInTwoPasses:
    """``confarg.typedload.construct`` builds as ``build()`` does."""

    def test_it_groups_every_error(self) -> None:
        """Both refused fields are raised together, and nothing is built."""
        with pytest.raises(ConfargErrorGroup):
            construct(_App, {"db": {"host": "h", "port": "x"}, "train": {"epochs": "y"}})
        assert CALLS == []

    def test_a_constructors_type_error_names_its_path(self) -> None:
        """A constructor's TypeError is a refusal naming the class and the field."""
        with pytest.raises(TypeCoercionError, match=r"_Refuses at 'r'.*nope"):
            construct(_Holder, {"r": {"n": 2}})


@dataclass
class _Nested:
    inner: Any = None

    def __post_init__(self) -> None:
        self.inner = confarg.build(_Train, {"epochs": 3})


class TestUserCode:
    """A constructor's code runs outside both passes."""

    def test_a_build_inside_a_constructor_runs_its_own_passes(self) -> None:
        """A ``build()`` a ``__post_init__`` makes builds, rather than holding the dry pass's stand-in."""
        assert confarg.build(_Nested, {}).inner == _Train(epochs=3)


@dataclass
class _Counted:
    v: float

    def __post_init__(self) -> None:
        CALLS.append("Counted")


class TestEachCoercionRunsOnce:
    """A leaf read in the dry pass is not read again: its coercer runs once, and warns once."""

    def test_a_float_overflow_warns_once(self) -> None:
        """``1e999`` warns once for both passes."""
        with pytest.warns(confarg.exceptions.FloatOverflowWarning) as caught:
            assert confarg.build(_Counted, {"v": 10**400}).v == float("inf")
        assert len(caught) == 1
        assert CALLS == ["Counted"]
