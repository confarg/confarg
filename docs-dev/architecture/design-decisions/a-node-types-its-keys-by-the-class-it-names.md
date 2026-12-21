# A node types its keys by the class it names

A node that names a class types the keys below it by that class, on the command line and in the environment as construction reads them (BUG-233, BUG-236).
The node names it by an opener (`class`, `classfn`, `bind`, `call`) on a Callable, an `Any` or a field a typed call fills, or by the class key on a struct, a taggable leaf or a union of structs.
Typed by the declared types alone, a path would take one `str` segment below a Callable, so `--f.class Wrap --f.inner.class Mul --f.inner.factor 4` would be an unknown argument; one token below a class's list argument, so `--f.class Joiner --f.parts a b` would refuse `b`; every subclass's or variant's fields folded below a base-typed field, so `--item.class S1 --item.inner.a 1` would be unknown wherever the subclasses type `inner` apart.
The walk and the merge (`TypedAt.child`) ask one decision-maker, `_naming.named_child`, and `_naming.named_variant` for the variant of a union the walk narrows to.
Every choice below is the maintainer's.

What a key is, mirroring construction:

- below an object opener or a tag, a member the class it names declares itself, `_struct_fields`, not one only its subclasses declare, since construction builds that class (BUG-360; a `**kwargs` is the field `kwargs`, as construction reads it); the tag's and the opener's own value is a dotted-path leaf, below which nothing lies (`--leaf.class.junk` is refused, BUG-110);
- below `bind` or `call`, the target spec one key below (a Callable target), and under `args` the target's parameters, a `*args` and a `**kwargs` as their members ([a variadic parameter is a member named by it](a-variadic-parameter-is-a-member-named-by-it.md#a-variadic-parameter-is-a-member-named-by-it)); a nested target spec's outer `args` are the parameters of the callable it yields (`_callable.yielded_callable_path`), and a `call` whose target is a spec yields none, so its outer `args` are untyped;
- a key the class does not declare is refused at parse, `UnknownArgumentError` naming the flag, as a typo below a struct is.
  The environment leaves it to construction, as it does below a struct.

## Which naming types a key

The class construction reads at a node comes from the key's own layer or a lower one: a higher layer's opener replaces the node (`reads_as_new_value`), so a lower key below it never reaches construction.
So:

- On argv, the naming written before the key, as the loop's data holds it (`_ParseCtx.naming`): `--f.class J --f.parts a b`.
  If argv names the node nowhere (`_parse_cli._argv_named_nodes`), the nearest lower layer's: `files=`, `env_config`, the `CONFIG__*` mounts and argv's own `--config` files (the config level), then the environment.
  If argv names it only after the key, the key is untyped: the opener comes first, so `--f.parts a b --f.class J` refuses `b`, and a lower layer's class does not type a key argv's later opener builds.
- In the environment, a naming anywhere in it (`_parse_env._env_namings`): the environment has no order, its loop sorts by depth and then by name, so `APP_F__ALPHA` is typed by `APP_F__CLASS` as a file's `alpha` is by the `class` beside it.
  Else the config level's.
- A file types itself, at construction.

So the pipeline reads the layers lowest first (`_pipeline._lower_layers`): the environment's `CONFIG__*` pointers and argv's `--config` pairs (`_parse_cli._config_pairs_in`, before any value is typed), the config level, the environment over it, then argv over both.
A write names a node by an opener or a tag key, a `{…}` or `[…]` value holding one at any depth (a list item by its index, `fs.0`, as `_naming.node_at` reads it), and a bare string where the node takes the callable shorthand.
What a layer names, deletes or writes whole at a node replaces what a lower layer held there, its namings below included, as the merge replaces it: argv's `--f.class Wrap` leaves no lower layer's `f.inner` class standing, nor does `--f-`, and the environment's `APP_F__CLASS` or `APP_F-` cut the config level the same way.
The environment reads its namings merged over the config level by the merge itself (`_naming.MergedNaming`); argv stops at any node or ancestor its scan marks (`_ParseCtx.naming`), a node it writes a value at included, so a lower layer's naming is only ever left unused below a node argv writes anyway.
A trailing cast word writes its node only where `detect_force_cast` reads it as a cast, typed by the lower layers' naming: a parameter of the class a file names below an `Any` (`--x.int 5`) is a key below the node, and leaves the naming standing (BUG-340, [casts](../cli-parsing/casts-and-reserved-words.md#force-casts)).

