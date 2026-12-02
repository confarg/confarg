# A resolved number has its field's type

`resolve()` gives each number the type its field builds, whichever source wrote it (maintainer's choice): a file's `1` at a `float` is `1.0`, `--u 1e12` at `int | float` is `1e12`, and `f: ${i}` at a `float` is a float.
Until then it handed on what the sources wrote: a token was typed only where one type is certain, and a file's value or an expression's result not at all, so the dict and the object `build()` makes of it disagreed.

`_typed_read.type_numbers` is the walk, run by `resolve()` on what `_resolve_over_defaults` returns, and not by `build()`, whose construction types every leaf anyway.
It shares the walk an expression's reading takes (`_typed_read._walk`, stepping by `TypedAt`), and reads a leaf by the coercion construction reads it by: `_coerce_leaf`, to the builtin the field reads as or, in a union of several, the builtin the variant construction picks reads as (`read_union_leaf`).

- **Numbers only.**
  Only a native `int` or `float`, or a token that spells one (`_int_matches_value`, `_float_matches_value`), is typed, so no other value reaches a variant's coercer, constructor or import: `type | int` given `pkg.mod.K` imports nothing.
  A field's `int` or `float`, and a subclass's field, held as the plain builtin as the merged dict holds it, alone or picked in a union alike: `m: Meters` and `m: Meters | str` both resolve a file's `1` to `1.0`.
  An `Enum`, a registered leaf, text, a bool and `None` stay as written, so `RED` is still `RED` and the dict one a writer accepts.
- **What the type refuses stays as written**, for construction to refuse: `--i abc` resolves to `'abc'`.
  A subclass checks the value as its builtin only, so a value its constructor refuses is typed all the same, and refused at construction.
  The pick in a union warns of no overflow and raises nothing: a variant's coercer or constructor raising anything leaves the value as written, construction reporting it at its position ([a constructor's `TypeError` is a refusal](no-constructor-runs-before-every-error-is-found.md#a-constructors-typeerror-is-a-refusal), BUG-269).
- **Not typed**: a cast, which construction pins; a node holding a pending op; a node no type is known for, `Any` and the `locals` namespace; a dict key.
  Nor a position the typed merge has no one type for: an index key of a dict at a union whose variants read it apart (`list[float] | dict[str, int]` given `{"0": 1}` resolves to `1` and builds `[1.0]`), and anything below a tuple or other container a caller hands in, since the walk enters a dict and a list only (`tuple[float, ...]` given the tuple `(1, 2)` resolves as written and builds `(1.0, 2.0)`).
- **An overflow warns here**, once, naming the field's path, since `from_dict()` then meets the infinity and has nothing to warn of.

`merge()` still holds what was written, so a saved merge is the sources' own spelling.

## YAML's `1e12` is text

YAML 1.1 reads a float only with a dot and a signed exponent, so PyYAML hands over `1e12` as a string, and confarg forwards the file reader's scalar types faithfully: `f: 1e12` resolves to `'1e12'` and construction refuses it, with no hint and no warning (maintainer's choice).
`1.0e+12` is a number.

## Rejected

- **Typing a file's value in `merge()`**, refused already ([an expression reads a typed leaf as its object](an-expression-reads-a-typed-leaf-as-its-object.md#rejected), [dump round-trips at the built object](dump-round-trips-at-the-built-object.md#dump-round-trips-at-the-built-object)); it would not reach an expression's result either.
- **Raising on a value the type refuses**: `resolve()` would validate, which `check()` does.
- **Reading YAML's `1e12` as a float in the loader**, as jsonargparse does: a `str` field holding `1e12` loads today and would be refused.
- **Marking that scalar a token**, for the type to decide: an exception to the [token model](../types/token-model.md#token-model), and `float | str` would become a float.
- **`1e12` at an `int`**: an `int` never reads a `float` ([a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits)).
- **A walk of its own**, beside the one an expression's reading takes: the two stepped alike, and would have drifted apart.
- **Keeping a union's subclass instance as written**, since its constructor may not give the builtin back: `Meters` and `Meters | str` would type the same number apart, where coercing the value to the builtin the pick reads as types it alike.

## Precedents

Run, pydantic 2.14, cyclopts 5.3 and jsonargparse 4.53: all three refuse the text `1e12` at an `int`; `0x10` at a `float` is refused by pydantic and cyclopts, and `16.0` in jsonargparse; YAML `1e12` is a float in jsonargparse, refused at a `str`.
