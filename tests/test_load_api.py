# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Tests for the load() function signature: arg defaults, non-dataclass targets, return types."""

from __future__ import annotations

import dataclasses
import enum
import inspect
import sys
import threading
import warnings
from collections.abc import Callable  # noqa: TC003  # a dataclass annotation confarg resolves at runtime
from pathlib import Path
from typing import Any, ClassVar, NamedTuple, cast

import pytest

import confarg
import confarg.cli.argparse as confargargparse
import confarg.cli.click as confargclick
import confarg.cli.cyclopts as confargcyclopts
import confarg.cli.typer as confargtyper
from confarg import _defaults
from confarg._merge import DICT_DELETE, ListOp, MergeDict, _deep_merge
from confarg.exceptions import (
    AmbiguousUnionError,
    ConfargError,
    ConfargErrorGroup,
    ConfargWarning,
    MissingReferenceError,
    TypeCoercionError,
)
from tests.conftest import (
    AppConfig,
    CacheConfig,
    DbConfig,
    Empty,
    Flat,
    WithDefaults,
    make_target,
)

# ---------------------------------------------------------------------------
# Return type
# ---------------------------------------------------------------------------


class TestReturnType:
    """load() returns an instance of the target type."""

    def test_returns_correct_type(self) -> None:
        """load() returns an instance of the target dataclass."""
        result = confarg.load(WithDefaults, argv=[], env={})
        assert isinstance(result, WithDefaults)

    def test_returns_nested_types(self) -> None:
        """Nested dataclasses are correctly instantiated."""
        result = confarg.load(
            AppConfig,
            argv=["--db.host", "h", "--db.port", "1", "--db.name", "n"],
            env={},
        )
        assert isinstance(result, AppConfig)
        assert isinstance(result.db, DbConfig)
        assert isinstance(result.cache, CacheConfig)


# ---------------------------------------------------------------------------
# args parameter
# ---------------------------------------------------------------------------


