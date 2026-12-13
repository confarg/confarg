# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

"""Generated typed targets, their logical values, and the spelling of one value on every channel.

The half of the cross-channel differential test that is no test: ``tests/test_differential.py`` draws a
:class:`Case` from :func:`cases`, spells its value with :func:`spell_argv`, :func:`spell_env` and
:func:`spell_file`, and compares what each channel builds.

A target is a dataclass whose fields are drawn from :data:`KINDS`, the one table of type kinds the
generator knows. Each row says how a kind is annotated, which kinds it holds and how its values are
drawn; how a value is *spelled* is decided by the row's :class:`Shape` alone, so a kind whose shape
is already spelled is switched on by adding (or enabling) its row. A leaf with several spellings draws
one as part of its value: an enum member is spelled by its value or wrapped in :class:`ByName`, a whole
number may be wrapped in :class:`ByRadix`, and a class
is always wrapped in :class:`ByPath`, spelled by one of the paths that import it, which ``build()`` may be
handed as that path or as the class itself.

Dev Notes:
    The spellings are the plainest the documentation shows: README.md, the tutorials under
    ``examples/`` and the architecture notes cited beside each rule below.
"""

from __future__ import annotations

import enum
import json
import keyword
import re
import sys
from dataclasses import dataclass, make_dataclass
from pathlib import Path, PurePath
from types import GenericAlias
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, NotRequired, Protocol, TypedDict, cast

import tomli_w
import yaml
from hypothesis import strategies as st

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

# ---------------------------------------------------------------------------
# What generated text may hold
# ---------------------------------------------------------------------------

# Text the generator writes as a value. The differential test explores types x channels, not escaping, so
# no value may hold confarg's in-band syntax: a leading `-` (a flag, or an option to argparse and cyclopts),
# `+` (append), `[` and `{` (a JSON whole value), `$` (`${...}`, an expression), `=` (`--key=value`), a
# comma, a `.` (a dict key's path separator), or quotes and backslashes. A value starts with a letter, so it
# never reads as a number either (`0x10`, `1e3`). Escaping is what tests/test_hypothesis.py covers.
TEXT_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _/:"
_TEXT_FIRST = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

# Words confarg reads by their text, in any case, whatever the field they reach: the bool and none words a
# token is converted by, the float words `float()` takes, the force-cast suffixes, the class key, the locals
# namespace and the config flag. A generated value, field name or dict key is none of them, so a union's
# `str` never meets the stealing rule and a path never meets a reserved segment
# (docs-dev/architecture/design-decisions/stealing-rule-for-text-in-unions.md,
# docs-dev/architecture/cli-parsing/casts-and-reserved-words.md).
RESERVED_WORDS = frozenset(
    {
        *("true", "false", "yes", "no", "on", "off", "1", "0"),
        *("none", "null"),
        *("inf", "infinity", "nan"),
        *("str", "int", "float", "bool", "json"),
        *("class", "locals", "config", "help"),
    },
)


def _free(word: str) -> bool:
    """Whether *word* is no reserved word, in any case."""
    return word.lower() not in RESERVED_WORDS


TEXT: st.SearchStrategy[str] = st.builds(
    lambda first, rest: (first + rest).rstrip(),
    st.sampled_from(_TEXT_FIRST),
    st.text(alphabet=TEXT_ALPHABET, max_size=8),
).filter(_free)

# Field names and dict keys are lowercase: the environment spells a dict key lowercase whatever case the
# variable holds (docs-dev/architecture/invariants.md, `_env_spelling`), and no `__`, the env separator.
FIELD_NAMES: st.SearchStrategy[str] = st.from_regex(r"[a-z][a-z0-9]{0,5}(_[a-z0-9]{1,3})?", fullmatch=True).filter(
    lambda s: _free(s) and not keyword.iskeyword(s),
)
DICT_KEYS: st.SearchStrategy[str] = st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True).filter(_free)

ENV_PREFIX = "APP_"

# ---------------------------------------------------------------------------
# The type kinds
# ---------------------------------------------------------------------------


class Color(enum.Enum):
    """The enum a generated ``enum`` field holds, one member under an alias too."""

    RED = "red"
    GREEN = "green"
    BLUE = "blue"
    CRIMSON = "red"  # noqa: PIE796  # an alias, which every channel reads as RED


@dataclass(frozen=True)
class ByRadix:
    """A number leaf of the logical value spelled in hex, octal or binary by a token: it stands for *number*.

    A file holds the number itself, since JSON and TOML spell none of them as YAML does
    (docs-dev/architecture/design-decisions/a-resolved-number-has-its-fields-type.md).
    """

    number: int | float
    spelling: str


