# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Cross-channel differential test: one generated value, spelled on every channel, builds one object.

Hypothesis draws a typed target and a logical value for it together (``tests/_differential.py``), spells
the value on argv for each of the five front-ends, in the environment, and in each file format, and
checks five properties:

(a) every channel builds the object the logical value stands for, which ``confarg.build()`` builds too;
(b) the channels agree, a failure naming the channels that build each distinct result;
(c) ``dump()`` of that object, written in each format and loaded back, is the object;
(d) the value split across two layers, a file below and argv or the environment above, merges to it;
(e) every channel builds it too with each leaf a cast word names spelled through its cast, its value an
    interpolation: ``--f.int ${'-'}17``, ``APP_F__INT``, the file's ``{__cast__: int, __value__: ...}``.

A cell known to fail is excluded by a row of :data:`KNOWN`, which names the ticket that owns it; deleting
the row puts the cell back.

The default run is derandomized and bounded, so it costs the suite a few seconds and never changes from
one run to the next. ``CONFARG_DIFFERENTIAL_EXAMPLES=<n>`` runs a random search of *n* examples per
property instead, with the example database on, to look for new cells.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import confarg
from tests._differential import (
    ENV_PREFIX,
    FILE_FORMATS,
    REPEATED,
    SPACE,
    SPACE_ARGPARSE,
    ArgvStyle,
    ByPath,
    Case,
    Node,
    Shape,
    as_given,
    cases,
    cast_native,
    holds_none,
    instantiate,
    native,
    paths_to,
    spell_argv,
    spell_env,
    spell_file,
    values,
)
from tests._loaders import ALL_LOADERS, REPEATED_FLAG_LOADERS, SPACE_SEP_LOADERS, KnownLoader

#: Every front-end's loader, ``load_known()``'s reading its argv under a prefix, the mode the public
#: entries require: the contract suite's ``known`` loader reads it with none, for its messages.
ARGV_LOADERS = [KnownLoader(prefix="kn") if isinstance(ldr, KnownLoader) else ldr for ldr in ALL_LOADERS]

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests._loaders import ConfargLoader

# ---------------------------------------------------------------------------
# Run size
# ---------------------------------------------------------------------------

_DEEP = int(os.environ.get("CONFARG_DIFFERENTIAL_EXAMPLES", "0"))

# Each example loads one value through up to a dozen channels, so the default run is small and derandomized:
# the same examples every run, and no example database to replay a cell another run found. The deadline is
# the suite's (none, tests/conftest.py, REF-119).
_SETTINGS = (
    settings(max_examples=_DEEP, derandomize=False, suppress_health_check=[HealthCheck.too_slow])
    if _DEEP
    else settings(max_examples=25, derandomize=True)
)

# ---------------------------------------------------------------------------
# Known failures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Cell:
    """One channel's attempt at one case, what a :data:`KNOWN` predicate is asked about.

    ``channel`` is ``build``, ``argv:<front-end>``, ``env``, ``file:<format>``, ``dump:<format>`` or
    ``split:<format>+<upper channel>``.
    """

    channel: str
    case: Case

    def on(self, *prefixes: str) -> bool:
        """Whether the channel starts with one of *prefixes* (``argv``, ``argv:click``, ``split``...)."""
        return self.channel.startswith(prefixes)

    @property
    def front_end(self) -> str | None:
        """The front-end whose argv the channel reads (``vanilla``, ``click``...), alone or over a file; else None."""
        _, sep, rest = self.channel.partition("argv:")
        return rest if sep else None

    @property
    def adapter(self) -> bool:
        """Whether an adapter, not one of vanilla's entries (``load()``, ``load_known()``), reads the channel's argv."""
        return self.front_end not in (None, "vanilla", "known")

    def holds(self, test: Callable[[Node, Any], bool]) -> bool:
        """Whether some node of the case, with the value it holds there, passes *test*."""
        return any(test(node, value) for node, value, _ in self.case.walk())


