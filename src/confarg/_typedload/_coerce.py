# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Leaf value coercion."""

from __future__ import annotations

import enum
import functools
import math
import operator
import re
import types
import warnings
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, NewType, cast, get_origin
from uuid import UUID

if TYPE_CHECKING:
    from collections.abc import Callable

from confarg._callable import _import_class_by_path
from confarg._conformance import class_conforms, is_protocol
from confarg._dictexpr._expressions import contains_expression
from confarg._import import dotted_name, script_twin
from confarg._registry import LEAF_COERCIONS, LEAF_SERIALIZERS
from confarg._types import (
    _builtin_read_as,
    _class_of,
    _ConfargStr,
    _dict_kv,
    _forbidden_literal_member,
    _is_callable,
    _is_dict,
    _is_enum,
    _is_flag,
    _is_frozenset,
    _is_list,
    _is_literal,
    _is_namedtuple,
    _is_none_type,
    _is_set,
    _is_struct,
    _is_tuple,
    _is_type_ref,
    _is_union,
    _literal_values,
    _registered_class,
    _registration_key,
    _resolve_type,
    _scalar_read_as,
    _spell_type,
    _src_type,
    _StrToken,
    _subclassed_builtin,
    _type_ref_admits,
    _type_ref_bounds,
    _union_args,
    _union_args_no_none,
)
from confarg.exceptions import (
    FloatOverflowWarning,
    TypeCoercionError,
    _a_copy_of_the_script,
    _elided,
    _spelled_where,
)

_TRUTHY = frozenset({"true", "1", "yes", "on"})
_FALSY = frozenset({"false", "0", "no", "off"})
_NONE_TOKENS = frozenset({"none", "null"})


def _coerce_decimal(value: Any) -> Decimal:
    """Read a ``Decimal`` from text, an int or a float, a float through its shortest ``repr``.

    Raises:
        TypeError: If *value* is a bool or no str, int or float.
        ValueError: If the text spells no decimal.

    Dev Notes:
        docs-dev/architecture/design-decisions/decimal-and-uuid-are-built-in-leaves.md#a-files-float-reads-as-it-is-written
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise TypeError(value)
    try:
        return Decimal(repr(value) if isinstance(value, float) else value)
    except InvalidOperation:
        raise ValueError(value) from None


def _coerce_uuid(value: Any) -> UUID:
    """Read a ``UUID`` from its text, in any spelling ``UUID()`` reads.

    Raises:
        TypeError: If *value* is no str.
        ValueError: If the text spells no UUID.
    """
    if not isinstance(value, str):
        raise TypeError(value)
    return UUID(value)


_PATH_HINT = "an empty value names no path; '.' is the current directory"


def _coerce_path(value: Any) -> Path:
    """Read a ``Path`` from its text, or from any path-like object ``Path()`` takes.

    The empty string is refused: ``Path('')`` is ``Path('.')``, where ``open('')`` and
    ``os.stat('')`` find nothing, so a cleared value would silently name the working directory.

    Raises:
        _LeafRefusal: If *value* is the empty string.
        TypeError: If *value* is nothing ``Path()`` takes.

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#an-empty-value-is-no-path
    """
    if value == "":
        raise _refusal(_PATH_HINT, value)
    return Path(value)


class _LeafRefusal(ValueError):
    """A built-in leaf's refusal of a value, carrying the *hint* its error message ends with."""

    def __init__(self, hint: str) -> None:
        super().__init__(hint)
        self.hint = hint


def _base_60(n: int) -> str:
    """Spell *n* as the colon-separated base-60 number YAML 1.1 reads as it: 620 is ``10:20``."""
    digits: list[int] = []
    while n:
        n, digit = divmod(n, 60)
        digits.append(digit)
    head, *tail = reversed(digits)
    return ":".join([str(head), *(f"{d:02d}" for d in tail)])


def _refusal(hint: str, value: Any, *, yaml_base_60: bool = False, remedy: str = "") -> _LeafRefusal:
    """Return the refusal of *value* ending with *hint*, and, with *yaml_base_60*, YAML's reading of an int.

    An int of 60 or more may be what YAML 1.1 made of an unquoted ``10:20``, so the message
    spells it back that way, followed by *remedy*.
    """
    if yaml_base_60 and type(value) is int and value >= 60:  # noqa: PLR2004  # the first base-60 number with a colon
        hint += f"; YAML reads an unquoted {_base_60(value)} as the base-60 number {value}{remedy}"
    return _LeafRefusal(hint)


_DATE_HINT = "a date is ISO 8601 text, such as '2021-02-03'"
_DATETIME_HINT = "a datetime is ISO 8601 text, such as '2021-02-03T10:20:30+02:00'"
_TIME_HINT = "a time is ISO 8601 text, such as '10:20:30'"
_DURATION_HINT = "a duration is ISO 8601 text, such as 'PT1H30M'"
_OFFSET_HINT = "a timezone is an ISO 8601 offset, such as '+02:00' or 'Z'"


def _coerce_date(value: Any) -> date:
    """Read a ``date`` from the text ``date.fromisoformat`` reads.

    A ``datetime`` is refused, a midnight one included, as its text is.

    Raises:
        _LeafRefusal: If *value* is no str, or the text spells no date.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-files-native-value-reads-as-its-text
    """
    if not isinstance(value, str):
        raise _refusal(_DATE_HINT, value)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise _refusal(_DATE_HINT, value) from None


def _coerce_datetime(value: Any) -> datetime:
    """Read a ``datetime`` from the text ``datetime.fromisoformat`` reads, or a ``date`` as its midnight.

    Raises:
        _LeafRefusal: If *value* is no str and no date, or the text spells no datetime.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-files-native-value-reads-as-its-text
    """
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day)
    if not isinstance(value, str):
        raise _refusal(_DATETIME_HINT, value)
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise _refusal(_DATETIME_HINT, value) from None


