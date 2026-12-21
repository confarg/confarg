# A key delete keeps a union's variant

A key a delete removed after a layer set it is still a key to a union's struct match: the union builds the variant the value below the delete was built as, rather than reading what is left afresh.
With `d: dict[str, int] | Inner` and `Inner` building from nothing, a file's `d: {a: 1}` and `--d.a-` build `{}`, and a file's `d: {a: 1, v: 2}` and `--d.a-` build `{"v": 2}`: the match reads `a`, which no field of `Inner` holds.
With `s: A | B`, `A` holding `x` and `B` holding `x` and `y = 5`, a file's `s: {x: 1, y: 2}` and `--s.y-` build `B(x=1, y=5)`, the deleted field falling back to its class default as a struct field's delete does.
A file's `d: {v: 1}` and `--d.v-` build `Inner(v=0)`, the struct below.

The deleted keys count while a variant still holds them beside the keys left: a dict variant, or a struct whose fields cover both and whose required fields are among the keys left.
Where none does, the value below is no variant any more, and the keys written decide alone: with `db: Sqlite | Postgres`, `Sqlite` requiring `path` and `Postgres` requiring `host` and `port`, a file's `db: {host: h, port: 1}` and `--db.host- --db.port- --db.path x` build `Sqlite(path="x")`, and without `--db.path x` the union refuses `{}` as it would a written one.
Under `Sqlite | Postgres | dict[str, str]` the dict holds every key, so the same flags build `{"path": "x"}`.

The rule holds wherever a union of several variants holds a dict or a struct variant, so the same delete also stays gone from a dict default below, as at a lone dict ([a dict's deleted key stays gone](a-field-default-is-the-base-layer.md#a-dicts-deleted-key-stays-gone)): with `n: dict[str, int] | int` defaulting to `{"a": 1, "b": 2}`, a file's `n: {a: 5}` and `--n.a-` build `{"b": 2}`.

A delete that met no key counts nothing: `--d.zz-` over a file's `d: {v: 1}` builds `Inner(v=1)`, and a written `{}` a delete misses in keeps the reading `{}` has alone ([union construction](../types/construction.md#union-construction)).
A delete of the class key, where the union reads it as its tag, removes the tag and counts nothing: the tag is no data, so `--d.class-` over a file's `{class: pkg.Inner, v: 1}` leaves `{v: 1}` to the match, which builds `Inner(v=1)`.
A typed `call:` is spent the same way.
At a struct field the class key still names what it builds: `--sub.class-` over a file's `sub: {class: pkg.SubX, p: 3}` replaces what lies below, and the field's own default is built.
Where the deleted keys leave the match ambiguous, the refusal lists them apart, `Provided fields: ['x']; deleted: ['y']`.

## How each stage carries it

The merge keeps a met delete at such a union, as at a dict, where it would spend it at a struct (`TypedAt.keeps_key_delete`, asked per key, so a tag's delete is spent).
One that removed a key is kept met (`_merge._MET_DELETE`); one that met nothing in a dict a lower layer set is kept set (`_merge._SET_DELETE`), which keeps the dict set, as a met one does, but which the match does not count.
The default layer counts the met deletes in the struct match it lays defaults by, takes them out so that resolution never reads a sentinel, and records where they stood; `drop_untouched` puts them back for construction, and into `resolve()`'s output, where `from_dict()` reads them as `build()` does.
Where a `default_factory` made the default at a deleted key, construction is given that default instead, so the factory is not called again: the key it stands at counts as the delete would.
Construction's union sets them apart (`_typedload._construct.deletes_apart`), dropping them where no variant holds them: its struct match counts them, and its fallback that tries each struct skips one no field of which a deleted key names.

Precedents: pydantic, msgspec and JSON Schema's `oneOf` choose a variant from the value alone, having no layers; Helm and RFC 7396 delete a member from a value no schema types.
None reads a patched value's variant, so the rule follows confarg's own: a delete removes a key from the value below ([a dict's deleted key stays gone](a-field-default-is-the-base-layer.md#a-dicts-deleted-key-stays-gone)), and the value below decided the variant.

Rejected:

- Reading the remainder afresh, so that `{}` builds the struct: a dict a delete emptied would change type, with no spelling selecting the dict variant to undo it.
- Pinning the variant the value below was built as, by a marker the merge writes: `merge()` could not write it into a file, and it would not stop a dict default's deleted key coming back.
- Counting a delete that met nothing: `--d.zz-`, deleting nothing, would turn `{v: 1}` from `Inner(v=1)` into a dict.
- Counting the deleted keys whatever the keys written say: deleting a variant's keys to write another's would be refused, `Postgres: unknown field(s) ['path']`, with no spelling left but the class key.
- Counting them only where the keys left match no variant or several: `{}` matches `Inner` alone, so `{a: 1}` less `a` would build `Inner()` again.
- Limiting the rule to a delete that empties the dict: `{a: 1, v: 2}` less `a` would still build `Inner(v=2)`, a second rule beside the first (maintainer's choice).

## What it costs

A dict a delete left under such a union reads back from a dump by its remaining keys alone ([limitations](../limitations.md#collections)).