# One row per excluded cell: (ticket, predicate over a Cell, why). Deleting a row re-enables its cells.
KNOWN: list[tuple[str, Callable[[Cell], bool], str]] = []


def _known(cell: Cell) -> str | None:
    """The ticket of the first :data:`KNOWN` row excluding *cell*, or None."""
    return next((ticket for ticket, predicate, _ in KNOWN if predicate(cell)), None)


# ---------------------------------------------------------------------------
# Running a channel
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    """What one channel built from one spelling, or what it raised."""

    channel: str
    spelled: Any
    result: Any = None
    error: BaseException | None = None

    def describe(self) -> str:
        """The result or the error, for a failure message."""
        if self.error is not None:
            return f"raised {type(self.error).__name__}: {self.error}"
        return repr(self.result)


def _attempt(channel: str, spelled: Any, run: Callable[[], Any]) -> Outcome:
    """Run *run* as *channel*, keeping what it builds or raises (a front-end's own exit included)."""
    try:
        return Outcome(channel, spelled, run())
    except (Exception, SystemExit) as exc:  # noqa: BLE001  # every refusal is an outcome to compare
        return Outcome(channel, spelled, error=exc)


def _style(loader: ConfargLoader) -> ArgvStyle:
    """How *loader* spells a run: space-separated where it can, argparse escaping its dash-led tokens."""
    if loader.id in {ldr.id for ldr in SPACE_SEP_LOADERS}:
        return SPACE_ARGPARSE if loader.id == "argparse" else SPACE
    assert loader.id in {ldr.id for ldr in REPEATED_FLAG_LOADERS}
    return REPEATED


def _argv_outcome(
    case: Case,
    value: dict[str, Any],
    loader: ConfargLoader,
    channel: str,
    *,
    casts: bool = False,
    **opts: Any,
) -> Outcome:
    """Load *value* spelled on *loader*'s argv, through casts with *casts*, over *opts*."""
    argv = spell_argv(case.root, value, _style(loader), casts=casts)
    return _attempt(channel, argv, lambda: loader.load(case.target, argv=argv, env={}, **opts))


def _env_outcome(case: Case, value: dict[str, Any], channel: str, *, casts: bool = False, **opts: Any) -> Outcome:
    """Load *value* spelled in the environment, through casts with *casts*, over *opts*."""
    env = spell_env(case.root, value, casts=casts)
    return _attempt(channel, env, lambda: confarg.load(case.target, argv=[], env=env, env_prefix=ENV_PREFIX, **opts))


def _write(folder: Path, fmt: str, content: str) -> Path:
    """Write *content* to a ``config.<fmt>`` in *folder*, as UTF-8 with LF line ends."""
    path = folder / f"config.{fmt}"
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def failing(case: Case, expected: Any, outcomes: list[Outcome]) -> list[Outcome]:
    """The outcomes that did not build *expected*, and that no :data:`KNOWN` row excludes."""
    return [
        o for o in outcomes if (o.error is not None or o.result != expected) and _known(Cell(o.channel, case)) is None
    ]


def _check(case: Case, expected: Any, outcomes: list[Outcome]) -> None:
    """Fail unless every outcome no :data:`KNOWN` row excludes built *expected*, naming who built what."""
    wrong = failing(case, expected, outcomes)
    if not wrong:
        return
    groups: dict[str, list[str]] = {}
    for o in outcomes:
        groups.setdefault("built the expected object" if o.result == expected else o.describe(), []).append(o.channel)
    lines = [f"{case!r}", f"expected: {expected!r}", "channels by what they built:"]
    lines += [f"  {', '.join(channels)}: {result}" for result, channels in groups.items()]
    lines += ["spellings of the failing channels:"]
    lines += [f"  {o.channel}: {o.spelled!r}" for o in wrong]
    raise AssertionError("\n".join(lines))


