# A field default is the base layer

A field default is the layer below every source.
`build()`, `resolve()` and `from_dict()` lay the target's defaults under the data they are given (`_default_layer.lay_defaults`), through the merge's own combiner (`_merge._merge_existing_value`), before expressions resolve.
So a default behaves as a lower configuration file holding the same value would:

- an expression reads a default nobody set: with `n: int = 42`, a file's `m: '${n}'` builds `m == 42`;
- a patch the merge left pending applies over the default: `--v+ 3` on `v: tuple[int, ...] = (0, 1)` builds `(0, 1, 3)`, `--v.0-` builds `(1,)`, and `--pt.y 5` on a namedtuple defaulting to `Pt(1, 2)` builds `Pt(1, 5)`;
- a dict refines a dict default: `d: dict[str, int] = field(default_factory=lambda: {"x": 1})` with `--d.y 2`, or a file's `d: {y: 2}`, builds `{"x": 1, "y": 2}`;
- a pending op where no default is laid applies over nothing, which is what construction would build, so an expression reads the list (`${len(xs)}` under `--xs+ a b`), not the op dict ([a pending list op is applied before resolution](a-pending-list-op-is-applied-before-resolution.md#a-pending-list-op-is-applied-before-resolution));
- a patch that does not fit the default is refused as it would be over the file: a file's `t: {__append__: [1]}` on `t: tuple[int, int] = (0, 0)` overruns it, "expected 2 elements, got 3", and a stray `t: {foo: 1}` is refused as with no default.

`merge()` is untouched: it is "save as written" ([api seams](../pipeline/api-seams.md#round-trips)), so `dump_file(merge(...))` never freezes a class default into a saved configuration, and a later change to the class still reaches it.

The default layer is the one place a default meets a patch, for every type.

## Which defaults are laid

A dataclass field's `default` or `default_factory`, a plain class's `__init__` parameter default (`_types._struct_default_makers`) and a namedtuple's own defaults are laid when the value is a leaf (`None`, `bool`, `int`, `float`, `str`, an enum member, a registered leaf type), a struct instance, or a list, a dict, a set or a tuple of them at any depth, a tuple only at a sequence-typed field, each laid as a file writes it (a sequence as the positional list, a dict's key as the dump writes it, an instance as its members: [below](#an-instance-default-is-laid-as-its-members)).
A dict key is written by `_serialize._serialize_leaf` where its key type reads that form back as the key (`_default_layer._laid_key`): `{Color.RED: 1}` is laid as `{"red": 1}`, so `--d.RED 2` meets it, `resolve()` returns `{"d": {"red": 2}}`, and `v=${d}` writes `v={'red': 1}`; a class key is its dotted path.
A key whose form does not read back as it is laid as the object it is, so patching one entry leaves the others the keys the default holds: a `Color.RED` under `dict[Any, V]`, whose text `Any` reads as a `str`, an enum member whose value is a list or spells another member, a class with no importable path, a registered leaf whose serializer raises.
A dict two of whose keys would be laid alike lays every key as its object.
A value that holds itself, or that nests deeper than [a configuration may](a-configuration-nests-at-most-64-levels.md#a-configuration-nests-at-most-64-levels), is not laid: no file could hold it, and construction takes the object as it is.
So `xs: list[int] = field(default_factory=lambda: [0])` with `--xs+ 1` builds `[0, 1]`, as it does over a file's `xs: [0]`, and a plain class's mutable `xs=[0]` alike.

- A struct field with no default whose class defaults every field is laid as its class's defaults, since construction builds it from `{}` anyway; one with a required field is not, so no `MissingFieldError` moves from `db` to `db.host`.
- A fixed-length node a source spells by key gets, at each position it leaves unset, what construction fills it with (`_typedload._construct.unset_position`): a namedtuple field's class default, a fixed tuple's `None` where its type takes it.
  So `${pt.x}` reads 1 under `--pt.y 5` whatever the field default, as `pt.x` builds to, and a position a delete unset reads its class default ([a fixed-length delete unsets a position](a-fixed-length-delete-unsets-a-position.md#how-each-stage-carries-it)).
- Below a node, the defaults laid are those of the class construction will build there: the class a `class:` tag names (`_naming._tag_bindings`, bound as construction binds it), the one non-`None` variant of an optional, the variant a tag selects in a union, and, with no tag, the struct variant construction's struct match picks (`_typedload._construct.struct_variant_matched_before_resolution`).
  Where that is not certain — a tag that is an expression, a struct with subclasses and no tag, a struct match picking no variant or several, or one finding its variant only by trying to build each — nothing is laid below.
- The struct match is asked as construction asks it: in its order (a node of list ops, the class key, a callable spec, then the struct match), over the node with its unmet deletes dropped and its met ones counted as keys, as construction reads it ([a key delete keeps a union's variant](a-key-delete-keeps-a-unions-variant.md#how-each-stage-carries-it)).
  So under `db: Sqlite | Postgres`, `--db.host db1` lays `port: 5432` and `${db.port}` reads it, as the built `Postgres` holds it, and `--db.path- --db.host db1` does too.
  It runs before resolution, so it follows the [deferral rule](../expressions/deferral-rule.md#deferral-rule): where the keys leave several variants and a value the match would read by its type holds an expression, nothing is laid.
  Under `v: IntX | StrX`, two structs whose `x` is an `int` and a `str`, `--v.x ${k}` reads as text before resolution, picking `StrX`, where construction builds `IntX` from the resolved `5`; where the keys alone decide, as `--db.host ${h}` does, the expression is never read and the variant is laid.
  Rejected: the keys alone deciding (`_builds_by_fields`), which no value misleads, but which leaves `--v.x 7` with no default laid where the built value holds `IntX`'s, a second, narrower copy of the match (maintainer's choice).
- A node that replaces what lies below is never combined with a default: one carrying its own `__base__`, a cast pin, or one construction reads as naming what it builds, a class key or a typed `call:` (`_typedload._construct.reads_as_new_value`).

## An instance default is laid as its members

A struct instance a field defaults to, declared (a frozen dataclass's instance, a plain class's `sub=Sub()`) or made by a `default_factory`, is laid as the members construction reads, its constructor's parameters, each read off the instance as the dump reads a plain class's (`_serialize._held_attribute`), at any depth: in a list, a dict, a tuple, a namedtuple or another instance (`_default_layer._instance_form`).
With `sub: Sub = field(default_factory=lambda: Sub(a=10, p=5))`, `--sub.p 7`, `SUB__P=7`, a file's `sub: {p: 7}` and `from_dict(T, {"sub": {"p": 7}})` build `Sub(a=10, p=7)`, and `${sub.a}` reads 10, as over a lower file holding `sub: {a: 10, p: 5}`.
Untouched, it is taken out again, and construction takes the object itself ([a made default is made once](#a-made-default-is-made-once)).

- The class key is laid where the dump writes it (`_serialize.struct_written_as`): for an instance of a subclass, of a struct that demands its key, at a union of several structs and under `Any`, named by a path that imports back.
  So `--base.p 7` over `base: Base = field(default_factory=lambda: Derived(extra=3))` builds `Derived(p=7, extra=3)`.
- The members are the constructor's parameters, not the stored fields the object dump writes ([the object dump is forensic](the-object-dump-writes-state.md#the-object-dump-is-forensic)): an `init=False` field is not laid, since no source sets it, and a refined instance runs `__init__` and `__post_init__` again over its members.
- An instance is laid whole or not at all, as a list holding a value no file writes is: one that does not hold a member (an `InitVar`, a plain-class parameter kept under another name), whose reading raises, that holds such a value or itself, or whose class key does not import back is not laid ([limitations](../limitations.md#field-defaults)).

Rejected:

- Laying the stored fields the dump writes: an `init=False` field would make `--w.a 3` refused as an unknown field.
- Laying the members alone, no class key: a subclass default would build its base class, and under `A | B`, `B` holding `A`'s `x` and a `y`, the default `A(x=1)` with `--v.y 2` would build `B(x=1, y=2)`, the default's value moving into another class (maintainer's choice).
- Laying it only under an option, replacing it otherwise, as pydantic-settings' `nested_model_default_partial_update`: a second rule, under which a dict default is refined and an instance one is not (maintainer's choice).
- Not laying an instance whose class defines `__post_init__` or its own `__init__`, so that a transform of its arguments applies once: every dataclass that only validates there would lose its refinement, and `${dbl.n}` would miss (maintainer's choice; OmegaConf and jsonargparse also build `Doubler(n=12, m=1)`).

Precedent (run against the same classes): jsonargparse and OmegaConf's `structured()` build `Sub(a=10, p=7)` for `sub.p=7`, and OmegaConf's `${sub.a}` reads 10; pydantic-settings builds `a=1 p=7` unless `nested_model_default_partial_update=True`.

## A union's instance default is the base of the variant it is

Where the instance default is laid with its class key at a union (several structs, or a struct beside a dict or a leaf), a source with no class key picks its variant by construction's struct match, and the default is laid under it only where that variant is the default's (`_default_layer._variant_left_for`).
The rule holds at every union node the laid default holds, below another instance or in a dict, a list or a tuple, wherever the source patches it (`_default_layer._left_by`): a member or a dict entry whose variant the source leaves not is the source's alone, the rest of the default staying below; a sequence, laid whole, is not laid at all.
The match is first asked over the keys the source writes, its deletes aside and a field a variant needs counted as given (`needs_given`), since the default below may hold it: a source picking another variant replaces the default, as a class key naming that variant would, and so does one the match defers on, by the [deferral rule](../expressions/deferral-rule.md#deferral-rule); a source writing no key picks nothing.
It is then asked over the default's members with the source over them, its deletes counted as `_union` counts them: the default is laid where its class is among the variants left, the one picked or several the match cannot tell apart, and not where no variant takes the keys, which construction refuses as written.
With `db: Sqlite | Postgres = field(default_factory=lambda: Sqlite(timeout=30))` and `pg: Sqlite | Postgres = field(default_factory=lambda: Postgres("prod"))`, `Postgres.host` required:

| Source | Builds |
|---|---|
| `--db.path x.db` | `Sqlite("x.db", 30)` |
| `--db.host h` | `Postgres("h")`: the keys pick another variant |
| a file's `db: {}` | `Sqlite(timeout=30)`: a source writing no key picks no variant, and the default's class decides, as a lower file naming it would |
| a file's `pg: {}` | `Postgres("prod")`, though `{}` alone builds only `Sqlite` |
| `--pg.port 1` | `Postgres("prod", 1)`: the default's `host` counts |
| a file's `pg: {path: x}`, then `--pg.path-` | `Postgres("prod")`: the source writes no key left, and the default's class decides |
| `--db.host h --db.path x` | refused as written: no variant takes both keys |
| `--job.a b` over `job: Job \| dict[str, str] = field(default_factory=lambda: Job("x"))` | `{"a": "b"}`: no struct takes `a`, and the dict variant builds it |
| `--holder.db.host h` over `holder: Holder = field(default_factory=lambda: Holder(Sqlite(timeout=30)))`, `Holder.db: Sqlite \| Postgres` | `Holder(Postgres("h"))`, as at a field of its own |

Rejected (maintainer's choice):

- Laying it with its class key under every source, the class pinned: `--db.host h` would be refused as unknown for `Sqlite`, and no source could switch the variant by its keys.
- Never laying it at a union of several structs: `--db.path x.db` would build `Sqlite("x.db", 5)`, the instance's `timeout` lost.
- Asking the match over the source alone, as construction reads it: `--pg.port 1` would be refused for the `host` the default holds, and `pg: {}` would build `Sqlite`.

## A reference below an undecided union reports its refusal

A union's dict whose struct match picks no variant, or several, and which no instance default decides, gets no default laid, and construction refuses it unless its fallback builds a struct by trying each.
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

## A set default has no position

A set is laid as the list of its items, so an append adds to it: `--tags+ d` over `tags = field(default_factory=lambda: {"a", "b"})` builds `{"a", "b", "d"}`.
A set holds its items in no order, and that of strings changes with each run's hash seed, so a patch naming a position of it, `--tags.0-` or `--tags.0 z`, is refused, at any depth of the default (`_default_layer._refuse_a_position_in_a_set`).
So is a reference to one, `${tags[0]}`, after an append or through a field `${tags}` was copied to as well (`_expressions._read_through`): the layer marks the items (`_listops.SetItems`), and the mark is taken off once resolution is done, so construction and `resolve()` meet plain lists.
A reference to the whole set is read, and an item appended to it reads its own members by a relative reference.
A list a source writes has the order it was written in, so its positions stay patchable and readable at a set field, and so do the index keys over an empty set, which spell the list.

Rejected (maintainer's choice): laying the items sorted, which makes the result repeatable but leaves `--tags.0-` naming a position the user cannot see, over items that may not compare.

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
- A delete below a position of a sequence default meets the item there: `--items.0.x-` over `items = field(default_factory=lambda: [P(1, 2)])` builds `[P(0, 2)]`, and `--items.5.x-` is refused as an index the list lacks, both as over a file's list (`_default_layer._a_delete_meets`).
- `merge()` keeps it.
  It is "save as written", so a dumped merge writes the delete as `{__unset__: true}` and deletes what a lower file holds when it is layered over one.
  `resolve()` and `from_dict()` lay the defaults, so they drop it.
- An instance default is met: `--sub.p-` over `sub = field(default_factory=lambda: Sub(a=10, p=5))` builds `Sub(a=10, p=2)`, the class's own `p`.

## A dict's deleted key stays gone

A key delete at a node the type may read as a dict, a dict or a union holding a dict variant, as a struct, or as a fixed-length sequence, reaches the default even when a source met it first: the merge keeps it where it stands rather than spending it (`MergeAt.keeps_key_delete`, asked by `_merge._spent_if_met` and `_deep_merge`).
With `d: dict[str, int] = field(default_factory=lambda: {"x": 1, "z": 3})`, `--d.x-` builds `{"z": 3}` over nothing and over a file's `d: {x: 2}` alike, and `--d.x- --d.x 9` builds `{"x": 9, "z": 3}`.
A dict key has no default of its own, only the whole dict has one, so falling back to it would return the value the delete removed.
A struct field's delete reaches an instance default the same way, and the field falls back to its class's default: over `sub = field(default_factory=lambda: Sub(a=10, p=5))`, `--sub.p-` builds `Sub(a=10, p=2)` over nothing and over a file's `sub: {p: 3}` alike, as `--pt.x-` builds `Pt(1, 6)` over `Pt(5, 6)`; the delete of its class key is spent.
A delete kept at a dict that met a key a source set is kept met (`_merge._MET_DELETE`): the dict it stands in was set, so it is no dict its unmet deletes alone filled (`_default_layer._kept`), and with `d: dict[str, int]` and no default, a file's `d: {a: 1}` and `--d.a-` build `{}`.
One that met no key in a dict a lower layer set is kept set (`_merge._SET_DELETE`), for the same reason: a file's `d: {}` and `--d.a-` build `{}`.
`merge()` writes the kept delete, `x: {__unset__: true}`, met or not: read back alone, a dict holding nothing else reads as unset.

Rejected: spending the delete on the source it met, the default's key coming back, `{"x": 1, "z": 3}` over the file and `{"z": 3}` over nothing (maintainer's choice), as for a fixed-length position ([a fixed-length delete unsets a position](a-fixed-length-delete-unsets-a-position.md#the-delete-removes-the-position-from-the-default-too)).
Followed: RFC 7396 and Helm, where a deleted member is gone from the result; OmegaConf's `~d.x` removes the key from a tree that holds the structured defaults already.
Rejected for a struct (maintainer's choice): spending the delete on the source it met, so that over the file the instance's `p` comes back, `Sub(a=10, p=5)`; and never letting it reach the instance, its values read as per-field defaults, `p` back to 5 with or without the file, where a namedtuple instance's position falls back to its class's.
Hydra and OmegaConf refuse to delete a structured config's field, so they give no precedent here.

A node only `Any` types is not read as a dict, so its delete is spent: over an `Any` field defaulting to a dict, a key a file held and a delete removed comes back from the default.

Rejected: refusing a baseless key delete, as Hydra's `~key` and RFC 6902's `remove` refuse a missing member.
A key delete over a base that lacks the key is a no-op, so the error would turn on whether some layer has written the dict at all (`d: {}` in a file silencing it).
Followed: RFC 7396 (JSON Merge Patch) and Helm, where `null` for an absent member deletes nothing.

## Untouched defaults are taken out again

Every laid default is laid so an expression can read it, and each one no source touched is recorded and taken out once expressions are resolved (`drop_untouched`), before construction.
Construction then applies it from the class (`_construct_struct`'s `defs`).
Building it through `construct()` instead would refuse defaults that work — `x: int = None` — would change others — `x: float = 1` would build `1.0` where the class wrote `1` ([a float reads an int as its digits](a-float-reads-an-int-as-its-digits.md#a-float-reads-an-int-as-its-digits)) — and would replace the class's own object with a copy.
`resolve()` therefore returns the patched defaults (`{"v": [0, 1, 3]}`) and leaves out the untouched ones, so `from_dict(T, resolve(T, raw))` builds what `build(T, raw)` builds.

`resolve()` keeps each delete that removed a key or a position of a laid default (`LaidDefaults.met_deletes`), so `--d.x-` resolves to `{"d": {"z": 3, "x": DELETE}}`, which `dump_file` writes as `x: {__unset__: true}`: the dict reads back, through `from_dict()` or as a file, without the default's `x`, and `--pt.x-` over `pt: Pt = Pt(5, 6)` reads back as `Pt(1, 6)`, not `Pt(5, 6)`.
Rejected: `from_dict()` replacing a dict default rather than refining it, which keeps the sentinel out of `resolve()` but leaves a resolved dict saved as a file bringing the deleted key back.

## A made default is made once

The layer calls a `default_factory` once per run, the first time a field needs its default, and construction takes the object it made where no source touched the field (`_typedload._construct.MadeDefault`), so `${run_id}` over `run_id: str = field(default_factory=lambda: uuid4().hex)` reads the value the field holds.
Construction calls a factory only for a member it fills, and in the real pass alone: the dry pass holds its value as a stand-in, as it holds an object it does not build ([no constructor runs before every error is found](no-constructor-runs-before-every-error-is-found.md#no-constructor-runs-before-every-error-is-found)).
Every factory a field's default needs is called before the dry pass, since a reference or a patch reads its value; where its value is not laid, construction takes what it made all the same.
So `field(default_factory=Db)` builds one `Db` before every error is found, and a configuration refused for another field has run it, side effects included.
A made default stands in the data construction reads, at a key no source wrote, so a union's struct match does not read that key (`_typedload._construct._field_keys`): the layer picked the variant without it.
With `u: A | B`, `x` an `int` in one and a `str` in the other and both making their `n`, `--u.x 1` builds `A(x=1)`, as it does where `n` has a declared default.
A factory that raises lays nothing, and construction calls it again and reports what it raises.

`resolve()` leaves an untouched made default out, as every untouched default: a factory giving a new value on each call is called again by `from_dict(T, resolve(T, raw))`, so a resolved `${run_id}` and the rebuilt field disagree ([limitations](../limitations.md#field-defaults)).
Rejected: writing a made default an expression read, or every made default, into `resolve()`'s output: a second rule beside the untouched declared defaults, built through `construct()`, which changes some ([above](#untouched-defaults-are-taken-out-again)); whether a resolved dict pins such a value is the replay's question.

Rejected (maintainer's choice):

- Calling a struct-typed field's factory before the dry pass only where a source writes below the field or the data holds an expression: it keeps the factory out of most refused runs, at the cost of a second condition beside the one rule that every factory is called once.
- Laying declared instances only, calling no struct-typed field's factory: a mutable dataclass instance is a default only through a factory, so the common case would stay unrefined.

Precedent: OmegaConf's `structured()` and jsonargparse's parser call each `default_factory` when they read the class, before any value is parsed.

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
- Leaving a `default_factory` unlaid, so that no user code runs to lay it: construction calls the factory on every build anyway, and nearly every list, dict or set default of a dataclass is one, so `+`, an index patch and a key delete would mean one thing over a file and another over the default.
- Laying a made default for references only, a write replacing it: a second rule, under which the default is no lower layer.

## Precedents

OmegaConf `structured()` materializes a dataclass's defaults as nodes, calling each `default_factory` and reading back what a nested instance's `__post_init__` computed, and refuses a field typed by a plain class; interpolation reads those nodes.
Hydra composes on that tree, and jsonargparse starts from the parser's defaults, its `omegaconf+` mode resolving over the merged result. pydantic-settings ranks defaults lowest and has no patch operations or references. jsonargparse's `--xs+=1` appends to the parser's default list.
confarg follows them on what a reference and a patch see, and departs on where: the defaults enter at `build()`.