Rejected:

- argv's own namings only, or argv and its `--config` files.
  Simpler, but a class a `files=` file or the environment names would leave argv's keys untyped, where construction builds them by it.
- The naming argv ends with, order-free, which the adapters could follow without a recording pass.
  A key written for an opener argv later restates would be typed by the next one, and the token count would then differ from what the first opener's class declares.
- The naming in force when written, else the next one written.
  Reads left to right, but a framework registers one arity per flag, so it could not follow two typings of one flag.
- The environment's own sort order.
  A parameter's name would decide whether its variable is typed.
- A lower layer filling the gap until argv's opener.
  Simpler to state, but it types a key by a class that never builds it.

## No naming known

No naming written, a `${…}` value, a class that does not import (the parse swallows the failure, construction raises it), a tag naming no subclass: the walk answers what the declared types answer.
Below a Callable that is an untyped token at any depth (`_parse_cli._unnamed_spec_step`), so a nested spec's flags parse before its opener; below an `Any`, an `Any` node; below a Protocol, an `Any` node too, construction reading it by the class the node's class key, or its instance default's, names (`_parse_cli._is_protocol_node`): its implementers are named, never listed; below a struct or a union, the fold over its subclasses or variants.
So `--g.name y` over `g: Greeter = field(default_factory=Hello)` builds `Hello("y")` on argv and in the environment, as a file's `g: {name: y}` does.
A node reached through a spec holds no `locals` namespace, on the command line as in a file.

Rejected: untyped at any depth everywhere below a Callable, with no class read.
It reaches a nested spec's flags, but leaves a list argument to an index or a `.json` cast.