class TestArgsParameter:
    """Behaviour of the args parameter."""

    def test_args_none_uses_sys_argv(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """argv=None reads from sys.argv[1:]."""
        monkeypatch.setattr(
            "sys.argv",
            ["prog", "--name", "argv_val", "--count", "1", "--rate", "0", "--verbose", "true"],
        )
        result = confarg.load(Flat, env={})
        assert result.name == "argv_val"

    def test_args_empty_list_no_cli(self) -> None:
        """argv=[] means no CLI parsing happens."""
        result = confarg.load(WithDefaults, argv=[], env={})
        assert result.name == "default"

    def test_args_explicit_list(self) -> None:
        """Explicit args list is used for parsing."""
        result = confarg.load(WithDefaults, argv=["--name", "explicit"], env={})
        assert result.name == "explicit"


# ---------------------------------------------------------------------------
# env parameter
# ---------------------------------------------------------------------------


class TestEnvParameter:
    """Behaviour of the env parameter."""

    def test_env_none_uses_os_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """env=None reads from os.environ when an explicit env_prefix is set."""
        monkeypatch.setenv("MYAPP_NAME", "env_val")
        result = confarg.load(WithDefaults, argv=[], env_prefix="MYAPP_")
        assert result.name == "env_val"

    def test_env_none_disabled_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """env=None with default env_prefix=None means os.environ is not read."""
        monkeypatch.setenv("MYAPP_NAME", "should_be_ignored")
        result = confarg.load(WithDefaults, argv=[])
        assert result.name == "default"

    def test_env_empty_dict_no_env(self) -> None:
        """env={} means no env vars are read."""
        result = confarg.load(WithDefaults, argv=[], env={})
        assert result.name == "default"

    def test_env_explicit_dict(self) -> None:
        """Explicit env dict is used for parsing."""
        result = confarg.load(WithDefaults, argv=[], env={"MYAPP_NAME": "from_dict"}, env_prefix="MYAPP_")
        assert result.name == "from_dict"


# ---------------------------------------------------------------------------
# Non-dataclass targets
# ---------------------------------------------------------------------------


class TestNonDataclassTargets:
    """Using non-dataclass types as targets (with cli_prefix)."""

    def test_int_target(self) -> None:
        """Load a plain int via CLI with prefix."""
        result = confarg.load(int, argv=["--confarg", "42"], env={}, cli_prefix="confarg")
        assert result == 42

    def test_str_target(self) -> None:
        """Load a plain str via CLI with prefix."""
        result = confarg.load(str, argv=["--confarg", "hello"], env={}, cli_prefix="confarg")
        assert result == "hello"

    def test_bool_target(self) -> None:
        """Load a plain bool via CLI with prefix."""
        result = confarg.load(bool, argv=["--confarg", "true"], env={}, cli_prefix="confarg")
        assert result is True

    def test_float_target(self) -> None:
        """Load a plain float via env."""
        result = confarg.load(float, argv=[], env={"MYAPP_": "3.14"}, env_prefix="MYAPP_", cli_prefix="confarg")
        assert result == pytest.approx(3.14)


# ---------------------------------------------------------------------------
# Empty dataclass
# ---------------------------------------------------------------------------


class TestEmptyDataclass:
    """Edge case: dataclass with no fields."""

    def test_empty_dataclass(self) -> None:
        """Loading an empty dataclass succeeds."""
        result = confarg.load(Empty, argv=[], env={})
        assert isinstance(result, Empty)


# ---------------------------------------------------------------------------
# Keyword-only signature enforcement
# ---------------------------------------------------------------------------


class TestSignatureEnforcement:
    """load() keyword arguments are keyword-only (except target)."""

    def test_target_is_positional(self) -> None:
        """Target type can be passed positionally."""
        result = confarg.load(WithDefaults, argv=[], env={})
        assert isinstance(result, WithDefaults)

    def test_keyword_args_only(self) -> None:
        """Parameters after target are keyword-only (cannot be positional)."""
        # This test verifies the signature; it should raise TypeError
        # if someone tries to pass args positionally after target.
        with pytest.raises(TypeError):
            confarg.load(WithDefaults, [])  # ty: ignore[no-matching-overload]  # passing a positional list to verify keyword-only enforcement


# ---------------------------------------------------------------------------
# The one option set (REF-40)
# ---------------------------------------------------------------------------


#: Every public function that takes the merge options, vanilla and adapters alike.
_ENTRY_POINTS: list[Any] = [
    confarg.merge,
    confarg.load,
    confargargparse.merge_namespace,
    confargargparse.from_namespace,
    confargclick.merge_context,
    confargclick.from_context,
    confargtyper.merge_context,
    confargtyper.from_context,
    confargcyclopts.merge_app,
    confargcyclopts.from_app,
]


class TestMergeOptions:
    """Every front-end takes the one ``MergeOptions`` set, and refuses a key outside it."""

    @pytest.mark.parametrize("fn", _ENTRY_POINTS, ids=lambda fn: f"{fn.__module__}.{fn.__name__}")
    def test_takes_merge_options_as_its_only_keywords(self, fn: Any) -> None:
        """No entry point spells an option of its own beside ``**opts``."""
        params = inspect.signature(fn).parameters.values()
        keywords = [p for p in params if p.kind is not inspect.Parameter.POSITIONAL_OR_KEYWORD]
        assert [(p.name, p.kind) for p in keywords] == [("opts", inspect.Parameter.VAR_KEYWORD)]

    @pytest.mark.parametrize("fn", _ENTRY_POINTS, ids=lambda fn: f"{fn.__module__}.{fn.__name__}")
    def test_unknown_keyword_is_refused(self, fn: Any) -> None:
        """A misspelled option raises the TypeError Python raises for an unexpected keyword."""
        # The framework object is never reached: the options are checked first.
        args = (WithDefaults,) if fn in (confarg.merge, confarg.load) else (WithDefaults, object())
        with pytest.raises(TypeError, match=rf"^{fn.__name__}\(\) got an unexpected keyword argument 'env_prefx'$"):
            fn(*args, argv=[], env_prefx="APP_")

    def test_resolved_options_declare_the_same_keys(self) -> None:
        """The private resolved form names exactly the keys the public TypedDict declares."""
        fields = {f.name for f in dataclasses.fields(_defaults._Options)}
        assert fields == confarg.MergeOptions.__optional_keys__
        assert not confarg.MergeOptions.__required_keys__


#: A keyword no entry point takes: the class key's spelling is fixed.
_UNION_TAG: dict[str, Any] = {"union_tag": "kind"}

_UNION_TAG_TAKERS: list[Any] = [
    pytest.param(lambda: confarg.merge(WithDefaults, argv=[], env={}, **_UNION_TAG), id="merge"),
    pytest.param(lambda: confarg.load(WithDefaults, argv=[], env={}, **_UNION_TAG), id="load"),
    pytest.param(lambda: confarg.build(WithDefaults, {}, **_UNION_TAG), id="build"),
    pytest.param(lambda: confarg.from_dict(WithDefaults, {}, **_UNION_TAG), id="from_dict"),
    pytest.param(lambda: confarg.resolve(WithDefaults, {}, **_UNION_TAG), id="resolve"),
    pytest.param(lambda: confarg.dump(WithDefaults(), **_UNION_TAG), id="dump"),
    pytest.param(lambda: confargargparse.make_parser(WithDefaults, argv=[], **_UNION_TAG), id="make_parser"),
]


class TestTheClassKeyIsNoOption:
    """The class key is always ``class``: no entry point takes a ``union_tag`` (REF-121)."""

    @pytest.mark.parametrize("call", _UNION_TAG_TAKERS)
    def test_union_tag_is_an_unexpected_keyword(self, call: Any) -> None:
        """Each entry point refuses it as the unknown keyword it is."""
        with pytest.raises(TypeError, match=r"unexpected keyword argument 'union_tag'"):
            call()


# ---------------------------------------------------------------------------
# A field default is the base layer (FEAT-37)
# ---------------------------------------------------------------------------


class _DefaultPair(NamedTuple):
    x: int
    y: int


_SHARED_PATH = Path("/srv")
_DEFAULT_PAIR = _DefaultPair(1, 2)


@dataclasses.dataclass
class _Defaults:
    """Defaults an expression reads, a patch applies over, or construction alone applies."""

    n: int = 42
    m: int = 0
    v: tuple[int, ...] = (0, 1)
    pt: _DefaultPair = _DEFAULT_PAIR
    d: tuple[dict[str, int], int] = ({"a": 1}, 0)
    literal: str = "$${a} and ${b}"
    sloppy_float: float = 1
    sloppy_int: int = None  # ty: ignore[invalid-assignment]  # a sloppy default the class declares
    shared: Path = _SHARED_PATH


class TestAFieldDefaultIsTheBaseLayer:
    """``build()``, ``resolve()`` and ``from_dict()`` lay the target's defaults below the data."""

    def test_resolve_reads_a_default_and_leaves_it_out(self) -> None:
        """``${n}`` reads 42; the untouched default is construction's to apply."""
        assert confarg.resolve(_Defaults, {"m": "${n}"}) == {"m": 42}

    def test_resolve_applies_a_pending_patch_over_a_default(self) -> None:
        """The pending append lands on the default, as over a lower file's list."""
        assert confarg.resolve(_Defaults, {"v": {ListOp.APPEND: [3]}}) == {"v": [0, 1, 3]}

    @pytest.mark.parametrize(
        "raw",
        [
            {"v": {ListOp.APPEND: [3]}},
            {"pt": {"y": 5}},
            {"d": {"0": {"b": 2}}},
            {"m": "${n}"},
        ],
        ids=["append", "namedtuple-name", "refinement", "expression"],
    )
    def test_the_three_steps_build_what_build_builds(self, raw: dict[Any, Any]) -> None:
        """``from_dict(resolve())`` lays the defaults again without changing what resolve applied."""
        assert confarg.from_dict(_Defaults, confarg.resolve(_Defaults, raw)) == confarg.build(_Defaults, raw)

    def test_from_dict_patches_a_default_it_does_not_resolve(self) -> None:
        """No resolution follows, so nothing is escaped and a pending op still applies."""
        assert confarg.from_dict(_Defaults, {"v": {ListOp.APPEND: [3]}}).v == (0, 1, 3)

    def test_a_default_spelled_like_an_expression_comes_out_as_written(self) -> None:
        """The escape and the expression in the default both survive byte for byte.

        ``resolve()`` hands the text back spelled for resolution (BUG-326), the default's own
        spelling, which every reader of its dict gives back as the default's text.
        """
        assert confarg.resolve(_Defaults, {"m": "${literal}"})["m"] == "$$${a} and $${b}"
        assert confarg.build(_Defaults, {}).literal == "$${a} and ${b}"

    def test_a_default_construction_would_refuse_still_builds(self) -> None:
        """An untouched default is never built through ``construct()``: the class's object is kept."""
        built = confarg.build(_Defaults, {})
        assert built.sloppy_float == 1
        assert built.sloppy_int is None
        assert built.shared is _SHARED_PATH

    def test_from_dict_unwraps_a_non_struct_root(self) -> None:
        """``from_dict(list[int], resolve(...))`` builds what ``build()`` does (5c)."""
        raw = confarg.merge(list[int], argv=["--json", "[1, 2]"], env={})
        assert confarg.from_dict(list[int], confarg.resolve(list[int], raw)) == confarg.build(list[int], raw) == [1, 2]


def _bug326_echo(text: str) -> str:
    return text


@dataclasses.dataclass
class _Bug326Inner:
    a: str = ""


@dataclasses.dataclass
class _Bug326:
    """Every position a string value takes, beside an ``x`` an unescaped ``${x}`` would read."""

    x: int = 7
    f: str = ""
    g: str = ""
    tags: list[str] = dataclasses.field(default_factory=list)
    anything: Any = None
    inner: _Bug326Inner = dataclasses.field(default_factory=_Bug326Inner)
    keyed: dict[str, int] = dataclasses.field(default_factory=dict)
    either: int | str = ""
    d: str = "${x}"
    defaults: tuple[str, ...] = ("${x}",)


_BUG326_YAML = """\
locals:
  base: lit $${x}
f: at $${x}
g: ${f}
tags: ['$${x}', plain, '$$${x}']
anything: {k: ['$${x}'], run: {call: tests.test_load_api._bug326_echo, args: {text: '$${x} and ${x}'}}}
inner: {a: '${locals.base}'}
keyed: {'$${x}': 1}
"""


class TestAResolvedDictIsSpelledForResolution:
    """``resolve()`` returns a configuration, which ``from_dict()``, ``build()`` and a reload read back alike (BUG-326).

    Every string value of the resolved dict is escaped, and ``from_dict()`` reads an escape as
    its text, so the replay dump ``dump_file(resolve(...))`` loads back as the run.
    """

    @pytest.fixture
    def merged(self, tmp_path: Path) -> MergeDict:
        """The merge of a file spelling text that looks like an expression at every position."""
        path = tmp_path / "in.yaml"
        path.write_text(_BUG326_YAML, encoding="utf-8")
        return confarg.merge(_Bug326, argv=[], env={}, files=[path])

    def test_resolve_writes_every_text_escaped(self, merged: MergeDict) -> None:
        """Each string value is spelled so that resolution gives it back; a key is left as written."""
        resolved = confarg.resolve(_Bug326, merged)
        assert resolved["f"] == "at $${x}"
        assert resolved["g"] == "at $${x}"
        assert resolved["tags"] == ["$${x}", "plain", "$$${x}"]
        assert resolved["anything"]["k"] == ["$${x}"]
        assert resolved["anything"]["run"]["args"] == {"text": "$${x} and 7"}
        assert resolved["locals"] == {"base": "lit $${x}"}
        assert resolved["inner"] == {"a": "lit $${x}"}
        assert resolved["keyed"] == {"$${x}": 1}

    def test_every_reader_builds_what_build_builds(self, merged: MergeDict) -> None:
        """``from_dict()`` and ``build()`` read the resolved dict as ``build()`` read the merge."""
        built = confarg.build(_Bug326, merged)
        assert built.f == built.g == "at ${x}"
        assert built.tags == ["${x}", "plain", "$${x}"]
        assert built.anything == {"k": ["${x}"], "run": "${x} and 7"}
        assert built.inner.a == "lit ${x}"
        resolved = confarg.resolve(_Bug326, merged)
        assert confarg.from_dict(_Bug326, resolved) == built
        assert confarg.build(_Bug326, resolved) == built

    def test_the_replay_dump_loads_back_as_the_run(self, merged: MergeDict, tmp_path: Path) -> None:
        """``dump_file(resolve(...))`` reloads as the configuration it was resolved from."""
        path = tmp_path / "replay.yaml"
        confarg.dump_file(confarg.resolve(_Bug326, merged), path)
        assert confarg.load(_Bug326, argv=[], env={}, files=[path]) == confarg.build(_Bug326, merged)

    def test_resolve_gives_its_own_result_back(self, merged: MergeDict) -> None:
        """Resolving a resolved dict changes nothing: every value of it is text resolution gives back."""
        resolved = confarg.resolve(_Bug326, merged)
        assert confarg.resolve(_Bug326, resolved) == resolved

    def test_an_argv_token_keeps_its_reading(self) -> None:
        """Text with nothing to escape stays the token argv wrote, which a union reads by its type."""
        merged = confarg.merge(_Bug326, argv=["--either", "5"], env={})
        resolved = confarg.resolve(_Bug326, merged)
        assert confarg.from_dict(_Bug326, resolved).either == confarg.build(_Bug326, merged).either == 5

    def test_resolve_shares_what_it_does_not_rewrite(self) -> None:
        """A part holding no text to escape is still the caller's own."""
        inner = {"a": "plain"}
        data = {"inner": inner, "f": "${x}"}
        assert confarg.resolve(_Bug326, data)["inner"] is inner


class _NumPort(int):
    """A subclass the merged dict holds as its builtin."""


class _NumColour(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class _NumInner:
    rate: float = 0.5


@dataclasses.dataclass
class _NumSub(_NumInner):
    extra: float = 0.0


def _num_callee(x: float | str) -> str:
    return repr(x)


@dataclasses.dataclass
class _Numbers:
    i: int = 0
    f: float = 0.0
    opt: float | None = None
    u: int | float = 0
    us: int | str = 0
    fs: float | str = 0.0
    ub: bool | str = False
    enum_or_int: _NumColour | int = 0
    port: _NumPort | None = None
    xs: list[float] = dataclasses.field(default_factory=list)
    us_list: list[int | str] = dataclasses.field(default_factory=list)
    d: dict[str, float] = dataclasses.field(default_factory=dict)
    t: tuple[int, float] = (0, 0.0)
    inner: _NumInner | None = None
    colour: _NumColour = _NumColour.RED
    path: Path = Path()
    anything: Any = None


@dataclasses.dataclass
class _NumCallUnion:
    run: Any = None


class TestAResolvedNumberHasItsFieldsType:
    """``resolve()`` gives each number the type its field builds, whichever source wrote it.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type
    """

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            ({"f": 1}, {"f": 1.0}),
            ({"opt": 1}, {"opt": 1.0}),
            ({"f": "${i}", "i": 16}, {"f": 16.0, "i": 16}),
            ({"xs": [1, 2.5]}, {"xs": [1.0, 2.5]}),
            ({"d": {"a": 1}}, {"d": {"a": 1.0}}),
            ({"t": [1, 2]}, {"t": [1, 2.0]}),
            ({"inner": {"rate": 1}}, {"inner": {"rate": 1.0}}),
            (
                {"inner": {"class": "tests.test_load_api._NumSub", "extra": 1}},
                {"inner": {"class": "tests.test_load_api._NumSub", "extra": 1.0}},
            ),
            ({"fs": 1}, {"fs": 1.0}),
            ({"f": True}, {"f": True}),
            ({"i": 1.0}, {"i": 1.0}),
            ({"f": "1e12"}, {"f": "1e12"}),
            ({"anything": 1, "colour": "RED", "path": "/a"}, {"anything": 1, "colour": "RED", "path": "/a"}),
            ({"locals": {"a": 1}}, {"locals": {"a": 1}}),
        ],
        ids=repr,
    )
    def test_a_files_value(self, data: MergeDict, expected: MergeDict) -> None:
        """A number its field takes is typed; what it refuses, and every other leaf, is as written."""
        assert repr(confarg.resolve(_Numbers, data)) == repr(expected)

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--u", "1e12"], {"u": 1e12}),
            (["--u", "0x10"], {"u": 16}),
            (["--us", "0x10"], {"us": 16}),
            (["--us", "1e3"], {"us": "1e3"}),
            (["--fs", "0x10"], {"fs": 16.0}),
            (["--fs", "abc"], {"fs": "abc"}),
            (["--us_list", "1", "a"], {"us_list": [1, "a"]}),
            (["--port", "0x10"], {"port": 16}),
            (["--f", "0x10"], {"f": 16.0}),
            (["--ub", "yes"], {"ub": "yes"}),
            (["--enum_or_int", "RED"], {"enum_or_int": "RED"}),
            (["--i", "1e12"], {"i": "1e12"}),
        ],
        ids=repr,
    )
    def test_a_token(self, argv: list[str], expected: MergeDict) -> None:
        """A union's token is the number construction builds; text, a bool word and a refused token stay."""
        merged = confarg.merge(_Numbers, argv=argv, env={})
        resolved = confarg.resolve(_Numbers, merged)
        assert resolved == expected
        for key, value in expected.items():
            assert isinstance(resolved[key], type(value))

    @pytest.mark.parametrize(
        ("argv", "data"),
        [
            (["--u", "1e12", "--us", "0x10", "--fs", "0x10", "--port", "5", "--enum_or_int", "7"], {}),
            (["--us_list", "1", "a", "--ub", "yes", "--opt", "1e3"], {}),
            (["--fs.str", "0x10", "--us.str", "5"], {}),
            ([], {"f": "${i}", "i": 3, "xs": [1], "d": {"a": 2}, "t": [1, 2]}),
            ([], {"inner": {"class": "tests.test_load_api._NumSub", "rate": 1}}),
        ],
    )
    def test_every_reader_builds_what_build_builds(self, argv: list[str], data: MergeDict) -> None:
        """The typed dict builds what the merge builds, and resolving it again changes nothing."""
        merged = {**data, **confarg.merge(_Numbers, argv=argv, env={})}
        resolved = confarg.resolve(_Numbers, merged)
        built = confarg.build(_Numbers, merged)
        assert repr(confarg.from_dict(_Numbers, resolved)) == repr(built)
        assert repr(confarg.build(_Numbers, resolved)) == repr(built)
        assert repr(confarg.resolve(_Numbers, resolved)) == repr(resolved)

    def test_a_cast_stays_a_cast(self) -> None:
        """A cast pins its value at construction, so the dict keeps it as written."""
        merged = confarg.merge(_Numbers, argv=["--fs.str", "5"], env={})
        assert confarg.resolve(_Numbers, merged) == merged

    def test_a_calls_argument_is_typed_by_its_parameter(self) -> None:
        """A ``call:`` argument is a position like another."""
        spec = {"call": "tests.test_load_api._num_callee", "args": {"x": 1}}
        resolved = confarg.resolve(_NumCallUnion, {"run": spec})
        assert repr(resolved["run"]["args"]) == repr({"x": 1.0})
        assert confarg.build(_NumCallUnion, resolved).run == "1.0"

    def test_a_number_too_large_for_a_float_warns_once_naming_its_path(self) -> None:
        """``resolve()`` holds the infinity and warns; building its result is then silent."""
        with pytest.warns(confarg.exceptions.FloatOverflowWarning, match=r"at 'xs\[1\]'") as caught:
            resolved = confarg.resolve(_Numbers, {"xs": [1, 10**400]})
        assert len(caught) == 1
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert confarg.from_dict(_Numbers, resolved).xs == [1.0, float("inf")]

    def test_resolve_shares_what_holds_no_number_to_type(self) -> None:
        """A part whose numbers already have their type is the caller's own."""
        data = {"inner": {"rate": 1.5}, "f": 1}
        assert confarg.resolve(_Numbers, data)["inner"] is data["inner"]

    @pytest.mark.parametrize("field", ["meters", "meters_or_text"])
    def test_a_subclass_holds_its_builtin_alone_or_in_a_union(self, field: str) -> None:
        """A ``float`` subclass picked in a union holds the ``float``, as the subclass alone does."""
        assert repr(confarg.resolve(_NumSubclasses, {field: 1})) == repr({field: 1.0})

    def test_a_subclass_checks_the_value_as_its_builtin_only(self) -> None:
        """A value its constructor refuses is typed all the same, for construction to refuse."""
        assert repr(confarg.resolve(_NumSubclasses, {"capped": 2})) == repr({"capped": 2.0})
        with pytest.raises(ConfargError):
            confarg.build(_NumSubclasses, {"capped": 2})

    def test_an_overflow_a_union_picks_a_subclass_for_warns_once(self) -> None:
        """The pick is silent: the one warning is the coercion's, naming the path, and building is then silent."""
        with pytest.warns(confarg.exceptions.FloatOverflowWarning, match=r"at 'meters_or_text'") as caught:
            resolved = confarg.resolve(_NumSubclasses, {"meters_or_text": 10**400})
        assert len(caught) == 1
        assert resolved == {"meters_or_text": float("inf")}
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            confarg.from_dict(_NumSubclasses, resolved)


class _NumMeters(float):
    """A ``float`` subclass, read as its builtin."""


class _NumCapped(float):
    """A ``float`` subclass whose constructor refuses a value above 1."""

    def __new__(cls, value: float) -> _NumCapped:
        if value > 1:
            msg = f"{value} is above 1"
            raise ValueError(msg)
        return super().__new__(cls, value)


class _NumBoom(float):
    """A ``float`` subclass whose constructor raises what no coercion expects."""

    def __new__(cls, value: float) -> _NumBoom:
        msg = f"no {value}"
        raise RuntimeError(msg)


class _NumRegistered:
    """A registered leaf whose coercer raises what no coercion expects."""


def _num_refuse(value: object) -> _NumRegistered:
    msg = f"no {value!r}"
    raise RuntimeError(msg)


@dataclasses.dataclass
class _NumSubclasses:
    meters: _NumMeters | None = None
    meters_or_text: _NumMeters | str = "a"
    capped: _NumCapped | None = None
    boom_or_text: _NumBoom | str = "a"
    registered_or_int: _NumRegistered | int = 0
    class_or_int: type | int = 0
    class_or_text: type | str = "a"


