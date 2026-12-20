# Int ranks above float

In the [stealing rank](../types/stealing-rule.md#stealing-rule), `int` comes before `float`: a whole number is an `int` and anything else a `float`, in `int | float` and `float | int` alike, from every channel (maintainer's choice, BUG-154).

```python
@dataclass
class C:
    a: int | float = 0
```

| Value | Builds |
|---|---|
| `--a 1` | `1` |
| `--a 1.5`, `--a 1e3` | `1.5`, `1000.0`: `int` refuses the text |
| `--a 0x10` | `16` |
| file `a: 1` | `1` |
| file `a: 1.0` | `1.0` |
| `dump(C(a=1))` | `{'a': 1}` |

## Why

The rank was made total from the tutorial's `[float, int, bool, None]`, read in the order it is written, where the bracket grouped the numbers ([stealing rule for text in unions](stealing-rule-for-text-in-unions.md#stealing-rule-for-text-in-unions)).
Of the pairs in it, only `int` above `bool` has a reason: `1` is a number and `yes` a bool.
Text goes to the most specific type that accepts it, and `int` is the more specific number; under `float > int`, `int` in `int | float` would take only a hex, octal or binary token.

Since [a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits), the rank alone decides a file's `1` and `--a 1` alike, and `int` first keeps a file's `1` an `int`, matches every precedent for a native value, and lets every number in such a field dump bare.

## Rejected

- Keeping `float > int`.
  A file's `1` would become `1.0`, and every `int` such a field holds, its default `0` included, would dump as `{__cast__: int, __value__: 1}`, since a bare `1` reads back as a `float`.
- An exact type first for a native value, pydantic's smart mode: a file's `1` the `int`, `--a 1` a `1.0`.
  One text would build two values, which [a union ranks every value](a-union-ranks-every-value.md#rejected) rejects as two orders for one value.

## Precedents

pydantic (lax and strict) and msgspec keep a native `1` an `int` in `int | float` and `float | int` (run).
For text, pydantic, jsonargparse and tyro follow declaration order, `'1'` being `1` in `int | float` and `1.0` in `float | int` (run); confarg's rank ignores declaration order.
