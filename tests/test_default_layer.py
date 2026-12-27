# SPDX-FileCopyrightText: 2026 confarg contributors
# SPDX-License-Identifier: MPL-2.0

"""Unit tests for _default_layer: which defaults are laid under the data, and where."""

from __future__ import annotations

import copy
import enum
from dataclasses import InitVar, dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import pytest

import confarg
from confarg import _defaults
from confarg._default_layer import drop_untouched, lay_defaults, settle_pending
from confarg._merge import DICT_DELETE, ListOp

_TAG = _defaults.CLASS_KEY


class _Color(enum.Enum):
    RED = "red"


class _Pair(NamedTuple):
    x: int = 1
    y: int = 2


_PAIR = _Pair()


@dataclass
class _Leaves:
    """One default of each leaf kind, a tuple, a namedtuple and the kinds that are not laid."""

    n: int = 42
    f: float = 0.5
    b: bool = True
    s: str = "plain"
    e: str = "${HOME}"
    none: int | None = None
    color: _Color = _Color.RED
    path: Path = Path("/tmp")  # a default value, nothing is written there
    t: tuple[int, int] = (0, 0)
    pair: _Pair = _PAIR
    xs: list[int] = field(default_factory=lambda: [1])
    required: int = field(default=0)


@dataclass
class _Inner:
    """A struct whose fields all have defaults."""

    port: int = 80


@dataclass
class _NeedsHost:
    """A struct with a field that has no default."""

    host: str
    port: int = 80


@dataclass
class _Outer:
    """A required all-default struct, a required needy one, a factory default."""

    inner: _Inner
    needy: _NeedsHost
    made: _Inner = field(default_factory=lambda: _Inner(port=1))


@dataclass
class _Base:
    """A struct a tag dispatches below."""

    size: int = 1


@dataclass
class _Wide(_Base):
    """A subclass with its own default."""

    size: int = 9


@dataclass
class _HoldsBase:
    """A field whose class a tag selects."""

    shape: _Base = field(default_factory=_Base)


@dataclass
class _NeedsBase:
    """A required field whose class a tag selects."""

    shape: _Base


@dataclass
class _NeedsInner:
    """A required all-default struct, alone."""

    inner: _Inner


@dataclass
class _NeedsNeedsInner:
    """A required struct built from nothing only through its own required field."""

    outer: _NeedsInner


@dataclass
class _Other:
    """A second struct, for a union."""

    size: int = 5


@dataclass
class _HoldsUnion:
    """Optional and multi-variant union fields."""

    opt: _Inner | None = None
    either: _Inner | _Other | None = None


@dataclass
class _Sqlite:
    """A variant a structural match tells apart by its keys."""

    path: str = "db.sqlite"


@dataclass
class _Postgres:
    """The other variant."""

    host: str = "localhost"
    port: int = 5432


@dataclass
class _IntX:
    """A variant a structural match tells apart from ``_StrX`` by the value at ``x``."""

    x: int = 0
    n: int = 1


@dataclass
class _StrX:
    """The same keys as ``_IntX``."""

    x: str = ""
    n: int = 2


@dataclass
class _Job:
    """A struct variant beside a dict one, with a required field."""

    name: str
    retries: int = 0


@dataclass
class _HoldsStructUnions:
    """Unions of structs no class key names."""

    db: _Sqlite | _Postgres | None = None
    v: _IntX | _StrX | None = None
    job: _Job | dict[str, str] = field(default_factory=dict)


@dataclass
class _HoldsAStructUnion:
    """A union of structs no class key names."""

    db: _Sqlite | _Postgres = field(default_factory=_Sqlite)


@dataclass
class _HoldsNestedStructUnion:
    """Unions of structs below a struct field and in a list."""

    sub: _HoldsAStructUnion = field(default_factory=_HoldsAStructUnion)
    items: list[_Sqlite | _Postgres] = field(default_factory=list)


@dataclass
class _HoldsList:
    """Struct items below a list, a dict and a tuple field."""

    items: list[_Inner] = field(default_factory=list)
    by_name: dict[str, _Inner] = field(default_factory=dict)
    t: tuple[int, ...] = (0, 1)


@dataclass
class _Deletes:
    """A field of each kind a key delete can stand below, none with a laid default."""

    inner: _NeedsHost
    d: dict[str, int] = field(default_factory=dict)
    dd: dict[str, dict[str, int]] = field(default_factory=dict)
    a: Any = None
    opt: _Inner | None = None
    either: _Inner | _Other | None = None
    ld: list[dict[str, int]] = field(default_factory=list)
    xs: list[int] = field(default_factory=list)
    pair: _Pair | None = None