def channel_outcomes(case: Case, *, casts: bool = False) -> list[Outcome]:
    """(a) and (b): what ``build``, argv on each front-end, the environment and each file format build.

    With *casts*, (e): each channel spells every leaf a cast word names through its cast, and ``build`` reads
    the file's casts.
    """
    built = cast_native(case.root, case.value) if casts else as_given(case.value)
    outcomes = [_attempt("build", built, lambda: confarg.build(case.target, built))]
    outcomes += [_argv_outcome(case, case.value, ldr, f"argv:{ldr.id}", casts=casts) for ldr in ARGV_LOADERS]
    outcomes.append(_env_outcome(case, case.value, "env", casts=casts))
    with tempfile.TemporaryDirectory() as tmp:
        for fmt in FILE_FORMATS:
            if fmt == "toml" and holds_none(case.value):
                continue  # TOML has no null (docs-dev/architecture/config-files/formats.md)
            path = _write(Path(tmp), fmt, spell_file(case.value, fmt, node=case.root if casts else None))

            def load(p: Path = path) -> Any:
                return confarg.load(case.target, argv=[], files=[p])

            outcomes.append(_attempt(f"file:{fmt}", path.read_text(encoding="utf-8"), load))
    return outcomes


def dump_outcomes(case: Case) -> list[Outcome]:
    """(c): what ``dump()`` of the object builds back, and what each file ``dump_file()`` writes loads as."""
    obj = instantiate(case.root, case.value)
    dumped = _attempt("dump", None, lambda: confarg.dump(obj))
    outcomes = [dumped]
    if dumped.error is None:
        outcomes[0] = _attempt("dump", dumped.result, lambda: confarg.build(case.target, dumped.result))
    with tempfile.TemporaryDirectory() as tmp:
        for fmt in FILE_FORMATS:
            if fmt == "toml" and holds_none(dumped.result):
                continue  # dump_file refuses a None in TOML, which has no null (its docstring)
            path = Path(tmp) / f"dumped.{fmt}"

            def reload(p: Path = path) -> Any:
                confarg.dump_file(obj, p)
                return confarg.load(case.target, argv=[], files=[p])

            outcomes.append(_attempt(f"dump:{fmt}", path, reload))
    return outcomes


def _replaces(node: Node, value: Any, upper: str) -> bool:
    """Whether *upper*'s spelling of *value* replaces whatever a lower file holds at *node*, not patches it.

    A leaf, a fixed-arity value and a none word replace; a collection flag replaces its list
    (examples/12_collections), a JSON variable its whole value; a dict's keys, a struct's fields and a list
    of structs spelled by index patch what lies below.
    """
    shape = node.shape
    if shape is Shape.OPTIONAL:
        return value is None or _replaces(node.children[0], value, upper)
    if shape is Shape.SEQ:
        return upper == "env" or node.children[0].shape is Shape.LEAF
    return shape in (Shape.LEAF, Shape.FIXED)


_PARTED = (Shape.STRUCT, Shape.MAP, Shape.WHOLE_MAP)


def _split(
    data: st.DataObject,
    node: Node,
    value: dict[Any, Any],
    upper: str,
    path: str = "",
) -> tuple[dict[Any, Any], dict[Any, Any]]:
    """Draw how the struct or map *value*'s entries part between a lower and an upper layer.

    Each field or key goes whole to one layer, or, when it is itself a non-empty struct or map, is parted the
    same way between both, a layer holding nothing of it left without it. One the upper layer replaces may
    also hold a decoy below, a value of its own the upper one overrides. A class key's decoy is spelled by
    another path to its class where there is one, so two paths to one class meet as one key across the layers
    (docs-dev/architecture/design-decisions/a-dict-keyed-by-classes-is-set-whole.md).
    """
    # A dict keyed by classes is one JSON value on either channel, whose items merge into what lies below as a
    # JSON variable's do: "env" is _replaces' spelling of that, for every entry below it.
    if node.shape is Shape.WHOLE_MAP:
        upper = "env"
    lower: dict[Any, Any] = {}
    higher: dict[Any, Any] = {}
    for key, child, item in _entries(node, value):
        label = f"{path}{native(key)}"
        choices = ["lower", "upper"]
        if child.shape in _PARTED and item:
            choices.append("both")
        if _replaces(child, item, upper):
            choices.append("decoy")
        where = data.draw(st.sampled_from(choices), label=label)
        if where == "lower":
            lower[key] = item
        elif where == "upper":
            higher[key] = item
        elif where == "both":
            below, above = _split(data, child, item, upper, f"{label}.")
            if below:
                lower[key] = below
            if above:
                higher[key] = above
        else:
            lower[_decoy_key(data, key, label)] = data.draw(values(child), label=f"decoy {label}")
            higher[key] = item
    return lower, higher


