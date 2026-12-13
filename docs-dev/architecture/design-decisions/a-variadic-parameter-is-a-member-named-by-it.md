# A variadic parameter is a member named by it

A signature is read one way whatever reaches it, a struct's constructor or the target of a `bind:` or `call:`: every parameter is a member named by it, `*args` included as a list and `**kwargs` as a mapping, each typed by its annotation (`_types._variadic_member_type`).

```python
def f(a: int, **kwargs: int): ...
def total(*xs: int) -> int: ...


class K:
    def __init__(self, a: int, **kwargs: int): ...
```

| Spelling | Builds |
|---|---|
| `fn: {bind: pkg.f, args: {a: 1, kwargs: {b: 2}}}`, `--fn.args.kwargs.b 2`, `APP_FN__ARGS__KWARGS__B=2` | `partial(f, 1, b=2)`, `b` an `int` |
| `k: {class: pkg.K, a: 1, kwargs: {b: 2}}`, `--k.kwargs.b 2` | `K(1, b=2)` |
| `fn: {bind: pkg.total, args: {xs: [1, 2]}}`, `--fn.args.xs '[1, 2]'` | `partial(total, 1, 2)` |
| `fn: {bind: pkg.f, args: {a: 1, b: 2}}` | refused: `Unknown bind parameter(s) ['b'] … Valid parameters: ['a', 'kwargs']. f takes other keywords under 'kwargs': {kwargs: {b: <value>}}` |
| `k: {class: pkg.K, a: 1, b: 2}` | refused: `Unknown field(s) ['b'] … Valid fields: ['a', 'kwargs']. K takes other keywords under 'kwargs': {kwargs: {b: <value>}}` |

`_types._CallShape.arguments` is the one place that turns the members into a call, for both routes: the named members go by position where they can ([arguments go by position where they can](../callables.md#arguments-go-by-position-where-they-can)), the `*args` list follows every positional parameter, an unset one before it taking its declared default or being refused, and the `**kwargs` mapping joins the keywords.
A key under `**kwargs` that names a parameter a keyword fills is refused at the key's own path, since a call would bind it there and not into `**kwargs` (`{a: 1, kwargs: {a: 2}}`); one naming a positional-only parameter reaches `**kwargs`, as it does in a call, so `def f(a, /, **kw)` takes `{a: 1, kw: {a: 2}}`.
The dump reads a partial back into the same members, positional arguments past the named ones gathered under `*args` and keywords no parameter takes under `**kwargs`, so every partial a spec builds reads back as it ([round-trip](../callables.md#round-trip)).
`--help` lists a variadic member's flag on both routes, described by its member type.

Why: until FEAT-58, the two routes read the same signature two ways.
A struct already read `**kwargs` as a typed member named `kwargs` and `*args` as a list, but under `args` an extra key beside the parameters bound into `**kwargs` untyped, so `--fn.args.b 2` handed `'2'` to a `**kwargs: int` with no error, and `*args` could not be set at all (BUG-240).
Nesting keeps the one rule that makes a typo an error: a key is a parameter's name or refused, below a struct and under `args` alike, and the machinery every dict and list field has (argv runs, `--help`, the typed merge, the dump) serves the variadic members unchanged.

## An unpacked TypedDict is the member

`**kwargs: Unpack[TD]` makes `kwargs` itself a `TD`, as PEP 692 reads it, not a mapping of `TD` values, so the member is `TD` and reads as a `TD` field does, key by key ([a TypedDict is a struct of its keys](a-typeddict-is-a-struct-of-its-keys.md#a-typeddict-is-a-struct-of-its-keys)): `--k.kwargs.depth 3` hands the constructor the int `3`.
The same reading of `*args: *tuple[int, str]` (PEP 646) is not taken: it is an accepted [limitation](../limitations.md#callables-and-serialization), the element annotation `*xs: int | str` reading the values, and pydantic's `validate_call` refusing the annotation too (BUG-356).

Rejected:

- **Flat extra keys on both routes** (`{a: 1, b: 2}`, `--k.b 2`), as a call site spells them and as pydantic's `validate_call` and a model's typed `__pydantic_extra__` read them (run: `validate_call(f)(a=1, b='2')` gives `{'b': 2}`), and as Hydra's `instantiate` passes every key beside `_target_`.
  A struct with `**kwargs` would then take any typo as an extra key, argv and `--help` would need names no signature lists, and a key spelled like the parameter (`kwargs: …`) would change meaning.
- **Keeping both readings and typing the flat one**: it closes the silent `str`, but one signature keeps two spellings depending on the opener that reaches it.
- **An untyped `dict[str, Any]` for `Unpack[TD]`**: it keeps loading, but hands an argv token to the callee as a `str`, the defect this decision closes.

Precedent: jsonargparse 4.53 (run) refuses an extra key in `init_args` (`Option 'b' is not accepted`) and `--k.kwargs` alike, and takes extras under a separate reserved key, `dict_kwargs: {b: x}`, passed untyped; confarg nests under the parameter's own name instead, which needs no reserved word, and types the values.
