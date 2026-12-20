# A flag that stands bare

Some flags are legal with nothing after them.
`--<list>+` appends no items and leaves whatever the lower-priority sources put in the list (`_parse_cli._handle_append_token`, which consumes tokens until the next flag and is content with none).
A varlen collection's own `--<list>` takes zero tokens too and clears the collection, as does a union with a sequence variant: the two multi-token branches of `_consume_collection_or_scalar`, named together in `_build._takes_multi_tokens`.
What they share is that vanilla consumes greedily there and asks for nothing, so "zero or more" belongs to the multi-token shape rather than to what `"*"` means everywhere: `--config` and `--config.<path>+` carry the same `nargs="*"` and still report `Missing value` when vanilla finds no token.

## The config flags refuse it

The config flags stay outside the family on every front-end.
A bare field flag has a job of its own, a bare `--users` clearing the list, while a bare `--config.<path>+` would mount nothing and reset nothing, so the bare form spells nothing worth accepting.
Vanilla's loop raises its own message on every front-end, so argparse's `nargs="*"`, which takes zero tokens, does not swallow the occurrence; cyclopts validates before its own parse (`_parse_cli._config_pairs_in`, the scan the pipeline reads the `--config` pairs by, off the one `ConfargError.missing_config_path` every front-end shares), where an implicit token meeting a real one trips a framework assertion.
click and typer refuse the bare form in their own parser, with the framework's "requires an argument", as they refuse the whole-value flags.

A refused bare flag and a help flag in one argv are answered in argv order: a bare `--config`, `--config.<path>[+]` or fixed-arity flag before `--help` is refused, and a `--help` before it shows help on argparse and cyclopts.
That is argparse's own order (its one-value option refuses `--x --help` before `--help` runs, and shows help on `--help --x`) and the order vanilla's loop refuses in, so `--config --help` answers alike on all five front-ends.