def _lay(target: Any, data: dict[Any, Any], *, for_resolution: bool = True) -> tuple[dict[Any, Any], set[Any]]:
    laid = lay_defaults(target, data, for_resolution=for_resolution)
    return laid.data, set(laid.untouched)


class TestWhatIsLaid:
    """A leaf, or a container of leaves, whether the class declares it or a factory makes it."""

    def test_leaves_tuples_and_namedtuples_are_laid_untouched(self) -> None:
        """Each leaf as it is, a tuple and a namedtuple as their positional list, a factory's list as it made it."""
        data, untouched = _lay(_Leaves, {})
        assert data == {
            "n": 42,
            "f": 0.5,
            "b": True,
            "s": "plain",
            "e": "$${HOME}",
            "none": None,
            "color": _Color.RED,
            "path": Path("/tmp"),  # the default above
            "t": [0, 0],
            "pair": [1, 2],
            "xs": [1],
            "required": 0,
        }
        assert untouched == {(k,) for k in data}

    def test_a_string_is_escaped_only_for_resolution(self) -> None:
        """``from_dict()`` resolves nothing, so it lays nothing it would have to escape."""
        data, untouched = _lay(_Leaves, {"t": {ListOp.APPEND: [1]}}, for_resolution=False)
        assert data == {"t": [0, 0, 1]}
        assert untouched == set()

    def test_a_factory_that_raises_lays_nothing(self) -> None:
        """Construction calls it again and reports what it raises (FEAT-38)."""

        def refuse() -> list[int]:
            raise AssertionError

        @dataclass
        class _Factory:
            xs: list[int] = field(default_factory=refuse)

        assert _lay(_Factory, {}) == ({}, set())

    def test_a_tuple_of_instances_is_laid_as_their_members(self) -> None:
        """Each instance is laid as the members it holds, inside a tuple too (FEAT-39)."""

        @dataclass
        class _HoldsInstances:
            pair: tuple[_Inner, _Inner] = (_Inner(), _Inner(port=1))

        assert _lay(_HoldsInstances, {}) == ({"pair": [{"port": 80}, {"port": 1}]}, {("pair",)})


@dataclass
class _Seeded:
    """A dataclass whose instance does not hold its ``InitVar``."""

    n: int = 1
    seed: InitVar[int] = 0

    def __post_init__(self, seed: int) -> None:
        self.n += seed


class _KeepsAnother:
    """A plain class that does not hold its parameter ``b`` as itself."""

    def __init__(self, a: int = 1, b: int = 2) -> None:
        self.a = a
        self._b = b


@dataclass
class _HoldsItself:
    """An instance holding itself."""

    me: Any = None


def _holding_itself() -> _HoldsItself:
    held = _HoldsItself()
    held.me = held
    return held


@dataclass(frozen=True)
class _Frozen:
    """A struct whose instance a dataclass takes as a plain default."""

    port: int = 80


@dataclass
class _Instances:
    """Struct instance defaults, laid or not (FEAT-39)."""

    inner: _Inner = field(default_factory=lambda: _Inner(port=1))
    frozen: _Frozen = _Frozen(9)
    items: list[_Inner] = field(default_factory=lambda: [_Inner(port=2)])
    anything: Any = field(default_factory=lambda: _Inner(port=3))
    seeded: _Seeded = field(default_factory=lambda: _Seeded(seed=5))
    keeps: _KeepsAnother = field(default_factory=_KeepsAnother)
    itself: _HoldsItself = field(default_factory=_holding_itself)
    optional: list[_Inner] | None = field(default_factory=lambda: [_Inner(port=4)])
    optional_dict: dict[str, _Inner] | None = field(default_factory=lambda: {"k": _Inner(port=5)})


