# Static and dynamic flags

Static flags come from a walk of the target type (`build_static_flags`):

- leaves and tuples;
- namedtuples, whole, then per name, per index and per negative index, whatever that field type takes as a struct's field, recursively, the index spellings hidden from `--help`;
- class keys and variant fields;
- callable openers (`.bind`/`.class`/`.call`/`.classfn`) on a field or a root union holding a Callable, those construction reads there ([callables](../callables.md#cli));
- `--config` and `--config.<mount point>` at any depth the type walk reaches ([design decision](../design-decisions/every-mount-point-has-a-help-entry.md#every-mount-point-has-a-help-entry)): a struct field, a dict field, where a fragment of unknown keys belongs, or a union whose variants are all structs, whose help entry says the fragment's top level must name its variant with the tag, because the field's own flags are per-variant;
- `--config.<locals>`, the CLI way to declare locals.

The walk enters no struct or namedtuple already on its path: such a node keeps its own flags and its members get none, so a type that holds itself terminates ([design decision](../design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered)).
`build_static_flags` takes `argv` too, but only to import the classes it names by its class key before the walk starts; it never adds a flag from it, so `argv=[]` describes exactly the declared type.

Dynamic flags (`build_dynamic_flags`) are those whose existence depends on what the user typed, found by scanning argv, and the layers below it `populate_*` reads (`files=`, the environment, the config files named on argv: `_pipeline.below_argv`):

- the flags argv spells below a node naming a class, typed as vanilla's loop types them: registration runs that loop over argv, as the merge will, and registers each flag the naming typed apart from the declared types in the shape of its widest occurrence (`_collect_loop_typed_specs`, [design decisions](../design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters));
- the target's parameters of callables, `--f.args.<p>` for a `bind` or `call` target and `--f.<p>` for a `class` target or a `classfn` target's owner, walked as a field typed by that class is, nested members included (`_class_field_specs`), whether the target is named by `--f.bind/.class/.call/.classfn`, by a whole-value `--f '{"class": …}'` blob, or by a config file, `files=` or the environment.
  A nested target spec names two: its own parameters below the opener (`--f.call.<p>`), and the arguments of the callable it yields under the outer `args` (`--f.args.<p>`).
  One function, `_callable_argument_targets`, lists them for registration, which completion is too ([callables](../callables.md#cli));
- a typed call's opener (`--n.call`) and its arguments (`--n.args.<p>`), on a field that is no Callable, registered only when typed, on help-noise ground: one `call` flag per field would double `--help`.
  Once typed, the opener is described as one, as is a nested target spec's (`--f.bind.class`) and an `Any` node's (`--x.bind`): `_parse_cli._opener_reader_at` says what reads it.
  Its discovered flags carry no group, since a struct field's own flags already hold the field's group name, and cyclopts refuses two groups of one name ([design decision](../design-decisions/a-computations-arguments-nest-under-args.md#a-computations-arguments-nest-under-args));
- keys typed in argv below a callable, or below a typed call's `call` and `args`, that no signature describes: a nested `bind` or `call` target spec's keys (`--f.bind.class`), and an argument the named target does not carry, or that names no target at all;
- `--config.<any.depth>[+]`;
- the flags below a node the static walk did not enter because it was already on the path (`--child.a`, `--child.child.a` on a `child: Node | None`), found by walking the type again with that stop lifted along every typed path ([design decision](../design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered));
- collection patches (`--f.N`, `--f+`, `--f.N-`, `--f.key`) and `.json` casts;
- the typed scalar cast flags on plain leaf fields (`--host.str`), registered only when typed on the same help-noise ground as `.json`: the leaf's own flag is the ordinary spelling, and one flag per castable type would clutter `--help` for an escape hatch.
  Only the leaf's own cast registers, since a cast naming a type the field does not hold is refused everywhere ([design decisions](../design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds)).
  The leaf answer is `_scalar_cast_parent_is_leaf`: struct, collection, dict, callable and registered-leaf parents keep their own spellings and their cast spelling stays refused.
  Which spelling wrote last, the plain flag or a cast, is vanilla's loop's answer, since it writes the occurrences sequentially;
- the flat tagged-leaf flags typed below a registered leaf field (`--id.class`, `--id.hex`), or below a registered leaf that is the target, the root being the leaf at the empty prefix of the path, registered only when typed, on the same help-noise ground: a registered leaf's ordinary spelling is its scalar, and one flag per `__init__` parameter would clutter `--help` for the escape hatch.
  They are found on the stones of the ways that accept the path (`_Walk.edges_on_ways`), as vanilla's walk finds them, so a leaf the field holds below a union (`UUID | None`) is found where the field's own type, the union, is no registered leaf.
  A root's parameters are an exception the static walk owns: the root is walked structurally, as a union holding the same leaf is, so only its tag flag is argv-scanned;
- the class-key flags the static walk gave none (`--<path>.class`, and `--class` at the root), registered only when typed, on the same help-noise ground: a path's ordinary spelling is its own value or fields.
  They are replayed writes, admitted wherever the walk reaches the tag by its fallback ([a tag is a replayed write](collection-patch-parity.md#a-tag-is-a-replayed-write)).
  `import_tagged_classes` runs at the start of `build_dynamic_flags`, so a tag naming a real subclass is visible to every scan that follows.

What a layer below argv names is read by one walk in step with the target, `_tags.config_positions`: the class keys `import_tagged_classes` imports and the callable specs `_callable_argument_targets` lists are two predicates over the positions it yields, so a node one of them reads the other reads too.
It is the parse's own type walk stepped over the data (`_parse_cli._step_states`), each node typing its keys by what the data names there, so a position is reached wherever construction reads one: a list item, a dict entry, a key below the variant or the subclass a node names, a union root.
It yields pre-order, each position once with the type each way of the walk reaches it as; a spec's keys are its opener's, so nothing below a spec is a position.
A node's members come in the order its class declares them (`_parse_cli._names_at`), an item or an entry in the data's order, so the argument flags keep the order `--help` lists the static flags in, whatever order a file or argv wrote them in.
argv's values are read at the same positions, typed as vanilla's loop types them, by what argv named before them, else what a lower layer names (`_tags._ArgvNaming`, which writes each value through the loop's own writers and reads it by `_naming.argv_naming`, the reader `_ParseCtx.naming` calls): flag by flag for the class keys (`_tags.argv_positions`), so each class argv names at a node is read, and as the one document the flags nest into for the specs (`_tags.argv_document_positions`), so a spec spelled key by key (`--fn.bind.class X`) is read whole.

Rejected:

- Running vanilla's loop over argv to read what it writes, as `_collect_loop_typed_specs` does for the flags it types.
  It is exact by construction, casts included, but the run stops at the first flag it refuses, so a class key after a typo names nothing; the loop imports the tags through this very scan before it types a flag, a cycle to break; and it adds a run of the loop to every registration and every completion.
- A scan of argv's own beside a file's, each with its positions: two scans drift apart, a whole value below a named variant naming nothing while the same key in a file is read, or the reverse.

Why dynamic: the framework must accept every token the user types, but registering every possible index, key or bind parameter statically is impossible, and registering rarely used forms (a typed call's opener, `.json`) statically would clutter `--help`.
Dynamic registration is best-effort: any exception returns no extra flags rather than breaking `populate_*`; the worst case is the framework rejecting a flag.

Best-effort, but not silent: a failure emits a `ConfargWarning` naming the original exception.
The rejection the user then sees comes from the host framework and says nothing about the real cause, so without the warning a bug inside registration is indistinguishable from a flag the user mistyped.
Swallowing is the default because an escaping exception would take down every `populate_*` call and shell completion over a flag that may not even be typed; a caller who wants it fatal has `warnings.filterwarnings("error", ConfargWarning)`, the hatch `exceptions.py` documents.
The warning fires from the one shared `build_dynamic_flags`, so all four adapters report identically; vanilla `load()` registers nothing and has no analogue.

Everything below a callable field, and below a typed call, that no named target types is the one family registered from the path rather than from a signature; below a spec whose opener argv or a lower layer names, the target types the flags, and one it does not declare is refused at parse in every front-end ([design decisions](../design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-parse-judges-what-the-named-class-declares)).
`_parse_cli._walk_addresses_callable_key` is the shared predicate, so whatever the vanilla parser accepts below the field the host framework accepts too.
A signature cannot answer here: not for an argument the named target does not carry, and not for a field with no opener anywhere, which names no target to inspect.
Letting the framework reject those first would make the front-ends disagree: the flag is the adapter's to accept and the kwarg is construction's to judge, so the user hears the real complaint (`Unknown kwargs [...]`, `must specify one of 'bind', 'class', 'call' or 'classfn'`) instead of `unrecognized arguments`.
Vanilla's loop writes every key below a callable field: the opener decides what a key means, never whether it is stored.

The predicate answers about a path, so the caller strips an append/delete suffix before asking.
Those flags are registered by the patch-flag scan, in the shape their mode demands; claimed here, `--f.<key>-` would be registered as taking an argument instead of as a value-less delete.
