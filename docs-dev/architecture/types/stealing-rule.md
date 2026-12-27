# The stealing rule and its escape hatches

## Stealing rule

When a value meets a union of leaf types, the highest-ranked variant that accepts it "steals" it, a token and a file's value alike ([a union ranks every value](../design-decisions/a-union-ranks-every-value.md#a-union-ranks-every-value)).
The rank is fixed; the order the union happens to be declared in decides nothing (maintainer-confirmed, and what `examples/7_stealing_rule/README.md` teaches):

```text
custom (registered) leaf type > Enum > every other leaf kind > Callable > int > float > bool > None > str
```

`_coerce._steal_rank` is the one place that order is written down and `_steal_order` sorts by it, stably, so declaration order breaks ties within a rank and nowhere else ([invariants](../invariants.md#delegate-to-the-canonical-function)).
The rank orders three things:

- a union's scalar variants (`_construct._ranked_scalar_variants`);
- the union's struct match, which reads each value through that walk at the candidates' field types ([a struct match reads a value as the union of its field types](../design-decisions/a-struct-match-reads-a-value-as-its-field-types-union.md#a-struct-match-reads-a-value-as-the-union-of-its-field-types));
- the members of a `Literal`, each ranked by the type of its value.

An expression reads a union's leaf through the same walk (`_construct.read_union_leaf`), so `${v}` reads the variant construction builds ([values and references](../expressions/values-and-references.md#a-typed-leaf-reads-as-its-object)).

A Callable ranks on its own below them, since it takes anything callable, classes included ([a Callable beside another variant reads its spec](../design-decisions/a-callable-beside-another-variant-reads-its-spec.md#a-string-meets-the-callable-in-rank-just-below-type-references-and-literal)).
The kinds the rule does not name (type references `type` and `type[X]`, `Literal`, a `bytes` Literal member) share the one rank below `Enum`, ahead of the numbers ([design decisions](../design-decisions/stealing-rule-for-text-in-unions.md#stealing-rule-for-text-in-unions)).

Consequences:

- The order applies to every value, but only a token is converted: a file's `"5"` meets `int | str` as text, which `int` refuses, so it is the string.
  A file's string is recognized by a variant that names it (a type reference, an `Enum` member, a `Literal` member, a registered leaf) exactly as the same text on the CLI is.
- `int` ranks above `float`, so a whole number is an `int` and anything else a `float`, a file's `1` and the token `1` alike: `1` is `1` and `1.5` is `1.5` for `int | float` ([design decisions](../design-decisions/int-ranks-above-float.md#int-ranks-above-float)).
- `bool` ranks below `int`, so a numeric token is a number and a bool word is a bool: `1` is `1` and `yes` is `True` for `bool | int`, by the rank alone.
- `None` is ranked like the rest rather than taken first, so an `Enum` member or a registered leaf that accepts `none` outranks it.
  Only a token's none words select the `None` variant, never the empty token `_coerce_leaf` would also accept for a bare `None` target: `str | None` must keep `""` a string.
- Scalar variants are tried through `_construct_scalar`, the canonical single-value constructor, not `_coerce_leaf`, which cannot build `type` or `type[X]` and would let `str` steal a type-ref variant.
- The escape hatches are the `.str`, `.int`, … casts on the CLI and in the environment, and `__cast__` in files.

## Cast pinning in files

`{__cast__: <type name>, __value__: <raw>}` is the file-side escape hatch.
The dict must have exactly these two keys, so a real struct with those fields plus others is never hijacked.
The type name is a scalar cast name or the `__name__` of a registered leaf, and it must name one of the types the field's annotation holds.
The CLI's `.str` and `.int` casts ask the same admission, `_cast.holds_the_cast`, so both spellings read alike and neither places a value the field's type does not accept ([design decisions](../design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds)).
A string `__value__` re-enters coercion as a token; a native value does not.
`_cast` owns both directions of that vocabulary, `type_for_cast_name` reading a name and `cast_name_for_type` writing one, so the reader and the writer cannot drift apart.
The reader takes the registered leaves from the leaf registry in `_typedload._coerce`.

It is also the spelling every channel stores a cast by.
A cast on the CLI or in the environment stores this dict in the merged dict, its `__value__` the token the channel carried, so every walker of the merged dict reads it as a file's ([design decisions](../design-decisions/a-cast-resolves-its-value-before-it-applies.md#a-cast-resolves-its-value-before-it-applies)).
`_serialize_untyped` writes it as it stands, unwrapping the `_StrToken` in `__value__`, so no token reaches a writer.
Writing the coerced value instead would be lossy as soon as a non-scalar leaf variant precedes the scalar: `Color | str` reads `v = "red"` as `Color.RED`, so `--v.str red` would not round-trip at the built object ([design decisions](../design-decisions/dump-round-trips-at-the-built-object.md#dump-round-trips-at-the-built-object)).
`_serialize_untyped` is type-blind and cannot tell the cases apart, so it keeps the pin in every case.
`dump(instance)` serializes a constructed object, which holds no pin, and writes a union's leaf variant bare ([below](#a-unions-leaf-variant-dumps-bare)).

## A union's leaf variant dumps bare

`dump()` writes a union's leaf variant as its bare form, never with a cast, though another variant may take it back: `Color | str` holding `"FOO"` dumps `FOO`, which reads back as `Color.FOO` ([serialization](serialization.md#a-union-writes-its-struct-variant-with-its-class-key), [the object dump is forensic](../design-decisions/the-object-dump-writes-state.md#a-union-tags-its-struct-variant-and-writes-its-leaf-variant-bare)).
A configuration keeps the cast it was given, which `dump_file(merge(...))` writes as it stands ([above](#cast-pinning-in-files)).