class TestAnInstanceIsLaidAsItsMembers:
    """An instance default is laid as the constructor's members it holds, or not at all (FEAT-39)."""

    def test_an_instance_is_laid_as_its_members(self) -> None:
        """Declared or made, alone, in a list or under ``Any``, where ``Any`` takes its class key."""
        data, untouched = _lay(_Instances, {})
        assert data["inner"] == {"port": 1}
        assert data["frozen"] == {"port": 9}
        assert data["items"] == [{"port": 2}]
        assert data["anything"] == {"port": 3, _TAG: f"{__name__}._Inner"}
        assert {("inner",), ("frozen",), ("items",), ("anything",)} <= untouched

    def test_an_optional_containers_elements_are_typed_by_the_variant_holding_it(self) -> None:
        """Below ``list[_Inner] | None``, an element is an ``_Inner``, laid with no class key, as the dump writes it."""
        data, _ = _lay(_Instances, {})
        assert (data["optional"], data["optional_dict"]) == ([{"port": 4}], {"k": {"port": 5}})

    @pytest.mark.parametrize("name", ["seeded", "keeps", "itself"])
    def test_an_instance_not_holding_its_members_is_not_laid(self, name: str) -> None:
        """An ``InitVar`` the instance does not hold, a parameter kept under another name, an instance in itself."""
        data, _ = _lay(_Instances, {})
        assert name not in data

    def test_a_source_refines_it(self) -> None:
        """The source's key over the instance's members, as over a lower file holding them."""
        data, _ = _lay(_Instances, {"inner": {"port": 7}, "items": {ListOp.APPEND: [{"port": 8}]}})
        assert data["inner"] == {"port": 7}
        assert data["items"] == [{"port": 2}, {"port": 8}]


def _cyclic(kind: type[dict[Any, Any]] | type[list[Any]]) -> Any:
    held: Any = kind()
    if isinstance(held, dict):
        held["self"] = [held]
    else:
        held.append({"self": held})
    return held