Rejected for a Protocol: its instance default's class naming the node, as a lower layer's naming does (maintainer's choice).
A typo would be refused at the parse and a list member take its run, but the default would be made while argv and the environment are read and again at an adapter's registration, a `default_factory` called twice.

## The adapters

A framework splits argv into tokens by the arity registration gives each flag, before confarg's merge runs, so registration reads the layers vanilla's loop types argv by.
`populate_*` and `make_parser` take the option set `merge_*` takes (`**opts: Unpack[MergeOptions]`, [one option set](../pipeline/api-seams.md#one-option-set)), read the layers below argv (`_pipeline.below_argv`, best effort and silent: the merge raises and warns), and record what they read with the flags they registered to bind a run (`cli._sources.Registration`): on the argparse `Namespace` (`__confarg_registration__`, on every one, so a host spreading `**vars(ns)` drops it, as it drops the prefix key), on the click and typer options and command, in the cyclopts app's metadata.
The record is one per holder, so a holder takes one target: a second one is refused (`cli._sources.refuse_a_second_target`, BUG-273): replacing the first's record would have the first target's merge read the second's prefix and sources.
The same target registered again replaces its record.
A dataclass holding a field of each type covers two sections, as jsonargparse's `nested_key` puts each class under its own key.

- `merge_*` / `from_*` reuse a recorded option they are not given, and refuse one that differs from what registration read, its default included (`cli._sources.reconcile`, read by every adapter through `cli._sources.options_for`): the framework split argv by those sources.
  `argv` is each step's own, and an option registration read nothing by differs from nothing (the environment where no prefix and no `env_config` read it).
  The environment is read again at the merge, and so are the config files: registration reads the config level with a `Reads` of its own (`_pipeline.below_argv`), and the merge reads it again, so a location is read twice per adapter run, once at each step.
- Registration runs vanilla's own loop over argv (`cli._build._collect_loop_typed_specs`) and registers each flag the naming typed apart from the declared types in the shape of its widest occurrence: argv restating a naming can type one flag twice, and the framework must bind at least what vanilla takes.
  Where the static walk registers the same flag by the declared type, narrower than the naming types it (a subclass widening `x: int` to `list[int]`), the static flag takes the wider shape before anything is loaded (`cli._build.widen_static`, BUG-272): every loader keeps the first spec of a name, so the one walk every adapter registers (`cli._build.registered_flags`: the static specs, then the dynamic ones) is loaded once, and the record of the tokens a framework binds to each flag is read off the specs it was given.
  Vanilla's loop then reads the flag by what registration registered, not by the type it consumes for (`cli._build.host_count`), so a token the framework bound and vanilla did not take is the stray vanilla refuses.

Rejected:

- Lenient registration: every key below a spec of a class registration cannot see registered greedily, vanilla deciding the arity.
  No API change, but argparse swallows a host positional after such a flag and `--help` shows a wrong arity.
- The merge's options winning silently.
  The framework has split argv by registration's sources, so an override would type the flags by one class and build them by another.
- The sources on registration alone, `merge_*` taking none.
  No mismatch is possible, but `merge_*` would stop taking the one option set.
- Recording only a registration that read something besides the defaults.
  The Namespace stays clean, but a merge-only option on it cannot be told from a foreign parser's, and would type argv without that source silently.
- A snapshot of the environment taken at registration.
  Registration and merge always agree, but a variable set after the parser is built is never read, unlike `load()`.
- The config files registration read kept on the `Registration`, for the merge to reuse (REF-26).
  One read of each location per run instead of two, which over a URL is one fetch fewer, and the flags and the values come from one copy of a file.
  But the record outlives the run: `argv` is each step's own, so one parser is merged again (a reload, a test editing a file between two merges) and would be handed the copy registration read, silently stale.
  It would also cache across two calls, which no other part of confarg does ([remote sources](../limitations.md#remote-sources)).
  A second fetch has a remedy the application owns, a caching handler registered through `register_scheme`; a stale copy has none.
  pydantic-settings reads its sources at each instantiation, and click's `File` and jsonargparse's config action open a file when the parse reads it, never when the parser is built: none carries a file's contents from building the parser to parsing.

## The parse judges what the named class declares

The five front-ends agree by the parse, not by letting the class judge at `build()`:

- an argument a target's signature does not declare is refused at parse;
- a sibling subclass's flag under a valid tag is refused at parse;
- with a tag, a field the variants type apart is coerced by the tagged variant, not kept as the raw token;
- with a tag naming a subclass that overrides a field's annotation, the subclass's annotation types it, so `load()` never meets the base's value in the subclass's field;
- a cast the tagged variant does not hold is an unknown field: `int` is no cast of that variant.

## Cost

- A list argument written before its opener takes one token: `--f.parts a b --f.class J` refuses `b`.
- `populate_*` reads `files=` and the environment when the parser is built, so an adapter call passes the sources to `populate_*` as well as to `merge_*` / `from_*`.
- `merge()` holds a key below a named class coerced as a file holds it (`{'x': 4}`), not as the token.
- A nested spec's arguments are listed in `--help` only once argv spells its opener.

## Precedents

jsonargparse puts every source on the parser (`default_config_files`, `default_env`, `env_prefix`), so its typing of `--model.init_args.*` reads a `class_path` a default config file gives; LightningCLI types `init_args` by the class `class_path` names, and refuses an unknown one at parse.
Click puts the environment at registration too (`auto_envvar_prefix`, an option's `envvar`).
Hydra types no override on the command line: `parts=[a,b]` is its own grammar, checked against a structured config at composition.
