# Consuming values from argv

## Token consumption

- `--key=value` is normalized to `--key value`.
  The value half comes back wrapped in `_EqValue`, which is what makes `--key=--value` work: position already proved the token is a value, so no later shape test may take it back ([design decisions](../design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value)).
  The wrapper also makes the normalization idempotent, which the adapters need — `strip_argv_prefix` and the dynamic-flag scans normalize before `_parse_cli` normalizes again.
  Each scan over argv normalizes the argv it is handed, whether or not its caller did, so no caller can hand one argv it reads apart from the loop: the naming scan `_argv_named_nodes`, handed argv split by the loop and unsplit by the registration scans, read an `=`-spelled tag as naming nothing for the latter (REF-125).
  Rejected: normalizing once at each entry and leaving the scans to trust it, which saves splitting a few dozen tokens up to four times per call, at the price of a precondition no `Sequence[str]` signature states (maintainer-chosen, REF-125).
- A flag is `--` followed by a letter or `_`, so `-5` and `--3` are values.
  `_looks_like_flag` is the sole discriminator; the one other reader of `_EqValue` is the adapters' host mode, which never leaves the value half of a confarg flag's `--key=value` to the host as a positional ([argv is the only writer](../cli-adapters/model.md#argv-is-the-only-writer)).
  Every value-consumption site rewraps the token (`_StrToken`, `json.loads`, `Path`), so the marker never reaches a merged dict.
- Values run until the next flag: variable-length collections consume greedily and fixed-length ones consume exactly their arity.
  `_value_run` is the one place that says where a run ends, for every scan that reads or skips one, so a run cannot end in one scan where it goes on in another; its index never moves back, so no scan built on it can loop without end.
  A value-taking flag always needs its value, struct flags included: `--db` with nothing after it is `Missing value for '--db'` ([design decisions](../design-decisions/a-whole-value-flag-needs-its-value.md#a-whole-value-flag-needs-its-value)).
  `_require_value` is the single guard: argv running out and the next token being another flag are one failure, and the fixed-arity branch asks it once per positional token, so a short token run is a missing value rather than a shorter tuple.
  Its usage line spells every position, so it never tells the user who passed one value to pass one value: `--pair <value> <value>` for a `tuple[X, Y]`, and a namedtuple's field names, `--pt <x> <y>` — the names its `--pt.x` sub-flags spell, as argparse spells a tuple metavar (`--pt X Y`); click and argparse name the count instead (`requires 2 arguments`).
  `_usage_shapes` is the one spelling, which the adapters' spec carries as `FlagSpec.usage` for the front-end that refuses a bare occurrence before it parses (BUG-171).
  It spells every missing value, not only a fixed arity's: a type is its shapes, one per variant of a union but `None`, in their order and once each — a fixed arity's positions, `<json>` for a struct or a dict, which only a JSON token fills, as for a `.json` cast, and `<value>` for anything else, a callable and a registered leaf included, whose ordinary spelling is one plain token.
  `ConfargError.missing_value` lays each shape out as a whole invocation, the alternatives `|`-separated as in a git synopsis: `tuple[int, int] | None` reads `Usage: --pair <value> <value>`, `tuple[int, int] | Inner | None` reads `Usage: --u <value> <value> | --u <json>` (BUG-176, maintainer-chosen).
  Until then a union's bare occurrence read `Usage: --pair <value>`, a dict or struct flag's `<value>` and the root cast's a quoted `'<json>'`, against the `<json>` every remedy spells.
  Rejected: naming the none word (`| --pair none`, or the `To set this field to None` remedy) — a user typing a bare `--pair` wanted a pair, argparse and click name no null value in a usage error, and construction offers the remedy where a token could have been one; and grouping the shapes after one flag (`--u (<value> <value> | <json>)`), argparse's mutually-exclusive notation, for a line each alternative of which can be copied whole.
  A key path below a dict that the walk types as nothing (`--d.a.b` on `dict[str, Any]`) is a value-taking flag too, so it asks the same guard rather than being dropped when bare (BUG-161).
  No declaration types that key, so it is typed as `Any` — the raw token it stores is what an `Any` field takes — and its append spelling (`--d.a.b+`) goes to the append handler, which refuses it as it refuses `--d.a+`: an `Any` value is no list, set or frozenset.
  It is no unknown field, since the plain spelling writes it (BUG-166).
- **Repeating** a multi-token flag extends it rather than replacing it: `--f x --f y` is a second spelling of `--f x y`, which is what the clicklike front-ends have no other way to write ([CLI adapters](../cli-adapters/list-syntax-divergence.md#list-syntax-divergence)).
  The occurrences are joined as *tokens* (`_ParseCtx.multi_tokens`, keyed by field path) and the accumulated list is shaped once, by `_run_value`, the one shaper of a run for a varlen collection, a fixed arity and a union with a sequence variant alike, which reads a variable as a run of one token too ([design decisions](../design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token)); a union's flag asks it through `_union_seq_value`, which refuses a bare occurrence where no varlen variant takes `[]`.
  A fixed-arity flag takes one value and is not part of this: repeating it is last-wins.
  A write that replaces the value at a path ends every run kept at or below it (`_forget_tokens_below`): a key delete (`--xs-`, `--sub-`), a `.json` cast, a `{…}` whole value, and the root cast of a non-struct root, so the occurrence after it starts a new run and the last typed wins, `--sub.xs 1 --sub.json '{"xs": [5]}' --sub.xs 2` building `[2]`.
  Only a key delete at the run's own path ended it until then, and every other such write was lost under the earlier run's tokens, `[1, 2]`.
- **Fixed-length** means `tuple[X, Y]` *or* a namedtuple: both are sequences of a known arity, so one function answers "how many tokens, of which types?" for both, `_types._fixed_seq_types` — and `_is_seq_variant` counts a namedtuple as sequence-shaped wherever a union variant is classified ([design decisions](../design-decisions/namedtuple-is-a-fixed-length-sequence.md#a-namedtuple-is-a-fixed-length-sequence)).
- A token starting with `{` or `[` is decoded as JSON where the type it lands at reads the object or the list it opens, a whole value and an item alike ([below](#a-json-led-value-is-read-by-its-type)).
  `_accepts_object_value` answers the object half for a field, because the adapters must register and decode the same bare flags ([whole-value flags](../cli-adapters/whole-value-flags.md#whole-value-flags)).
  The `{`-prefix guard runs *before* the arity path, so a namedtuple takes a whole object without ever competing with its own positional form.
- The `[` half is a **whole-value** spelling, so `_lone_whole_value` grants it only to a flag carrying exactly one token: `--tags '["a","b"]'` decodes, and `--tags '["a","b"]' z` or a second occurrence makes every token an ordinary item.
  A token that is one `${...}` and nothing around it is the other whole-value spelling, granted the same way: `--tags '${other}'` is the list `other` holds, `--tags a '${other}'` two items (BUG-257, [design decisions](../design-decisions/a-lone-value-is-a-run-of-one-token.md#a-lone-value-is-a-run-of-one-token)).
  On a multi-token flag the question is therefore asked of the *accumulated* tokens ([CLI adapters](../cli-adapters/list-syntax-divergence.md#list-syntax-divergence)), and on a fixed-arity flag of the token before the next flag.
- Leaves are coerced eagerly with `_try_coerce`, to a value a file holds natively only, so the merged dict has the same types whichever channel supplied them (and so CLI numbers work inside expressions); an `Enum` or registered leaf stays as typed ([token model](../types/token-model.md#a-leaf-reaches-the-merged-dict-as-written)).
- Bool fields take an explicit value: `--verbose true` ([design decisions](../design-decisions/explicit-boolean-values.md#explicit-boolean-values)).
- A whole value already stored at a field is **opened, not overwritten**, when a later `--<field>.<sub>` has to descend through it.
  `--fn pkg.func` is the shorthand for `--fn.bind pkg.func`, so `--fn pkg.func --fn.args.sep -` refines the target the shorthand named; `_open_callable_shorthand` is the one place that decides it, called by this loop and by the env loop, so `FN=pkg.func` plus `FN__ARGS__SEP=-` reads the same.
  A segment naming an *opener* is a second spelling of the target rather than a refinement, so it still replaces the shorthand outright — the rule that already makes an opener beat the blob beside it.
  A field with no shorthand has nothing to open and the deeper key replaces its scalar ([pipeline](../pipeline/deep-merge.md#scalar-intermediates)).
- A namedtuple's **positional list is the `__base__`** a later sub-flag patches beside, as a *varlen* collection's is: the generic `_set_nested` promotion turns `--pt 1 2 --pt.y 9` into `{__base__: [1, 2], 'y': 9}`, and `build()` lays the patch over the positions by field name, the same shape the merge defers a file's list under a name patch to.
  Write order decides the shape: a later arity flag still replaces the whole field ([design decisions](../design-decisions/namedtuple-arity-flag-argv-order.md#a-namedtuples-arity-flag-and-its-sub-flags-merge-in-argv-order)).

## A JSON-led value is read by its type

A `{`- or `[`-led value is read by the type of the position it lands at, on argv and in the environment alike, a whole value and an item alike.
`_parse_cli._takes_json` decides whether it is decoded and `_parse_cli._read_json` what it is, both from `_types._json_shape_readers`, which asks every variant of the type but `None` whether it reads the object or the list the value opens ([design decisions](../design-decisions/text-that-is-no-json-is-refused-where-the-type-reads-nothing-else.md#text-that-is-no-json-is-refused-where-the-type-reads-nothing-else)).

- Where no variant reads that shape, a `str`, an `Any` or a scalar, it is text, JSON or not: `--name '{"a": 1}'` is that text, and so is an appended item of a `list[str]` or a `list[Any]`.
- Where a variant reads it, it is decoded, as data ([a decoded value is data](../design-decisions/a-decoded-value-is-data.md#a-decoded-value-is-data)).
  Text that is no JSON is refused where every variant reads that shape, a dict, a struct, a list or a tuple, optional or not: `Invalid JSON for --d: …`, `Invalid JSON for APP_D: …`, the one spelling (`ConfargError.invalid_json`) a `.json` cast's refusal has too.
- Where a variant beside one reading the shape may take text, text that is no JSON stays text, marked `_types._IllFormedJson`, and construction picks the variant as for any token: `str | dict[str, int]` holds `'{"x": 1,'`, and `Path | dict[str, int]` a `Path`.
  Should no variant take it, the union's refusal gives the decode error as the reason of the variant reading the shape ([construction](../types/construction.md#a-union-refusal-names-each-variants-reason)).
  It fills no one-element list as `_UnionSeqToken` does, since a `[`-led token at a list is no item when it stands alone.
- An item is read as a whole value of the item type is (`_read_item`), on a list's run, a fixed-length sequence's positions and an append, so `--rows '{"a": 1}' '{"a": 2}'` and `--rows+ …` read the same objects.
  A union's run reads each item by the types its sequence variants hold at that position (`_union_item_type`), so `list[dict[str, int]] | None` reads its items as `list[dict[str, int]]` does.
- A lone `[`-led token is the whole value, so `--tags '[a b]'` is refused at a `list[str]`; appended (`--tags+ '[a b]'`) or beside another token it is an item, which the item type takes as text.
  On a repeated flag a later occurrence makes it an item, so the refusal of a lone token waits for the end of argv (`_ParseCtx.refused_runs`), where it is raised if the run never grew.

## Unions with sequence variants

A union such as `str | list[str]` consumes tokens greedily and defers list/tuple/scalar choice to `construct`.
Two refinements:

- a **single** token is stored as a bare scalar when the union has a scalar variant (so `--input foo` stays `'foo'`), wrapped in `_UnionSeqToken` so that if no scalar variant accepts it, `construct` can still build a one-element list (`--input hello` for `bool | list[str]` → `['hello']`).
  A variable is the same run of one token, so `APP_INPUT=hello` gets the fallback too; a file's scalar gets none, since a file spells a one-item list natively ([design decisions](../design-decisions/a-lone-value-is-a-run-of-one-token.md#what-stays-apart));
- a **single** none word is stored bare too, as the environment stores it, when the union counts `None`.
  An optional sequence (`list[int] | None`) is dispatched as such a union, so `--xs none` nulls it, whatever the element type.
  Whether the token is one is construction's `_construct._selects_none`, asked rather than repeated ([design decisions](../design-decisions/a-lone-none-word-nulls-an-optional-sequence.md#a-lone-none-word-nulls-an-optional-sequence)); any other single token at a union with no scalar variant is the one item of a list, a `_LoneRunItem`, whose failure still offers the none remedy where the union counts `None` ([construction](../types/construction.md#an-optional-field-fails-as-its-variant));
- **no** token builds `[]` only if the union has a variable-length variant.
  For a fixed-tuple-only union an empty list can build nothing, so a bare flag is rejected at parse time — one of the few provable-at-parse-time errors; an empty variable is left to construction, which refuses it, since a variable has no flag to complete.

### A lone computed token keeps its shape

A lone token holding an interpolation or an escape keeps what the parser decided of it once resolution has computed its text (BUG-366, maintainer-chosen): `--p 'a-${name}'` builds `['a-n']` at `bool | list[str]` as `--p hello` builds `['hello']`, `--p '$${x}'` builds `['${x}']`, and `--xs 'a${d}'` at `list[int] | None` keeps the none remedy, on argv and in the environment alike.
The computed text is a value, as every interpolation's is ([a cast resolves its value before it applies](../design-decisions/a-cast-resolves-its-value-before-it-applies.md#a-cast-resolves-its-value-before-it-applies)): `--q '8${d}'` at `int | list[int]` is refused, as `--n '8${d}'` at an `int` is, and a computed `'none'` is no none word.

So the shape and the typing are two classes: `_UnionSeqText` and `_LoneRunText` carry the shape, and `_UnionSeqToken` and `_LoneRunItem` are each the token holding it.
`_types._computed_text` answers what a string resolution rewrote keeps — the shape class of the string as written, never a token — and reaches `dictexpr` as the `keep` hook, which resolution's interpolation asks and so does `unescape_data`, so `from_dict()` reads `merge()`'s escape as `build()` does.
Construction asks the shape classes: the fallback (`_construct_union_leaf`) and the remedy (`_reads_none_word`); selecting `None` (`_selects_none`) asks for a token.

- Until then resolution built a plain `str`, so a lone token holding `${...}` or `$${...}` lost both, since PR-78 keyed the fallback on the token's class.
- Rejected: **rebuilding the result as the token's own class**, as `_map_strings` keeps it across a rewrite: computed text would have been a token at these unions only, so `--q '8${d}'` would build `80` at `int | list[int]` while an `int` field refuses it.
- Rejected: **accepting it as a limitation**, spelled `--p '["a-${name}"]'`: the fallback is a fact of the token's shape on the command line, which a `${...}` inside it does not change.

## Callable paths

`--f.bind`, `--f.class`, `--f.call`, `--f.classfn`, a nested target's `--f.bind.<key>` or `--f.call.<key>`, the arguments `--f.args.<p>`, a class's fields `--f.<p>`, and a typed call's `--n.call` and `--n.args.<p>` are parsed leniently as string leaves; whether a spec is well-formed is decided in `construct` ([callables](../callables.md)).
