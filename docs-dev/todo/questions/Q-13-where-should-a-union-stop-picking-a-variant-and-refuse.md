---
filed: 2026-11-14
where:
  - src/confarg/typedload/_construct.py::_try_construct_union_struct  # the structural match, then the fallback trying each struct
  - src/confarg/typedload/_construct.py::_disambiguate_struct  # keys, then value types (_refined, _type_compatible, _value_matches_type)
  - src/confarg/typedload/_construct.py::_construct_union_by_tag  # a tag several variants admit
  - src/confarg/typedload/_construct.py::_construct_bound_tag  # one class's bindings, the first that builds
  - src/confarg/_naming.py::named_variant  # the first binding types the keys below a tag
  - src/confarg/_default_layer.py::_union  # lays nothing below a union the structural match decides
  - src/confarg/_serialize.py::_needs_tag  # asks the structural match whether a dump needs the tag
  - README.md  # the Unions section sells the untagged match, as examples/6_unions and 8_disambiguation do
---

# Q-13 — Where should a union stop picking a variant and refuse?

A review of two months of tickets counted unions as the one bug stream still rising: about 52 of 305 bug headlines touch unions, tags or variant selection (18, then 13, then 21 in the last six days).
Read one by one, the criticals named in that count split three ways:

- **Which variant takes a mapping several could take**: BUG-288 (an ambiguity inside a variant let the next one take the value), BUG-304 (a field built from nothing let the fallback pick the first variant), BUG-331 (a tag's later binding read as the first binding types it), and BUG-300 (major: a class subclassing two variants refused).
- **The renamable class key**, gone with REF-121: BUG-302, BUG-303, BUG-305.
  None of them can recur under any option below.
- **Something else that meets a union**: BUG-298 (`None` into `int | str`), BUG-283 (a reference to a tagged leaf), BUG-293 (a `call:` value unchecked), BUG-312 (two dict keys read as one).
  None of the options below touches them.

So the question below holds the first group, and two new cells of it found while writing this one (rows 2 and 3 of the table, not filed).
Each cell got its own fix so far.
**Where does confarg stop telling mapping-reading variants apart and refuse instead?**

## The cases, run today

```python
@dataclass
class Sqlite:
    path: str = "db.sqlite"


@dataclass
class Postgres:
    host: str = "localhost"
    port: int = 5432


@dataclass
class Job:
    name: str
    retries: int = 0


@dataclass
class Box[T]:
    item: T


@dataclass
class A:
    a: int = 0


@dataclass
class B:
    b: int = 0


@dataclass
class AB(A, B):  # declaring it makes A and B demand their tag (construction.md, inheritance)
    pass


@dataclass
class Port:
    value: int = 0


@dataclass
class Name:
    value: str = ""


@dataclass
class C:
    db: Sqlite | Postgres = field(default_factory=Sqlite)
    job: Job | dict[str, str] = field(default_factory=dict)
    box: Box[bool] | Box[int] | None = None
    ab: A | B | None = None
    v: Port | Name | None = None
    store: Sqlite | str = "memory"
    label: str = ""
```

`ty check` accepts every annotation here, `Box[bool] | Box[int]` included (PEP 484 allows a union of two parameterizations; only `isinstance` cannot tell them apart).
`confarg.build(C, …)` for data, `confarg.load(C, argv=…)` for flags; the options are described below the table.

| # | Value | Today (A) | B | C | D |
|---|---|---|---|---|---|
| 1 | `db: {host: db1}`, or `--db.host db1` | `Postgres(host='db1', port=5432)` | refused, naming `Sqlite`, `Postgres` | `Postgres(…)` | refused |
| 2 | `db: {host: db1}`, `label: "port ${db.port}"` | `MissingReferenceError: Field 'db.port' not found`; with `class: __main__.Postgres`, `'port 5432'` | the tag is required, so `'port 5432'` | `'port 5432'` if the default layer lays the one match | as B |
| 3 | `v: {value: 5}` from a file; `--v.value 5` or `APP_V__VALUE=5` | `Port(value=5)`; `AmbiguousUnionError … Port, Name` | refused on every channel | refused on every channel | refused |
| 4 | `box: {item: 1}` from a file; `--box.item 1`; `--box.class __main__.Box --box.item 1` | `Box(item=1)`; `AmbiguousUnionError … Box, Box`, whose remedy is the tag; `Box(item=True)` | refused, tagged too: the key names `Box`, not a binding | refused untagged; tagged as A (BUG-331) | as B |
| 5 | `ab: {class: __main__.AB, a: 1}` | `AmbiguousUnionError: Class '__main__.AB' at 'ab' matches multiple union variants` | refused | builds `AB` once BUG-300 lands | refused |
| 6 | `job: {name: build}`; `job: {owner: ops}` | `Job(name='build', retries=0)`; `{'owner': 'ops'}` | refused (or `{'name': 'build'}`, see B) | as A | as B |
| 7 | `store: {path: x.db}`; `store: memory` | `Sqlite(path='x.db')`; `'memory'` | as A | as A | refused untagged; `'memory'` |
| 8 | `db: {}` | `AmbiguousUnionError … Sqlite, Postgres` | refused | refused | refused |

Row 2: the default layer lays nothing below "a union a structural match decides" ([a field default is the base layer](../../architecture/design-decisions/a-field-default-is-the-base-layer.md#a-field-default-is-the-base-layer)), so a reference misses a field the build holds.
Row 3: the match refines by value types, and a token `5` is a `str` as well as an `int`, a file's `5` only an `int`, so argv and the environment refuse what a file builds.
Row 4: a file's `1` is no `bool`, the token `1` is both.
The remedy the refusal offers, the tag, builds the `bool` binding (BUG-331).
Row 5: with `AB` declared, `ab: {a: 1}` is refused too (`it has subclasses (cases.AB) but no 'class' key`).
Declaring one class can already make a union tagged-only.

## The options

- **A, the status quo.**
  Every value is offered to every variant: the tag, then structural matching (keys, then value types), then a fallback trying each struct, then the leaf rungs.
  Each new cell is decided on its own.
  Rows 2, 3 and 4 stay open as bugs to file.
  No configuration changes.
- **B, untagged only where the shapes are disjoint.**
  Scalars still rank against each other ([a union ranks every value](../../architecture/design-decisions/a-union-ranks-every-value.md#a-union-ranks-every-value)), a scalar against a container, a list against a dict.
  A union with two or more variants reading a mapping (two structs, two bindings of one generic, a struct and a dict, a struct and a TypedDict once FEAT-45 lands) needs the class key.
  Without it the value is refused, naming the candidates: no ranking of structs by which fields fit, and no fallback.
  B forces two more decisions.
  As written, B leaves `Job | dict[str, str]`'s dict unreachable: a mapping carrying `class` is the tag beside a struct ([construction](../../architecture/types/construction.md#where-no-tag-selects-a-variant-that-reads-a-dict-holds-the-key-as-data)), and one without it is refused.
  So B either refuses that type or reads an untagged mapping as the dict (or the `Any`), which silently turns row 6's `{name: build}` into a dict.
  The class key names a class, never its binding (`class: Box[int]` is rejected, [a generic class is read as a type checker binds it](../../architecture/design-decisions/a-generic-class-is-read-as-a-type-checker-binds-it.md#rejected)).
  So no value selects a binding of `Box[bool] | Box[int]`, and B refuses that union from any mapping.
  Stops loading: rows 1, 4 (file), 6 and `{}` under `Base | AllDefaults`, plus the README's Unions section, tutorial 6 (`--dbpath /path/to.db.sqlite` builds `SQLiteConfig`) and tutorial 8's discriminator pattern (a `Literal` field `type: "postgres"`), all of which need `class` instead.
  Removes from `_construct.py`: the fallback, `_disambiguate_struct`, `_refined`, `_type_compatible`, `_value_matches_type` and its `_SCALAR_MATCHES` family, `_structurally_matches`, `_builds_by_fields`, `_construct_bound_tag`, and the binding grouping of `_construct_union_by_tag`, about 170 lines.
  Outside it: `_naming.named_variant`'s first-binding branch, `_default_layer._union`'s binding count, and `_serialize._needs_tag`'s match (a struct beside another mapping reader is always tagged).
  The default layer then always knows the variant, which closes row 2 by construction.
- **C, B's refusals, with one convenience kept.**
  Untagged, a mapping builds the one struct variant whose keys it fits (required fields, a field built from nothing counting as optional ⊆ keys ⊆ fields), refined only by `Literal` members, which a union recognizes from any channel.
  Zero matches go to the leaf rungs (a dict variant), two or more are refused.
  The value-type refinement and the fallback go.
  Stops loading: rows 3 and 4 from a file (`Port(value=5)`, `Box(item=1)`), which argv already refuses.
  The README, tutorials 6 and 8 and row 6 keep working.
  Removes: the fallback and the value-type refinement (`_refined`, `_type_compatible`, `_value_matches_type`, `_SCALAR_MATCHES` and its four matchers), about 90 lines.
  The match being keys-only and channel-free, the default layer can lay the variant it selects, which closes row 2 (*inferred*: not prototyped).
- **D, tagged unions only.**
  Any union holding a struct variant beside anything but `None` needs the key, as tyro needs a subcommand.
  D is B plus row 7: `Sqlite | str` refuses `{path: x.db}`.
  It removes nothing B does not, and keeps the registered-leaf exemption (a leaf is opaque, [never a struct variant](../../architecture/design-decisions/registered-leaf-is-never-a-struct-variant.md#a-registered-leaf-is-never-a-struct-variant), whose rejected alternative was a tag on every union holding one).

The cast flags (`cli/_build.py::_scalar_cast_types_in_union`, `_union_field_specs`), `_holding.py` and `_tags.py` stay under every option.
Scalars still rank against each other, a cast word a member owns is still that member (BUG-344, BUG-342), and a tag is still imported before registration.

## Recorded decisions that bound the answer

- [No implicit subclass inference](../../architecture/design-decisions/no-implicit-subclass-inference.md#no-implicit-subclass-inference): "Structural matching is unaffected … the variants of a `Union[...]` are named in the annotation".
  The import argument that removed subclass inference does not apply to unions, so B and D need their own reason: channel parity (row 3) and references (row 2).
- [An ambiguity met inside a variant ends the walk](../../architecture/types/construction.md#an-ambiguity-met-inside-a-variant-ends-the-walk): "a refusal of the type would refuse `Cat | Dog` outright, which builds whatever a tag names".
  B and D refuse an untagged value, not the type.
  Only `Box[bool] | Box[int]` becomes a type no mapping builds, since no tag selects its binding.
  BUG-288's rule stays under every option, for `list[Cat | Dog] | list[dict[str, str]]`, whose list variants are still tried in order.
- [`X | Any` reads "typed when it fits, raw otherwise"](../../architecture/types/construction.md#an-any-variant-is-tried-last), recorded while rejecting the refusal of such a union.
  Under B and D, `Opts | Any` reads an untagged mapping raw (or refuses it), so that line holds only for a scalar `X`.
- [Never building a required field from nothing](../../architecture/types/construction.md#a-missing-field-built-from-nothing) was rejected, and C's match keeps reading such a field as optional.
- The approved [Protocol plan](../plans/protocol-typed-fields.md) (line 82) has a tag naming a class two Protocol variants admit build it, through BUG-300.
  Row 5 refused under B and D reverses that plan line.
- The key is `class` under every option ([the class key is `class`](../../architecture/design-decisions/the-class-key-is-class.md#the-class-key-is-class)).

## Precedents

All run in a scratch venv on 3.12, against row 1's, 3's, 4's and 6's types.

| Library | `Sqlite \| Postgres` ← `{host}` | `Port \| Name` ← `{value: 5}` / `{value: '5'}` | `Box[bool] \| Box[int]` ← `{item: 1}` | `Job \| dict` ← `{name}` |
|---|---|---|---|---|
| pydantic 2.14.3, smart | `Postgres` | `Port` / `Name` | `Box(item=1)`, `'1'` gives `True` | `{'name': 'build'}` |
| pydantic, `left_to_right` | `Sqlite(path='db.sqlite')`, `host` dropped | `Port` / `Port(value=5)` | `Box(item=True)` | `Job` |
| msgspec 0.22.0 | `TypeError` at the type: two dataclasses; two Structs must all be tagged | refused at the type | refused at the type | refused at the type: one dict-like type at most |
| cattrs 26.2.1 | refused: "no unique non-default attributes"; `host` required builds `RP` | refused at the type | not run | no hook for the union |
| jsonargparse 4.53.0 | `--cfg.db.host db1` builds `Postgres`; the JSON `{"host": …}` merges onto the default's `Sqlite` and is refused | first that accepts: `5` → `Port`, `x` → `Name` | not run here (BUG-331 ran 4.53: each binding tried on the whole value) | not run |

pydantic's discriminated union refuses a value without its tag and refuses a `dict` variant beside it at the type (`'dict' is not a valid discriminated union variant`).
cattrs' tagged strategy raises `KeyError: '_type'` without the tag.
OmegaConf 2.4.0 accepts `Union[Sqlite, Postgres]` but never picks from data: merging `{db: {host: db1}}` refuses `Key 'host' not in 'Sqlite'`, and only an instance switches the variant (as docs/comparison.md records).
Hydra selects by `_target_` (recalled, not run).
tyro 1.0.17 turns the union into subcommands `db:sqlite` / `db:postgres`: `--db.host db1` without one is exit 2.
So msgspec, cattrs, OmegaConf and tyro sit at B or D. pydantic's smart mode and jsonargparse sit at A, and pydantic's left-to-right mode shows what a fallback builds.

## Recommendation (the author's, for the maintainer to overrule)

**C for untagged values.
For a tag, build a class every admitting variant binds alike once, and refuse a class the variants bind apart.**
C keeps what the README and tutorials 6 and 8 teach, and drops the two mechanisms behind the silent picks: the value-type refinement (row 3, and BUG-304's cousins) and the fallback (BUG-304).
Its match then reads the merged dict alone, so the default layer can follow it (row 2).
B is the cleaner rule and removes more code, but it breaks the library's first union example to fix cells C also fixes.
Its remaining gain over C is `Job | dict`, which B would have to refuse or redefine anyway.
On the tag side, `AB` under `A | B` has one binding, so building it (BUG-300, the Protocol plan) involves no guess.
`Box[bool] | Box[int]` has two the key cannot name, and refusing them is the only answer under which a reference, a cast flag and the parse all read the built value, which BUG-331 showed neither of its options does.
The cost: a union of one generic parameterized apiece builds from no mapping, as msgspec refuses it outright.
The [limitations](../../architecture/limitations.md#subclasses) line and the introspection note's `Box[int] | Box[str]` paragraph would change from "picks by value" to "refused".

Tickets each option settles:

- **A**: none.
  Rows 2, 3 and 4 become bugs to file.
  BUG-300 and BUG-331 stay open as designed.
- **B**: BUG-304 and BUG-295 could not have existed.
  BUG-331 and BUG-300 close as refused, reversing the Protocol plan's line and FEAT-57's two-Protocol case.
  Rows 2 to 4 close.
- **C plus the recommended tag half**: BUG-304 could not have existed.
  BUG-300 closes as planned for `AB` and as refused for distinct bindings.
  BUG-331 closes as refused, and FEAT-68's per-binding reasons become one refusal naming the bindings (*inferred*: FEAT-68 not read in detail).
  Rows 2 to 4 close.
  BUG-295's rule stays.
- **D**: as B, plus `Sqlite | str` needing the key.
- **Every option**: BUG-288's rule stays.
  BUG-298, 283, 293, 312, 344 and 287 are untouched, and BUG-302, 303 and 305 cannot recur since REF-121.
