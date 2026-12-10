# A namedtuple is a fixed-length sequence

A namedtuple field takes every CLI spelling a same-arity `tuple` takes, and the whole `{...}` object its field names additionally make meaningful.
Read as a scalar, it would consume one token, so `--pair 13 42` would be a stray positional and `--pair '[13, 42]'` raw text, where the four adapters register the arity flag and the per-field flags.

It is one classification, not three special cases.
A namedtuple is a tuple subclass of known arity, so:

- `_types._is_seq_variant` counts it as sequence-shaped, which is what `_union_has_seq_variant` and `_union_has_scalar_variant` are built from — so `Point | None` consumes its arity exactly as `tuple[int, int] | None` does, and optionality stays a statement about being unset rather than about syntax ([optionality does not change what a whole value accepts](optionality-and-whole-values.md#optionality-does-not-change-what-a-whole-value-accepts));
- `_types._fixed_seq_types` answers "how many positional tokens, of which types?" for both spellings, so the parser's collection test and its consumption branch cannot learn about namedtuples separately and drift apart;
- `_parse_cli._accepts_object_value` holds the namedtuple arm the env channel's `accepts_obj` holds, in both its direct and its union half.

Rejected: teaching the whole-`{...}` arm alone.
It closes the gap between the environment and the CLI and leaves the larger one: vanilla would take a whole object for a namedtuple but refuse the positional form all four adapters accept.
A predicate that says "this field is sequence-shaped" cannot be right for `tuple[int, int]` and wrong for a two-field namedtuple.

Precedent: `typing.NamedTuple` is documented as a tuple subclass, and every reader here reads it as one: the env channel accepts both JSON shapes for it, the adapters register its arity, `construct` builds it from a list.

- The classification reaches `construct`'s union split too.
  `--v 3 4` on `str | Point` parses greedily like `str | tuple[int, int]`; partitioned by `_is_tuple`, `_construct_union_leaf` would leave the namedtuple among the scalar leaves.
  The split asks `_fixed_seq_types`, and so does the arity filter it feeds, so the one function that answers "fixed arity, of which types?" answers on the way in as well ([types](../types/leaf-coercion.md#leaf-coercion)).
- The identity reaches the negative index.
  `--pt.-1` counts from the end everywhere, as `--lang.-1` does on the plain tuple: `build()` maps an index-keyed dict through `_indexed_dict_to_positions` — the fixed tuple's own resolver, one decision-maker for "a negative key counts from the end" — an integer key (a YAML file's own parsing of a bare `-1:`) is accepted alongside its string spelling, and the registration carries the third spelling beside the name and the index, the deep fields' spellings included.
  Every index spelling is hidden from `--help` ([index spellings are hidden from help](index-spellings-are-hidden-from-help.md#index-spellings-are-hidden-from-help)).
  The canonical index spellings are `str(i)` and `str(i - n)`: `_types._position_spellings` generates them for the flag registration (`cli/_build`), and `_types._fixed_position` reads them, so all front-ends accept exactly the same spellings and no odd form like `-0`, `+0` or `007` slips through (BUG-97).
  The reader is the one answer to "which position does this key name?" for a namedtuple and a plain fixed tuple alike; `_types._position_type` and `_position_key` are its type and key halves.

## A position is one key, whatever spells it

A namedtuple's field name, its index and its negative index name one position, and so do a fixed tuple's two indices.
Construction reads every key of a fixed-length dict by `_fixed_position`, so a mix of spellings builds: `--pt.0 1 --pt.y 2` builds `Pt(1, 2)`.
Two spellings of one position are two writes on argv and in the environment, which the merge reconciles before construction, the later winning: `--pt.x 13 --pt.0 9` sets `x` to 9, as a repeated flag's later value wins ([which keys are one key](../pipeline/deep-merge.md#which-keys-are-one-key)).
Within one value, a file's `pt: {x: 1, 0: 2}` or a caller's dict, they are refused, `keys 'x' and '0' both name the field x` ([one value holds each key once](../pipeline/deep-merge.md#one-value-holds-each-key-once)).
Laid in the dict's order, the later winning, they would drop the other value with no error (BUG-312).

Rejected (Q-1): refusing a mixed dict as naming an unknown field, `'0'`, which would call unknown a spelling the same function takes alone, and refuse `--pt.x 9 --pt.1 8` where `--pt 1 2 --pt.x 9 --pt.1 8`, the same two patches over a positional base, builds.

- The identity reaches registration.
  A namedtuple's fields are the fields of a struct whose names are also positions, so the adapters register each of them, at each spelling, through the one per-field registration a struct's field goes through (`cli/_build._specs_for_field`).
  Registering every other field as a one-token scalar would have the framework refuse a `list[str]` field after its first token, where vanilla's loop, which resolves a namedtuple field as any other, takes the run.
- Taking a whole `{...}` or `[...]` token on a fixed-arity flag needs a framework that can vary a flag's token count at parse time: argparse and cyclopts do; click cannot and declines, for `tuple[int, int]` alike, the approved divergence argued in [CLI adapters](../cli-adapters/whole-value-flags.md#whole-value-flags).
