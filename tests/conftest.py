# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Shared dataclass definitions, fixtures, and hypothesis strategies for confarg tests."""

from __future__ import annotations

import collections
import enum
import functools
import http.server
import importlib
import sys
import textwrap
import threading
import types
from dataclasses import dataclass, field, make_dataclass
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests._loaders import ConfargLoader

import pytest
from hypothesis import settings
from hypothesis import strategies as st

from confarg import _sources
from confarg._sources import _SCHEME_READERS
from confarg.typedload._coerce import _LEAF_COERCIONS, _LEAF_SERIALIZERS
from tests._loaders import (
    ALL_LOADERS,
    EXACT_COUNT_HOST_LOADERS,
    HOST_LOADERS,
    POPULATING_LOADERS,
    REPEATED_FLAG_LOADERS,
    SPACE_SEP_LOADERS,
    WHOLE_VALUE_ARITY_LOADERS,
)

# Hypothesis's default 200 ms per-example deadline is a library default, not a budget any test here states: a
# loaded machine or `--cov` pushes round trips through files past it and fails them as flaky (REF-119).
settings.register_profile("confarg", deadline=None)
settings.load_profile("confarg")

# ---------------------------------------------------------------------------
# Dynamic single-field dataclass factory
# ---------------------------------------------------------------------------

_SENTINEL = object()


def make_target(
    field_name: str,
    field_type: Any,
    *,
    default: object = _SENTINEL,
    default_factory: Callable[[], Any] | object = _SENTINEL,
) -> type[Any]:
    """Build a single-field dataclass on the fly via ``make_dataclass``.

    Replaces trivial hand-written wrappers like ``WithOptional``, ``WithList``, etc.
    """
    if default is not _SENTINEL:
        fields = [(field_name, field_type, field(default=default))]
    elif default_factory is not _SENTINEL:
        fields = [(field_name, field_type, field(default_factory=cast("Callable[[], Any]", default_factory)))]
    else:
        fields = [(field_name, field_type)]
    return cast("type[Any]", make_dataclass("Target", fields))


def raiser(error: type[BaseException]) -> Callable[..., Any]:
    """Return a stand-in that raises *error*, whatever it is called with, for ``monkeypatch.setattr``."""

    def raise_(*_args: object, **_kwargs: object) -> Any:
        raise error

    return raise_


class OneOf:
    """A plain class defaulting every constructor parameter that still refuses an empty call."""

    def __init__(self, a: int | None = None, b: int | None = None) -> None:
        """Hold *a* or *b*, refusing both and neither."""
        if (a is None) == (b is None):
            msg = "exactly one of a or b must be given"
            raise TypeError(msg)
        self.a, self.b = a, b


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Color(enum.Enum):
    """Simple enum for testing."""

    RED = "red"
    GREEN = "green"
    BLUE = "blue"


class IntColor(enum.IntEnum):
    """IntEnum for testing."""

    RED = 1
    GREEN = 2
    BLUE = 3


# ---------------------------------------------------------------------------
# Type alias (Python 3.12+)
# ---------------------------------------------------------------------------

type HostPort = tuple[str, int]


@dataclass
class WithHostPort:
    """Dataclass using a Python 3.12+ type alias field."""

    endpoint: HostPort = ("localhost", 80)


# Additional Python 3.12+ type aliases for alias-shape tests.
type AliasInt = int
type AliasDc = DbConfig
type AliasUnion = DbConfig | CacheConfig
type AliasAnnotated = Annotated[DbConfig | CacheConfig, "metadata"]


@dataclass
class WithAliasDc:
    """Dataclass whose field type is a type-alias for another dataclass."""

    db: AliasDc


@dataclass
class WithAliasUnion:
    """Dataclass whose field type is a type-alias for a union of dataclasses."""

    service: AliasUnion


@dataclass
class WithAliasAnnotated:
    """Dataclass whose field type is a type-alias wrapping an Annotated union."""

    service: AliasAnnotated


# A union variant behind an alias, which typing does not flatten as it flattens one written inline.
type AliasIntOrFloat = int | float
type AliasMaybeInt = int | None


@dataclass
class WithAliasedVariants:
    """Unions holding an aliased variant; each field reads as its twin in :class:`WithInlineVariants`."""

    num: AliasIntOrFloat | bool = 0
    maybe: AliasMaybeInt | str = "a"
    same: AliasInt | int = 0
    service: AliasUnion | None = None


@dataclass
class WithInlineVariants:
    """The unions of :class:`WithAliasedVariants` written inline, a variant that reads as an earlier one left out."""

    num: int | float | bool = 0
    maybe: int | str | None = "a"
    same: int = 0
    service: DbConfig | CacheConfig | None = None


