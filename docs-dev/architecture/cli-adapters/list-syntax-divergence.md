# List syntax divergence

List values are space-separated for vanilla/argparse (`--tags a b`), repeated flags for click and typer (`--tags a --tags b`), either for cyclopts.
This is an approved divergence imposed by click and inherited by typer's fork of it; tests keep it visible ([testing](../testing.md#list-syntax-split)).
The append/delete ordering on top is shared.
The first item of a space-separated run may carry the `=` spelling (`--tags=a b` is `['a', 'b']`) on vanilla and cyclopts; argparse's `=` binds the one token after it and its parser exits on the rest, an approved divergence of its own ([whole-value flags](whole-value-flags.md#fixed-arity-flags)).

What the approval covers is the spelling, which of the two forms a framework accepts, and not what a repeated flag means.
A repeated flag accumulates in all five front-ends: last-wins is unreachable for the clicklike front-ends, repetition being their only multi-token spelling, so taking just the final occurrence would leave a click user no way to write `['a', 'b']`; and last-wins elsewhere would make the repeated line the click and typer tutorials teach lose every value but the last when pasted into a vanilla app.
So `--f x --f y` is a second spelling of `--f x y` in all five front-ends, and mixing the two spellings adds up (`--f x y --f z` → `['x', 'y', 'z']` wherever both are accepted).

The rule holds for the multi-token field flags: a varlen collection, and a union with a sequence variant (`int | list[int]`, `str | tuple[str, str]`).
It stops at a fixed-arity flag on its plain spelling (`tuple[X, Y]`, namedtuple), which takes one value and is last-wins on repetition everywhere ([design decisions](../design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence)); under `Optional` the resolved type is a union with a sequence variant, so the flag belongs to the family above and accumulates, its arity deferred to `build()`.
Nor does it cover the `+` suffix, which is a merge operator rather than a spelling ([design decisions](../design-decisions/plus-is-a-merge-operator.md#the--suffix-is-a-merge-operator-not-a-list-spelling)), shared by all three channels.

The config flag is not a field flag and crosses the same seam: its space-separated multi-file run declines on the two clicklike front-ends, an approved divergence of its own recorded in [config file flags](../cli-parsing/config-file-flags.md#config-file-flags).

The accumulation is over tokens, not over shaped values:

- vanilla joins the occurrences and shapes the result once, in `_parse_cli._run_value`.
  A whole-value inline JSON array, or one `${...}`, is therefore a single-token spelling (`_lone_whole_value`): `--tags '["a","b"]'` decodes, while `--tags '["a","b"]' --tags '["c"]'` and `--tags '["a","b"]' z` are two ordinary items, on the adapters too, whose CLI channel is the same loop ([argv is the only writer](model.md#argv-is-the-only-writer)).
- The frameworks bind repeats their own way, argparse keeping only the last occurrence under its plain store, click and typer accumulating through `multiple=True`, cyclopts through `consume_multiple`, and confarg reads none of it ([argv is the only writer](model.md#argv-is-the-only-writer)).
  `default=argparse.SUPPRESS` keeps a flag nobody typed off the Namespace, and a first occurrence with no token yields `[]`.