class TestResolveTypesOnlyANumber:
    """``resolve()`` hands a variant's coercer, constructor or import only a value that spells a number.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-resolved-number-has-its-fields-type.md#a-resolved-number-has-its-fields-type
    """

    def test_a_class_path_imports_nothing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The path is text, so its module is not imported, and a module that fails to import raises nothing."""
        (tmp_path / "_num_side_effect.py").write_text("class K: ...\n", encoding="utf-8")
        (tmp_path / "_num_broken.py").write_text("raise RuntimeError('broken')\n", encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        data = {"class_or_int": "_num_side_effect.K", "class_or_text": "_num_broken.K"}
        assert confarg.resolve(_NumSubclasses, data) == data
        assert "_num_side_effect" not in sys.modules

    @pytest.mark.usefixtures("leaf_registry")
    @pytest.mark.parametrize(
        "data",
        [{"registered_or_int": "x"}, {"registered_or_int": 5}, {"boom_or_text": 1}],
        ids=repr,
    )
    def test_a_variant_that_raises_leaves_the_value_as_written(self, data: MergeDict) -> None:
        """A coercer or a constructor raising anything leaves the value for construction to report."""
        confarg.register_leaf_type(_NumRegistered, _num_refuse)
        assert repr(confarg.resolve(_NumSubclasses, data)) == repr(data)


class TestFromDictReadsAnEscape:
    """``from_dict()`` reads an escape as the text it spells, and refuses an expression (BUG-326)."""

    @pytest.mark.parametrize(
        ("data", "attr", "built"),
        [
            pytest.param({"f": "$${x}"}, "f", "${x}", id="escape"),
            pytest.param({"f": "$$${x}"}, "f", "$${x}", id="escaped-escape"),
            pytest.param({"f": "a $${x} b $${y}"}, "f", "a ${x} b ${y}", id="interpolated"),
            pytest.param({"tags": ["$${x}"]}, "tags", ["${x}"], id="list-item"),
            pytest.param({"anything": {"k": "$${x}"}}, "anything", {"k": "${x}"}, id="any-dict"),
            pytest.param({"inner": {"a": "$${x}"}}, "inner", _Bug326Inner("${x}"), id="nested-struct"),
            pytest.param({"f": "${"}, "f", "${", id="no-expression"),
            pytest.param({"keyed": {"$${x}": 1}}, "keyed", {"$${x}": 1}, id="key-as-written"),
            pytest.param({"keyed": {"${x}": 1}}, "keyed", {"${x}": 1}, id="key-spelling-an-expression"),
        ],
    )
    def test_an_escape_is_read_as_its_text(self, data: dict[str, Any], attr: str, built: Any) -> None:
        """Each string value is read as resolution reads it; a key is read as written."""
        assert getattr(confarg.from_dict(_Bug326, data), attr) == built

    def test_a_lone_tokens_escape_keeps_its_one_item_fallback(self) -> None:
        """``merge()``'s ``--p '$${x}'`` at ``bool | list[str]`` builds ``['${x}']``, as ``build()`` does (BUG-366)."""
        Target = make_target("p", bool | list[str], default=False)
        assert confarg.from_dict(Target, confarg.merge(Target, argv=["--p", "$${x}"], env={})).p == ["${x}"]

    def test_a_calls_argument_is_read_as_its_text(self) -> None:
        """The arguments of a ``call:`` are string values like any other."""
        data = {"anything": {"call": f"{__name__}._bug326_echo", "args": {"text": "$${x}"}}}
        assert confarg.from_dict(_Bug326, data).anything == "${x}"

    def test_a_dump_reads_back_as_the_object(self) -> None:
        """``from_dict(C, dump(obj))`` builds the object, its text unevaluated."""
        obj = _Bug326(f="${x}", tags=["$${x}"], inner=_Bug326Inner("at ${x}"))
        assert confarg.from_dict(_Bug326, confarg.dump(obj)) == obj

    def test_a_default_is_read_as_the_class_wrote_it(self) -> None:
        """A default is the class's value, neither unescaped nor refused, a patch over it included."""
        built = confarg.from_dict(_Bug326, {"defaults": {ListOp.APPEND: ["$${y}"]}})
        assert built.d == "${x}"
        assert built.defaults == ("${x}", "${y}")

    @pytest.mark.parametrize(
        ("data", "spelled", "expression"),
        [
            pytest.param({"f": "${x}"}, "f", "${x}", id="field"),
            pytest.param({"f": "at $${x} and ${x}"}, "f", "${x}", id="beside-an-escape"),
            pytest.param({"tags": ["a", "${x}"]}, "tags[1]", "${x}", id="list-item"),
            pytest.param({"anything": {"k": ["${x}"]}}, "anything.k[0]", "${x}", id="any-node"),
            pytest.param(
                {"anything": {"call": f"{__name__}._bug326_echo", "args": {"text": "${x}"}}},
                "anything.args.text",
                "${x}",
                id="call-argument",
            ),
        ],
    )
    def test_an_expression_is_refused(self, data: dict[str, Any], spelled: str, expression: str) -> None:
        """A ``${...}`` means the dict was never resolved: building its text would differ from ``build()``."""
        with pytest.raises(ConfargError) as excinfo:
            confarg.from_dict(_Bug326, data)
        message = str(excinfo.value)
        assert f"'{spelled}'" in message
        assert expression in message
        assert "build()" in message
        assert "resolve()" in message

    def test_a_root_value_is_named_as_the_root(self) -> None:
        """A root set whole has no field to name."""
        with pytest.raises(ConfargError, match=r"^The root value holds the expression \$\{x\}"):
            confarg.from_dict(str, {"__root__": "${x}"})
        assert confarg.from_dict(str, {"__root__": "$${x}"}) == "${x}"

    def test_a_local_is_not_read(self) -> None:
        """Construction drops the locals, so an expression only a local holds builds nothing wrong."""
        assert confarg.from_dict(_Bug326, {"locals": {"y": "${x}"}, "f": "plain"}).f == "plain"


class _Colour(enum.Enum):
    """An enum whose name and value are spelled apart."""

    RED = "red"


@dataclasses.dataclass
class _Dirs:
    """A section holding a registered leaf."""

    root: Path = Path("/r")
    kind: _Colour = _Colour.RED


@dataclasses.dataclass
class _Typed:
    """Leaves an expression reads as their object where construction builds one, and an ``Any`` it reads as written."""

    colour: _Colour = _Colour.RED
    again: _Colour = _Colour.RED
    other: _Colour = _Colour.RED
    ps: list[Path] = dataclasses.field(default_factory=list)
    opt: Path | None = None
    either: Path | str = ""
    anything: Any = None
    dirs: _Dirs = dataclasses.field(default_factory=_Dirs)
    out: Any = None
    same: bool = False
    real: float = 0.0
    real_or_text: float | str = ""
    literal: Path = Path("${HOME}")


@dataclasses.dataclass(frozen=True)
class _Rank:
    """A registered leaf whose coercion looks its text up, failing with a ``KeyError`` on any other."""

    rank: int


_RANKS = {"low": _Rank(1)}


@dataclasses.dataclass
class _Ranked:
    """Registered leaves under keys a path cannot spell, so an expression reads them by indexing their dict."""

    ranks: dict[int | str, _Rank] = dataclasses.field(default_factory=dict)


class TestAnExpressionReadsATypedLeaf:
    """``build()`` and ``resolve()`` read an Enum or registered leaf as its object, and write its dump form."""

    def test_resolve_writes_a_result_in_its_dump_form_and_keeps_the_rest_as_written(self) -> None:
        """Only what an expression produced is rewritten; ``RED`` stays as the source spelled it."""
        assert confarg.resolve(_Typed, {"colour": "RED", "out": "${colour}"}) == {"colour": "RED", "out": "red"}

    @pytest.mark.parametrize(
        ("raw", "out"),
        [
            ({"ps": ["/x"], "out": "${ps[0] / 'y'}"}, "/x/y"),
            ({"opt": "/x", "out": "${opt / 'y'}"}, "/x/y"),
            ({"dirs": {"root": "/x"}, "out": "${dirs.root / 'y'}"}, "/x/y"),
            ({"dirs": {"kind": "RED"}, "out": "${dirs}"}, {"root": "/r", "kind": "red"}),
        ],
        ids=["list-item", "optional", "struct-field", "subtree"],
    )
    def test_a_single_certain_type_reads_the_object(self, raw: dict[str, Any], out: Any) -> None:
        """Below a list, an optional and a struct, and through a subtree read, the leaf is its object."""
        assert confarg.resolve(_Typed, raw)["out"] == out

    def test_an_any_leaf_reads_as_written(self) -> None:
        """``Any`` leaves the string a string, as construction does."""
        with pytest.raises(confarg.exceptions.ExpressionEvalError, match="'str' and 'str'"):
            confarg.resolve(_Typed, {"anything": "/x", "out": "${anything / 'y'}"})

    def test_a_union_leaf_reads_as_the_variant_construction_picks(self) -> None:
        """``Path | str`` builds a file's ``/x`` as a ``Path``, and an expression reads that ``Path`` (BUG-230)."""
        assert confarg.resolve(_Typed, {"either": "/x", "out": "${either / 'y'}"})["out"] == "/x/y"
        assert confarg.build(_Typed, {"either": "/x"}).either == Path("/x")

    def test_an_earlier_result_is_read_as_its_object_too(self) -> None:
        """``again`` holds the dump form ``red`` once resolved, and still reads as the member ``other`` is."""
        assert confarg.build(_Typed, {"colour": "RED", "again": "${colour}", "same": "${again == other}"}).same

    @pytest.mark.parametrize(
        ("raw", "out"),
        [
            ({"real": 1, "out": "${str(real)}"}, "1.0"),
            ({"real_or_text": 1, "out": "${str(real_or_text)}"}, "1.0"),
            ({"real": "${1 + 1}", "out": "${str(real)}"}, "2.0"),
        ],
        ids=["float", "float-or-str", "an-expression-result"],
    )
    def test_a_file_int_reads_as_the_float_it_builds(self, raw: dict[str, Any], out: str) -> None:
        """A reference reads the built value: an int at a ``float`` position builds and reads ``1.0`` (BUG-154)."""
        assert confarg.build(_Typed, raw).out == out

    def test_a_value_the_type_refuses_reads_as_written(self) -> None:
        """No coercion error at resolution: the text is left for construction to refuse."""
        assert confarg.resolve(_Typed, {"colour": "purple", "out": "${colour}"})["out"] == "purple"

    @pytest.mark.parametrize(
        "raw",
        [{"opt": "$${HOME}"}, {"opt": "${'$'}{HOME}"}, {"either": "$${HOME}"}],
        ids=["escape", "an-expression-result", "union"],
    )
    def test_a_literal_expression_reads_as_the_object(self, raw: dict[str, Any]) -> None:
        """Text spelling ``${...}`` that is no pending expression reads as the object construction builds (BUG-310).

        The escape resolves to the literal ``${HOME}``, which builds ``Path('${HOME}')``, the
        object the default ``literal`` holds; an expression that computes the same text, and a
        union's leaf, read the same way.
        """
        key = next(iter(raw))
        built = confarg.build(_Typed, {**raw, "out": f"${{{key} / 'y'}}", "same": f"${{{key} == literal}}"})
        assert (built.out, built.same) == ("${HOME}/y", True)

    def test_an_integer_key_reads_its_own_position(self, leaf_registry: None) -> None:
        """``${ranks[0]}`` reads the leaf at ``ranks.0``, never ``ranks`` with ``alias`` unresolved (BUG-310, BUG-311).

        The integer key is reached by its digits, so the reading coerces the one leaf there; the
        coercion fails on any other text, the expression ``alias`` holds included.
        """
        confarg.register_leaf_type(_Rank, lambda v: _RANKS[v], serialize=lambda _: "low")
        built = confarg.build(_Ranked, {"ranks": {0: "low", "alias": "${ranks[0]}"}})
        assert built.ranks == {0: _Rank(1), "alias": _Rank(1)}


@dataclasses.dataclass
class _Spot:
    """A registered leaf, built from one value or, under a class key, from its fields."""

    x: int = 0


@dataclasses.dataclass
class _SubSpot(_Spot):
    """An unregistered subclass of a registered leaf, so a struct."""

    y: int = 0


@dataclasses.dataclass
class _SpotBase:
    """A struct a registered leaf subclasses."""

    x: int = 0


@dataclasses.dataclass
class _LeafSpot(_SpotBase):
    """A registered leaf subclassing a struct."""


@dataclasses.dataclass
class _Dial:
    """A registered leaf whose instances are callable."""

    x: int = 0

    def __call__(self) -> int:
        return self.x


@dataclasses.dataclass
class _Positive:
    """A registered leaf whose constructor refuses a negative x with its own exception."""

    x: int = 0

    def __post_init__(self) -> None:
        if self.x < 0:
            msg = "x must be >= 0"
            raise ValueError(msg)


@dataclasses.dataclass
class _Elsewhere:
    """A struct beside a registered leaf in a union."""

    n: int = 0


_NOTES_BUILT: list[str] = []


@dataclasses.dataclass
class _Note:
    """A registered leaf built from its text, recording each text it is built from."""

    text: str = ""

    def __post_init__(self) -> None:
        _NOTES_BUILT.append(self.text)


@dataclasses.dataclass
class _Pair:
    """A registered leaf an expression can index, built from ``"a,b"`` or, under a class key, from its fields."""

    a: int = 0
    b: int = 0

    def __getitem__(self, index: int) -> int:
        return (self.a, self.b)[index]


_SPOT_CALLS: list[int] = []


def _spot_x() -> int:
    """Return the x of a spot, counting each call."""
    _SPOT_CALLS.append(1)
    return 3


