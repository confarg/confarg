# A whole value followed by a subkey opens rather than collides

In `--<field> <scalar> --<field>.<sub> <v>`, the merge core cannot subscript the string, and what the pair means is not one question but three, because the parse is type-guided and the scalar means something different at each field:

| The scalar at that field | Example | On its own |
|---|---|---|
| provably meaningless | `dict[str, str] \| None`, a dataclass | a build error |
| a legitimate value | `dict[str, str] \| str` | builds |
| a documented shorthand | `Callable[…]` | `"pkg.func"` ≡ `{bind: "pkg.func"}` |

The scalar opens into whatever it means to its field, then the subkey refines it; where it means nothing, the subkey replaces it.
Only `Callable` has such a meaning, so only it is promoted, and `promote_bare_spec` writes that equivalence down once.

Rejected:

- One blanket rule, "the subkey replaces the scalar".
  The smallest change, a single branch in the type-blind `_set_nested`, matching `_deep_merge`; but it discards a value the user typed, and the callable case then fails with "must specify one of 'bind', 'class', 'call' or 'classfn'", an error saying the user named no target when they named one two tokens earlier.
- One blanket rule, "raise a `ConfargError`".
  Never silent, but argv would refuse a pair the file-then-CLI path accepts; making that path raise too pushes a type-shaped judgement into `_deep_merge`, the layer whose contract is that it makes none ([pipeline](../pipeline/merge-build-contract.md#merge-build-contract)).
- Splitting by whether the scalar is meaningful: replace for a dict field, raise for `dict | str` and for `Callable`.
  The most conservative reading: nothing meaningful is ever dropped and no spelling is invented.
  But it gives one syntax two outcomes decided by the field's type, which is hard to document and harder to predict, and it refuses the callable pair rather than doing the obvious thing with it.

Cost: at a union like `dict[str, str] | str`, where a scalar is legitimate but is not a shorthand for anything, the subkey discards it silently.
That is the same last-write-wins as everywhere else, and the reverse argv order discards the subkeys just as quietly ([pipeline](../pipeline/deep-merge.md#scalar-intermediates)).

On the adapters, the argv scan that discovers bind parameters reads a callable named by an opener flag, a `{…}` blob, a config file or a bare string, through the same type-guided walk ([CLI adapters](../cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags)).
