# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Expression resolution for ${...} field references and computations.

Dev Notes:
    docs-dev/architecture/expressions/README.md
"""

from __future__ import annotations

import ast
import contextlib
import copy
import io
import keyword
import math
import operator
import re
import sys
import tokenize
import unicodedata
from collections.abc import Hashable
from functools import lru_cache
from graphlib import CycleError, TopologicalSorter
from itertools import accumulate
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

from confarg import _defaults
from confarg._depth import Copies, positions_below
from confarg._listops import (
    ListOp,
    MergeDict,
    SetItems,
    _copied_if_changed,
    _copied_list,
    _holds_list_ops,
    _list_index,
)
from confarg.exceptions import (
    CircularReferenceError,
    ConfargError,
    ExpressionEvalError,
    MissingReferenceError,
    UnsafeExpressionError,
    _failure_text,
    _in_expression,
    _spell_field_path,
    _spelled_where,
)

#: A position in the data, one segment per key or list index: a dict key as the data holds it
#: (YAML's ``{0: x}`` the integer, a caller's dict any key), a list element by its position as
#: text, a pending op by its marker. Segments are never joined into a dotted string, which a key
#: holding a dot (``example.com``) would make ambiguous.
_Path = tuple[Hashable, ...]


def _spell_path(path: Sequence[Hashable]) -> str:
    """Return *path* as a message names it: its segments joined by dots, a pending list op by its file spelling."""
    return ".".join(map(str, path))


#: A Python string literal, triple-quoted or not. A backslash escapes the next
#: character whatever the prefix (``r'\''`` is one literal), so a prefix never moves
#: where a literal ends, which is all delimiting needs to know.
_STRING_LITERAL_RE = re.compile(r"""('''|\"\"\"|'|")(?:\\.|(?!\1)[^\\])*\1""", re.DOTALL)

#: The characters that can close an expression body or hide a brace from it.
_BODY_DELIMITER_RE = re.compile(r"""[{}'"]""")


class _ExpressionSpan(NamedTuple):
    """One ``${...}`` found in a string, or a ``$${...}`` escape of one."""

    start: int
    end: int
    #: The text between the braces; ``None`` for an escape, which is never evaluated.
    body: str | None


def _body_end(text: str, start: int) -> int | None:
    """Index of the ``}`` closing the expression body that begins at *start*.

    That is the first ``}`` outside a string literal and outside a brace pair the body
    opened itself, as for an f-string replacement field. ``None`` when nothing closes
    the body, including when a string literal in it is never closed.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#delimiting-an-expression
    """
    depth = 0
    index = start
    while (delimiter := _BODY_DELIMITER_RE.search(text, index)) is not None:
        char = delimiter.group()
        index = delimiter.end()
        if char == "{":
            depth += 1
        elif char == "}":
            if not depth:
                return delimiter.start()
            depth -= 1
        else:
            literal = _STRING_LITERAL_RE.match(text, delimiter.start())
            if literal is None:
                return None
            index = literal.end()
    return None


def _find_expressions(text: str) -> Iterator[_ExpressionSpan]:
    """Yield each ``${...}`` and ``$${...}`` escape of *text*, left to right.

    An escape is delimited exactly like the expression it spells, and a ``${`` whose
    body is empty or never closed is plain text.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#delimiting-an-expression
    """
    search = 0
    while (opening := text.find("${", search)) != -1:
        end = _body_end(text, opening + 2)
        escaped = opening > 0 and text[opening - 1] == "$"
        if end is None or (end == opening + 2 and not escaped):
            search = opening + 1
            continue
        if escaped:
            yield _ExpressionSpan(opening - 1, end + 1, None)
        else:
            yield _ExpressionSpan(opening, end + 1, text[opening + 2 : end])
        search = end + 1


def _rewrite_spans(text: str, spans: Iterable[_ExpressionSpan], replace: Callable[[_ExpressionSpan], str]) -> str:
    """Rebuild *text*, each span of *spans* replaced by what *replace* answers for it.

    The text before the first span, between two spans and after the last is kept as
    written. What one span becomes — an escape included — is *replace*'s to answer.
    """
    out: list[str] = []
    last = 0
    for span in spans:
        out.append(text[last : span.start])
        out.append(replace(span))
        last = span.end
    out.append(text[last:])
    return "".join(out)


def _escape_text(text: str, span: _ExpressionSpan) -> str:
    """Return the literal the escape *span* of *text* resolves to: the escape without its first ``$``."""
    return text[span.start + 1 : span.end]


def escape_expressions(text: str) -> str:
    """Return *text* spelled so that resolution gives *text* back, byte for byte.

    Every ``${...}`` becomes the ``$${...}`` escape of it, and every escape gains one more
    ``$``, which resolution takes off again. A ``${`` that is no expression is left as
    written, so it stays no expression, and a text holding none is *text* itself, so an argv
    token stays one.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#delimiting-an-expression
    """
    spans = list(_find_expressions(text))
    return _rewrite_spans(text, spans, lambda span: "$" + text[span.start : span.end]) if spans else text


def _map_text(data: Any, rewrite: Callable[[str, _Path], str], path: _Path = ()) -> Any:
    """Return *data* with each string value replaced by what *rewrite* answers for it and its position.

    The walk is the one resolution scans (:func:`_collect_expressions`): a dict's values and a
    list's items, never a key. A container nothing in which is rewritten is handed back itself,
    so the result shares with *data* every part it does not change.
    """
    if isinstance(data, dict):
        mapped = {k: _map_text(v, rewrite, (*path, k)) for k, v in data.items()}
        return _copied_if_changed(data, mapped)
    if isinstance(data, list):
        items = [_map_text(v, rewrite, (*path, i)) for i, v in enumerate(data)]
        return _copied_if_changed(data, items)
    return rewrite(data, path) if isinstance(data, str) else data


def escape_data(data: Any) -> Any:
    """Return *data* spelled so that resolution gives it back: each string value escaped, each key as written.

    A key is never escaped, since resolution never reads one. A part holding nothing to
    escape is shared with *data*.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#text-spelling-an-expression-is-written-escaped
        docs-dev/architecture/design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution
    """
    return _map_text(data, lambda text, _path: escape_expressions(text))


def unescape_data(data: Any, keep: Keeper | None = None) -> Any:
    """Return *data* as resolution gives it back when it holds no ``${...}``: each escape read as its text.

    The inverse of :func:`escape_data`, for a reader that evaluates nothing: each ``$${...}``
    loses one ``$``, as resolution's interpolation takes it off, and each key is read as
    written. A part holding no escape is shared with *data*. A ``${...}`` is refused, since
    reading it as its text would build what resolution does not; a root set whole, under
    ``__root__``, is named as the root. *keep* is resolution's hook of that name: what a
    string holding an escape leaves, given it as written and its text; the text when omitted.

    Raises:
        ConfargError: If a string value holds a ``${...}``, naming its position.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution
    """
    kept: Keeper = keep or _keep_text

    def read(text: str, path: _Path) -> str:
        spans = list(_find_expressions(text))
        if not spans:
            return text
        if (live := next((s for s in spans if s.body is not None), None)) is not None:
            at = path[1:] if path[:1] == (_defaults.ROOT_KEY,) else path
            where = f"The value at '{_spell_field_path(tuple(k if isinstance(k, int) else str(k) for k in at))}'"
            msg = (
                f"{where if at else 'The root value'} holds the expression {text[live.start : live.end]}, which"
                " from_dict() does not resolve: build() resolves it, or pass the dict through resolve() first."
            )
            raise ConfargError(msg)
        return kept(text, _rewrite_spans(text, spans, lambda span: _escape_text(text, span)))

    return _map_text(data, read)


def contains_expression(value: object) -> bool:
    """Return ``True`` when expression resolution would rewrite *value*.

    Matches both a real ``${...}`` and an escaped ``$${...}`` (which resolution
    unescapes to a literal ``${...}``). Every check that inspects a value before
    ``build()`` must use this predicate to leave such values untouched.

    Dev Notes:
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
    """
    return isinstance(value, str) and next(_find_expressions(value), None) is not None


def is_whole_expression(value: object) -> bool:
    """Return ``True`` when *value* is one ``${...}`` and nothing around it, which resolves to whatever it reads.

    Only such a string can stand for a list, a dict or a struct: an interpolation always
    resolves to a string, and an escape to its literal text.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value
    """
    if not isinstance(value, str):
        return False
    spans = list(_find_expressions(value))
    return len(spans) == 1 and spans[0].body is not None and (spans[0].start, spans[0].end) == (0, len(value))


# Whitelisted free functions
_SAFE_FUNCTIONS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "ceil": math.ceil,
    "floor": math.floor,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "len": len,
}

# Whitelisted path functions: called on the path their argument spells, never on its value
_PATH_FUNCTIONS: frozenset[str] = frozenset({"key"})

# Whitelisted string methods
_SAFE_METHODS: set[str] = {
    "upper",
    "lower",
    "strip",
    "split",
    "replace",
    "startswith",
    "endswith",
    "join",
}

# Allowed AST node types
_ALLOWED_NODES: set[type] = {
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.BinOp,
    ast.UnaryOp,
    ast.Compare,
    ast.BoolOp,
    ast.Call,
    ast.IfExp,
    ast.Load,
    # Operator nodes
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.And,
    ast.Or,
}

# Binary operator dispatch
_BINOP_MAP: dict[type, Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

# Unary operator dispatch
_UNARYOP_MAP: dict[type, Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

# Comparison operator dispatch
_CMPOP_MAP: dict[type, Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


#: The most characters, bytes or items a computed str, bytes or collection may hold.
_MAX_LENGTH = 1_000_000

#: The most one resolution may compute in total, every computed value's size summed.
_BUDGET = 10_000_000

#: One conversion of a printf-style format: its mapping key, width and precision, and type.
_FORMAT_SPEC_RE = re.compile(
    r"%(?:\((?P<key>[^)]*)\))?[#0\- +]*(?P<width>\*|\d+)?(?:\.(?P<precision>\*|\d*))?[hlL]?(?P<type>.)",
)


def _max_digits() -> int:
    """Return the most digits a computed int may have: the interpreter's own int-to-str limit.

    An int with more digits cannot be interpolated nor dumped, which both call ``str()``.
    With the limit off (0), :data:`_MAX_LENGTH` bounds the digits instead.
    """
    return sys.get_int_max_str_digits() or _MAX_LENGTH


@lru_cache(maxsize=8)
def _power_of_ten(exponent: int) -> int:
    """Return ``10 ** exponent``, which an int has more than *exponent* digits from."""
    return 10**exponent


class _Size(NamedTuple):
    """How large a value is, in which unit, and the most an expression may compute of it."""

    size: int
    unit: str
    limit: int | None


def _measure(value: Any) -> _Size:
    """Return the size of *value*: a str's or a collection's length, an int's digits, a path's text.

    The one measure of a computed value, for its cap and for the budget. A value of any other
    type has no size of its own (1, no cap): no source can produce one, so it came from the
    application, whose types are trusted.
    """
    if isinstance(value, int):
        magnitude = abs(value)
        digits = max(1, math.ceil(magnitude.bit_length() * math.log10(2)))
        cap = _max_digits()
        if digits > cap and magnitude < _power_of_ten(cap):  # the estimate can be one too high
            digits = cap
        return _Size(digits, "digits", cap)
    if isinstance(value, str | PurePath):
        return _Size(len(str(value)), "characters", _MAX_LENGTH)
    if isinstance(value, bytes | bytearray):
        return _Size(len(value), "bytes", _MAX_LENGTH)
    if isinstance(value, list | tuple | dict | set | frozenset):
        return _Size(len(value), "items", _MAX_LENGTH)
    return _Size(1, "", None)


def _refuse_over(size: int, unit: str, limit: int, *, about: bool = False) -> None:
    """Raise the refusal of a value holding *size* of *unit*, when that is over *limit*."""
    if size > limit:
        msg = f"Result would hold {'about ' if about else ''}{size} {unit}, over the limit of {limit} {unit}"
        raise _RefusedError(msg)


def _charged(namespace: _Namespace, value: Any) -> Any:
    """Return *value*, a value an expression computed, once it is within its cap and the budget.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-computed-value-is-bounded
    """
    size, unit, limit = _measure(value)
    if limit is not None:
        _refuse_over(size, unit, limit)
    namespace.spent += size
    if namespace.spent > _BUDGET:
        msg = f"Expressions computed over {_BUDGET} characters in total, the limit for one configuration"
        raise _RefusedError(msg)
    return value


def _check_binop(op: type, left: Any, right: Any) -> None:
    """Refuse a power or a repetition whose result would be over its cap, before computing it.

    Computing it is the cost: ``10 ** 10 ** 7`` takes seconds and ``'ab' * 10 ** 8`` allocates
    200 MB, while the operands are a few characters. Every other result is measured once
    computed (:func:`_charged`), which costs no more than its operands did.
    """
    if op is ast.Pow and type(left) in {int, bool} and type(right) in {int, bool} and right > 0 and abs(left) > 1:
        cap = _max_digits()
        digits = right * math.log10(abs(left))
        if digits > cap + 1:  # a result just about the cap is computed, then measured exactly
            _refuse_over(math.floor(digits) + 1, "digits", cap, about=True)
    elif op is ast.Mult:
        for seq, times in ((left, right), (right, left)):
            if isinstance(seq, str | bytes | list | tuple) and isinstance(times, int):
                size, unit, limit = _measure(seq)
                _refuse_over(size * times, unit, cast("int", limit))
    elif op is ast.Mod and isinstance(left, str | bytes):
        _refuse_over(_format_floor(left, right), _measure(left).unit, _MAX_LENGTH)


def _format_floor(template: str | bytes, args: Any) -> int:
    """Return the fewest characters printf-style *template* formats *args* to: its length and every width and precision.

    What a conversion adds beyond its width and precision is bounded by its argument's own
    size, so the result is measured once computed; only these numbers, written in the
    template or passed for a ``*``, cost more than the operands.
    """
    text = template.decode("latin-1") if isinstance(template, bytes) else template
    positional = list(args) if isinstance(args, tuple) else [args]
    floor = len(text)
    for spec in _FORMAT_SPEC_RE.finditer(text):
        for part in (spec["width"], spec["precision"]):
            if part == "*":
                star = positional.pop(0) if positional else 0
                floor += star if isinstance(star, int) else 0
            elif part:
                floor += int(part)
    return floor


def _check_method(method: str, receiver: str, args: Sequence[Any]) -> None:
    """Refuse a ``replace`` or a ``join`` whose result would be over the length cap, before computing it."""
    if method == "replace" and len(args) >= 2 and isinstance(args[0], str) and isinstance(args[1], str):  # noqa: PLR2004  # old and new
        old, new = args[0], args[1]
        found = receiver.count(old) if old else len(receiver) + 1
        if len(args) > 2 and isinstance(args[2], int) and args[2] >= 0:  # noqa: PLR2004  # the count
            found = min(found, args[2])
        _refuse_over(len(receiver) + found * max(0, len(new) - len(old)), "characters", _MAX_LENGTH)
    elif method == "join" and len(args) == 1 and isinstance(args[0], str | list | tuple):
        items = [item for item in args[0] if isinstance(item, str)]
        _refuse_over(sum(map(len, items)) + len(receiver) * max(0, len(items) - 1), "characters", _MAX_LENGTH)


def _parse_body(body: str) -> ast.Expression:
    """Parse the text of one ``${...}`` as a Python expression.

    Whitespace around the body is layout, as in an f-string replacement field and for
    :func:`eval`, so ``${ a }`` means ``${a}``; :func:`ast.parse` alone would read the
    leading blank as an indent.

    A body nested deeper than :data:`_MAX_EXPRESSION_DEPTH`, or too deeply for the parser itself,
    raises :class:`_TooDeepError`, a :class:`SyntaxError`, so every parse site treats it as a
    body that does not parse, and no walker after the parse meets a tree it cannot recurse
    through.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#resolution-algorithm
    """
    try:
        tree = ast.parse(body.strip(), mode="eval")
    except (RecursionError, MemoryError) as exc:
        raise _TooDeepError from exc
    if _nests_deeper_than(tree, _MAX_EXPRESSION_DEPTH):
        raise _TooDeepError
    return tree


#: The most expression levels a body may nest, every walker after the parse recursing once
#: or more per level: half of where the first of them gave up on an empty stack.
_MAX_EXPRESSION_DEPTH = 100


def _nests_deeper_than(tree: ast.AST, bound: int) -> bool:
    """Return whether *tree* nests more than *bound* expression nodes, one inside the next.

    Counted without recursing, so the count itself never meets the limit it guards; an
    operator, a context or a keyword is no level.
    """
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, ast.expr):
            depth += 1
            if depth > bound:
                return True
        stack.extend((child, depth) for child in ast.iter_child_nodes(node))
    return False


class _TooDeepError(SyntaxError):
    """A body nested too deeply to walk, refused as a body that does not parse.

    Deeper than :data:`_MAX_EXPRESSION_DEPTH`, or deep enough that the parser itself gives up: with a
    :class:`RecursionError` while it builds the tree, or a :class:`MemoryError` when its own
    stack overflows, never a :class:`SyntaxError`; which one depends on the depth and the
    Python version.
    """


@lru_cache(maxsize=2048)
def _parse_expression(content: str) -> ast.Expression:
    """Parse one ``${...}`` body, as written, into a cached AST.

    Every parse site in resolution goes through here, so a unique expression is parsed at
    most once, and this is the only place anchor markers are swapped for the stand-in
    names that let them parse (:func:`_name_anchor`). The text anywhere else is the text
    the user wrote, so a message quoting it never shows a stand-in. Once parsed, each
    stand-in's id becomes a :class:`_StandIn`, which no name the body writes is. A name
    Python would read as another is refused here too (:func:`_refuse_normalized_names`),
    so no parse site reads ``ﬁle`` as ``file``.

    A stand-in parses and so caches like anything else; what it denotes differs per
    node, which is why :func:`_parse_anchored` rewrites the tree on the way out rather
    than the text on the way in.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#resolution-algorithm
    """
    named, stand_ins = _name_anchor(content)
    tree = _parse_body(named)
    _refuse_normalized_names(named)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in stand_ins:
            node.id = _StandIn(_marker_text(stand_ins[node.id]))
    return tree


class _NormalizedNameError(SyntaxError):
    """A name the body writes that Python reads as another, refused as a body that does not parse."""

    def __init__(self, written: str) -> None:
        self.written = written
        self.read = unicodedata.normalize("NFKC", written)
        super().__init__(f"name {written!r} reads as {self.read!r}")


def _reads_as_written(name: str) -> bool:
    """Return ``True`` when Python reads the identifier *name* as itself.

    Python NFKC-normalizes every identifier it parses (PEP 3131), so ``ﬁle`` is the name
    ``file``; a string is never normalized. The one answer for both directions: a body
    writing such a name is refused (:func:`_refuse_normalized_names`), and a path segment
    is never spelled as one (:func:`_spells_as_name`).

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    return unicodedata.is_normalized("NFKC", name)


def _refuse_normalized_names(body: str) -> None:
    """Raise :class:`_NormalizedNameError` for the first name *body* writes that Python reads as another.

    Each name is checked as the tokenizer sees it, before normalization, which the tree no
    longer shows. Being a :class:`SyntaxError`, the refusal is a body that does not parse to
    every parse site: reference extraction skips it, mounting leaves it as written, and
    validation reports it, pointing at the subscript, the spelling that reads a key as written.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    for ttype, tstr, _, _ in _significant_tokens(body.strip()):
        if ttype == tokenize.NAME and not _reads_as_written(tstr):
            raise _NormalizedNameError(tstr)


#: How an expression reads a value: given the data, the position it is read at (one segment
#: per key or list position, as the data names it) and the value held there, what it reads.
type Reader = Callable[[MergeDict, Sequence[Hashable], Any], Any]

#: How an expression is written into text: given what it evaluated to, what an interpolation
#: stringifies and a computed key spells.
type Writer = Callable[[Any], Any]

#: What a whole expression leaves in the data: given what it evaluated to and its position.
type Leaver = Callable[[Any, _Path], Any]

#: What an interpolation or an escape leaves in the data: given the string as written and the
#: text it resolved to, the string to stand there.
type Keeper = Callable[[str, str], str]


def _keep_text(_written: str, text: str) -> str:
    """The :data:`Keeper` a caller who names none gets: the text, whatever was written."""
    return text


class KeyReading(Protocol):
    """How a caller that knows the data's types reads its keys: which key a segment means, and which ``key()`` names.

    Both are asked of a node by its position, one segment per key or list position as the
    data names it, so a type walk can step to it. Without one, a segment reaches the key it
    spells and ``key()`` returns the key the data holds.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-segment-reads-the-key-it-means
    """

    def held(self, data: MergeDict, path: _Path, part: Hashable) -> tuple[Hashable, ...]:
        """Return the keys the node *data* holds at *path* holds what *part* means under; it reaches one alone.

        A list's are positions, each an ``int``. Asked only for a segment the node holds under
        no key it spells.
        """
        ...

    def named(self, data: MergeDict, path: _Path, key: Hashable) -> Hashable | None:
        """Return the key ``key()`` gives for *key* of the node *data* holds at *path*, ``None`` for the key itself."""
        ...


#: What a node holding a pending list op becomes once every expression below it resolved: given
#: the data, the node's position and the node, the value to stand there (the node itself for none).
type Settler = Callable[[MergeDict, _Path, MergeDict], Any]


class _Namespace(dict[Any, Any]):
    """The data expressions read and are written back into, with how a value is read and written.

    Without a reader or a writer, a value is read and written as it is: the engine knows no
    type, and a caller that does (``build()``, ``resolve()``) gives both.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """

    def __init__(  # noqa: PLR0913  # each is one way the caller's types reach the engine
        self,
        data: MergeDict,
        *,
        read: Reader | None = None,
        write: Writer | None = None,
        copies: Copies | None = None,
        leave: Leaver | None = None,
        keep: Keeper | None = None,
        key_reading: KeyReading | None = None,
    ) -> None:
        super().__init__(data)
        self.read = read
        self.key_reading = key_reading
        self.write: Writer = write or (lambda value: value)
        self.leave: Leaver = leave or (lambda value, _: self.write(value))
        self.keep: Keeper = keep or _keep_text
        #: The position of the expression being resolved.
        self.at: _Path = ()
        #: The size of everything this resolution has computed so far (:func:`_charged`).
        self.spent = 0
        #: The copy budget of the configuration being resolved, which every read charges (:func:`_read_through`).
        self.copies = Copies() if copies is None else copies


def resolve_expressions(  # noqa: PLR0913  # each is one way the caller's types reach the engine
    data: dict[Any, Any],
    *,
    read: Reader | None = None,
    write: Writer | None = None,
    leave: Leaver | None = None,
    keep: Keeper | None = None,
    settle: Settler | None = None,
    copies: Copies | None = None,
    key_reading: KeyReading | None = None,
) -> MergeDict:
    """Resolve ${...} expressions in a merged config dict.

    Args:
        data: The merged configuration dict.
        read: What an expression reads of the value at a position; the value itself when omitted.
        write: What an interpolation stringifies and a computed key spells; the value itself
            when omitted.
        leave: What a whole expression leaves in the data, given the value and its position;
            what *write* writes when omitted.
        keep: What an interpolation or an escape leaves, given the string as written and the
            text it resolved to; the text itself when omitted.
        settle: What a node holding a pending list op becomes once the last expression below
            it resolved, before anything reading the node does; left as it is when omitted.
        copies: The copy budget of the configuration being resolved, which each read charges;
            one of its own when omitted.
        key_reading: Which key a segment means and which ``key()`` names; the key spelled and
            the key held when omitted.

    Returns:
        *data* itself when it holds no expression. Otherwise a new dict with every ${...}
        expression string replaced by its value, which shares with *data* every part no
        expression is written in: only the dicts and lists on an expression's path are new.

    Raises:
        CircularReferenceError: If expression references form a cycle.
        UnsafeExpressionError: If an expression contains disallowed constructs.
        MissingReferenceError: If an expression references a field that does not exist.
        ExpressionEvalError: If an expression fails at runtime.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#resolution-copies-only-what-it-writes
    """
    # 1. Scan for expressions
    expr_fields = _scan_expressions(data)
    if not expr_fields:
        return data

    data = _Namespace(data, read=read, write=write, copies=copies, leave=leave, keep=keep, key_reading=key_reading)
    _copy_written_paths(data, expr_fields)

    # 2. Extract references and build dependency graph
    deps = _dependency_graph(data, expr_fields)

    # 3. Topological sort
    order = _topological_sort(deps)

    # 4. Validate AST for all expressions
    for path in order:
        raw_str = expr_fields[path]
        for span in _find_expressions(raw_str):
            if span.body is not None:  # not escaped
                try:
                    _validate_ast(span.body)
                except _RefusedError as exc:
                    raise UnsafeExpressionError.refused(raw_str[span.start : span.end], str(exc)) from exc.__cause__

    # 5. Resolve in order, building namespace incrementally; a node of pending ops settles
    # once the last expression below it has, and every reader of it is ordered after that one.
    unresolved = _pending_counts(data, expr_fields) if settle is not None else {}
    for path in order:
        raw_str = expr_fields[path]
        try:
            result = _resolve_single(raw_str, data, path)
        except MissingReferenceError as miss:
            miss.parts = _scan_path(data, miss.parts)
            raise
        _set_nested_by_path(data, path, result)
        if settle is not None:
            _settle_pending(data, path, unresolved, settle)

    return dict(data)


def _copy_written_paths(data: MergeDict, paths: Iterable[_Path]) -> None:
    """Replace each dict and list below the root of *data* that a path of *paths* steps into by a copy of it.

    A node is copied once per position it stands at, so a part the caller's data holds at two
    positions becomes two, each written by the expressions at its own. A copy is a plain dict or
    list, a set default's items staying marked (:class:`~confarg._listops.SetItems`), as every
    walker rebuilds a node it changes; every other value stays the caller's own.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#resolution-copies-only-what-it-writes
    """
    copied: set[_Path] = set()
    for path in paths:
        node: Any = data
        for depth, part in enumerate(path[:-1], start=1):
            key = part if isinstance(node, dict) else int(cast("str", part))  # an element's position, never an op
            if path[:depth] not in copied:
                child = node[key]
                node[key] = dict(child) if isinstance(child, dict) else _copied_list(child, child)
                copied.add(path[:depth])
            node = node[key]


def _pending_prefixes(data: MergeDict, path: Sequence[Hashable], *, crossed: bool = False) -> list[_Path]:
    """Return the prefixes of *path* at which *data* holds a node of pending list ops, outermost first.

    The walk follows the data as it stands, a list element by its position, and stops where
    the path leaves it. With *crossed*, only the nodes the path reads as the value they settle
    into: one it ends at, or leaves by a segment that is no op. A path stepping through the op
    itself, as an anchor spells one from inside an item the op holds, reads the op's own items.
    """
    found: list[_Path] = []
    node: Any = data
    for depth, part in enumerate(path):
        if _holds_list_ops(node) and not (crossed and isinstance(part, ListOp)):
            found.append(tuple(path[:depth]))
        try:
            _, node = _step(node, part, path)
        except MissingReferenceError:
            return found
    if _holds_list_ops(node):
        found.append(tuple(path))
    return found


def _pending_counts(data: MergeDict, expr_fields: dict[_Path, str]) -> dict[_Path, int]:
    """Count, for each node of pending list ops, the expressions below it still to resolve."""
    counts: dict[_Path, int] = {}
    for path in expr_fields:
        for prefix in _pending_prefixes(data, path):
            counts[prefix] = counts.get(prefix, 0) + 1
    return counts


def _settle_pending(data: _Namespace, path: _Path, unresolved: dict[_Path, int], settle: Settler) -> None:
    """Settle each node of pending ops above *path* that the expression just resolved was the last below.

    The innermost first, so an outer node settles over what its inner ones became.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#a-patch-over-an-expression-patches-its-value
    """
    for prefix in sorted((p for p in unresolved if path[: len(p)] == p), key=len, reverse=True):
        unresolved[prefix] -= 1
        if unresolved[prefix]:
            continue
        del unresolved[prefix]
        node = _get_nested(data, prefix)
        settled = settle(data, prefix, node)
        if settled is not node:
            _set_nested_by_path(data, prefix, settled)


def _scan_expressions(data: MergeDict) -> dict[_Path, str]:
    """Return each string of *data* resolution would rewrite, by its position, one segment per key or list index.

    ``{"a.b": "${x}"}`` is at ``("a.b",)``, ``{"a": {"b": "${x}"}}`` at ``("a", "b")``.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-position-is-a-sequence-of-segments
    """
    result: dict[_Path, str] = {}
    for key, value in data.items():
        _collect_expressions(value, (key,), result)
    return result


def _collect_expressions(value: Any, path: _Path, out: dict[_Path, str]) -> None:
    """Recursively collect expression strings from a value into *out*."""
    if isinstance(value, dict):
        for k, v in value.items():
            _collect_expressions(v, (*path, k), out)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _collect_expressions(item, (*path, str(i)), out)
    elif contains_expression(value):
        out[path] = value


def _dependency_graph(data: MergeDict, expr_fields: dict[_Path, str]) -> dict[_Path, set[_Path]]:
    """Map each expression's path to the paths of the expressions it reads, which resolve first.

    A reference reads every expression its path reaches, not just one sitting exactly there:
    any below it, since ``${svc}`` hands on or stringifies the whole subtree, and one above
    it, since ``${a.b.c}`` reads into what ``a.b`` resolves to. A reference to an ancestor
    of the expression that makes it therefore reads that expression itself, the cycle it is;
    the root, ``()``, is an ancestor of every expression. The reference is first named as
    the scan names it (:func:`_scan_path`), so ``xs[-1]`` reaches the element the scan calls
    ``xs.1``.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#a-reference-reads-everything-its-path-reaches
    """
    below: dict[_Path, list[_Path]] = {}
    for path in expr_fields:
        for depth in range(len(path) + 1):
            below.setdefault(path[:depth], []).append(path)
    deps: dict[_Path, set[_Path]] = {}
    for path, raw_str in expr_fields.items():
        read: set[_Path] = set()
        for ref in _extract_references(raw_str, path):
            named, missed = _scan(data, ref)
            segments = (*named, *missed)
            read.update(below.get(segments, ()))
            read.update(segments[:depth] for depth in range(1, len(segments)) if segments[:depth] in expr_fields)
            # A node of pending ops is read as the value it settles into, which every
            # expression below it makes.
            read.update(p for prefix in _pending_prefixes(data, segments, crossed=True) for p in below.get(prefix, ()))
            # A node below a class key still an expression has no type yet: a segment it holds
            # under no key it spells may reach any key of it once the class is known.
            classes = {(*named[:depth], _defaults.CLASS_KEY) for depth in range(len(named))} if missed else set()
            if pending := classes & expr_fields.keys():
                read.update(pending, below.get(named, ()))
        deps[path] = read
    return deps


def _scan_path(data: MergeDict, parts: Sequence[Hashable]) -> _Path:
    """Return the path *parts* reads in *data*, named as :func:`_scan_expressions` names it.

    Each segment is taken by :func:`_step`, the walk evaluation reads the value with, so the
    name is that of the node evaluation will reach: ``xs[-1]`` is ``xs.1`` in a two-item list.
    From the first segment *data* does not answer on — a missing key, or one inside an
    expression's value, unknown until it resolves — the path is kept as written.
    """
    named, missed = _scan(data, parts)
    return (*named, *missed)


def _scan(data: MergeDict, parts: Sequence[Hashable]) -> tuple[_Path, _Path]:
    """Return the segments of *parts* *data* answers on, as :func:`_scan_path` names them, and the rest as written."""
    named: list[Hashable] = []
    current: Any = data
    for depth, part in enumerate(parts):
        try:
            segment, current = _step(current, part, parts, spelled=True, held=_held_at(data, named))
        except MissingReferenceError:
            return tuple(named), tuple(parts[depth:])
        named.append(segment)
    return tuple(named), ()


def _extract_references(expr_str: str, node_path: _Path = ()) -> set[_Path]:
    """Extract the field paths referenced in expression string, one segment per key or index.

    *node_path* is where the expression sits, which is what an anchor stand-in is
    resolved against, so the paths returned are absolute either way. A path is kept as
    spelled: naming it as the data does is :func:`_scan_path`'s business.

    Returns:
        Set of paths (e.g. ``{("db", "host"), ("db", "port")}``).
    """
    refs: set[_Path] = set()
    for span in _find_expressions(expr_str):
        if span.body is None:
            continue  # escaped $${...}
        try:
            tree = _parse_anchored(span.body, node_path)
        except SyntaxError:
            continue
        _collect_names(tree, refs)
    return refs


def _function_name(node: ast.Call) -> str | None:
    """Return the name of the free function *node* calls, or ``None`` for any other callee.

    The one place a name is read as a function: the callee of a call. Anywhere else — an
    operand, an argument, a method receiver, the base of a dotted path — a name is a config
    key, even one spelled like a whitelisted function, so ``${max}`` reads the key ``max``
    and ``${max(max, 5)}`` calls the builtin on it. The rule is syntactic, so the
    mount-time prefixer applies it without seeing the data.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-function-is-named-only-by-a-call
    """
    return node.func.id if isinstance(node.func, ast.Name) else None


def _method_name(node: ast.Call) -> str | None:
    """Return the name of the method *node* calls, or ``None`` when its callee is no attribute.

    The one place a call is read as a method call: ``<receiver>.<name>(...)``. Its callee is
    never a config path, so ``x.upper()`` reads ``x`` and calls ``upper`` on it, even when
    ``x`` holds a key ``upper``; validation checks the name, evaluation the receiver.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-method-is-a-string-method
    """
    return node.func.attr if isinstance(node.func, ast.Attribute) else None


def _collect_names_from_call(node: ast.Call, refs: set[_Path]) -> None:
    """Collect field references from a Call node: its arguments, and its callee unless that names a function.

    A method call depends on its receiver, never on the path its callee spells, and a path
    function on nothing: it reads where its argument is, not what it holds.
    """
    if _function_name(node) in _PATH_FUNCTIONS:
        return
    if _method_name(node) is not None:
        _collect_names(cast("ast.Attribute", node.func).value, refs)
    elif _function_name(node) is None:
        _collect_names(node.func, refs)
    for arg in node.args:
        _collect_names(arg, refs)
    for kw in node.keywords:
        _collect_names(kw.value, refs)


def _collect_names(node: ast.AST, refs: set[_Path]) -> None:
    """Collect Name nodes and the config paths of Attribute/Subscript chains as field references.

    A stand-in :class:`_AnchorResolver` left in the tree names the configuration root, the
    empty path.
    """
    if isinstance(node, ast.Name):
        refs.add(() if _anchor_dot_count(node.id) is not None else (node.id,))
        return
    if isinstance(node, ast.Attribute | ast.Subscript):
        parts = _attribute_chain(node)
        if parts is not None:
            refs.add(tuple(parts))
        else:
            for child in ast.iter_child_nodes(node):
                _collect_names(child, refs)
        return
    if isinstance(node, ast.Call):
        _collect_names_from_call(node, refs)
        return
    for child in ast.iter_child_nodes(node):
        _collect_names(child, refs)


def _ast_int_value(node: ast.AST) -> int | None:
    """Return the integer value of an AST node if it is an int literal or -int literal (a bool is neither)."""
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and type(node.operand.value) is int
    ):
        return -node.operand.value
    return None


def _key_segment(key: object) -> str | ListOp | None:
    """Return the path segment the subscript key *key* spells, or ``None`` when it spells none.

    A string is the key itself (``'web-1'``), an integer the list index (``0``, ``-1``); a
    bool, a float or any other key is no segment. Asked of a constant key by
    :func:`_subscript_segment` and of an evaluated one by :func:`_segment`, so ``svc[k]``
    spells the segment ``svc['web']`` does once ``k`` is ``'web'``.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    if isinstance(key, ListOp):
        return key  # a pending list op, which only a node anchor inside its value reads through
    return str(key) if isinstance(key, str) or type(key) is int else None


def _subscript_segment(index: ast.expr) -> str | ListOp | None:
    """Return the path segment a subscript's *index* spells, or ``None`` for a computed one.

    A string constant is the key itself (``['web-1']``), an integer constant the list index
    (``[0]``, ``[-1]``).
    """
    return _key_segment(index.value if isinstance(index, ast.Constant) else _ast_int_value(index))


def _segment(node: ast.Attribute | ast.Subscript, namespace: _Namespace | None = None) -> str | ListOp | None:
    """Return the one path segment *node* adds to its base, or ``None`` when it spells none.

    A dot's name, or what :func:`_subscript_segment` reads in a subscript's index. A computed
    index spells no segment, unless *namespace* is given: it is then evaluated against it and
    spells what :func:`_key_segment` reads in its value as the namespace writes it, so an
    enum member spells the key its dump form is.
    """
    if isinstance(node, ast.Attribute):
        return node.attr
    segment = _subscript_segment(node.slice)
    if segment is None and namespace is not None:
        return _key_segment(namespace.write(_evaluate_ast(node.slice, namespace)))
    return segment


def _attribute_chain(
    node: ast.Attribute | ast.Subscript,
    namespace: _Namespace | None = None,
) -> list[str | ListOp] | None:
    """Return the config path *node* reads, segment by segment, or ``None`` when it reads none.

    The one answer to "which config path does this node read?": a dot and a constant
    subscript each spell one segment, so ``db.host``, ``db['host']`` and ``db["host"]`` are
    ``["db", "host"]``, ``servers[0].host`` is ``["servers", "0", "host"]`` and
    ``svc['web-1']`` is ``["svc", "web-1"]``. ``None`` when the chain is not rooted at a name
    (``f(x).a``), or when a subscript is computed (``svc[k]``) and no *namespace* is given.
    Reference collection asks it of the syntax alone; evaluation passes its *namespace*, so
    a computed key spells the segment its value does (``["svc", "web"]`` once ``k`` is
    ``'web'``), and ``None`` only when that value is no segment.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    parts: list[str | ListOp] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute | ast.Subscript):
        segment = _segment(current, namespace)
        if segment is None:
            return None
        parts.append(segment)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    parts.reverse()
    return parts


def _topological_sort(deps: dict[_Path, set[_Path]]) -> list[_Path]:
    """Topologically sort *deps* with ``graphlib.TopologicalSorter``.

    Raises CircularReferenceError on cycles, naming every node the cycle leaves
    unresolved.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#resolution-algorithm
    """
    sorter = TopologicalSorter()
    for node in deps:
        # Every node first, in *deps* order: ``get_ready`` releases a batch in the
        # order nodes were registered, and a dependency mentioned before its key
        # would otherwise take that key's place in the batch.
        sorter.add(node)
    for node, node_deps in deps.items():
        for dep in node_deps:
            sorter.add(node, dep)
    # prepare() raises CycleError but get_ready() still releases every node the cycle does not block.
    with contextlib.suppress(CycleError):
        sorter.prepare()
    order: list[_Path] = []
    while batch := sorter.get_ready():
        order.extend(batch)
        sorter.done(*batch)
    if len(order) != len(deps):
        remaining = set(deps.keys()) - set(order)
        msg = f"Circular reference detected among: {', '.join(sorted(_spell_path(path) for path in remaining))}"
        raise CircularReferenceError(msg)

    return order


class _RefusedError(Exception):
    """What the safety model refuses in one ``${...}``, worded without the expression.

    Only the validation loop in :func:`resolve_expressions` and :func:`_eval_expr` catch it,
    and each raises it as an :class:`~confarg.exceptions.UnsafeExpressionError` quoting the
    expression as written, so no refusal reaches the user without its expression.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#a-refusal-names-its-expression
    """

    @classmethod
    def indirect_call(cls) -> _RefusedError:
        """Return the refusal of a call whose callee is neither a function name nor a method."""
        return cls("Indirect function calls are not allowed")


def _validate_ast(body: str) -> None:
    """Parse the ``${...}`` *body* and check its AST holds only allowed nodes and calls.

    Raises :class:`_RefusedError` for a body that does not parse, the parser's own error as
    its cause, and for a disallowed construct.
    """
    try:
        tree = _parse_expression(body)
    except _NormalizedNameError as exc:
        msg = (
            f"Name {exc.written!r} reads as {exc.read!r}, as Python normalizes names (NFKC): write"
            f" {exc.read!r}, or read the key as written with a subscript, [{exc.written!r}] or"
            f" ::[{exc.written!r}] at the root"
        )
        raise _RefusedError(msg) from exc
    except _TooDeepError as exc:
        msg = "Too deeply nested to parse"
        raise _RefusedError(msg) from exc
    except SyntaxError as exc:
        msg = "Invalid syntax"
        raise _RefusedError(msg) from exc

    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODES:
            msg = f"Disallowed construct: {type(node).__name__}"
            raise _RefusedError(msg)
        # Check for dunder attribute access
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            msg = f"Access to dunder attribute '{node.attr}' is not allowed"
            raise _RefusedError(msg)
        # Check function calls are whitelisted
        if isinstance(node, ast.Call):
            _validate_call(node)


def _validate_call(node: ast.Call) -> None:
    """Validate that a Call node targets a whitelisted function/method."""
    function = _function_name(node)
    if function in _PATH_FUNCTIONS:
        _validate_path_call(node, function)
    elif function is not None:
        if function not in _SAFE_FUNCTIONS:
            msg = f"Function '{function}' is not allowed"
            raise _RefusedError(msg)
    elif (method := _method_name(node)) is not None:
        if method not in _SAFE_METHODS:
            msg = f"Method '{method}' is not allowed"
            raise _RefusedError(msg)
    else:
        raise _RefusedError.indirect_call()


def _validate_path_call(node: ast.Call, function: str) -> None:
    """Validate that the path function *node* calls takes one argument, spelling a path.

    The argument is never evaluated, so a computed key (``svc[k]``) or any other operand
    has no path to give.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-path-function-reads-a-position-not-a-value
    """
    if len(node.args) != 1 or node.keywords:
        msg = f"Function '{function}' takes exactly one argument, a path"
        raise _RefusedError(msg)
    arg = node.args[0]
    if not isinstance(arg, ast.Name) and not (isinstance(arg, ast.Attribute | ast.Subscript) and _attribute_chain(arg)):
        msg = f"Function '{function}' takes a path, such as {function}(.) or {function}(a.b), not a computed value"
        raise _RefusedError(msg)


def _eval_key(arg: ast.expr, namespace: _Namespace) -> Any:
    """Return the key the path *arg* spells is filed under: a dict key, or a list element's position.

    The value at the path is never read, only the container holding it. An anchor stand-in
    left in the tree names the configuration root, which has no key, and a pending list op
    or an item one holds has none until construction applies the op; both are refused. A
    dict key no string spells (YAML's ``{0: x}``) is reached by its digits, as a read reaches
    it (:func:`_step`), and is returned as the integer it equals.

    Raises:
        MissingReferenceError: If the path reaches nothing.
        ValueError: If the path is the configuration root, a pending op, or an item one holds.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-path-function-reads-a-position-not-a-value
    """
    if isinstance(arg, ast.Name):
        if _anchor_dot_count(arg.id) is not None:
            msg = "the configuration root has no key"
            raise ValueError(msg)
        return _named_key(namespace, (), namespace, arg.id, [arg.id])
    node = cast("ast.Attribute | ast.Subscript", arg)
    parts = cast("list[str | ListOp]", _attribute_chain(node, namespace))
    if any(isinstance(part, ListOp) for part in parts[-2:]):
        msg = f"{_spell_path(parts)} is held by a pending list op, and has no key until it is applied"
        raise ValueError(msg)
    container: Any = namespace
    named: list[Hashable] = []
    for part in parts[:-1]:
        # The whole path, so a miss names it as a read does.
        segment, container = _step(container, part, parts, spelled=True, held=_held_at(namespace, named))
        named.append(segment)
    return _named_key(namespace, tuple(named), container, parts[-1], parts)


def _named_key(
    namespace: _Namespace,
    path: _Path,
    container: Any,
    part: Hashable,
    parts: Sequence[Hashable],
) -> Any:
    """Return the key ``key()`` gives for the segment *part* of *container*, which *namespace* holds at *path*.

    The key the caller's key reading names (:meth:`KeyReading.named`), else the key the data
    holds it under: a list element's position, an ``int``, or the dict key.
    """
    segment, _ = _step(container, part, parts, spelled=True, held=_held_at(namespace, path))
    reading = namespace.key_reading
    if reading is not None and (named := reading.named(namespace, path, segment)) is not None:
        return named
    if isinstance(container, list | tuple):
        return int(cast("str", segment))  # a position, which _step names as a string
    return segment


def _eval_name(node: ast.Name, namespace: _Namespace) -> Any:
    """Read the config key *node* names; a callee never reaches here (see :func:`_function_name`)."""
    if (node.id in _SAFE_FUNCTIONS or node.id in _PATH_FUNCTIONS) and node.id not in namespace:
        raise MissingReferenceError.uncalled(node.id, "function", node.id, node.id)
    return _read_value(namespace, [node.id])


def _read_value(namespace: _Namespace, parts: Sequence[Hashable]) -> Any:
    """Return what an expression reads at the config path *parts*: the value there, as the namespace reads it.

    Every expression the read reaches has resolved, since the dependency graph orders it
    first, so the reader never meets one: text spelling ``${...}`` is a literal.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    value = _read_through(namespace, parts)
    if namespace.read is None:
        return value
    return namespace.read(namespace, _scan_path(namespace, parts), value)


def _read_through(namespace: _Namespace, parts: Sequence[Hashable]) -> Any:
    """Return the value at *parts*, refusing one that a pending list op holds or that holds one.

    A node of ops no type applied before resolution has no list to read: the op dict is never
    handed out as if it were the value. A segment naming the op itself, which only an anchor
    spells from inside an item the op holds, steps through it.

    The positions below the value are charged to the configuration's copy budget before
    anything walks it, whatever the expression makes of it.

    Raises:
        MissingReferenceError: If *parts* reaches nothing, crosses or reaches pending list ops, or
            names a position of a set default, which holds its items in no order.
        _RefusedError: If the read takes the configuration past ``_depth.MAX_COPIED`` copied positions.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-pending-list-op-is-read-as-its-list
        docs-dev/architecture/design-decisions/a-configuration-copies-at-most-100000-positions.md#what-copies
    """
    current: Any = namespace
    named: list[Hashable] = []
    for depth, part in enumerate(parts):
        if not isinstance(part, ListOp) and _holds_list_ops(current):
            raise MissingReferenceError.pending_list_ops(_spell_path(parts[:depth]))
        container = current
        segment, current = _step(container, part, parts, spelled=True, held=_held_at(namespace, named))
        named.append(segment)
        # An item appended to a set default reads its own members, whichever position it stands at.
        if isinstance(container, SetItems) and namespace.at[: len(named)] != tuple(named):
            raise MissingReferenceError.position_in_a_set(_spell_path(parts[:depth]), _spell_path(parts), parts)
    copied = positions_below(current)
    try:
        namespace.copies.charge(copied, f"read {_spell_path(parts)!r}")
    except ConfargError as exc:  # the budget's own refusal, worded without the expression as every refusal is
        raise _RefusedError(str(exc)) from None
    if (inner := _list_ops_within(current)) is not None:
        raise MissingReferenceError.pending_list_ops(_spell_path((*parts, *inner)))
    return current


def _list_ops_within(value: Any) -> _Path | None:
    """Return where, relative to *value*, the first node of pending list ops stands, ``None`` for none."""
    if _holds_list_ops(value):
        return ()
    children = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, child in children:
        if (inner := _list_ops_within(child)) is not None:
            return (str(key) if isinstance(key, int) else key, *inner)
    return None


class _ValueMissError(LookupError):
    """A subscript no config path answers that misses in the value it indexes, too.

    There is no field to name, so the message names the key or the index looked for, and
    :func:`_eval_expr` wraps it in an :class:`ExpressionEvalError` that quotes the
    expression as written.
    """

    def __init__(self, miss: LookupError, key: object) -> None:
        super().__init__(f"index {key!r} out of range" if isinstance(miss, IndexError) else f"key {key!r} not found")


def _eval_path_or(node: ast.Attribute | ast.Subscript, namespace: _Namespace) -> Any:
    """Read the config path *node* spells; failing that, index its evaluated base by the key it spells.

    The path comes first, so ``svc['web'].host`` reads what ``svc.web.host`` reads, and a
    computed key spells its path once evaluated, so ``svc[k]`` reads what ``svc['web']``
    reads when ``k`` is ``'web'``. What no path answers is Python's own subscript: an index
    into a string (``name[0]``) or a value read as an object, a key that spells no segment
    (``m[flag]``). A dot is that subscript with its name as the key, so ``svc[k].host``
    reads what ``svc[k]['host']`` reads; it is never ``getattr``, so no attribute of a
    value — a bound method above all — is reachable. A path that misses in a dict or a list
    indexes nothing, so the base is never read whole. Its miss is reported, named at the
    segment that missed, rather than a ``KeyError``, as is the path's when the subscript
    fails too, with how to call a string method a dot named, spelled as written
    (:func:`_unparse`): ``.n.upper`` is hinted at as ``.n.upper(...)``, never as the
    absolute path its anchor resolved to. With no path to report, a miss names the key or the
    index it looked for, which :func:`_eval_expr` quotes the expression as written around;
    any other failure (``'int' object is not subscriptable``) keeps Python's own message.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
        docs-dev/architecture/expressions/safety-model.md#a-dot-reads-a-key-never-an-attribute
    """
    parts = _attribute_chain(node, namespace)
    missing: MissingReferenceError | None = None
    if parts is not None:
        try:
            return _read_value(namespace, parts)
        except MissingReferenceError as exc:
            missing = exc
        depth = _container_miss(namespace, parts)
        if depth is not None:
            if depth < len(parts) - 1:
                # The base's own path misses on the same segment, and names that miss as its own.
                _evaluate_ast(node.value, namespace)
            raise _path_miss(node, parts, missing) from None
    base = _evaluate_ast(node.value, namespace)
    key = node.attr if isinstance(node, ast.Attribute) else namespace.write(_evaluate_ast(node.slice, namespace))
    if isinstance(base, SetItems):
        raise MissingReferenceError.position_in_a_set(_unparse(node.value), _unparse(node))
    try:
        return base[key]
    except (AttributeError, LookupError, TypeError) as exc:
        if parts is None:
            if isinstance(exc, LookupError):
                raise _ValueMissError(exc, key) from None
            raise
        raise _path_miss(node, parts, cast("MissingReferenceError", missing)) from None


def _container_miss(data: MergeDict, parts: Sequence[Hashable]) -> int | None:
    """Return the depth at which the walk down *parts* stops in a dict or a list, ``None`` where it stops elsewhere.

    No subscript of a dict or a list answers a key the walk missed (:func:`_step`). A walk
    that does not stop missed on what it reached, a node of pending list ops or one holding
    some, which is a dict too: the last segment.
    """
    current: Any = data
    named: list[Hashable] = []
    for depth, part in enumerate(parts):
        try:
            segment, current = _step(current, part, parts, spelled=True, held=_held_at(data, named))
        except MissingReferenceError:
            return depth if isinstance(current, dict | list | tuple) else None
        named.append(segment)
    return len(parts) - 1


def _path_miss(
    node: ast.Attribute | ast.Subscript,
    parts: Sequence[Hashable],
    missing: MissingReferenceError,
) -> MissingReferenceError:
    """Return the miss of the path *parts* that *node* spells: *missing*, or how to call the method a dot names."""
    if isinstance(node, ast.Attribute) and node.attr in _SAFE_METHODS:
        return MissingReferenceError.uncalled(_spell_path(parts), "method", node.attr, _unparse(node))
    return missing


def _eval_binop(node: ast.BinOp, namespace: _Namespace) -> Any:
    left = _evaluate_ast(node.left, namespace)
    right = _evaluate_ast(node.right, namespace)
    _check_binop(type(node.op), left, right)
    return _charged(namespace, _BINOP_MAP[type(node.op)](left, right))


def _eval_unaryop(node: ast.UnaryOp, namespace: _Namespace) -> Any:
    operand = _evaluate_ast(node.operand, namespace)
    return _charged(namespace, _UNARYOP_MAP[type(node.op)](operand))


def _eval_compare(node: ast.Compare, namespace: _Namespace) -> Any:
    left = _evaluate_ast(node.left, namespace)
    for op, comparator in zip(node.ops, node.comparators, strict=False):
        right = _evaluate_ast(comparator, namespace)
        if not _CMPOP_MAP[type(op)](left, right):
            return False
        left = right
    return True


def _eval_boolop(node: ast.BoolOp, namespace: _Namespace) -> Any:
    if isinstance(node.op, ast.And):
        result: Any = True
        for value in node.values:
            result = _evaluate_ast(value, namespace)
            if not result:
                return result
        return result
    # ast.Or
    result = False
    for value in node.values:
        result = _evaluate_ast(value, namespace)
        if result:
            return result
    return result


def _eval_ifexp(node: ast.IfExp, namespace: _Namespace) -> Any:
    if _evaluate_ast(node.test, namespace):
        return _evaluate_ast(node.body, namespace)
    return _evaluate_ast(node.orelse, namespace)


def _eval_method(node: ast.Call, method: str, namespace: _Namespace) -> Any:
    """Return the bound string method *node* calls, refusing any receiver that is no string.

    The receiver is evaluated, never the callee's path, and its type is known only now: a
    date's ``replace`` or a dict holding a key ``upper`` is refused here, as unsafe, by a
    :class:`_RefusedError` that :func:`_eval_expr` quotes the expression around.

    Dev Notes:
        docs-dev/architecture/expressions/safety-model.md#a-method-is-a-string-method
    """
    receiver = _evaluate_ast(cast("ast.Attribute", node.func).value, namespace)
    if not isinstance(receiver, str):
        msg = f"Method '{method}' is called on {type(receiver).__name__} {receiver!r}; it is allowed only on a string"
        raise _RefusedError(msg)
    return getattr(receiver, method)


def _eval_call(node: ast.Call, namespace: _Namespace) -> Any:
    if _function_name(node) in _PATH_FUNCTIONS:
        return _eval_key(node.args[0], namespace)
    if (function := _function_name(node)) is not None:
        func = _SAFE_FUNCTIONS[function]
    elif (method := _method_name(node)) is not None:
        func = _eval_method(node, method, namespace)
    else:
        raise _RefusedError.indirect_call()
    args = [_evaluate_ast(a, namespace) for a in node.args]
    kwargs = {cast("str", kw.arg): _evaluate_ast(kw.value, namespace) for kw in node.keywords}
    if (method := _method_name(node)) is not None:
        _check_method(method, func.__self__, [*args, *kwargs.values()])
    return _charged(namespace, func(*args, **kwargs))


_AST_EVALUATORS: dict[type, Any] = {
    ast.Expression: lambda n, ns: _evaluate_ast(n.body, ns),
    ast.Constant: lambda n, _ns: n.value,
    ast.Name: _eval_name,
    ast.Attribute: _eval_path_or,
    ast.Subscript: _eval_path_or,
    ast.BinOp: _eval_binop,
    ast.UnaryOp: _eval_unaryop,
    ast.Compare: _eval_compare,
    ast.BoolOp: _eval_boolop,
    ast.IfExp: _eval_ifexp,
    ast.Call: _eval_call,
}


def _evaluate_ast(node: ast.AST, namespace: _Namespace) -> Any:
    """Recursively evaluate AST node against namespace.

    Only a node :func:`_validate_ast` accepted reaches here, and every one it accepts has an
    evaluator, as every operator it accepts has an entry in its operator map.
    """
    return _AST_EVALUATORS[type(node)](node, namespace)


def _eval_expr(tree: ast.Expression, namespace: _Namespace, context: str) -> Any:
    """Evaluate a parsed expression, wrapping any runtime failure in ``ExpressionEvalError``.

    ``MissingReferenceError`` propagates unchanged. A :class:`_RefusedError` — a method off
    a value that is no string — becomes an ``UnsafeExpressionError``, and anything else — an
    operator's ``TypeError``, a whitelisted function's or a string method's ``ValueError``, a
    miss off a value no path names — an ``ExpressionEvalError``, both quoting *context*: the
    whole string for a pure expression, the ``${...}`` fragment alone for one embedded in an
    interpolation. This is the one site that words them, so the evaluators let Python's
    exception through rather than wrap it themselves.

    Dev Notes:
        docs-dev/architecture/expressions/resolution.md#an-evaluation-failure-names-its-expression
        docs-dev/architecture/expressions/resolution.md#a-refusal-names-its-expression
    """
    try:
        return _evaluate_ast(tree, namespace)
    # Load-bearing: without it the catch-all below would re-wrap the typed error.
    except MissingReferenceError:
        raise
    except _RefusedError as exc:
        raise UnsafeExpressionError.refused(context, str(exc)) from None
    except Exception as exc:
        raise ExpressionEvalError(_in_expression(context, _failure_text(exc))) from exc


def _resolve_single(expr_str: str, namespace: _Namespace, node_path: _Path = ()) -> Any:
    """Resolve *expr_str*: a whole ``${...}`` to its value, any other to the text of its interpolations and escapes.

    *node_path* is where the expression sits, which is what an anchor marker
    (``.``, ``::``) is resolved against.
    """
    namespace.at = node_path
    spans = list(_find_expressions(expr_str))
    if is_whole_expression(expr_str):
        # Pure expression — return typed result
        tree = _parse_anchored(cast("str", spans[0].body), node_path)
        return namespace.leave(_eval_expr(tree, namespace, expr_str), node_path)

    # Interpolation or escape mode: build string from parts, as one computed value

    def replace(span: _ExpressionSpan) -> str:
        if span.body is None:
            return _escape_text(expr_str, span)
        # Real expression — evaluate and stringify
        tree = _parse_anchored(span.body, node_path)
        value = _eval_expr(tree, namespace, expr_str[span.start : span.end])
        return str(namespace.write(value))

    text = _rewrite_spans(expr_str, spans, replace)
    try:
        return namespace.keep(expr_str, _charged(namespace, text))
    except _RefusedError as exc:
        raise UnsafeExpressionError.refused(expr_str, str(exc)) from None


def _get_nested(data: MergeDict, parts: Sequence[Hashable]) -> Any:
    """Retrieve the value at the path *parts* from a nested dict/list, one segment per key or index.

    Segments are taken as given, never re-split, so a key holding a dot (``['example.com']``)
    is one segment.
    """
    current: Any = data
    for part in parts:
        _, current = _step(current, part, parts)
    return current


def _step(
    node: Any,
    part: Hashable,
    path: Sequence[Hashable],
    *,
    spelled: bool = False,
    held: _HeldKey | None = None,
) -> tuple[Hashable, Any]:
    """Take the segment *part* of *path* down from *node*: return how the scan names it, and what it reaches.

    The one walk over the data: evaluation reads a value with it (:func:`_get_nested`) and
    the dependency graph names a reference with it (:func:`_scan_path`), so a reference can
    never depend on one node and read another. A dict key names itself; a list index is
    named by its position, as :func:`_collect_expressions` names an element, so ``-1`` of a
    two-item list is ``1``; only a segment :func:`_list_index` reads is one. A segment it
    reads reaches a dict key equal to that integer, too, where no key is the text itself:
    ``[0]`` and ``['0']`` reach YAML's ``{0: x}``, named by the integer as the scan names it.

    With *spelled*, *part* is a segment an expression spells rather than a position the scan
    names, and a dict holding both the text and a key equal to its integer is refused: the
    spelling could name either entry. A position names its key exactly, so it never is.

    A segment the node holds under no key it spells reaches the key *held* finds for it, the
    caller's key reading (:func:`_held_at`): ``y`` of a namedtuple held as its positional list
    is its position ``1``, and ``red`` of a ``dict[Color, int]`` the key ``RED`` a source wrote.

    Raises:
        MissingReferenceError: If *part* reaches nothing from *node*, or, *spelled*, two
            entries; the message names *path*.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    if isinstance(node, dict):
        index = _list_index(part)
        if part in node:
            if spelled and index is not None and index in node:
                other = next(key for key in node if key == index and not isinstance(key, str))
                msg = f"Field '{_spell_path(path)}' is ambiguous: '{part}' could be either the key {part!r}"
                msg += f" or the key {other!r}"
                raise MissingReferenceError(msg)
            return part, node[part]
        if index is not None and index in node:
            return index, node[index]  # a key no string spells, named as the scan names it
        if (entry := _held_entry(node, part, held)) is not None:
            return entry
        raise MissingReferenceError.field_not_found(_spell_path(path), parts=path)
    if isinstance(node, list | tuple):
        idx = _list_index(part)
        if idx is None and (entry := _held_entry(node, part, held)) is not None:
            return entry
        if idx is None:
            raise MissingReferenceError.field_not_found(_spell_path(path), f"'{part}' is not a valid index", parts=path)
        if not -len(node) <= idx < len(node):
            raise MissingReferenceError.field_not_found(_spell_path(path), f"index {idx} out of range", parts=path)
        position = idx + len(node) if idx < 0 else idx
        return str(position), node[position]
    raise MissingReferenceError.field_not_found(
        _spell_path(path),
        f"cannot traverse into {type(node).__name__}",
        parts=path,
    )


#: What finds the keys a node holds a segment under where it holds none the segment spells (:func:`_held_at`).
type _HeldKey = Callable[[Hashable], tuple[Hashable, ...]]


def _held_entry(node: Any, part: Hashable, held: _HeldKey | None) -> Any:
    """Return how the scan names the one entry of *node* *held* finds for *part*, and the entry; ``None`` for none."""
    if held is None or len(keys := held(part)) != 1:
        return None
    key = keys[0]
    if isinstance(node, dict):
        return (key, node[key]) if key in node else None
    return (str(key), node[key]) if isinstance(key, int) and 0 <= key < len(node) else None


def _held_at(data: MergeDict, path: Sequence[Hashable]) -> _HeldKey | None:
    """Return what finds the key the node *data* holds at *path* holds a segment under, ``None`` with no key reading.

    *path* is named as the data names it, a list element by its position, and is read when
    asked, so a walk may pass the list it extends.
    """
    reading = data.key_reading if isinstance(data, _Namespace) else None
    if reading is None:
        return None
    return lambda part: reading.held(data, tuple(path), part)


def _set_nested_by_path(data: MergeDict, path: _Path, value: Any) -> None:
    """Replace the value at *path*, a position :func:`_scan_expressions` named, by *value*.

    The container is reached by :func:`_get_nested`, the one walk over the data. The scan
    only descends into dicts and lists, so the container is one of the two, and a list
    element is named by its position.
    """
    container = _get_nested(data, path[:-1])
    if isinstance(container, dict):
        container[path[-1]] = value
    else:
        container[int(cast("str", path[-1]))] = value  # an element's position, never an op


# ---------------------------------------------------------------------------
# Reference anchoring
# ---------------------------------------------------------------------------

#: Adjacent colons that spell the configuration root.
_ROOT_MARKER_COLONS = 2

#: Layout tokens that carry no operand meaning when scanning for anchors.
_IGNORED_TOKENS = frozenset(
    {tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER, tokenize.COMMENT},
)

#: Token kinds a marker may follow while still being ordinary attribute access.
_ANCHOR_BLOCKING_TYPES = frozenset({tokenize.NUMBER, tokenize.STRING})
_ANCHOR_BLOCKING_OPS = frozenset({")", "]", "}", "."})

#: Bracket pairs, tracked so a ``::`` inside a subscript stays a slice step.
_OPEN_BRACKETS = frozenset({"(", "[", "{"})
_CLOSE_BRACKETS = frozenset({")", "]", "}"})


def _marker_text(levels: int) -> str:
    """Spell the marker *levels* stands for: ``::`` at the root, else that many dots."""
    return "::" if levels == 0 else "." * levels


class _StandIn(str):
    """The id of a name standing for an anchor marker in a parsed tree, spelled as that marker.

    Told apart by its type, never by its text: a parsed body yields plain strings only, and
    so does a path segment, so neither a name the user writes (``__ROOT__``) nor a key
    spelled like a marker (``::['..']``) is ever read as an anchor.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """

    __slots__ = ()

    @property
    def levels(self) -> int:
        """How far the marker climbs: one per dot, and ``0`` for ``::``, the configuration root."""
        return 0 if self == _marker_text(0) else len(self)


#: The stand-in for the configuration root, which :func:`_path_to_ast` hangs a root key off.
_ROOT_ANCHOR = _StandIn(_marker_text(0))


def _anchor_dot_count(name: str) -> int | None:
    """Return the level count *name* anchors to, or ``None`` when it is no stand-in."""
    return name.levels if isinstance(name, _StandIn) else None


def _is_dot_run(text: str) -> bool:
    """Return ``True`` for a token made only of dots (``.``, or the ``...`` ellipsis)."""
    return set(text) == {"."}


def _is_colon(text: str) -> bool:
    """Return ``True`` for a single colon token."""
    return text == ":"


def _replace_spans(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply (start, end, replacement) edits to *text*, rightmost first."""
    for begin, finish, repl in sorted(edits, reverse=True):
        text = text[:begin] + repl + text[finish:]
    return text


def _significant_tokens(expr_content: str) -> list[tuple[int, str, int, int]]:
    r"""``(type, string, start, end)`` per token that carries operand meaning.

    Offsets are absolute within *expr_content*, which is what :func:`_replace_spans` edits.
    A token's row is one of the lines the tokenizer was handed, so the offset each row
    begins at is summed over those same lines, each ending at a ``\n`` and only there.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """
    lines = io.StringIO(expr_content).readlines()
    starts = list(accumulate(map(len, lines), initial=0))
    return [
        (tok.type, tok.string, starts[tok.start[0] - 1] + tok.start[1], starts[tok.end[0] - 1] + tok.end[1])
        for tok in tokenize.generate_tokens(iter(lines).__next__)
        if tok.type not in _IGNORED_TOKENS
    ]


def _run_end(toks: list[tuple[int, str, int, int]], start: int, matches: Callable[[str], bool]) -> tuple[int, int]:
    """Index just past, and end offset of, a run of adjacent *matches* tokens from *start*."""
    end = toks[start][3]
    index = start + 1
    while index < len(toks) and matches(toks[index][1]) and toks[index][2] == end:
        end = toks[index][3]
        index += 1
    return index, end


class _AnchorMarker(NamedTuple):
    """One anchor marker that begins an operand, as :func:`_anchor_markers` finds it."""

    offset: int
    length: int
    #: How far a dot run climbs — one per dot — and ``0`` for ``::``, the configuration root.
    levels: int
    #: Whether a name follows, and so spells the first segment after the marker (``.host``),
    #: rather than a subscript (``.['web-1']``) or nothing at all (``.``).
    before_name: bool


def _anchor_markers(expr_content: str) -> list[_AnchorMarker]:
    """Each anchor marker that begins an operand, and whether a name follows it.

    Token-based: the dots of ``1.5`` or ``','.join(x)`` are not markers, while the one
    in ``a if .b else c`` is. A ``::`` inside brackets is a slice step and not a marker,
    which keeps ``items[::2]`` spellable; reach the root there with ``items[(::step)]``.
    The one answer to "what follows this marker?": the stand-in that replaces it owns a
    dot only before a name (:func:`_name_anchor`), and only before a name can ``::`` be
    dropped (:func:`_strip_anchor`).

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#reference-anchoring
    """
    try:
        toks = _significant_tokens(expr_content)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return []  # malformed: let ast.parse report it with its own message
    found: list[_AnchorMarker] = []
    brackets: list[str] = []
    prev_type: int | None = None
    prev_str = ""
    index = 0
    while index < len(toks):
        ttype, tstr, begin, _ = toks[index]
        # A keyword tokenizes as NAME but cannot own an attribute, so a marker
        # after `if`/`else`/`and`/... still starts a new operand.
        blocked = (
            prev_type in _ANCHOR_BLOCKING_TYPES
            or (prev_type == tokenize.NAME and not keyword.iskeyword(prev_str))
            or (prev_type == tokenize.OP and prev_str in _ANCHOR_BLOCKING_OPS)
        )
        if ttype == tokenize.OP and tstr in _OPEN_BRACKETS:
            brackets.append(tstr)
        elif ttype == tokenize.OP and tstr in _CLOSE_BRACKETS and brackets:
            brackets.pop()
        dots = ttype == tokenize.OP and _is_dot_run(tstr)
        # Only a subscript can hold a slice, and parentheses inside one open a fresh
        # operand context — which is what makes `items[(::step)]` reach the root.
        colons = ttype == tokenize.OP and _is_colon(tstr) and (not brackets or brackets[-1] != "[")
        if blocked or not (dots or colons):
            prev_type, prev_str = ttype, tstr
            index += 1
            continue
        index, end = _run_end(toks, index, _is_dot_run if dots else _is_colon)
        run = expr_content[begin:end]
        # A keyword cannot be an attribute, so `. if c else d` names the node itself.
        before_name = index < len(toks) and toks[index][0] == tokenize.NAME and not keyword.iskeyword(toks[index][1])
        if dots:
            found.append(_AnchorMarker(begin, end - begin, len(run), before_name))
        elif len(run) == _ROOT_MARKER_COLONS:
            found.append(_AnchorMarker(begin, end - begin, 0, before_name))
        prev_type, prev_str = tokenize.OP, run[-1]
    return found


def _spells_as_name(segment: str) -> bool:
    """Return ``True`` when *segment* can be written as a name, ``.segment`` or a base ``segment``.

    It must parse back as itself: an identifier that is no keyword (``import``) and that
    Python reads as written (:func:`_reads_as_written`: ``ﬁle`` would read ``file``, and is
    refused). A dunder is excluded too, because validation refuses it after a dot.
    """
    return (
        segment.isidentifier()
        and not keyword.iskeyword(segment)
        and not segment.startswith("__")
        and _reads_as_written(segment)
    )


def _segment_link(base: ast.expr, segment: Hashable) -> ast.Attribute | ast.Subscript:
    """Read *segment* off *base*: a dot when it spells as a name, else a constant subscript.

    A segment that spells a list index (``0``, ``-1``: :func:`_list_index`) is subscripted
    by the integer, the others by the string, so ``xs[0]`` and ``svc['web-1']`` read what
    ``xs.0`` and ``svc.web-1`` name, and a YAML integer key stays reachable when the path
    read misses.
    """
    if isinstance(segment, str) and _spells_as_name(segment):
        return ast.Attribute(value=base, attr=segment, ctx=ast.Load())
    index = _list_index(segment)
    key = ast.Constant(segment if index is None else index)  # ty: ignore[invalid-argument-type]  # an op: no source has one
    return ast.Subscript(value=base, slice=key, ctx=ast.Load())


def _path_to_ast(parts: Sequence[Hashable]) -> ast.expr:
    """Build the tree that reads the path *parts*, and that unparses to source reading it too.

    The one spelling of a path as an expression: a segment is a dot or a constant
    subscript (:func:`_segment_link`), each one segment to :func:`_attribute_chain`. A first
    segment that spells as no name hangs off the root stand-in (``::['web-1'].p``), the only
    spelling of a root key that is no identifier, which :class:`_AnchorResolver` reads back.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#spelling-a-path
    """
    first, *rest = parts
    built: ast.expr = (
        ast.Name(id=first, ctx=ast.Load())
        if isinstance(first, str) and _spells_as_name(first)
        else _segment_link(ast.Name(id=_ROOT_ANCHOR, ctx=ast.Load()), first)
    )
    for part in rest:
        built = _segment_link(built, part)
    return built


def _strip_anchor(expr_content: str) -> str:
    """Rewrite configuration-root references as plain paths (``::foo.bar`` -> ``foo.bar``).

    Once every file is mounted the configuration root is the dict root, so dropping the
    marker is exactly what a root reference means there; this is
    :func:`canonicalize_references`' rewrite. Parsing needs none of it: a body is
    parsed as written, its markers named (:func:`_parse_expression`), which is how
    ``build()`` and ``resolve()`` accept a ``::`` that never went through
    :func:`confarg.merge`.

    Node-relative markers are left alone, for the reason :func:`canonicalize_references`
    gives, and so is a root marker no name follows: no plain path reads a root key that is
    no identifier (``::['web-1']``), or the root itself.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#a-relative-reference-is-never-serialized-as-an-absolute-path
    """
    return _replace_spans(
        expr_content,
        [
            (marker.offset, marker.offset + marker.length, "")
            for marker in _anchor_markers(expr_content)
            if marker.levels == 0 and marker.before_name
        ],
    )


def _stand_in_spelling(levels: int, pad: str) -> str:
    """Spell the stand-in for a marker climbing *levels* as a name, *pad* lengthening its underscores."""
    return f"__{pad}ROOT__" if levels == 0 else f"__{pad}UP{levels}__"


def _name_anchor(expr_content: str) -> tuple[str, dict[str, int]]:
    """Swap each anchor marker for a parseable name (``..foo`` -> ``__UP2__.foo``).

    Return the named text, and the level count each name it wrote stands for. The name is
    one the body spells nowhere: a body that writes ``__ROOT__`` has its root marker named
    ``___ROOT__``, so :func:`_parse_expression` tells each stand-in from a written name by
    its spelling alone. A name Python would read as a stand-in's (``__ROOT__`` in fullwidth letters) is refused
    by that same parse (:func:`_refuse_normalized_names`), so it needs no padding here.

    The stand-in owns a dot only when a name follows the marker: ``.[0]`` becomes
    ``__UP1__[0]`` and a bare ``.`` becomes ``__UP1__``, each a path to
    :func:`_attribute_chain`, as ``x[0]`` and ``x`` are.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """
    markers = _anchor_markers(expr_content)
    if not markers:
        return expr_content, {}
    written = {tstr for ttype, tstr, _, _ in _significant_tokens(expr_content) if ttype == tokenize.NAME}
    pad = ""
    while any(_stand_in_spelling(marker.levels, pad) in written for marker in markers):
        pad += "_"
    edits = [
        (
            marker.offset,
            marker.offset + marker.length,
            _stand_in_spelling(marker.levels, pad) + ("." if marker.before_name else ""),
        )
        for marker in markers
    ]
    return _replace_spans(expr_content, edits), {
        _stand_in_spelling(marker.levels, pad): marker.levels for marker in markers
    }


class _Unnamer(ast.NodeTransformer):
    """Fold a dot read off a stand-in into one name, the marker then the segment (``..host``).

    The marker carries its own dot, so the attribute's would be one too many: ``...host``.
    A path :class:`_AnchorResolver` resolved is visited as the node it was written as, so
    it folds the same way.

    A root marker whose innermost enclosing bracket is a ``[`` is written in parentheses
    (``items[(::step)]``), since there :func:`_anchor_markers` reads ``::`` as a slice step:
    its rule, run the other way. The brackets are those :func:`ast.unparse` writes, so a
    parenthesis it adds for precedence alone is not counted, and may enclose one more.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """

    def __init__(self) -> None:
        #: Whether the innermost bracket written around the node visited is a ``[``.
        self._in_square = False

    def visit(self, node: ast.AST) -> Any:
        """Visit the node *node* was written as, which is *node* unless the resolver made it."""
        return super().visit(getattr(node, _WRITTEN, node))

    def _visit_within(self, node: ast.AST, *, square: bool) -> Any:
        """Visit *node* inside a bracket, a ``[`` when *square*, else a ``(`` or a ``{``."""
        outer, self._in_square = self._in_square, square
        try:
            return self.visit(node)
        finally:
            self._in_square = outer

    def _marker(self, stand_in: str, segment: str, node: ast.expr) -> ast.Name:
        """Spell the marker *stand_in* stands for then *segment* as one name, in place of *node*."""
        text = stand_in + segment
        if self._in_square and _anchor_dot_count(stand_in) == 0:
            text = f"({text})"
        return ast.copy_location(ast.Name(id=text, ctx=ast.Load()), node)

    def visit_Name(self, node: ast.Name) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Spell a stand-in as its marker, else leave *node* as it is."""
        return node if _anchor_dot_count(node.id) is None else self._marker(node.id, "", node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Spell ``<stand-in>.<attr>`` as the name ``<marker><attr>``, else recurse."""
        # The base as written, so the stand-in a resolved path was written as is the one tested.
        base = getattr(node.value, _WRITTEN, node.value)
        if isinstance(base, ast.Name) and _anchor_dot_count(base.id) is not None:
            return self._marker(base.id, node.attr, node)
        node.value = self.visit(node.value)
        return node

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Visit the key inside the ``[`` the subscript writes around it."""
        node.value = self.visit(node.value)
        node.slice = self._visit_within(node.slice, square=True)
        return node

    def visit_List(self, node: ast.List) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Visit each element inside the ``[`` the display writes around it."""
        node.elts = [self._visit_within(elt, square=True) for elt in node.elts]
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Visit the arguments inside the ``(`` the call writes around them."""
        node.func = self.visit(node.func)
        node.args = [self._visit_within(arg, square=False) for arg in node.args]
        node.keywords = [self._visit_within(kw, square=False) for kw in node.keywords]
        return node


def _unparse(tree: ast.AST) -> str:
    """Unparse *tree* as a ``${...}`` body, each stand-in written as the marker it stands for.

    A stand-in's text is its marker already (:class:`_StandIn`), so only the dot read off
    one is folded into it; *tree* itself is left as it is. A tree :class:`_AnchorResolver`
    rewrote unparses as written too, each path it resolved as the marker it resolved, so
    ``.n.upper`` stays ``.n.upper`` wherever the node sits.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """
    return ast.unparse(_Unnamer().visit(copy.deepcopy(tree)))


def _anchor_prefix(node_path: _Path, levels: int, scope: str = "document") -> _Path:
    """Path a run of *levels* dots stands for at *node_path*.

    One dot is the container holding the expression, so *levels* segments are dropped
    from the node's own path and the result is ``()`` at the root of *scope*. A list
    index is an ordinary segment, the same path model :func:`_get_nested` uses, and so is
    a key holding a dot. The one answer to "does this run climb above the root?", for
    resolution and for the clamp a file is loaded under (:func:`check_anchor_depth`).

    Raises:
        MissingReferenceError: If the run climbs above the root of *scope*.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#reference-anchoring
    """
    if levels > len(node_path):
        # The depth is counted on the path, since a key holding a dot makes its dotted spelling ambiguous to count.
        msg = (
            f"Relative reference '{'.' * levels}' at {_spelled_where(_spell_path(node_path))} climbs {levels} level(s)"
            f" from a depth of {len(node_path)}, above the {scope} root; use '::' for the configuration root"
        )
        raise MissingReferenceError(msg)
    return node_path[: len(node_path) - levels]


def check_anchor_depth(value: str, node_path: _Path, scope: str = "file") -> None:
    """Raise if a relative reference in *value* climbs above the root of its scope.

    Called while a file is loaded, where *node_path* is the position within that
    file, one segment per key or list index: a fragment may look at itself with dots,
    but reaching outside takes ``::``, so what the fragment means cannot depend on how
    deep it is mounted. Checking here needs no mount prefix, which is why it also holds
    for a fragment appended by ``--config.<path>+``, whose index is not knowable yet.

    Raises:
        MissingReferenceError: If a dot run climbs past the root of *scope*.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#reference-anchoring
    """
    for span in _find_expressions(value):
        if span.body is None:
            continue  # escaped $${...}
        for marker in _anchor_markers(span.body):
            _anchor_prefix(node_path, marker.levels, scope)


#: The attribute on which a node :class:`_AnchorResolver` made keeps the node it replaced.
_WRITTEN = "_confarg_written"


def _resolved(node: ast.AST, written: ast.AST) -> ast.AST:
    """Return *node*, put by :class:`_AnchorResolver` where the user wrote *written*.

    *written* is kept on it, so :func:`_unparse` spells the resolved tree as written.
    """
    setattr(node, _WRITTEN, written)
    return node


class _AnchorResolver(ast.NodeTransformer):
    """Replace each anchor stand-in by the absolute path it denotes at *node_path*.

    Works on the tree and never on source, because an absolute path may hold a list
    index or a key that is no identifier (``dbs.0.host``): expressible as an
    ``ast.Attribute`` chain, which :func:`_attribute_chain` reads straight back, but
    not as Python anyone could parse.

    Only the stand-in is rewritten; every segment the expression spells after it keeps
    its own node, so ``.m[0]`` and ``.[0]`` stay subscripts, which an integer key answers
    when the path read misses. The configuration root has no path to stand for, so there
    the first segment after the stand-in becomes the base name instead (``::['web-1']``
    reads ``web-1``); a stand-in left in the tree names the root itself (``${::}``,
    ``${::[k]}``), which :func:`_collect_names` reads as a reference to the whole of it.
    Each node it makes keeps the one it replaced (:func:`_resolved`), so a message can
    quote the tree as written (:func:`_unparse`), never as a path pinned to an index.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#implementation-constraints
    """

    def __init__(self, node_path: _Path) -> None:
        self._node_path = node_path

    def _anchored(self, node: ast.expr) -> _Path | None:
        """Return the path the stand-in *node* names, or ``None`` when *node* is no stand-in."""
        levels = _anchor_dot_count(node.id) if isinstance(node, ast.Name) else None
        if levels is None:
            return None
        return () if levels == 0 else _anchor_prefix(self._node_path, levels)

    def _visit_segment(self, node: ast.Attribute | ast.Subscript) -> ast.AST:
        """Make the segment *node* spells on a stand-in for the root its base name, else recurse."""
        segment = _segment(node) if self._anchored(node.value) == () else None
        if isinstance(segment, str):  # a pending list op is never a root key
            return _resolved(ast.copy_location(ast.Name(id=segment, ctx=ast.Load()), node), node)
        return self.generic_visit(node)

    visit_Attribute = _visit_segment  # NodeTransformer dispatches on the class name
    visit_Subscript = _visit_segment

    def visit_Name(self, node: ast.Name) -> ast.AST:  # NodeTransformer dispatches on the class name
        """Rewrite a stand-in into the path of the node it names, unless that is the root.

        The path may itself hang off the root stand-in (:func:`_path_to_ast`), so it is
        visited in turn.
        """
        anchored = self._anchored(node)
        return _resolved(self.visit(ast.copy_location(_path_to_ast(anchored), node)), node) if anchored else node


def _parse_anchored(expr_content: str, node_path: _Path) -> ast.Expression:
    """Parse one ``${...}`` body, resolving any anchor stand-in against *node_path*.

    The parse cache is shared, so the tree is copied before it is rewritten.
    """
    tree = _parse_expression(expr_content)
    if not any(isinstance(node, ast.Name) and _anchor_dot_count(node.id) is not None for node in ast.walk(tree)):
        return tree
    rewritten = _AnchorResolver(node_path).visit(copy.deepcopy(tree))
    ast.fix_missing_locations(rewritten)
    return cast("ast.Expression", rewritten)


class _Prefixer(ast.NodeTransformer):
    """Rewrite each file-anchored reference base ``name`` into the path ``<prefix>.name``.

    Replacing the base ``Name`` of ``servers[0].host`` with ``db.servers`` yields
    ``db.servers[0].host``; a method receiver works the same (``x.upper()`` →
    ``db.x.upper()``), and so does a name spelled like a function anywhere but as a
    callee (``max`` → ``db.max``, but ``max(a)`` → ``max(db.a)``). The prefix is a tuple of
    segments, spelled by :func:`_path_to_ast`, so ``("xs", "0")`` prefixes ``p`` into
    ``xs[0].p`` and ``("web-1",)`` into ``::['web-1'].p``. Correct only while
    :data:`_ALLOWED_NODES` has no construct that binds names (lambdas, comprehensions).

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#reference-anchoring
    """

    def __init__(self, prefix: _Path) -> None:
        self._parts = prefix

    def visit_Call(self, node: ast.Call) -> ast.AST:  # NodeTransformer dispatches on the AST class name
        """Prefix the arguments, and the callee only when it names no function."""
        if _function_name(node) is None:
            return self.generic_visit(node)
        node.args = [self.visit(arg) for arg in node.args]
        node.keywords = [self.visit(keyword) for keyword in node.keywords]
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:  # NodeTransformer dispatches on the AST class name
        """Return *node* unchanged for an anchor, else prefixed."""
        if _anchor_dot_count(node.id) is not None:
            return node
        return ast.copy_location(_path_to_ast([*self._parts, node.id]), node)


class _DotRunPrefixer(_Prefixer):
    """Rewrite each file-anchored reference base ``name`` into the dot run climbing to its document's root.

    For a document no absolute path reaches while it loads: one a list op holds, at an index
    only the merge gives it. *levels* is the depth of the expression in its document, one
    dot per segment, so ``name`` at ``sub.label`` becomes ``..name``, which moves with the
    item to whatever index it lands at. The dot run never climbs past the document's root,
    so :func:`check_anchor_depth` holds it as it holds one the file wrote.

    Raises:
        MissingReferenceError: At the root of the document (no *levels*), where the
            document is the expression itself and no dot run climbs to it.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#a-document-a-list-op-holds-is-anchored-by-dot-runs
    """

    def __init__(self, levels: int) -> None:
        super().__init__(())
        self._levels = levels

    def visit_Name(self, node: ast.Name) -> ast.AST:  # NodeTransformer dispatches on the AST class name
        """Return *node* unchanged for an anchor, else hung off the dot run to the document's root."""
        if _anchor_dot_count(node.id) is not None:
            return node
        if not self._levels:
            # The document is the expression itself, so the reference would read inside its own value.
            msg = (
                f"Reference '{node.id}' at the root of an appended document cannot be anchored to it: the document is"
                f" the value the expression computes, so '{node.id}' would be read inside its own value; use"
                f" '::{node.id}' for the configuration root"
            )
            raise MissingReferenceError(msg)
        stand_in = ast.Name(id=_StandIn(_marker_text(self._levels)), ctx=ast.Load())
        return ast.copy_location(ast.Attribute(value=stand_in, attr=node.id, ctx=ast.Load()), node)


def _rewrite_content(expr_content: str, prefixer: _Prefixer) -> str:
    """Rewrite every file-anchored reference in one ``${...}`` body with *prefixer*.

    A body that does not parse is returned as written: the merge never validates an
    expression, so it reaches resolution, which refuses it quoting the file's own text, as
    it does for a file loaded at the root.

    Dev Notes:
        docs-dev/architecture/invariants.md#merge-stays-unvalidated
    """
    try:
        tree = _parse_expression(expr_content)
    except SyntaxError:
        return expr_content
    # The parse cache is shared, and the prefixer rewrites the tree in place.
    tree = prefixer.visit(copy.deepcopy(tree))
    return _unparse(tree)


def _map_references(data: Any, rewrite: Callable[[str], str]) -> Any:
    """Return *data* with the body of each ``${...}`` in its string values replaced by what *rewrite* answers for it.

    A ``$${...}`` escape is kept as written, and so is a string's class, so a token stays one
    (``_StrToken``). The walk is :func:`_map_text`'s, which never reads a key.
    """

    def rewrite_text(text: str, _path: _Path) -> str:
        if not contains_expression(text):
            return text

        def spelled(span: _ExpressionSpan) -> str:  # an escape is kept as written
            return text[span.start : span.end] if span.body is None else "${" + rewrite(span.body) + "}"

        return type(text)(_rewrite_spans(text, _find_expressions(text), spelled))

    return _map_text(data, rewrite_text)


def prefix_references(data: Any, prefix: _Path) -> Any:
    """Return *data* with every file-anchored reference prefixed by *prefix*.

    Called on one configuration file's own content, mounted at *prefix* inside the
    configuration, one segment per key or list index; every bare reference of the file
    gets the same prefix. Anchored references, to the configuration root (``${::foo}``) and
    node-relative ones (``${.foo}``, ``${..foo}``), are left untouched: the first does not
    depend on the mount and the second moves with the node. An empty *prefix* returns
    *data* itself.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#reference-anchoring
    """
    if not prefix:
        return data
    return _map_references(data, lambda content: _rewrite_content(content, _Prefixer(prefix)))


def relative_references(data: Any, node_path: _Path) -> Any:
    """Return *data*, at *node_path* in its document, with every file-anchored reference spelled as a dot run.

    The anchor of a document no absolute path reaches while it loads, one a list op holds:
    each bare reference climbs to the document's root from where it is written
    (:class:`_DotRunPrefixer`), so it means what :func:`prefix_references` makes it mean
    for a document mounted at a key. Anchored references are left untouched, as there.

    Raises:
        MissingReferenceError: For a bare reference at the document's root, which only a
            document that is a single string holds.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#a-document-a-list-op-holds-is-anchored-by-dot-runs
    """
    return _map_references(data, lambda content: _rewrite_content(content, _DotRunPrefixer(len(node_path))))


def canonicalize_references(data: Any) -> Any:
    """Return *data* with configuration-root references rewritten as plain paths.

    Run once every file has been mounted, by which point ``${::x}`` and a bare
    ``${x}`` mean the same thing.

    Node-relative references are deliberately left as they are: resolving one here
    would write the index an element currently holds into the merged dict, so
    reordering the list, or lifting the element into a file of its own, would break
    it silently.

    Dev Notes:
        docs-dev/architecture/expressions/reference-anchoring.md#a-relative-reference-is-never-serialized-as-an-absolute-path
    """
    return _map_references(data, _strip_anchor)