@dataclasses.dataclass
class _Tagged:
    """Every position a class key builds a registered leaf at, and the fields an expression writes it to."""

    origin: _Spot | None = None
    plain: _Spot = dataclasses.field(default_factory=_Spot)
    either: _Spot | _Elsewhere | None = None
    spots: list[_Spot] = dataclasses.field(default_factory=list)
    base: _SpotBase | None = None
    anything: Any = None
    dial: Callable[[], int] | None = None
    positive: _Positive | None = None
    note: _Note | None = None
    notes: dict[int | str, _Note] = dataclasses.field(default_factory=dict)
    pair: _Pair | None = None
    out: Any = None
    label: str = ""
    same: bool = False


def _tag(cls: type, **fields: Any) -> dict[str, Any]:
    """Return the dict whose class key names *cls*, built from *fields*."""
    return {"class": f"{cls.__module__}.{cls.__qualname__}", **fields}


@dataclasses.dataclass(frozen=True)
class _Fixed:
    x: int = 0


@dataclasses.dataclass(frozen=True)
class _SubFixed(_Fixed):
    y: int = 0


class _OpaqueFixed(_Fixed):
    """Keeps nothing under the names of its parameters, so no tag spells it."""

    def __init__(self, *args: Any) -> None:
        super().__init__(args[0])


@dataclasses.dataclass
class _FixedDefaults:
    origin: _Fixed = _SubFixed(3, 4)
    opaque: _Fixed = _OpaqueFixed(3)  # noqa: RUF009  # the default under test, immutable
    other: _Fixed | None = None
    out: Any = None
    label: str = ""
    picked: int = 0
    table: dict[str, int] = dataclasses.field(default_factory=dict)
    spots: list[_Fixed] = dataclasses.field(default_factory=list)
    held: list[_Fixed] = dataclasses.field(default_factory=list)


class TestAnExpressionLeavesARegisteredLeafsSubclass:
    """A whole expression leaves an unregistered subclass of a registered leaf as its tag (BUG-309)."""

    @pytest.fixture(autouse=True)
    def _register(self, leaf_registry: None) -> None:
        confarg.register_leaf_type(_Fixed, lambda v: _Fixed(int(v)), serialize=lambda f: str(f.x))

    def test_a_whole_expression_builds_the_subclass(self) -> None:
        """``${origin}`` is the built ``origin``, wherever it is written."""
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConfargWarning)
            built = confarg.build(_FixedDefaults, {"other": "${origin}", "out": "${origin}"})
        assert (built.other, built.out) == (_SubFixed(3, 4), _SubFixed(3, 4))

    def test_a_list_an_expression_leaves_is_walked(self) -> None:
        """The answer is each leaf's, at any depth of what the expression leaves."""
        built = confarg.build(_FixedDefaults, {"held": [_SubFixed(3, 4)], "spots": "${held}"})
        assert built.spots == [_SubFixed(3, 4)]

    def test_an_interpolation_keeps_the_parents_form(self) -> None:
        """Text holds the form the leaf is written as, not a dict."""
        assert confarg.build(_FixedDefaults, {"label": "at ${origin}"}).label == "at 3"

    def test_an_interpolation_along_a_chain_keeps_the_parents_form(self) -> None:
        """What a whole expression left reads as the object again, so one object is written alike."""
        built = confarg.build(_FixedDefaults, {"other": "${origin}", "label": "at ${other}"})
        assert (built.other, built.label) == (_SubFixed(3, 4), "at 3")

    def test_a_subscript_key_keeps_the_parents_form(self) -> None:
        """A key is text too."""
        assert confarg.build(_FixedDefaults, {"table": {"3": 7}, "picked": "${table[origin]}"}).picked == 7

    def test_a_subclass_no_tag_spells_warns(self) -> None:
        """No tag reads back, so the parent's form is left, with the warning a dump gives."""
        with pytest.warns(ConfargWarning) as record:
            built = confarg.build(_FixedDefaults, {"other": "${opaque}"})
        assert built.other == _Fixed(3)
        assert [str(w.message) for w in record] == [
            "Value at 'other' will not read back as _OpaqueFixed: _Fixed reads it as _Fixed(x=3).",
        ]


class TestAnExpressionReadsATaggedLeaf:
    """A registered leaf written as a dict whose class key names it reads as the object it builds (BUG-283)."""

    @pytest.fixture(autouse=True)
    def _register(self, leaf_registry: None) -> None:
        confarg.register_leaf_type(_Spot, lambda v: _Spot(int(v)), serialize=lambda s: str(s.x))
        confarg.register_leaf_type(_LeafSpot, lambda v: _LeafSpot(int(v)), serialize=lambda s: str(s.x))
        confarg.register_leaf_type(_Dial, lambda v: _Dial(int(v)), serialize=lambda d: str(d.x))
        confarg.register_leaf_type(_Positive, lambda v: _Positive(int(v)), serialize=lambda p: str(p.x))
        confarg.register_leaf_type(_Note, _Note, serialize=lambda n: n.text)

    @pytest.mark.parametrize(
        ("raw", "reference"),
        [
            ({"origin": _tag(_Spot, x=3)}, "origin"),
            ({"plain": _tag(_Spot, x=3)}, "plain"),
            ({"either": _tag(_Spot, x=3)}, "either"),
            ({"spots": [_tag(_Spot, x=3), "4"]}, "spots[0]"),
            ({"base": _tag(_LeafSpot, x=3)}, "base"),
            ({"anything": _tag(_LeafSpot, x=3)}, "anything"),
        ],
        ids=["optional", "leaf", "union", "list-item", "struct-base", "any"],
    )
    def test_an_interpolation_writes_the_dump_form_of_the_leaf_the_tag_builds(
        self,
        raw: dict[str, Any],
        reference: str,
    ) -> None:
        """Wherever the class key names a registered leaf, the reference reads what construction builds there."""
        assert confarg.build(_Tagged, {**raw, "label": f"at ${{{reference}}}"}).label == "at 3"

    def test_a_tagged_leaf_compares_with_the_same_leaf_spelled_by_its_value(self) -> None:
        """``${origin == plain}`` is the built ``origin == plain``, one spelled by its fields, one by its value."""
        assert confarg.build(_Tagged, {"origin": _tag(_Spot, x=3), "plain": "3", "same": "${origin == plain}"}).same

    def test_a_whole_value_reference_leaves_the_dump_form(self) -> None:
        """A pure reference leaves what the leaf dumps as, which an ``Any`` holds as text."""
        raw = {"origin": _tag(_Spot, x=3), "plain": "${origin}", "out": "${origin}", "spots": ["${origin}"]}
        assert confarg.resolve(_Tagged, raw) == {**raw, "plain": "3", "out": "3", "spots": ["3"]}
        built = confarg.build(_Tagged, raw)
        assert (built.plain, built.out, built.spots) == (_Spot(3), "3", [_Spot(3)])

    def test_a_field_below_the_tag_reads_as_the_member(self) -> None:
        """``${origin.x}`` reads the field the tagged dict holds, which is the built ``origin.x``."""
        assert confarg.build(_Tagged, {"origin": _tag(_Spot, x=3), "same": "${origin.x == 3}"}).same

    def test_an_unregistered_subclass_reads_as_the_object_it_builds(self) -> None:
        """A whole expression leaves its tag again, and text its parent's form, as for the object itself."""
        sub = _tag(_SubSpot, x=3, y=4)
        built = confarg.build(_Tagged, {"origin": sub, "plain": "${origin}", "label": "at ${origin}"})
        assert built.plain == _SubSpot(3, 4)
        assert built.label == "at 3"

    def test_a_field_below_an_unregistered_subclass_tag_reads_as_the_member(self) -> None:
        """``${origin.y}`` reads the field the tagged dict holds, the subclass's own included."""
        assert confarg.build(_Tagged, {"origin": _tag(_SubSpot, x=3, y=4), "same": "${origin.y == 4}"}).same

    def test_a_value_the_tag_refuses_reads_as_written(self) -> None:
        """No coercion error at resolution: the dict is left for construction to refuse."""
        refused = _tag(_Spot, x="zz")
        assert confarg.resolve(_Tagged, {"origin": refused, "out": "${origin}"})["out"] == refused

    def test_a_value_the_constructor_refuses_reads_as_written(self) -> None:
        """The constructor's own exception is construction's to raise, not the reading's."""
        refused = _tag(_Positive, x=-1)
        assert confarg.resolve(_Tagged, {"positive": refused, "out": "${positive}"})["out"] == refused
        with pytest.raises(ValueError, match="x must be >= 0"):
            confarg.build(_Tagged, {"positive": refused})

    def test_a_tagged_leaf_holding_a_call_reads_as_written(self) -> None:
        """The reading runs no ``call:``: an expression cannot read a call's result before construction."""
        _SPOT_CALLS.clear()
        held = _tag(_Spot, x={"call": f"{__name__}._spot_x"})
        built = confarg.build(_Tagged, {"origin": held, "label": "at ${origin}"})
        assert (built.origin, built.label, len(_SPOT_CALLS)) == (_Spot(3), f"at {held}", 1)

    def test_a_literal_expression_below_the_tag_reads_as_the_leaf_it_builds(self) -> None:
        """The literal ``${n}`` an escape resolves to is a field's text: the tagged dict reads as its leaf (BUG-310)."""
        built = confarg.build(_Tagged, {"note": _tag(_Note, text="$${n}"), "label": "at ${note}"})
        assert (built.note, built.label) == (_Note("${n}"), "at ${n}")

    def test_a_tagged_leaf_holding_an_expression_builds_once_it_resolved(self) -> None:
        """The reading builds no leaf from an expression yet to resolve (BUG-310, BUG-311).

        ``${notes[0]}`` reads ``notes.0`` alone, so ``t`` is read once the expression it holds
        resolved, and no note is built from the text ``${notes[0]}``.
        """
        _NOTES_BUILT.clear()
        built = confarg.build(_Tagged, {"notes": {0: "a", "t": _tag(_Note, text="${notes[0]}")}})
        assert built.notes == {0: _Note("a"), "t": _Note("a")}
        assert not [text for text in _NOTES_BUILT if "${" in text]

    def test_a_callable_position_reads_the_leaf_it_builds(self) -> None:
        """A class key at a Callable builds the registered leaf it names, which the reference reads."""
        built = confarg.build(_Tagged, {"dial": _tag(_Dial, x=3), "label": "at ${dial}"})
        assert (built.dial, built.label) == (_Dial(3), "at 3")

    @pytest.mark.parametrize("first", ["reference", "leaf"])
    def test_a_subscript_below_the_tag_is_a_field_of_the_dict(self, first: str) -> None:
        """``${pair[0]}`` misses in the tagged dict whatever the order, never indexing the leaf it builds (BUG-311).

        The subscript is a path below the tag, as ``${origin.x}`` is, and no dict answers what
        the walk did not: the leaf is indexed only from the spelling that holds no dict.
        """
        confarg.register_leaf_type(_Pair, lambda v: _Pair(*map(int, v.split(","))), serialize=lambda p: f"{p.a},{p.b}")
        leaf = {"pair": _tag(_Pair, a="${anything}", b=2), "anything": 1}
        raw = {"out": "${pair[0]}", **leaf} if first == "reference" else {**leaf, "out": "${pair[0]}"}
        with pytest.raises(confarg.exceptions.MissingReferenceError, match=r"Field 'pair\.0' not found"):
            confarg.build(_Tagged, raw)
        assert confarg.build(_Tagged, {"pair": "1,2", "out": "${pair[0]}"}).out == 1


@dataclasses.dataclass
class _Port:
    """A section whose one field has a default."""

    p: int = 3


@dataclasses.dataclass
class _Casted:
    """A union and an ``Any`` a cast pins, a value expressions read, and a field reading them."""

    f: int | str = 0
    a: Any = None
    x: int = 7
    r: str = ""


def _cast(name: str, value: object) -> dict[str, object]:
    """Return the file's spelling of a cast."""
    return {_defaults.CAST_KEY: name, _defaults.VALUE_KEY: value}


class TestAnExpressionReadsACastAsBuilt:
    """A reference to a cast reads what the cast builds, on every channel (BUG-327)."""

    @pytest.mark.parametrize(
        ("raw", "expression", "expected"),
        [
            ({"f": _cast("str", "5")}, "v${f}", "v5"),
            ({"f": _cast("int", "5")}, "v${f + 1}", "v6"),
            ({"a": _cast("int", "5")}, "v${a + 1}", "v6"),
            ({"f": _cast("str", "at ${x}")}, "v${f}", "vat 7"),
        ],
        ids=["str-in-union", "int-in-union", "int-in-any", "cast-of-an-expression"],
    )
    def test_a_file_cast_reads_as_built(self, raw: dict[str, Any], expression: str, expected: str) -> None:
        """``{f: {__cast__: int, __value__: '5'}}`` reads as ``5``, never as the cast's two keys."""
        assert confarg.build(_Casted, {**raw, "r": expression}).r == expected

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("at ${x}", "at 7"), ("at $${x}", "at ${x}")],
        ids=["expression", "escape"],
    )
    def test_the_replay_dump_of_an_argv_cast_loads_back_as_the_run(
        self,
        tmp_path: Path,
        value: str,
        expected: str,
    ) -> None:
        """``dump_file(resolve(merge(...)))`` writes argv's cast with its value resolved and escaped."""
        merged = confarg.merge(_Casted, argv=["--f.str", value], env={})
        path = tmp_path / "replay.yaml"
        confarg.dump_file(confarg.resolve(_Casted, merged), path)
        assert confarg.load(_Casted, argv=[], env={}, files=[path]).f == expected
        assert confarg.from_dict(_Casted, confarg.resolve(_Casted, merged)).f == expected