def _radix_spelled(numbers: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """A number leaf's logical values: a number, or a whole one at most 2**53 spelled in hex, octal or binary."""

    def by_radix(number: float) -> st.SearchStrategy[Any]:
        if number != int(number) or not 0 <= number <= 2**53 or str(number).startswith("-"):
            return st.just(number)  # a sign would make the token dash-led, an option to a front-end
        spellings = st.sampled_from([hex, oct, bin]).map(lambda spell: ByRadix(number, spell(int(number))))
        return st.one_of(st.just(number), spellings)

    return numbers.flatmap(by_radix)


class Perm(enum.Flag):
    """The Flag a generated `flag` field holds, any combination of its members, one under an alias too."""

    R = 1
    W = 2
    X = 4
    RW = 3  # an alias of R|W


@dataclass(frozen=True)
class ByName:
    """An enum leaf of the logical value spelled by one of its names, not its value: it stands for *member*."""

    member: enum.Enum
    name: str


def _names(member: enum.Enum) -> list[str]:
    """Every name *member* is read from: its own and its aliases, and a Flag combination's members joined by `|`."""
    names = [name for name, m in type(member).__members__.items() if m is member]
    if isinstance(member, enum.Flag) and len(parts := list(member)) > 1:
        names.append("|".join(str(p.name) for p in parts))
    return names


def _spelled(members: st.SearchStrategy[enum.Enum]) -> st.SearchStrategy[Any]:
    """An enum leaf's logical values: a member, spelled by its value or by one of its names."""

    def by_name(member: enum.Enum) -> st.SearchStrategy[Any]:
        names = _names(member)
        if not names:  # Perm(0) has no name: its value spells it
            return st.just(member)
        return st.one_of(st.just(member), st.sampled_from(names).map(lambda name: ByName(member, name)))

    return members.flatmap(by_name)


class AppError(Exception):
    """A class an application defines, the one a generated ``type[Exception]`` draws from outside the stdlib."""


@dataclass(frozen=True)
class ByPath:
    """A ``type[X]`` leaf or key of the logical value: the class *cls*, spelled by *path*, which imports it.

    Every channel spells it by *path*; ``build()`` is handed the class itself instead when *as_object*, as
    application code hands it.
    """

    cls: type
    path: str
    as_object: bool = False


# The classes a `type[Exception]` leaf or key is drawn from, each by every path that imports it: a builtin by
# its bare word and through `builtins`, a re-exported class by its public face and its defining module, and an
# application's class by its module (docs-dev/architecture/types/dotted-imports.md).
_CLASS_PATHS = (
    ByPath(ValueError, "ValueError"),
    ByPath(ValueError, "builtins.ValueError"),
    ByPath(KeyError, "KeyError"),
    ByPath(KeyError, "builtins.KeyError"),
    ByPath(json.JSONDecodeError, "json.JSONDecodeError"),
    ByPath(json.JSONDecodeError, "json.decoder.JSONDecodeError"),
    ByPath(AppError, f"{__name__}.AppError"),
)

CLASS_REFS: st.SearchStrategy[ByPath] = st.builds(
    lambda ref, as_object: ByPath(ref.cls, ref.path, as_object=as_object),
    st.sampled_from(_CLASS_PATHS),
    st.booleans(),
)


class Greets(Protocol):
    """The Protocol a generated ``type[Greets]`` leaf is bound by (FEAT-57)."""

    def greet(self) -> str: ...


class StructuralGreeter:
    """Implements :class:`Greets` by its shape alone."""

    def greet(self) -> str:
        return "structural"


class NominalGreeter(Greets):
    """Implements :class:`Greets` and inherits it."""

    def greet(self) -> str:
        return "nominal"


# The classes a `type[Greets]` leaf is drawn from: one implementer by shape, one by inheritance.
_GREETER_PATHS = (
    ByPath(StructuralGreeter, f"{__name__}.StructuralGreeter"),
    ByPath(NominalGreeter, f"{__name__}.NominalGreeter"),
)

GREETER_REFS: st.SearchStrategy[ByPath] = st.builds(
    lambda ref, as_object: ByPath(ref.cls, ref.path, as_object=as_object),
    st.sampled_from(_GREETER_PATHS),
    st.booleans(),
)


def paths_to(cls: type) -> list[ByPath]:
    """Every spelling of *cls* :data:`_CLASS_PATHS` and :data:`_GREETER_PATHS` hold."""
    return [ref for ref in (*_CLASS_PATHS, *_GREETER_PATHS) if ref.cls is cls]


def _class_keyed(values: st.SearchStrategy[Any]) -> st.SearchStrategy[dict[ByPath, Any]]:
    """A dict keyed by classes, each key spelled by one of its paths, no class held twice.

    Two paths to one class in one dict are refused by construction, both reading as the one key.
    """
    keys = st.lists(CLASS_REFS, max_size=3, unique_by=lambda k: k.cls)
    return keys.flatmap(lambda ks: st.tuples(*(values for _ in ks)).map(lambda vs: dict(zip(ks, vs, strict=True))))


Level = Literal["debug", "info", "warning"]
Workers = Literal[1, 2, 4]


class Shape(enum.Enum):
    """How a kind's value is spelled, the one thing an encoder asks of a kind."""

    LEAF = "leaf"  # one token on argv and in a variable, a scalar in a file
    OPTIONAL = "optional"  # `none` on argv and in a variable, null in a file, else the inner kind's spelling
    SEQ = "seq"  # a variable-length run on argv, a JSON array in a variable, an array in a file
    FIXED = "fixed"  # a fixed-arity run on argv, a JSON array in a variable, an array in a file
    MAP = "map"  # one flag or variable per key, `{}` when empty, a table in a file
    WHOLE_MAP = "whole_map"  # one JSON object on argv and in a variable, a table in a file
    STRUCT = "struct"  # one flag or variable per field, a table in a file


@dataclass(frozen=True)
class Kind:
    """One row of :data:`KINDS`: a kind of type a generated field may have.

    ``arity`` is the number of child nodes the kind holds, drawn from the kinds ``children`` names
    (``-1`` for a struct, whose fields are drawn by number). ``annotation`` makes the type from the
    children's types, and ``values`` the value strategy from the type and the children's strategies.
    """

    shape: Shape
    arity: int
    children: tuple[str, ...]
    annotation: Callable[[tuple[Any, ...]], Any]
    values: Callable[[Any, tuple[st.SearchStrategy[Any], ...]], st.SearchStrategy[Any]]
    enabled: bool = True


def _leaf(tp: Any, values: st.SearchStrategy[Any], *, enabled: bool = True) -> Kind:
    """A leaf row: annotated *tp*, drawn from *values*."""
    return Kind(Shape.LEAF, 0, (), lambda _: tp, lambda _tp, _ch: values, enabled)


def _namedtuple(children: tuple[Any, ...]) -> Any:
    """A namedtuple class whose fields have the types *children*."""
    # The functional form, called through Any: its field list is built at run time, which no checker can type.
    return cast("Any", NamedTuple)("Pair", [(f"f{i}", tp) for i, tp in enumerate(children)])


_INTS = st.integers(min_value=-(10**9), max_value=10**9)
_FLOATS = st.floats(allow_nan=False, allow_infinity=False)

_LEAVES = (
    *("int", "float", "bool", "str", "enum", "flag", "literal", "literal_int", "int_or_str", "int_or_float"),
    "type_ref",
    "protocol_ref",
    "path",
)

# The one table of kinds. A container builds its type as `types.GenericAlias`, which is what `list[int]` is.
# A row whose `enabled` is False is out of the generated space; the kinds no row holds
# yet (Any, Callable, plain classes, generics, struct unions) need a shape of their own first.
KINDS: dict[str, Kind] = {
    "int": _leaf(int, _radix_spelled(_INTS)),
    "float": _leaf(float, _radix_spelled(_FLOATS)),
    "bool": _leaf(bool, st.booleans()),
    "str": _leaf(str, TEXT),
    "enum": _leaf(Color, _spelled(st.sampled_from(list(Color)))),
    "flag": _leaf(Perm, _spelled(st.integers(min_value=0, max_value=7).map(Perm))),
    "literal": _leaf(Level, st.sampled_from(["debug", "info", "warning"])),
    "literal_int": _leaf(Workers, st.sampled_from([1, 2, 4])),
    "int_or_str": _leaf(int | str, st.one_of(_radix_spelled(_INTS), TEXT)),
    # A whole float spelled in hex is an int's token, which `int` ranks first to build.
    "int_or_float": _leaf(int | float, st.one_of(_radix_spelled(_INTS), _FLOATS)),
    "type_ref": _leaf(type[Exception], CLASS_REFS),
    # A class implementing a Protocol, by its shape or by inheritance (FEAT-57).
    "protocol_ref": _leaf(type[Greets], GREETER_REFS),
    # A registered leaf type, spelled by its text with forward slashes on every platform.
    "path": _leaf(Path, TEXT.map(Path)),
    "optional": Kind(
        Shape.OPTIONAL,
        1,
        (*_LEAVES, "list", "tuple", "dict", "class_dict", "struct", "typeddict"),
        lambda ch: ch[0] | None,
        lambda _tp, ch: st.one_of(st.none(), ch[0]),
    ),
    "list": Kind(
        Shape.SEQ,
        1,
        (*_LEAVES, "struct", "typeddict"),
        lambda ch: GenericAlias(list, ch),
        lambda _tp, ch: st.lists(ch[0], max_size=3),
    ),
    "tuple": Kind(
        Shape.FIXED,
        2,
        _LEAVES,
        lambda ch: GenericAlias(tuple, ch),
        lambda _tp, ch: st.tuples(*ch),
    ),
    "dict": Kind(
        Shape.MAP,
        1,
        (*_LEAVES, "optional", "list", "tuple", "struct", "typeddict"),
        lambda ch: GenericAlias(dict, (str, ch[0])),
        lambda _tp, ch: st.dictionaries(DICT_KEYS, ch[0], max_size=3),
    ),
    # A dict keyed by classes, which argv and the environment set whole
    # (docs-dev/architecture/design-decisions/a-dict-keyed-by-classes-is-set-whole.md).
    "class_dict": Kind(
        Shape.WHOLE_MAP,
        1,
        (*_LEAVES, "optional", "list", "tuple", "struct", "typeddict"),
        lambda ch: GenericAlias(dict, (type[Exception], ch[0])),
        lambda _tp, ch: _class_keyed(ch[0]),
    ),
    "struct": Kind(Shape.STRUCT, -1, (), lambda _: None, lambda _tp, _ch: st.nothing()),
    # A TypedDict, spelled as a struct is: its keys are its members, a NotRequired one absent from some values.
    "typeddict": Kind(Shape.STRUCT, -1, (), lambda _: None, lambda _tp, _ch: st.nothing()),
    # Out of the ordinary, switched off. Each is spelled by a shape above already.
    "var_tuple": Kind(
        Shape.SEQ,
        1,
        _LEAVES,
        lambda ch: GenericAlias(tuple, (ch[0], ...)),
        lambda _tp, ch: st.lists(ch[0], max_size=3).map(tuple),
        enabled=False,
    ),
    "set": Kind(
        Shape.SEQ,
        1,
        ("int", "str", "enum"),
        lambda ch: GenericAlias(set, ch),
        lambda _tp, ch: st.sets(ch[0], max_size=3),
        enabled=False,
    ),
    "namedtuple": Kind(
        Shape.FIXED,
        2,
        _LEAVES,
        _namedtuple,
        lambda tp, ch: st.tuples(*ch).map(lambda t: tp(*t)),
        enabled=False,
    ),
}

# A container takes one level of nesting; the root struct takes none.
MAX_DEPTH = 2
MAX_FIELDS = 3

# ---------------------------------------------------------------------------
# Nodes and cases
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """A generated type: its kind, its annotation, and the nodes it holds (a struct's fields by ``names``)."""

    kind: str
    tp: Any
    children: tuple[Node, ...] = ()
    names: tuple[str, ...] = ()

    @property
    def shape(self) -> Shape:
        """The shape of this node's kind."""
        return KINDS[self.kind].shape

    def spell(self) -> str:
        """The annotation as source would write it, nested dataclasses inlined as ``{field: type}``."""
        if self.shape is Shape.STRUCT:
            return "{" + ", ".join(f"{n}: {c.spell()}" for n, c in zip(self.names, self.children, strict=True)) + "}"
        if self.shape is Shape.LEAF:
            return _type_repr(self.tp)
        inner = ", ".join(c.spell() for c in self.children)
        return {
            "optional": f"{inner} | None",
            "list": f"list[{inner}]",
            "tuple": f"tuple[{inner}]",
            "dict": f"dict[str, {inner}]",
            "class_dict": f"dict[type[Exception], {inner}]",
            "var_tuple": f"tuple[{inner}, ...]",
            "set": f"set[{inner}]",
            "namedtuple": f"NamedTuple[{inner}]",
        }.get(self.kind, f"{self.kind}[{inner}]")


def _type_repr(tp: Any) -> str:
    """A short spelling of a leaf type."""
    return tp.__name__ if isinstance(tp, type) else repr(tp).replace("typing.", "").replace("tests._differential.", "")


@dataclass(frozen=True)
class Case:
    """A generated target, its type tree, and a logical value for it (a struct as a dict of its fields)."""

    target: type[Any]
    root: Node
    value: dict[str, Any]

    def walk(self) -> Iterator[tuple[Node, Any, tuple[str, ...]]]:
        """Every node with the value it holds there and its path, the root first."""
        return walk(self.root, self.value, ())

    def __repr__(self) -> str:
        return f"Case({self.root.spell()} = {self.value!r})"


_MAPS = (Shape.MAP, Shape.WHOLE_MAP)


def parts(node: Node, value: Any) -> list[tuple[Node, Any, str]]:
    """The nodes *node* holds, each with the value it holds there and the path segment that reaches it."""
    if value is None:
        return []
    shape = node.shape
    if shape is Shape.STRUCT:
        return [(c, value[n], n) for n, c in zip(node.names, node.children, strict=True) if n in value]
    if shape is Shape.OPTIONAL:
        return [(node.children[0], value, "")]
    if shape is Shape.SEQ:
        return [(node.children[0], item, str(i)) for i, item in enumerate(native_order(value))]
    if shape is Shape.FIXED:
        return [(c, item, str(i)) for i, (c, item) in enumerate(zip(node.children, value, strict=True))]
    # A class key by its path.
    return [(node.children[0], item, native(key)) for key, item in value.items()] if shape in _MAPS else []


def walk(node: Node, value: Any, path: tuple[str, ...]) -> Iterator[tuple[Node, Any, tuple[str, ...]]]:
    """Every node below *node* with the value it holds there, *node* first."""
    yield node, value, path
    for child, item, segment in parts(node, value):
        yield from walk(child, item, (*path, segment) if segment else path)


_struct_count = 0


@st.composite
def _nodes(draw: st.DrawFn, names: Sequence[str], depth_left: int) -> Node:
    """A node of one of the enabled kinds *names*, nesting at most *depth_left* containers.

    A leaf and a container are drawn evenly, then a kind among them, so the many leaf rows do not crowd
    the containers out; a draw shrinks towards the first leaf row.
    """
    allowed = [n for n in names if KINDS[n].enabled and (depth_left > 0 or KINDS[n].arity == 0)]
    leaves = [n for n in allowed if KINDS[n].arity == 0]
    containers = [n for n in allowed if KINDS[n].arity != 0]
    pools = [pool for pool in (leaves, containers) if pool]
    kind_name = draw(st.sampled_from(draw(st.sampled_from(pools))))
    kind = KINDS[kind_name]
    if kind.shape is Shape.STRUCT:
        return draw(_structs(depth_left - 1, kind_name))
    children = tuple(draw(_nodes(kind.children, depth_left - 1)) for _ in range(kind.arity))
    return Node(kind_name, kind.annotation(tuple(c.tp for c in children)), children)


@st.composite
def _structs(draw: st.DrawFn, depth_left: int, kind: str = "struct") -> Node:
    """A dataclass node of one to :data:`MAX_FIELDS` fields, its fields nesting at most *depth_left* containers.

    A ``typeddict`` *kind* is a TypedDict of as many keys instead, each drawn ``NotRequired`` or not.
    """
    global _struct_count  # noqa: PLW0603  # a fresh class name per draw keeps two nested classes apart in a repr
    names = draw(st.lists(FIELD_NAMES, min_size=1, max_size=MAX_FIELDS, unique=True))
    children = tuple(draw(_nodes(list(KINDS), depth_left)) for _ in names)
    _struct_count += 1
    if kind == "typeddict":
        optional = draw(st.lists(st.booleans(), min_size=len(names), max_size=len(names)))
        keys = {n: NotRequired[c.tp] if o else c.tp for n, c, o in zip(names, children, optional, strict=True)}
        # The functional form, called through Any: its keys are built at run time, which no checker can type.
        return Node(kind, cast("Any", TypedDict)(f"Td{_struct_count}", keys), children, tuple(names))
    tp = make_dataclass(f"Sub{_struct_count}", [(n, c.tp) for n, c in zip(names, children, strict=True)])
    return Node("struct", tp, children, tuple(names))


def values(node: Node) -> st.SearchStrategy[Any]:
    """The logical values of *node*: a struct's as a dict of its fields, a TypedDict's optional keys drawn or not."""
    if node.shape is Shape.STRUCT:
        fields = {n: values(c) for n, c in zip(node.names, node.children, strict=True)}
        optional = getattr(node.tp, "__optional_keys__", frozenset())
        return st.fixed_dictionaries(
            {n: v for n, v in fields.items() if n not in optional},
            optional={n: v for n, v in fields.items() if n in optional},
        )
    return KINDS[node.kind].values(node.tp, tuple(values(c) for c in node.children))


@st.composite
def cases(draw: st.DrawFn) -> Case:
    """A typed target and a logical value for it, drawn together."""
    root = draw(_structs(MAX_DEPTH))
    target = make_dataclass("Target", [(n, c.tp) for n, c in zip(root.names, root.children, strict=True)])
    root = Node("struct", target, root.children, root.names)
    return Case(target, root, draw(values(root)))


def _leaf_object(value: Any) -> Any:
    """The object a leaf or a dict key stands for: an enum spelled by name its member, a class spelled by path it."""
    if isinstance(value, ByName):
        return value.member
    if isinstance(value, ByRadix):
        return value.number
    return value.cls if isinstance(value, ByPath) else value


def instantiate(node: Node, value: Any) -> Any:
    """The object *value* stands for: every struct dict constructed as its dataclass."""
    shape = node.shape
    if value is None or shape is Shape.LEAF:
        return _leaf_object(value)
    items = [instantiate(child, item) for child, item, _ in parts(node, value)]
    if shape is Shape.STRUCT:
        return node.tp(**dict(zip((seg for _, _, seg in parts(node, value)), items, strict=True)))
    if shape is Shape.OPTIONAL:
        return items[0]
    if shape in _MAPS:
        return dict(zip(map(_leaf_object, value), items, strict=True))
    if hasattr(value, "_fields"):
        return type(value)(*items)
    return type(value)(items)


# ---------------------------------------------------------------------------
# Spelling a value
# ---------------------------------------------------------------------------


def text(value: Any) -> str:
    """A leaf as one token spells it: a bool and None by their words, an enum by its value or name, a float by repr.

    A class is spelled by its path.
    """
    if isinstance(value, (ByName, ByPath, ByRadix)):
        return value.spelling if isinstance(value, ByRadix) else native(value)  # its name or its path
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, enum.Enum):
        return str(value.value)
    if isinstance(value, float):
        return repr(value)
    return value.as_posix() if isinstance(value, PurePath) else str(value)