# ---------------------------------------------------------------------------
# Dataclasses — flat
# ---------------------------------------------------------------------------


@dataclass
class Flat:
    """Flat dataclass with common leaf types, no defaults."""

    name: str
    count: int
    rate: float
    verbose: bool


@dataclass
class WithDefaults:
    """Every field has a default."""

    name: str = "default"
    count: int = 0
    rate: float = 1.0
    verbose: bool = False


@dataclass
class Empty:
    """Dataclass with no fields."""


# ---------------------------------------------------------------------------
# Dataclasses — nested
# ---------------------------------------------------------------------------


@dataclass
class DbConfig:
    """Database configuration."""

    host: str
    port: int
    name: str


@dataclass
class CacheConfig:
    """Cache configuration."""

    enabled: bool = True
    ttl: int = 300


@dataclass
class AppConfig:
    """Top-level app config with nested dataclasses."""

    db: DbConfig
    cache: CacheConfig
    debug: bool = False


@dataclass
class DeepNested:
    """Three levels of nesting."""

    app: AppConfig
    version: str = "1.0"


@dataclass
class WithCollections:
    """Multiple collection types."""

    names: list[str] = field(default_factory=list)
    counts: tuple[int, ...] = ()
    tags: set[str] = field(default_factory=set)
    mapping: dict[str, int] = field(default_factory=dict)


@dataclass
class WithNestedList:
    """Dataclass containing a list of nested dataclasses."""

    servers: list[DbConfig] = field(default_factory=list)


@dataclass
class WithOptionalNested:
    """Optional nested dataclass."""

    db: DbConfig | None = None


@dataclass
class WithUnionNested:
    """Union with nested dataclass."""

    value: int | DbConfig = 0


# ---------------------------------------------------------------------------
# Union edge-case dataclasses
# ---------------------------------------------------------------------------


@dataclass
class ServerTcp:
    """Server with a numeric port."""

    host: str
    port: int


@dataclass
class ServerUnix:
    """Server with a string socket path."""

    host: str
    port: str  # same field name, different type


@dataclass
class WithUnionOverlap:
    """Union of two dataclasses sharing a field name with different types."""

    server: ServerTcp | ServerUnix


@dataclass
class PgConfig:
    """Postgres-specific config."""

    host: str
    port: int
    sslmode: str = "prefer"


@dataclass
class RedisConfig:
    """Redis-specific config."""

    host: str
    port: int
    db: int = 0


@dataclass
class WithUnionDisjointDefaults:
    """Union of two dataclasses with disjoint default fields for disambiguation."""

    backend: PgConfig | RedisConfig


@dataclass
class SqlCredentials:
    """Credentials for a SQL database."""

    username: str
    password: str


@dataclass
class TokenCredentials:
    """Credentials via bearer token."""

    token: str
    expires: int


@dataclass
class SqlBackend:
    """Backend using SQL credentials."""

    host: str
    auth: SqlCredentials


@dataclass
class TokenBackend:
    """Backend using token credentials."""

    host: str
    auth: TokenCredentials


@dataclass
class WithUnionDeepDisambiguation:
    """Union of two dataclasses whose same-named field is itself a dataclass.

    Requires recursive disambiguation on the nested fields.
    """

    backend: SqlBackend | TokenBackend


@dataclass
class CircleShape:
    """A circle defined by its radius."""

    x: float
    y: float
    radius: float


@dataclass
class RectangleShape:
    """A rectangle defined by width and height."""

    x: float
    y: float
    width: float
    height: float


@dataclass
class SquareShape:
    """A square — same fields as CircleShape (x, y, radius→side), structurally identical."""

    x: float
    y: float
    radius: float  # deliberately same name & type as CircleShape


@dataclass
class WithUnionAmbiguous:
    """Union of two structurally identical dataclasses — requires class tag."""

    shape: CircleShape | SquareShape


@dataclass
class WithUnionAmbiguousThree:
    """Union of three dataclasses, two of which are structurally identical."""

    shape: CircleShape | RectangleShape | SquareShape


# ---------------------------------------------------------------------------
# Union of a struct and a registered leaf type
# ---------------------------------------------------------------------------


@dataclass
class Release:
    """A struct whose only field is also a ``UUID.__init__`` parameter name.

    ``UUID`` is a struct by introspection — every ``__init__`` parameter has a
    default — so a union of this and ``UUID`` is where a registered leaf can be
    mistaken for a second struct variant (BUG-14).
    """

    version: int = 1


# ---------------------------------------------------------------------------
# Union with Literal discriminators
# ---------------------------------------------------------------------------


@dataclass
class TaggedBool:
    """Union variant with bool value and Literal id."""

    value: bool
    id: Literal[1]