@dataclasses.dataclass
class _Deleted:
    """Fields a key delete may find nothing below (BUG-98)."""

    data: dict[str, int] = dataclasses.field(default_factory=dict)
    sub: _Port = dataclasses.field(default_factory=_Port)
    opt: _Port | None = None
    a: Any = None
    ld: list[dict[str, int]] = dataclasses.field(default_factory=list)
    xs: list[int] = dataclasses.field(default_factory=list)
    s: str = "s"


class TestAKeyDeleteThatMeetsNothingDeletesNothing:
    """A key delete no layer met, the defaults included, is dropped by ``build()`` (BUG-98).

    The merge's sentinel reaches no typed field, ``Any`` or expression.
    """

    @pytest.mark.parametrize(
        ("argv", "field", "built"),
        [
            (["--data.x-"], "data", {}),
            (["--sub.p-"], "sub", _Port(3)),
            (["--opt.p-"], "opt", None),
            (["--a.k-"], "a", None),
            (["--a.k.z-"], "a", None),
            (["--ld.0.k-"], "ld", []),
            (["--json", '{"data": {}}', "--data.x-"], "data", {}),
        ],
        ids=["dict-key", "struct-field", "optional-struct", "any-key", "any-nested", "list-item-key", "written-empty"],
    )
    def test_it_builds_as_if_not_given(self, argv: list[str], field: str, built: Any) -> None:
        """Each builds what the target builds with no flag at all, a dict a source wrote kept."""
        assert getattr(confarg.load(_Deleted, argv=argv, env={}), field) == built

    def test_the_environment_alike(self) -> None:
        """``APP_DATA__X-`` with no base builds the empty default, as ``--data.x-`` does."""
        assert confarg.load(_Deleted, argv=[], env={"APP_DATA__X-": "x"}, env_prefix="APP_").data == {}

    def test_merge_keeps_it_for_a_layer_below(self) -> None:
        """``merge()`` keeps the delete, so a dumped merge still deletes what a lower file holds (BUG-202)."""
        assert confarg.merge(_Deleted, argv=["--data.x-"], env={}) == {"data": {"x": DICT_DELETE}}

    def test_an_expression_reads_the_key_as_absent(self) -> None:
        """``${data.x}`` misses, as with no flag, rather than reading the sentinel."""
        with pytest.raises(confarg.exceptions.MissingReferenceError):
            confarg.load(_Deleted, argv=["--data.x-", "--s", "${data.x}"], env={})

    def test_resolve_holds_only_the_delete_a_default_met(self) -> None:
        """``resolve()`` hands ``from_dict()`` what ``build()`` constructs from: ``sub``'s instance holds ``p``."""
        raw = confarg.merge(_Deleted, argv=["--sub.p-", "--data.x-", "--data.y", "1"], env={})
        assert confarg.resolve(_Deleted, raw) == {"sub": {"p": DICT_DELETE}, "data": {"y": 1}}
        assert confarg.from_dict(_Deleted, raw) == confarg.build(_Deleted, raw) == _Deleted(data={"y": 1})

    def test_an_index_delete_with_no_base_list_is_still_refused(self) -> None:
        """An index names a position, which nothing below gives it."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="requires a base list"):
            confarg.load(_Deleted, argv=["--xs.0-"], env={})


@dataclasses.dataclass
class _PortPair:
    a: int = 1
    p: int = 2


@dataclasses.dataclass
class _InstanceRoundTrip:
    """An instance default a source refines and deletes in (FEAT-39)."""

    sub: _PortPair = dataclasses.field(default_factory=lambda: _PortPair(a=10, p=5))


class TestAnInstanceDefaultRoundTrips:
    """``from_dict(T, resolve(T, raw))`` builds what ``build(T, raw)`` builds over an instance default (FEAT-39)."""

    def test_resolve_writes_the_refined_instance_and_its_met_delete(self) -> None:
        """The instance's ``a`` is kept, its ``p`` deleted, so read back it falls to ``_PortPair``'s own."""
        raw = confarg.merge(_InstanceRoundTrip, argv=["--sub.p-"], env={})
        resolved = confarg.resolve(_InstanceRoundTrip, raw)
        assert resolved == {"sub": {"a": 10, "p": DICT_DELETE}}
        built = confarg.build(_InstanceRoundTrip, raw)
        assert confarg.from_dict(_InstanceRoundTrip, resolved) == built == _InstanceRoundTrip(_PortPair(10, 2))

    def test_from_dict_refines_it(self) -> None:
        """A caller's partial dict is a patch over the instance, as for a dict default."""
        assert confarg.from_dict(_InstanceRoundTrip, {"sub": {"p": 7}}).sub == _PortPair(a=10, p=7)


@dataclasses.dataclass
class _ComputedLayer:
    n: int = 1
    derived: int = dataclasses.field(init=False, default=0)
    echo: int = -1

    def __post_init__(self) -> None:
        self.derived = self.n * 10


@dataclasses.dataclass
class _SeededLayer:
    n: int = 1
    seed: dataclasses.InitVar[int] = 4
    echo: int = -1

    def __post_init__(self, seed: int) -> None:
        self.n += seed


class TestOnlyAMemberIsLaid:
    """The default layer lays the defaults of the parameters a struct is built from, nothing else (FEAT-14)."""

    def test_an_init_false_default_is_not_laid(self) -> None:
        """A computed field is not data, so no reference reads its declared default as if it were built."""
        with pytest.raises(confarg.exceptions.MissingReferenceError, match="derived"):
            confarg.build(_ComputedLayer, {"n": 3, "echo": "${derived}"})

    def test_an_init_var_default_is_laid(self) -> None:
        """An ``InitVar`` is a parameter, so a reference reads its default as construction passes it."""
        assert confarg.build(_SeededLayer, {"echo": "${seed}"}).echo == 4


# ---------------------------------------------------------------------------
# A pending list op is read as the list it makes (BUG-220)
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class _Pending:
    """Lists a pending op may stand at, and fields an expression reads them into."""

    names: list[str] = dataclasses.field(default_factory=list)
    nested: list[list[str]] = dataclasses.field(default_factory=list)
    other: list[str] = dataclasses.field(default_factory=list)
    either: list[int] | dict[str, int] | None = None
    anything: Any = None
    first: str = ""
    count: int = 0


class TestAPendingOpIsReadAsItsList:
    """``build()`` applies a pending op over what lies below it before an expression reads the list."""

    @pytest.mark.parametrize(
        ("argv", "count"),
        [
            pytest.param(["--names+", "a", "b", "c"], 3, id="append-alone"),
            pytest.param(["--names", "a", "b", "--names+", "c"], 3, id="base-and-append-in-one-layer"),
            pytest.param(["--names", "a", "b", "--names.0-"], 1, id="delete-in-one-layer"),
            pytest.param(["--names.0", "x", "--names.1", "y"], 2, id="index-keyed"),
        ],
    )
    def test_len_counts_the_items(self, argv: list[str], count: int) -> None:
        """``len()`` counts the items a pending op makes, not the op dict's keys."""
        assert confarg.load(_Pending, argv=[*argv, "--count", "${len(names)}"], env={}).count == count

    @pytest.mark.parametrize(
        ("argv", "first"),
        [
            pytest.param(["--names+", "a", "--first", "${names[0]}"], "a", id="first-appended"),
            pytest.param(["--names", "a", "--names+", "b", "--first", "${names[1]}"], "b", id="after-a-base"),
            pytest.param(["--names.0", "x", "--first", "${names[-1]}"], "x", id="negative-index-into-index-keys"),
        ],
    )
    def test_an_index_reads_an_item(self, argv: list[str], first: str) -> None:
        """``${names[0]}`` found no key ``0`` in the op dict."""
        assert confarg.load(_Pending, argv=argv, env={}).first == first

    def test_a_files_op_reads_as_its_list(self) -> None:
        """A file's ``__append__`` with nothing below it is the list it makes."""
        assert confarg.build(_Pending, {"names": {ListOp.APPEND: ["a"]}, "first": "${names[0]}"}).first == "a"

    def test_resolve_holds_no_pending_op(self) -> None:
        """No layer is left below, so the list is final."""
        raw = confarg.merge(_Pending, argv=["--names", "a", "--names+", "b"], env={})
        assert raw["names"] == {ListOp.BASE: ["a"], ListOp.APPEND: ["b"]}
        assert confarg.resolve(_Pending, raw) == {"names": ["a", "b"]}

    def test_from_dict_strips_and_builds_the_same(self) -> None:
        """``from_dict(resolve())`` builds what ``build()`` builds."""
        raw = confarg.merge(_Pending, argv=["--names+", "a", "--count", "${len(names)}"], env={})
        assert confarg.from_dict(_Pending, confarg.resolve(_Pending, raw)) == confarg.build(_Pending, raw)

    def test_a_union_of_a_list_and_a_dict_reads_the_list(self) -> None:
        """Only the list variant takes a list op, and construction builds it there."""
        result = confarg.load(_Pending, argv=["--either+", "1", "2", "3", "--count", "${len(either)}"], env={})
        assert (result.either, result.count) == ([1, 2, 3], 3)

    def test_an_item_appended_has_its_index_as_key(self) -> None:
        """``${key(.)}`` is the appended list's index, not refused as held by a pending op."""
        raw = {"nested": {ListOp.APPEND: [["${str(key(.))}"]]}}
        assert confarg.build(_Pending, raw).nested == [["0"]]

    def test_an_index_delete_with_nothing_below_is_still_refused(self) -> None:
        """An index names a position nothing below gives: construction's refusal, unchanged."""
        with pytest.raises(confarg.exceptions.TypeCoercionError, match=r"requires a base list"):
            confarg.build(_Pending, {"names": {ListOp.DELETE: [0]}})

    def test_a_scalar_append_of_an_expression_is_one_item(self) -> None:
        """A list the expression resolves to is the one item, as over a base (Q3)."""
        raw = {"other": ["x", "y"], "nested": {ListOp.APPEND: "${other}"}}
        assert confarg.build(_Pending, raw).nested == [["x", "y"]]

    def test_a_scalar_append_of_an_expression_over_a_base_is_one_item(self) -> None:
        """The merge appends it as one item over a lower file's list too."""
        raw: MergeDict = {"other": ["x", "y"], "nested": [["z"]]}
        over: MergeDict = {"nested": {ListOp.APPEND: "${other}"}}
        assert confarg.build(_Pending, _deep_merge(raw, over)).nested == [["z"], ["x", "y"]]

    def test_a_read_of_an_op_left_pending_is_refused(self) -> None:
        """At an ``Any`` no type says the op makes a list: a read is refused, never the op dict."""
        raw = {"anything": {ListOp.APPEND: [1, 2, 3]}, "count": "${len(anything)}"}
        with pytest.raises(confarg.exceptions.MissingReferenceError, match=r"anything.*list op"):
            confarg.resolve(_Pending, raw)


@dataclasses.dataclass
class _Bug266A:
    a: int = 0


class TestAMixedRootBuildsFromRootOrFields:
    """``build()`` reads a mixed root's whole value from ``__root__``, or its struct from its fields (BUG-266)."""

    def test_the_whole_value(self) -> None:
        """``__root__`` holds the value of a variant that is no struct."""
        assert confarg.build(int | _Bug266A, {"__root__": 5}) == 5
        assert confarg.build(int | _Bug266A, {"a": 3}) == _Bug266A(a=3)

    @pytest.mark.parametrize("entry", [confarg.build, confarg.from_dict], ids=["build", "from_dict"])
    def test_both_are_refused(self, entry: Any) -> None:
        """No flag or variable leaves both; a dict that holds them says nothing of which was written last."""
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            entry(int | _Bug266A, {"__root__": 5, "a": 3})
        assert str(exc_info.value) == (
            "Cannot build int | _Bug266A at the root from the key(s) ['a']:"
            " '__root__' sets its whole value, so no key can be set beside it."
        )


class TestARootSetWholeReadsNoKeyBesideItsRoot:
    """``build()`` refuses a key beside ``__root__`` at a root that is no struct, as at a mixed one."""

    @pytest.mark.parametrize(
        ("target", "data", "spelled"),
        [
            pytest.param(int, {"__root__": 5, "port": 1}, "int", id="beside"),
            pytest.param(int, {"port": 1}, "int", id="alone"),
            pytest.param(list[int], {"__root__": [1], "port": 1}, "list[int]", id="list"),
        ],
    )
    def test_the_key_is_refused(self, target: Any, data: dict[str, Any], spelled: str) -> None:
        """Nothing reads the key, so a file that holds it says something no value carries."""
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            confarg.build(target, data)
        assert str(exc_info.value) == (
            f"Cannot build {spelled} at the root from the key(s) ['port']:"
            " '__root__' sets its whole value, so no key can be set beside it."
        )

    def test_the_locals_stand_beside_it(self) -> None:
        """The locals namespace is no key of the value."""
        assert confarg.build(int, {"__root__": "${locals.n}", "locals": {"n": 5}}) == 5