# The cast word a leaf kind's value is spelled through, by the value's own type: a union's variant the value
# is, a single type's own word. A kind no cast word names (an enum, a literal) has no row.
_CAST_WORDS: dict[str, Callable[[Any], str]] = {
    "int": lambda _: "int",
    "float": lambda _: "float",
    "bool": lambda _: "bool",
    "str": lambda _: "str",
    "int_or_str": lambda v: "str" if isinstance(v, str) else "int",
    "int_or_float": lambda v: "float" if isinstance(v, float) else "int",
}


def cast_word(node: Node, value: Any) -> str | None:
    """The cast word *value* at the leaf *node* is spelled through, or None where no cast word names its kind."""
    word = _CAST_WORDS.get(node.kind)
    return None if word is None or value is None else word(value)


def cast_text(value: Any) -> str:
    """A cast's value spelling *value*: its token, the first character interpolated as a string literal.

    The cast parses the text the expression computes, so ``-17`` spelled ``${'-'}17`` builds ``-17``
    (docs-dev/architecture/design-decisions/a-cast-resolves-its-value-before-it-applies.md). The first
    character, so no token is dash-led: a front-end reads a dash-led token that is no number as an option.
    A one-character token is left whole: a whole expression is a value, not text.
    """
    token = text(value)
    return token if len(token) < 2 else f"${{'{token[0]}'}}{token[1:]}"  # an expression spelled


