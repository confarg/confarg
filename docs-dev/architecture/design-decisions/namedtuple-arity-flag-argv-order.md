# A namedtuple's arity flag and its sub-flags merge in argv order

In `--pt 1 2 --pt.y 9` and `--pt.y 9 --pt 1 2`, the latest arguments overwrite the earlier ones, per path and in argv order, the same last-write-wins the other [sub-flag rules](whole-value-then-subkey.md#a-whole-value-followed-by-a-subkey-opens-rather-than-collides) read:

- a sub-flag writes at `pt.y`, so it refines what is at `pt`: the arity flag's positional list becomes the `__base__` and the sub-flag patches beside it — `{__base__: [1, 2], 'y': 9}`, which builds `Pt(x=1, y=9)`;
- the arity flag writes at `pt`, so a later occurrence replaces the field wholesale — `{'pt': [1, 2]}`, the sub-flag gone, as any later write at a path drops what the path held.

Vanilla gets both from its sequential scan alone: `_set_nested` turns a plain list a later write descends through into the `__base__`, for a namedtuple as for a variable-length collection or a plain `tuple[int, int]`.
The adapters' CLI channel is the same sequential scan over the same argv ([CLI adapters](../cli-adapters/model.md#argv-is-the-only-writer)), so the same argv produces byte-identical dicts on all five front-ends — interleavings included (`--pt.x 1 --pt 7 8 --pt.y 2` is `{__base__: [7, 8], 'y': 2}`; BUG-111).

## build() reconciles the positions with the patch

`_typedload._construct._patched_positions` is the one place a fixed-length sequence's positional base meets a patch, a namedtuple's and a fixed tuple's alike, whichever channel wrote them: it lays each patch key at the position it names, a name and an index alike (`_types._fixed_position`), each value refining what the base holds at its position through `_merge._merge_existing_value`.
Every key is read before any value is laid, so a key naming no field is refused before a value the merge refuses.
That is `Pt(*base)._replace(**patch)`, the stdlib's own spelling of the same operation.
A patch mixing names and indices builds, two spellings of one position resolving in the patch's order ([a position is one key](namedtuple-is-a-fixed-length-sequence.md#a-position-is-one-key-whatever-spells-it)).

The shape reaches `build()` from every channel because the merge does not apply a list patch by type: it reads the type only to tell a value from a patch ([merge/build contract](../pipeline/merge-build-contract.md#merge-build-contract)), so a file's `pt: [1, 2]` under `--pt.x 9` or `APP_PT__X=9` is a list patched by a key that is no index — a field for a namedtuple, an error for a list.
`_merge._patch_needs_the_type` defers it as `{__base__: [1, 2], 'x': 9}`, beside the out-of-range index it defers for the same reason (BUG-160).

The sub-flag's value is eagerly coerced, like every other leaf token.

Rejected:

- Re-keying the positional list by field name at parse time.
  The parser is the only writer that knows the field is a namedtuple, so a file's or the environment's list under a name patch would reach the merge as a list and fail there, and the same reconciliation would have to exist in `build()` anyway.
  Two decision-makers would then disagree on the index patch: `--pt 1 2 --pt.0 9` would re-key to the mixed `{'x': 1, 'y': 2, '0': 9}`, refused, where a file's `[1, 2]` under `--pt.0 9` builds `Pt(9, 2)`.
- An order-independent merge, sub-flags always riding.
  A flag the user typed last would vanish, and the scan would have to resurrect sub-flags an arity flag has overwritten.
- Storing the sub-flag's token raw.
  The merged dict would carry types no other channel produces, and an expression over the field would read the text: `--pt.y 9 --double '${pt.y * 2}'` would give `'99'`.

The optional spelling is no different.
`Point | None` is a union with a sequence variant to the vanilla scan, and its positional run descends through the same `_set_nested`, so `--pt 1 2 --pt.y 9` is `{__base__: ['1', '2'], 'y': 9}` there too, and builds `Pt(1, 9)` on all five front-ends.

## A base list carried with its patch replaces what lay below

A `__base__` dict in a higher layer says "this list, then these patches".
`_merge_existing_value` therefore lets it replace a dict base outright, as a class key does, instead of deep-merging into it: the base may be a name dict a file spelled (`pt: {x: 5}` under `APP_PT='[1, 2]'` plus `APP_PT__Y=9` is `Pt(1, 9)`, not `Pt(5, 9)`), or a patch an earlier merge deferred, whose stale index keys would otherwise survive: `{__base__: [1], '1': 5}` under `{__base__: [7, 9], '0': 8}` would build `(8, 5)` on a `tuple[int, int]`.

A dict field may hold a key `*` of its own (`--d.* 5`, `APP_D__*=[1, 2]`), and nothing in its value tells it from a base: a list is what both hold.
So the base is no string any channel types but a marker ([deep merge](../pipeline/deep-merge.md#no-channel-types-an-op)), and the key `*` merges as any other whatever it holds: told apart by the key, `--d.* 5` would drop every key the files give `d`, and told apart by the value, a list or a delete would (BUG-199).