class TestAnOpAtTheTopOfARootSetWholeIsRefused:
    """An op at the top of a root set whole, or of a mixed one, is refused, pointing at ``__root__`` (BUG-287).

    The top of a configuration is a mapping, not the root's value, so the op names no list.
    """

    @pytest.mark.parametrize(
        "entry",
        [confarg.build, confarg.resolve, confarg.from_dict],
        ids=["build", "resolve", "from_dict"],
    )
    @pytest.mark.parametrize(
        ("target", "data", "spelled"),
        [
            pytest.param(list[int], {ListOp.APPEND: [3]}, "list[int]", id="alone"),
            pytest.param(list[int], {"__root__": [5], ListOp.APPEND: [3]}, "list[int]", id="beside-the-value"),
            pytest.param(list[int] | _Bug266A, {ListOp.APPEND: [3]}, "list[int] | _Bug266A", id="mixed"),
        ],
    )
    def test_the_op_is_refused(self, entry: Any, target: Any, data: dict[Any, Any], spelled: str) -> None:
        """The refusal names the op and the spelling that applies it to the root's value."""
        with pytest.raises(confarg.exceptions.TypeCoercionError) as exc_info:
            entry(target, data)
        assert str(exc_info.value) == (
            f"Cannot build {spelled} at the root from the op(s) ['__append__']:"
            " the root's value is held under '__root__', so an op on it is written there"
            " ('__root__: {__append__: ...}')."
        )

    @pytest.mark.parametrize("target", [list[int], list[int] | _Bug266A], ids=["list", "mixed"])
    def test_a_root_file_holding_one_is_refused(self, tmp_path: Path, target: Any) -> None:
        """The file a user writes meets the refusal, and ``__root__: {__append__: [1]}`` builds."""
        (tmp_path / "top.yaml").write_text("__append__: [1]\n")
        (tmp_path / "under.yaml").write_text("__root__: {__append__: [1]}\n")
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="from the op"):
            confarg.load(target, files=[str(tmp_path / "top.yaml")], argv=[], env={})
        assert confarg.load(target, files=[str(tmp_path / "under.yaml")], argv=[], env={}) == [1]

    @pytest.mark.parametrize("target", [list[int], list[int] | _Bug266A], ids=["list", "mixed"])
    @pytest.mark.parametrize(
        "order",
        [("op.yaml", "whole.yaml"), ("whole.yaml", "op.yaml")],
        ids=["op-then-whole", "whole-then-op"],
    )
    def test_a_whole_value_in_another_layer_drops_no_op(
        self,
        tmp_path: Path,
        target: Any,
        order: tuple[str, str],
    ) -> None:
        """A whole value set in a higher layer leaves the op beside it, at a mixed root as at a list one."""
        (tmp_path / "op.yaml").write_text("__append__: [3]\n")
        (tmp_path / "whole.yaml").write_text("__root__: [5]\n")
        with pytest.raises(confarg.exceptions.TypeCoercionError, match="from the op"):
            confarg.load(target, files=[str(tmp_path / name) for name in order], argv=[], env={})


@dataclasses.dataclass
class _Bug284:
    client: Any = None
    other: Any = None
    name: str = "app"
    label: str = ""


class TestBuildKeepsTheObjectsItIsHanded:
    """An expression anywhere in the data copies none of the objects ``build()`` is handed (BUG-284)."""

    def test_an_object_is_the_callers_own(self) -> None:
        """With an expression or without, an ``Any`` field holds the object handed in."""
        client = object()
        assert confarg.build(_Bug284, {"client": client}).client is client
        assert confarg.build(_Bug284, {"client": client, "label": "${name}"}).client is client

    def test_a_reference_reads_the_object_built(self) -> None:
        """``${client}`` reads what the field is built as, the object handed in."""
        client = object()
        built = confarg.build(_Bug284, {"client": client, "other": "${client}"})
        assert built.client is client
        assert built.other is client

    def test_an_object_copy_refuses_builds(self) -> None:
        """A lock, which ``copy.deepcopy`` refuses, is handed on as it is."""
        lock = threading.Lock()
        built = confarg.build(_Bug284, {"client": lock, "label": "${name}"})
        assert built == _Bug284(client=lock, label="app")

    def test_resolve_shares_what_no_expression_is_written_in(self) -> None:
        """``resolve()`` returns a new dict holding the caller's own parts where nothing resolved."""
        db = {"host": "h"}
        data = {"client": {"db": db}, "label": "${name}"}
        resolved = confarg.resolve(_Bug284, data)
        assert resolved["client"] is data["client"]
        assert resolved is not data


# ---------------------------------------------------------------------------
# check()
# ---------------------------------------------------------------------------

#: The classes whose constructor ran.
_CHECK_CALLS: list[str] = []


@dataclasses.dataclass
class _CheckDb:
    host: str
    port: int

    def __post_init__(self) -> None:
        _CHECK_CALLS.append("Db")


@dataclasses.dataclass
class _CheckApp:
    db: _CheckDb
    epochs: int = 1


@dataclasses.dataclass
class _Validated:
    b: int

    def __post_init__(self) -> None:
        if self.b < 0:
            msg = "b must be >= 0"
            raise ValueError(msg)


class TestCheck:
    """``check()`` finds what ``build()`` would refuse before a constructor runs, building nothing."""

    def test_a_valid_configuration_builds_nothing(self) -> None:
        """No constructor runs, and nothing is returned."""
        _CHECK_CALLS.clear()
        assert confarg.check(_CheckApp, {"db": {"host": "h", "port": 1}}) is None
        assert _CHECK_CALLS == []

    def test_it_raises_what_build_raises(self) -> None:
        """Every error, grouped as ``build()`` groups them."""
        data = {"db": {"host": "h"}, "epochs": "y"}
        with pytest.raises(ConfargErrorGroup) as checked:
            confarg.check(_CheckApp, data)
        with pytest.raises(ConfargErrorGroup) as built:
            confarg.build(_CheckApp, data)
        assert str(checked.value) == str(built.value)

    def test_a_constructors_refusal_is_beyond_it(self) -> None:
        """``check()`` accepts what only a constructor refuses: no constructor runs."""
        assert confarg.check(_Validated, {"b": -1}) is None


class _Pt(NamedTuple):
    x: int = 1
    y: int = 2


@dataclasses.dataclass(frozen=True)
class _Member:
    x: int = 0
    y: int = 0


@dataclasses.dataclass
class _HoldsAMadeDict:
    d: dict[str, int] = dataclasses.field(default_factory=lambda: {"x": 1, "z": 3})
    pt: _Pt = _Pt(5, 6)  # noqa: RUF009  # an immutable default that disagrees with the class's
    items: list[_Member] = dataclasses.field(default_factory=lambda: [_Member(1, 2), _Member(3, 4)])
    dicts: list[dict[str, int]] = dataclasses.field(default_factory=lambda: [{"x": 1, "z": 3}])
    pair: tuple[_Member | None, _Member] = (_Member(1, 2), _Member(3, 4))
    by_int: dict[int, _Member] = dataclasses.field(default_factory=lambda: {1: _Member(1, 2)})


class TestADeleteThatMetADefaultReadsBack:
    """``resolve()`` keeps a delete that removed a key or a position of a laid default (FEAT-38)."""

    @pytest.mark.parametrize(
        ("argv", "field", "expected"),
        [
            (["--d.x-"], "d", {"z": 3}),
            (["--pt.x-"], "pt", _Pt(1, 6)),
            (["--items.0.x-"], "items", [_Member(0, 2), _Member(3, 4)]),
            (["--dicts.0.x-"], "dicts", [{"z": 3}]),
            (["--pair.0.x-"], "pair", (_Member(0, 2), _Member(3, 4))),
            (["--pair.1.x-", "--pair.0-"], "pair", (None, _Member(0, 4))),
            (["--by_int.1.x-"], "by_int", {1: _Member(0, 2)}),
        ],
        ids=[
            "dict-key",
            "fixed-length-position",
            "below-a-list-item",
            "below-a-list-items-dict",
            "below-a-position",
            "below-a-position-beside-an-unset-one",
            "below-an-int-key",
        ],
    )
    def test_from_dict_and_a_reload_build_what_build_built(
        self,
        tmp_path: Path,
        argv: list[str],
        field: str,
        expected: Any,
    ) -> None:
        """Without it, the default's ``x`` would come back in the read-back."""
        merged = confarg.merge(_HoldsAMadeDict, argv=argv, env={})
        resolved = confarg.resolve(_HoldsAMadeDict, merged)
        assert getattr(confarg.build(_HoldsAMadeDict, merged), field) == expected
        assert getattr(confarg.from_dict(_HoldsAMadeDict, resolved), field) == expected
        saved = tmp_path / "saved.yaml"
        confarg.dump_file(resolved, saved)
        assert getattr(confarg.load(_HoldsAMadeDict, argv=["--config", str(saved)], env={}), field) == expected

    def test_a_delete_below_an_index_the_default_lacks_is_refused(self) -> None:
        """As over a file's list of two: it names a position that is not there."""
        with pytest.raises(ConfargError, match=r"Cannot patch list 'items' at index 5: the list has 2 element"):
            confarg.load(_HoldsAMadeDict, argv=["--items.5.x-"], env={})

    def test_the_kept_delete_is_spelled_as_a_file_writes_it(self) -> None:
        """The delete stands beside the keys left, as ``{__unset__: true}`` in a saved file."""
        resolved = confarg.resolve(_HoldsAMadeDict, confarg.merge(_HoldsAMadeDict, argv=["--d.x-"], env={}))
        assert resolved == {"d": {"z": 3, "x": DICT_DELETE}}


@dataclasses.dataclass
class _HoldsSets:
    tags: set[str] = dataclasses.field(default_factory=lambda: {"a", "b", "c"})
    frozen: frozenset[int] = frozenset({1, 2})
    by: dict[str, set[str]] = dataclasses.field(default_factory=lambda: {"k": {"a", "b"}, "l": {"c"}})
    empty: set[str] = dataclasses.field(default_factory=set)


class TestASetDefaultHasNoPosition:
    """A set's order changes from run to run, so no patch names a position of a set default."""

    @pytest.mark.parametrize(
        ("argv", "where"),
        [
            (["--tags.0-"], r"'tags': its default is a set.*\[0\]"),
            (["--tags.0", "z"], r"'tags': its default is a set.*\[0\]"),
            (["--tags+", "d", "--tags.-1-"], r"'tags': its default is a set.*\[-1\]"),
            (["--frozen.1-"], r"'frozen': its default is a set.*\[1\]"),
            (["--by.k.0-"], r"'by\.k': its default is a set.*\[0\]"),
        ],
        ids=["delete", "patch", "delete-after-an-append", "frozenset", "below-a-dict"],
    )
    def test_a_position_is_refused(self, argv: list[str], where: str) -> None:
        """Laid as a list, it would remove whichever element the run's hash seed puts there."""
        with pytest.raises(TypeCoercionError, match=where):
            confarg.load(_HoldsSets, argv=argv, env={})

    def test_an_append_adds_to_it(self) -> None:
        """An append names no position."""
        built = confarg.load(_HoldsSets, argv=["--tags+", "d", "--by.k+", "z"], env={})
        assert built.tags == {"a", "b", "c", "d"}
        assert built.by == {"k": {"a", "b", "z"}, "l": {"c"}}

    def test_a_list_a_source_wrote_has_positions(self, tmp_path: Path) -> None:
        """A file's list, and the index keys that spell one over an empty default, are in the order written."""
        base = tmp_path / "base.yaml"
        base.write_text("tags: [x, y]\n")
        built = confarg.load(_HoldsSets, argv=["--config", str(base), "--tags.0-", "--empty.0", "e"], env={})
        assert (built.tags, built.empty) == ({"y"}, {"e"})

    def test_a_patch_over_its_own_list_reads_that_list(self) -> None:
        """A list written whole below the patch replaces the set, so its positions are the source's."""
        built = confarg.load(_HoldsSets, argv=["--by.k", "x", "y", "--by.k+", "z", "--by.k.0-"], env={})
        assert built.by["k"] == {"y", "z"}

    def test_a_delete_list_that_is_none_is_refused_as_over_a_list(self, tmp_path: Path) -> None:
        """A file's ``__delete__: 5`` is the merge's to refuse."""
        base = tmp_path / "base.yaml"
        base.write_text("tags: {__delete__: 5}\n")
        with pytest.raises(TypeCoercionError, match="must hold a list of indices"):
            confarg.load(_HoldsSets, argv=["--config", str(base)], env={})

    def test_a_patched_neighbour_leaves_a_plain_list(self, tmp_path: Path) -> None:
        """``resolve()`` returns plain lists for the sets beside a patched entry, which every writer takes."""
        resolved = confarg.resolve(_HoldsSets, confarg.merge(_HoldsSets, argv=["--by.k+", "z"], env={}))
        assert {type(v) for v in resolved["by"].values()} == {list}
        confarg.dump_file(resolved, tmp_path / "saved.yaml")


class _RefColorOfASet(enum.Enum):
    RED = "red"
    BLUE = "blue"


@dataclasses.dataclass(frozen=True)
class _SetItem:
    x: int = 0
    y: int = 0