def as_given(value: Any) -> Any:
    """*value* as a caller hands it to ``build()``: an enum leaf spelled by name as that name, the rest as is.

    A class leaf or key is handed as the path it is spelled by, or as the class itself.
    """
    value = value.number if isinstance(value, ByRadix) else value
    if isinstance(value, ByName):
        return value.name
    if isinstance(value, ByPath):
        return value.cls if value.as_object else value.path
    if isinstance(value, dict):
        return {as_given(k): as_given(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)) and not hasattr(value, "_fields"):
        return type(value)(as_given(v) for v in value)
    if hasattr(value, "_fields"):
        return type(value)(*(as_given(v) for v in value))
    return value


def native(value: Any) -> Any:
    """A value as a file or a JSON document holds it: an enum by value or name, a class or a path by its text.

    A sequence is held as a list, a set's items sorted.
    """
    value = value.number if isinstance(value, ByRadix) else value
    if isinstance(value, ByName):
        return value.name
    if isinstance(value, ByPath):
        return value.path
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, dict):
        return {native(k): native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=repr) if isinstance(value, (set, frozenset)) else value
        return [native(v) for v in items]
    return value.as_posix() if isinstance(value, PurePath) else value


def _argparse_reads_as_option(token: str) -> bool:
    """Whether argparse reads *token* as an option, not a value, by its negative-number pattern.

    Dev Notes:
        docs-dev/architecture/design-decisions/equals-escapes-a-dashed-value.md#a-single-dash-value-is-the-backends-to-read
        -- the pattern changed in 3.14.
    """
    if not token.startswith("-") or len(token) == 1:
        return False
    if sys.version_info >= (3, 14):
        return re.match(r"-\.?\d", token) is None
    return re.fullmatch(r"-\d+|-\d*\.\d+", token) is None