def _coerce_time(value: Any) -> time:
    """Read a ``time`` from the text ``time.fromisoformat`` reads.

    Raises:
        _LeafRefusal: If *value* is no str, or the text spells no time; an int may be YAML's
            base-60 reading of an unquoted time, which the hint says.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-number-is-no-time-and-no-duration
    """
    if not isinstance(value, str):
        raise _refusal(_TIME_HINT, value, yaml_base_60=True, remedy=", so quote it")
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise _refusal(_TIME_HINT, value) from None


_DURATION_NUMBER = r"\d+(?:[.,]\d+)?"
_DURATION_UNITS = {"W": 7 * 86_400_000_000, "D": 86_400_000_000, "H": 3_600_000_000, "M": 60_000_000, "S": 1_000_000}
_DURATION = re.compile(
    rf"(?P<sign>-)?P(?!$)(?:(?P<W>{_DURATION_NUMBER})W)?(?:(?P<D>{_DURATION_NUMBER})D)?"
    rf"(?:T(?!$)(?:(?P<H>{_DURATION_NUMBER})H)?(?:(?P<M>{_DURATION_NUMBER})M)?(?:(?P<S>{_DURATION_NUMBER})S)?)?",
    re.IGNORECASE,
)


def _parse_duration(text: str) -> timedelta:
    """Read the ISO 8601 duration *text* in its fixed units: ``[-]P[<n>W][<n>D][T[<n>H][<n>M][<n>S]]``.

    Case-insensitive; only the last part may carry a fraction, after ``.`` or ``,``. The sum
    is exact, rounded half-even to the microsecond as ``timedelta`` rounds.

    Raises:
        ValueError: If *text* is no such duration, or one ``timedelta`` cannot hold.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-duration-is-iso-8601-text
    """
    match = _DURATION.fullmatch(text)
    if match is None:
        raise ValueError(text)
    parts = [(unit, match[unit]) for unit in _DURATION_UNITS if match[unit] is not None]
    if any(not number.isdigit() for _, number in parts[:-1]):
        raise ValueError(text)
    micros = sum(Fraction(number.replace(",", ".")) * _DURATION_UNITS[unit] for unit, number in parts)
    try:
        duration = timedelta(microseconds=round(micros))
    except OverflowError:
        raise ValueError(text) from None
    return -duration if match["sign"] else duration


def _format_duration(value: timedelta) -> str:
    """Write *value* as the ISO 8601 duration :func:`_parse_duration` reads back: ``P1DT2H``, ``-PT1M30.5S``.

    Days, then hours, minutes and seconds, a zero part left out, the seconds' fraction
    trimmed; a negative duration is a minus before its length, and zero is ``PT0S``.
    """
    micros = value // timedelta(microseconds=1)
    sign, micros = ("-" if micros < 0 else ""), abs(micros)
    seconds, fraction = divmod(micros, 1_000_000)
    days, seconds = divmod(seconds, 86_400)
    hours, seconds = divmod(seconds, 3_600)
    minutes, seconds = divmod(seconds, 60)
    clock = f"{hours}H" if hours else ""
    clock += f"{minutes}M" if minutes else ""
    if seconds or fraction:
        clock += f"{seconds}" + (f".{fraction:06d}".rstrip("0") if fraction else "") + "S"
    if not (days or clock):
        return "PT0S"
    return f"{sign}P" + (f"{days}D" if days else "") + (f"T{clock}" if clock else "")


def _coerce_timedelta(value: Any) -> timedelta:
    """Read a ``timedelta`` from an ISO 8601 duration (:func:`_parse_duration`); a number is refused.

    Raises:
        _LeafRefusal: If *value* is no str, or the text spells no duration; an int may be
            YAML's base-60 reading of an unquoted ``1:30:00``, which the hint says.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-number-is-no-time-and-no-duration
    """
    if not isinstance(value, str):
        raise _refusal(_DURATION_HINT, value, yaml_base_60=True)
    try:
        return _parse_duration(value)
    except ValueError:
        raise _refusal(_DURATION_HINT, value) from None


def _coerce_timezone(value: Any) -> timezone:
    """Read a fixed-offset ``timezone`` from the UTC offset ``datetime.fromisoformat`` reads: ``Z``, ``+02:00``.

    ``Z`` is read in either case.

    Raises:
        _LeafRefusal: If *value* is no str, or the text spells no offset.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-timezone-is-an-iso-8601-offset
    """
    if not isinstance(value, str) or value[:1] not in {"+", "-", "Z", "z"}:
        raise _refusal(_OFFSET_HINT, value)
    try:
        offset = datetime.fromisoformat(f"2000-01-01T00:00{value.upper()}").tzinfo
    except ValueError:
        raise _refusal(_OFFSET_HINT, value) from None
    if not isinstance(offset, timezone):  # pragma: no cover  # fromisoformat reads an offset as a timezone
        raise _refusal(_OFFSET_HINT, value)
    return offset


def _format_offset(value: timezone) -> str:
    """Write *value* as the UTC offset ``datetime.isoformat()`` writes: ``+02:00``, ``+00:00``, ``+00:00:30``."""
    return datetime.min.replace(tzinfo=value).strftime("%:z")