On argparse the loop's refusal would run only once `parse_args` has returned, and argparse's eager `--help` exits inside it.
So the spec says what a bare occurrence raises (`FlagSpec.bare_refusal`: `ConfargError.missing_config_path` spelled with the spec's name for a spec `_build._config_file_spec` marks `config_file`, or the missing-value error of a spec that `refuses_bare`), and argparse registers such a flag with an action (`_register._RefusingBareAction`) that raises it when argparse hands the occurrence no value.
Actions run in argv order, so the refusal comes before a later `--help` and never before an earlier one.
argcomplete runs only the actions it knows, so completion never reaches the refusal.

cyclopts lets its own help and version flags win wherever they sit, but confarg's pre-parse refusals run before cyclopts parses, so `_config_pairs_in` and `refuse_bare_occurrences` read argv only up to the first of the app's help or version flags (`cyclopts._context._before_eager_flag`): an argv that names `--help` first reaches cyclopts' own help, and one that names the bare flag first is refused as everywhere else.

click and typer are the approved divergence: their parser refuses an option's missing value before any eager callback runs, so `--help --config` exits with the framework's own usage error, as `--help --x` does on any of their own options.
Making help win there would mean dropping the bare occurrence from what the parser sees, which turns `--config --help` into help as well; the framework's own answer is the lean [design decisions](../design-decisions/divergence-leans-to-the-backend.md#a-divergence-leans-towards-the-affected-backends-own-idiom) settles.

Rejected:

- For argparse, a pre-parse scan of argv, the way cyclopts does it.
  The host calls `parse_args` itself, so the one place confarg could scan before the parse is `populate_parser`, and that argv is only what the registration was told, which may be `[]` or differ from what `parse_args` reads later.
  Such a scan would also refuse an argv that names `--help` first, against argparse's own order.
- Approving help-wins as argparse's idiom, since argparse's own options refuse `--x --help`.
- Letting cyclopts' help win wherever it sits, its own idiom, since that reopens `--config --help` on cyclopts, which can refuse it.

The loop runs vanilla's subpath check too (`_parse_cli._check_mount_subpath`), so a `--config.<subpath>` naming no node of the target is refused on every front-end at parse time.

## Every front-end takes the bare form

A subkey or element flag (`--f.key`, `--f.N`) has whatever shape the type it addresses has, so it answers the same predicate: `--map.k` on a `dict[str, list[int]]` and `--grid.0` on a `list[list[int]]` stand bare and store the empty collection, while the same flags over a scalar value type take exactly one token.
Asking the predicate rather than the syntax is what keeps them in step with the field flag on every front-end.

Neither clicklike framework can express a flag that takes zero or more tokens: click and typer fix an option's token count when the option is built, and the `multiple=True` the adapters map `"*"` to always demands one, so a bare `--input+` or `--input` would be rejected with `Option '--input+' requires an argument.`.
cyclopts reads a bare occurrence as an implicit empty container and needs no help with it alone, but asserts (`argument/_argument.py`, "implicit value, yet more than one token") the moment that implicit token meets a real one, and rejects a second bare occurrence as a repeat.

So the spec keeps the multi-token shape and says, in `FlagSpec.stands_bare`, that the flag is also legal with nothing after it; the framework is handed an argv without the bare occurrences (`cli._argv.drop_bare_occurrences`).
The no-op is honored rather than rejected, one argv may spell the same append both ways (`--users+ billy --users+`), and every front-end answers alike.

Dropping a token is safe because nothing reads the framework's parse result for a value: the adapters' CLI channel is vanilla's loop over the argv the user typed ([argv is the only writer](model.md#argv-is-the-only-writer)), and that argv still holds every bare occurrence.
A bare append, subkey or element flag, a bare field flag's clear, and the union shaper's missing value on a bare occurrence that meets an empty accumulation are all read exactly where vanilla reads them, by the same code.

The predicate reads the opposite family too: a plain fixed-arity flag's bare occurrence is a missing value, not a no-op, so nothing drops it; `refuse_bare_occurrences` raises vanilla's error for one off the argv the user typed, before a framework that would assert on it parses ([whole-value flags](whole-value-flags.md#fixed-arity-flags)).
`drop_bare_occurrences` and `refuse_bare_occurrences` ask one `_bare_occurrence` predicate, so they cannot disagree about which occurrences are bare.

`_takes_multi_tokens` is the gate registration asks, through the one shape decision every flag of a type takes (`_build._shaped`).
It is the multi-token shape and not "is there something to clear": a union with a sequence variant but no varlen one (`str | tuple[str, str]`, or `Pt | Inner` beside a struct) is included, and the empty value it stores is what raises vanilla's error in `_parse_cli._union_seq_value`, so the bare form is refused with confarg's own message everywhere instead of the framework's.
The optional spelling of a fixed-arity field answers the predicate the same way, `tuple[int, int] | None` and a namedtuple under `Optional` being unions with a sequence variant, so its flag registers `stands_bare` like the rest of the family ([whole-value flags](whole-value-flags.md#a-union-holding-a-sequence)).

It is one rule with one decision-maker and two application points, because the seam at which a framework receives argv differs, as it does for [`cli_prefix`](cli-prefix-boundaries.md#the-cli_prefix-boundaries).
cyclopts hands confarg the parse itself, so `merge_app` filters the tokens it passes to `App.parse_args`.
In click and typer the host calls the command, so the hook rides on the options (`_clicklike.StandsBareMixin`): `add_to_parser` arms a filter on the parser instance, which both frameworks build fresh per parse.
A hook on the command would not survive the `params` copying that groups and decorators do routinely.
argparse and vanilla are exempt: `nargs="*"` already takes zero tokens and accepts a second occurrence, so they parse the argv as typed.

"Carries an item" is asked with `_parse_cli._looks_like_flag`, the same value/flag split vanilla consumes by, so the frameworks take exactly the tokens vanilla takes.
That matters for dash-prefixed items: `--input+ -8` carries an item by vanilla's reckoning and is kept, and `--input+=--a` carries its item by construction, since a `=` token never matches a bare occurrence.

A bare `--` carries no item either: it ends confarg's argv on an adapter ([the host's `--`](model.md#the-hosts---)), so `--tags --` is a bare occurrence, and click, handed the argv without it, gives the `--` to its separator rather than to `--tags`.
Both filters read only the tokens before the first bare `--`, and hand the ones after it to the framework as typed: a flag-shaped token there is the application's positional, and dropping it would take it from the host (`-- a --tags` leaving click `rest=('a',)`).

Only a flag whose spec sets `stands_bare` is filtered, which is why the rule is a marker rather than a syntax rule about trailing `+`: vanilla rejects a bare `--config.<path>+` (`Missing file path after --config`), so the config-file append flags must not inherit it.
The scalar root flag carries the marker a field of the root's type carries, since vanilla's loop consumes the root as it consumes such a field: a bare `--app` on a `list[int]` root builds `[]`, as a bare `--xs` does ([CLI parsing](../cli-parsing/cli-prefix.md#cli_prefix)).

Rejected:

- click's own optional-value spelling (`is_flag=False` plus a `flag_value`).
  It fits click alone, typer's vendored parser having dropped the feature, and it changes how click reads the token after the flag, treating anything beginning with `-` as an omitted value.
  That breaks `--tags+=--a` and `--input+ -8`, which the dashed-value escape requires ([design decisions](../design-decisions/equals-escapes-a-dashed-value.md#the--form-is-the-escape-for-a-dashed-value), `TestDashPrefixedValueContract`).
- Letting the spec shape follow argv, registering a value-less `nargs=0` when no occurrence carries an item.
  It answers the same question the filter answers, and only for the homogeneous half of it, so a mixed argv stays broken and the two rules would have to agree forever.
- For the collection flag, putting the empty value into the flat dict for every bare occurrence, with no field-type gate.
  It needs no type walk, but it would quietly accept the bare forms vanilla refuses, `--db` on a struct field, `--map` on a dict, wherever a framework happened not to reject them first.