@dataclasses.dataclass
class _ReadsSets:
    tags: set[str] = dataclasses.field(default_factory=lambda: {"a", "b", "c"})
    frozen: frozenset[int] = frozenset({1, 2})
    by: dict[str, set[str]] = dataclasses.field(default_factory=lambda: {"k": {"a", "b"}, "l": {"c"}})
    empty: set[str] = dataclasses.field(default_factory=set)
    items: set[_SetItem] = dataclasses.field(default_factory=lambda: {_SetItem(1, 1)})
    colors: set[_RefColorOfASet] = dataclasses.field(default_factory=lambda: set(_RefColorOfASet))
    copy: list[str] = dataclasses.field(default_factory=list)
    i: int = 0
    s: str = "d"
    m: Any = None


class TestAReferenceNamesNoPositionOfASetDefault:
    """A set's order changes from run to run, so a reference to a position would read another element (BUG-374)."""

    @pytest.mark.parametrize(
        ("argv", "where"),
        [
            (["--m", "${tags[0]}"], "tags"),
            (["--m", "x${tags[-1]}"], "tags"),
            (["--m", "${tags[i]}"], "tags"),
            (["--m", "${frozen[1]}"], "frozen"),
            (["--m", "${by.k[0]}"], r"by\.k"),
            (["--m", "${items[0].x}"], "items"),
            (["--m", "${tags[0]}", "--tags+", "d"], "tags"),
            (["--m", "${tags[0]}", "--tags+", "${s}"], "tags"),
            (["--m", "${by.k[0]}", "--by.k+", "z"], r"by\.k"),
            (["--m", "${colors[0]}", "--colors+", "RED"], "colors"),
            (["--m", "${copy[0]}", "--copy", "${tags}"], "copy"),
        ],
        ids=[
            "whole",
            "interpolated",
            "computed",
            "frozenset",
            "below-a-dict",
            "a-member",
            "after-an-append",
            "after-an-appended-expression",
            "after-an-append-below-a-dict",
            "of-enums-after-an-append",
            "through-a-copy",
        ],
    )
    def test_a_position_is_refused(self, argv: list[str], where: str) -> None:
        """Laid as a list, it would read whichever element the run's hash seed puts there."""
        with pytest.raises(MissingReferenceError, match=rf"'{where}' holds .* a set default"):
            confarg.load(_ReadsSets, argv=argv, env={})

    def test_a_position_of_a_computed_value_is_refused(self) -> None:
        """A subscript of no config path indexes the same items."""
        with pytest.raises(MissingReferenceError, match="a set default"):
            confarg.load(_ReadsSets, argv=["--m", "${(tags if i == 0 else copy)[0]}"], env={})

    def test_the_whole_set_is_read(self) -> None:
        """A reference to the set names no position, and leaves a plain list."""
        built = confarg.load(_ReadsSets, argv=["--m", "${tags}", "--i", "${len(tags)}"], env={})
        assert type(built.m) is list
        assert (len(built.m), set(built.m), built.i, built.tags) == (3, {"a", "b", "c"}, 3, {"a", "b", "c"})

    def test_a_resolved_dict_holds_plain_lists(self) -> None:
        """What marks a set default's items is not written out."""
        merged = confarg.merge(_ReadsSets, argv=["--m", "${tags}", "--tags+", "d", "--by.k+", "z"], env={})
        resolved = confarg.resolve(_ReadsSets, merged)
        assert [type(v) for v in (resolved["m"], resolved["tags"], resolved["by"]["k"])] == [list, list, list]

    def test_a_list_a_source_wrote_has_positions(self) -> None:
        """A list written at a set field, or spelled over an empty set, is in the order written."""
        argv = ["--tags", "z", "y", "--empty+", "e", "--by.k", "w", "--m", "${tags[0]}${empty[0]}${by.k[0]}"]
        assert confarg.load(_ReadsSets, argv=argv, env={}).m == "zew"

    def test_an_appended_item_reads_its_own_members(self, tmp_path: Path) -> None:
        """A relative reference names no position, though its path crosses the item's own."""
        base = tmp_path / "base.yaml"
        base.write_text("items: {__append__: [{x: 5, y: '${.x}'}]}\n")
        built = confarg.load(_ReadsSets, argv=["--config", str(base)], env={})
        assert built.items == {_SetItem(1, 1), _SetItem(5, 5)}


_MADE = iter(range(10**9))
_BUILT_DBS: list[str] = []


@dataclasses.dataclass
class _MadeInner:
    run_id: int = dataclasses.field(default_factory=lambda: next(_MADE))


@dataclasses.dataclass
class _MadeOuter:
    inner: _MadeInner
    log: str = ""


@dataclasses.dataclass
class _Db:
    host: str = "h"

    def __post_init__(self) -> None:
        _BUILT_DBS.append(self.host)


@dataclasses.dataclass
class _App:
    db: _Db = dataclasses.field(default_factory=_Db)
    port: int = 0


_FACTORY_CALLS: list[str] = []


def _made_db() -> _Db:
    _FACTORY_CALLS.append("db")
    return _Db()


def _made_dbs() -> list[_Db]:
    _FACTORY_CALLS.append("dbs")
    return [_Db()]


def _made_dict() -> dict[str, int]:
    _FACTORY_CALLS.append("d")
    return {"z": 1}


@dataclasses.dataclass
class _Unlaid:
    """Factories whose values hold a struct instance, which the layer makes but does not lay."""

    one: Any = dataclasses.field(default_factory=_made_db)
    many: list[_Db] = dataclasses.field(default_factory=_made_dbs)


@dataclasses.dataclass
class _MaybeDb:
    db: _Db | None = dataclasses.field(default_factory=_Db)
    port: int = 0


@dataclasses.dataclass
class _MadeDict:
    d: dict[str, int] = dataclasses.field(default_factory=_made_dict)


class TestAMadeDefaultIsMadeOnce:
    """The layer calls a ``default_factory`` once, and the field holds what it made (FEAT-38)."""

    def test_a_made_default_it_does_not_lay_is_made_once(self) -> None:
        """A value holding a struct instance is not laid, and construction takes it rather than make another."""
        _FACTORY_CALLS.clear()
        _BUILT_DBS.clear()
        built = confarg.load(_Unlaid, argv=[], env={})
        assert _FACTORY_CALLS == ["db", "dbs"]
        assert _BUILT_DBS == ["h", "h"]
        assert built.one == _Db()
        assert built.many == [_Db()]

    def test_a_field_dropped_for_its_unmet_delete_is_made_once(self) -> None:
        """``--d.q-`` deletes nothing, so the field reads as untouched: its factory is still called once."""
        _FACTORY_CALLS.clear()
        assert confarg.load(_MadeDict, argv=["--d.q-"], env={}).d == {"z": 1}
        assert _FACTORY_CALLS == ["d"]

    @pytest.mark.parametrize("target", [_App, _MaybeDb])
    def test_a_struct_factory_runs_once_before_the_dry_pass(self, target: type[_App] | type[_MaybeDb]) -> None:
        """Its instance is laid, so ``field(default_factory=Db)`` runs before every error is found, once (FEAT-39)."""
        _BUILT_DBS.clear()
        with pytest.raises(ConfargError):
            confarg.load(target, argv=["--port", "x"], env={})
        assert _BUILT_DBS == ["h"]
        _BUILT_DBS.clear()
        db = confarg.load(target, argv=[], env={}).db
        assert db is not None
        assert db.host == "h"
        assert _BUILT_DBS == ["h"]

    def test_a_reference_reads_the_object_the_field_holds(self) -> None:
        """A factory giving a new value on each call is read and built as one value."""
        made = iter(range(100))

        @dataclasses.dataclass
        class _Run:
            run_id: int = dataclasses.field(default_factory=lambda: next(made))
            log: str = ""

        run = confarg.load(_Run, argv=["--log", "${run_id}.log"], env={})
        assert run.log == f"{run.run_id}.log"
        assert next(made) == 1  # one call in all

    def test_a_struct_built_from_nothing_holds_what_was_read(self) -> None:
        """Below a field built from ``{}``, a made default is taken whole too."""
        run = confarg.load(_MadeOuter, argv=["--log", "id-${inner.run_id}"], env={})
        assert run.log == f"id-{run.inner.run_id}"


@dataclasses.dataclass
class _MadeA:
    x: int
    n: int = dataclasses.field(default_factory=lambda: 7)


@dataclasses.dataclass
class _MadeB:
    x: str
    n: str = dataclasses.field(default_factory=lambda: "z")


@dataclasses.dataclass
class _NeedsN:
    x: int
    n: int


@dataclasses.dataclass
class _HoldsMade:
    x: int
    inner: _MadeInner


@dataclasses.dataclass
class _NeedsAnInner:
    x: int
    inner: dict[str, int]


@dataclasses.dataclass
class _MadeUnions:
    """Unions whose variant the keys written pick, a made default standing at a key another variant holds."""

    by_value: _MadeA | _MadeB | None = None
    by_need: _MadeA | _NeedsN | None = None
    by_struct: _HoldsMade | _NeedsAnInner | None = None
    log: str = ""


class TestAMadeDefaultIsNoKeyWritten:
    """A union's struct match reads the keys the sources wrote, not the made defaults laid beside them."""

    @pytest.mark.parametrize(
        ("argv", "field", "expected"),
        [
            (["--by_value.x", "1"], "by_value", _MadeA(1)),
            (["--by_value.x", "a"], "by_value", _MadeB("a")),
            (["--by_need.x", "1"], "by_need", _MadeA(1)),
            (["--by_need.x", "1", "--by_need.n", "2"], "by_need", None),
        ],
        ids=["value-first", "value-second", "needed-by-the-other", "written"],
    )
    def test_the_variant_is_the_one_the_written_keys_pick(self, argv: list[str], field: str, expected: Any) -> None:
        """``--u.x 1`` builds the variant whose default was laid; ``n`` counts only where a source wrote it."""
        if expected is None:
            with pytest.raises(AmbiguousUnionError):
                confarg.load(_MadeUnions, argv=argv, env={})
            return
        assert getattr(confarg.load(_MadeUnions, argv=argv, env={}), field) == expected

    def test_a_struct_built_from_nothing_is_no_key_written(self) -> None:
        """Nor is a field laid from ``{}`` for the made defaults below it; a reference reads what it holds."""
        run = confarg.load(_MadeUnions, argv=["--by_struct.x", "1", "--log", "id-${by_struct.inner.run_id}"], env={})
        assert isinstance(run.by_struct, _HoldsMade)
        assert run.log == f"id-{run.by_struct.inner.run_id}"


@dataclasses.dataclass
class _DeletedInner:
    v: int = 0


@dataclasses.dataclass
class _DictOrStructField:
    d: dict[str, int] | _DeletedInner


@dataclasses.dataclass
class _DeletedA:
    x: int


@dataclasses.dataclass
class _DeletedMadeB:
    x: int
    y: list[int] = dataclasses.field(default_factory=lambda: _FACTORY_CALLS.append("y") or [9])


@dataclasses.dataclass
class _StructUnionField:
    s: _DeletedA | _DeletedMadeB