# register_leaf_type writes both registries at runtime, so nothing that reads them is ever
# cached: not _is_registered_leaf, _is_struct_variant, _is_taggable_leaf, _is_eagerly_coercible
# nor _type_kind (docs-dev/architecture/types/introspection.md#introspection-is-cached-per-class).
_LEAF_COERCIONS = LEAF_COERCIONS
_LEAF_COERCIONS.update(
    {
        Path: _coerce_path,
        Decimal: _coerce_decimal,
        UUID: _coerce_uuid,
        date: _coerce_date,
        datetime: _coerce_datetime,
        time: _coerce_time,
        timedelta: _coerce_timedelta,
        timezone: _coerce_timezone,
    },
)
#: A Path is written with forward slashes, which every OS reads, so a dump is portable; a
#: Decimal and a UUID as their str(), the date and time types as ISO 8601 text: each as the
#: text its coercion reads back.
_LEAF_SERIALIZERS = LEAF_SERIALIZERS
_LEAF_SERIALIZERS.update(
    {
        Path: Path.as_posix,
        Decimal: str,
        UUID: str,
        date: date.isoformat,
        datetime: datetime.isoformat,
        time: time.isoformat,
        timedelta: _format_duration,
        timezone: _format_offset,
    },
)


def _coerce_bool(s: str) -> bool:
    """Return the bool the word *s* spells, in any case: ``true``, ``1``, ``yes``, ``on`` and their opposites.

    Raises:
        TypeCoercionError: If *s* spells no bool.
    """
    low = s.lower()
    if low in _TRUTHY:
        return True
    if low in _FALSY:
        return False
    valid = sorted(_TRUTHY | _FALSY)
    msg = f"Cannot coerce {s!r} to bool. Valid values: {valid}"
    raise TypeCoercionError(msg)


def _coerce_type_ref(tp: Any, value: Any, path: str = "") -> type:
    """Coerce a dotted-path string or class object to a class, validated against type[X].

    Any string is read, a token or a file's text alike: a dotted path is recognized, never
    converted, so a file sets a ``type`` field as the CLI does and reads back its own dump.

    Raises:
        TypeCoercionError: If *value* is no class and no string, if nothing answers to the
            path, or if the class is not one *tp* admits.
        SymbolImportError: If a module on the path exists but fails while it is imported: the
            path names real code, so a union's other variants do not get to read it as text.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
        docs-dev/architecture/types/dotted-imports.md#a-path-names-nothing-or-a-module-fails
    """
    if isinstance(value, type):
        obj, name = value, dotted_name(value)
    elif isinstance(value, str):
        obj, name = _import_class_by_path(str(value), path, key=None), str(value)
    else:
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, "type", path)
    if not _type_ref_admits(tp, obj):
        bounds = _type_ref_bounds(tp)
        twin = script_twin(obj, lambda c: _type_ref_admits(tp, c))
        if any(is_protocol(b) for b in bounds):
            reasons = _type_ref_refusals(obj, bounds)
        else:
            reasons = f"is not a subclass of {' | '.join(dotted_name(b) for b in bounds)}"
        msg = f"Class {name!r} at {_spelled_where(path)} {reasons}.{_a_copy_of_the_script(name, twin)}"
        raise TypeCoercionError._refusal(msg, reason=(path, f"class {name!r} {reasons}"))
    return obj


def _type_ref_refusals(cls: type, bounds: tuple[type, ...]) -> str:
    """Spell why the class *cls* is a value of none of the type reference *bounds*, one clause per bound.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-typep-field-takes-a-concrete-class-whose-methods-conform
    """
    reasons = []
    for bound in bounds:
        name = dotted_name(bound)
        if not is_protocol(bound):
            reasons.append(f"is not a subclass of {name}")
        elif is_protocol(cls):
            reasons.append(f"is a Protocol, where a concrete class implementing {name} is required")
        else:
            reasons.append(f"does not implement {name}: {class_conforms(cls, bound)}")
    return ", and ".join(reasons)


def _coerce_bool_value(value: Any, path: str) -> bool:
    """Coerce a raw value to bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, _StrToken):
        return _coerce_bool(str(value))
    raise TypeCoercionError.cannot_coerce(_src_type(value), value, "bool", path)


def _int_from_text(text: str) -> int | None:
    """Return the int *text* spells, as Python source spells one (``42``, ``0x2a``, ``1_000``); None if none.

    The one reading of an int's text: an ``int`` token's, and a ``Flag``'s value written as text.
    """
    try:
        return int(text, 0)
    except ValueError:
        return None


def _float_from_text(text: str) -> float | None:
    """Return the float *text* spells, an int's spelling ``float()`` does not read included (``0x10``); None if none.

    The one reading of a float's text. One too large for a float is the infinity of its sign.
    """
    try:
        return float(text)
    except ValueError:
        number = _int_from_text(text)
    if number is None:
        return None
    try:
        return float(number)
    except OverflowError:
        return math.inf if number > 0 else -math.inf


def _coerce_int_value(value: Any, path: str) -> int:
    """Coerce a raw value to int."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, _StrToken) and (number := _int_from_text(str(value))) is not None:
        return number
    raise TypeCoercionError.cannot_coerce(_src_type(value), value, "int", path)


def _coerce_float_value(value: Any, path: str) -> float:
    """Coerce a raw value to float: a native float as it is, a native int and a token as their digits read.

    A token reads as an ``int`` token's does where ``float()`` reads none (``0x10``, ``0b1``).
    A finite spelling too large for a float reads as the infinity of its sign, as ``float()``
    reads the text, and emits a :class:`~confarg.exceptions.FloatOverflowWarning`; an infinity
    word (``inf``, ``-Infinity``) is meant, and does not. A bool is never a number.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits
    """
    if isinstance(value, bool):
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, "float", path)
    if isinstance(value, float):
        return value
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            return _overflowed(_int_text(value), math.inf if value > 0 else -math.inf, path)
    if isinstance(value, _StrToken) and (result := _float_from_text(str(value))) is not None:
        if math.isinf(result) and str(value).strip().lstrip("+-").lower() not in _INFINITY_WORDS:
            return _overflowed(str(value).strip(), result, path)
        return result
    raise TypeCoercionError.cannot_coerce(_src_type(value), value, "float", path)


#: The words ``float()`` reads as an infinity, a sign and the case aside.
_INFINITY_WORDS = frozenset({"inf", "infinity"})


