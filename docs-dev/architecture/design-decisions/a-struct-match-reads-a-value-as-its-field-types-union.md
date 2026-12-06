# A struct match reads a value as the union of its field types

When several struct variants of a union take a mapping's keys, its values tell them apart as a union of leaves would read them: each value meets the scalar variants of the field types the candidates declare at its key, a union field spread into its own, in the [stealing rank](../types/stealing-rule.md#stealing-rule), through the walk a scalar union reads a value by (`_construct._first_scalar_variant_taking`), on every channel (BUG-361, BUG-351, maintainer's choice).

It runs in two steps (`_construct._refined`, each key read by `_construct._ValueReading`):

1. **Taking.**
   A candidate stays when its field type takes every value: a variant of it takes the value in the walk, or one the walk does not read (`None`, a nested struct, a collection, `Any`) matches it (`_value_matches_type`).
   A scalar variant the walk refused takes nothing, so an `Enum` field refusing a non-member is out, though the match answers `True` for a type it does not know.
2. **Ranking.**
   Among the candidates left, a candidate stays when, at every key, its field type holds a variant taking the value at the first rank any of theirs takes it at.
   A tie within that rank keeps every candidate holding a taker, and two keys ranking different candidates first keep them all: both are refused as ambiguous.

```python
@dataclass
class A:
    x: float


@dataclass
class B:
    x: bool


@dataclass
class I:
    x: int


@dataclass
class S:
    x: str


@dataclass
class AO:
    x: float | None


@dataclass
class A2:
    x: float
    y: int


@dataclass
class I2:
    x: int
    y: float


@dataclass
class LA:
    kind: Literal["a"]


@dataclass
class LAB:
    kind: Literal["a", "b"]
```

| Union | Value | Before | Now |
|---|---|---|---|
| `A \| B` | file `x: 1` | ambiguous | `A(x=1.0)`: a `bool` refuses a file's `1` |
| `A \| S` | file `x: 1` | ambiguous | `A(x=1.0)` |
| `A \| I` | file `x: 1` | `I(x=1)` | `I(x=1)`: `int` ranks above `float` |
| `A \| I` | `--s.x 1` | ambiguous | `I(x=1)`, as the file builds |
| `I \| S` | `--s.x 5` | ambiguous | `I(x=5)` |
| `AO \| I` | file `x: 1` | ambiguous | `I(x=1)`: `float \| None` ranks by its variants |
| `A2 \| I2` | file `{x: 1, y: 1}` | ambiguous | ambiguous: `x` ranks `I2` first, `y` ranks `A2` |
| `LA \| LAB` | file `kind: a` | ambiguous | ambiguous: two `Literal` types tie in rank |

A key the candidates tell apart by refusal still decides first: under `TaggedBool | TaggedStr`, a `Literal[1]` and a `Literal[2]` `id` beside a `bool` and a `str` `value`, `{id: 2, value: true}` builds `TaggedStr`, though `bool` ranks above `str` for `true`, because `TaggedBool` refuses the `2`.

The dump's `_needs_tag` asks the same match, so a variant its value picks is written without the class key, and reads back.

## Why

- **A file's `1` was no `float`** (BUG-361).
  `_float_matches_value` took a native `float` and a token, so `A | B` refused the `1` a `float` field builds ([a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits)).
  Taking a native int there alone would have made `A | I` ambiguous for the `1` it built as `I`: the match needed the rank `int` has above `float`.
- **A token matched every field type that could read it** (BUG-351).
  A `str` field takes every token, so argv and the environment refused as ambiguous what a file's value built, which [cross-channel parity](../invariants.md#cross-channel-parity) forbids.
- **One decision-maker.**
  The walk is the one a scalar union, an expression reading a union's leaf and now the struct match ask, so a value reads alike as a field of `x: float | int` and as the field `x` of two struct variants; a rank of its own for the match would be a second model that drifts.
- **Order decides nothing.**
  Each key ranks among the same candidates, and a tie within a rank keeps them all, so neither the order of the keys nor the order the union is declared in picks a struct; the class key remains the remedy.

## Rejected

- **Ranking what `_value_matches_type` matches**, by `_steal_rank`.
  Cheaper, but the match answers `True` for a type it does not know, so `Color | str` (an `Enum` field beside a `str` one) took a file's `foo` for the `Enum`, which then refused it.
- **Ranking native values only**, leaving tokens to BUG-351: two rules for one value, which [a union ranks every value](a-union-ranks-every-value.md#a-union-ranks-every-value) rejects.
- **Counting the keys a candidate ranks first**, or **the first field deciding**: a scoring rule no scalar union has, and an order the stealing rank rejects everywhere else.
- **Declaration order breaking a tie between structs**, as it does between scalar variants: a struct union would depend silently on the order of its members where it refused before.
- **Leaving a union field out of the rank**: `x: float | None` and `x: float` would tell structs apart differently, and an optional field is the common case.
- **Leaving a Callable field out of the rank**, as an expression's reading does to build no callable: a Callable would read differently beside a struct than beside a scalar.
- **Ranking in one step**, among every candidate: a candidate another key refuses could rank first at its own key and leave the match ambiguous, which broke the `Literal` discriminator above.

## What it costs

- A value is built once more by the match, for each scalar variant of the candidates' field types: a float overflow met there is silenced, construction warning of what it builds (`_construct._quietly_taking`).
- A spec meeting a Callable field imports the module it names while the match reads it, which construction would import anyway once the Callable variant is picked.

## Precedents

pydantic 2's smart mode (run) builds `A` for a file's `1` under `A | B` and `A | S`, as here, but `A | I` builds the first declared of the two, `A` or `I`, since an int is a strict `float` there: declaration order breaks the tie this decision leaves to the rank.
msgspec, cattrs and tyro refuse an untagged union of structs ([a union offers a mapping to every variant](a-union-offers-a-mapping-to-every-variant.md#a-union-offers-a-mapping-to-every-variant)).
