# Limitations

What confarg does **not** do, and why — the boundaries that follow from the design rather than from work nobody has done yet.
A user hitting one of these is not hitting a bug.

Anything open and actionable — defects, parity gaps, refactors, ideas, questions — belongs on the boards in [`../todo/`](../todo/README.md), not here.
When a ticket closes and the answer turns out to be "we will not do that", the reason moves into [design decisions](design-decisions/README.md); when it changes what the library cannot do, the boundary moves here.

## Expressions

- The grammar cannot express collection literals, slices, comprehensions or lambdas.
  The whitelist is the safety model, not an unfinished parser ([expressions](expressions/safety-model.md#safety-model)).
- A computed value is bounded: an `int` to `sys.get_int_max_str_digits()` digits, a `str`, `bytes` or collection to 1 000 000 characters or items, and one resolution to 10 000 000 in total.
  An object no source can produce — a `Fraction` in a caller's data, a registered type — computes with its own operators, unbounded: the application that put it there is trusted ([expressions](expressions/safety-model.md#a-computed-value-is-bounded)).
- A reference to a descriptor-typed field reads the value confarg constructs under the type `__set__` takes, not what `__set__` converts it to: `${locate}` reads `'foo*'` where the built field holds `Pattern('foo*')`, as a reference reads a value before a `__post_init__` normalizes it ([types](types/introspection.md#a-descriptor-typed-field-takes-what-its-__set__-takes)).
- A plain `Enum` member equals no text: `${c == 'red'}` is `False` on every channel, since an expression reads the member, and no expression can name the class.
  Compare two fields, or declare a `StrEnum` or an `IntEnum`, which equals its value ([expressions](expressions/values-and-references.md#a-typed-leaf-reads-as-its-object)).
- No attribute of a value is reachable, only keys and indices: `${d.year}` on a YAML date or `${n.real}` on a number is a missing field, and no whitelisted function reads it instead ([expressions](expressions/safety-model.md#a-dot-reads-a-key-never-an-attribute)).
- A malformed expression contributes no dependency edges, and a mounted file's malformed expression takes no prefix: it is not parseable, so nothing can be derived from it.
  The error surfaces at validation instead, with the expression text as written, wherever the file was mounted (BUG-130).
  A body nesting over 100 expression levels, or too deeply for Python's parser, is one of them ([expressions](expressions/resolution.md#resolution-algorithm), BUG-137, BUG-145).
- A document a list op holds (`--config.<path>+`, an include below a file's `__append__`) has its bare references spelled as dot runs in `merge()`, `${name}` as `${.name}`; one at the root of a document that is a single string has no dot run and is refused at load, pointing at `::` ([expressions](expressions/reference-anchoring.md#a-document-a-list-op-holds-is-anchored-by-dot-runs)).
- A list op no type settles as a variable-length sequence, at an `Any` or below a union holding a fixed-length variant beside a list, is applied by construction only, after resolution: an expression reading it is refused rather than reading its list ([expressions](expressions/values-and-references.md#a-pending-list-op-is-read-as-its-list)).
- An expression inside a patch over an expression, which reads the patched node through a data key (`db: {__base__: '${proto}', host: '${.port}'}`), waits for the node it is part of to settle, and is refused as a cycle; read `${proto.port}` instead ([design decisions](design-decisions/a-patch-over-an-expression-patches-its-value.md#how-build-settles-it)).
- A node-relative reference counts *path segments*, and a list index is one: from `dbs.0.url`, `${..host}` names the list rather than the mapping holding it ([expressions](expressions/reference-anchoring.md#reference-anchoring)).
- `${key(.)}` names an entry after its key only where it is written: each entry of a `dict[str, Foo]` writes `name: ${key(.)}` itself.
  A class default cannot carry it, since a default string is text ([design decisions](design-decisions/a-field-default-is-the-base-layer.md#a-default-string-stays-text)), and no declared default reaches every entry of a dict yet ([FEAT-19](../todo/features/FEAT-19-app-declared-defaults.md)).
  An item a list op no type settles holds has no key until construction applies the op ([expressions](expressions/safety-model.md#a-path-function-reads-a-position-not-a-value)).
- A merged dict is no longer uniformly root-anchored: `${.x}` is preserved through `merge()` and `dump_file()` on purpose, so a dumped fragment stays position-independent, and so is `${::['web-1']}`, which no plain path spells ([expressions](expressions/reference-anchoring.md#a-relative-reference-is-never-serialized-as-an-absolute-path)).
- A bare reference in a file mounted under a root key that is no identifier is written `${::['web-1'].p}`, the one spelling of that path.
  Dumped and mounted again under another key, that `::` still names the configuration root, so the dump does not re-anchor the way one holding `${db.p}` does ([expressions](expressions/reference-anchoring.md#a-document-is-prefixed-once-by-its-whole-mount-path)).
- A key Python would normalize as a name (`ﬁle`, `ｘ`) is read only through a subscript, `${svc['ﬁle']}` or `${::['ﬁle']}`: written as a name, `${ﬁle}` or `${svc.ﬁle}`, it is refused ([expressions](expressions/values-and-references.md#spelling-a-path)).
- A dict holding both a key `'0'` and a key equal to `0` (an integer, `False`, `0.0`) answers no reference spelling that segment: `${m[0]}`, `${m['0']}` and `${key(m[0])}` are refused as ambiguous ([expressions](expressions/values-and-references.md#spelling-a-path)).
- A registered leaf written as a dict under its class key is indexed as that dict: `${pair[0]}` misses on `{class: pkg.Pair, a: 1, b: 2}`, while the same leaf written `"1,2"` reads its object's `pair[0]` ([expressions](expressions/values-and-references.md#a-tagged-leaf-reads-as-the-leaf-it-builds)).
  The text spelling has the converse gap: `${pair.a}` reads the tagged dict's field and misses on `"1,2"`, since a dot off a leaf is its subscript, never an attribute.
- A reference to a whole node substitutes that node's *value*, so each referencing site is constructed separately: two fields referring to one struct hold equal, non-identical objects.
  There is no way to share one instance ([expressions](expressions/values-and-references.md#referencing-a-whole-subtree)).
- In a `resolve()`d dict those paths do alias one sub-dict, so mutating it in place reaches every site that referenced it, and a part no expression is written in is the caller's own, so mutating it reaches the dict `resolve()` was handed ([expressions](expressions/resolution.md#resolution-copies-only-what-it-writes)); a part holding text that spells `${...}` is the exception, copied where it is escaped ([design decisions](design-decisions/a-configuration-dict-is-spelled-for-resolution.md#a-configuration-dict-is-spelled-for-resolution)).
  Inspect and dump the resolved dict; do not edit it.
- An expression may not read a node that holds it, even through a function that would not need its own value: inside `svc`, `${len(svc)}` and `${svc[k]}` are cycles.
  The dependency graph is built from syntax and cannot see what a function reads or which key `k` names ([expressions](expressions/resolution.md#a-reference-reads-everything-its-path-reaches)).

## Nesting

- A configuration nests at most 64 levels from its root, a mount path, a flag's or a variable's path and the position a JSON value lands at included.
  Deeper data is refused on every channel, by `build()`, `from_dict()`, `resolve()` and `dump()`, whatever the stack it is loaded from; the bound is fixed and no keyword lifts it ([design decisions](design-decisions/a-configuration-nests-at-most-64-levels.md#a-configuration-nests-at-most-64-levels), BUG-248).
- A configuration copies at most 100 000 positions: a YAML alias or merge key, a location read again, a reference and a part a caller's data shares copy what they name past its first occurrence, and the copy past the bound is refused on every channel; what an author writes is never counted, and no keyword lifts the bound ([design decisions](design-decisions/a-configuration-copies-at-most-100000-positions.md#a-configuration-copies-at-most-100-000-positions), BUG-259).
  A location is read once per configuration, so a document that changes while one `load()` reads it is read as it first was.
- A value that holds itself, a YAML anchor holding its own alias or a Python dict or instance containing itself, is refused; a part shared by several positions is not ([design decisions](design-decisions/a-configuration-nests-at-most-64-levels.md#a-value-that-holds-itself-is-refused-as-one)).
- A type alias whose union holds the alias itself (`type A = B | int`, `type B = A | str`) is refused, as mypy and pyright refuse it; an alias recurring below a collection (`type Json = int | list[Json]`) is read ([types](types/introspection.md#a-union-is-read-flat)).

## Collections

- A whole value and a deeper key for the same field resolve last-write-wins, and the loser goes quietly.
  Only a `Callable` field's bare string survives the pair, being the shorthand for `{bind: …}`; at a union like `dict[str, str] | str`, where a scalar is legitimate but abbreviates nothing, `--d oops --d.c x` keeps only the subkey ([design decisions](design-decisions/whole-value-then-subkey.md#a-whole-value-followed-by-a-subkey-opens-rather-than-collides)).
- List deletion and negative indices need a base list to apply to: they are patches, and a patch has nothing to bite on in an empty document.
- A key delete that meets nothing in any layer, the defaults included, deletes nothing and says nothing: a misspelled `--data.kye-` is not refused below a dict, as it is not over a dict that lacks the key, and a delete below a `default_factory` default, which is no base yet, leaves that default whole ([design decisions](design-decisions/a-field-default-is-the-base-layer.md#a-delete-meets-the-defaults-last)).
- Index-keyed lists must be gap-free, unless the element type is Optional — a gap would otherwise have to invent an element of an unknown type.
- A lone `[`-led token is a list's whole value, so argv writes the item `[a b]` of a `list[str]` only appended (`--tags+ '[a b]'`), beside another token or inside an array (`--tags '["[a b]"]'`): `--tags '[a b]'` is refused as no JSON ([design decisions](design-decisions/text-that-is-no-json-is-refused-where-the-type-reads-nothing-else.md#what-it-costs)).
- On a node no type describes (an `Any`, a callable's spec, a union whose list and dict variants both take the segment), argv and the environment read a delete of a segment spelling an index as an index delete: `--a.1-` cannot delete the key `1` of an `Any` holding a dict, where a file's `a: {"1": {__unset__: true}}` can ([design decisions](design-decisions/an-argv-delete-is-shaped-by-the-type.md#what-it-costs)).
- The [reserved keys](config-files/reserved-keys.md#reserved-file-only-keys) (`__include__`, `__cast__`, `__value__`, `__root__`, the node delete `__unset__`, and the list ops `__append__`, `__delete__`, `__delete_after__`, `__base__`) are no data key anywhere: a file reads one as its own, and a flag, a variable, a mount point or a JSON value naming one is refused.
  A field or a dict key spelled like one cannot be set, and `dump()` refuses to write such a dict key.
- A configuration file cannot order two ops on one key within one dict: it spells an op in the value, and YAML, TOML and JSON hold a key once, so `{xs: [1], xs+: [2]}` or a delete written after an append has no spelling.
  The ops of one value apply in a fixed order, the node delete first ([design decisions](design-decisions/a-file-spells-an-op-in-its-value.md#what-it-costs)); two files, or argv, order them.
- A file deletes a list's index with `__delete__: [N]` only: a bare `"N": {__unset__: true}` under a list is refused, as a delete is wherever it would delete nothing, a list item and a document root included ([design decisions](design-decisions/a-file-spells-an-op-in-its-value.md#where-a-delete-has-no-meaning)).
- `build()` reads a merged dict, not a file's: the list ops and the node delete a parsed file spells by name apply only once `merge()` has read the file.
  A merged dict saved with `dump_file` is read back through `merge(files=[saved])` ([design decisions](design-decisions/merge-ops-are-markers-no-channel-types.md#merge-ops-are-markers-no-channel-types)).
- A dict keyed by classes (`dict[type[X], V]`) is set whole on argv and in the environment, `--w '{"pkg.Text": …}'`: a flag or a variable naming one of its keys, `--w.pkg.Text`, is refused, since argv splits the key's dotted path and the environment lowercases it ([design decisions](design-decisions/a-dict-keyed-by-classes-is-set-whole.md#what-it-costs)).
- A construction error names a dict key that is no plain name ambiguously: the key `a.b` reads as nesting (`d.a.b`) and the key `x[0]` as an index (`d.x[0]`).
  The path is held exactly, as segments, so a missing field's remedy still names the right flag ([types](types/construction.md#a-construction-path-is-a-sequence-of-segments)).

## Field defaults

A field default is the layer below every source only where the class declares it as a value ([design decisions](design-decisions/a-field-default-is-the-base-layer.md#tier-1-defaults-read-without-running-code)):

- A `default_factory` is never called to be laid, so a list, dict or set default is no base: a `list[int]` defaulting to `[0]` with `--xs+ 1` builds `[1]`, and `${xs}` misses (tier 2).
- A struct instance default is not laid, nor its fields: `${sub.a}` misses under `sub: Sub = field(default_factory=Sub)` unless a source names `sub` (tier 3).
- A default of a leaf type confarg has no registration for (`complex`, `ZoneInfo`) is not laid.
- Below a tag that is an expression, or a struct with subclasses and no tag, no default is laid: which class's defaults apply is not known before construction.
- Below a union whose struct variants share the keys a value gives, where a value telling them apart by its type holds an expression, no default is laid either: `--v.x ${k}` under `v: IntX | StrX` builds `IntX`, but `${v.n}` beside it misses; the class key, `--v.class …IntX`, lays its defaults ([design decisions](design-decisions/a-field-default-is-the-base-layer.md#tier-1-defaults-read-without-running-code)).
- An expression that produces a patch dict replaces the default rather than patching it: the defaults are combined with the data before expressions resolve.

## Casts

- A cast is admitted only where the field's type holds its named type, so it cannot disambiguate a `Literal`'s stealing: `Literal["16", 16]` reads the token `"16"` as `16`, and `--u.str 16` is refused for naming a type the field does not hold — a type-level rule cannot promise the coerced value stays a member ([design decisions](design-decisions/a-cast-names-a-type-the-field-holds.md#a-cast-names-a-type-the-field-holds)).
- A cast names only a scalar or a registered leaf, so a container an `Any` variant holds cannot be pinned: `S | Any` holding the dict `{a: 1}` dumps it bare with a `ConfargWarning`, and it reads back as `S(a=1)` ([stealing rule](types/stealing-rule.md#casting-a-stolen-leaf)).

## CLI front-ends

- A multi-token flag is spelled per framework: space-separated for vanilla/argparse/cyclopts, repeated for click/typer/cyclopts ([CLI adapters](cli-adapters/list-syntax-divergence.md#list-syntax-divergence)).
  The `--<config_flag>` flag is spelled the same way, so its multi-file run declines on click and typer and repetition is the spelling to use there ([CLI parsing](cli-parsing/config-file-flags.md#config-file-flags)).
  Only the spelling diverges: repeating such a flag accumulates in every front-end, and a bare `--<list>` clears the collection in every front-end ([CLI adapters](cli-adapters/a-flag-that-stands-bare.md#a-flag-that-stands-bare)).
- Vanilla `load()` has no end-of-options separator: a bare `--` is a stray token there; `load_known()` stops reading at it and hands it back ([reading beside a host](cli-parsing/reading-beside-a-host.md#what-is-settled)).
  On the adapters it is the host framework's, which gives what follows it to the application's positionals, so confarg reads no flag after it ([CLI adapters](cli-adapters/model.md#the-hosts---)).
  A value that starts with `--` is written `--key=--value`, the form every front-end honors ([design decisions](design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value)); on click and typer, `--host --` binds `--` to `--host`, and confarg, whose reading stops at the `--`, refuses the command line.
  argparse and cyclopts also refuse most values that start with a single dash in the space form (`--host -x`), each by its own option-like rule, so `--host=-x` is the portable spelling there too; a negative number such as `--port -5` works everywhere ([design decisions](design-decisions/equals-escapes-a-dashed-value.md#a-single-dash-value-is-the-backends-to-read)).
- A fixed-arity flag (`tuple[X, Y]`, namedtuple) takes one whole-value token — `--pair '[13, 42]'`, `--pair '{"x": 13}'` — everywhere except click and typer, whose options cannot vary their token count at parse time.
  They keep `--pair 13 42`, which is the spelling a CLI user reaches for, and decline the JSON one ([CLI adapters](cli-adapters/whole-value-flags.md#whole-value-flags)).
  Use a config file, an environment variable or the per-field flags (`--pair.x 13`) to set it whole under those two.
- The adapters read the CLI channel off the `argv` passed to `merge_*` / `from_*`, so it must be the list the framework parsed: `parser.parse_args(custom)` or `CliRunner().invoke(cmd, custom)` needs `argv=custom` too, since the default is `sys.argv[1:]`.
  A confarg flag the parse result holds and that argv does not spell raises `ConfargError`; a mismatch the parse result cannot show (argv spelling *more* than the framework parsed) is read as typed ([CLI adapters](cli-adapters/model.md#argv-is-the-only-writer)).
- The adapters shape nothing in the framework's parse result beyond accepting the flags argv spells: the values it holds are never read, so a host application reading the framework's own result sees the framework's native semantics.
  Under argparse a repeated multi-token flag (`--tags x --tags y`) leaves only the last occurrence in the Namespace, while the merge accumulates both ([CLI adapters](cli-adapters/model.md#argv-is-the-only-writer)).
- A flag the adapters register and vanilla refuses (BUG-113) passes the framework's parse and is refused at merge, with vanilla's error, rather than at parse time with the framework's ([CLI adapters](cli-adapters/model.md#argv-is-the-only-writer)).
- Input a host framework refuses by itself is refused in its words, by its exit or its exception, and in its order, where vanilla raises `ConfargError`.
  That covers a bare one-token flag (`--host`), a `Literal` or `Enum` flag given a value outside its domain, which vanilla's `merge()` keeps for `build()` to refuse, which of two refusals in one argv is named, and whether `--help` beside a refused flag shows help ([design decisions](design-decisions/front-ends-converge-in-three-layers.md#spelling-and-refusal)).
- On click and typer a host option that misses its value takes the next token whatever it is, a confarg flag included: `--name --host y` gives `--host` to `--name`, and confarg still reads `--host y`.
  Taking a bare `--` (`--name -- --host y`), it makes click read the flags after the `--` as options, where confarg reads none: that command line is refused.
  `--name=--host` is the spelling when the value is meant ([design decisions](design-decisions/front-ends-converge-in-three-layers.md#meaning)).
- An adapter types its flags by the sources `populate_*` read when the parser, the command or the app was built, `files=` and the environment included, so those go to `populate_*`; `merge_*` / `from_*` reuse them and refuse a different one.
  The environment is read again at the merge: a program that changes a variable naming a class in between types argv by one class and builds it by another ([design decisions](design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters)).
- An argparse `Namespace` from a parser `populate_parser` filled carries one confarg key, `__confarg_registration__` (two under a `cli_prefix`), which a host spreading `**vars(ns)` drops ([design decisions](design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters)).
- A parser, a command or an app holds one confarg target: `populate_*` refuses a second one, since the record the merge reads is one per holder, and the second target's would replace the first's (BUG-273).
  Two configuration sections go in one dataclass holding a field of each type, which also lets an expression in one read the other; separate environment prefixes per section are out of reach (FEAT-56).
- The typer adapter needs `typer>=0.29` and reads two of its private modules (`typer._coercion`, `typer._click`): the function building an option's type descriptor and the context classes have no public spelling since typer forked click, so a typer release that moves them breaks the adapter rather than degrading it ([CLI adapters](cli-adapters/clicklike-seam.md#the-clicklike-seam)).
- `load_known()` and `merge_known()` register nothing, so the host's `--help` lists none of their flags and the shell completes none; a list flag or the config flag takes the host's positionals after it (`--cfg.tags a b a.txt`, `--cfg.config prod.yaml build`), and a host option whose value looks like a confarg flag needs the `=` form ([reading beside a host](cli-parsing/reading-beside-a-host.md#what-is-settled)).
- A registered leaf as the *root*, alone or in a union with structs (`A | uuid.UUID`), has no whole-value CLI spelling: the bare `--<cli_prefix> VALUE` form is refused — it names no field, and the root `.json` cast requires a JSON object there ([CLI parsing](cli-parsing/cli-prefix.md#cli_prefix)).
  It is spelled through its tag instead (`--<cli_prefix>.class uuid.UUID --<cli_prefix>.hex …`), or supplied by the file and environment channels.
- A `MissingFieldError` names the flag under the `cli_prefix` only when `load()` or an adapter's `from_*` built the object: `build()` is never given the prefix, so called directly, even on what `merge(cli_prefix="app")` returned, it offers `--port` where the CLI accepts `--app.port` ([types](types/construction.md#a-missing-fields-remedy-is-spelled-as-the-cli-spells-it)).
- On a type that holds itself (`child: Node | None`), `--help` lists the field's own flags (`--child`, `--config.child`) and not its members': `--child.a` and every deeper flag are accepted when typed, and shown nowhere ([design decisions](design-decisions/a-node-already-on-the-path-is-not-entered.md#a-node-already-on-the-path-is-not-entered)).
- A whole JSON list on argv is not read for the flags its items open: `--items '[{"f": "m.greet"}]'` lists no `--items.0.f.args.times` and imports no class an item's class key names, where the same list in a `--config` file does, since the scans ahead of the loop decode a `{`-led value alone; the flags below are accepted when typed, on every front-end ([static and dynamic flags](cli-adapters/static-and-dynamic-flags.md#static-and-dynamic-flags), BUG-363).
- What confarg writes into a flag's help is escaped for the help format read at registration: cyclopts' `help_format` on the app `populate_app` is given (cyclopts' Markdown default when it has none), typer's `rich_markup_mode` on the command `populate_command` is given. cyclopts resolves the format when it renders, through the app stack, so a format set only on a parent app, or set after `populate_app`, is not seen: under a parent's `help_format="plaintext"`, a default's repr prints with the backslashes escaped for Markdown (`'\*.py'`).
  Set the format on the app confarg populates ([CLI adapters](cli-adapters/framework-specifics.md#help-text-is-format-neutral)).

## Subclasses

- `--help` lists a subclass's flags only once something has imported it: naming the class is what makes it visible, and nothing names it on a bare `--help` ([design decisions](design-decisions/a-named-tag-is-imported-before-registration.md#a-named-tag-is-imported-before-registration)).
  Import the plugin module, or name the class earlier on the same command line.
- A configuration whose discriminator is spelled otherwise, such as mmdet's `{type: ResNet, depth: 50}`, is not read as it stands: the class key is always `class`, so the caller renames the key, and spells the class's dotted path, before `build()` or `from_dict()`, as a Hydra user does to reach `_target_` ([design decision](design-decisions/the-class-key-is-class.md#the-class-key-is-class)).
- A union holding one generic class parameterized apiece (`Box[int] | Box[str]`) tells its variants apart by the value alone: untagged, a value both take (`--u.item 3`) is ambiguous, and a tag naming the class builds the first binding that takes the value, in declaration order, so `Box[str]` cannot be given the token `3` on argv ([types](types/introspection.md#a-tag-binds-the-class-it-names-through-its-bases)).
- A value an earlier variant of a union finds ambiguous cannot reach a later one that would hold it: `list[Cat | Dog] | list[dict[str, str]]` refuses a list of dicts as ambiguous, though the dict variant takes it, and `dump()` warns that such a list will not read back.
  Declare the variant that should win first, or tag the items ([types](types/construction.md#an-ambiguity-met-inside-a-variant-ends-the-walk)); no spelling selects the dict variant itself yet ([FEAT-62](../todo/features/FEAT-62-a-cast-selects-a-collection-variant-of-a-union.md)).
- Where declaration order breaks a tie (two `Enum`s of one rank sharing a value, the struct fallback, a tag's first binding), a union inside a subscript typing caches (`Optional[...]`, `Annotated[...]`, a generic class) follows the order of the first equal spelling the process created: `Optional[Union[Paint, Color]]` reads `'red'` as `Color.RED` once any annotation wrote `Optional[Union[Color, Paint]]` ([types](types/introspection.md#a-unions-order-is-the-one-typing-hands-back)).
- A tag names a class, not its arguments: under `Any` or a bare generic field, a tagged generic class reads its parameters' defaults, else `Any` ([types](types/introspection.md#a-tag-binds-the-class-it-names-through-its-bases)).
- A class key at a TypedDict field names that TypedDict alone: a TypedDict extending it (`class Sub(Base)`) is refused there, though a type checker accepts it, since the dict it builds carries no class to dump back ([design decisions](design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-class-key-names-the-typeddict-itself)).

## Protocols

These bound [a class conforms to a Protocol by its members](design-decisions/a-class-conforms-to-a-protocol-by-its-members.md#a-class-conforms-to-a-protocol-by-its-members).

- A Protocol field takes a class its class key names, never a plain value: `ratio: SupportsFloat` refuses `--ratio 3.5` (FEAT-59), and a conforming value that is no struct, a `str` under a Protocol declaring `upper`, dumps with a warning that it will not read back.
- Annotations are not compared: a method whose parameter or return types differ from the Protocol's is accepted when its call shape fits, a false acceptance the type checker catches.
- A method is accepted where a data member is declared, since a data member is checked by `hasattr` alone.
- A coroutine function where a plain method is declared, or the reverse, is accepted, its call shape being the same, where ty and mypy refuse it.
- A `type[P]` field, a key of `dict[type[P], V]` and a bare class path under `Callable[..., P]` check methods only: there is no instance whose data members could be checked.
- A method member stored on the instance (`self.greet = …`) is refused, where mypy accepts it and ty refuses it.
- A stub inherited from a Protocol whose source cannot be read (a class made with `exec`, an `.pyc`-only module) counts as an implementation.
- `--help` lists a structural implementer's flags only once the configuration names it at that field: inheriting nothing, it is listed by no scan of subclasses.
- A tag naming a class two Protocol variants of a union admit is refused as ambiguous (`Reader | Writer` holding `{class: pkg.Buffer}`, Buffer implementing both), until [BUG-300](../todo/bugs/BUG-300-a-tag-matching-variants-of-two-classes-is-refused-as-ambiguous.md).

## TypedDicts

- A TypedDict reads closed: a key it does not declare is refused, and `extra_items` (PEP 728) is not read (FEAT-72) ([design decisions](design-decisions/a-typeddict-is-a-struct-of-its-keys.md#not-read-yet)).
- A TypedDict declaring a key that is no Python name or is a keyword (`class`, `Content-Type`, `x.y`, only its functional form can) is refused wherever it is read ([design decisions](design-decisions/a-typeddict-is-a-struct-of-its-keys.md#a-key-is-a-python-name)).

## Callables and serialization

- A Callable field checks how its value can be called, never the types: `def f(x: str)` is taken by `Callable[[int], int]`, which a type checker refuses ([callables](callables.md#a-callable-is-checked-by-its-call-shape)).
- An instance method is recognized only when its path names the class that holds it: a module-level alias of a method (`m = C.m`, named as `pkg.m`) is a plain function, used unbound ([callables](callables.md#auto-binding)).
  A callable confarg did not build may not be serializable at all ([callables](callables.md#round-trip)).
- A callable or a class two public names hold as one object is dumped under the one that names it on every platform: on Windows `ntpath.join` is `os.path.join` and `getpass.win_getpass` is `getpass.getpass`, so a `ntpath.join` or a `getpass.win_getpass` dumped there reads elsewhere as that platform's `os.path.join` or `getpass.getpass` ([dotted imports](types/dotted-imports.md#a-path-names-the-module-that-publishes-the-object)).
- A C static method (`str.maketrans`, `bytes.maketrans`, `bytearray.maketrans`) loads from its path but dumps only from Python 3.15, which gives it a `__module__`; a C method bound to an instance (`"abc".upper`) never dumps, since no spec builds it ([dotted imports](types/dotted-imports.md#a-c-types-method-is-named-through-its-class)).
- Where the merge cannot type a node — a key the type does not declare, a tag, a class or a target that does not import, or a merge with no target, such as `_load_file` on its own — a class key or a `call` key replaces what lower layers set there by key alone, even where the data meant it as data, and a bare string below a refining dict is replaced rather than opened ([design decision](design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines)).
- Restating an opener, in a higher layer or later in one source, drops the arguments given for the first, even for the same target: `{bind: f}` over `{bind: f, args: {a: 1}}` is `f` alone, and so is `--fn.bind f --fn.args.a 1 --fn.bind f`.
  Beside a struct variant owning the opener's name (`Callable | Hook`, `Hook` having a field `bind`), the key is taken as the struct's: restating it in a higher layer keeps the arguments, and `--help` lists none of them, though a typed `--h.args.y` is accepted ([design decision](design-decisions/a-callable-beside-another-variant-reads-its-spec.md#a-struct-owning-the-openers-key-is-tried-first-not-alone)).
  A layer or a flag refines a spec by writing its `args` only ([design decision](design-decisions/the-type-decides-replace-or-refine.md#the-type-decides-whether-a-value-replaces-or-refines)).
- Every `Any` field, and every value nested in what one holds, lets a file, an environment variable or a flag build any importable class with `class:` and call any importable function with `call:`, as a `call:` already can on any field that takes a typed call.
  A configuration source that is not trusted must not reach a field typed `Any` ([design decision](design-decisions/an-any-node-reads-every-opener.md)).
- A dict a program puts in an `Any` field with a `class`, `classfn`, `bind` or `call` key cannot be loaded back as that dict: it reads back as the spec it spells, and `dump()` warns when it writes one.
  An object no spec rebuilds, such as a `Path`, an `Enum` member, a `datetime`, a tuple or a closure, is written untyped with a `ConfargWarning` ([serialization](types/serialization.md#an-any-node-dumps-the-spec-that-rebuilds-it)).
- A plain class dumps its constructor's parameters only: what an instance holds beyond them, a `Queue`'s items or a set `Event`'s flag, is not written and not warned about, and the dump reads back as a fresh instance; a class taking nothing dumps as `{}` ([design decision](design-decisions/the-object-dump-writes-state.md#a-plain-class-dumps-the-parameters-it-holds)).
- A class taking nothing whose instances hold C storage, a `threading.Lock`, a `re.Pattern` or an `Exception` subclass whose `__init__` takes nothing, is no struct: `{}` and `{class: threading.Lock}` build nothing, where `{call: threading.Lock}` and a lock in a caller's data build a lock field ([design decision](design-decisions/a-structs-members-are-its-constructors-parameters.md#a-class-taking-nothing-that-holds-c-storage-is-no-struct)).
- A `datetime` keeps its UTC offset through a dump, not its zone: one built with a `ZoneInfo` reads back with a fixed `timezone` of the same offset, equal to it but no longer following the zone's daylight-saving rules, and a `timezone` reads back without the name it was given ([design decisions](design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-timezone-is-an-iso-8601-offset)).
- `zoneinfo.ZoneInfo` is no built-in leaf, whether a zone exists depending on the host's time zone database ([design decisions](design-decisions/the-date-and-time-types-are-built-in-leaves.md#the-date-and-time-types-are-built-in-leaves)).
- An unquoted YAML `1e12` is text, as YAML 1.1 reads it, so a `float` refuses it: write `1.0e+12` ([design decisions](design-decisions/a-resolved-number-has-its-fields-type.md#yamls-1e12-is-text)).
- A `time` field takes no number and a `timedelta` field none either, so YAML's unquoted `10:20` and `1:30:00`, which YAML 1.1 reads as the base-60 numbers 620 and 5400, are refused: a time is quoted, a duration written in ISO 8601 (`PT1H30M`); the refusal says so ([design decisions](design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-number-is-no-time-and-no-duration)).
- A `timezone` field reads a lowercase `z`, but a `datetime`'s text does not end with one: `datetime.fromisoformat` refuses `2021-02-03T10:00z`, and confarg reads that text as Python does ([design decisions](design-decisions/the-date-and-time-types-are-built-in-leaves.md#the-text-each-type-reads)).
- Digits finer than a microsecond are truncated in a `date`, `datetime` or `time`, as `fromisoformat` truncates them, and rounded half-even in a duration, as `timedelta` rounds them ([design decisions](design-decisions/the-date-and-time-types-are-built-in-leaves.md#a-duration-is-iso-8601-text)).
- On the command line the opener comes first: a key below a Callable or an `Any` written before the opener that names its class is an untyped token, so `--f.parts a b --f.class pkg.Joiner` refuses `b` where `--f.class pkg.Joiner --f.parts a b` takes the run, and a lower layer's class does not type it either.
  Below a node naming no class at all, every key takes one token ([a node types its keys by the class it names](design-decisions/a-node-types-its-keys-by-the-class-it-names.md#which-naming-types-a-key)).
- `--help` lists a nested spec's arguments (`--f.inner.factor` below `Wrap`'s Callable argument) only once argv spells its opener; a flag below it is accepted whenever typed ([callables](callables.md#cli)).
- A `call:` on a field whose struct has a member named `args` holds its arguments as files and the environment write them, but the CLI cannot spell them: `--n.args.<p>` reaches the member ([design decision](design-decisions/a-computations-arguments-nest-under-args.md#a-computations-arguments-nest-under-args)).
  A typed call at the root is spelled in files only ([callables](callables.md#cli)).
- A partial built in code with a later positional-or-keyword parameter bound by keyword behind one bound by position, `partial(g, 3, factor=2)`, dumps as `{v: 3, factor: 2}` and reads back as `partial(g, 3, 2)`: every call computes the same value, except one that passes `factor` again by keyword ([callables](callables.md#arguments-go-by-position-where-they-can)).
- A constructor parameter named `classfn` cannot be filled beside a `class:` or `classfn:` opener, since two object openers are refused; it is reached under the `args` of a `call:` or a `bind:` of the class ([callables](callables.md#an-openers-word-is-never-an-argument)).
- The flags a nested target spec's outer arguments take are described only when the nested spec yields a callable with a signature: a `call:` yields whatever its target returns, so `--f.args.<p>` beside `--f.call.call` is accepted with a generic help line ([callables](callables.md#cli)).
- `dump()` writes a dataclass as the fields it stores, so a dataclass with an `init=False` field dumps as a file that does not load back as it stands (`Unknown field(s) ['derived']`), and one with an `InitVar` that has no default as one that misses it; a defaulted `InitVar` reloads with its default ([the object dump is forensic](design-decisions/the-object-dump-writes-state.md#the-object-dump-is-forensic)).
- A descriptor-typed field dumps what `__get__` gives, which reads back only where `__set__` takes it: a handle-only `__set__(value: str)` holding the object it looked up dumps the object, which the field refuses on read-back ([types](types/introspection.md#a-descriptor-typed-field-takes-what-its-__set__-takes)).
- A descriptor-typed field whose descriptor defines `__set__` and no `__get__` loads, but does not dump: the attribute reads back the descriptor, not what `__set__` stored, so `dump()` refuses it, naming the missing `__get__` ([types](types/introspection.md#a-descriptor-typed-field-takes-what-its-__set__-takes)).
- `dump()` writes a value its declared type does not hold, `None` in a field that lists no `None` included, by its runtime type with a `ConfargWarning`, and that dump does not load back as it stands ([serialization](types/serialization.md#a-value-its-type-does-not-hold-dumps-as-an-any-node-holds-it)).
  No artifact replays such a run exactly yet: the resolved dict keeps each `call:` and leaves out the defaults nothing touched (FEAT-48).
- A plain class is dumped as its constructor's parameters, so it must hold each one as a same-named attribute, slot or property — confarg reads attributes, it does not replay constructor calls; a plain class attribute spelled like a parameter is not one the instance holds, and is refused ([a plain class dumps the parameters it holds](design-decisions/the-object-dump-writes-state.md#a-plain-class-dumps-the-parameters-it-holds)).
  How a class dumps cannot be registered yet (FEAT-49).
- A subclass whose own `__init__` forwards `**kwargs` to its parent is set through a `kwargs` dict, untyped, not through the parent's members, and an undecorated subclass of a dataclass dumps its parent's fields alone (FEAT-50, [a dataclass is read by its `__init__`](design-decisions/a-structs-members-are-its-constructors-parameters.md#a-dataclass-is-read-by-its-__init__)).
- A `*args` annotated with PEP 646's unpacked tuple, `*xs: *tuple[int, str]` or `Unpack[tuple[int, str]]`, is read as a list of the unpacked tuple, so construction refuses every value it is given; annotate the element instead, `*xs: int | str`, as pydantic's `validate_call` refuses the annotation outright ([a variadic parameter is a member named by it](design-decisions/a-variadic-parameter-is-a-member-named-by-it.md#an-unpacked-typeddict-is-the-member)).
- A class whose constructor signature does not read, as `zoneinfo.ZoneInfo`'s, or which is built by a `__new__` written in C, as `hashlib.blake2b` or a subclass of `Decimal` or `date` ([which signature is read](design-decisions/a-structs-members-are-its-constructors-parameters.md#a-class-built-by-a-c-__new__-reads-no-signature)), is an unsupported leaf until registered: construction refuses every value but an instance of it, which no channel spells, and `dump()` refuses to write one ([types](types/serialization.md#an-unsupported-leaf-is-refused-both-ways)).
- No channel spells a `bytes` value: a `bytes` field is an unsupported leaf, which takes only a `bytes` instance from a caller's data or a call's value, and a `bytes` member of a `Literal` reads as nothing, so `Literal[b"ab", "cd"]` takes only `"cd"` and `dump()` refuses to write `b"ab"` ([design decisions](design-decisions/a-literal-member-is-what-pep-586-allows.md#a-literal-member-is-what-pep-586-allows)).
- A class implementing a collection ABC without subclassing a builtin (`deque`, `UserDict`, `ChainMap`) is not read as a collection ([FEAT-53](../todo/features/FEAT-53-a-collections-abc-implementer-reads-as-a-struct.md)).
- A builtin's subclass takes no cast: `--port.int 80` on a `Port(int)` field would pin a plain `int`, which the annotation does not hold, and a constructor's parameters other than the value (a dict subclass's `strict`) are no key a configuration sets, unless the class is registered ([design decisions](design-decisions/a-builtins-subclass-is-that-builtin.md#a-subclass-is-built-by-its-constructor)).
- TOML has no null: `dump_file()` refuses a `None` to a TOML file, naming its path, and a configuration holding one is dumped to YAML or JSON ([FEAT-54](../todo/features/FEAT-54-a-toml-file-spells-a-none.md)).
- A JSON dump writes an infinite or a NaN float as `Infinity` or `NaN`, and a TOML dump an integer past 64 bits, as Python's writers do: confarg reads such a file back, another parser may refuse it ([design decisions](design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-written-file-holds-what-its-reader-reads-back)).
- A TOML or a JSON file writes a dict key that is no string as its text, so under an `Any` `{1: 5}` reads back as `{'1': 5}`, which `dump()` warns of ([serialization](types/serialization.md#a-key-that-does-not-read-back-is-written-with-a-warning)); two keys spelled alike, `1` and `'1'`, and a key with no text, a tuple, are written by no format but YAML, which writes no tuple key either ([design decisions](design-decisions/a-written-file-holds-what-its-reader-reads-back.md#a-key-is-written-as-the-text-it-is-met-by)).
- A union's unsupported branch is skipped: `bytes | int` reads an int, takes a `bytes` instance, and refuses every other value, naming `bytes` ([design decisions](design-decisions/a-literal-member-is-what-pep-586-allows.md#an-unsupported-branch-is-skipped-and-named)).
- A `call:` result is dumped from the object as the value it produced, never as the call ([design decision](design-decisions/the-object-dump-writes-state.md#the-object-dump-writes-state)).
  A result that no configuration spells, such as a closure, a lambda or an instance whose fields cannot be read, cannot be dumped from the object.
  The merged dict keeps the call, and `dump_file()` writes it as written.
- A callable instance and a bound method's owner dump as a plain class does, their constructor parameters read off the same-named attributes: one that stores a parameter transformed dumps the transformed value, which the constructor transforms again on read-back, and one that keeps it under another name cannot be dumped from the object ([callables](callables.md#an-object-dumps-the-state-it-holds)).
- An expression cannot read a `call:` result: expressions resolve before construction ([expressions](expressions/resolution.md#calls-and-expressions-share-one-graph)).
  For the same reason `${…}` in a call's value is the text it is, where in a caller's `build()` data it resolves ([design decision](design-decisions/a-calls-value-is-read-by-construction.md#-in-a-calls-value-is-text)).
  And a registered leaf spelled by its class key and fields reads as its dict, not as the leaf, when a `call:` or a `bind:` sits anywhere below the tag ([a tagged leaf reads as the leaf it builds](expressions/values-and-references.md#a-tagged-leaf-reads-as-the-leaf-it-builds)).
- A reference cannot read inside a built instance a caller's `build()` data holds: `${a.x}` beside `a: Model(1)` is refused, `cannot traverse into Model` ([design decision](design-decisions/a-calls-value-is-read-by-construction.md#construction-takes-a-built-instance-of-what-its-node-names)).
- A struct instance in a caller's data or a call's value is taken as it is: a non-generic class's members are not read again, so `Model(x='a')` stays in a `Model` field; a generic one's are checked against their bound types.
  A container a call returns is copied, its items shared with the function's.
- A call's value is trusted as a configuration file is: a tag or an opener it holds is read, so a function returning data it did not build can name a class to build or a function to call ([design decision](design-decisions/a-calls-value-is-read-by-construction.md#a-calls-value-is-configuration-written-in-its-place)).
- Attribute docstrings used as `--help` text require the class source, which is unavailable for dynamically created classes ([CLI adapters](cli-adapters/flag-model.md#framework-neutral-flag-model)).
- A union leaf `__cast__` cannot name does not round-trip: an unregistered `Enum` beside another `Enum` of its rank that shares its value, a `Literal` holding `Enum` members, a collection variant a fixed-arity sibling takes back.
  `dump()` writes the bare value and warns with the field path ([design decisions](design-decisions/a-stolen-leaf-dumps-with-its-cast.md#a-stolen-leaf-dumps-with-its-cast)).
- In `Callable | str`, a bare builtin name (`help`, `format`, `print`) is the builtin and a typo'd path is the text; a file that means the text writes `{__cast__: str, __value__: …}` ([a Callable beside another variant reads its spec](design-decisions/a-callable-beside-another-variant-reads-its-spec.md#what-it-costs)).
- A dotted string a union tries as a type reference or a Callable imports the module its path names, from any channel: `"json.loads"` in a `type | str` field imports `json` before the type variant refuses a function.
  A bare word imports nothing ([dotted imports](types/dotted-imports.md#a-bare-word-is-never-imported)).
  A file that means the text writes `{__cast__: str, __value__: …}`.

## Checking a configuration

These bound [no constructor runs before every error is found](design-decisions/no-constructor-runs-before-every-error-is-found.md#what-the-dry-pass-cannot-see).

- `check()` and the first pass of `build()` call no constructor, so what a constructor, a `__post_init__` or a `call:` target refuses is found only by `build()`, one such refusal at a time, after every other error is fixed.
- A `call:`'s value is unknown until the call is made: what construction reads below it, and the arguments of a target it computes, are checked by `build()` alone, and stop it at the first error.
- A builtin's subclass holding a struct (`class Plugins(list[Plugin])`) is called by `build()` alone, since `check()` builds none of its items; one holding no object, as a registered coercer, runs in the first pass, before every error is found.
- Expressions resolve before construction and stop at their first error: an expression that does not resolve hides the errors in the rest of the configuration.

## Untyped documents

- **An override needs a target.**
  `merge(dict, files=[...])` composes files with no type, but an argv path over a bare `dict` root is refused and a variable below it ignored with a warning; below an `Any` field a leaf is read as text and a misspelled path adds a key ([design decisions](design-decisions/no-untyped-rewriter.md#no-untyped-rewriter)).
- **`dump_file()` keeps no comment or quoting of the files it was composed from**, and writes YAML keys sorted.

## Remote sources

- **Nothing is cached across configurations.**
  Within one, a location is read once, its document kept in what the configuration has read ([design decisions](design-decisions/a-configuration-copies-at-most-100000-positions.md#what-copies), BUG-259); across calls, a caching handler is three lines through `register_scheme`, which is why no cache is built in.
  `load()` and `merge()` read each location once per run.
  An adapter reads it twice, once when `populate_*` registers the flags and once at the merge, which over the network is two fetches: kept, so a parser merged again reads the files as they are then ([the adapters](design-decisions/a-node-types-its-keys-by-the-class-it-names.md#the-adapters), REF-26).
- **No retries, no timeouts you can configure, no authentication.**
  The built-in `http`/`https` reader is `urlopen` with a fixed timeout; anything more — a proxy, a bearer token, a retry policy — is a handler the application registers over the built-in one.
- **Writing stays local.**
  `dump_file()` takes a filesystem path; there is no scheme registry for output.
- **No content sniffing.**
  The format comes from the location's suffix only, so an extension-less endpoint (`https://h/api/config?env=prod`) cannot be loaded even when it answers with a `Content-Type`.
- **A URL in `files=` must be a `str`.**
  `Path("https://h/x.yaml")` collapses the `//`, so passing a `Path` there cannot work.
- **A relative filename whose first segment holds a colon** (`weird:name.yaml`) reads as a scheme and must be written `./weird:name.yaml` ([config files](config-files/locations-and-schemes.md#locations-and-schemes)).
- **`file://` path translation is platform-dependent**, as `urllib.request.url2pathname` is: on Windows `file:/home/bob/c.yaml` names `\home\bob\c.yaml` on the current drive.
  A `file://` URL with a host other than `localhost` is refused rather than silently reinterpreted.