def _int_text(value: int) -> str:
    """Return the digits of *value*, or its size where Python refuses to spell an int that long."""
    try:
        return str(value)
    except ValueError:  # past sys.get_int_max_str_digits(); no file parser reads one that long
        return f"an integer of {value.bit_length()} bits"


def _overflowed(text: str, infinity: float, path: str) -> float:
    """Warn that *text*, a finite number, reads as *infinity* at *path*, and return it."""
    warnings.warn(FloatOverflowWarning.at_path(text, infinity, path), stacklevel=4)
    return infinity


def _coerce_str_value(value: Any, path: str) -> str:
    """Coerce a raw value to str."""
    if isinstance(value, str):  # _StrToken is a str subclass
        return str(value)
    raise TypeCoercionError.cannot_coerce(_src_type(value), value, "str", path)


#: The ranked leaf types, highest first. ``int`` is the more specific number, so a whole number
#: is an ``int`` and anything else a ``float``; ``bool`` follows, so ``1`` is a number and ``yes``
#: a bool.
_RANKED_LEAF_TYPES: tuple[type, ...] = (int, float, bool, types.NoneType, str)

#: Rank of each ranked leaf type. Dict lookup on a type object is identity-based: ``bool`` is
#: a subclass of ``int`` and ranks on its own.
_LEAF_TYPE_RANKS: dict[type, int] = {tp: 4 + i for i, tp in enumerate(_RANKED_LEAF_TYPES)}

#: A Callable's rank: below the kinds that recognize a narrower set, a class (type references)
#: or listed members (``Literal``), since a Callable takes anything callable, classes included.
_CALLABLE_RANK = 3


def _steal_rank(tp: Any) -> int:
    """Return the stealing priority of a leaf type — lower steals first.

    A registered leaf ranks first, then ``Enum``, then every kind the rule does not name
    (type references, ``Literal``, a ``bytes`` Literal member), then a Callable, then int,
    float, bool, None and str. Types sharing a rank keep their declaration order,
    ``_steal_order`` being stable.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    if _is_registered_leaf(tp):
        return 0
    if _is_enum(tp):
        return 1
    if _is_callable(tp):
        return _CALLABLE_RANK
    return _LEAF_TYPE_RANKS.get(_scalar_read_as(tp) or tp, 2)


def _steal_order(variants: list[Any], *, key: Any) -> list[Any]:
    """Sort *variants* into stealing priority, each by the type *key* returns for it, declaration order breaking ties.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    return sorted(variants, key=lambda v: _steal_rank(_resolve_type(key(v))))


def _match_literal_member(v: Any, value: Any, path: str) -> bool:  # noqa: PLR0911  # one branch per member kind
    """Return True if *value* matches the Literal member *v*.

    One rule for both channels: a ``_StrToken`` from the CLI and a native value
    from a config file. For an ``Enum`` member, the value may be the member
    itself, its name, or its value — the last is what ``dump()`` writes, so a
    ``Literal`` over ``Enum`` round-trips. The repr match (``"Color.RED"``)
    is a CLI affordance: a plain file string is never re-read as a repr.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    tp_v = type(v)
    if _is_enum(tp_v):
        if type(value) is tp_v:
            return value == v
        if isinstance(value, _StrToken) and str(v) == str(value):
            return True  # repr match: "Color.RED" == "Color.RED" (CLI only)
        try:  # name/value match: "RED" or "red" → Color.RED
            return _coerce_leaf(tp_v, value, path) == v
        except (TypeCoercionError, ValueError, TypeError):
            return False
    if isinstance(v, bytes):
        if isinstance(value, _StrToken):
            return str(v) == str(value)
        return type(value) is tp_v and value == v
    if type(value) is tp_v:
        return value == v
    if isinstance(value, _StrToken):
        try:
            return _coerce_leaf(tp_v, value, path) == v
        except (TypeCoercionError, ValueError, TypeError):
            return False
    return False


def _match_literal_str_token(tp: Any, vals: tuple[Any, ...], value: _StrToken, path: str) -> Any:
    """Try to match a _StrToken against the members *vals* of the Literal *tp*; return the matched member or raise."""
    s = str(value)

    if s.lower() in _NONE_TOKENS:
        for v in vals:
            if v is None:
                return v

    for v in _steal_order([v for v in vals if v is not None], key=type):
        if _match_literal_member(v, value, path):
            return v

    raise TypeCoercionError.cannot_coerce(_src_type(value), value, _spell_type(tp), path)


def _coerce_literal_value(tp: Any, value: Any, path: str) -> Any:
    """Coerce a raw value to a Literal type.

    Every value meets the members in stealing rank, a token and a file's value alike, through
    ``_match_literal_member``, so a ``Literal`` over ``Enum`` accepts the same text in both
    channels and reads it as the same member. Only a token reads a none word. Text resolution
    computed is the plain ``str`` it spells.

    Dev Notes:
        docs-dev/architecture/types/stealing-rule.md#stealing-rule
    """
    vals = _literal_values(tp)
    if isinstance(value, _StrToken):
        return _match_literal_str_token(tp, vals, value, path)
    if isinstance(value, _ConfargStr):
        value = str(value)
    for v in _steal_order(list(vals), key=type):
        if _match_literal_member(v, value, path):
            return v
    raise TypeCoercionError.cannot_coerce(_src_type(value), value, _spell_type(tp), path)


def _coerce_enum_value(tp: Any, value: Any, path: str) -> Any:
    """Coerce a raw value to an Enum member: the member, its name or an alias, or its value or the value's text.

    A ``Flag`` reads a combination of its members too (:func:`_read_flag`).

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#a-flag-reads-a-combination-of-its-members
    """
    if isinstance(value, tp):
        return value
    combined = None
    if _is_flag(tp):
        if (member := _read_flag(tp, value)) is not None:
            return member
        canonical = list(tp)
        if len(canonical) > 1:
            combined = f"{canonical[0].name}|{canonical[1].name}"
    else:
        s = str(value)
        member = tp.__members__[s] if s in tp.__members__ else next((m for m in tp if str(m.value) == s), None)
        if member is not None:
            return member
    members = []
    for name, m in tp.__members__.items():
        sv = str(m.value)
        members.append(f"'{name}' ('{sv}')" if sv != name else f"'{name}'")
    listed = ", ".join(members) + (f", combined as {combined!r} or by their sum" if combined is not None else "")
    msg = f"Cannot coerce {_src_type(value)} {value!r} to {tp.__name__} at {_spelled_where(path)}."
    msg += f" Valid members: {listed}"
    raise TypeCoercionError._refusal(msg, reason=(path, f"valid members {listed}"))


def _read_flag(tp: type[enum.Flag], value: Any) -> enum.Flag | None:
    """Return the value of the ``Flag`` *tp* that *value* spells; None if it spells none.

    An int is read by the class, so its boundary decides which bits it takes, and a negative
    int is its complement (``-1`` every member); text is a member's name, member names joined
    by ``|`` (``R|W``, as the class names the combination), or an int's text as an ``int``
    token reads it. A bool is no int here.

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#a-flag-reads-a-combination-of-its-members
    """
    if isinstance(value, str):
        names = value.split("|")
        if all(name in tp.__members__ for name in names):
            return functools.reduce(operator.or_, (tp.__members__[name] for name in names), tp(0))
        value = _int_from_text(value)
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    try:
        return tp(value)
    except ValueError:
        return None


def _enum_choices(tp: Any) -> list[str] | None:
    """Return every spelling of an Enum's members, names (aliases included) first, then distinct values.

    None for a ``Flag``: its combinations are spelled in more ways than a list holds, so a front-end
    gating on the list would refuse a value construction reads.

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#a-flag-reads-a-combination-of-its-members
    """
    if _is_flag(tp):
        return None
    return list(dict.fromkeys([*tp.__members__, *(str(m.value) for m in tp)]))


def _enum_member_spellings(member: enum.Enum) -> list[str]:
    """Return the text an ``Enum`` member is read from: its names (aliases included), then its value's text."""
    names = [name for name, m in type(member).__members__.items() if m is member]
    return list(dict.fromkeys([*names, str(member.value)]))