@dataclass(frozen=True)
class ArgvStyle:
    """How a front-end spells a run of tokens.

    ``repeated`` spells a variable-length collection as one occurrence per item, as click and typer must;
    ``dash_escape`` spells a dash-led token argparse reads as an option with ``=``, the escape the
    documentation gives for it, and a fixed-arity run holding one as its whole JSON value.
    """

    repeated: bool
    dash_escape: bool

    def run(self, flag: str, tokens: list[str], out: list[str]) -> None:
        """Spell the variable-length run *tokens* of *flag*.

        Dev Notes:
            docs-dev/architecture/cli-adapters/list-syntax-divergence.md -- repetition accumulates on all five.
        """
        if not tokens:
            out.append(flag)  # a bare collection flag clears it
        elif self.repeated or (self.dash_escape and any(map(_argparse_reads_as_option, tokens))):
            for token in tokens:
                out.extend(self.single(flag, token))
        else:
            out.extend([flag, *tokens])

    def single(self, flag: str, token: str) -> list[str]:
        """Spell *flag* holding the one *token*."""
        if self.dash_escape and _argparse_reads_as_option(token):
            return [f"{flag}={token}"]
        return [flag, token]

    def fixed(self, flag: str, tokens: list[str], whole: Any) -> list[str]:
        """Spell the fixed-arity run *tokens* of *flag*, or its whole value *whole* where a token is an option.

        Dev Notes:
            docs-dev/architecture/cli-adapters/whole-value-flags.md -- argparse takes the whole JSON value of a
            fixed-arity flag, and declines an ``=``-spelled run continued by bare tokens (BUG-75).
        """
        if self.dash_escape and any(map(_argparse_reads_as_option, tokens)):
            return [flag, json.dumps(native(whole))]
        return [flag, *tokens]


