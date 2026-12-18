# A field default is the base layer

A field default is the layer below every source.
`build()`, `resolve()` and `from_dict()` lay the target's defaults under the data they are given (`_default_layer.lay_defaults`), through the merge's own combiner (`_merge._merge_existing_value`), before expressions resolve.
So a default behaves as a lower configuration file holding the same value would:

- an expression reads a default nobody set: with `n: int = 42`, a file's `m: '${n}'` builds `m == 42`;
- a patch the merge left pending applies over the default: `--v+ 3` on `v: tuple[int, ...] = (0, 1)` builds `(0, 1, 3)`, `--v.0-` builds `(1,)`, and `--pt.y 5` on a namedtuple defaulting to `Pt(1, 2)` builds `Pt(1, 5)`;
- a pending op where no default is laid applies over nothing, which is what construction would build, so an expression reads the list (`${len(xs)}` under `--xs+ a b`), not the op dict ([a pending list op is applied before resolution](a-pending-list-op-is-applied-before-resolution.md#a-pending-list-op-is-applied-before-resolution));
- a patch that does not fit the default is refused as it would be over the file: a file's `t: {__append__: [1]}` on `t: tuple[int, int] = (0, 0)` overruns it, "expected 2 elements, got 3", and a stray `t: {foo: 1}` is refused as with no default.

`merge()` is untouched: it is "save as written" ([api seams](../pipeline/api-seams.md#round-trips)), so `dump_file(merge(...))` never freezes a class default into a saved configuration, and a later change to the class still reaches it.

The default layer is the one place a default meets a patch, for every type.

## Tier 1: defaults read without running code

Only a value the class declares is laid: a dataclass field's `default` and a plain class's `__init__` parameter default (`_types._struct_declared_defaults`), and a namedtuple's own defaults, when the value is a leaf (`None`, `bool`, `int`, `float`, `str`, an enum member, a registered leaf type) or a tuple of them at a sequence-typed field, laid as the positional list a file writes.
Reading these calls nothing: the defaults stay the class's business, confarg reads them and never makes them.

- A `default_factory` is not called and its value not laid, so a list, dict or set default is no base: `list[int]` defaulting to `[0]` with `--xs+ 1` builds `[1]`.
  Making it one would change what an append means on every collection field, and run user code at build time.
- A struct instance default (`sub: Sub = field(default_factory=Sub)`, a frozen instance) is not laid either: laying it means building the instance and serializing it back into merged-dict form.
- A struct field with no default whose class defaults every field is laid as its class's defaults, since construction builds it from `{}` anyway; one with a required field is not, so no `MissingFieldError` moves from `db` to `db.host`.
- A fixed-length node a source spells by key gets, at each position it leaves unset, what construction fills it with (`_typedload._construct.unset_position`): a namedtuple field's class default, a fixed tuple's `None` where its type takes it.
  So `${pt.x}` reads 1 under `--pt.y 5` whatever the field default, as `pt.x` builds to, and a position a delete unset reads its class default ([a fixed-length delete unsets a position](a-fixed-length-delete-unsets-a-position.md#how-each-stage-carries-it)).
- Below a node, the defaults laid are those of the class construction will build there: the class a `class:` tag names (`_naming._tag_bindings`, bound as construction binds it), the one non-`None` variant of an optional, the variant a tag selects in a union, and, with no tag, the struct variant construction's struct match picks (`_typedload._construct.struct_variant_matched_before_resolution`).
  Where that is not certain — a tag that is an expression, a struct with subclasses and no tag, a struct match picking no variant or several, or one finding its variant only by trying to build each — nothing is laid below.
- The struct match is asked as construction asks it: in its order (a node of list ops, the class key, a callable spec, then the struct match), over the node with its unmet deletes dropped, as construction reads it.
  So under `db: Sqlite | Postgres`, `--db.host db1` lays `port: 5432` and `${db.port}` reads it, as the built `Postgres` holds it, and `--db.path- --db.host db1` does too.
  It runs before resolution, so it follows the [deferral rule](../expressions/deferral-rule.md#deferral-rule): where the keys leave several variants and a value the match would read by its type holds an expression, nothing is laid.
  Under `v: IntX | StrX`, two structs whose `x` is an `int` and a `str`, `--v.x ${k}` reads as text before resolution, picking `StrX`, where construction builds `IntX` from the resolved `5`; where the keys alone decide, as `--db.host ${h}` does, the expression is never read and the variant is laid.
  Rejected: the keys alone deciding (`_builds_by_fields`), which no value misleads, but which leaves `--v.x 7` with no default laid where the built value holds `IntX`'s, a second, narrower copy of the match (maintainer's choice).
- A node that replaces what lies below is never combined with a default: one carrying its own `__base__`, a cast pin, or one construction reads as naming what it builds, a class key or a typed `call:` (`_typedload._construct.reads_as_new_value`).

## A reference below an undecided union reports its refusal

A union's dict whose struct match picks no variant, or several, gets no default laid, and construction refuses it unless its fallback builds a struct by trying each.
Resolution runs first, so a reference below it, `${db.port}` beside `db: {}` under `Sqlite | Postgres`, would miss with a `MissingReferenceError` hiding the refusal that names the cause and the class key.
The layer records each such node (`Undecided`), and a miss reaching below one raises what construction's dry pass refuses there (`_default_layer.refusal_below`), the miss as its `__cause__`: the `AmbiguousUnionError` for `db: {}`, the `TypeCoercionError` listing each variant's unknown fields for `db: {host: db1, path: x}` (BUG-357, maintainer's choice).

- Construction words the refusal, so it reads as it does with no reference; the dry pass calls no constructor ([no constructor runs before every error is found](no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found)).
- A node construction builds after all, `{owner: ops}` under `Job | dict[str, str]`, refuses nothing, and the miss stays.
- A miss elsewhere stays a miss: the reference must reach below the node (`MissingReferenceError.parts`).
  Its path is named as the data names it where resolution missed, by the walk the dependency graph names a reference with (`_scan_path`), so `${items[-1].port}` beside a one-item list reaches the union at `items.0` as `${items[0].port}` does, a list an expression set included.
- A node holding an expression anywhere is not recorded, by the [deferral rule](../expressions/deferral-rule.md#deferral-rule): construction would read its text, and the deferred case of the struct match keeps its miss ([limitations](../limitations.md#field-defaults)).
- A node an expression stood in is recorded once resolution settles it (`settle_pending`), into the same record: `db: '${src}'` patched by `--db.path-` settles into `{}` and is refused as `db: {}` is (BUG-367).
  A settle replaces what the record holds below the node it settles, because an outer node settles after the inner ones and can decide them: `sub.db` settled into `{}`, then `sub` settled over `{db: {host: h}}`, is `Postgres`, which nothing refuses.

Rejected:

- A note on the miss naming the union and the class key: a second wording of construction's refusal, which drifts.
- Refusing the union in the layer, reference or not: `resolve()` would refuse `db: {}` where it returns the dict, and the refusal would hide every other error the dry pass groups with it.
- Ambiguity alone, by `_ambiguous_union_msg`: a node no variant covers would keep the miss.

Precedent: Python's `raise … from …`, which reports the root cause with the error it caused.

## A delete meets the defaults last

The defaults are the last layer a key delete can meet.
One no layer met, the defaults included, deletes nothing: `lay_defaults` drops it, and with it every dict it alone filled, before laying a default where it stood (`_default_layer._kept`).
So the data reads as if no source had spelled it: `--data.x-` with no base builds the field's own default, `--sub.p-` builds `Sub`'s `p`, `--opt.p-` on `opt: Sub | None = None` leaves `opt` at `None`, `--a.k-` on an `Any` leaves `a` as it was, and `${data.x}` misses as with no flag.
A dict a source wrote empty stays.
Kept, it would reach construction as the merge's sentinel, which a typed field refuses as `Cannot coerce _DeleteSentinel _DELETE_`, an `Any` builds into its value, and an expression reads (BUG-98).

- Only a key delete.
  An index delete with no base list is refused, "requires a base list" ([limitations](../limitations.md#collections)): an index names a position, and nothing below gives it one.
  A bare delete at a list's index key is construction's to refuse ([a file spells an op in its value](a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning)).
  One at a fixed-length position unsets it, the default's included, and the layer lays there what construction fills the position with ([a fixed-length delete unsets a position](a-fixed-length-delete-unsets-a-position.md#the-delete-removes-the-position-from-the-default-too)).
- Below a node no type settles, an `Any`, a callable's spec, a union neither a single variant nor a tag decides, every unmet key delete is dropped the same way, untyped: there, a file's baseless `"0": {__unset__: true}` under a list one variant holds builds, unrefused.
- `merge()` keeps it.
  It is "save as written", so a dumped merge writes the delete as `{__unset__: true}` and deletes what a lower file holds when it is layered over one.
  `resolve()` and `from_dict()` lay the defaults, so they drop it.
- A default that is not laid is not met.
  A `default_factory` or an instance default is no base, so `--d.x-` over `d = field(default_factory=lambda: {"x": 1})` keeps `x`.

Rejected: refusing a baseless key delete, as Hydra's `~key` and RFC 6902's `remove` refuse a missing member.
A key delete over a base that lacks the key is a no-op, so the error would turn on whether some layer has written the dict at all (`d: {}` in a file silencing it).
Followed: RFC 7396 (JSON Merge Patch) and Helm, where `null` for an absent member deletes nothing.

## Untouched defaults are taken out again

Every tier-1 default is laid so an expression can read it, and each one no source touched is recorded and taken out once expressions are resolved (`drop_untouched`), before construction.
Construction then applies it from the class (`_construct_struct`'s `defs`).
Building it through `construct()` instead would refuse defaults that work — `x: int = None` — would change others — `x: float = 1` would build `1.0` where the class wrote `1` ([a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits)) — and would replace the class's own object with a copy.
`resolve()` therefore returns the patched defaults (`{"v": [0, 1, 3]}`) and leaves out the untouched ones, so `from_dict(T, resolve(T, raw))` builds what `build(T, raw)` builds.

## A default string stays text

A default is the class's value, never an expression: `s: str = "${HOME}"` builds `"${HOME}"`, and `${s}` reads that text.
The layer lays a string escaped (`_dictexpr._expressions.escape_expressions`, which inserts one `$` before every `${...}` and every `$${...}` escape), and resolution gives the string back byte for byte.
`from_dict()`, which resolves nothing, lays nothing it would have to escape: it only combines the pending patches with their defaults.

## Rejected

- A layer in `merge()`, below the files.
  Every seam would see the defaults with no API change, as OmegaConf's `structured()` puts them in the tree that Hydra composes on and jsonargparse starts parsing from.
  It is refused for what it does to `merge()`: its output would gain every defaulted field, a saved merge would freeze the class's defaults, and the merge, type-unaware by contract ([merge build contract](../pipeline/merge-build-contract.md#merge-build-contract)), would have to walk the target to read them.
  The cost of the chosen site is that `resolve()` takes the target.
- Defaults as the class's business alone, no type patched over its default.
  Consistent, but it leaves an expression unable to read a default.
- Laying the defaults through `_deep_merge` at the root.
  It normalizes reserved keys on both sides, so a hand-built dict's plain `"__append__"` would become an op, and a tagged override discards what lies below, the tagged class's defaults included.
  `_merge_existing_value` is the combiner for one field, and it normalizes nothing.
- Materializing untouched defaults in `resolve()`'s output, to show the effective configuration: `from_dict(resolve())` would then build them through `construct()`, which refuses some that work (above).
- Evaluating a default's `${...}`, as a Hydra structured config does: a default the class declares is its value, and a configuration that wants a derived value writes the expression itself.

## Precedents

OmegaConf `structured()` materializes a dataclass's defaults as nodes, calling each `default_factory` and reading back what a nested instance's `__post_init__` computed, and refuses a field typed by a plain class; interpolation reads those nodes.
Hydra composes on that tree, and jsonargparse starts from the parser's defaults, its `omegaconf+` mode resolving over the merged result. pydantic-settings ranks defaults lowest and has no patch operations or references. confarg follows them on what a reference and a patch see, and departs on where: the defaults enter at `build()`, and only what is read without running code.