def _is_registered_leaf(tp: Any) -> bool:
    """True if a ``register_leaf_type`` registration reads *tp*, bare or parameterized (:func:`_registered_class`)."""
    return _registered_class(tp) is not None


def _registered_leaf_of(value: Any) -> type | None:
    """Return the registered leaf type *value* is an instance of, the most specific one; None if none.

    A ``datetime`` is a ``datetime``, not the ``date`` it subclasses, and a ``WindowsPath`` a
    ``Path``: the first registered class in the value's MRO. The one answer to "which leaf
    is this value?", asked when an instance passes through coercion and when it is serialized.

    Dev Notes:
        docs-dev/architecture/design-decisions/the-date-and-time-types-are-built-in-leaves.md#an-instance-is-its-most-specific-registered-type
    """
    return next((cls for cls in type(value).__mro__ if cls in _LEAF_COERCIONS), None)


def _is_struct_variant(tp: Any) -> bool:
    """True if tp is a struct for dispatch and union disambiguation — a registered leaf is not.

    The single answer to "does this type get taken apart into fields?", asked by the
    construction and serialization dispatchers and by both sides' union-variant filters.
    Plain ``_is_struct`` is not that answer: a registered leaf may well have an ``__init__``
    (``UUID`` does, with a default for every parameter), and counting one as a struct variant
    both refuses unions that are not ambiguous and tags dumps that need no tag.

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#leaf-coercion
    """
    return _is_struct(tp) and not _is_registered_leaf(tp)


def _is_taggable_leaf(tp: Any) -> bool:
    """True if tp is a registered leaf whose fields an explicit class key may still name.

    The complement of ``_is_struct_variant``: a registered leaf is opaque to every implicit
    decision, but a tag naming its class builds it from its ``__init__`` parameters.

    Dev Notes:
        docs-dev/architecture/design-decisions/an-explicit-tag-opts-a-leaf-back-in.md#an-explicit-tag-opts-a-leaf-back-in
    """
    return _is_registered_leaf(tp) and _is_struct(tp)


class _TypeKind(enum.Enum):
    """The shape a type dispatches as: one member per branch of a shape dispatch."""

    ANY = enum.auto()
    UNION = enum.auto()
    NAMEDTUPLE = enum.auto()
    STRUCT = enum.auto()
    TAGGABLE_LEAF = enum.auto()
    LIST = enum.auto()
    SET = enum.auto()
    FROZENSET = enum.auto()
    TUPLE = enum.auto()
    DICT = enum.auto()
    CALLABLE = enum.auto()
    LEAF = enum.auto()


# The order the shape predicates are asked in, first match winning; a type none of them
# names is a LEAF. Every shape dispatch reads it through _type_kind, so none restates it.
_KIND_ORDER: tuple[tuple[Callable[[Any], bool], _TypeKind], ...] = (
    (lambda tp: tp is Any, _TypeKind.ANY),
    (_is_union, _TypeKind.UNION),
    (_is_namedtuple, _TypeKind.NAMEDTUPLE),
    (_is_struct_variant, _TypeKind.STRUCT),
    (_is_taggable_leaf, _TypeKind.TAGGABLE_LEAF),
    (_is_list, _TypeKind.LIST),
    (_is_set, _TypeKind.SET),
    (_is_frozenset, _TypeKind.FROZENSET),
    (_is_tuple, _TypeKind.TUPLE),
    (_is_dict, _TypeKind.DICT),
    (_is_callable, _TypeKind.CALLABLE),
)