SPACE = ArgvStyle(repeated=False, dash_escape=False)
SPACE_ARGPARSE = ArgvStyle(repeated=False, dash_escape=True)
REPEATED = ArgvStyle(repeated=True, dash_escape=False)


def spell_argv(node: Node, value: Any, style: ArgvStyle, *, casts: bool = False) -> list[str]:
    """The argv that spells *value* at the root struct *node*, a flag per leaf.

    A struct's absent field is spelled by no flag, so a partial dict spells part of a configuration. With
    *casts*, a leaf with a flag of its own and a :func:`cast_word` is spelled through its cast flag,
    ``--f.int ${'-'}17``.
    """
    out: list[str] = []

    def spell(node: Node, value: Any, path: str) -> None:
        """Append to *out* the flags spelling *value* at *path*."""
        flag = f"--{path}"
        shape = node.shape
        if value is None:
            out.extend(style.single(flag, "none"))  # docs-dev/architecture/types/construction.md: 'none' or 'null'
        elif shape is Shape.LEAF and casts and (word := cast_word(node, value)) is not None:
            out.extend(style.single(f"{flag}.{word}", cast_text(value)))
        elif shape is Shape.LEAF:
            out.extend(style.single(flag, text(value)))
        elif shape is Shape.OPTIONAL and node.children[0].shape is Shape.FIXED:
            # Under Optional a fixed-arity flag joins the multi-token family and accumulates, its arity left to
            # build(), so click and typer spell it by repetition (BUG-79,
            # docs-dev/architecture/cli-adapters/list-syntax-divergence.md#list-syntax-divergence).
            style.run(flag, [text(v) for v in value], out)
        elif shape is Shape.SEQ and node.children[0].shape is Shape.LEAF:
            style.run(flag, [text(v) for v in native_order(value)], out)
        elif shape is Shape.FIXED:
            out.extend(style.fixed(flag, [text(v) for v in value], value))
        elif shape is Shape.WHOLE_MAP or (
            not value and (shape in (Shape.SEQ, Shape.MAP) or (shape is Shape.STRUCT and path))
        ):
            # A bare collection flag clears it; a dict keyed by classes, and an empty dict or TypedDict, take a
            # whole JSON value (docs-dev/architecture/cli-adapters/whole-value-flags.md#whole-value-flags,
            # docs-dev/architecture/design-decisions/a-dict-keyed-by-classes-is-set-whole.md). An empty root, a
            # layer that holds nothing, is spelled by no flag.
            out.extend([flag] if shape is Shape.SEQ else [flag, json.dumps(native(value))])
        else:
            # A struct's fields, a dict's keys and a list of structs by index, as examples/13_collection_items shows.
            for child, item, segment in parts(node, value):
                spell(child, item, ".".join(s for s in (path, segment) if s))

    spell(node, value, "")
    return out