@dataclass
class TaggedStr:
    """Union variant with str value and Literal id."""

    value: str
    id: Literal[2]


@dataclass
class WithTaggedUnion:
    """Union of TaggedBool | TaggedStr, discriminated by Literal id."""

    entry: TaggedBool | TaggedStr


@dataclass
class MultiVal:
    """Union variant with list data."""

    data: list[int]
    tag: Literal["multi"]


@dataclass
class SingleVal:
    """Union variant with str data."""

    data: str
    tag: Literal["single"]


@dataclass
class WithCollectionOrScalar:
    """Union of MultiVal | SingleVal — data disagrees (list vs str)."""

    entry: MultiVal | SingleVal


@dataclass
class BoolVariantA:
    """Bool flag variant A."""

    flag: bool
    id: Literal["a"]


@dataclass
class BoolVariantB:
    """Bool flag variant B."""

    flag: bool
    id: Literal["b"]


@dataclass
class WithAgreedBoolUnion:
    """Union of BoolVariantA | BoolVariantB — flag type agrees (both bool)."""

    entry: BoolVariantA | BoolVariantB


# ---------------------------------------------------------------------------
# Union with type: Literal discriminator (canonical pattern)
# ---------------------------------------------------------------------------


@dataclass
class TypedVariantA:
    """Union variant A — type field is the only structural difference."""

    type: Literal["a"]
    value: int


@dataclass
class TypedVariantB:
    """Union variant B — type field is the only structural difference."""

    type: Literal["b"]
    value: int


@dataclass
class WithTypeLiteralUnion:
    """Union of TypedVariantA | TypedVariantB, discriminated by type: Literal."""

    item: TypedVariantA | TypedVariantB


# ---------------------------------------------------------------------------
# Union float/str ambiguity (inf / nan)
# ---------------------------------------------------------------------------


@dataclass
class FloatHolder:
    """Holds a single float value."""

    value: float


@dataclass
class StrHolder:
    """Holds a single string value."""

    value: str


@dataclass
class WithUnionFloatStr:
    """Union of FloatHolder | StrHolder — ambiguous for string "inf" / "nan"."""

    item: FloatHolder | StrHolder


# ---------------------------------------------------------------------------
# Fixtures — temp config files
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_toml(tmp_path: Path):
    """Create a temporary TOML config file.

    Returns:
        A callable that writes TOML content and returns the file path.
    """

    def _write(content: str, filename: str = "config.toml") -> Path:
        p = tmp_path / filename
        p.write_text(textwrap.dedent(content))
        return p

    return _write


@pytest.fixture
def tmp_yaml(tmp_path: Path):
    """Create a temporary YAML config file.

    Returns:
        A callable that writes YAML content and returns the file path.
    """

    def _write(content: str, filename: str = "config.yaml") -> Path:
        p = tmp_path / filename
        p.write_text(textwrap.dedent(content))
        return p

    return _write


@pytest.fixture
def tmp_json(tmp_path: Path):
    """Create a temporary JSON config file.

    Returns:
        A callable that writes JSON content and returns the file path.
    """

    def _write(content: str, filename: str = "config.json") -> Path:
        p = tmp_path / filename
        p.write_text(textwrap.dedent(content))
        return p

    return _write


# ---------------------------------------------------------------------------
# Fixtures — leaf-type registry
# ---------------------------------------------------------------------------


@pytest.fixture
def scheme_registry():
    """Restore the config-source scheme registry after a test that registers a handler.

    ``register_scheme`` may also replace a built-in (``http``, ``s3``, …), so the whole dict is
    snapshotted rather than only the names a test adds.
    """
    readers = dict(_SCHEME_READERS)
    yield
    _SCHEME_READERS.clear()
    _SCHEME_READERS.update(readers)


@pytest.fixture
def location_reads(monkeypatch: pytest.MonkeyPatch) -> collections.Counter[str]:
    """Count the reads of each location, through the one reader of a location's bytes (``_sources._read_bytes``)."""
    counts: collections.Counter[str] = collections.Counter()
    real = _sources._read_bytes

    def counting(location: Any, *args: Any, **kwargs: Any) -> Any:
        counts[str(location)] += 1
        return real(location, *args, **kwargs)

    monkeypatch.setattr(_sources, "_read_bytes", counting)
    return counts