def _type_kind(tp: Any) -> _TypeKind:
    """Return the shape *tp* dispatches as, its wrappers unwrapped.

    The one answer construction, serialization, the union-variant test and the CLI type
    walk dispatch on, so every type takes the same branch in each. A struct is ``STRUCT`` by
    :func:`_is_struct_variant` and ``TAGGABLE_LEAF`` by :func:`_is_taggable_leaf`.

    Dev Notes:
        docs-dev/architecture/types/introspection.md#shape-dispatch
    """
    tp = _resolve_type(tp)
    return next((kind for holds, kind in _KIND_ORDER if holds(tp)), _TypeKind.LEAF)


_SCALAR_COERCIONS: dict[type, Any] = {
    bool: _coerce_bool_value,
    int: _coerce_int_value,
    float: _coerce_float_value,
    str: _coerce_str_value,
}


def _is_coercible_leaf(tp: Any) -> bool:
    """True if :func:`_coerce_leaf` coerces a value to the resolved leaf type *tp*.

    The one answer to "Unsupported leaf type": construction refuses every other leaf, and
    ``dump()`` refuses to write a value typed by one, since it would not read back.

    Dev Notes:
        docs-dev/architecture/types/serialization.md#an-unsupported-leaf-is-refused-both-ways
    """
    return (
        tp is Any
        or _is_none_type(tp)
        or tp in _SCALAR_COERCIONS
        or _scalar_read_as(tp) is not None
        or (_is_literal(tp) and bool(_literal_values(tp)) and _forbidden_literal_member(tp) is None)
        or _is_enum(tp)
        or _is_registered_leaf(tp)
    )


def _is_read_from_text(tp: Any) -> bool:
    """True if a value of the resolved type *tp* is read from one value: a type reference or a coercible leaf.

    ``dump()`` writes a value of a type outside it nowhere it would not read back; a key type
    is asked it variant by variant (:func:`_reads_as_a_key`).

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#which-keys-are-one-key
    """
    return _is_type_ref(tp) or _is_coercible_leaf(tp)


def _reads_as_a_key(kt: Any) -> bool:
    """True if a dict keyed by the resolved type *kt* reads its keys: every variant of it is :func:`_is_read_from_text`.

    The one answer to which types a dict's key may be: construction reads a key as such a
    value, and ``dump()`` writes a key only where it would read back.

    Dev Notes:
        docs-dev/architecture/pipeline/deep-merge.md#which-keys-are-one-key
    """
    return all(_is_read_from_text(v) for v in (_union_args(kt) if _is_union(kt) else [kt]))


#: How a registration refusal names the shape that claims a class before the registry is asked.
_CLAIMING_KINDS = {
    _TypeKind.UNION: "a union",
    _TypeKind.NAMEDTUPLE: "a namedtuple",
    _TypeKind.LIST: "a list",
    _TypeKind.SET: "a set",
    _TypeKind.FROZENSET: "a frozenset",
    _TypeKind.TUPLE: "a tuple",
    _TypeKind.DICT: "a dict",
    _TypeKind.CALLABLE: "a callable",
}


def _registration_refusal(tp: Any) -> str | None:  # noqa: PLR0911  # one return per refusal
    """Return why a registration of *tp* would never run, None when construction reaches it.

    The one answer to "can ``register_leaf_type`` key on this?": a class construction asks
    the registry for. No other key is ever looked up — a generic alias, a union, a
    ``Literal``, an ``Annotated`` or a ``NewType`` is no class — and a class a shape or a
    built-in leaf claims first never reaches the registry. ``object`` is refused too: every
    value is an instance of it, so its registration would take every value as its own.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-registration-is-one-construction-reaches.md#a-registration-is-one-construction-reaches
    """
    if isinstance(tp, NewType):
        supertype = _resolve_type(tp)
        return f"{tp.__name__} is a NewType, which confarg reads as {_spell_type(supertype)}"
    if tp is None or tp is Any or _is_none_type(tp) or tp in _SCALAR_COERCIONS or _is_enum(tp) or tp is type:
        return f"confarg reads {_spell_type(tp, as_written=True)} itself"
    if not isinstance(tp, type):
        key = _registration_key(tp)
        if isinstance(key, type) and _registration_refusal(key) is None:
            return f"{_spell_type(tp, as_written=True)} is no class; the registration of {key.__name__} reads it"
        return f"{_spell_type(tp, as_written=True)} is no class"
    if tp is object:
        return "every value is an object, so the registration would take every value as its own"
    if _subclassed_builtin(tp) is not None:
        return None  # a registration takes a builtin's subclass out of the builtin's reading
    claimed = _CLAIMING_KINDS.get(_type_kind(tp))
    if claimed is not None or _is_type_ref(tp):
        return f"confarg reads {tp.__name__} as {claimed or 'a type reference'}"
    return None


def as_subclass(tp: Any, value: Any, path: str) -> Any:
    """Return *value*, built as the builtin the subclass *tp* reads as, given to *tp*; *value* for any other type.

    The class is called with the value (a ``defaultdict`` with its factory first), so its own
    validation runs: what it raises is a ``TypeCoercionError`` naming the class.

    Raises:
        TypeCoercionError: If the class refuses the value, by a ``ValueError`` naming why or a
            ``TypeError`` from a constructor that takes no such value.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor
    """
    builtin = _builtin_read_as(tp)
    if builtin is None:
        return value
    resolved = _resolve_type(tp)
    cls = resolved if isinstance(resolved, type) else get_origin(resolved)
    try:
        if issubclass(cls, defaultdict):
            return cls(_default_factory(resolved), value)
        return cls(value)
    except ValueError as exc:
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, cls.__name__, path, hint=str(exc)) from None
    except TypeError as exc:
        msg = (
            f"{cls.__name__} at {_spelled_where(path)} does not take a value of type {builtin.__name__}: {exc};"
            f" confarg.register_leaf_type({cls.__name__}, ...) reads it another way"
        )
        raise TypeCoercionError(msg) from None