def native_order(value: Any) -> list[Any]:
    """The items of a sequence in the order they are spelled: a set's sorted, so a spelling is reproducible."""
    return sorted(value, key=repr) if isinstance(value, (set, frozenset)) else list(value)


def spell_env(node: Node, value: Any, *, casts: bool = False) -> dict[str, str]:
    """The variables that spell *value* at the root struct *node* under :data:`ENV_PREFIX`.

    A collection is one JSON variable, as examples/12_collections defers to examples/15_json_inputs, but a list
    of at most one leaf is spelled as its flag's run of at most one token; a dict and a struct are a variable per
    key (docs-dev/architecture/environment-parsing.md). With *casts*, a leaf with a
    variable of its own and a :func:`cast_word` is spelled through its cast variable, ``APP_F__INT=${'-'}17``.
    """
    out: dict[str, str] = {}
    _env(node, value, (), out, casts=casts)
    return out


def _env(node: Node, value: Any, path: tuple[str, ...], out: dict[str, str], *, casts: bool) -> None:
    """Add to *out* the variables spelling *value* at *path*."""
    name = ENV_PREFIX + "__".join(s.upper() for s in path)
    shape = node.shape
    if value is None:
        out[name] = "none"
    elif shape is Shape.LEAF and casts and (word := cast_word(node, value)) is not None:
        out[f"{name}__{word.upper()}"] = cast_text(value)
    elif shape is Shape.LEAF:
        out[name] = text(value)
    elif shape is Shape.SEQ and node.children[0].shape is Shape.LEAF and len(value) <= 1 and all(map(text, value)):
        # A variable is a run of one token, or of none when empty, as a flag's run is (BUG-325, the design
        # decision "a lone value is a run of one token").
        out[name] = "".join(map(text, value))
    elif shape in (Shape.SEQ, Shape.FIXED, Shape.WHOLE_MAP):
        out[name] = json.dumps(native(value))
    elif not value and (shape is Shape.MAP or (shape is Shape.STRUCT and path)):
        out[name] = "{}"
    else:
        for child, item, segment in parts(node, value):
            _env(child, item, (*path, segment) if segment else path, out, casts=casts)