def _entries(node: Node, value: dict[Any, Any]) -> list[tuple[Any, Node, Any]]:
    """The struct or map *value*'s entries: each field name or key, the node it holds, and its value there.

    A TypedDict's absent key is no entry, so neither layer holds it.
    """
    if node.shape is Shape.STRUCT:
        return [
            (name, child, value[name]) for name, child in zip(node.names, node.children, strict=True) if name in value
        ]
    return [(key, node.children[0], item) for key, item in value.items()]


def _decoy_key(data: st.DataObject, key: Any, label: str) -> Any:
    """The key a decoy is held under below: a class key by another path to its class where there is one."""
    if not isinstance(key, ByPath):
        return key
    others = [ref for ref in paths_to(key.cls) if ref.path != key.path] or [key]
    return data.draw(st.sampled_from(others), label=f"decoy key {label}")


def split_outcome(case: Case, data: st.DataObject) -> Outcome:
    """(d): what a file holding part of the value builds under argv or the environment holding the rest."""
    upper = data.draw(st.sampled_from(["env", *(f"argv:{ldr.id}" for ldr in ARGV_LOADERS)]), label="upper")
    lower, higher = _split(data, case.root, case.value, upper)
    fmt = data.draw(st.sampled_from([f for f in FILE_FORMATS if f != "toml" or not holds_none(lower)]), label="format")
    channel = f"split:{fmt}+{upper}"
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(Path(tmp), fmt, spell_file(lower, fmt))
        if upper == "env":
            outcome = _env_outcome(case, higher, channel, files=[path])
        else:
            loader = next(ldr for ldr in ARGV_LOADERS if f"argv:{ldr.id}" == upper)
            outcome = _argv_outcome(case, higher, loader, channel, files=[path])
        outcome.spelled = (path.read_text(encoding="utf-8"), outcome.spelled)
    return outcome


# ---------------------------------------------------------------------------
# Properties
# ---------------------------------------------------------------------------


@_SETTINGS
@given(case=cases())
def test_every_channel_builds_the_logical_value(case: Case) -> None:
    """(a) and (b): argv on each front-end, the environment and each file format build the logical value.

    The expected object is constructed from the logical value directly; ``build`` is checked against it as
    a channel of its own, so a case ``build`` refuses still compares the other channels.
    """
    _check(case, instantiate(case.root, case.value), channel_outcomes(case))


@_SETTINGS
@given(case=cases())
def test_dump_reloads_as_the_object(case: Case) -> None:
    """(c): ``dump()`` of the built object builds it back, and so does each file ``dump_file()`` writes."""
    _check(case, instantiate(case.root, case.value), dump_outcomes(case))


@_SETTINGS
@given(case=cases(), data=st.data())
def test_a_value_split_across_layers_merges(case: Case, data: st.DataObject) -> None:
    """(d): a file holding part of the value under argv or the environment holding the rest builds it whole."""
    _check(case, instantiate(case.root, case.value), [split_outcome(case, data)])


@_SETTINGS
@given(case=cases())
def test_a_cast_spelling_builds_the_logical_value(case: Case) -> None:
    """(e): every channel builds the logical value with each leaf a cast word names spelled through its cast.

    The cast's value interpolates its first character, so the cast parses the text an expression computes on
    every channel alike (BUG-327).
    """
    _check(case, instantiate(case.root, case.value), channel_outcomes(case, casts=True))
