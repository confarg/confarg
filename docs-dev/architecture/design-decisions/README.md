# Design decisions

One decision per file.
Each entry: the decision, why, and what it costs.
Precedents are cited where known.

A decision lands here when a ticket closes and the answer turns out to be "we will not do that"; when it changes what the library cannot do, the boundary goes to [limitations](../limitations.md) instead.

## Shape of the library

| Decision | In one line |
|---|---|
| [No custom types required](no-custom-types-required.md) | plain dataclasses and standard annotations, no base class, decorator or field marker |
| [Plain dicts between stages](plain-dicts-between-stages.md) | no container type of confarg's own between the stages |
| [Merge ops are markers no channel types](merge-ops-are-markers-no-channel-types.md) | a list op is a key no flag, variable or file types; a file writes it, and `dump_file` dumps it, by a reserved name |
| [One merge pipeline for every front-end](one-merge-pipeline.md) | the adapters translate into it; they never re-implement it |
| [Adapters instead of an own CLI framework](adapters-not-a-cli-framework.md) | users keep argparse/click/typer/cyclopts, and need no CLI library at all |
| [Zero runtime dependencies](zero-runtime-dependencies.md) | YAML, TOML writing, completion and the adapters are extras |
| [Adapter argument names keep the framework's noun](adapter-argument-names-keep-the-framework-noun.md) | `populate_*` and `merge_*` name the object the user holds, `ctx` or `app`, not one generic `cli` |
| [No untyped rewriter](no-untyped-rewriter.md) | no env or argv override typed from the values a document holds, so no command that composes files, overrides values and writes one back |
| [A configuration nests at most 64 levels](a-configuration-nests-at-most-64-levels.md) | counted from the root wherever a value enters, before a walker recurses through it; a value holding itself is refused as one |
| [A configuration copies at most 100 000 positions](a-configuration-copies-at-most-100000-positions.md) | an alias, a merge key, a location read again, a reference and a shared part of a caller's data copy what they name; one fixed budget per configuration, charged before any walker meets the copy |

## Parity, and where it has to give

| Decision | In one line |
|---|---|
| [A divergence leans towards the affected backend's own idiom](divergence-leans-to-the-backend.md) | which way to lean when a spelling cannot reach every front-end, and how far it spreads |
| [Front-ends converge in three layers](front-ends-converge-in-three-layers.md) | what can be done is the same on every front-end and an accepted argv means what its spelling says; the spelling and the refusal of invalid input are the host framework's |

## How each channel spells things

| Decision | In one line |
|---|---|
| [The mount keyword is spelled per channel](mount-keyword-per-channel.md) | `--config`, `CONFIG__…` and `__include__` are one operation with three names |
| [Every mount point has a help entry](every-mount-point-has-a-help-entry.md) | `--config.<path>` is listed at every depth the walk reaches, read off the walk that checks a mount |
| [A node already on the path is not entered](a-node-already-on-the-path-is-not-entered.md) | a type that holds itself lists its node once; the deeper flags are registered when argv types them |
| [The `+` suffix is a merge operator, not a list spelling](plus-is-a-merge-operator.md) | appending is confarg's axis, spelled by the same suffix on every channel's path, the environment's variable names included, and in a file's value; how many tokens a value takes is the framework's |
| [The class key is `class`](the-class-key-is-class.md) | a Python keyword can never collide with a field name, so the key is fixed like every other reserved word |
| [One class key in every role](one-class-key-in-every-role.md) | the key selecting a variant or a subclass is the class opener of every Callable and `Any` spec too |
| [Environment variables off by default](environment-variables-off-by-default.md) | `env_prefix=None`, because the environment is shared with every other process |
| [Double underscore separator](double-underscore-separator.md) | `__` splits nesting so single underscores stay usable in names |
| [Explicit boolean values](explicit-boolean-values.md) | `--verbose true`, not `--verbose`/`--no-verbose` |
| [A YAML key is its text](a-yaml-key-is-its-text.md) | a plain YAML key reaches confarg as written and the target types it, as a TOML or JSON key; a tagged key keeps its tag's type, values keep YAML 1.1's reading |
| [A dict keyed by classes is set whole](a-dict-keyed-by-classes-is-set-whole.md) | a `type[X]` key reads as a `type[X]` value does on every channel; argv and the environment spell such a dict only whole, a per-key flag or variable refused with the whole value to write |
| [A lone none word nulls an optional sequence](a-lone-none-word-nulls-an-optional-sequence.md) | `--xs none` is `None` for `list[X] \| None`, as `APP_XS=none` is, whatever `X` |
| [A lone value is a run of one token](a-lone-value-is-a-run-of-one-token.md) | `APP_TAGS=a` is `['a']` as `--tags a` is, an empty variable the bare flag, and a lone `${...}` the whole value on both; a file's scalar stays no list |
| [Real field wins over reserved words](real-field-wins.md) | a reserved name is reserved only where it shadows nothing |
| [Text that is no JSON is refused where the type reads nothing else](text-that-is-no-json-is-refused-where-the-type-reads-nothing-else.md) | a `{`- or `[`-led value that is no JSON is text where a variant may take it and refused naming the flag or the variable elsewhere, on argv and in the environment, whole value and item alike |
| [A decoded value is data](a-decoded-value-is-data.md) | a JSON value on argv or in the environment never spells a merge op, and holds no reserved key; only a file's reserved keys spell ops |
| [A file spells an op in its value](a-file-spells-an-op-in-its-value.md) | a file's op is a reserved key of the value at its path (`xs: {__append__: …}`, `name: {__unset__: true}`), every other key data; argv and the environment keep their suffixes on the path |
| [A fixed-length delete unsets a position](a-fixed-length-delete-unsets-a-position.md) | `--pt.0-` and `--t.0-` unset the position in place, the field default's included, rather than shift what follows: a namedtuple field takes its class default, a tuple's position `None` or a missing field |
| [An argv delete is shaped by the type](an-argv-delete-is-shaped-by-the-type.md) | `--xs.1-` and `--d.1-` share a suffix but not a shape: the walk's type picks an index delete (`__delete__`) or a key delete, so a list keeps its delete-then-patch chains |
| [A key delete keeps a union's variant](a-key-delete-keeps-a-unions-variant.md) | a key a delete removed after a layer set it still counts for a union's struct match, so `{a: 1}` less `a` stays a dict under `dict[str, int] \| Inner`; a deleted tag counts nothing |
| [A field default is the base layer](a-field-default-is-the-base-layer.md) | `build()`, `resolve()` and `from_dict()` lay the defaults under the data, a `default_factory`'s made once and an instance as its members, so a patch applies over a default, a dict's deleted key stays gone, and an expression reads one; `merge()` is untouched |
| [A configuration dict is spelled for resolution](a-configuration-dict-is-spelled-for-resolution.md) | `merge()`, `resolve()` and `dump()` return text as resolution reads it, `$${x}` for `${x}`; `from_dict()` reads an escape as its text and refuses a `${...}` it would not resolve |
| [A cast names a type the field holds](a-cast-names-a-type-the-field-holds.md) | no channel's cast places a value the field's annotation does not accept, so an unheld cast is refused everywhere alike |
| [A cast resolves its value before it applies](a-cast-resolves-its-value-before-it-applies.md) | every channel stores a cast as the file's `{__cast__, __value__}`; its expression resolves first, and the cast parses the text it computes as written text |
| [Strict CLI, lenient environment](strict-cli-lenient-environment.md) | an unknown flag is an error, an unknown variable a warning |
| [The broader environment variable applies first](the-broader-environment-variable-applies-first.md) | nested variables merge as their flags typed broader first, whatever the mapping's order |

## Where a document comes from

| Decision | In one line |
|---|---|
| [A scheme handler returns bytes](scheme-handler-returns-bytes.md) | decoding is one decision per format, not one per handler — and the registry can be emptied |
| [A remote document reaches only its own origin](remote-document-same-origin.md) | so a config URL is not a local-file-read primitive |

## Expressions

| Decision | In one line |
|---|---|
| [Expressions resolved after merging, by a whitelisted interpreter](expressions-resolved-after-merging.md) | any channel can override an input of a file-defined formula, and nothing calls `eval` |
| [`::` spells the configuration root, a leading dot counts upwards](anchor-spellings.md) | the three anchor spellings, and what was rejected for each |
| [An expression reads a typed leaf as its object](an-expression-reads-a-typed-leaf-as-its-object.md) | `merge()` holds an `Enum` or registered leaf as written on every channel; an expression reads it as its object and leaves its dump form, never `str()` |
| [An entry reads its key with an expression](an-entry-reads-its-key-with-an-expression.md) | `name: ${key(.)}` names an entry after the key it is filed under; the link lives in the configuration, not in the type |
| [A pending list op is applied before resolution](a-pending-list-op-is-applied-before-resolution.md) | `build()` applies an op `merge()` left pending over what lies below, nothing included, wherever the type settles a list, so an expression reads the list; a scalar append is one item; an op left pending is refused to every read |
| [A patch over an expression patches its value](a-patch-over-an-expression-patches-its-value.md) | the merge carries a whole-value expression as the `__base__` of any patch over it, and `build()` applies the patch to what it resolves to, as over a lower file holding the value |

## Types and construction

| Decision | In one line |
|---|---|
| [A class tag replaces, not merges](class-tag-replaces.md) | naming a class says "this is a new object" |
| [A call replaces what lies below](a-call-replaces-what-lies-below.md) | a `call:` is a finished value, so the merge drops what lower layers set at its node, the root included |
| [The type decides whether a value replaces or refines](the-type-decides-replace-or-refine.md) | a tag, an opener or a call replaces what lies below only where the type reads it so; a key the type holds as data refines, and a lower shorthand opens under the arguments above it |
| [No implicit subclass inference](no-implicit-subclass-inference.md) | a subclass exists only once imported, so confarg never scans for one |
| [A call spec yields to data the annotation can hold](call-yields-to-the-data-a-type-holds.md) | `call:` fills any typed field, except where a dict type or a member named `call` holds the key as data |
| [No constructor runs before every error is found](no-constructor-runs-before-every-error-is-found.md) | `build()` walks once dry, collecting every error and calling nothing, then builds; several errors raise as one `ConfargErrorGroup`, `check()` is the dry pass alone, and a constructor's `TypeError` is a refusal naming its path |
| [A call's value is read by construction](a-calls-value-is-read-by-construction.md) | as `build()` data is, on a typed field, an `Any` and a Callable: containers rebuilt, a built instance of what a node names taken as it is, a tag or an opener read as configuration written in its place, `${…}` kept as text |
| [An `Any` node reads every opener](an-any-node-reads-every-opener.md) | `class:`, `classfn:`, `bind:` and `call:` build on an `Any` field at any depth, a bare string stays text; `dump()` writes the spec of what one holds, a placeholder where no spec spells it |
| [Class names a subclass; call computes](class-names-a-subclass-call-computes.md) | `class:` on a typed field names a subclass of it, and an unrelated class is refused; `call:` computes a value the annotation accepts, so it is no way around the refusal |
| [Bind yields a partial of its target](bind-yields-a-partial-of-its-target.md) | `bind:` is an opener whose `args` are its target's arguments; `fn` is an ordinary key, and a dict under `bind:` a target spec |
| [A computation's arguments nest under args](a-computations-arguments-nest-under-args.md) | `bind:` and `call:` hold their arguments under `args`, `class:` and `classfn:` their fields beside them; no opener has an escaped form |
| [A variadic parameter is a member named by it](a-variadic-parameter-is-a-member-named-by-it.md) | `*args` is a list and `**kwargs` a mapping under their own names, typed, on a struct and under `args` alike; an extra key beside the parameters is refused; `**kwargs: Unpack[TD]` is a `TD` |
| [Classfn names an instance method](classfn-names-an-instance-method.md) | `classfn:` fields build the owner the path names; static and class methods need no owner; `call:` takes any callable spec as `bind:` does |
| [Class names the type it builds](class-names-the-type-it-builds.md) | `class:` and a `classfn:` owner are built exactly as named, never through subclass dispatch; a Protocol class and a class calling a Protocol's stub `__init__` are refused |
| [A class conforms to a Protocol by its members](a-class-conforms-to-a-protocol-by-its-members.md) | a Protocol field takes a class its class key names that has every member and calls each method as the Protocol calls it, annotations ignored; data members on the built instance; `type[P]` by methods alone |
| [A callback Protocol reads as a Callable](a-callback-protocol-reads-as-a-callable.md) | a Protocol whose only member is `__call__` takes every Callable spec, each value checked against `__call__`'s call shape |
| [Stealing rule for text in unions](stealing-rule-for-text-in-unions.md) | a total, fixed rank; declaration order is only a tie-break |
| [A node types its keys by the class it names](a-node-types-its-keys-by-the-class-it-names.md) | an opener or a tag types the keys below it on every channel, from argv's naming before the key or a lower layer's; registration reads the same layers, and the merge refuses a source it did not |
| [A Callable beside another variant reads its spec](a-callable-beside-another-variant-reads-its-spec.md) | a string in rank below type references, an opener before any variant's data unless a struct owns the key, a `call:` the union's to take |
| [A union ranks every value](a-union-ranks-every-value.md) | a file's value meets the rank a token does; only a token is converted, any value is recognized |
| [A union offers a mapping to every variant](a-union-offers-a-mapping-to-every-variant.md) | the tag, then the structural match, then the fallback, then the leaves; no union is made tagged-only, and a misbehaving cell is fixed on its own |
| [A struct match reads a value as the union of its field types](a-struct-match-reads-a-value-as-its-field-types-union.md) | variants a mapping's keys leave are told apart by the stealing walk over their field types at each key, after those refusing a value are left out; a tie or two keys disagreeing stay ambiguous |
| [Int ranks above float](int-ranks-above-float.md) | a whole number is an `int` and anything else a `float`, in `int \| float` and `float \| int`, from every channel |
| [A resolved number has its field's type](a-resolved-number-has-its-fields-type.md) | `resolve()` types each number its field accepts, and leaves the rest as written; YAML's `1e12` stays the text its reader gives |
| [A float reads an int as its digits](a-float-reads-an-int-as-its-digits.md) | a file's `1` is the `1.0` of `--f 1`; a number too large for a float is `inf` with a `FloatOverflowWarning`, naming the field or the flag that gave it |
| [A Literal member is what PEP 586 allows](a-literal-member-is-what-pep-586-allows.md) | a member a value spells is read, a `bytes` one skipped as an unsupported union branch is, any other refused wherever a value reaches it, its union included; a union's refusal names the branches it skipped |
| [A registration is one construction reaches](a-registration-is-one-construction-reaches.md) | `register_leaf_type` refuses with a `TypeError` a key no value would be coerced through: no class, a `NewType` (read as its supertype everywhere), a built-in leaf, a shape, `object` |
| [A TypedDict is a struct of its keys](a-typeddict-is-a-struct-of-its-keys.md) | its keys are a struct's members, as its keyword constructor reads, built as a plain dict; an absent optional key stays absent, an undeclared one is refused, a key that is no Python name refuses the TypedDict; a class key names the TypedDict itself |
| [A builtin's subclass is that builtin](a-builtins-subclass-is-that-builtin.md) | an `OrderedDict`, a `Counter`, a `dict[str, int]` subclass, an `int` subclass read as the builtin and built through the class; typed as a type checker types it; a `defaultdict`'s factory its value type's class; a dataclass, an `Enum` and a registration read their own way; a bare `collections.abc.Sequence` is a list |
| [A registered leaf is never a struct variant](registered-leaf-is-never-a-struct-variant.md) | registration is a promise that the type is opaque to every implicit decision |
| [The date and time types are built-in leaves](the-date-and-time-types-are-built-in-leaves.md) | `date`, `datetime`, `time`, `timedelta` and `timezone` read ISO 8601 text only, a file's native value as its text; a number is no time and no duration; `native_types` keeps a date native for a writer that holds one |
| [Decimal and UUID are built-in leaves](decimal-and-uuid-are-built-in-leaves.md) | registered as `Path` is, so a type whose text is its value is never a struct of its constructor's parameters; a file's float reads through its `repr`, so every channel's `1.1` is one decimal |
| [A descriptor-typed field takes what its setter takes](a-descriptor-typed-field-takes-what-its-setter-takes.md) | a field annotated by a data descriptor is set as `__set__`'s value and dumped as `__get__`'s return, as type checkers read it |
| [A generic class is read as a type checker binds it](a-generic-class-is-read-as-a-type-checker-binds-it.md) | `Box[int]` is a struct whose `T` is an `int`; a bare one reads its PEP 696 default, else `Any`; a tag binds the class it names through its bases, and stays a dotted path |
| [A struct's members are its constructor's parameters](a-structs-members-are-its-constructors-parameters.md) | a dataclass is set through its `__init__` as a plain class is: `init=False` is no member, an `InitVar` is one, a class taking nothing is a struct with no fields |
| [An explicit tag opts a leaf back in](an-explicit-tag-opts-a-leaf-back-in.md) | …and the tag is the one thing that may take that promise back |
| [A named node registers its class alone](a-named-node-registers-its-class-alone.md) | after a tag, help and completion list that class's fields and no sibling's, for a union too; untagged, only what the walk accepts, a half not built yet |
| [A named tag is imported before registration](a-named-tag-is-imported-before-registration.md) | every reader of `__subclasses__()` agrees because the import happens first |
| [A namedtuple is a fixed-length sequence](namedtuple-is-a-fixed-length-sequence.md) | one classification, not three special cases |
| [An index is spelled as `str()` writes it](an-index-is-spelled-as-str-writes-it.md) | every sequence and every channel read an index key by one rule, a file's `01` and a `True` key included |

## Dumping

| Decision | In one line |
|---|---|
| [The object dump writes state](the-object-dump-writes-state.md) | the merged dict dumps as written, the built object as the state it holds, forensically and with no read-back promise: a dataclass its stored fields, a plain class its parameters as held, a placeholder for what nothing writes |
| [Dump round-trips at the built object](dump-round-trips-at-the-built-object.md) | not at the merged dict: a file's values are never re-interpreted |
| [Registered leaf types dump through a registered serializer](registered-leaf-serializer.md) | registration is two directions; `str` is only the default for the second |
| [Dumped files carry raw UTF-8](dumped-files-carry-raw-utf-8.md) | non-ASCII text is written as it stands, escaped in no format |
| [A written file holds what its reader reads back](a-written-file-holds-what-its-reader-reads-back.md) | `dump_file` refuses, naming the path and before opening the file, a value its format does not hold; a key that is no string is written, in every format, as the text the merge meets it by |

## CLI front-ends

| Decision | In one line |
|---|---|
| [cli_prefix is given at registration and recovered at merge](cli-prefix-at-registration.md) | `populate_*` owns flag naming, so it owns the prefix |
| [The `=` form is the escape for a dashed value](equals-escapes-a-dashed-value.md) | `--key=--value`, because shape alone cannot decide; a single-dash value is each backend's to read |
| [allow_abbrev disabled](allow-abbrev-disabled.md) | adding a field must not silently change what an abbreviation means |
| [Optionality does not change what a whole value accepts](optionality-and-whole-values.md) | `\| None` says what a field may be unset to, not what its syntax is |
| [A whole-value flag needs its value](a-whole-value-flag-needs-its-value.md) | `--db` with nothing after it is an error, like `--port` with nothing after it |
| [A namedtuple's arity flag and its sub-flags merge in argv order](namedtuple-arity-flag-argv-order.md) | latest arguments overwrite earlier ones, per path |
| [A whole value followed by a subkey opens rather than collides](whole-value-then-subkey.md) | the scalar is opened into whatever it means to its field, then refined |
| [An op after a whole-field delete applies to nothing below](an-op-after-a-whole-field-delete-applies-to-nothing-below.md) | `--users- --users.0-` fails as with no file; the delete is never silently lost |
| [Index spellings are hidden from help](index-spellings-are-hidden-from-help.md) | patch syntax is accepted, not advertised |

## Internals

| Decision | In one line |
|---|---|
| [Shared reserved key names live in `_defaults.py`](shared-reserved-key-names.md) | any literal the five front-ends must agree on, not only the keyword defaults |
| [A user-facing message lives on the exception that raises it](messages-live-on-exceptions.md) | a message raised from more than one site is a classmethod factory |
| [A message names a type by what confarg reads](a-message-names-a-type-by-what-confarg-reads.md) | `_spell_type`: wrappers unwrapped, a class by `__name__`, a union by its variants, the same on every Python; an echoed argument as written |
| [Look-alike code that behaves differently stays apart](look-alike-code-that-behaves-differently-stays-apart.md) | a collapse that has to take every difference as a parameter is declined; the scalar coercions, the two anchor rewrites and the parsers' writers stay as written |
| [A smaller tree keeps every behaviour](a-smaller-tree-keeps-every-behaviour.md) | code is cut only where the surface and what an error reports stay; measured, that is 5 per cent, not a third |
| [The argv lexing helpers stay in the CLI parser](the-argv-lexing-helpers-stay-in-the-cli-parser.md) | no leaf module: no cycle is left for one to break; `_parse_cli` imports `_tags` inside the one function that calls it |

## Repository

| Decision | In one line |
|---|---|
| [Line endings are pinned in `.gitattributes`](line-endings-pinned-in-gitattributes.md) | LF for text, `-text` for the PNGs — and the pre-commit hook stays the enforcement, because not every client reads it |
| [Code carries an SPDX header, everything else is annotated in `REUSE.toml`](license-header-on-code-only.md) | MPL is per-file and the wheel ships `src/` alone; docs and examples keep their bytes, and `reuse lint` gates both |
| [A lint rule is enabled, not hand-fixed](lint-holds-the-line.md) | banning a pattern is a config edit; `FURB118` and `PLW0717` stay selected, a deliberate deviation carries a `noqa` |
| [Quoted code keeps the formatter's spacing](quoted-code-keeps-formatter-spacing.md) | one blank line between blocks in prose, the formatter's spacing inside a fenced code block |
| [Some quoted blocks stay hand-copied](quoted-blocks-stay-hand-copied.md) | a bare expression, a staged variant, a run-time-written file: no honest source to quote, so the drift risk is accepted |
| [Site pages lint as MkDocs](site-pages-lint-as-mkdocs.md) | rumdl's `mkdocs` flavor for `docs/` and `examples/`, which the site renders with Python-Markdown; the default flavor elsewhere |
| [A ticket's fields live in YAML front matter](ticket-fields-in-front-matter.md) | bare values a script reads, qualifiers in comments; `where` is checked against the tree, `blocked_by` against the open tickets |
| [A ticket carries a severity; its priority is derived](ticket-severity-and-work-order.md) | four rungs anchored to what a user meets, capped at `minor` for a ticket only an exotic configuration reaches; `index.py` orders work by severity inherited through `blocked_by`, then effort, and `--release` lists the bugs above `minor` that stand before a release |
| [A bug ticket names the revision that introduced it](ticket-origin.md) | `introduced_by` and an `Origin:` paragraph, so a fix can go to the cause; the fixing revision keeps it as a trailer |
| [Plans live under `todo/`](plans-live-under-todo.md) | beside the boards that cite them, not as a third top-level folder of `docs-dev/` |
| [The board and anchor checks run as always-on pre-commit hooks](board-and-anchor-checks-run-in-pre-commit.md) | `ticket-boards`, `architecture-anchors` and `architecture-names` fail the commit, not a CI run nobody watches |
| [The ruff hook and the dev dependency carry one pin](one-ruff-pin.md) | ruff sits in the dev group pinned `==` to the hook's rev, so `uv run ruff` and the hook give one answer |
| [Renovate proposes aged upgrades](renovate-proposes-aged-upgrades.md) | nothing younger than 4 days; Python dependencies get security fixes only, hooks and Actions regular upgrades, a tool pinned twice one grouped PR |