FILE_FORMATS = ("yaml", "json", "toml")


def holds_none(value: Any) -> bool:
    """Whether *value* holds a None anywhere, which TOML cannot spell."""
    if value is None:
        return True
    if isinstance(value, dict):
        return any(holds_none(v) for v in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(holds_none(v) for v in value)
    return False


def cast_native(node: Node, value: Any) -> Any:
    """*value* as a file holds it, each leaf a flag would spell through its cast written as the file's cast.

    The leaves cast are those :func:`spell_argv` casts, reached through structs, dicts and optionals: a leaf
    a sequence holds is an item of a run on argv, so a file spells it plainly too.
    """
    shape = node.shape
    if value is None or shape in (Shape.SEQ, Shape.FIXED, Shape.WHOLE_MAP):
        return native(value)
    if shape is Shape.LEAF:
        word = cast_word(node, value)
        return native(value) if word is None else {"__cast__": word, "__value__": cast_text(value)}
    if shape is Shape.OPTIONAL:
        return cast_native(node.children[0], value)
    return {segment: cast_native(child, item) for child, item, segment in parts(node, value)}


def spell_file(value: Any, fmt: str, *, node: Node | None = None) -> str:
    """The text of a *fmt* configuration file holding *value*, written by the format's own library.

    Given the root *node*, each leaf a cast word names is written as the file's cast (:func:`cast_native`).
    """
    data = native(value) if node is None else cast_native(node, value)
    if fmt == "yaml":
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    if fmt == "json":
        return json.dumps(data, indent=2)
    if fmt == "toml":
        return tomli_w.dumps(cast("dict[str, Any]", data))
    msg = f"unknown format {fmt!r}"
    raise ValueError(msg)