def _nested(levels: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for _ in range(levels):
        out = {"k": [out]}
    return out


class TestAContainerPastTheDepthBoundIsNotLaid:
    """A default no file could hold, one in itself or nested past the bound, is the class's own object."""

    @pytest.mark.parametrize(
        "make",
        [lambda: _cyclic(dict), lambda: _cyclic(list), lambda: _nested(1000)],
        ids=["dict-in-itself", "list-in-itself", "deep"],
    )
    def test_the_field_holds_what_the_factory_made(self, make: Any) -> None:
        """Nothing is laid, and the build takes the object rather than recurse into it."""
        made: list[Any] = []

        @dataclass
        class _Holds:
            g: Any = field(default_factory=lambda: made.append(make()) or made[-1])
            n: int = 1

        assert _lay(_Holds, {}) == ({"n": 1}, {("g",), ("n",)})
        made.clear()
        built = confarg.load(_Holds, argv=["--n", "2"], env={})
        assert built.n == 2
        assert len(made) == 1
        assert built.g is made[0]

    def test_a_shared_container_is_laid(self) -> None:
        """One met twice side by side holds no cycle."""

        @dataclass
        class _Shares:
            g: Any = field(default_factory=lambda: [shared := {"a": 1}, shared])

        assert _lay(_Shares, {})[0] == {"g": [{"a": 1}, {"a": 1}]}


class TestWhereItIsLaid:
    """Below the nodes construction builds as one known class, and nowhere else."""

    def test_a_required_all_default_struct_is_laid_whole(self) -> None:
        """Construction builds it from ``{}``, so its class's defaults are what it holds."""
        data, untouched = _lay(_Outer, {})
        assert data == {"inner": {"port": 80}, "made": {"port": 1}}
        assert untouched == {("inner",), ("made",)}

    def test_a_struct_built_from_nothing_through_its_own_required_field_is_laid_whole(self) -> None:
        """Construction builds ``_NeedsInner`` from ``{}`` by building its own field, at any depth (BUG-304)."""
        data, untouched = _lay(_NeedsNeedsInner, {})
        assert data == {"outer": {"inner": {"port": 80}}}
        assert untouched == {("outer",)}

    def test_a_required_struct_demanding_its_tag_is_not_laid(self) -> None:
        """Construction refuses it untagged rather than build the base from nothing, so nothing is laid (BUG-304)."""
        assert _lay(_NeedsBase, {}) == ({}, set())

    def test_a_present_node_gets_its_classs_defaults(self) -> None:
        """Below a node the data holds, every absent field with a default is laid, the instance default's first."""
        data, untouched = _lay(_Outer, {"needy": {"host": "h"}, "made": {}})
        assert data["needy"] == {"host": "h", "port": 80}
        assert data["made"] == {"port": 1}
        assert ("needy", "port") in untouched

    def test_a_tag_lays_the_tagged_classs_defaults(self) -> None:
        """The class construction will build, not the annotation's."""
        data, _ = _lay(_HoldsBase, {"shape": {_TAG: f"{__name__}._Wide"}})
        assert data["shape"]["size"] == 9

    @pytest.mark.parametrize(
        "tag",
        ["${kind}", "no.such.Module", f"{__name__}._Other"],
        ids=["expression", "unimportable", "no-subclass"],
    )
    def test_an_uncertain_tag_lays_nothing(self, tag: str) -> None:
        """Where construction will refuse or the class is unknown, nothing is laid below."""
        node = {_TAG: tag}
        data, _ = _lay(_HoldsBase, {"shape": node})
        assert data["shape"] is node

    def test_an_optional_struct_gets_its_defaults(self) -> None:
        """The one non-None variant is certain."""
        data, _ = _lay(_HoldsUnion, {"opt": {}})
        assert data["opt"] == {"port": 80}

    def test_a_multi_variant_union_lays_nothing_without_a_tag(self) -> None:
        """Structural matching reads the keys, so no variant is certain."""
        data, _ = _lay(_HoldsUnion, {"either": {}})
        assert data["either"] == {}

    def test_a_tag_selects_one_variant(self) -> None:
        """A tag naming a subclass of exactly one variant lays that class's defaults."""
        data, _ = _lay(_HoldsUnion, {"either": {_TAG: f"{__name__}._Other"}})
        assert data["either"]["size"] == 5

    @pytest.mark.parametrize(
        ("field_name", "node", "laid"),
        [
            ("db", {"host": "db1"}, {"host": "db1", "port": 5432}),
            ("db", {"host": "${h}"}, {"host": "${h}", "port": 5432}),
            ("db", {"path": DICT_DELETE, "host": "db1"}, {"host": "db1", "port": 5432}),
            ("v", {"x": 7}, {"x": 7, "n": 1}),
            ("v", {"x": "abc"}, {"x": "abc", "n": 2}),
            ("job", {"name": "build"}, {"name": "build", "retries": 0}),
        ],
        ids=["keys", "keys-over-an-expression", "keys-after-a-delete", "value-int", "value-str", "struct-beside-dict"],
    )
    def test_a_structural_match_lays_the_variant_it_picks(
        self,
        field_name: str,
        node: dict[str, Any],
        laid: dict[str, Any],
    ) -> None:
        """The variant construction's struct match picks, over the node construction reads (BUG-357)."""
        data, untouched = _lay(_HoldsStructUnions, {field_name: node})
        assert data[field_name] == laid
        assert (field_name, next(iter(laid.keys() - node.keys()))) in untouched

    @pytest.mark.parametrize(
        ("field_name", "node"),
        [
            ("v", {"x": "${k}"}),
            ("v", {"x": "a$${k}"}),
            ("db", {}),
            ("db", {"host": "db1", "path": "x"}),
            ("job", {"owner": "ops"}),
        ],
        ids=["value-expression", "value-escape", "ambiguous", "no-variant-covers", "dict-variant"],
    )
    def test_no_variant_certain_before_resolution_lays_nothing(self, field_name: str, node: dict[str, Any]) -> None:
        """An expression the value step would read defers it; no single match, nothing (BUG-357)."""
        data, _ = _lay(_HoldsStructUnions, {field_name: node})
        assert data[field_name] is node

    @pytest.mark.parametrize(
        ("field_name", "node", "recorded"),
        [
            ("db", {}, True),
            ("db", {"host": "db1", "path": "x"}, True),
            ("job", {"owner": "ops"}, True),
            ("db", {"host": "db1"}, False),
            ("v", {"x": "${k}"}, False),
            ("db", {"host": "${h}", "path": "x"}, False),
        ],
        ids=["ambiguous", "no-variant-covers", "dict-variant", "decided", "deferred", "holding-an-expression"],
    )
    def test_an_undecided_union_is_recorded(self, field_name: str, node: dict[str, Any], *, recorded: bool) -> None:
        """The match decided nothing and no expression stood in its way: a miss below reports it (BUG-357)."""
        undecided = lay_defaults(_HoldsStructUnions, {field_name: node}, for_resolution=True).undecided
        assert [(u.path, u.node) for u in undecided] == ([((field_name,), node)] if recorded else [])

    def test_a_settle_replaces_the_record_below_it(self) -> None:
        """A node settled into ``{}`` is recorded; a settle above it that decides it takes the entry out (BUG-367)."""
        laid = lay_defaults(_HoldsNestedStructUnion, {}, for_resolution=True)
        settle = settle_pending(_HoldsNestedStructUnion, laid)
        settle({"sub": {"db": {}}}, ("sub", "db"), {})
        assert [u.path for u in laid.undecided] == [("sub", "db")]
        settle({"sub": {"db": {"host": "h"}}}, ("sub",), {"db": {"host": "h"}})
        assert laid.undecided == []

    def test_a_settled_list_item_is_recorded_at_its_position(self) -> None:
        """Resolution names an item by its position's text; the record names it as the laying walk does (BUG-367)."""
        laid = lay_defaults(_HoldsNestedStructUnion, {}, for_resolution=True)
        settle_pending(_HoldsNestedStructUnion, laid)({"items": [{}]}, ("items", "0"), {})
        assert [u.path for u in laid.undecided] == [("items", 0)]

    def test_containers_are_walked(self) -> None:
        """A list item, an appended item and a dict value each get the item's defaults.

        The append is applied over nothing first, so the item is laid at the index it builds at.
        """
        data, untouched = _lay(
            _HoldsList,
            {"items": {ListOp.APPEND: [{}]}, "by_name": {"a": {}}},
        )
        assert data["items"] == [{"port": 80}]
        assert data["by_name"] == {"a": {"port": 80}}
        assert ("items", 0, "port") in untouched

    def test_a_carried_base_is_not_combined_with_the_default(self) -> None:
        """A ``__base__`` replaces what lies below: the ops apply over it, never over the default ``(0, 1)``."""
        data, _ = _lay(_HoldsList, {"t": {ListOp.BASE: [5], ListOp.APPEND: [6]}})
        assert data["t"] == [5, 6]

    def test_a_carried_expression_is_left_as_it_is(self) -> None:
        """What lies below the patch is unknown until resolution: no default is laid under it."""
        node = {ListOp.BASE: "${other}", ListOp.APPEND: [6]}
        data, _ = _lay(_HoldsList, {"t": node})
        assert data["t"] is node

    def test_a_pin_is_left_as_it_is(self) -> None:
        """A cast pin is a value, read by construction."""
        pin = {_defaults.CAST_KEY: "int", _defaults.VALUE_KEY: 5}
        data, _ = _lay(_HoldsList, {"t": pin})
        assert data["t"] is pin

    def test_the_data_is_never_mutated(self) -> None:
        """Every node is copied where something is laid, and only there."""
        given = {"items": [{}], "t": {ListOp.APPEND: [2]}}
        kept = copy.deepcopy(given)
        _lay(_HoldsList, given)
        assert given == kept

    def test_a_non_struct_target_is_walked_below_its_root_key(self) -> None:
        """``__root__`` holds a non-struct target's value."""
        data, untouched = _lay(list[_Inner], {_defaults.ROOT_KEY: [{}]})
        assert data == {_defaults.ROOT_KEY: [{"port": 80}]}
        assert untouched == {(_defaults.ROOT_KEY, 0, "port")}

    def test_a_dict_target_lays_nothing(self) -> None:
        """No declaration, no default."""
        given = {"a": 1}
        assert _lay(dict[str, Any], given) == (given, set())


class TestAKeyDeleteThatMetNothing:
    """A key delete no layer met, the defaults included, deletes nothing (BUG-98).

    It is dropped, and so is every dict it alone filled, so the data reads as if no source
    had spelled it.
    """

    @pytest.mark.parametrize(
        ("data", "laid"),
        [
            ({"d": {"x": DICT_DELETE, "y": 1}}, {"d": {"y": 1}}),
            ({"d": {"x": DICT_DELETE}}, {}),
            ({"dd": {"k": {"x": DICT_DELETE}, "j": {"x": 1}}}, {"dd": {"j": {"x": 1}}}),
            ({"a": {"k": {"z": DICT_DELETE}}}, {}),
            ({"inner": {"port": DICT_DELETE}}, {}),
            ({"opt": {"port": DICT_DELETE}}, {}),
            ({"either": {"size": DICT_DELETE}}, {}),
            ({"either": {_TAG: f"{__name__}._Other", "size": DICT_DELETE}}, {"either": {_TAG: f"{__name__}._Other"}}),
            ({"ld": {"0": {"k": DICT_DELETE}}}, {}),
            ({"pair": {"x": DICT_DELETE}}, {}),
            ({"d": {}}, {"d": {}}),
        ],
        ids=[
            "dict-key",
            "dict-emptied",
            "nested-dict",
            "any",
            "struct-field",
            "optional-struct",
            "unsettled-union",
            "tagged-union",
            "list-item-patch",
            "namedtuple-field",
            "an-empty-dict-written-stays",
        ],
    )
    @pytest.mark.parametrize("for_resolution", [True, False])
    def test_it_is_dropped_with_the_dicts_it_alone_filled(
        self,
        data: dict[Any, Any],
        laid: dict[Any, Any],
        for_resolution: bool,  # noqa: FBT001  # a parametrized mode, not a call's flag
    ) -> None:
        """The delete goes, and a dict left empty by it goes too, before any default is laid."""
        result = lay_defaults(_Deletes, data, for_resolution=for_resolution)
        assert drop_untouched(result.data, result, for_construction=False) == laid

    @pytest.mark.parametrize(
        "data",
        [
            {"xs": {"0": DICT_DELETE}},
            {"pair": {ListOp.BASE: [7, 8], "x": DICT_DELETE}},
        ],
        ids=["bare-index-delete", "namedtuple-field-over-a-base"],
    )
    def test_a_delete_a_sequence_reads_is_left_to_construction(self, data: dict[Any, Any]) -> None:
        """A list index's bare delete is construction's to refuse, a namedtuple's over a carried base its to unset."""
        assert _lay(_Deletes, data, for_resolution=False)[0] == data

    def test_a_struct_field_deleted_gets_its_default_laid(self) -> None:
        """A deleted field reads as one no source set, so an expression reads its default."""
        data, untouched = _lay(_Outer, {"inner": {"port": DICT_DELETE}, "needy": {"host": "h"}})
        assert data["inner"] == {"port": 80}
        assert ("inner",) in untouched

    def test_a_non_struct_root_left_empty_is_no_root(self) -> None:
        """A root its deletes alone filled reads as no root value at all."""
        assert _lay(dict[str, int], {_defaults.ROOT_KEY: {"x": DICT_DELETE}})[0] == {}


@dataclass
class _UnsetPositions:
    """Fixed-length fields whose positions a delete or a by-name patch leaves unset."""

    pf: _Pair = _Pair(5, 6)  # noqa: RUF009  # a laid default that disagrees with the class's
    pp: _Pair | None = None
    t: tuple[int | None, int] = (1, 2)


class TestAnUnsetPositionIsLaidAsItBuilds:
    """At a position a fixed-length node leaves unset, the layer lays what construction fills it with (BUG-243).

    So a reference reads the value the field builds to: a namedtuple field's class default, a
    fixed tuple's ``None`` where its type takes it, each recorded untouched.
    """

    def test_a_deleted_position_takes_its_class_default_not_the_fields(self) -> None:
        """The delete takes the position out of the laid ``Pair(5, 6)``; ``x`` reads the class's 1."""
        data, untouched = _lay(_UnsetPositions, {"pf": {"x": DICT_DELETE}})
        assert data["pf"] == {"y": 6, "x": 1}
        assert ("pf", "x") in untouched

    def test_a_by_name_node_gets_its_class_defaults(self) -> None:
        """A namedtuple a source spells by field name reads its other fields' defaults."""
        data, untouched = _lay(_UnsetPositions, {"pp": {"y": 5}})
        assert data["pp"] == {"y": 5, "x": 1}
        assert ("pp", "x") in untouched

    def test_an_unset_optional_tuple_position_is_none(self) -> None:
        """A fixed tuple's position that takes ``None`` is laid ``None``."""
        data, untouched = _lay(_UnsetPositions, {"t": {"0": DICT_DELETE}})
        assert data["t"] == {"1": 2, "0": None}
        assert ("t", "0") in untouched

    def test_nothing_is_laid_without_resolution(self) -> None:
        """``from_dict()`` resolves nothing, so only the delete is consumed."""
        assert _lay(_UnsetPositions, {"pf": {"x": DICT_DELETE}}, for_resolution=False)[0] == {"pf": {"y": 6}}


class TestDropUntouched:
    """What was laid untouched is taken out again, never by mutation."""

    def test_the_laid_defaults_come_back_out(self) -> None:
        """Laying then dropping gives the data back, a patched default kept."""
        laid = lay_defaults(_HoldsList, {"items": [{}], "t": {ListOp.APPEND: [2]}}, for_resolution=True)
        assert drop_untouched(laid.data, laid, for_construction=False) == {"items": [{}], "t": [0, 1, 2]}