class _QuietHttpHandler(http.server.SimpleHTTPRequestHandler):
    """A static file handler that does not write a request line per fetch to stderr."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002  # the base class names it `format`
        """Discard the access log, to keep pytest output readable."""


@pytest.fixture
def tmp_http(tmp_path: Path):
    """Serve *tmp_path* over HTTP on the loopback interface, and return its base URL.

    Exercises the built-in ``http`` handler through a real socket and a real ``urlopen``, with no
    external network: the server binds 127.0.0.1 on a port the OS picks.
    """
    handler = functools.partial(_QuietHttpHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def leaf_registry():
    """Restore both leaf registries after a test that calls register_leaf_type.

    ``register_leaf_type`` writes two dicts, so cleaning up only ``_LEAF_COERCIONS``
    leaks a serializer into later tests. Snapshot and restore both.
    """
    coercions, serializers = dict(_LEAF_COERCIONS), dict(_LEAF_SERIALIZERS)
    yield
    _LEAF_COERCIONS.clear()
    _LEAF_COERCIONS.update(coercions)
    _LEAF_SERIALIZERS.clear()
    _LEAF_SERIALIZERS.update(serializers)


@pytest.fixture
def running_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Return a function running a script's *source* as ``__main__``, as ``python <name>.py`` would.

    The script is written to ``<tmp_path>/<folder>/<name>.py``, that folder put first on
    ``sys.path``, as Python puts a script's own, and the source executed as a module named
    ``__main__`` whose ``__file__`` is the script, then set as ``sys.modules["__main__"]``. A dotted
    path naming ``<name>`` imports the file a second time, as the real run does. Every module
    the test imports under a name it wrote is forgotten afterwards.
    """
    names: list[str] = []

    def run(source: str, name: str = "myapp", folder: str = "app") -> types.ModuleType:
        script = tmp_path / folder / f"{name}.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(textwrap.dedent(source), encoding="utf-8")
        monkeypatch.syspath_prepend(str(script.parent))
        importlib.invalidate_caches()
        names.append(name)
        sys.modules.pop(name, None)
        main = types.ModuleType("__main__")
        main.__file__ = str(script)
        monkeypatch.setitem(sys.modules, "__main__", main)
        exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"), main.__dict__)
        return main

    yield run
    for name in names:
        sys.modules.pop(name, None)


# ---------------------------------------------------------------------------
# Hypothesis strategies
# ---------------------------------------------------------------------------


@pytest.fixture(params=ALL_LOADERS, ids=[ldr.id for ldr in ALL_LOADERS])
def loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Parametrised loader fixture — runs each test against the five CLI integrations and ``load_known()``."""
    return request.param


@pytest.fixture(params=SPACE_SEP_LOADERS, ids=[ldr.id for ldr in SPACE_SEP_LOADERS])
def space_sep_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Loaders that accept space-separated list args: vanilla, known, argparse, cyclopts."""
    return request.param


@pytest.fixture(params=REPEATED_FLAG_LOADERS, ids=[ldr.id for ldr in REPEATED_FLAG_LOADERS])
def repeated_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Loaders that accept repeated flags for lists: click, typer, cyclopts."""
    return request.param


@pytest.fixture(
    params=WHOLE_VALUE_ARITY_LOADERS,
    ids=[ldr.id for ldr in WHOLE_VALUE_ARITY_LOADERS],
)
def whole_value_arity_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Loaders whose fixed-arity flags also take a whole-value token: vanilla, known, argparse, cyclopts."""
    return request.param


@pytest.fixture(params=POPULATING_LOADERS, ids=[ldr.id for ldr in POPULATING_LOADERS])
def populating_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Loaders with a populate_* registration step: argparse, click, cyclopts."""
    return request.param


@pytest.fixture(params=HOST_LOADERS, ids=[ldr.id for ldr in HOST_LOADERS])
def host_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Loaders whose host declares parameters of its own beside confarg's: argparse, click, typer."""
    return request.param


@pytest.fixture(params=EXACT_COUNT_HOST_LOADERS, ids=[ldr.id for ldr in EXACT_COUNT_HOST_LOADERS])
def exact_count_host_loader(request: pytest.FixtureRequest) -> ConfargLoader:
    """Host loaders binding a flag an exact token count per occurrence: click, typer."""
    return request.param


valid_identifiers: st.SearchStrategy[str] = st.from_regex(r"[a-z][a-z0-9_]{0,19}", fullmatch=True)

leaf_ints: st.SearchStrategy[int] = st.integers(min_value=-10_000, max_value=10_000)
leaf_floats: st.SearchStrategy[float] = st.floats(allow_nan=False, allow_infinity=False, min_value=-1e6, max_value=1e6)
leaf_strs: st.SearchStrategy[str] = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P", "S")),
    min_size=0,
    max_size=50,
)
leaf_bools: st.SearchStrategy[bool] = st.booleans()
cli_safe_strs: st.SearchStrategy[str] = leaf_strs.filter(lambda s: not s.startswith("-"))

env_prefixes: st.SearchStrategy[str] = st.from_regex(r"[A-Z][A-Z0-9_]{0,9}", fullmatch=True)