def _default_factory(tp: Any) -> Any:
    """Return the factory a ``defaultdict`` typed *tp* is built with: the class its values are built as.

    ``list`` for ``list[int]``, ``dict`` for a mapping, the class itself for a struct, a scalar
    or a registered leaf, a parameterized one's class (``Box`` for ``Box[int]``, ``re.Pattern``
    for a registered ``re.Pattern[str]``). None where no one class builds a value from nothing: ``Any``, a
    union, a ``Literal``, an ``Enum``, a type reference, a callable.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-builtins-subclass-is-that-builtin.md#a-defaultdicts-factory-is-its-value-types-class
    """
    value_tp = _resolve_type(_dict_kv(tp)[1])
    kind = _type_kind(value_tp)
    concrete = {
        _TypeKind.LIST: list,
        _TypeKind.SET: set,
        _TypeKind.FROZENSET: frozenset,
        _TypeKind.TUPLE: tuple,
        _TypeKind.DICT: dict,
    }
    if kind in concrete:
        cls = value_tp if isinstance(value_tp, type) else get_origin(value_tp)
        return cls if _builtin_read_as(value_tp) is not None else concrete[kind]
    if kind in (_TypeKind.STRUCT, _TypeKind.TAGGABLE_LEAF, _TypeKind.NAMEDTUPLE, _TypeKind.LEAF):
        cls = _registered_class(value_tp) or _class_of(value_tp)
        plain = isinstance(cls, type) and not _is_none_type(cls) and not _is_enum(cls)
        return cls if plain and not _is_type_ref(value_tp) else None
    return None


def _refuse_a_forbidden_literal(tp: Any, path: str) -> None:
    """Refuse the type *tp* at *path* when it reaches a Literal member PEP 586 forbids.

    Raises:
        TypeCoercionError: Naming the Literal and its member, whatever the value: the
            annotation is invalid, so no branch beside it may take the value instead.

    Dev Notes:
        docs-dev/architecture/design-decisions/a-literal-member-is-what-pep-586-allows.md#a-forbidden-member-makes-the-annotation-invalid
    """
    found = _forbidden_literal_member(tp)
    if found is not None:
        msg = (
            f"Invalid annotation {_spell_type(found[0], as_written=True)} at {_spelled_where(path)}: its member"
            f" {found[1]!r} is of type {type(found[1]).__name__}; a Literal member is an int, str, bytes, bool, Enum"
            " member or None (PEP 586)"
        )
        raise TypeCoercionError(msg)


def _coerce_registered(tp: Any, value: Any, path: str) -> Any:
    """Coerce value to a type registered in _LEAF_COERCIONS, passing its own instances through.

    The registration is the one *tp* reads through, keyed on its class, a parameterized form's
    class (:func:`_registration_key`); the caller has found it registered. An instance passes
    through when that class is its most specific registered type (:func:`_registered_leaf_of`),
    so a ``datetime`` meets the ``date`` coercion, which refuses it.
    """
    cls = _registration_key(tp)
    if _registered_leaf_of(value) is cls:
        return value
    try:
        return _LEAF_COERCIONS[cls](value)
    except _LeafRefusal as exc:
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, _spell_type(tp), path, hint=exc.hint) from None
    except (TypeError, ValueError, OSError):
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, _spell_type(tp), path) from None


def _reads_as_object(tp: Any) -> bool:
    """True if a value of the leaf type *tp* is an object no configuration file holds.

    An Enum member, an instance of a registered leaf type, and a ``Literal`` member that is
    one: a file holds such a value as the text or the number ``dump()`` writes for it. The
    one answer for both sides of it: a parser leaves such a token as written
    (:func:`_is_eagerly_coercible`), and an expression reads the leaf as its object
    (:func:`read_as_object`).

    Dev Notes:
        docs-dev/architecture/types/token-model.md#a-leaf-reaches-the-merged-dict-as-written
    """
    return (
        _is_enum(tp)
        or _is_registered_leaf(tp)
        or (_is_literal(tp) and any(isinstance(v, enum.Enum) for v in _literal_values(tp)))
    )


def _is_eagerly_coercible(tp: Any) -> bool:
    """True if a string token for *tp* should be coerced before ``build()``.

    The leaf types whose coerced value is one a file holds natively, so a token holds in the
    merged dict what a file would: the scalar numbers (bool, int, float), None, and a
    Literal over them. ``str`` is excluded, a ``str`` token being a str already, and so is a
    type whose value is an object no file holds (:func:`_reads_as_object`), which stays as
    written.

    Dev Notes:
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
        docs-dev/architecture/types/token-model.md#a-leaf-reaches-the-merged-dict-as-written
    """
    eager = _is_literal(tp) or tp in (bool, int, float) or _scalar_read_as(tp) in (int, float) or _is_none_type(tp)
    return eager and not _reads_as_object(tp)


def _certain_leaf(ft: Any) -> Any:
    """Return the one type a leaf of field type *ft* is coerced to, None for a union of several.

    An optional is its one other variant; any other union is construction's to decide, by
    the value it is given.
    """
    ft = _resolve_type(ft)
    if not _is_union(ft):
        return ft
    non_none = _union_args_no_none(ft)
    return _resolve_type(non_none[0]) if len(non_none) == 1 else None


