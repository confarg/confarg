# Reading beside a host

`load_known()` and `merge_known()` read a **background** configuration, always loaded, rarely changed and the same across an application's commands, off argv ahead of the application's own parser, on whatever framework, and hand every other token back ([front-ends converge in three layers](../design-decisions/front-ends-converge-in-three-layers.md#front-ends-converge-in-three-layers)).
A **foreground** configuration, tweaked run by run, needs help and completion, which need the flags registered with the host: that is the adapters' use, and these entries do not replace them.

```python
config, rest = confarg.load_known(Config, cli_prefix="cfg")
args = parser.parse_args(rest)  # argparse, click, typer, cyclopts or the application's own
```

## One loop, in the mode an adapter's argv is read in

Nothing new reads argv.
`_api._merge_known` runs vanilla's loop in its `host_parsed` mode, the one the adapters' CLI channel is written in ([argv is the only writer](../cli-adapters/model.md#argv-is-the-only-writer)), with no `host_binds`: no host has parsed argv yet, so every confarg flag is read by vanilla's own count.
That mode already tells the host's tokens from confarg's, a positional or subcommand token no flag consumes and a flag outside the prefix; the loop records the index of each one it skips (`handed_back`), and `_parse_cli.tokens_as_typed` maps them back to the tokens as typed, so that a `--name=value` of the host's comes back as one token, never split.

So a flag under the prefix means on `load_known()` exactly what it means on `load()`, and the contract and differential suites hold it: their `known` loader reads every contract argv through `_merge_known` and refuses what comes back as `load()` refuses a stray ([testing](../testing.md#contract-suite)).
The one difference is the stray itself: a token `load()` refuses, past a fixed-length flag's last position (`--cfg.pair 1 2 3`) or after a one-token flag, is the host's positional here, and comes back.
Refusing it would refuse `--cfg.db.port 6000 build`, the use the entry is for.

## What is settled

- **The prefix is required**, and an empty one is refused with a `ValueError`.
  On an adapter, a field named like one of the host's options collides at registration; here nothing registers the flags, so without a prefix `Config.verbose` would read the application's own `--verbose` without a word.
  The signature says it: `cli_prefix: str` is a keyword of each entry's own, and the other options are `KnownOptions`, `MergeOptions` but the prefix ([one option set](../pipeline/api-seams.md#one-option-set)).
- **A run is vanilla's**: a list flag takes every token up to the next `--flag`, so `--cfg.tags a b a.txt` gives `a.txt` to `tags`, and a `=` does not end it.
  The config flag's run of paths is one too ([config-file flags](config-file-flags.md#config-file-flags)): `--cfg.config prod.yaml build` loads `build` as a second file, where loading one file ahead of a subcommand is this entry's most common use.
  Rejected: *one path per occurrence beside a host*, the clicklike adapters' registration, for the reason a `=` does not end a run; `myapp build --cfg.config prod.yaml` and `--cfg.config prod.yaml -- build` are the spellings.
  The same argv means the same thing on `load()` and `load_known()`; the remedy is placement, a list flag after the positionals, or a `--` after it.
- **A bare `--` ends the reading**, as on the adapters (`_parse_cli.before_separator`, the one reader of the rule): it and every token after it come back, after the host's tokens met before it, so the host still honours it.
  argparse's own `parse_known_args(["--v", "--", "x"])` keeps the `--` in its extras the same way.
  `load()` keeps refusing the token ([FEAT-17](../../todo/features/FEAT-17-end-of-options-separator.md)).
- **A merge suffix on the bare prefix**, `--cfg+` or `--cfg-`, is refused in `load()`'s words (`_parse_cli._suffixes_the_prefix`), as the bare `--cfg` on a struct root is: the namespace is confarg's alone, and the host could only call the token unknown.
  On an adapter the host refuses it first, as a flag it never registered, so nothing changes there.
- **A host option whose value looks like a confarg flag** needs the `=` form: in `--name --cfg.verbose true` the flag is confarg's, and the host meets `--name` with no value, which it refuses; `--name=--cfg.verbose` is one token, and the host's.
  No token is read twice, which the adapters' two readers accept in this one case ([meaning](../design-decisions/front-ends-converge-in-three-layers.md#meaning)).
- **No help and no completion**: the `--help` token is the host's, and comes back.
  A help text for the flags, to put in the host's epilog, waits for the renderer vanilla's own help needs (FEAT-65).

## Rejected

Rejected: *a `return_unknown_args=True` keyword on `load()` and `merge()`*, tyro's spelling (`tyro.cli(..., return_unknown_args=True)`): the return type would flip on a flag, and `MergeOptions`, which the adapters' `merge_*` and `from_*` take too, would carry a key that means nothing there.

Rejected: *a splitter alone*, `own, rest = split_argv(Config, cli_prefix=...)` then `load(Config, argv=own, ...)`: two calls with the prefix given twice, and the files read twice, since a `--cfg.config` file types the flags after it, so the splitter has to load it to split.
argparse (`parse_known_args`), simple-parsing and typed-argument-parser return the value and the rest from one call, as these entries do.

Rejected: *an optional prefix*, `load()`'s default: the theft above, which no refusal would catch.
absl's `FLAGS(argv, known_only=True)` needs none because its flags are registered globally and collide at definition; Hydra's needs none because a `key=value` override is no option; pydantic-settings leaves it optional because it registers with the parser.

Rejected: *`=` ends a run*, the argparse adapter's reading (`equals_ends_a_run`): `--tags=a b` would build `['a', 'b']` on `load()` and `['a']` on `load_known()`.

Rejected: *a run stops at a single-dash token*: it would refuse the dash-led values vanilla reads, `--xs -1 -2`.

Rejected: *answering `--cfg.help` itself*: a new in-band spelling, and an exit from a library call where `load()` raises.