class TestAKeyDeleteAtAUnionReadsBack:
    """The delete deciding a union's variant is kept for ``build()``, ``resolve()`` and ``from_dict()`` (BUG-371)."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [("d: {a: 1}\n", {}), ("d: {a: 1, v: 2}\n", {"v": 2}), ("d: {v: 1}\n", _DeletedInner())],
        ids=["emptied", "left-a-field-name", "struct-below"],
    )
    def test_from_dict_builds_what_build_built(self, tmp_path: Path, text: str, expected: Any) -> None:
        """``resolve()`` keeps the delete the struct match counted: ``{}`` alone would read as the struct."""
        base = tmp_path / "base.yaml"
        base.write_text(text)
        key = "v" if "v: 1}" in text else "a"
        merged = confarg.merge(_DictOrStructField, argv=["--config", str(base), f"--d.{key}-"], env={})
        resolved = confarg.resolve(_DictOrStructField, merged)
        assert confarg.build(_DictOrStructField, merged).d == expected
        assert confarg.from_dict(_DictOrStructField, resolved).d == expected
        assert confarg.build(_DictOrStructField, resolved).d == expected
        assert type(confarg.from_dict(_DictOrStructField, resolved).d) is type(expected)

    def test_a_counted_delete_makes_the_default_once(self, tmp_path: Path) -> None:
        """``--s.y-`` keeps ``_DeletedMadeB``, whose ``y`` factory the layer calls and construction takes."""
        base = tmp_path / "base.yaml"
        base.write_text("s: {x: 1, y: [2]}\n")
        _FACTORY_CALLS.clear()
        built = confarg.load(_StructUnionField, argv=["--config", str(base), "--s.y-"], env={}).s
        assert _FACTORY_CALLS == ["y"]
        assert built == _DeletedMadeB(1)

    def test_the_merge_keeps_the_delete_it_met(self, tmp_path: Path) -> None:
        """At a union with a dict variant the merge keeps a met delete, as at a lone dict."""
        base = tmp_path / "base.yaml"
        base.write_text("d: {a: 1}\n")
        merged = confarg.merge(_DictOrStructField, argv=["--config", str(base), "--d.a-"], env={})
        assert merged == {"d": {"a": merged["d"]["a"]}}
        assert type(merged["d"]["a"]).__name__ == "_DeleteSentinel"

    def test_a_reference_below_reads_the_variant_built(self, tmp_path: Path) -> None:
        """``${d.v}`` misses under the dict the delete left: no struct default is laid there."""

        @dataclasses.dataclass
        class _Reads:
            d: dict[str, int] | _DeletedInner
            n: int = 0

        base = tmp_path / "base.yaml"
        base.write_text("d: {a: 1}\nn: ${d.v}\n")
        with pytest.raises(ConfargError, match=r"d\.v"):
            confarg.load(_Reads, argv=["--config", str(base), "--d.a-"], env={})


class _RefColor(enum.Enum):
    RED = "red"


class _RefOne(enum.Enum):
    ONE = 1


class _RefSwapped(enum.Enum):
    """Each member's value is the other's name."""

    A = "B"
    B = "A"


class _RefListed(enum.Enum):
    A = [1, 2]  # noqa: RUF012  # an unhashable value, which no dict holds as a key


@dataclasses.dataclass(frozen=True)
class _RefSub:
    p: int = 0
    name: Any = ""


class _RefPair(NamedTuple):
    l: _RefSub = _RefSub()  # noqa: E741  # the field names spell the positions read, l and r
    r: _RefSub = _RefSub()


class _RefReq(NamedTuple):
    x: int
    y: int


@dataclasses.dataclass
class _RefsByMeaning:
    pt: _Pt = _Pt(5, 6)  # noqa: RUF009  # an immutable default that disagrees with the class's
    t: tuple[int, int] = (5, 6)
    pair: _RefPair = _RefPair(_RefSub(7), _RefSub(8))  # noqa: RUF009  # a namedtuple of struct instances
    tr: tuple[_RefSub | None, _RefSub] = (_RefSub(1), _RefSub(2))  # a fixed tuple of instances
    d: dict[_RefColor, int] = dataclasses.field(default_factory=lambda: {_RefColor.RED: 1})
    e: dict[_RefColor, int] = dataclasses.field(default_factory=dict)
    p: dict[Path, int] = dataclasses.field(default_factory=lambda: {Path("a/b"): 1})
    k: int = 4
    m: Any = 0
    s: str = ""


class TestAReferenceReadsAKeyByWhatItMeans:
    """A segment reaches the key the type reads it as, whatever spelled the key in the data (BUG-372)."""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--m", "${tr[-1].p}", "--tr.0-"], 2),
            (["--m", "${pair.r.p}"], 8),
            (["--m", "${pair[1].p}", "--pair.l.p", "3"], 8),
            (["--m", "${pair[-1]['p']}", "--pair.r.name", "z"], 8),
            (["--m", "${d.RED}"], 1),
            (["--m", "${d.red}"], 1),
            (["--m", "${e.red}", "--e.RED", "2"], 2),
            (["--m", "${e.RED}", "--e.red", "2"], 2),
            (["--m", "${p['a/b']}", "--p.c", "2"], 1),
        ],
        ids=[
            "fixed-tuple-keyed",
            "namedtuple-of-structs",
            "namedtuple-of-structs-keyed",
            "namedtuple-of-structs-negative",
            "enum-key-default",
            "enum-key-default-by-value",
            "enum-key-by-value",
            "enum-key-by-name",
            "path-key-default",
        ],
    )
    def test_a_segment_reads_the_key_it_means(self, argv: list[str], expected: Any) -> None:
        """``${e.red}`` reads the entry ``--e.RED`` wrote, as the merge reads them as one key."""
        assert confarg.load(_RefsByMeaning, argv=argv, env={}).m == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ({"pt": {"x": "${k}"}, "m": "${pt[0]}"}, 4),
            ({"pt": ["${k}", 6], "m": "${pt.x}"}, 4),
            ({"pt": {"y": "${k}"}, "m": "${pt[-1] * 2}"}, 8),
        ],
        ids=["keyed-by-name", "positional", "negative"],
    )
    def test_a_reference_waits_for_the_expression_it_reads(self, raw: dict[str, Any], expected: int) -> None:
        """The dependency graph names the position as the data holds it, so the reference reads it resolved."""
        assert confarg.build(_RefsByMeaning, raw).m == expected

    @pytest.mark.parametrize("reference", ["${n.null}", "${n.none}", "${a.null}"])
    def test_a_none_key_is_reached_too(self, reference: str) -> None:
        """A YAML ``null:`` key is the key ``None``, reached by a spelling the merge reads as it."""

        @dataclasses.dataclass
        class _NoneKeys:
            n: dict[int | None, int] = dataclasses.field(default_factory=dict)
            a: Any = None
            m: Any = 0

        assert confarg.build(_NoneKeys, {"n": {None: 4}, "a": {None: 4}, "m": reference}).m == 4

    def test_a_key_no_position_reads_still_misses(self) -> None:
        """``${pt.z}`` names no position of ``_Pt``, whatever the form, and is reported as a miss."""
        for patch in ([], ["--pt.x", "3"]):
            with pytest.raises(confarg.exceptions.MissingReferenceError, match=r"pt\.z"):
                confarg.load(_RefsByMeaning, argv=["--m", "${pt.z}", *patch], env={})


class TestAFixedLengthNodeIsReadAsItsPositions:
    """A namedtuple or fixed tuple read whole is its positional list, whatever form the data holds it in (BUG-372)."""

    @pytest.mark.parametrize("patch", [[], ["--pt.x", "3"], ["--pt.0", "3"], ["--pt.y-"]])
    def test_a_whole_read_is_the_positional_list(self, patch: list[str]) -> None:
        """``${pt}`` is ``[x, y]`` read off the built value, and so is its interpolation."""
        cfg = confarg.load(_RefsByMeaning, argv=["--m", "${pt}", "--s", "v=${pt}", *patch], env={})
        assert cfg.m == list(cfg.pt)
        assert cfg.s == f"v={list(cfg.pt)}"

    def test_a_fixed_length_node_inside_a_subtree_is_read_as_its_positions(self) -> None:
        """A subtree read whole reads each fixed-length node below it the same way."""

        @dataclasses.dataclass
        class _Holder:
            inner: _RefsByMeaning = dataclasses.field(default_factory=_RefsByMeaning)
            m: Any = 0

        cfg = confarg.load(_Holder, argv=["--m", "${inner.pair}", "--inner.pair.r.p", "9"], env={})
        assert cfg.m == [{"p": 7, "name": ""}, {"p": 9, "name": ""}]

    def test_a_node_missing_a_position_is_read_as_written(self) -> None:
        """A required position nobody set leaves no list to read: the node is read as it stands."""

        @dataclasses.dataclass
        class _Reads:
            rq: _RefReq
            m: Any = 0

        resolved = confarg.resolve(_Reads, {"rq": {"x": 1}, "m": "${rq}"})
        assert resolved["m"] == {"x": 1}


class TestKeyReadsAFixedLengthPositionByItsType:
    """``${key(.)}`` at a namedtuple position is its field name, at a fixed tuple's its index (BUG-372)."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["--pair.r.name", "${key(.)}"],
            ["--pair.1.name", "${key(.)}"],
            ["--pair.-1.name", "${key(.)}"],
            ["--pair.1.name", "${key(.)}", "--pair.l.p", "3"],
        ],
        ids=["by-name", "by-index", "by-negative-index", "keyed-by-another-flag"],
    )
    def test_a_namedtuple_position_is_its_field_name(self, argv: list[str]) -> None:
        """The spelling a source used and the form another flag left both leave ``key(.)`` at ``'r'``."""
        assert confarg.load(_RefsByMeaning, argv=argv, env={}).pair.r.name == "r"

    @pytest.mark.parametrize("patch", [[], ["--tr.0-"]], ids=["positional", "keyed"])
    def test_a_fixed_tuple_position_is_its_index(self, patch: list[str]) -> None:
        """``key(.)`` at ``tr.1`` is the int ``1``, as a list element's, keyed by a delete or not."""
        assert confarg.load(_RefsByMeaning, argv=["--tr.1.name", "${key(.)}", *patch], env={}).tr[1].name == 1


class TestADictDefaultsKeyIsLaidAsAFileWritesIt:
    """A dict default's key is laid in the form a file and the dump write it, not as the object it is (BUG-372)."""

    def test_resolve_returns_the_written_key(self) -> None:
        """``resolve()`` gives a key every writer spells, which reads back as the same build."""
        for argv in (["--d.red", "2"], ["--d.RED", "2"]):
            resolved = confarg.resolve(_RefsByMeaning, confarg.merge(_RefsByMeaning, argv=argv, env={}))
            assert resolved == {"d": {"red": 2}}
            assert confarg.from_dict(_RefsByMeaning, resolved).d == {_RefColor.RED: 2}
        resolved = confarg.resolve(_RefsByMeaning, confarg.merge(_RefsByMeaning, argv=["--p.c", "2"], env={}))
        assert resolved == {"p": {"a/b": 1, "c": 2}}

    def test_an_interpolation_writes_the_written_key(self) -> None:
        """``v=${d}`` writes the key as ``v=${e}`` does over a source that set it."""
        cfg = confarg.load(_RefsByMeaning, argv=["--s", "v=${d}"], env={})
        assert cfg.s == "v={'red': 1}"

    @pytest.mark.parametrize(
        ("kt", "default", "patch", "expected"),
        [
            (Any, {_RefColor.RED: 1}, {"x": 2}, {_RefColor.RED: 1, "x": 2}),
            (Any, {Path("a"): 1}, {"x": 2}, {Path("a"): 1, "x": 2}),
            (Any, {_RefOne.ONE: 1, 1: 2, "z": 4}, {"x": 5}, {_RefOne.ONE: 1, 1: 2, "z": 4, "x": 5}),
            (_RefSwapped, {_RefSwapped.A: 1}, {"A": 2}, {_RefSwapped.A: 2}),
            (_RefListed, {_RefListed.A: 1}, {}, {_RefListed.A: 1}),
            (_RefListed, {_RefListed.A: 1}, {"A": 2}, {_RefListed.A: 2}),
        ],
        ids=["any-enum", "any-path", "any-written-alike", "swapped", "unhashable", "unhashable-set"],
    )
    def test_a_key_its_written_form_does_not_read_back_as_stays_itself(
        self,
        kt: Any,
        default: dict[Any, int],
        patch: dict[str, int],
        expected: dict[Any, int],
    ) -> None:
        """Patching one entry leaves every other key the object the default holds."""
        holder = dataclasses.make_dataclass(
            "_Holder",
            [("d", dict[kt, int], dataclasses.field(default_factory=lambda: dict(default)))],
        )
        argv = [token for k, v in patch.items() for token in (f"--d.{k}", str(v))]
        built = cast("Any", confarg.load(holder, argv=argv, env={})).d
        assert built == expected
        assert {type(k) for k in built} == {type(k) for k in expected}

    def test_a_class_key_with_no_importable_path_keeps_the_other_entries(self) -> None:
        """A function-local class writes no path: its key stays the class, and ``${d.z}`` still reads."""

        class _Local:
            pass

        @dataclasses.dataclass
        class _Holder:
            d: dict[Any, int] = dataclasses.field(default_factory=lambda: {_Local: 1, "z": 4})
            m: int = 0

        cfg = confarg.load(_Holder, argv=["--d.x", "5", "--m", "${d.z}"], env={})
        assert cfg == _Holder({_Local: 1, "z": 4, "x": 5}, 4)

    @pytest.mark.usefixtures("leaf_registry")
    def test_a_serializer_that_raises_leaves_the_key_itself(self) -> None:
        """Laying a default asks the serializer of a key, whose failure is no reason to refuse a load."""

        def _refuses(_value: _RefSub) -> str:
            msg = "cannot write"
            raise ValueError(msg)

        confarg.register_leaf_type(_RefSub, lambda s: _RefSub(name=s), serialize=_refuses)

        @dataclasses.dataclass
        class _Holder:
            d: dict[_RefSub, int] = dataclasses.field(default_factory=lambda: {_RefSub(name="a"): 1})

        assert confarg.load(_Holder, argv=[], env={}).d == {_RefSub(name="a"): 1}


@dataclasses.dataclass
class _RefBase:
    n: int = 0


@dataclasses.dataclass
class _RefVariant(_RefBase):
    pt: _Pt = _Pt(5, 6)  # noqa: RUF009  # an immutable default that disagrees with the class's


@dataclasses.dataclass
class _RefsBelowAComputedClass:
    v: _RefBase
    cls: str = ""
    j: int = 0
    k: int = 4
    m: Any = 0


class TestAReferenceBelowAComputedClassWaitsForIt:
    """A segment only the class reads waits for the class key and for what it may reach (BUG-372)."""

    _DATA: ClassVar[dict[str, Any]] = {
        "j": "${k}",
        "cls": f"{__name__}._RefVariant",
        "v": {"class": "${cls}", "pt": {"x": "${j}", "y": 1}},
        "m": "${v.pt[0]}",
    }

    @pytest.mark.parametrize("keys", [["j", "cls", "v", "m"], ["m", "v", "cls", "j"]], ids=["last", "first"])
    def test_the_position_is_read_resolved_whatever_the_key_order(self, keys: list[str]) -> None:
        """``${v.pt[0]}`` is the value of ``v.pt.x``, never its ``${...}`` text."""
        cfg = confarg.build(_RefsBelowAComputedClass, {k: self._DATA[k] for k in keys})
        assert cfg.m == cast("_RefVariant", cfg.v).pt.x == 4

    def test_a_field_the_computed_class_lacks_is_still_a_miss(self) -> None:
        """A misspelled field beside the class key is reported missing, not as a cycle."""
        data = {**self._DATA, "v": {"class": "${cls}", "n": "${v.typo}"}, "m": 0}
        with pytest.raises(confarg.exceptions.MissingReferenceError, match=r"v\.typo"):
            confarg.build(_RefsBelowAComputedClass, data)