def read_as_object(ft: Any, value: Any) -> Any:
    """Return what an expression reads of *value*, at a field of type *ft*: the built value, where one type is certain.

    Where *ft* is one type whose value is an object no file holds (:func:`_reads_as_object`),
    an optional included, *value* is read as that object, whichever channel wrote it and
    however it spelled it: ``RED``, ``red`` and ``Color.RED`` are one member. Where it is a
    number, a bool, ``None`` or a ``Literal`` over them (:func:`_is_eagerly_coercible`), *value*
    is read as the one construction builds: a file's ``1`` at a ``float`` is ``1.0``. Text, an
    ``Any`` and a value the type refuses are read as written: construction refuses the last. A
    union of several variants is read by the variant construction picks, which
    ``_typed_read`` asks :func:`~confarg._typedload._construct.read_union_leaf` for. The reading
    never warns: construction warns of what it builds.

    *value* has resolved, so text spelling ``${...}`` is a literal, which reads as construction
    builds it: ``_typed_read`` reads an expression yet to resolve as written, by its position.

    Dev Notes:
        docs-dev/architecture/expressions/values-and-references.md#a-typed-leaf-reads-as-its-object
    """
    tp = _certain_leaf(ft)
    if tp is None or not (_reads_as_object(tp) or _is_eagerly_coercible(tp)):
        return value
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FloatOverflowWarning)
            return _coerce_leaf(tp, value)
    except TypeCoercionError:
        return value


def _held_by_any(value: Any) -> Any:
    """Return what an ``Any`` leaf holds of *value*: the value itself, a token as its text.

    The leaf half of what an ``Any`` node holds, construction's and a dict key's alike: a
    token, a CSV cell's keys included, and text resolution computed from one become the plain
    ``str`` they spell. A container is
    construction's to walk, each item an ``Any`` node in turn
    (:func:`~confarg._typedload._construct._construct_any`).

    Dev Notes:
        docs-dev/architecture/types/leaf-coercion.md#leaf-coercion
    """
    return str(value) if isinstance(value, _ConfargStr) else value


def _coerce_leaf(tp: Any, value: Any, path: str = "") -> Any:  # noqa: PLR0911  # one branch per leaf type
    """Coerce *value* to the leaf type *tp*, *path* the dotted field path error messages name.

    A scalar, ``None``, a ``Literal``, an ``Enum``, ``Any``, a builtin's subclass and a
    registered leaf type, built-in (``Path``, ``Decimal``, ``UUID``, the date and time types) or
    registered by ``confarg.register_leaf_type``. A number, a bool and ``None`` are read from
    text only where it is a token, which the CLI, the environment and a CSV file give; a
    registered leaf reads the text its coercion reads, from any channel. An unsupported leaf
    takes only its own instances (:func:`_unsupported_leaf_instance`).

    Raises:
        TypeCoercionError: If *value* is no value of *tp*, or *tp* reaches a Literal member
            PEP 586 forbids.
    """
    tp = _resolve_type(tp)
    _refuse_a_forbidden_literal(tp, path)
    if not _is_coercible_leaf(tp):
        return _unsupported_leaf_instance(tp, value, path)
    if tp is Any:
        return _held_by_any(value)
    if _is_none_type(tp):
        if value is None:
            return None
        if isinstance(value, _StrToken) and (str(value).lower() in _NONE_TOKENS or str(value) == ""):
            return None
        raise TypeCoercionError.cannot_coerce(_src_type(value), value, "None", path)
    if tp in _SCALAR_COERCIONS:
        return _SCALAR_COERCIONS[tp](value, path)
    if (builtin := _scalar_read_as(tp)) is not None:
        return as_subclass(tp, _SCALAR_COERCIONS[builtin](value, path), path)
    if _is_literal(tp):
        return _coerce_literal_value(tp, value, path)
    if _is_enum(tp):
        return _coerce_enum_value(tp, value, path)
    return _coerce_registered(tp, value, path)


def _unsupported_leaf_instance(tp: Any, value: Any, path: str) -> Any:
    """Return *value*, an instance of the unsupported leaf *tp*: the one reading such a leaf has.

    So ``{call: threading.Lock}`` and a caller's own lock build a lock field, as its default
    factory does.

    Raises:
        TypeCoercionError: If *value* is no instance of *tp*, which no other value reads as.

    Dev Notes:
        docs-dev/architecture/types/construction.md#a-built-instance-is-taken-as-it-is
    """
    from confarg._typedload._holding import _holds  # noqa: PLC0415  # import cycle: it reads the kind table here

    if _holds(tp, value):
        return value
    raise TypeCoercionError.unsupported_leaf(_spell_type(tp), path)


def _try_coerce(ft: Any, token: _StrToken, spelling: str) -> Any:
    """Return *token* read as the field type *ft* where that type is one a file holds natively, else *token*.

    Such a type is a bool, an int, a float, None or a Literal over them
    (:func:`_is_eagerly_coercible`), an optional's other variant included
    (:func:`_certain_leaf`), so the merged dict holds what a file would. Any other token is
    returned as written, for construction to read: one for a str, an Enum, a registered leaf
    or a union of several variants, an expression, and one the type refuses, so this never
    raises. A number too large for a float reads as its infinity, as construction reads it,
    and warns naming *spelling*, the flag or variable that gave it: the field's path is
    construction's to spell.

    Dev Notes:
        docs-dev/architecture/expressions/deferral-rule.md#deferral-rule
        docs-dev/architecture/types/token-model.md#a-leaf-reaches-the-merged-dict-as-written
    """
    if ft is None or contains_expression(token):
        return token
    tp = _certain_leaf(ft)
    if tp is None or not _is_eagerly_coercible(tp):
        return token
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", FloatOverflowWarning)
            return _coerce_leaf(_scalar_read_as(tp) or tp, token)  # the builtin a file holds, not the subclass
    except TypeCoercionError:
        return token
    except FloatOverflowWarning:
        infinity = cast("float", _float_from_text(token))  # the coercion read it, as a number too large for a float
        # A parser reads a token before the field's path is spelled, so the warning names what the user typed.
        msg = f"{_elided(token.strip())} for {spelling} is too large for a float and reads as {infinity}."
        warnings.warn(FloatOverflowWarning(f"{msg} Write inf to mean infinity."), stacklevel=3)
        return infinity
